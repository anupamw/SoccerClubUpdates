import copy
import json
import sqlite3
from io import BytesIO
from urllib.error import HTTPError, URLError

import pytest

from app.core import football_data as fd
from app.core import sportsdb
from app.core import wikipedia_standings as wiki


@pytest.fixture
def database(tmp_path, monkeypatch):
    path = tmp_path / "league.sqlite3"
    monkeypatch.setenv("DATABASE_PATH", str(path))
    league = {
        "season": {"start_date": "2026-08-01"},
        "teams": [{"id": 1, "name": "Arsenal FC", "short_name": "Arsenal"}],
    }
    monkeypatch.setattr(fd, "get_league_data", lambda: league)
    wiki.initialize()
    sportsdb.initialize_sportsdb_database()
    with sqlite3.connect(path) as connection:
        connection.execute(
            "INSERT INTO sportsdb_sync VALUES ('EL', '2026-2027', NULL, NULL, 'error', 'fixture error', 'unavailable')"
        )
    return league


def table(names=None):
    names = names or ["Arsenal"] + [f"Club {i}" for i in range(2, 37)]
    header = "".join(f"<th>{name}</th>" for name in wiki.HEADERS) + "<th>Qualification</th>"
    rows = []
    for index, name in enumerate(names):
        rank = 1 if index < 2 else index + 1
        rows.append(
            f'<tr><td>{rank}</td><th><a href="/wiki/{index}">{name}</a> <span>(X)</span></th>'
            "<td>4</td><td>2</td><td>1</td><td>1</td><td>6</td><td>4</td>"
            "<td>2</td><td>7</td><td>Qualified</td></tr>"
        )
    return f"<table><tr>{header}</tr>{''.join(rows)}</table>"


def responses(code="EL", html=None):
    title = wiki._page_title(code, "2026-2027")
    return [
        {"parse": {"title": title, "revid": 42, "sections": [{"line": "League phase table", "index": "5"}]}},
        {"parse": {"title": title, "revid": 42, "text": html or table()}},
    ]


def mock_fetch(monkeypatch, code="EL", html=None):
    result = iter(responses(code, html))
    monkeypatch.setattr(wiki, "_request", lambda params: copy.deepcopy(next(result)))


@pytest.mark.parametrize("code", ["EL", "ECL"])
def test_collects_and_maps_independent_standings(database, monkeypatch, code):
    mock_fetch(monkeypatch, code)
    assert wiki.collect(code)["status"] == "success"
    rows, status = wiki.get(code, "2026-2027")
    assert len(rows) == 36
    assert [row["position"] for row in rows[:2]] == [1, 1]
    assert rows[0]["team_name"] == "Arsenal"
    assert rows[0]["team_id"] == 1
    assert rows[1]["team_id"] is None
    assert status["freshness"] == "fresh"
    assert status["revision"] == 42
    assert status["source_url"].startswith("https://en.wikipedia.org/wiki/")
    if code == "EL":
        competition = sportsdb.get_competition(code)
        assert competition["standings"][0]["team_id"] == 1
        assert competition["collection_status"]["error_summary"] == "fixture error"
        assert competition["standings_collection_status"]["freshness"] == "fresh"


@pytest.mark.parametrize("change", ["missing", "duplicate", "stats", "headers", "ambiguous_table", "wrong_season", "wrong_revision"])
def test_invalid_refresh_preserves_same_season_as_stale(database, monkeypatch, change):
    mock_fetch(monkeypatch)
    assert wiki.collect("EL")["status"] == "success"
    html = table()
    if change == "missing":
        html = table(["Arsenal"] + [f"Club {i}" for i in range(2, 36)])
    elif change == "duplicate":
        html = table(["Arsenal", "Arsenal"] + [f"Club {i}" for i in range(3, 37)])
    elif change == "stats":
        html = html.replace("<td>7</td><td>Qualified", "<td>99</td><td>Qualified", 1)
    elif change == "headers":
        html = html.replace("<th>Pts</th>", "<th>Points</th>")
    elif change == "ambiguous_table":
        html += html
    data = responses(html=html)
    if change == "wrong_season":
        data[0]["parse"]["title"] = wiki._page_title("EL", "2025-2026")
    elif change == "wrong_revision":
        data[1]["parse"]["revid"] = 43
    result = iter(data)
    monkeypatch.setattr(wiki, "_request", lambda params: copy.deepcopy(next(result)))
    assert wiki.collect("EL")["status"] == "error"
    rows, status = wiki.get("EL", "2026-2027")
    assert len(rows) == 36
    assert status["freshness"] == "stale"
    assert status["error_summary"]


def test_new_season_never_uses_old_snapshot(database, monkeypatch):
    mock_fetch(monkeypatch)
    assert wiki.collect("EL")["status"] == "success"
    database["season"]["start_date"] = "2027-08-01"
    assert wiki.get("EL", "2026-2027")[0] == []
    rows, status = wiki.get("EL", "2027-2028")
    assert rows == []
    assert status["freshness"] == "unavailable"
    database["season"] = None
    assert wiki.get("EL", None)[0] == []


def test_ambiguous_names_do_not_highlight(database, monkeypatch):
    database["teams"].append({"id": 2, "name": "Arsenal AFC", "short_name": "Arsenal"})
    mock_fetch(monkeypatch)
    assert wiki.collect("EL")["status"] == "success"
    assert wiki.get("EL", "2026-2027")[0][0]["team_id"] is None


@pytest.mark.parametrize("failure", ["http", "timeout", "maxlag"])
def test_provider_errors_are_reported_without_destroying_snapshot(database, monkeypatch, failure):
    real_request = wiki._request
    mock_fetch(monkeypatch)
    assert wiki.collect("EL")["status"] == "success"
    monkeypatch.setattr(wiki, "_request", real_request)
    monkeypatch.setattr(wiki.time, "sleep", lambda _: None)
    if failure == "http":
        def fail(request, timeout):
            raise HTTPError(request.full_url, 503, "unavailable", {}, None)
    elif failure == "timeout":
        def fail(request, timeout):
            raise URLError("timeout")
    else:
        def fail(request, timeout):
            return BytesIO(json.dumps({"error": {"code": "maxlag"}}).encode())
    monkeypatch.setattr(wiki, "urlopen", fail)
    assert wiki.collect("EL")["status"] == "error"
    rows, status = wiki.get("EL", "2026-2027")
    assert len(rows) == 36
    assert status["freshness"] == "stale"
    assert status["error_summary"]
