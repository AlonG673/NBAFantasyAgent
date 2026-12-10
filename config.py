import os
from datetime import date, datetime, timedelta
from dotenv import load_dotenv

load_dotenv()

ACTIVE_SLOTS: list[str] = ["C", "G", "G", "F", "F", "UT"]
COUNTING_CATS: list[str] = ["PTS", "REB", "AST", "STL", "BLK", "3PM"]
ALL_NINE_CATS: list[str] = ["PTS", "REB", "AST", "STL", "BLK", "3PM", "FG%", "FT%", "TO"]

DEFAULT_CAT_WEIGHTS: dict[str, float] = {
    "PTS": 1.0,
    "REB": 1.2,
    "AST": 1.5,
    "STL": 3.0,
    "BLK": 3.0,
    "3PM": 1.5,
    "FG%": 50.0,
    "FT%": 40.0,
    "TO": 1.0,
}

NBA_SLATE_SHIFT_HOURS: int = 12


def _require_env(key: str) -> str:
    val = os.environ.get(key, "").strip()
    if not val:
        raise ValueError(f"Missing required environment variable in .env: {key}")
    return val


def get_gemini_api_key() -> str | None:
    """Returns configured Gemini API key if available, else None."""
    for key in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        val = os.environ.get(key, "").strip()
        if val:
            return val
    return None


def load_espn_config() -> dict:
    league_id = int(_require_env("ESPN_LEAGUE_ID"))
    year = int(os.environ.get("ESPN_YEAR", "2027").strip() or "2027")
    my_team_id = int(_require_env("MY_TEAM_ID"))
    espn_s2 = _require_env("ESPN_S2")
    swid = _require_env("SWID")

    return {
        "league_id": league_id,
        "year": year,
        "my_team_id": my_team_id,
        "espn_s2": espn_s2,
        "swid": swid,
    }


def get_nba_slate_date(dt: datetime) -> date:
    """Maps ESPN game timestamp to the corresponding NBA slate date."""
    return (dt - timedelta(hours=NBA_SLATE_SHIFT_HOURS)).date()


def get_current_slate_date(now: datetime | None = None) -> date:
    """Returns the active NBA slate date for the given or current local time."""
    ref = now if now is not None else datetime.now()
    return (ref - timedelta(hours=NBA_SLATE_SHIFT_HOURS)).date()