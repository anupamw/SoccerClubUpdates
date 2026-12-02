import json
from contextlib import closing
from datetime import UTC, datetime, timedelta
from typing import Any

from app.core import sportsdb
from app.core.football_data import _connect, _parse_utc, _utc_iso, get_league_data
from app.core.team_names import normalize_team_name


SQUAD_CALL_LIMIT = 20
REFRESH_INTERVAL = timedelta(hours=4)
RETRY_INTERVAL = timedelta(hours=1)


def initialize() -> None:
    with closing(_connect()) as connection, connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS squad_sync (
                team_id INTEGER PRIMARY KEY, provider_team_id TEXT,
                last_attempt TEXT, last_success TEXT, status TEXT NOT NULL, error TEXT
            );
            CREATE TABLE IF NOT EXISTS squad_snapshots (
                team_id INTEGER PRIMARY KEY, provider_team_id TEXT NOT NULL,
                retrieved_at TEXT NOT NULL, players TEXT NOT NULL
            );
            """
        )


def _mapping(teams: list[dict[str, Any]], rows: list[dict[str, Any]]) -> dict[int, str]:
    candidates: dict[int, set[str]] = {team["id"]: set() for team in teams}
    seen = set()
    for row in rows:
        provider_id, name, short = row.get("idTeam"), row.get("strTeam"), row.get("strTeamShort")
        if not isinstance(name, str) or not name.strip() or not str(provider_id or "").isdigit() or str(provider_id) in seen:
            raise sportsdb.SportsDBError("TheSportsDB returned an invalid team list")
        seen.add(str(provider_id))
        for team in teams:
            names = {normalize_team_name(value) for value in (team["name"], team.get("short_name")) if value}
            name_matches = normalize_team_name(name) in names
            code_matches = bool(short and team.get("tla") and str(short).casefold() == team["tla"].casefold())
            if name_matches or code_matches:
                candidates[team["id"]].add(str(provider_id))
    unique = {team_id: next(iter(ids)) for team_id, ids in candidates.items() if len(ids) == 1}
    return {team_id: provider_id for team_id, provider_id in unique.items()
            if list(unique.values()).count(provider_id) == 1}


def _players(rows: Any, provider_id: str) -> list[dict[str, Any]]:
    if not isinstance(rows, list) or not rows or len(rows) >= 3000:
        raise sportsdb.SportsDBError("TheSportsDB returned an empty or incomplete squad")
    players = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            raise sportsdb.SportsDBError("TheSportsDB returned an invalid squad")
        identifier, name = str(row.get("idPlayer") or ""), row.get("strPlayer")
        if not identifier.isdigit() or not isinstance(name, str) or not name.strip() or str(row.get("idTeam") or "") != provider_id or identifier in seen:
            raise sportsdb.SportsDBError("TheSportsDB returned an invalid or mismatched squad")
        seen.add(identifier)
        status = str(row.get("strStatus") or "").strip().casefold()
        position = str(row.get("strPosition") or "").strip()
        if status in {"retired", "coaching", "coach", "staff"} or any(
            word in position.casefold()
            for word in ("coach", "manager", "physio", "staff", "director", "analyst", "trainer", "scout")
        ):
            continue
        players.append({
            "id": identifier, "name": name.strip(), "position": position or None,
            "number": row.get("strNumber") or None, "nationality": row.get("strNationality") or None,
            "status": "active" if status == "active" else "unverified",
        })
    if not players:
        raise sportsdb.SportsDBError("TheSportsDB returned no usable players")
    return players


def _failure(team_id: int, provider_id: str | None, status: str, message: str) -> None:
    with closing(_connect()) as connection, connection:
        connection.execute(
            """INSERT INTO squad_sync VALUES (?, ?, ?, NULL, ?, ?)
               ON CONFLICT(team_id) DO UPDATE SET provider_team_id=excluded.provider_team_id,
                   last_attempt=excluded.last_attempt, status=excluded.status, error=excluded.error""",
            (team_id, provider_id, _utc_iso(), status, message),
        )


def collect(*, once: bool = False, force: bool = False) -> dict[str, Any]:
    initialize()
    sportsdb.initialize_sportsdb_database()
    teams = get_league_data()["teams"]
    now = datetime.now(UTC)
    with closing(_connect()) as connection:
        sync = {row["team_id"]: dict(row) for row in connection.execute("SELECT * FROM squad_sync")}
    pending = []
    for team in teams:
        state = sync.get(team["id"])
        if not force and state:
            if state["status"] == "success" and state["last_success"] and (once or now - _parse_utc(state["last_success"]) < REFRESH_INTERVAL):
                continue
            if state["last_attempt"] and now - _parse_utc(state["last_attempt"]) < RETRY_INTERVAL:
                continue
        pending.append(team)
    if not pending:
        return {"status": "idle", "deferred": False}
    try:
        rows = sportsdb._request("list/teams/4328", call_limit=SQUAD_CALL_LIMIT).get("list")
        if not isinstance(rows, list) or not rows or len(rows) >= 100 or not all(isinstance(row, dict) for row in rows):
            raise sportsdb.SportsDBError("TheSportsDB returned no league teams")
        mapping = _mapping(teams, rows)
    except sportsdb.SportsDBError as error:
        if "budget exhausted" in str(error):
            return {"status": "deferred", "deferred": True}
        for team in pending:
            previous = sync.get(team["id"]) or {}
            _failure(team["id"], previous.get("provider_team_id"), "error", str(error))
        return {"status": "error", "error": str(error), "deferred": False}
    results = []
    for team in pending:
        team_id = team["id"]
        provider_id = mapping.get(team_id)
        if not provider_id:
            _failure(team_id, None, "mapping_unavailable", "Club mapping is unavailable or ambiguous")
            results.append({"team_id": team_id, "status": "mapping_unavailable"})
            continue
        try:
            rows = sportsdb._request(f"lookup_all_players.php?id={provider_id}", v1=True, call_limit=SQUAD_CALL_LIMIT).get("player")
            players = _players(rows, provider_id)
            with closing(_connect()) as connection:
                previous = connection.execute(
                    "SELECT players FROM squad_snapshots WHERE team_id = ? AND provider_team_id = ?",
                    (team_id, provider_id),
                ).fetchone()
            if previous and len(players) * 2 < len(json.loads(previous["players"])):
                raise sportsdb.SportsDBError("TheSportsDB returned a potentially incomplete squad")
        except sportsdb.SportsDBError as error:
            if "budget exhausted" in str(error):
                return {"status": "deferred", "deferred": True, "teams": results}
            _failure(team_id, provider_id, "error", str(error))
            results.append({"team_id": team_id, "status": "error"})
            continue
        stamp = _utc_iso()
        with closing(_connect()) as connection, connection:
            connection.execute(
                """INSERT INTO squad_snapshots VALUES (?, ?, ?, ?)
                   ON CONFLICT(team_id) DO UPDATE SET provider_team_id=excluded.provider_team_id,
                       retrieved_at=excluded.retrieved_at, players=excluded.players""",
                (team_id, provider_id, stamp, json.dumps(players)),
            )
            connection.execute(
                """INSERT INTO squad_sync VALUES (?, ?, ?, ?, 'success', NULL)
                   ON CONFLICT(team_id) DO UPDATE SET provider_team_id=excluded.provider_team_id,
                       last_attempt=excluded.last_attempt, last_success=excluded.last_success,
                       status='success', error=NULL""",
                (team_id, provider_id, stamp, stamp),
            )
        results.append({"team_id": team_id, "status": "success"})
    return {"status": "complete", "deferred": False, "teams": results}


def get(team_id: int) -> dict[str, Any] | None:
    initialize()
    team = next((team for team in get_league_data()["teams"] if team["id"] == team_id), None)
    if team is None:
        return None
    with closing(_connect()) as connection:
        state = connection.execute("SELECT * FROM squad_sync WHERE team_id = ?", (team_id,)).fetchone()
        snapshot = connection.execute("SELECT * FROM squad_snapshots WHERE team_id = ?", (team_id,)).fetchone()
    valid = snapshot and state and state["provider_team_id"] == snapshot["provider_team_id"]
    freshness = "unavailable"
    if valid:
        freshness = "fresh" if state["status"] == "success" and datetime.now(UTC) - _parse_utc(snapshot["retrieved_at"]) <= timedelta(hours=30) else "stale"
    return {
        "team": {"id": team["id"], "name": team["name"]},
        "players": json.loads(snapshot["players"]) if valid else [],
        "collection_status": {
            "freshness": freshness, "last_updated": snapshot["retrieved_at"] if valid else None,
            "last_run_status": state["status"] if state else "not_run",
            "error_summary": state["error"] if state else "Squad data has not been collected",
            "coverage": "unverified", "source": "TheSportsDB",
        },
    }
