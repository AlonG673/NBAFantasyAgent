import os
from datetime import date, datetime, timezone
from itertools import combinations, permutations
from config import ACTIVE_SLOTS, COUNTING_CATS, DEFAULT_CAT_WEIGHTS
from injury_model import (
    assess_play_probability,
    get_expected_return_date,
    get_return_minutes_factor,
)
from matchup_model import get_game_on_date, get_matchup_multiplier, is_back_to_back

STAT_KEYS = COUNTING_CATS + ["TO", "FGM", "FGA", "FTM", "FTA"]


def _resolve_stat_bucket(stats_dict: dict, suffix: str, year: int) -> dict:
    preferred = f"{year}_{suffix}"
    if preferred in stats_dict and isinstance(stats_dict[preferred], dict):
        return stats_dict[preferred].get("avg", {}) or {}
    for k, val in stats_dict.items():
        if str(k).endswith(f"_{suffix}") and isinstance(val, dict):
            return val.get("avg", {}) or {}
    return {}


def get_blended_stats(player, season_year: int | None = None) -> dict[str, float]:
    """
    Computes recency-aware blended per-game stats:
    30% last_7 + 40% last_15 + 30% season total (with graceful fallbacks).
    """
    year = season_year or int(os.environ.get("ESPN_YEAR", "2027").strip() or "2027")
    stats_dict = getattr(player, "stats", None) or {}
    s7 = _resolve_stat_bucket(stats_dict, "last_7", year)
    s15 = _resolve_stat_bucket(stats_dict, "last_15", year)
    stot = _resolve_stat_bucket(stats_dict, "total", year)
    sproj = _resolve_stat_bucket(stats_dict, "projected", year)

    result = {}
    for k in STAT_KEYS:
        v7 = s7.get(k)
        v15 = s15.get(k)
        vtot = stot.get(k)
        vproj = sproj.get(k, 0.0)
        if v7 is not None and v15 is not None and vtot is not None:
            result[k] = 0.30 * float(v7) + 0.40 * float(v15) + 0.30 * float(vtot)
        elif v15 is not None and vtot is not None:
            result[k] = 0.60 * float(v15) + 0.40 * float(vtot)
        elif vtot is not None:
            result[k] = float(vtot)
        else:
            result[k] = float(vproj or 0.0)
    return result


def _resolve_boosts_for_date(team_injury_boosts: dict | None, slate_date: date) -> dict[str, dict]:
    if not team_injury_boosts:
        return {}
    d_key = str(slate_date)
    if d_key in team_injury_boosts:
        val = team_injury_boosts[d_key]
        return val if isinstance(val, dict) else {}
    if any(isinstance(k, str) and len(k) == 10 and k[4] == "-" for k in team_injury_boosts):
        return {}
    return team_injury_boosts


def evaluate_player_nightly_value(
    player,
    slate_date: date,
    cat_weights: dict[str, float] | None = None,
    now_utc: datetime | None = None,
    team_injury_boosts: dict | None = None,
    ref_today: date | None = None,
) -> dict:
    weights = cat_weights if cat_weights is not None else DEFAULT_CAT_WEIGHTS
    exp_ret = get_expected_return_date(player)
    exp_ret_str = str(exp_ret) if exp_ret is not None else None
    game = get_game_on_date(player, slate_date)
    if not game:
        return {
            "playing": False,
            "opp": None,
            "game_dt": None,
            "tipped_off": False,
            "is_b2b": False,
            "play_prob": 0.0,
            "expected_return_date": exp_ret_str,
            "injury_reason": "No game on slate",
            "matchup_mult": 1.0,
            "injury_boost_mult": 1.0,
            "injury_boost_note": None,
            "expected_score": 0.0,
            "expected_stats": {},
        }

    opp = game.get("team")
    game_dt = game.get("date")
    ref_utc = now_utc if now_utc is not None else datetime.now(timezone.utc).replace(tzinfo=None)
    tipped_off = isinstance(game_dt, datetime) and game_dt <= ref_utc

    play_prob, reason = assess_play_probability(player, slate_date, ref_today=ref_today)
    b2b = is_back_to_back(player, slate_date)
    if b2b and 0.0 < play_prob < 1.0:
        play_prob = round(max(0.10, play_prob * 0.85), 2)
        reason = f"{reason} | B2B rest risk"

    mult = get_matchup_multiplier(opp)
    min_ramp = get_return_minutes_factor(player, slate_date)
    base_stats = get_blended_stats(player)

    # Apply teammate injury usage/minutes boost if rotation teammates on the NBA team are OUT on slate_date
    day_boosts = _resolve_boosts_for_date(team_injury_boosts, slate_date)
    pro_team = str(getattr(player, "proTeam", "") or "").upper()
    boost_mult = 1.0
    boost_note = None
    if day_boosts and pro_team in day_boosts and play_prob >= 0.5:
        info = day_boosts[pro_team]
        raw_boost = float(info.get("boost_mult", 1.0))
        # High-usage stars get smaller marginal bump than role/bench backups
        if base_stats.get("PTS", 0.0) >= 24.0:
            boost_mult = 1.0 + (raw_boost - 1.0) * 0.35
        else:
            boost_mult = raw_boost
        boost_mult = round(boost_mult, 3)
        missing_names = info.get("missing_players") or []
        if boost_mult > 1.01 and missing_names:
            pct = int(round((boost_mult - 1.0) * 100))
            boost_note = f"+{pct}% min/usage ({', '.join(missing_names)} out)"

    exp_stats = {}
    for k, val in base_stats.items():
        if k == "TO":
            to_boost = 1.0 + (boost_mult - 1.0) * 0.5
            exp_stats[k] = val * play_prob * to_boost * min_ramp
        else:
            exp_stats[k] = val * play_prob * boost_mult * min_ramp

    raw_score = (
        exp_stats["PTS"] * weights.get("PTS", 1.0)
        + exp_stats["REB"] * weights.get("REB", 1.2)
        + exp_stats["AST"] * weights.get("AST", 1.5)
        + exp_stats["STL"] * weights.get("STL", 3.0)
        + exp_stats["BLK"] * weights.get("BLK", 3.0)
        + exp_stats["3PM"] * weights.get("3PM", 1.5)
        - exp_stats["TO"] * weights.get("TO", 1.0)
    )
    expected_score = raw_score * mult

    return {
        "playing": True,
        "opp": opp,
        "game_dt": game_dt.isoformat() if isinstance(game_dt, datetime) else None,
        "tipped_off": tipped_off,
        "is_b2b": b2b,
        "play_prob": play_prob,
        "expected_return_date": exp_ret_str,
        "injury_reason": reason,
        "matchup_mult": mult,
        "injury_boost_mult": boost_mult,
        "injury_boost_note": boost_note,
        "expected_score": round(expected_score, 3),
        "expected_stats": exp_stats,
    }


def optimize_daily_lineup(
    roster: list,
    slate_date: date,
    cat_weights: dict[str, float] | None = None,
    exclude_ir: bool = True,
    only_upcoming: bool = False,
    now_utc: datetime | None = None,
    team_injury_boosts: dict | None = None,
    ref_today: date | None = None,
) -> dict:
    """Finds the highest-value valid assignment into the 6 active slots (C, G, G, F, F, UT)."""
    weights = cat_weights if cat_weights is not None else DEFAULT_CAT_WEIGHTS
    playing_candidates = []
    inactive_or_out = []
    ir_players = []
    already_tipped = []

    for p in roster:
        slot = str(getattr(p, "lineupSlot", "") or "").upper()
        eval_info = evaluate_player_nightly_value(
            p,
            slate_date,
            weights,
            now_utc=now_utc,
            team_injury_boosts=team_injury_boosts,
            ref_today=ref_today,
        )
        if exclude_ir and slot == "IR":
            ir_players.append((p, eval_info))
            continue
        if not eval_info["playing"]:
            continue
        if only_upcoming and eval_info["tipped_off"]:
            already_tipped.append((p, eval_info))
            continue
        if eval_info["play_prob"] <= 0.0:
            inactive_or_out.append((p, eval_info))
        else:
            playing_candidates.append((p, eval_info))

    k = min(len(playing_candidates), len(ACTIVE_SLOTS))
    best_score = float("-inf")
    best_assignment = []
    best_summary: dict[str, float] = {}

    for comb in combinations(playing_candidates, k):
        players_only = [item[0] for item in comb]
        evals_only = [item[1] for item in comb]

        totals = {m: 0.0 for m in STAT_KEYS}
        base_sum = 0.0
        for ev in evals_only:
            base_sum += ev["expected_score"]
            for m in totals:
                totals[m] += ev["expected_stats"].get(m, 0.0)

        fg_pct = (totals["FGM"] / totals["FGA"]) if totals["FGA"] > 0 else 0.0
        ft_pct = (totals["FTM"] / totals["FTA"]) if totals["FTA"] > 0 else 0.0
        fg_impact = (totals["FGM"] - 0.47 * totals["FGA"]) * weights.get("FG%", 50.0) / 15.0
        ft_impact = (totals["FTM"] - 0.80 * totals["FTA"]) * weights.get("FT%", 40.0) / 8.0
        total_score = base_sum + fg_impact + ft_impact

        if total_score <= best_score:
            continue

        valid_slots = None
        for slot_subset in combinations(ACTIVE_SLOTS, k):
            for perm in permutations(players_only):
                if all(slot in getattr(pl, "eligibleSlots", []) for pl, slot in zip(perm, slot_subset)):
                    eval_map = {pl.name: ev for pl, ev in comb}
                    valid_slots = [(slot, pl, eval_map[pl.name]) for slot, pl in zip(slot_subset, perm)]
                    break
            if valid_slots is not None:
                break

        if valid_slots is not None:
            best_score = total_score
            best_assignment = valid_slots
            best_summary = {
                **{c: round(totals[c], 1) for c in COUNTING_CATS},
                "FG%": round(fg_pct, 4),
                "FT%": round(ft_pct, 4),
                "TO": round(totals["TO"], 1),
                "FGM": round(totals["FGM"], 2),
                "FGA": round(totals["FGA"], 2),
                "FTM": round(totals["FTM"], 2),
                "FTA": round(totals["FTA"], 2),
            }

    starter_names = {pl.name for _, pl, _ in best_assignment}
    benched_playing = [(pl, ev) for pl, ev in playing_candidates if pl.name not in starter_names]

    return {
        "starters": best_assignment,
        "benched_playing": benched_playing,
        "out_playing": inactive_or_out,
        "ir_players": ir_players,
        "already_tipped": already_tipped,
        "projected_totals": best_summary,
        "lineup_score": round(best_score, 2) if best_assignment else 0.0,
    }
