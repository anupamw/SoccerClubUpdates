# Soccer Club Updates

A Dockerized Python/FastAPI soccer dashboard. Premier League data and Champions League league-phase standings come from football-data.org; Europa League and Conference League league-phase standings come from Wikipedia; Champions League, Europa League, Conference League, FA Cup and EFL Cup schedules come from the paid TheSportsDB API. Data is served from the app's persistent SQLite database.

## Run

```sh
docker compose up --build --detach --wait api
```

Open `http://localhost:8000/`. Create an account or use the demo login `fan` / `change-me`.

## League data

- The collector uses the competition, teams, standings, and matches bulk endpoints (four calls per successful refresh, plus any bounded retries) for the configured competition and current season.
- Provider data and account data share the persistent SQLite database at `DATABASE_PATH`; API reads use this local cache and never call football-data.org.
- Collection starts in `once` mode by default. `daily` mode refreshes on startup and every four hours.
- A transactionally reserved, persisted SQLite call ledger enforces a maximum of nine provider calls in every rolling hour, including retries, concurrent collectors, and restarts. A process lock coalesces overlapping refreshes.
- Freshness, sanitized sync outcomes, last-updated time, and remaining call budget are shown on the data-backed views. Cached records remain readable after collection errors.
- Overview uses league-wide data. Matches is nested under the favourite club and shows only that club's fixtures/results. Table shows the complete standings for every supported competition where the favourite has a matching standing, with the club highlighted; knockout cups without league tables are excluded. Squad remains club-specific. News is nested there as a placeholder and remains outside this data integration.
- The competition selector covers all six competitions. Favourite-team results and fixtures combine mapped matches across competitions; the current season lists are not limited to 10.
- Favourite-team standings are shown only when the team has a mapped row. Recent results use win, loss and draw labels and colours when the outcome is reliable; ambiguous shoot-outs or missing scores remain neutral.
- TheSportsDB schedules use the V2 competition-season endpoint. Coverage is unverified even when a request succeeds and is marked partial when the documented 3,000-result limit is reached. Knockout-only cups do not have a league table.
- TheSportsDB and football-data.org have separate persistent rate budgets; the former is conservatively limited to 30 requests per rolling minute. Provider team IDs are matched to Premier League teams only when normalized names identify a single team. Unmatched teams are not linked to favourites, so favourite coverage may be incomplete.
- Squad snapshots use TheSportsDB's league team list and player endpoint, shared request ledger, and a lower squad limit to leave capacity for fixtures. Ambiguous mappings and invalid or unexpectedly reduced responses are not used; failures retain the previous same-club snapshot. Staff and retired players are excluded, unknown statuses are shown separately, and provider coverage and transfer accuracy remain unverified.
- Champions League standings are collected independently using the same football-data.org request budget as Premier League data. The collector checks the competition, season, stage, positions and participant list before saving a snapshot; provider participant coverage itself cannot be independently guaranteed. Failures retain the last good same-season snapshot and show its source and freshness. A different TheSportsDB season is never combined with that table.
- Wikipedia league-phase standings for Europa League and Conference League are collected separately through the MediaWiki API. Only a structurally valid 36-team table for the current season is saved; accuracy and update speed are not guaranteed. The UI links to the source and shows its last retrieval and independent freshness. Failed refreshes retain the last valid same-season snapshot; different seasons are never combined. Wikipedia content is subject to its [reuse terms](https://en.wikipedia.org/wiki/Wikipedia:Reusing_Wikipedia_content).
- football-data.org Free includes Premier League fixtures and league tables; goal scorers are not included in Free, so the collector does not request or require paid-tier event data. The normalized event schema retains source minute, period, and timestamp precision if a supported source is added later.

## Account and favourite team

Signed-in users can open Account in the navigation and choose a favourite team from the cached league teams. The Account submenu also links to timezone and password settings. The preference is stored per authenticated username in the account database; the Overview highlights that team's standings row. The favourite-club navigation contains Matches, News, Squad and Table: Matches shows only fixtures/results involving the favourite, while Table shows the full standings tables for supported competitions where the favourite has a matching standing. Competitions without league standings, such as knockout cups, are excluded; stale and unavailable source status remains visible. The News item remains a placeholder. These club views are hidden when no favourite is configured. The API exposes the saved `favorite_team_id` through `GET /auth/account` and accepts `PATCH /auth/account` with a `favorite_team_id` to set it or `null` to clear it. A team must exist in the current cached league snapshot; saving preferences does not call football-data.org.

The Squad item appears beneath the favourite club and shows only that club's cached roster. Changing the favourite in Account changes the squad; no squad is shown without a favourite.

Users can also select an IANA timezone on the Account page. Known UTC kickoff and data update timestamps are converted to the saved timezone for display. TheSportsDB timestamps lacking an explicit offset are shown as provider times with an unverified-timezone warning rather than being assumed to be UTC. Existing accounts default to UTC. The authenticated `GET /auth/timezones` endpoint supplies selector choices; `GET /auth/account` exposes `timezone_name`, and a partial `PATCH /auth/account` update accepts a valid IANA timezone name or `null` to reset it to UTC.

## Local provider configuration

Compose reads a local `.env` file automatically. Copy the example and add your football-data.org token locally; do not share the token or commit `.env`:

```sh
test -e .env || cp .env.example .env
```

Set `FOOTBALL_DATA_API_TOKEN` in `.env`. Optional non-secret settings are `FOOTBALL_DATA_BASE_URL`, `FOOTBALL_DATA_COMPETITION_CODE`, and `DATA_COLLECTION_MODE=once|daily`. The collector records a sanitized unavailable status if the token is not configured. Do not print or paste the token into logs or issue content.

Add `THESPORTSDB_API_KEY` to the same local `.env` for paid TheSportsDB access. Compose passes it only to the collector; never commit or share the key. Recreate the collector after editing `.env`. A missing key is reported as an unavailable collection, without exposing its value.

Set `WIKIMEDIA_USER_AGENT` to identify the application and provide a contact URL or address for Wikimedia API operators. The default uses this project's issue tracker; deployments should use their own contact information. See [MediaWiki API etiquette](https://www.mediawiki.org/wiki/API:Etiquette).

The collector runs as a Compose dependency of the API. In `once` mode, it makes the initial request once after a successful collection and remains idle; after adding a token to an already-running setup, run `docker compose run --rm collector python -m app.collector --run-once` to retry. In `daily` mode, its long-running service refreshes every four hours and skips a refresh when a successful collection is still within that interval.

## Test

```sh
docker compose run --rm test
docker compose run --rm browser-test
```

GitHub Actions runs both suites on pull requests and pushes to `main`.

## API

```sh
curl http://localhost:8000/health/live
curl http://localhost:8000/api/v1/clubs
curl http://localhost:8000/api/v1/club/feed
curl http://localhost:8000/api/v1/clubs/1/squad
curl http://localhost:8000/api/v1/league
curl http://localhost:8000/api/v1/league/matches
curl http://localhost:8000/api/v1/league/standings
curl http://localhost:8000/api/v1/league/competitions
curl 'http://localhost:8000/api/v1/league?competition=CL'
curl http://localhost:8000/api/v1/debugstats
```

## Configuration

Use a strong `JWT_SECRET` outside local development. The account/league database and API statistics database use separate Compose named volumes.
