from fastapi import APIRouter, HTTPException

from app.core.football_data import get_league_data
from app.core import sportsdb


router = APIRouter(prefix="/api/v1/league", tags=["league"])


@router.get("/competitions")
def competitions() -> dict:
    return {"competitions": [{"code": "PL", "name": "Premier League"}] + [
        {"code": code, "name": name} for code, (_, name, _) in sportsdb.COMPETITIONS.items()
    ]}


@router.get("/all")
def all_competitions() -> dict:
    return {"competitions": [get_league_data()] + [
        sportsdb.get_competition(code) for code in sportsdb.COMPETITIONS
    ]}


@router.get("")
def league(competition: str = "PL") -> dict:
    if competition == "PL":
        return get_league_data()
    if competition not in sportsdb.COMPETITIONS:
        raise HTTPException(status_code=404, detail="Unknown competition")
    return sportsdb.get_competition(competition)


@router.get("/matches")
def matches(competition: str = "PL") -> dict:
    data = league(competition)
    return {
        "competition": data["competition"],
        "season": data["season"],
        "matches": data["matches"],
        "collection_status": data["collection_status"],
    }


@router.get("/standings")
def standings(competition: str = "PL") -> dict:
    data = league(competition)
    return {
        "competition": data["competition"],
        "season": data["season"],
        "standings": data["standings"],
        "collection_status": data["collection_status"],
        "standings_collection_status": data.get("standings_collection_status"),
    }
