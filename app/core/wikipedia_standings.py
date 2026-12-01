import json
import time
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

from app.core import football_data as fd
from app.core.config import get_settings
from app.core.team_names import normalize_team_name


COMPETITIONS = {"EL": "Europa", "ECL": "Conference"}
EXPECTED_PARTICIPANTS = 36
HEADERS = ["Pos", "Team", "Pld", "W", "D", "L", "GF", "GA", "GD", "Pts"]
API_URL = "https://en.wikipedia.org/w/api.php"


class WikipediaError(RuntimeError):
    pass


def initialize() -> None:
    fd.initialize_league_database()
    with closing(fd._connect()) as connection, connection:
        connection.execute(
            """CREATE TABLE IF NOT EXISTS wikipedia_standings (
                   code TEXT NOT NULL, season TEXT NOT NULL, source_url TEXT NOT NULL,
                   revision INTEGER NOT NULL, collected_at TEXT NOT NULL, rows TEXT NOT NULL,
                   PRIMARY KEY (code, season)
               )"""
        )


def _dataset(code: str) -> str:
    return f"wikipedia-standings-{code}"


def current_season() -> str | None:
    season = fd.get_league_data().get("season") or {}
    start = season.get("start_date")
    if not isinstance(start, str):
        return None
    try:
        year = datetime.fromisoformat(start).year
    except ValueError:
        return None
    return f"{year}-{year + 1}"


def _page_title(code: str, season: str) -> str:
    start, end = season.split("-")
    return f"{start}\N{EN DASH}{end[-2:]} UEFA {COMPETITIONS[code]} League league phase"


def _request(params: dict) -> dict:
    agent = get_settings().wikimedia_user_agent.strip()
    if not agent:
        raise WikipediaError("WIKIMEDIA_USER_AGENT is not configured")
    query = {"action": "parse", "format": "json", "formatversion": "2", "maxlag": "5", **params}
    request = Request(f"{API_URL}?{urlencode(query)}", headers={"User-Agent": agent})
    for attempt in range(2):
        try:
            with urlopen(request, timeout=15) as response:
                body = response.read(2_000_001)
            if len(body) > 2_000_000:
                raise WikipediaError("Wikipedia response exceeds size limit")
            data = json.loads(body)
            if not isinstance(data, dict):
                raise WikipediaError("Invalid Wikipedia response")
            if "error" in data:
                if isinstance(data["error"], dict) and data["error"].get("code") == "maxlag" and attempt == 0:
                    time.sleep(5)
                    continue
                raise WikipediaError("Wikipedia API returned an error")
            return data
        except HTTPError as error:
            if error.code in {500, 502, 503, 504} and attempt == 0 and not (error.headers and error.headers.get("Retry-After")):
                time.sleep(5)
                continue
            raise WikipediaError(f"Wikipedia request failed (HTTP {error.code})") from None
        except (URLError, OSError, UnicodeError, ValueError) as error:
            if attempt == 0:
                time.sleep(2)
                continue
            raise WikipediaError(f"Wikipedia request failed ({type(error).__name__})") from None
    raise WikipediaError("Wikipedia request failed")


class _TableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.tables = []
        self.rows = []
        self.row = None
        self.cell = None
        self.link = None
        self.skip = 0

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag == "table":
            self.depth += 1
            if self.depth == 1:
                self.rows = []
        elif self.depth == 1 and tag == "tr":
            self.row = []
        elif self.depth == 1 and tag in {"th", "td"} and self.row is not None:
            self.cell = {"text": [], "links": []}
        elif self.depth == 1 and self.cell is not None:
            if tag == "sup":
                self.skip += 1
            elif tag == "a" and not self.skip:
                self.link = []

    def handle_data(self, data: str) -> None:
        if self.depth == 1 and self.cell is not None and not self.skip:
            self.cell["text"].append(data)
            if self.link is not None:
                self.link.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self.depth == 1 and self.cell is not None and tag == "sup" and self.skip:
            self.skip -= 1
        elif self.depth == 1 and self.cell is not None and tag == "a" and self.link is not None:
            name = " ".join("".join(self.link).split())
            if name:
                self.cell["links"].append(name)
            self.link = None
        elif self.depth == 1 and tag in {"th", "td"} and self.cell is not None:
            self.cell["text"] = " ".join("".join(self.cell["text"]).split())
            self.row.append(self.cell)
            self.cell = None
        elif self.depth == 1 and tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None
        elif tag == "table" and self.depth:
            if self.depth == 1:
                self.tables.append(self.rows)
            self.depth -= 1


def _parse_table(html: str) -> list[dict]:
    parser = _TableParser()
    parser.feed(html)
    tables = [
        table for table in parser.tables
        if table and [cell["text"] for cell in table[0][:len(HEADERS)]] == HEADERS
    ]
    if len(tables) != 1:
        raise WikipediaError("Wikipedia league-phase table is missing or ambiguous")
    raw_rows = tables[0][1:]
    if len(raw_rows) != EXPECTED_PARTICIPANTS:
        raise WikipediaError("Wikipedia standings have an unexpected participant count")
    rows = []
    names = set()
    for raw in raw_rows:
        if len(raw) < len(HEADERS) or len(raw[1]["links"]) != 1:
            raise WikipediaError("Invalid Wikipedia standings row")
        name = raw[1]["links"][0]
        if not name or name.casefold() in names:
            raise WikipediaError("Duplicate or missing Wikipedia team")
        names.add(name.casefold())
        try:
            position, played, won, draw, lost, goals_for, goals_against, difference, points = [
                int(raw[index]["text"].replace("\N{MINUS SIGN}", "-"))
                for index in (0, 2, 3, 4, 5, 6, 7, 8, 9)
            ]
        except ValueError:
            raise WikipediaError("Invalid Wikipedia standings statistics") from None
        if (not 1 <= position <= EXPECTED_PARTICIPANTS or
                min(played, won, draw, lost, goals_for, goals_against, points) < 0 or
                played != won + draw + lost or difference != goals_for - goals_against or
                points != 3 * won + draw or (rows and position < rows[-1]["position"])):
            raise WikipediaError("Inconsistent Wikipedia standings statistics")
        rows.append({
            "team_name": name, "position": position, "played_games": played,
            "won": won, "draw": draw, "lost": lost, "goals_for": goals_for,
            "goals_against": goals_against, "goal_difference": difference, "points": points,
        })
    if rows[0]["position"] != 1:
        raise WikipediaError("Invalid Wikipedia standings positions")
    return rows


def _fetch(code: str, season: str) -> tuple[list[dict], str, int]:
    title = _page_title(code, season)
    parsed = _request({"page": title, "prop": "sections|revid"}).get("parse")
    if not isinstance(parsed, dict) or parsed.get("title") != title or not isinstance(parsed.get("revid"), int):
        raise WikipediaError("Wikipedia page does not match the requested competition and season")
    sections = parsed.get("sections")
    if not isinstance(sections, list):
        raise WikipediaError("Wikipedia sections are unavailable")
    indexes = [item.get("index") for item in sections if isinstance(item, dict) and item.get("line") == "League phase table"]
    if len(indexes) != 1 or not isinstance(indexes[0], str) or not indexes[0].isdigit():
        raise WikipediaError("Wikipedia league-phase section is missing or ambiguous")
    revision = parsed["revid"]
    section = _request({"oldid": revision, "section": indexes[0], "prop": "text|revid"}).get("parse")
    if not isinstance(section, dict) or section.get("title") != title or section.get("revid") != revision or not isinstance(section.get("text"), str):
        raise WikipediaError("Wikipedia page revision does not match")
    return _parse_table(section["text"]), f"https://en.wikipedia.org/wiki/{quote(title.replace(' ', '_'))}", revision


def has_recent_success(code: str) -> bool:
    initialize()
    season = current_season()
    if not season:
        return False
    cutoff = fd._utc_iso(datetime.now(UTC) - timedelta(seconds=fd.DEFAULT_REFRESH_INTERVAL_SECONDS))
    with closing(fd._connect()) as connection:
        return connection.execute(
            "SELECT 1 FROM wikipedia_standings WHERE code = ? AND season = ? AND collected_at >= ?",
            (code, season, cutoff),
        ).fetchone() is not None


def collect(code: str) -> dict:
    initialize()
    dataset = _dataset(code)
    owner = str(uuid4())
    if not fd._acquire_collection_lock(owner, dataset=dataset):
        return {"competition": code, "status": "in_progress"}
    run_id = str(uuid4())
    with closing(fd._connect()) as connection, connection:
        connection.execute(
            "INSERT INTO sync_runs (id, dataset, started_at, status) VALUES (?, ?, ?, 'running')",
            (run_id, dataset, fd._utc_iso()),
        )
    try:
        season = current_season()
        if not season:
            raise WikipediaError("Current league season is unavailable")
        rows, url, revision = _fetch(code, season)
        if current_season() != season:
            raise WikipediaError("Current season changed during collection")
        with closing(fd._connect()) as connection, connection:
            connection.execute(
                """INSERT INTO wikipedia_standings VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(code, season) DO UPDATE SET source_url=excluded.source_url,
                   revision=excluded.revision, collected_at=excluded.collected_at, rows=excluded.rows""",
                (code, season, url, revision, fd._utc_iso(), json.dumps(rows)),
            )
        fd._finish_sync_run(run_id, "success", len(rows))
        return {"competition": code, "status": "success", "season": season, "rows": len(rows)}
    except WikipediaError as error:
        fd._finish_sync_run(run_id, "error", error_summary=str(error)[:200])
        return {"competition": code, "status": "error", "error_summary": str(error)[:200]}
    finally:
        fd._release_collection_lock(owner, dataset=dataset)


def get(code: str, fixture_season: str | None) -> tuple[list[dict], dict]:
    initialize()
    season = current_season()
    with closing(fd._connect()) as connection:
        latest = connection.execute(
            "SELECT * FROM sync_runs WHERE dataset = ? ORDER BY started_at DESC LIMIT 1", (_dataset(code),)
        ).fetchone()
        snapshot = connection.execute(
            "SELECT * FROM wikipedia_standings WHERE code = ? AND season = ?", (code, season)
        ).fetchone() if season and (fixture_season is None or fixture_season == season) else None
    teams = fd.get_league_data()["teams"]
    names = {}
    for team in teams:
        for value in (team["name"], team["short_name"]):
            if value:
                normalized = normalize_team_name(value)
                names.setdefault(normalized, set()).add(team["id"])
    rows = json.loads(snapshot["rows"]) if snapshot else []
    mapped_ids = []
    for row in rows:
        normalized = normalize_team_name(row["team_name"])
        matches = names.get(normalized, set())
        mapped_ids.append(next(iter(matches)) if len(matches) == 1 else None)
    counts = Counter(team_id for team_id in mapped_ids if team_id is not None)
    for row, team_id in zip(rows, mapped_ids):
        row["team_id"] = team_id if team_id is not None and counts[team_id] == 1 else None
    freshness = "unavailable"
    if snapshot:
        freshness = "fresh" if latest and latest["status"] == "success" and datetime.now(UTC) - fd._parse_utc(snapshot["collected_at"]) <= timedelta(hours=30) else "stale"
    return rows, {
        "source": "Wikipedia", "source_url": snapshot["source_url"] if snapshot else None,
        "revision": snapshot["revision"] if snapshot else None, "freshness": freshness,
        "last_updated": snapshot["collected_at"] if snapshot else None,
        "error_summary": latest["error_summary"] if latest and latest["status"] == "error" else None,
        "coverage": "structurally validated; accuracy unverified" if snapshot else "unavailable",
        "season": season,
    }
