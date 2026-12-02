import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from urllib.error import HTTPError

import pytest

from app.core import football_data, sportsdb, squads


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


def squad_teams():
    return [
        {"id": 1, "name": "Arsenal FC", "short_name": "Arsenal", "tla": "ARS"},
        {"id": 2, "name": "Wolverhampton Wanderers", "short_name": "Wolves", "tla": "WOL"},
    ]


def squad_player(identifier, status="Active", position="Forward", team="133604"):
    return {
        "idPlayer": str(identifier), "idTeam": team, "strPlayer": f"Player {identifier}",
        "strStatus": status, "strPosition": position, "strNumber": "7", "strNationality": "England",
    }


def test_squad_mapping_refuses_ambiguous_names_and_duplicate_codes():
    teams = squad_teams()
    rows = [{"idTeam": "133604", "strTeam": "Arsenal", "strTeamShort": "ARS"},
            {"idTeam": "133599", "strTeam": "Wolves", "strTeamShort": "WOL"}]
    assert squads._mapping(teams, rows) == {1: "133604", 2: "133599"}
    rows.append({"idTeam": "99", "strTeam": "Arsenal", "strTeamShort": "OTHER"})
    assert squads._mapping(teams, rows) == {2: "133599"}
    rows.append({"idTeam": "99", "strTeam": "Wolves"})
    with pytest.raises(sportsdb.SportsDBError, match="invalid team list"):
        squads._mapping(teams, rows)


def test_squad_collection_filters_staff_and_retains_snapshot_on_bad_refresh(database, monkeypatch):
    monkeypatch.setattr(squads, "get_league_data", lambda: {"teams": squad_teams()[:1]})
    rows = [squad_player(1), squad_player(2, status="", position="Midfielder"),
            squad_player(3, status="Retired"), squad_player(4, position="Assistant Coach"),
            squad_player(5, status="Coaching"), squad_player(6, status="", position="Sporting Director")]

    def request(path, **kwargs):
        if path.startswith("list/teams"):
            return {"list": [{"idTeam": "133604", "strTeam": "Arsenal", "strTeamShort": "ARS"}]}
        return {"player": rows}

    monkeypatch.setattr(sportsdb, "_request", request)
    assert squads.collect()["teams"][0]["status"] == "success"
    first = squads.get(1)
    assert [(p["name"], p["status"]) for p in first["players"]] == [
        ("Player 1", "active"), ("Player 2", "unverified")
    ]
    assert first["collection_status"]["coverage"] == "unverified"
    rows[:] = [squad_player(8, team="999")]
    assert squads.collect(force=True)["teams"][0]["status"] == "error"
    stale = squads.get(1)
    assert stale["players"] == first["players"]
    assert stale["collection_status"]["freshness"] == "stale"
    assert "mismatched" in stale["collection_status"]["error_summary"]
    rows[:] = []
    squads.collect(force=True)
    assert squads.get(1)["players"] == first["players"]


def test_squad_rejects_unexpectedly_reduced_snapshot_and_mapping_failure(database, monkeypatch):
    monkeypatch.setattr(squads, "get_league_data", lambda: {"teams": squad_teams()[:1]})
    team_list = [{"idTeam": "133604", "strTeam": "Arsenal", "strTeamShort": "ARS"}]
    players = [squad_player(index) for index in range(10)]
    monkeypatch.setattr(sportsdb, "_request", lambda path, **kwargs:
                        {"list": team_list} if path.startswith("list/") else {"player": players})
    squads.collect()
    players[:] = players[:2]
    squads.collect(force=True)
    assert len(squads.get(1)["players"]) == 10
    assert "incomplete" in squads.get(1)["collection_status"]["error_summary"]
    team_list[:] = [{"idTeam": "111", "strTeam": "Arsenal"}, {"idTeam": "222", "strTeam": "Arsenal"}]
    squads.collect(force=True)
    result = squads.get(1)
    assert result["players"] == []
    assert result["collection_status"]["last_run_status"] == "mapping_unavailable"
    assert squads.get(999) is None


def test_squads_defer_with_shared_budget_and_resume_without_recollecting(database, monkeypatch):
    teams = [{"id": n, "name": f"Team {n}", "short_name": f"Team {n}", "tla": f"T{n}"} for n in range(1, 26)]
    monkeypatch.setattr(squads, "get_league_data", lambda: {"teams": teams})
    calls = []

    def request(path, **kwargs):
        sportsdb._reserve_call(kwargs["call_limit"])
        calls.append(path)
        if path.startswith("list/"):
            return {"list": [{"idTeam": str(n), "strTeam": f"Team {n}", "strTeamShort": f"T{n}"} for n in range(1, 26)]}
        identifier = path.split("=")[-1]
        return {"player": [squad_player(identifier, team=identifier)]}

    monkeypatch.setattr(sportsdb, "_request", request)
    result = squads.collect(once=True)
    assert result["deferred"] is True
    assert len(result["teams"]) == 19
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT COUNT(*) FROM sportsdb_calls").fetchone()[0] == 20
    for _ in range(10):
        sportsdb._reserve_call()
    with pytest.raises(sportsdb.SportsDBError, match="budget exhausted"):
        sportsdb._reserve_call()
    with sqlite3.connect(database) as connection:
        connection.execute("DELETE FROM sportsdb_calls")
    assert squads.collect(once=True)["deferred"] is False
    assert len(calls) == 27
    assert squads.collect(once=True)["status"] == "idle"


def test_squad_once_and_daily_refresh_respect_snapshot_age(database, monkeypatch):
    monkeypatch.setattr(squads, "get_league_data", lambda: {"teams": squad_teams()[:1]})
    calls = []

    def request(path, **kwargs):
        calls.append(path)
        if path.startswith("list/"):
            return {"list": [{"idTeam": "133604", "strTeam": "Arsenal"}]}
        return {"player": [squad_player(1)]}

    monkeypatch.setattr(sportsdb, "_request", request)
    squads.collect()
    assert squads.collect()["status"] == "idle"
    old = (datetime.now(UTC) - timedelta(hours=5)).isoformat()
    with sqlite3.connect(database) as connection:
        connection.execute("UPDATE squad_sync SET last_success = ?, last_attempt = ?", (old, old))
    assert squads.collect(once=True)["status"] == "idle"
    assert squads.collect()["status"] == "complete"
    assert len(calls) == 4
