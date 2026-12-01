import argparse
import json
import time

from app.core.config import get_settings
from app.core import champions_standings, sportsdb, wikipedia_standings
from app.core.football_data import (
    DEFAULT_REFRESH_INTERVAL_SECONDS,
    collect_league,
    has_recent_success,
    has_successful_collection,
    initialize_league_database,
)


def run(run_once: bool = False) -> None:
    settings = get_settings()
    if settings.data_collection_mode not in {"once", "daily"}:
        raise ValueError("DATA_COLLECTION_MODE must be 'once' or 'daily'")
    initialize_league_database()
    sportsdb.initialize_sportsdb_database()
    if run_once:
        print(json.dumps(collect_league(), sort_keys=True))
        print(json.dumps(sportsdb.collect_all(), sort_keys=True))
        print(json.dumps(champions_standings.collect(), sort_keys=True))
        for code in wikipedia_standings.COMPETITIONS:
            print(json.dumps(wikipedia_standings.collect(code), sort_keys=True))
        return
    if settings.data_collection_mode == "once":
        if not has_successful_collection():
            print(json.dumps(collect_league(), sort_keys=True))
        if not sportsdb.has_recent_success():
            print(json.dumps(sportsdb.collect_all(), sort_keys=True))
        deferred = False
        if not champions_standings.has_recent_success():
            result = champions_standings.collect()
            print(json.dumps(result, sort_keys=True))
            deferred = "deferred" in result.get("error_summary", "")
        for code in wikipedia_standings.COMPETITIONS:
            if not wikipedia_standings.has_recent_success(code):
                print(json.dumps(wikipedia_standings.collect(code), sort_keys=True))
        while True:
            time.sleep(60 * 60)
            if deferred:
                result = champions_standings.collect()
                print(json.dumps(result, sort_keys=True))
                deferred = "deferred" in result.get("error_summary", "")
    while True:
        if not has_recent_success():
            print(json.dumps(collect_league(), sort_keys=True))
        if not sportsdb.has_recent_success():
            print(json.dumps(sportsdb.collect_all(), sort_keys=True))
        if not champions_standings.has_recent_success():
            print(json.dumps(champions_standings.collect(), sort_keys=True))
        for code in wikipedia_standings.COMPETITIONS:
            if not wikipedia_standings.has_recent_success(code):
                print(json.dumps(wikipedia_standings.collect(code), sort_keys=True))
        time.sleep(DEFAULT_REFRESH_INTERVAL_SECONDS)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-once", action="store_true")
    run(parser.parse_args().run_once)
