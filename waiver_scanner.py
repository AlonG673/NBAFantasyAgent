from datetime import date, datetime, timedelta, timezone
from config import COUNTING_CATS, DEFAULT_CAT_WEIGHTS, get_current_slate_date
from injury_model import get_expected_return_date
from lineup_optimizer import evaluate_player_nightly_value, get_blended_stats
from zscore_model import build_league_zscore_baseline, compute_player_zscore, evaluate_pct_risk


def _parse_date(s: str) -> date:
    return date.fromisoformat(s)


def _player_weekly_slot_value(
    player,
    sim_dates: list[date],
    empty_slots_by_day: dict[str, int],
    weights: dict[str, float],
    today_slate: date,
    only_upcoming_today: bool,
    now_utc: datetime,
    team_injury_boosts: dict[str, dict] | None = None,
) -> dict:
    """Evaluates a player's rest-of-week value accounting for active-slot congestion and injury boosts."""
    total_weighted = 0.0
    cat_contributions = {c: 0.0 for c in COUNTING_CATS + ["TO", "FGM", "FGA", "FTM", "FTA"]}
    scheduled_days: list[str] = []
    empty_slot_days: list[str] = []
    usable_games = 0.0
    boost_notes: set[str] = set()

    for d in sim_dates:
        ev = evaluate_player_nightly_value(
            player,
            d,
            weights,
            now_utc=now_utc,
            team_injury_boosts=team_injury_boosts,
            ref_today=today_slate,
        )
        if not ev["playing"]:
            continue
        if only_upcoming_today and d == today_slate and ev["tipped_off"]:
            continue
        if ev["play_prob"] < 0.45:
            continue

        if ev.get("injury_boost_note"):
            boost_notes.add(ev["injury_boost_note"])

        d_str = str(d)
        scheduled_days.append(d_str)
        has_empty = empty_slots_by_day.get(d_str, 0) > 0
        slot_factor = 1.0 if has_empty else 0.40

        if has_empty:
            empty_slot_days.append(d_str)

        usable_games += slot_factor
        exp = ev["expected_stats"]
        fg_impact = (exp.get("FGM", 0.0) - 0.47 * exp.get("FGA", 0.0)) * weights.get("FG%", 50.0) / 15.0
        ft_impact = (exp.get("FTM", 0.0) - 0.80 * exp.get("FTA", 0.0)) * weights.get("FT%", 40.0) / 8.0

        day_score = (ev["expected_score"] + fg_impact + ft_impact) * slot_factor
        total_weighted += day_score

        for k in cat_contributions:
            cat_contributions[k] += exp.get(k, 0.0) * slot_factor

    return {
        "weekly_score": round(total_weighted, 2),
        "games_count": len(scheduled_days),
        "empty_slot_games": len(empty_slot_days),
        "scheduled_days": scheduled_days,
        "empty_slot_days": empty_slot_days,
        "usable_games": round(usable_games, 2),
        "cat_contributions": {k: round(v, 2) for k, v in cat_contributions.items()},
        "injury_boost_note": next(iter(boost_notes), None),
    }


def scan_waiver_opportunities(
    roster: list,
    free_agents: list,
    lineup_result: dict,
    slate_date: date,
    acquisition_info: dict,
    cat_weights: dict[str, float] | None = None,
    empty_slots_by_day: dict[str, int] | None = None,
    swing_targets: list[str] | None = None,
    week_start: date | None = None,
    week_end: date | None = None,
    is_current_week: bool = True,
    team_injury_boosts: dict[str, dict] | None = None,
    top_n: int = 8,
) -> dict:
    """Returns separate Daily (today stream) and Weekly (rest-of-week) Free Agent recommendations."""
    weights = cat_weights if cat_weights is not None else DEFAULT_CAT_WEIGHTS
    today_slate = get_current_slate_date()

    if empty_slots_by_day:
        sim_dates = sorted(_parse_date(d) for d in empty_slots_by_day.keys())
        slots_map = dict(empty_slots_by_day)
    else:
        w_start = week_start or slate_date
        w_end = week_end or (slate_date + timedelta(days=max(0, 6 - slate_date.weekday())))
        sim_start = max(slate_date, w_start)
        sim_dates = []
        cur = sim_start
        while cur <= w_end:
            sim_dates.append(cur)
            cur += timedelta(days=1)
        starters = lineup_result.get("starters", [])
        slots_map = {str(d): (max(0, 6 - len(starters)) if d == slate_date else 2) for d in sim_dates}

    days_left = max(0, len(sim_dates) - 1) if sim_dates else 0
    remaining_acqs = acquisition_info.get("remaining")
    focus_day = sim_dates[0] if sim_dates else slate_date
    empty_slots_today = slots_map.get(str(focus_day), 0)
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)

    droppable_pool = []
    active_roster_count = 0
    for p in roster:
        slot = str(getattr(p, "lineupSlot", "") or "").upper()
        if slot == "IR":
            continue
        active_roster_count += 1
        blended = get_blended_stats(p)
        # Evaluate general roster value with neutral weights so core players aren't flagged as drops
        # just because one specific week's swing weights de-emphasize their categories
        neutral_daily = (
            blended["PTS"] * DEFAULT_CAT_WEIGHTS["PTS"]
            + blended["REB"] * DEFAULT_CAT_WEIGHTS["REB"]
            + blended["AST"] * DEFAULT_CAT_WEIGHTS["AST"]
            + blended["STL"] * DEFAULT_CAT_WEIGHTS["STL"]
            + blended["BLK"] * DEFAULT_CAT_WEIGHTS["BLK"]
            + blended["3PM"] * DEFAULT_CAT_WEIGHTS["3PM"]
            - blended["TO"] * DEFAULT_CAT_WEIGHTS["TO"]
        )
        base_daily = (
            blended["PTS"] * weights.get("PTS", 1.0)
            + blended["REB"] * weights.get("REB", 1.2)
            + blended["AST"] * weights.get("AST", 1.5)
            + blended["STL"] * weights.get("STL", 3.0)
            + blended["BLK"] * weights.get("BLK", 3.0)
            + blended["3PM"] * weights.get("3PM", 1.5)
            - blended["TO"] * weights.get("TO", 1.0)
        )
        tonight_p = evaluate_player_nightly_value(
            p,
            focus_day,
            weights,
            now_utc=now_utc,
            team_injury_boosts=team_injury_boosts,
            ref_today=slate_date,
        )
        rem_eval = _player_weekly_slot_value(
            player=p,
            sim_dates=sim_dates,
            empty_slots_by_day=slots_map,
            weights=weights,
            today_slate=slate_date,
            only_upcoming_today=is_current_week,
            now_utc=now_utc,
            team_injury_boosts=team_injury_boosts,
        )
        # Protect drafted core players mildly relative to waiver streamers
        acq_type = str(getattr(p, "acquisitionType", "") or "").upper()
        draft_bonus = 1.18 if acq_type == "DRAFT" else 1.0
        hold_score = (0.15 * rem_eval["weekly_score"] + 0.85 * (neutral_daily * 3.0)) * draft_bonus
        droppable_pool.append({
            "player": p,
            "name": p.name,
            "weekly_score": rem_eval["weekly_score"],
            "tonight_score": tonight_p["expected_score"] if tonight_p["playing"] else 0.0,
            "playing_today": tonight_p["playing"],
            "hold_score": round(hold_score, 2),
            "remaining_games": rem_eval["games_count"],
            "base_daily": round(base_daily, 2),
        })

    droppable_pool.sort(key=lambda x: x["hold_score"])
    weakest = droppable_pool[0] if droppable_pool else None
    has_open_roster_spot = active_roster_count < 12

    swing_set = set(swing_targets or [])
    z_baseline = build_league_zscore_baseline(list(roster) + list(free_agents))
    weekly_pool = []
    daily_pool = []
    active_game_days: set[str] = set()

    for fa in free_agents:
        fa_week = _player_weekly_slot_value(
            player=fa,
            sim_dates=sim_dates,
            empty_slots_by_day=slots_map,
            weights=weights,
            today_slate=slate_date,
            only_upcoming_today=is_current_week,
            now_utc=now_utc,
            team_injury_boosts=team_injury_boosts,
        )
        if fa_week["games_count"] == 0:
            continue
        active_game_days.update(fa_week["scheduled_days"])

        tonight_ev = evaluate_player_nightly_value(
            fa,
            focus_day,
            weights,
            now_utc=now_utc,
            team_injury_boosts=team_injury_boosts,
            ref_today=slate_date,
        )

        drop_cost_week = 0.0 if has_open_roster_spot else (weakest["weekly_score"] if weakest else 0.0)
        net_weekly_gain = round(fa_week["weekly_score"] - drop_cost_week, 2)

        drop_cost_tonight = 0.0 if (has_open_roster_spot or empty_slots_today > 0) else (weakest["tonight_score"] if weakest else 0.0)
        tonight_net_gain = round((tonight_ev["expected_score"] if tonight_ev["playing"] else 0.0) - drop_cost_tonight, 2)

        cc = fa_week["cat_contributions"]
        highlights = []
        for cat in ("PTS", "REB", "AST", "3PM", "STL", "BLK"):
            val = cc.get(cat, 0.0)
            if val <= 0:
                continue
            if cat in swing_set or val >= (25 if cat == "PTS" else 8 if cat == "REB" else 4):
                highlights.append(f"+{val:.1f} {cat}" if cat in ("STL", "BLK", "3PM") else f"+{val:.0f} {cat}")

        tonight_highlights = []
        if tonight_ev["playing"]:
            texp = tonight_ev["expected_stats"]
            for label, key in (("PTS", "PTS"), ("REB", "REB"), ("AST", "AST"), ("3PM", "3PM"), ("STL", "STL"), ("BLK", "BLK")):
                tv = texp.get(key, 0.0)
                if tv >= (10 if key == "PTS" else 4 if key in ("REB", "AST") else 1.2):
                    tonight_highlights.append(f"+{tv:.1f} {label}" if key in ("STL", "BLK", "3PM") else f"+{tv:.0f} {label}")

        drop_name = None if has_open_roster_spot else (weakest["name"] if weakest else None)
        drop_games = 0 if has_open_roster_spot else (weakest["remaining_games"] if weakest else 0)
        boost_note = tonight_ev.get("injury_boost_note") or fa_week.get("injury_boost_note")
        z_info = compute_player_zscore(fa, z_baseline, swing_weights=weights)
        pct_notes = evaluate_pct_risk(z_info, swing_targets=swing_targets)
        exp_ret = get_expected_return_date(fa)

        item = {
            "name": fa.name,
            "pro_team": str(getattr(fa, "proTeam", "") or "").upper(),
            "slots": [s for s in getattr(fa, "eligibleSlots", []) if s in ("PG", "SG", "SF", "PF", "C", "G", "F", "UT")],
            "injury_status": getattr(fa, "injuryStatus", "ACTIVE"),
            "expected_return_date": str(exp_ret) if exp_ret is not None else None,
            "injury_boost_note": boost_note,
            "is_b2b_today": tonight_ev.get("is_b2b", False),
            "z_score": z_info["total_z"],
            "pct_notes": pct_notes,
            "playing_today": tonight_ev["playing"],
            "opp_today": tonight_ev["opp"],
            "play_prob_today": tonight_ev["play_prob"],
            "tonight_score": round(tonight_ev["expected_score"], 1),
            "tonight_net_gain": tonight_net_gain,
            "tonight_highlights": tonight_highlights[:4],
            "games_remaining": fa_week["games_count"],
            "empty_slot_games": fa_week["empty_slot_games"],
            "scheduled_days": fa_week["scheduled_days"],
            "empty_slot_days": fa_week["empty_slot_days"],
            "weekly_score": fa_week["weekly_score"],
            "net_weekly_gain": net_weekly_gain,
            "suggested_drop": drop_name,
            "drop_games_remaining": drop_games,
            "cat_contributions": cc,
            "highlights": highlights[:4],
        }
        weekly_pool.append(item)

        can_play_focus = (
            tonight_ev["playing"]
            and tonight_ev["play_prob"] >= 0.50
            and not (is_current_week and focus_day == today_slate and tonight_ev["tipped_off"])
        )
        if can_play_focus:
            daily_pool.append(item)

    weekly_pool.sort(key=lambda c: (c["net_weekly_gain"], c["empty_slot_games"]), reverse=True)
    daily_pool.sort(key=lambda c: (c["tonight_net_gain"], c["net_weekly_gain"]), reverse=True)

    weekly_top = weekly_pool[:top_n]
    daily_top = daily_pool[:top_n]

    strong_daily = [c for c in daily_top if c.get("tonight_net_gain", 0.0) >= 4.0]
    strong_weekly = [c for c in weekly_top if c.get("net_weekly_gain", 0.0) >= 4.0]
    rem_game_days = max(1, len(active_game_days))

    if isinstance(remaining_acqs, int) and remaining_acqs <= 0:
        reason = "All weekly acquisitions used (0 remaining) — showing candidates for tracking and planning only."
        rec_moves = 0
        rec_reason = "No acquisitions remaining this week"
    elif isinstance(remaining_acqs, int) and remaining_acqs == 1 and rem_game_days >= 3:
        # Only 1 acquisition left for 3+ remaining NBA game days: advise holding unless exceptional
        top_daily_gain = strong_daily[0]["tonight_net_gain"] if strong_daily else 0.0
        top_week_gain = strong_weekly[0]["net_weekly_gain"] if strong_weekly else 0.0
        if empty_slots_today > 0 and top_daily_gain >= 18.0 and top_week_gain >= 10.0:
            rec_moves = 1
            rec_reason = f"Only 1 acquisition left this week — worth using only for a high-impact move ({strong_daily[0]['name']})"
        else:
            rec_moves = 0
            rec_reason = f"Only 1 acquisition left across {rem_game_days} game days — better to save it for a decisive spot later this week"
        reason = None
    elif empty_slots_today > 0:
        if strong_daily:
            if isinstance(remaining_acqs, int):
                # Pace acquisitions across remaining game days so we don't burn all adds on Monday
                pace_cap = 2 if (rem_game_days <= 2 or remaining_acqs >= rem_game_days) else 1
                rec_moves = min(2, pace_cap, empty_slots_today, len(strong_daily), remaining_acqs)
                rec_reason = (
                    f"{empty_slots_today} empty active slots tonight with {remaining_acqs} acquisitions remaining across {rem_game_days} game days"
                )
            else:
                rec_moves = min(2, empty_slots_today, len(strong_daily))
                rec_reason = f"{empty_slots_today} empty active slots tonight with strong streaming upgrades available"
        elif strong_weekly:
            rec_moves = min(1, remaining_acqs) if isinstance(remaining_acqs, int) else 1
            rec_reason = "No urgent upgrade tonight, but a worthwhile pickup for the rest of the week"
        else:
            rec_moves = 0
            rec_reason = "No available free agent adds enough value right now"
        reason = None
    else:
        if strong_daily and (remaining_acqs is None or remaining_acqs >= 2) and rem_game_days <= 2:
            rec_moves = 1
            rec_reason = "End of week approaching — targeted upgrade for tonight"
        else:
            rec_moves = 0
            rec_reason = "All 6 active slots tonight are full — save acquisitions for days with empty slots"
        reason = None

    if not isinstance(remaining_acqs, int) or remaining_acqs > 0:
        reason = None

    return {
        "recommended_moves_today": rec_moves,
        "recommended_moves_reason": rec_reason,
        "focus_day": str(focus_day),
        "empty_slots_today": empty_slots_today,
        "total_empty_slots_week": sum(slots_map.values()),
        "days_left_in_week": days_left,
        "remaining_acquisitions": remaining_acqs,
        "has_open_roster_spot": has_open_roster_spot,
        "droppable_bottom_3": [
            {
                "name": d["name"],
                "remaining_games": d["remaining_games"],
                "hold_score": d["hold_score"],
            }
            for d in droppable_pool[:3]
        ],
        "reason": reason,
        "daily_candidates": daily_top,
        "weekly_candidates": weekly_top,
        "candidates": weekly_top,
    }
