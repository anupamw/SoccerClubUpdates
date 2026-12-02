import json
from contextlib import closing
from datetime import UTC, datetime, timedelta

from app.core.football_data import _connect, _finish_sync_run, _new_sync_run, _persist_snapshot, initialize_league_database
from app.core.sportsdb import initialize_sportsdb_database
from app.core.squads import initialize as initialize_squads
from app.core.champions_standings import initialize as initialize_champions_standings
from app.core.wikipedia_standings import initialize as initialize_wikipedia_standings


def seed() -> None:
    initialize_league_database()
    team_names = [
        "Arsenal",
        "Aston Villa",
        "Bournemouth",
        "Brentford",
        "Brighton & Hove Albion",
        "Burnley",
        "Chelsea",
        "Crystal Palace",
        "Everton",
        "Fulham",
        "Leeds United",
        "Liverpool",
        "Manchester City",
        "Manchester United",
        "Newcastle United",
        "Nottingham Forest",
        "Sunderland",
        "Tottenham Hotspur",
        "West Ham United",
        "Wolverhampton Wanderers",
    ]
    teams = [
        {
            "id": team_id,
            "name": name,
            "short_name": name,
            "tla": name[:3].upper(),
            "crest": "https://example.test/arsenal.svg" if team_id == 1 else None,
        }
        for team_id, name in enumerate(team_names, start=1)
    ]
    standings = [
        {
            "team_id": team["id"],
            "position": position,
            "played_games": 10,
            "won": max(0, 10 - position // 2),
            "draw": 2,
            "lost": position // 2,
            "points": 30 - position,
            "goals_for": 30 - position,
            "goals_against": position,
            "goal_difference": 30 - (2 * position),
            "form": "W,W,D,L,W",
        }
        for position, team in enumerate(teams, start=1)
    ]
    now = datetime.now(UTC)
    matches = []
    for index in range(11):
        kickoff = now - timedelta(days=12 - index)
        opponent = teams[13] if index == 10 else teams[(index % 19) + 1]
        matches.append(
            {
                "id": 9000 + index,
                "competition_id": 2021,
                "season_id": 2026,
                "matchday": 10 + index,
                "utc_date": kickoff.isoformat(),
                "status": "FINISHED",
                "home_team_id": teams[0]["id"],
                "home_team_name": teams[0]["name"],
                "away_team_id": opponent["id"],
                "away_team_name": opponent["name"],
                "venue": f"Test Ground {index + 1}",
                "home_score": 2,
                "away_score": 1,
                "last_updated": now.isoformat(),
                "events": [],
            }
        )
    matches.append(
        {
            "id": 9011,
            "competition_id": 2021,
            "season_id": 2026,
            "matchday": 22,
            "utc_date": (now - timedelta(days=13)).isoformat(),
            "status": "FINISHED",
            "home_team_id": teams[1]["id"],
            "home_team_name": teams[1]["name"],
            "away_team_id": teams[2]["id"],
            "away_team_name": teams[2]["name"],
            "venue": "Unrelated Test Ground",
            "home_score": 0,
            "away_score": 0,
            "last_updated": now.isoformat(),
            "events": [],
        }
    )
    for index in range(11):
        matches.append(
            {
                "id": 9100 + index,
                "competition_id": 2021,
                "season_id": 2026,
                "matchday": 23 + index,
                "utc_date": (now + timedelta(days=index + 1)).isoformat(),
                "status": "SCHEDULED",
                "home_team_id": teams[0]["id"],
                "home_team_name": teams[0]["name"],
                "away_team_id": teams[(index % 19) + 1]["id"],
                "away_team_name": teams[(index % 19) + 1]["name"],
                "venue": f"Future Test Ground {index + 1}",
                "home_score": None,
                "away_score": None,
                "last_updated": now.isoformat(),
                "events": [],
            }
        )
    matches.append(
        {
            "id": 9111,
            "competition_id": 2021,
            "season_id": 2026,
            "matchday": 34,
            "utc_date": (now + timedelta(days=12)).isoformat(),
            "status": "SCHEDULED",
            "home_team_id": teams[1]["id"],
            "home_team_name": teams[1]["name"],
            "away_team_id": teams[2]["id"],
            "away_team_name": teams[2]["name"],
            "venue": "Unrelated Future Ground",
            "home_score": None,
            "away_score": None,
            "last_updated": now.isoformat(),
            "events": [],
        }
    )
    competition = {
        "id": 2021,
        "code": "PL",
        "name": "Premier League",
        "emblem": None,
        "area": "England",
        "season": {
            "id": 2026,
            "start_date": "2026-08-01",
            "end_date": "2027-05-31",
            "current_matchday": 20,
            "winner_name": None,
        },
    }
    _persist_snapshot(competition, teams, standings, matches)
    run_id, _ = _new_sync_run()
    _finish_sync_run(run_id, "success", 52)
    initialize_sportsdb_database()
    initialize_squads()
    initialize_champions_standings()
    initialize_wikipedia_standings()
    with closing(_connect()) as connection, connection:
        connection.execute(
            "INSERT OR REPLACE INTO squad_sync VALUES (?, ?, ?, ?, ?, ?)",
            (1, "133604", now.isoformat(), now.isoformat(), "success", None),
        )
        connection.execute(
            "INSERT OR REPLACE INTO squad_snapshots VALUES (?, ?, ?, ?)",
            (1, "133604", now.isoformat(), json.dumps([
                {"id": "1", "name": "Fixture Player", "position": "Forward",
                 "number": "7", "nationality": "England", "status": "active"},
                {"id": "2", "name": "Unverified Player", "position": None,
                 "number": None, "nationality": None, "status": "unverified"},
            ])),
        )
        connection.execute("INSERT OR REPLACE INTO sportsdb_team_map VALUES ('133604', 1)")
        connection.execute(
            "INSERT OR REPLACE INTO sportsdb_sync VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("FAC", "2026-2027", now.isoformat(), now.isoformat(), "success", None, "not_applicable"),
        )
        for index, status in enumerate(("FT", "NS")):
            event = {
                "idEvent": str(3000 + index), "idHomeTeam": "133604",
                "strHomeTeam": "Arsenal", "idAwayTeam": "999",
                "strAwayTeam": "Cup Opponent", "strStatus": status,
                "strTimestamp": (now + timedelta(days=index * 2 - 1)).isoformat(),
            }
            connection.execute(
                "INSERT OR REPLACE INTO sportsdb_matches VALUES (?, ?, ?, ?)",
                (event["idEvent"], "FAC", "2026-2027", json.dumps(event)),
            )
        connection.execute(
            "INSERT OR REPLACE INTO sportsdb_sync VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("CL", "2026-2027", now.isoformat(), now.isoformat(), "success", None, "unavailable"),
        )
        connection.execute("INSERT OR REPLACE INTO champions_current_season VALUES (1, '2026-2027')")
        connection.execute(
            "INSERT OR REPLACE INTO champions_standings VALUES (?, ?, ?, ?, ?)",
            ("2026-2027", 123, "LEAGUE_STAGE", now.isoformat(), json.dumps([
                {"team_id": 1, "team_name": "Arsenal", "position": 1, "played_games": 4,
                 "won": 3, "draw": 1, "lost": 0, "points": 10, "goal_difference": 7},
                {"team_id": 999, "team_name": "European Opponent", "position": 2, "played_games": 4,
                 "won": 2, "draw": 1, "lost": 1, "points": 7, "goal_difference": 3},
            ])),
        )
        connection.execute(
            "INSERT OR REPLACE INTO sync_runs (id, dataset, started_at, completed_at, status, record_count) VALUES (?, ?, ?, ?, ?, ?)",
            ("browser-cl", "champions-league-standings", now.isoformat(), now.isoformat(), "success", 2),
        )
        for code, name in (("EL", "Europa"), ("ECL", "Conference")):
            connection.execute(
                "INSERT OR REPLACE INTO sportsdb_sync VALUES (?, ?, ?, ?, ?, ?, ?)",
                (code, "2026-2027", now.isoformat(), now.isoformat(), "success", None, "unavailable"),
            )
            rows = [
                {"team_name": "Arsenal", "position": 1, "played_games": 4, "won": 3,
                 "draw": 1, "lost": 0, "points": 10, "goal_difference": 7},
                {"team_name": f"{name} Opponent", "position": 2, "played_games": 4,
                 "won": 2, "draw": 1, "lost": 1, "points": 7, "goal_difference": 3},
            ]
            connection.execute(
                "INSERT OR REPLACE INTO wikipedia_standings VALUES (?, ?, ?, ?, ?, ?)",
                (code, "2026-2027", f"https://en.wikipedia.org/wiki/{name}_League",
                 123, now.isoformat(), json.dumps(rows)),
            )
            connection.execute(
                "INSERT OR REPLACE INTO sync_runs (id, dataset, started_at, completed_at, status, record_count) VALUES (?, ?, ?, ?, ?, ?)",
                (f"browser-{code}", f"wikipedia-standings-{code}", now.isoformat(), now.isoformat(), "success", len(rows)),
            )


if __name__ == "__main__":
    seed()
