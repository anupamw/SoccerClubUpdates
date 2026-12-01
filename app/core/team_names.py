import re


def normalize_team_name(name: str) -> str:
    value = name.casefold().replace("&", " and ").strip()
    value = re.sub(r"\s+(?:fc|afc)$", "", value)
    return " ".join(value.split())
