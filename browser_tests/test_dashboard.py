import os
import re
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright


def test_signup_navigation_password_change_and_logout():
    username = f"fan-{uuid4().hex[:10]}"
    old_password = f"old-{uuid4().hex}"
    new_password = f"new-{uuid4().hex}"
    base_url = os.getenv("SOCCER_BASE_URL", "http://127.0.0.1:8000")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        try:
            freshness_override = {"value": None}

            def league_response(route):
                response = route.fetch()
                data = response.json()
                if freshness_override["value"] == "stale":
                    data["collection_status"]["freshness"] = "stale"
                    data["collection_status"]["error_summary"] = "Most recent refresh failed"
                elif freshness_override["value"] == "unavailable":
                    data["collection_status"]["freshness"] = "unavailable"
                route.fulfill(response=response, json=data)

            def all_leagues_response(route):
                response = route.fetch()
                data = response.json()
                for competition in data["competitions"]:
                    if freshness_override["value"] == "stale":
                        competition["collection_status"]["freshness"] = "stale"
                        competition["collection_status"]["error_summary"] = "Most recent refresh failed"
                    elif freshness_override["value"] == "unavailable":
                        competition["collection_status"]["freshness"] = "unavailable"
                route.fulfill(response=response, json=data)

            page.route("**/api/v1/league", league_response)
            page.route("**/api/v1/league/all", all_leagues_response)
            page.goto(base_url, wait_until="networkidle")
            expect(page.get_by_role("heading", name="Soccer Club Updates")).to_be_visible()
            page.locator("#signup-tab").click()
            page.locator("#signup-username").fill(username)
            page.locator("#signup-password").fill(old_password)
            page.locator("#signup-form").get_by_role("button", name="Create account").click()
            expect(page.locator("#shell")).to_be_visible()
            expect(page.locator("#welcome-user")).to_have_text(username)
            expect(page.locator("#content")).to_contain_text(
                "Premier League standings, recent results and upcoming fixtures."
            )
            expect(page.locator("#overview-content .status-pill")).to_have_text("fresh")
            overview_standings = page.locator(
                '#overview-content [aria-label="All league standings"]'
            )
            expect(overview_standings.locator("tbody tr")).to_have_count(20)
            expect(overview_standings).to_contain_text("Wolverhampton Wanderers")
            assert overview_standings.evaluate(
                "(region) => region.scrollHeight <= region.clientHeight + 1"
            )
            expect(page.locator("#favorite-nav")).to_be_hidden()
            for view in ("matches", "news", "squad", "table"):
                expect(page.locator(f'[data-view="{view}"]')).to_be_hidden()

            page.get_by_role("button", name="Account").click()
            page.locator("#favorite-team-select").select_option("1")
            page.get_by_role("button", name="Save favourite team").click()
            expect(page.locator("#favorite-nav")).to_have_attribute("aria-label", "Arsenal")
            page.locator("#favorite-nav").click()

            page.get_by_role("button", name="Matches").click()
            expect(page.locator("#matches-content .status-pill")).to_have_text("fresh")
            expect(page.locator("#matches-content tbody tr")).to_have_count(22)
            expect(page.locator("#matches-content .table-wrap")).to_have_attribute("tabindex", "0")
            expect(page.locator("#matches-content .table-wrap")).to_have_attribute(
                "aria-label", "Arsenal matches"
            )
            expect(page.locator("#matches-content")).to_contain_text("Arsenal")
            expect(page.locator("#matches-content")).not_to_contain_text("Unrelated Test Ground")
            expect(page.locator("#matches-content")).to_contain_text("FINISHED")

            page.get_by_role("button", name="Table").click()
            expect(page.locator("#table-content .status-pill").first).to_have_text("fresh")
            expect(page.locator("#table-content .table-wrap")).to_have_count(4)
            expect(page.locator("#table-content tbody tr")).to_have_count(26)
            expect(page.locator("#table-content tbody tr.favorite-row")).to_have_count(4)
            expect(page.locator("#table-content .table-wrap").first).to_have_attribute("tabindex", "0")
            assert page.locator("#table-content .table-wrap").first.evaluate(
                "(region) => region.scrollHeight <= region.clientHeight + 1"
            )
            expect(page.locator("#table-content")).to_contain_text("Arsenal")
            expect(page.locator("#table-content")).to_contain_text("Wolverhampton Wanderers")
            expect(page.locator("#table-content")).not_to_contain_text("FA Cup")

            freshness_override["value"] = "stale"
            page.get_by_role("button", name="Matches").click()
            expect(page.locator("#matches-content .status-pill")).to_have_text("stale")
            expect(page.locator("#matches-content")).to_contain_text("Most recent refresh failed")

            freshness_override["value"] = "unavailable"
            page.get_by_role("button", name="Table").click()
            expect(page.locator("#table-content .status-pill").first).to_have_text("unavailable")
            expect(page.locator("#table-content tbody tr")).to_have_count(26)

            for label, title in [("News", "Club news")]:
                page.get_by_role("button", name=label).click()
                expect(page.locator("#page-title")).to_have_text(title)
                expect(page.locator("#content")).to_contain_text("not collected")
            expect(page.locator("#favorite-nav")).to_be_visible()
            expect(page.locator("#favorite-subnav")).to_be_visible()

            page.get_by_role("button", name="Account").click()
            page.get_by_role("button", name="Password", exact=True).click()
            page.locator("#current-password").fill(old_password)
            page.locator("#new-password").fill(new_password)
            page.get_by_role("button", name="Update password").click()
            expect(page.locator("#shell")).to_be_hidden()
            expect(page.get_by_role("status")).to_contain_text("Sign in")

            page.locator("#username").fill(username)
            page.locator("#password").fill(old_password)
            page.locator("#signin-form").get_by_role("button", name="Sign in").click()
            expect(page.get_by_role("status")).to_have_text("Invalid username or password")
            page.locator("#password").fill(new_password)
            page.locator("#signin-form").get_by_role("button", name="Sign in").click()
            expect(page.locator("#shell")).to_be_visible()

            page.get_by_role("button", name="Log out").click()
            expect(page.locator("#auth-panel")).to_be_visible()
            assert page.evaluate("sessionStorage.getItem('soccer-access-token')") is None
        finally:
            browser.close()


def test_favorite_team_selection_navigation_and_overview():
    username = f"favorite-{uuid4().hex[:10]}"
    password = f"password-{uuid4().hex}"
    base_url = os.getenv("SOCCER_BASE_URL", "http://127.0.0.1:8000")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        try:
            page.route(
                "https://example.test/arsenal.svg",
                lambda route: route.fulfill(
                    status=200,
                    content_type="image/svg+xml",
                    body='<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><circle cx="5" cy="5" r="5"/></svg>',
                ),
            )
            page.goto(base_url, wait_until="networkidle")
            page.locator("#signup-tab").click()
            page.locator("#signup-username").fill(username)
            page.locator("#signup-password").fill(password)
            page.locator("#signup-form").get_by_role("button", name="Create account").click()
            expect(page.locator("#shell")).to_be_visible()
            expect(page.locator("#overview-content .panel").filter(has_text="Recent results").locator("tbody tr")).to_have_count(12)
            expect(page.locator("#overview-content .panel").filter(has_text="Upcoming fixtures").locator("tbody tr")).to_have_count(12)

            page.get_by_role("button", name="Account").click()
            team_select = page.locator("#favorite-team-select")
            expect(team_select.locator("option")).to_have_count(21)
            team_select.select_option("2")
            expect(page.locator("#favorite-preview .team-crest")).to_have_text("AV")
            team_select.select_option("1")
            expect(page.locator("#favorite-preview img")).to_be_visible()
            page.get_by_role("button", name="Save favourite team").click()
            favorite_nav = page.locator("#favorite-nav")
            expect(favorite_nav).to_be_visible()
            expect(favorite_nav).to_have_text("Arsenal")

            favorite_nav.click()
            expect(page.locator("#page-title")).to_have_text("Arsenal")
            expect(page.locator("#favorite-content h2")).to_have_text("Arsenal")
            expect(page.locator("#favorite-subnav")).to_be_visible()

            def assert_full_favorite_tables():
                expect(page.locator("#table-content .table-wrap")).to_have_count(4)
                expect(page.locator("#table-content tbody tr")).to_have_count(26)
                expect(page.locator("#table-content tbody tr.favorite-row")).to_have_count(4)
                for name, row_count in (
                    ("Premier League", 20),
                    ("UEFA Champions League", 2),
                    ("UEFA Europa League", 2),
                    ("UEFA Conference League", 2),
                ):
                    panel = page.locator("#table-content article").filter(has_text=name)
                    expect(panel).to_have_count(1)
                    expect(panel.locator("tbody tr")).to_have_count(row_count)
                    expect(panel.locator("tr.favorite-row")).to_have_count(1)

            page.get_by_role("button", name="Squad").click()
            expect(page.locator("#squad-content")).to_contain_text("Fixture Player")
            expect(page.locator("#squad-content")).to_contain_text("Unverified Player")
            expect(page.locator("#squad-content")).to_contain_text("Status unverified")
            expect(page.locator("#squad-content")).to_contain_text("TheSportsDB")
            expect(page.locator("#squad-content .table-wrap").first).to_have_class(re.compile("table-wrap-full"))
            def assert_squad_columns_align():
                columns = page.locator("#squad-content .data-table").evaluate_all(
                    "(tables) => tables.map(table => Array.from(table.querySelectorAll('thead th'), th => th.getBoundingClientRect().left))"
                )
                assert len(columns) >= 2
                for index in range(3):
                    assert max(row[index] for row in columns) - min(row[index] for row in columns) < 1

            assert_squad_columns_align()
            def stale_squad(route):
                response = route.fetch()
                data = response.json()
                data["collection_status"]["freshness"] = "stale"
                data["collection_status"]["error_summary"] = "Refresh failed"
                route.fulfill(response=response, json=data)

            page.route("**/api/v1/clubs/1/squad", stale_squad)
            favorite_nav.click()
            page.get_by_role("button", name="Squad").click()
            expect(page.locator("#squad-content .status-pill")).to_have_text("stale")
            expect(page.locator("#squad-content")).to_contain_text("Refresh failed")
            page.unroute("**/api/v1/clubs/1/squad", stale_squad)
            page.set_viewport_size({"width": 390, "height": 844})
            expect(page.locator("#squad-content")).to_contain_text("Fixture Player")
            assert_squad_columns_align()
            page.set_viewport_size({"width": 1280, "height": 720})
            favorite_nav.click()
            expect(page.locator('[aria-label="Arsenal recent results"] tbody tr')).to_have_count(12)
            expect(page.locator('[aria-label="Arsenal upcoming fixtures"] tbody tr')).to_have_count(12)
            expect(page.locator("#favorite-content")).to_contain_text("FA Cup")
            expect(page.locator("#favorite-content")).to_contain_text("Cup Opponent")
            expect(page.locator("#favorite-content")).not_to_contain_text("Unrelated")
            expect(page.locator("#favorite-content .favorite-row").first).to_contain_text("Favourite")
            champions_panel = page.locator("#favorite-content article").filter(has_text="UEFA Champions League")
            expect(champions_panel).to_contain_text("Standings source: football-data.org")
            expect(champions_panel.locator(".favorite-row")).to_contain_text("Arsenal")
            for name in ("UEFA Europa League", "UEFA Conference League"):
                panel = page.locator("#favorite-content article").filter(has_text=name)
                expect(panel).to_contain_text("Standings source: Wikipedia")
                expect(panel.locator(".favorite-row")).to_contain_text("Arsenal")

            page.get_by_role("button", name="Matches").click()
            expect(page.locator("#matches-content tbody tr")).to_have_count(22)
            expect(page.locator("#matches-content tbody tr.favorite-match-row")).to_have_count(22)
            expect(page.locator("#matches-content .favorite-marker")).to_have_count(22)

            page.get_by_role("button", name="Table").click()
            assert_full_favorite_tables()

            page.get_by_role("button", name="Overview").click()
            expect(page.locator('#overview-content [aria-label="All league standings"] tbody tr')).to_have_count(20)
            expect(page.locator("#overview-content tr.favorite-row")).to_contain_text("Arsenal")
            expect(page.locator("#overview-content tr.favorite-row")).to_contain_text("Favourite")
            recent_panel = page.locator("#overview-content .panel").filter(has_text="Recent results")
            upcoming_panel = page.locator("#overview-content .panel").filter(has_text="Upcoming fixtures")
            expect(recent_panel.locator("tbody tr")).to_have_count(12)
            expect(recent_panel.locator("tbody tr.favorite-match-row")).to_have_count(11)
            expect(recent_panel.locator(".favorite-marker")).to_have_count(11)
            expect(upcoming_panel.locator("tbody tr")).to_have_count(12)
            expect(upcoming_panel.locator("tbody tr.favorite-match-row")).to_have_count(11)
            expect(upcoming_panel.locator(".favorite-marker")).to_have_count(11)

            page.locator("#competition-select").select_option("CL")
            expect(page.locator("#overview-content")).to_contain_text("Standings source: football-data.org")
            expect(page.locator('#overview-content [aria-label="All league standings"] tbody tr')).to_have_count(2)
            expect(page.locator("#overview-content .favorite-row")).to_contain_text("Arsenal")
            page.locator("#favorite-nav").click()
            page.get_by_role("button", name="Table").click()
            assert_full_favorite_tables()
            page.get_by_role("button", name="Overview").click()
            for code, name in (("EL", "Europa"), ("ECL", "Conference")):
                page.locator("#competition-select").select_option(code)
                expect(page.locator("#overview-content")).to_contain_text("Standings source: Wikipedia")
                expect(page.locator('#overview-content [aria-label="All league standings"] tbody tr')).to_have_count(2)
                expect(page.locator("#overview-content .favorite-row")).to_contain_text("Arsenal")
                expect(page.locator("#overview-content a", has_text="Wikipedia")).to_have_attribute(
                    "href", f"https://en.wikipedia.org/wiki/{name}_League"
                )
                expect(page.locator("#overview-content")).to_contain_text("CC BY-SA 4.0")
                page.locator("#favorite-nav").click()
                page.get_by_role("button", name="Table").click()
                assert_full_favorite_tables()
                page.get_by_role("button", name="Overview").click()

            def unavailable_fixtures(route):
                response = route.fetch()
                data = response.json()
                data["collection_status"]["freshness"] = "unavailable"
                route.fulfill(response=response, json=data)

            page.route("**/api/v1/league?competition=EL", unavailable_fixtures)
            page.locator("#competition-select").select_option("EL")
            expect(page.locator("#overview-content")).to_contain_text("Standings source: Wikipedia")
            expect(page.locator('#overview-content [aria-label="All league standings"] tbody tr')).to_have_count(2)
            page.unroute("**/api/v1/league?competition=EL", unavailable_fixtures)

            standings_state = {"value": "stale"}
            def european_response(route):
                response = route.fetch()
                data = response.json()
                competition = next(
                    item for item in data["competitions"] if item["competition"]["code"] == "ECL"
                ) if "competitions" in data else data
                competition["standings_collection_status"]["freshness"] = standings_state["value"]
                competition["standings_collection_status"]["error_summary"] = "Wikipedia unavailable"
                if standings_state["value"] == "unavailable":
                    competition["standings"] = []
                    competition["collection_status"]["standings_status"] = "unavailable"
                    competition["matches"].append({
                        "home_team_id": 1,
                        "away_team_id": 999,
                        "home_team_name": "Arsenal",
                        "away_team_name": "Conference Opponent",
                    })
                route.fulfill(response=response, json=data)

            page.route("**/api/v1/league?competition=ECL", european_response)
            page.route("**/api/v1/league/all", european_response)
            page.locator("#competition-select").select_option("EL")
            page.locator("#competition-select").select_option("ECL")
            expect(page.locator("#overview-content")).to_contain_text("Wikipedia · stale")
            expect(page.locator("#overview-content")).to_contain_text("Wikipedia unavailable")
            page.locator("#favorite-nav").click()
            page.get_by_role("button", name="Table").click()
            conference_table = page.locator("#table-content article").filter(has_text="UEFA Conference League")
            expect(conference_table).to_contain_text("Wikipedia · stale")
            expect(conference_table).to_contain_text("Wikipedia unavailable")
            standings_state["value"] = "unavailable"
            page.get_by_role("button", name="Table").click()
            conference_table = page.locator("#table-content article").filter(has_text="UEFA Conference League")
            expect(conference_table).to_contain_text("Standings are unavailable")
            expect(conference_table).to_contain_text("Wikipedia unavailable")
            expect(conference_table.locator(".data-table")).to_have_count(0)
            page.unroute("**/api/v1/league?competition=ECL", european_response)
            page.unroute("**/api/v1/league/all", european_response)
            page.get_by_role("button", name="Overview").click()
            page.locator("#competition-select").select_option("FAC")
            expect(page.locator("#page-subtitle")).to_have_text("FA Cup")
            expect(page.locator("#competition-control #competition-select")).to_have_value("FAC")
            expect(page.locator("#overview-content")).to_contain_text("Season coverage unverified")
            expect(page.locator("#overview-content")).to_contain_text("Cup Opponent")
            page.locator("#favorite-nav").click()
            page.get_by_role("button", name="Matches").click()
            expect(page.locator("#competition-select")).to_have_value("FAC")
            expect(page.locator("#matches-content tbody tr")).to_have_count(2)
            expect(page.locator("#matches-content .favorite-match-row")).to_have_count(2)
            page.get_by_role("button", name="Table").click()
            expect(page.locator("#content h2")).to_have_text("Club standings")
            expect(page.locator("#table-content")).not_to_contain_text("FA Cup")
            assert_full_favorite_tables()

            page.reload(wait_until="networkidle")
            expect(page.locator("#shell")).to_be_visible()
            expect(page.locator("#favorite-nav")).to_be_visible()
            expect(page.locator("#favorite-nav")).to_have_text("Arsenal")
            page.get_by_role("button", name="Account").click()
            expect(page.locator("#favorite-team-select")).to_have_value("1")
            page.locator("#favorite-team-select").select_option("2")
            page.get_by_role("button", name="Save favourite team").click()
            expect(page.locator("#favorite-nav")).to_have_attribute("aria-label", "Aston Villa")
            page.locator("#favorite-nav").click()
            page.get_by_role("button", name="Squad").click()
            expect(page.locator("#squad-content")).to_contain_text("Squad data is unavailable for Aston Villa")
            expect(page.locator("#squad-content")).not_to_contain_text("Fixture Player")
            page.locator("#favorite-nav").click()
            page.get_by_role("button", name="Table").click()
            expect(page.locator("#table-content .table-wrap")).to_have_count(1)
            expect(page.locator("#table-content tbody tr")).to_have_count(20)
            expect(page.locator("#table-content tr.favorite-row")).to_contain_text("Aston Villa")
            expect(page.locator("#table-content .favorite-marker")).to_have_count(1)
            page.get_by_role("button", name="Account").click()
            page.locator("#favorite-team-select").select_option("")
            page.get_by_role("button", name="Save favourite team").click()
            expect(page.locator("#favorite-nav")).to_be_hidden()
            expect(page.locator("#favorite-subnav")).to_be_hidden()
        finally:
            browser.close()


def test_favorite_matches_scroll_threshold():
    username = f"scroll-{uuid4().hex[:10]}"
    password = f"password-{uuid4().hex}"
    base_url = os.getenv("SOCCER_BASE_URL", "http://127.0.0.1:8000")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 720})
        try:
            row_count = {"value": 40}

            def league_response(route):
                response = route.fetch()
                data = response.json()
                original = [
                    match for match in data["matches"]
                    if match["home_team_id"] == 1 or match["away_team_id"] == 1
                ]
                data["matches"] = [original[index % len(original)] for index in range(row_count["value"])]
                route.fulfill(response=response, json=data)

            page.route("**/api/v1/league", league_response)
            page.goto(base_url, wait_until="networkidle")
            page.locator("#signup-tab").click()
            page.locator("#signup-username").fill(username)
            page.locator("#signup-password").fill(password)
            page.locator("#signup-form").get_by_role("button", name="Create account").click()
            expect(page.locator("#shell")).to_be_visible()
            page.get_by_role("button", name="Account").click()
            page.locator("#favorite-team-select").select_option("1")
            page.get_by_role("button", name="Save favourite team").click()
            page.locator("#favorite-nav").click()
            for count in (40, 41):
                row_count["value"] = count
                page.get_by_role("button", name="Matches").click()
                region = page.locator("#matches-content .table-wrap")
                expect(region.locator("tbody tr")).to_have_count(count)
                is_scrollable = region.evaluate("(element) => element.scrollHeight > element.clientHeight + 1")
                assert is_scrollable is (count > 40), f"Matches with {count} rows"
        finally:
            browser.close()


def test_timezone_selection_formats_timestamps_and_persists():
    username = f"timezone-{uuid4().hex[:10]}"
    password = f"password-{uuid4().hex}"
    base_url = os.getenv("SOCCER_BASE_URL", "http://127.0.0.1:8000")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        try:
            def league_response(route):
                response = route.fetch()
                data = response.json()
                finished = [match for match in data["matches"] if match["status"] == "FINISHED"]
                for index, match in enumerate(finished[:-1]):
                    match["utc_date"] = f"2026-03-07T06:{index:02d}:00Z"
                finished[-1]["utc_date"] = "2026-03-08T06:30:00Z"
                upcoming = [
                    match
                    for match in data["matches"]
                    if match["status"] in {"TIMED", "SCHEDULED"}
                ]
                for index, match in enumerate(upcoming):
                    match["utc_date"] = f"2026-03-08T07:{30 + index:02d}:00Z"
                data["collection_status"]["last_updated"] = "2026-03-08T07:30:00Z"
                route.fulfill(response=response, json=data)

            page.route("**/api/v1/league", league_response)
            page.goto(base_url, wait_until="networkidle")
            page.locator("#signup-tab").click()
            page.locator("#signup-username").fill(username)
            page.locator("#signup-password").fill(password)
            page.locator("#signup-form").get_by_role("button", name="Create account").click()
            expect(page.locator("#shell")).to_be_visible()

            page.get_by_role("button", name="Account").click()
            timezone_select = page.locator("#timezone-select")
            expect(timezone_select).to_have_value("UTC")
            timezone_select.select_option("Asia/Kolkata")
            page.get_by_role("button", name="Save timezone").click()
            expect(page.locator("#timezone-status")).to_contain_text("Asia/Kolkata")
            page.get_by_role("button", name="Overview").click()

            expected_kolkata = page.evaluate(
                """new Intl.DateTimeFormat(undefined, {
                    weekday: "short", year: "numeric", month: "short", day: "numeric", hour: "numeric",
                    minute: "2-digit", timeZone: "Asia/Kolkata", timeZoneName: "short"
                }).format(new Date("2026-03-08T06:30:00Z"))"""
            )
            recent = page.locator("#overview-content .panel").filter(has_text="Recent results")
            expect(recent.locator("tbody tr").first.locator("td").first).to_have_text(expected_kolkata)
            expect(page.locator("#overview-content")).to_contain_text("Kickoff (Asia/Kolkata)")

            page.get_by_role("button", name="Account").click()
            timezone_select = page.locator("#timezone-select")
            timezone_select.select_option("America/New_York")
            page.get_by_role("button", name="Save timezone").click()
            expect(page.locator("#timezone-status")).to_contain_text("America/New_York")
            page.get_by_role("button", name="Overview").click()

            expected_before_dst = page.evaluate(
                """new Intl.DateTimeFormat(undefined, {
                    weekday: "short", year: "numeric", month: "short", day: "numeric", hour: "numeric",
                    minute: "2-digit", timeZone: "America/New_York", timeZoneName: "short"
                }).format(new Date("2026-03-08T06:30:00Z"))"""
            )
            expected_after_dst = page.evaluate(
                """new Intl.DateTimeFormat(undefined, {
                    weekday: "short", year: "numeric", month: "short", day: "numeric", hour: "numeric",
                    minute: "2-digit", timeZone: "America/New_York", timeZoneName: "short"
                }).format(new Date("2026-03-08T07:30:00Z"))"""
            )
            recent = page.locator("#overview-content .panel").filter(has_text="Recent results")
            upcoming = page.locator("#overview-content .panel").filter(has_text="Upcoming fixtures")
            expect(recent.locator("tbody tr").first.locator("td").first).to_have_text(expected_before_dst)
            expect(upcoming.locator("tbody tr").first.locator("td").first).to_have_text(expected_after_dst)
            expect(page.locator("#overview-content")).to_contain_text("Kickoff (America/New_York)")

            page.reload(wait_until="networkidle")
            expect(page.locator("#shell")).to_be_visible()
            expect(page.locator("#overview-content")).to_contain_text("Kickoff (America/New_York)")
            page.get_by_role("button", name="Account").click()
            expect(page.locator("#timezone-select")).to_have_value("America/New_York")
        finally:
            browser.close()


def test_refreshed_dashboard_navigation_results_and_standings():
    username = f"redesign-{uuid4().hex[:10]}"
    password = f"password-{uuid4().hex}"
    base_url = os.getenv("SOCCER_BASE_URL", "http://127.0.0.1:8000")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 390, "height": 844})
        try:
            def league_response(route):
                response = route.fetch()
                data = response.json()
                finished = [match for match in data["matches"] if match["status"] == "FINISHED"]
                for match, (home, away, basis) in zip(finished, [
                    (3, 0, "score"), (1, 2, "score"), (1, 1, "score"),
                    (1, 1, "unknown"), (None, 0, "score"),
                ]):
                    match.update(home_score=home, away_score=away, result_basis=basis)
                data["matches"] = finished[:5] + [
                    match for match in data["matches"] if match["status"] != "FINISHED"
                ]
                route.fulfill(response=response, json=data)

            page.route("**/api/v1/league", league_response)
            page.goto(base_url, wait_until="networkidle")
            for viewport in ({"width": 390, "height": 844}, {"width": 1280, "height": 800}):
                page.set_viewport_size(viewport)
                auth = page.locator("#auth-layout")
                expect(auth).to_have_css("background-image", re.compile("stadium.jpg"))
                expect(auth).to_have_css("background-size", "cover, cover")
                expect(auth).to_have_css("background-repeat", "no-repeat, no-repeat")
                assert page.evaluate("""async () => {
                    const image = new Image();
                    image.src = '/static/stadium.jpg';
                    await image.decode();
                    return image.naturalWidth > 0;
                }""")
            page.set_viewport_size({"width": 390, "height": 844})
            image = page.request.get(f"{base_url}/static/stadium.jpg")
            assert image.status == 200 and image.headers["content-type"].startswith("image/jpeg")
            page.locator("#signup-tab").click()
            page.locator("#signup-username").fill(username)
            page.locator("#signup-password").fill(password)
            page.locator("#signup-form").get_by_role("button", name="Create account").click()

            expect(page.locator(".brand")).to_contain_text("Track your football club")
            expect(page.locator('[data-view="home"]')).to_have_attribute("aria-current", "page")
            expect(page.locator("#account-subnav")).to_be_hidden()
            expect(page.locator("#competition-control #competition-select")).to_be_visible()
            expect(page.locator(".cards")).not_to_contain_text("Current matchday")
            expect(page.locator(".cards")).not_to_contain_text("Teams")
            recent = page.locator('[aria-label="Overview recent results"]')
            expect(recent.locator(".result-win")).to_have_count(2)
            expect(recent.locator(".result-loss")).to_have_count(2)
            expect(recent.locator(".result-draw")).to_have_count(2)
            expect(recent.locator("tbody tr").filter(has_text="Test Ground 4").locator(".result-label")).to_have_count(0)
            expect(recent.locator("tbody tr").filter(has_text="Test Ground 5").locator(".result-label")).to_have_count(0)
            expect(recent.locator(".result-win").first).to_contain_text("(win)")
            expect(page.locator('[aria-label="Overview upcoming fixtures"] .result-label')).to_have_count(0)

            page.get_by_role("button", name="Account").click()
            expect(page.locator('[data-view="password"]')).to_have_attribute("aria-expanded", "true")
            expect(page.locator("#account-subnav")).to_be_visible()
            for label, section in (("Favourite team", "account-favorite"), ("Timezone", "account-timezone"), ("Password", "account-password")):
                page.locator("#account-subnav").get_by_role("button", name=label, exact=True).click()
                expect(page.locator(f"#{section}")).to_be_focused()
            page.locator("#favorite-team-select").select_option("2")
            page.get_by_role("button", name="Save favourite team").click()
            page.locator("#favorite-nav").click()
            expect(page.locator("#account-subnav")).to_be_hidden()
            expect(page.locator("#favorite-content h3", has_text="Premier League")).to_have_count(1)
            for name in ("FA Cup", "UEFA Champions League", "UEFA Europa League", "UEFA Conference League"):
                expect(page.locator("#favorite-content h3", has_text=name)).to_have_count(0)

            page.get_by_role("button", name="Overview").click()
            page.locator("#competition-select").select_option("FAC")
            page.locator("#favorite-nav").click()
            page.get_by_role("button", name="Matches").click()
            expect(page.locator("#competition-select")).to_have_value("FAC")
            page.get_by_role("button", name="Overview").click()
            expect(page.locator("#competition-control #competition-select")).to_have_value("FAC")
        finally:
            browser.close()
