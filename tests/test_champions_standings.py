import copy
import sqlite3
from urllib.error import HTTPError

import pytest

from app.core import champions_standings as cl
from app.core import football_data as fd
from app.core import sportsdb


@pytest.fixture
def database(tmp_path, monkeypatch):
    path = tmp_path / "league.sqlite3"
    monkeypatch.setenv("DATABASE_PATH", str(path))
    monkeypatch.setenv("FOOTBALL_DATA_API_TOKEN", "test-token")
    cl.initialize()
    sportsdb.initialize_sportsdb_database()
    with sqlite3.connect(path) as connection:
        connection.execute("INSERT INTO teams VALUES (1, 'Arsenal FC', 'Arsenal', 'ARS', NULL)")
        connection.execute(
            "INSERT INTO sportsdb_sync VALUES ('CL', '2026-2027', NULL, NULL, 'error', 'fixture error', 'unavailable')"
        )
    return path


def payloads():
    season = {"id": 100, "startDate": "2026-09-01"}
    competition = {"id": 2001, "code": "CL", "currentSeason": season}
    teams = [{"id": 1, "name": "Arsenal FC"}, {"id": 99, "name": "Other Club"}]
    rows = [
        {"team": team, "position": index, "playedGames": 1, "won": 0, "draw": 1,
         "lost": 0, "points": 1, "goalsFor": 0, "goalsAgainst": 0, "goalDifference": 0}
        for index, team in enumerate(teams, 1)
    ]
    return {
        "competitions/CL": competition,
        "competitions/CL/teams?season=2026": {
            "competition": {"id": 2001}, "season": season, "teams": teams, "count": 2,
        },
        "competitions/CL/standings?season=2026": {
            "competition": {"id": 2001}, "season": season,
            "standings": [{"stage": "LEAGUE_STAGE", "type": "TOTAL", "table": rows}],
        },
    }


def test_collection_and_favourite_id_use_football_data_identity(database, monkeypatch):
    data = payloads()
    monkeypatch.setattr(fd, "_request_json", lambda endpoint, category: copy.deepcopy(data[endpoint]))
    assert cl.collect()["status"] == "success"
    result = sportsdb.get_competition("CL")
    assert result["standings_collection_status"]["source"] == "football-data.org"
    assert result["standings_collection_status"]["freshness"] == "fresh"
    assert result["standings"][0]["team_id"] == 1
    assert result["standings"][1]["team_id"] is None
    assert result["standings"][1]["provider_team_id"] == 99
    assert result["collection_status"]["error_summary"] == "fixture error"


@pytest.mark.parametrize("invalid", ["season", "stage", "participants", "positions", "competition"])
def test_invalid_refresh_preserves_snapshot_and_reports_stale(database, monkeypatch, invalid):
    data = payloads()
    monkeypatch.setattr(fd, "_request_json", lambda endpoint, category: copy.deepcopy(data[endpoint]))
    assert cl.collect()["status"] == "success"
    table = data["competitions/CL/standings?season=2026"]
    if invalid == "season":
        table["season"] = {"id": 999, "startDate": "2026-09-01"}
    elif invalid == "stage":
        table["standings"][0]["stage"] = "FINAL"
    elif invalid == "participants":
        table["standings"][0]["table"].pop()
    elif invalid == "positions":
        table["standings"][0]["table"][1]["position"] = 1
    else:
        table["competition"]["id"] = 999
    assert cl.collect()["status"] == "error"
    rows, status = cl.get("2026-2027")
    assert len(rows) == 2
    assert status["freshness"] == "stale"
    assert status["error_summary"]


def test_season_mismatch_never_shows_old_snapshot(database, monkeypatch):
    data = payloads()
    monkeypatch.setattr(fd, "_request_json", lambda endpoint, category: copy.deepcopy(data[endpoint]))
    assert cl.collect()["status"] == "success"
    assert cl.get("2027-2028")[0] == []
    data["competitions/CL"]["currentSeason"] = {"id": 101, "startDate": "2027-09-01"}
    monkeypatch.setattr(
        fd, "_request_json",
        lambda endpoint, category: copy.deepcopy(data[endpoint]) if endpoint in data
        else (_ for _ in ()).throw(fd.ProviderError("Provider unavailable")),
    )
    assert cl.collect()["status"] == "error"
    assert cl.get("2026-2027")[0] == []


def test_shared_budget_exhaustion_is_reported(database, monkeypatch):
    for index in range(9):
        assert fd.reserve_provider_call(f"PL/{index}", "test")
    monkeypatch.setattr(fd, "urlopen", lambda *args, **kwargs: pytest.fail("unexpected request"))
    result = cl.collect()
    assert result["status"] == "error"
    assert "deferred" in result["error_summary"]
    assert cl.get("2026-2027")[1]["freshness"] == "unavailable"
    assert fd.get_call_budget()["used"] == 9


def test_retries_use_the_shared_budget(database, monkeypatch):
    def fail(request, timeout):
        raise HTTPError(request.full_url, 503, "failed", {}, None)
    monkeypatch.setattr(fd, "urlopen", fail)
    monkeypatch.setattr(fd.time, "sleep", lambda _: None)
    assert cl.collect()["status"] == "error"
    assert fd.get_call_budget()["used"] == 2


def test_once_mode_retries_deferred_collection(database, monkeypatch):
    from app import collector

    monkeypatch.setenv("DATA_COLLECTION_MODE", "once")
    monkeypatch.setattr(collector, "has_successful_collection", lambda: True)
    monkeypatch.setattr(collector.sportsdb, "has_recent_success", lambda: True)
    monkeypatch.setattr(collector.wikipedia_standings, "has_recent_success", lambda code: True)
    monkeypatch.setattr(cl, "has_recent_success", lambda: False)
    results = iter([{"status": "error", "error_summary": "Provider call budget exhausted; collection deferred"},
                    {"status": "success"}])
    calls = []

    def collect():
        calls.append(True)
        return next(results)

    def sleep(seconds):
        assert seconds == 3600
        if len(calls) == 2:
            raise RuntimeError("stop")

    monkeypatch.setattr(cl, "collect", collect)
    monkeypatch.setattr(collector.time, "sleep", sleep)
    with pytest.raises(RuntimeError, match="stop"):
        collector.run()
    assert len(calls) == 2
