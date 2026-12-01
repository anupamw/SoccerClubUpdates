import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError

import pytest

from app.core import football_data, sportsdb


@pytest.fixture
def database(tmp_path, monkeypatch):
    path = tmp_path / "test.sqlite3"
    monkeypatch.setenv("DATABASE_PATH", str(path))
    monkeypatch.setenv("THESPORTSDB_API_KEY", "private-test-key")
    football_data.initialize_league_database()
    sportsdb.initialize_sportsdb_database()
    with sqlite3.connect(path) as connection:
        connection.execute("INSERT INTO teams VALUES (1, 'Arsenal FC', 'Arsenal', 'ARS', NULL)")
        connection.execute("INSERT INTO teams VALUES (2, 'Manchester United FC', 'Man United', 'MUN', NULL)")
    return path


def event(identifier="123", timestamp="2026-10-01T20:00:00", status="FT"):
    return {
        "idEvent": identifier, "idHomeTeam": "133604", "strHomeTeam": "Arsenal",
        "idAwayTeam": "2", "strAwayTeam": "Other", "strTimestamp": timestamp,
        "strStatus": status, "intHomeScore": "2", "intAwayScore": "1",
    }


@pytest.mark.parametrize(
    ("status", "basis"),
    [("FT", "score"), ("AET", "score"), ("PEN", "unknown"), ("Match Finished", "unknown"), ("NS", "unknown")],
)
def test_result_basis_preserves_uncertain_provider_status(status, basis):
    match = sportsdb._match(event(status=status), {})
    assert match["result_basis"] == basis


def test_collection_maps_teams_and_preserves_ambiguous_timestamps(database, monkeypatch):
    monkeypatch.setattr(sportsdb, "_request", lambda path, **kwargs: {"schedule": [event()]})
    assert sportsdb.collect_competition("FAC", "2026-2027")["status"] == "success"
    data = sportsdb.get_competition("FAC")
    assert data["matches"][0]["id"] == "thesportsdb:123"
    assert data["matches"][0]["home_team_id"] == 1
    assert data["matches"][0]["utc_date"] is None
    assert data["matches"][0]["provider_timestamp"] == "2026-10-01T20:00:00"
    assert data["collection_status"]["coverage"] == "unverified"
    assert data["collection_status"]["standings_status"] == "not_applicable"
    assert football_data.get_league_data()["competition"] is None
    assert sportsdb._match(event(timestamp="2026-10-01T20:00:00Z"), {})["utc_date"] == "2026-10-01T20:00:00+00:00"
    second = event("124")
    second["idAwayTeam"], second["strAwayTeam"] = "133612", "Manchester United"
    monkeypatch.setattr(sportsdb, "_request", lambda path, **kwargs: {"schedule": [event(), second]})
    sportsdb.collect_competition("FAC", "2026-2027")
    assert sportsdb.get_competition("FAC")["matches"][1]["away_team_id"] == 2


def test_failed_refresh_keeps_cache_and_reports_failure(database, monkeypatch):
    monkeypatch.setattr(sportsdb, "_request", lambda path, **kwargs: {"schedule": [event()]})
    sportsdb.collect_competition("FAC", "2026-2027")
    def fail(*args, **kwargs):
        raise sportsdb.SportsDBError("Provider unavailable")
    monkeypatch.setattr(sportsdb, "_request", fail)
    assert sportsdb.collect_competition("FAC", "2026-2027")["status"] == "error"
    data = sportsdb.get_competition("FAC")
    assert len(data["matches"]) == 1
    assert data["collection_status"]["freshness"] == "stale"
    assert data["collection_status"]["error_summary"] == "Provider unavailable"


def test_capped_schedule_is_partial_and_empty_standings_are_unavailable(database, monkeypatch):
    monkeypatch.setattr(sportsdb, "SCHEDULE_LIMIT", 1)
    monkeypatch.setattr(sportsdb, "_request", lambda path, **kwargs: {"table": []} if kwargs.get("v1") else {"schedule": [event()]})
    assert sportsdb.collect_competition("CL", "2026-2027")["status"] == "partial"
    status = sportsdb.get_competition("CL")["collection_status"]
    assert status["coverage"] == "partial"
    assert status["standings_status"] == "unavailable"


def test_provider_budget_is_separate_and_atomic(database):
    def reserve(_):
        try:
            sportsdb._reserve_call()
            return True
        except sportsdb.SportsDBError:
            return False
    with ThreadPoolExecutor(max_workers=12) as executor:
        assert sum(executor.map(reserve, range(35))) == sportsdb.CALL_LIMIT
    assert football_data.get_call_budget()["used"] == 0


def test_provider_errors_do_not_expose_key(database, monkeypatch):
    def fail(request, timeout):
        raise HTTPError(request.full_url, 401, "bad key", {}, None)
    monkeypatch.setattr(sportsdb, "urlopen", fail)
    with pytest.raises(sportsdb.SportsDBError) as error:
        sportsdb._request("lookuptable.php?l=4480", v1=True)
    assert "private-test-key" not in str(error.value)
    assert "HTTP 401" in str(error.value)
    with sqlite3.connect(database) as connection:
        assert "private-test-key" not in json.dumps(connection.execute("SELECT * FROM sportsdb_calls").fetchall())
