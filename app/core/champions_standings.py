import json
from contextlib import closing
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from app.core import football_data as fd
from app.core.config import get_settings


DATASET = "champions-league-standings"


def initialize() -> None:
    fd.initialize_league_database()
    with closing(fd._connect()) as connection, connection:
        connection.execute(
            """CREATE TABLE IF NOT EXISTS champions_standings (
                   season TEXT PRIMARY KEY, season_id INTEGER NOT NULL,
                   stage TEXT NOT NULL, collected_at TEXT NOT NULL, rows TEXT NOT NULL
               )"""
        )
        connection.execute(
            "CREATE TABLE IF NOT EXISTS champions_current_season (id INTEGER PRIMARY KEY CHECK(id = 1), season TEXT NOT NULL)"
        )


def has_recent_success() -> bool:
    initialize()
    cutoff = fd._utc_iso(datetime.now(UTC) - timedelta(seconds=fd.DEFAULT_REFRESH_INTERVAL_SECONDS))
    with closing(fd._connect()) as connection:
        row = connection.execute(
            "SELECT 1 FROM sync_runs WHERE dataset = ? AND status = 'success' AND completed_at >= ? LIMIT 1",
            (DATASET, cutoff),
        ).fetchone()
    return row is not None


def collect() -> dict:
    initialize()
    owner = str(uuid4())
    if not fd._acquire_collection_lock(owner, dataset=DATASET):
        return {"status": "in_progress"}
    run_id = str(uuid4())
    with closing(fd._connect()) as connection, connection:
        connection.execute(
            "INSERT INTO sync_runs (id, dataset, started_at, status) VALUES (?, ?, ?, 'running')",
            (run_id, DATASET, fd._utc_iso()),
        )
    try:
        if not get_settings().football_data_api_token:
            raise fd.ProviderError("FOOTBALL_DATA_API_TOKEN is not configured")
        competition = fd._request_json("competitions/CL", "champions_competition")
        current = competition.get("currentSeason") or {}
        start = current.get("startDate")
        if competition.get("code") != "CL" or not isinstance(competition.get("id"), int) or not isinstance(current.get("id"), int) or not isinstance(start, str) or not start[:4].isdigit():
            raise fd.ProviderError("Champions League competition or current season is invalid")
        year = start[:4]
        season_label = f"{year}-{int(year) + 1}"
        with closing(fd._connect()) as connection, connection:
            connection.execute(
                "INSERT INTO champions_current_season VALUES (1, ?) ON CONFLICT(id) DO UPDATE SET season=excluded.season",
                (season_label,),
            )
        teams = fd._request_json(f"competitions/CL/teams?season={year}", "champions_teams")
        if (teams.get("competition") or {}).get("id") != competition["id"] or (teams.get("season") or {}).get("id") != current["id"]:
            raise fd.ProviderError("Champions League teams do not match the current season")
        participants = teams.get("teams")
        if not isinstance(participants, list) or not participants or teams.get("count") != len(participants):
            raise fd.ProviderError("Champions League participant list is incomplete")
        participant_ids = [team.get("id") for team in participants]
        if any(not isinstance(team_id, int) for team_id in participant_ids) or len(set(participant_ids)) != len(participant_ids):
            raise fd.ProviderError("Champions League participant list is invalid")
        payload = fd._request_json(f"competitions/CL/standings?season={year}", "champions_standings")
        season = payload.get("season") or {}
        if (payload.get("competition") or {}).get("id") != competition["id"] or season.get("id") != current["id"] or season.get("startDate", "")[:4] != year:
            raise fd.ProviderError("Champions League standings do not match the current season")
        groups = [group for group in payload.get("standings", []) if group.get("type") == "TOTAL" and group.get("stage") == "LEAGUE_STAGE"]
        if len(groups) != 1 or not isinstance(groups[0].get("table"), list) or not groups[0]["table"]:
            raise fd.ProviderError("Champions League league-phase standings are unavailable or incomplete")
        entries = groups[0]["table"]
        ids = [row.get("team", {}).get("id") for row in entries]
        positions = [row.get("position") for row in entries]
        required = ("playedGames", "won", "draw", "lost", "points", "goalsFor", "goalsAgainst", "goalDifference")
        if (any(not isinstance(i, int) for i in ids) or len(set(ids)) != len(ids)
                or set(ids) != set(participant_ids)
                or sorted(positions) != list(range(1, len(entries) + 1))
                or any(not isinstance(row.get(field), int) for row in entries for field in required)):
            raise fd.ProviderError("Champions League standings are incomplete or invalid")
        normalized = fd._normalize_standings({"standings": groups})
        for item, original in zip(normalized, entries):
            item["team_name"] = original["team"].get("name") or "Unknown team"
            item["team_crest"] = original["team"].get("crest")
        with closing(fd._connect()) as connection, connection:
            connection.execute(
                """INSERT INTO champions_standings VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(season) DO UPDATE SET season_id=excluded.season_id,
                   stage=excluded.stage, collected_at=excluded.collected_at, rows=excluded.rows""",
                (season_label, current["id"], "LEAGUE_STAGE", fd._utc_iso(), json.dumps(normalized)),
            )
        fd._finish_sync_run(run_id, "success", len(normalized))
        return {"status": "success", "season": season_label, "rows": len(normalized)}
    except fd.ProviderError as error:
        fd._finish_sync_run(run_id, "error", error_summary=str(error)[:200])
        return {"status": "error", "error_summary": str(error)[:200]}
    except (TypeError, ValueError, KeyError, AttributeError) as error:
        message = f"Invalid Champions League provider response ({type(error).__name__})"
        fd._finish_sync_run(run_id, "error", error_summary=message)
        return {"status": "error", "error_summary": message}
    finally:
        fd._release_collection_lock(owner, dataset=DATASET)


def get(season: str | None) -> tuple[list[dict], dict]:
    initialize()
    with closing(fd._connect()) as connection:
        latest = connection.execute(
            "SELECT * FROM sync_runs WHERE dataset = ? ORDER BY started_at DESC LIMIT 1", (DATASET,)
        ).fetchone()
        current = connection.execute("SELECT season FROM champions_current_season WHERE id=1").fetchone()
        current_season = current["season"] if current else None
        snapshot = connection.execute(
            "SELECT * FROM champions_standings WHERE season = ?", (current_season,)
        ).fetchone() if current_season and (season is None or season == current_season) else None
        known_ids = {row["id"] for row in connection.execute("SELECT id FROM teams")}
    freshness = "unavailable"
    if snapshot:
        freshness = "fresh" if latest and latest["status"] == "success" and datetime.now(UTC) - fd._parse_utc(snapshot["collected_at"]) <= timedelta(hours=30) else "stale"
    rows = json.loads(snapshot["rows"]) if snapshot else []
    for row in rows:
        row["provider_team_id"] = row["team_id"]
        row["team_id"] = row["team_id"] if row["team_id"] in known_ids else None
    return (rows, {
        "source": "football-data.org",
        "freshness": freshness,
        "last_updated": snapshot["collected_at"] if snapshot else None,
        "error_summary": latest["error_summary"] if latest and latest["status"] != "success" else None,
        "coverage": "matches provider participant list; provider coverage unverified" if snapshot else "unavailable",
        "season": snapshot["season"] if snapshot else None,
    })
