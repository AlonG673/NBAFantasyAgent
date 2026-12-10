from datetime import date, datetime, timedelta
from config import ALL_NINE_CATS, DEFAULT_CAT_WEIGHTS, get_nba_slate_date

OPP_DEFENSE_PROFILES: dict[str, dict[str, float]] = {
    "ATL": {"pts_allowed": 113.6, "reb_allowed": 45.9, "drtg": 109.6, "pace": 102.4},
    "BKN": {"pts_allowed": 120.3, "reb_allowed": 41.6, "drtg": 120.9, "pace": 99.1},
    "BOS": {"pts_allowed": 102.9, "reb_allowed": 44.1, "drtg": 107.8, "pace": 96.8},
    "CHA": {"pts_allowed": 115.0, "reb_allowed": 45.2, "drtg": 116.0, "pace": 99.6},
    "CHI": {"pts_allowed": 123.6, "reb_allowed": 46.4, "drtg": 119.1, "pace": 102.8},
    "CLE": {"pts_allowed": 116.8, "reb_allowed": 44.2, "drtg": 118.0, "pace": 99.8},
    "DAL": {"pts_allowed": 113.0, "reb_allowed": 43.8, "drtg": 113.8, "pace": 99.4},
    "DEN": {"pts_allowed": 115.5, "reb_allowed": 44.1, "drtg": 116.8, "pace": 98.9},
    "DET": {"pts_allowed": 107.2, "reb_allowed": 45.5, "drtg": 109.5, "pace": 98.2},
    "GSW": {"pts_allowed": 112.2, "reb_allowed": 43.5, "drtg": 112.9, "pace": 100.3},
    "HOU": {"pts_allowed": 110.2, "reb_allowed": 39.2, "drtg": 112.8, "pace": 98.6},
    "IND": {"pts_allowed": 117.0, "reb_allowed": 44.0, "drtg": 116.5, "pace": 102.1},
    "LAC": {"pts_allowed": 117.5, "reb_allowed": 44.1, "drtg": 117.7, "pace": 97.9},
    "LAL": {"pts_allowed": 112.7, "reb_allowed": 42.2, "drtg": 112.4, "pace": 100.1},
    "MEM": {"pts_allowed": 114.2, "reb_allowed": 44.3, "drtg": 114.0, "pace": 102.2},
    "MIA": {"pts_allowed": 119.4, "reb_allowed": 44.8, "drtg": 116.4, "pace": 97.2},
    "MIL": {"pts_allowed": 121.1, "reb_allowed": 47.4, "drtg": 120.5, "pace": 100.4},
    "MIN": {"pts_allowed": 105.8, "reb_allowed": 42.4, "drtg": 105.4, "pace": 97.6},
    "NOP": {"pts_allowed": 122.5, "reb_allowed": 44.9, "drtg": 119.2, "pace": 99.9},
    "NYK": {"pts_allowed": 103.2, "reb_allowed": 40.7, "drtg": 109.8, "pace": 96.4},
    "OKC": {"pts_allowed": 110.4, "reb_allowed": 44.8, "drtg": 112.5, "pace": 100.2},
    "ORL": {"pts_allowed": 107.8, "reb_allowed": 42.5, "drtg": 109.0, "pace": 96.9},
    "PHI": {"pts_allowed": 113.4, "reb_allowed": 45.4, "drtg": 114.6, "pace": 98.4},
    "PHL": {"pts_allowed": 113.4, "reb_allowed": 45.4, "drtg": 114.6, "pace": 98.4},
    "PHO": {"pts_allowed": 114.8, "reb_allowed": 43.7, "drtg": 115.2, "pace": 99.5},
    "PHX": {"pts_allowed": 114.8, "reb_allowed": 43.7, "drtg": 115.2, "pace": 99.5},
    "POR": {"pts_allowed": 110.4, "reb_allowed": 41.5, "drtg": 110.4, "pace": 99.7},
    "SAC": {"pts_allowed": 119.4, "reb_allowed": 43.6, "drtg": 120.7, "pace": 101.3},
    "SAS": {"pts_allowed": 105.4, "reb_allowed": 42.9, "drtg": 107.1, "pace": 99.8},
    "TOR": {"pts_allowed": 115.8, "reb_allowed": 44.6, "drtg": 115.9, "pace": 99.4},
    "UTA": {"pts_allowed": 119.0, "reb_allowed": 45.6, "drtg": 118.8, "pace": 101.1},
    "WAS": {"pts_allowed": 116.2, "reb_allowed": 46.8, "drtg": 117.5, "pace": 101.8},
}


def extract_stat_value(entry) -> float | None:
    """Extracts a float from either a numeric ESPN stat value or a {'value': x} dict."""
    if isinstance(entry, dict):
        val = entry.get("value")
        return float(val) if isinstance(val, (int, float)) else None
    if isinstance(entry, (int, float)):
        return float(entry)
    return None


def get_game_on_date(player, target_date: date) -> dict | None:
    """Returns {'team': opp, 'date': datetime} if player has a game on target_date."""
    schedule = getattr(player, "schedule", None) or {}
    for game in schedule.values():
        if not isinstance(game, dict):
            continue
        game_dt = game.get("date")
        if isinstance(game_dt, datetime) and get_nba_slate_date(game_dt) == target_date:
            return game
    return None


def get_opponent_on_date(player, target_date: date) -> str | None:
    game = get_game_on_date(player, target_date)
    return game.get("team") if game else None


def is_back_to_back(player, target_date: date) -> bool:
    """Returns True if player also has a scheduled game on the previous slate day."""
    return get_game_on_date(player, target_date - timedelta(days=1)) is not None


def get_matchup_multiplier(opp_team: str | None) -> float:
    if not opp_team or opp_team not in OPP_DEFENSE_PROFILES:
        return 1.0
    prof = OPP_DEFENSE_PROFILES[opp_team]
    pts_ratio = prof["pts_allowed"] / 113.5
    drtg_ratio = prof["drtg"] / 114.5
    pace_ratio = prof.get("pace", 99.5) / 99.5
    raw_mult = 0.45 * pts_ratio + 0.35 * drtg_ratio + 0.20 * pace_ratio
    return max(0.90, min(1.12, round(raw_mult, 4)))


def count_remaining_games_in_week(player, slate_date: date, days_ahead: int = 6) -> int:
    schedule = getattr(player, "schedule", None) or {}
    count = 0
    for game in schedule.values():
        if not isinstance(game, dict):
            continue
        game_dt = game.get("date")
        if isinstance(game_dt, datetime):
            g_date = get_nba_slate_date(game_dt)
            delta_days = (g_date - slate_date).days
            if 0 <= delta_days <= days_ahead:
                count += 1
    return count


def compute_dynamic_category_weights(box_scores: list, my_team_id: int) -> dict[str, float]:
    """Boosts weights for close categories in the live matchup box score."""
    weights = dict(DEFAULT_CAT_WEIGHTS)
    if not box_scores:
        return weights

    for bs in box_scores:
        home_team = getattr(bs, "home_team", None)
        away_team = getattr(bs, "away_team", None)
        home_id = getattr(home_team, "team_id", None)
        away_id = getattr(away_team, "team_id", None)

        if home_id == my_team_id:
            my_stats = getattr(bs, "home_stats", {}) or {}
            opp_stats = getattr(bs, "away_stats", {}) or {}
        elif away_id == my_team_id:
            my_stats = getattr(bs, "away_stats", {}) or {}
            opp_stats = getattr(bs, "home_stats", {}) or {}
        else:
            continue

        for cat in ALL_NINE_CATS:
            m_val = extract_stat_value(my_stats.get(cat))
            o_val = extract_stat_value(opp_stats.get(cat))
            if m_val is None or o_val is None:
                continue
            diff = abs(m_val - o_val)
            if cat in ("PTS", "REB", "AST", "3PM") and diff <= 12.0:
                weights[cat] = round(weights[cat] * 1.25, 3)
            elif cat in ("STL", "BLK") and diff <= 4.0:
                weights[cat] = round(weights[cat] * 1.25, 3)
            elif cat == "TO" and diff <= 8.0:
                weights[cat] = round(weights[cat] * 1.20, 3)
            elif cat in ("FG%", "FT%") and diff <= 0.02:
                weights[cat] = round(weights[cat] * 1.25, 3)
        break

    return weights
