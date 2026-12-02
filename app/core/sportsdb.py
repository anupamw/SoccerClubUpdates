import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from app.core.config import get_settings
from app.core import champions_standings, wikipedia_standings
from app.core.football_data import _connect, _parse_utc, _utc_iso, get_league_data
from app.core.team_names import normalize_team_name


COMPETITIONS = {
    "CL": ("4480", "UEFA Champions League", True),
    "EL": ("4481", "UEFA Europa League", True),
    "ECL": ("5071", "UEFA Conference League", True),
    "FAC": ("4482", "FA Cup", False),
    "EFL": ("4570", "EFL Cup", False),
}
SCHEDULE_LIMIT = 3000
CALL_LIMIT = 30


class SportsDBError(RuntimeError):
    pass


def initialize_sportsdb_database() -> None:
    with closing(_connect()) as connection, connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS sportsdb_calls (request_at TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS sportsdb_calls_time ON sportsdb_calls(request_at);
            CREATE TABLE IF NOT EXISTS sportsdb_sync (
                code TEXT PRIMARY KEY, season TEXT, last_attempt TEXT, last_success TEXT,
                status TEXT NOT NULL, error TEXT, standings_status TEXT
            );
            CREATE TABLE IF NOT EXISTS sportsdb_matches (
                provider_id TEXT PRIMARY KEY, code TEXT NOT NULL, season TEXT NOT NULL,
                payload TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sportsdb_standings (
                code TEXT NOT NULL, season TEXT NOT NULL, provider_team_id TEXT NOT NULL,
                payload TEXT NOT NULL, PRIMARY KEY (code, season, provider_team_id)
            );
            CREATE TABLE IF NOT EXISTS sportsdb_team_map (
                provider_team_id TEXT PRIMARY KEY, football_data_team_id INTEGER NOT NULL UNIQUE
            );
            """
        )


def _reserve_call(limit: int = CALL_LIMIT) -> None:
    now = datetime.now(UTC)
    with closing(_connect()) as connection:
        connection.execute("BEGIN IMMEDIATE")
        count = connection.execute(
            "SELECT COUNT(*) FROM sportsdb_calls WHERE request_at >= ?",
            (_utc_iso(now - timedelta(minutes=1)),),
        ).fetchone()[0]
        if count >= limit:
            connection.rollback()
            raise SportsDBError("TheSportsDB request budget exhausted")
        connection.execute("INSERT INTO sportsdb_calls VALUES (?)", (_utc_iso(now),))
        connection.commit()


def _request(path: str, *, v1: bool = False, call_limit: int = CALL_LIMIT) -> dict[str, Any]:
    key = get_settings().thesportsdb_api_key
    if not key:
        raise SportsDBError("THESPORTSDB_API_KEY is not configured")
    _reserve_call(call_limit)
    if v1:
        url = f"https://www.thesportsdb.com/api/v1/json/{quote(key, safe='')}/{path}"
        headers = {}
    else:
        url = f"https://www.thesportsdb.com/api/v2/json/{path}"
        headers = {"X-API-KEY": key}
    try:
        with urlopen(Request(url, headers=headers), timeout=15) as response:
            data = json.load(response)
        if not isinstance(data, dict):
            raise ValueError("Invalid response")
        return data
    except HTTPError as error:
        raise SportsDBError(f"TheSportsDB request failed (HTTP {error.code})") from None
    except (URLError, OSError, ValueError, UnicodeError) as error:
        raise SportsDBError(f"TheSportsDB request failed ({type(error).__name__})") from None


def _season() -> str:
    league = get_league_data()
    season = league.get("season") or {}
    start = season.get("start_date") or ""
    if len(start) < 4 or not start[:4].isdigit():
        raise SportsDBError("Premier League season is unavailable")
    year = int(start[:4])
    return f"{year}-{year + 1}"


def _record_failure(code: str, season: str | None, message: str) -> None:
    with closing(_connect()) as connection, connection:
        connection.execute(
            """INSERT INTO sportsdb_sync(code, season, last_attempt, status, error)
               VALUES (?, ?, ?, 'error', ?)
               ON CONFLICT(code) DO UPDATE SET last_attempt=excluded.last_attempt,
                   status=excluded.status, error=excluded.error""",
            (code, season, _utc_iso(), message),
        )


def _map_teams(connection: sqlite3.Connection, rows: list[dict[str, Any]]) -> None:
    teams = [dict(row) for row in connection.execute("SELECT id, name, short_name FROM teams")]
    names: dict[str, set[int]] = {}
    for team in teams:
        for name in (team["name"], team["short_name"]):
            if name:
                names.setdefault(normalize_team_name(name), set()).add(team["id"])
    for row in rows:
        for prefix in ("Home", "Away"):
            provider_id = row.get(f"id{prefix}Team")
            name = row.get(f"str{prefix}Team")
            if not provider_id or not isinstance(name, str):
                continue
            matches = names.get(normalize_team_name(name), set())
            if len(matches) == 1:
                team_id = next(iter(matches))
                connection.execute(
                    """INSERT OR IGNORE INTO sportsdb_team_map(provider_team_id, football_data_team_id)
                       VALUES (?, ?)""",
                    (str(provider_id), team_id),
                )


def collect_competition(code: str, season: str) -> dict[str, Any]:
    league_id, _, has_table = COMPETITIONS[code]
    try:
        payload = _request(f"schedule/league/{league_id}/{season}")
        rows = payload.get("schedule")
        if not isinstance(rows, list) or not rows:
            raise SportsDBError("TheSportsDB returned no season schedule")
        if any(not isinstance(row, dict) or not row.get("idEvent") for row in rows):
            raise SportsDBError("TheSportsDB returned an invalid match")
        table: list[dict[str, Any]] = []
        standings_status = "not_applicable" if not has_table else "unavailable"
        if has_table:
            try:
                result = _request(f"lookuptable.php?l={league_id}&s={season}", v1=True).get("table")
                if isinstance(result, list) and result and all(isinstance(item, dict) and item.get("idTeam") for item in result):
                    table = result
                    standings_status = "partial" if len(table) >= 100 else "available"
            except SportsDBError:
                standings_status = "unavailable"
        now = _utc_iso()
        with closing(_connect()) as connection, connection:
            _map_teams(connection, rows)
            for row in rows:
                connection.execute(
                    """INSERT INTO sportsdb_matches VALUES (?, ?, ?, ?)
                       ON CONFLICT(provider_id) DO UPDATE SET code=excluded.code,
                       season=excluded.season, payload=excluded.payload""",
                    (str(row["idEvent"]), code, season, json.dumps(row)),
                )
            for row in table:
                connection.execute(
                    """INSERT INTO sportsdb_standings VALUES (?, ?, ?, ?)
                       ON CONFLICT(code, season, provider_team_id) DO UPDATE SET payload=excluded.payload""",
                    (code, season, str(row["idTeam"]), json.dumps(row)),
                )
            status = "partial" if len(rows) >= SCHEDULE_LIMIT else "success"
            connection.execute(
                """INSERT INTO sportsdb_sync VALUES (?, ?, ?, ?, ?, NULL, ?)
                   ON CONFLICT(code) DO UPDATE SET season=excluded.season,
                   last_attempt=excluded.last_attempt, last_success=excluded.last_success,
                   status=excluded.status, error=NULL, standings_status=excluded.standings_status""",
                (code, season, now, now, status, standings_status),
            )
        return {"competition": code, "status": status, "matches": len(rows), "standings": standings_status}
    except SportsDBError as error:
        _record_failure(code, season, str(error))
        return {"competition": code, "status": "error", "error": str(error)}


def collect_all() -> list[dict[str, Any]]:
    initialize_sportsdb_database()
    try:
        if not get_settings().thesportsdb_api_key:
            raise SportsDBError("THESPORTSDB_API_KEY is not configured")
        season = _season()
    except SportsDBError as error:
        for code in COMPETITIONS:
            _record_failure(code, None, str(error))
        return [{"competition": code, "status": "error", "error": str(error)} for code in COMPETITIONS]
    return [collect_competition(code, season) for code in COMPETITIONS]


def has_recent_success() -> bool:
    initialize_sportsdb_database()
    cutoff = _utc_iso(datetime.now(UTC) - timedelta(hours=4))
    with closing(_connect()) as connection:
        rows = connection.execute(
            "SELECT code FROM sportsdb_sync WHERE status = 'success' AND last_success >= ?", (cutoff,)
        ).fetchall()
    return {row["code"] for row in rows} == set(COMPETITIONS)


def _number(value: Any) -> int | None:
    try:
        return int(value) if value is not None and value != "" else None
    except (TypeError, ValueError):
        return None


def _match(row: dict[str, Any], mapping: dict[str, int]) -> dict[str, Any]:
    timestamp = row.get("strTimestamp")
    utc_date = None
    if isinstance(timestamp, str):
        try:
            parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
            if parsed.tzinfo is not None:
                utc_date = _utc_iso(parsed)
        except ValueError:
            pass
    provider_status = str(row.get("strStatus") or "")
    statuses = {
        "FT": "FINISHED", "AET": "FINISHED", "PEN": "FINISHED",
        "Match Finished": "FINISHED", "NS": "SCHEDULED", "TBD": "SCHEDULED",
        "Not Started": "SCHEDULED", "PST": "POSTPONED", "CANC": "CANCELLED",
    }
    return {
        "id": f"thesportsdb:{row['idEvent']}",
        "utc_date": utc_date,
        "provider_timestamp": timestamp if utc_date is None else None,
        "status": statuses.get(provider_status, provider_status or "UNKNOWN"),
        "home_team_id": mapping.get(str(row.get("idHomeTeam"))),
        "away_team_id": mapping.get(str(row.get("idAwayTeam"))),
        "home_team_name": row.get("strHomeTeam") or "Unknown team",
        "away_team_name": row.get("strAwayTeam") or "Unknown team",
        "home_score": _number(row.get("intHomeScore")),
        "away_score": _number(row.get("intAwayScore")),
        "result_basis": "score" if provider_status in {"FT", "AET"} else "unknown",
        "venue": row.get("strVenue"),
    }


def get_competition(code: str) -> dict[str, Any]:
    initialize_sportsdb_database()
    league_id, name, has_table = COMPETITIONS[code]
    with closing(_connect()) as connection:
        sync = connection.execute("SELECT * FROM sportsdb_sync WHERE code = ?", (code,)).fetchone()
        mapping = {row["provider_team_id"]: row["football_data_team_id"] for row in connection.execute("SELECT * FROM sportsdb_team_map")}
        season = sync["season"] if sync else None
        rows = connection.execute(
            "SELECT payload FROM sportsdb_matches WHERE code = ? AND season = ?", (code, season)
        ).fetchall()
        table_rows = connection.execute(
            "SELECT payload FROM sportsdb_standings WHERE code = ? AND season = ?", (code, season)
        ).fetchall()
    matches = [_match(json.loads(row["payload"]), mapping) for row in rows]
    matches.sort(key=lambda item: (item["utc_date"] or item["provider_timestamp"] or "", item["id"]))
    standings = []
    for row in table_rows:
        item = json.loads(row["payload"])
        standings.append({
            "team_id": mapping.get(str(item["idTeam"])),
            "team_name": item.get("strTeam") or "Unknown team",
            "position": _number(item.get("intRank")), "played_games": _number(item.get("intPlayed")),
            "won": _number(item.get("intWin")), "draw": _number(item.get("intDraw")),
            "lost": _number(item.get("intLoss")), "points": _number(item.get("intPoints")),
            "goal_difference": _number(item.get("intGoalDifference")), "group": item.get("strGroup"),
        })
    standings.sort(key=lambda item: (item["group"] or "", item["position"] or 0))
    last_success = sync["last_success"] if sync else None
    freshness = "unavailable"
    if last_success:
        freshness = "fresh" if sync["status"] == "success" and datetime.now(UTC) - _parse_utc(last_success) <= timedelta(hours=30) else "stale"
    status = {
        "freshness": freshness, "mode": get_settings().data_collection_mode,
        "last_updated": last_success, "last_run_status": sync["status"] if sync else "not_run",
        "error_summary": sync["error"] if sync else "TheSportsDB has not been collected",
        "standings_status": sync["standings_status"] if sync else ("unavailable" if has_table else "not_applicable"),
        "coverage": "partial" if sync and sync["status"] == "partial" else "unverified",
    }
    standings_status = None
    if code == "CL":
        standings, standings_status = champions_standings.get(season)
        status["standings_status"] = "available" if standings else "unavailable"
        if not season:
            season = standings_status["season"]
    elif code in wikipedia_standings.COMPETITIONS:
        standings, standings_status = wikipedia_standings.get(code, season)
        status["standings_status"] = "available" if standings else "unavailable"
        if not season and standings:
            season = standings_status["season"]
    return {
        "competition": {"id": f"thesportsdb:{league_id}", "code": code, "name": name},
        "season": {"id": season, "start_date": season, "end_date": None, "current_matchday": None} if season else None,
        "teams": [], "standings": standings, "matches": matches, "events": [], "collection_status": status,
        "standings_collection_status": standings_status,
    }
