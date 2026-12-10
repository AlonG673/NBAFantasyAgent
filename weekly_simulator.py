import math
from datetime import date, datetime, timedelta, timezone
from config import ACTIVE_SLOTS, ALL_NINE_CATS, COUNTING_CATS, DEFAULT_CAT_WEIGHTS, get_current_slate_date
from espn_client import ESPNClient
from injury_model import build_weekly_injury_boosts, get_expected_return_date
from lineup_optimizer import STAT_KEYS, optimize_daily_lineup


def _get_live_val(live_map: dict[str, dict], key: str) -> float:
    entry = live_map.get(key)
    if isinstance(entry, dict) and isinstance(entry.get("value"), (int, float)):
        return float(entry["value"])
    return 0.0


def simulate_team_window(
    roster: list,
    start_date: date,
    end_date: date,
    cat_weights: dict[str, float] | None = None,
    today_slate: date | None = None,
    only_upcoming_today: bool = True,
    team_injury_boosts: dict | None = None,
) -> dict:
    """Simulates day-by-day 6-slot optimal lineups across [start_date, end_date]."""
    totals = {k: 0.0 for k in STAT_KEYS}
    daily_breakdown = []
    empty_slots_by_day: dict[str, int] = {}
    total_active_games = 0
    total_benched_games = 0
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    ref_today = today_slate if today_slate is not None else get_current_slate_date()

    cur = start_date
    while cur <= end_date:
        is_today = cur == ref_today
        res = optimize_daily_lineup(
            roster=roster,
            slate_date=cur,
            cat_weights=cat_weights,
            exclude_ir=True,
            only_upcoming=(is_today and only_upcoming_today),
            now_utc=now_utc,
            team_injury_boosts=team_injury_boosts,
            ref_today=ref_today,
        )
        pt = res.get("projected_totals", {})
        for k in STAT_KEYS:
            totals[k] += float(pt.get(k, 0.0))

        starters = res.get("starters", [])
        benched = res.get("benched_playing", [])
        empty_cnt = max(0, len(ACTIVE_SLOTS) - len(starters))
        total_active_games += len(starters)
        total_benched_games += len(benched)
        empty_slots_by_day[str(cur)] = empty_cnt

        daily_breakdown.append({
            "date": str(cur),
            "weekday": cur.strftime("%a"),
            "active_count": len(starters),
            "empty_slots": empty_cnt,
            "benched_count": len(benched),
            "out_count": len(res.get("out_playing", [])),
            "starters": [
                {
                    "slot": slot,
                    "name": pl.name,
                    "opp": ev["opp"],
                    "play_prob": ev["play_prob"],
                    "expected_score": ev["expected_score"],
                }
                for slot, pl, ev in starters
            ],
        })
        cur += timedelta(days=1)

    fg_pct = (totals["FGM"] / totals["FGA"]) if totals["FGA"] > 0 else 0.0
    ft_pct = (totals["FTM"] / totals["FTA"]) if totals["FTA"] > 0 else 0.0

    summary = {k: round(totals[k], 1) for k in COUNTING_CATS + ["TO"]}
    summary.update({
        "FGM": round(totals["FGM"], 1),
        "FGA": round(totals["FGA"], 1),
        "FTM": round(totals["FTM"], 1),
        "FTA": round(totals["FTA"], 1),
        "FG%": round(fg_pct, 4),
        "FT%": round(ft_pct, 4),
    })

    return {
        "totals": summary,
        "daily": daily_breakdown,
        "empty_slots_by_day": empty_slots_by_day,
        "total_active_games": total_active_games,
        "total_benched_games": total_benched_games,
    }


def _estimate_pct_outlook(
    my_made_live: float,
    my_att_live: float,
    my_made_rem: float,
    my_att_rem: float,
    opp_made_live: float,
    opp_att_live: float,
    opp_made_rem: float,
    opp_att_rem: float,
    default_rate: float,
) -> dict:
    """
    Volume-aware projection & win-probability model for FG% and FT%.
    Accounts for both shots already taken and remaining-week shooting volume/variance.
    """
    m_tot_made = my_made_live + my_made_rem
    m_tot_att = my_att_live + my_att_rem
    o_tot_made = opp_made_live + opp_made_rem
    o_tot_att = opp_att_live + opp_att_rem

    m_proj = (m_tot_made / m_tot_att) if m_tot_att > 0 else 0.0
    o_proj = (o_tot_made / o_tot_att) if o_tot_att > 0 else 0.0
    proj_diff = m_proj - o_proj

    m_rem_rate = (my_made_rem / my_att_rem) if my_att_rem > 0 else default_rate
    o_rem_rate = (opp_made_rem / opp_att_rem) if opp_att_rem > 0 else default_rate
    m_p = max(0.15, min(0.95, m_rem_rate))
    o_p = max(0.15, min(0.95, o_rem_rate))

    # Overdispersion 1.25 captures night-to-night shooting variance beyond pure binomial
    overdisp = 1.25
    m_sd = (overdisp * math.sqrt(my_att_rem * m_p * (1.0 - m_p)) / m_tot_att) if (my_att_rem > 0 and m_tot_att > 0) else 0.0
    o_sd = (overdisp * math.sqrt(opp_att_rem * o_p * (1.0 - o_p)) / o_tot_att) if (opp_att_rem > 0 and o_tot_att > 0) else 0.0
    diff_sd = math.sqrt(m_sd * m_sd + o_sd * o_sd)

    if diff_sd > 1e-6:
        z = proj_diff / diff_sd
        win_prob = 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))
    elif abs(proj_diff) <= 1e-6:
        win_prob = 0.5
    else:
        win_prob = 1.0 if proj_diff > 0 else 0.0

    # Net makes ahead/behind opponent's projected final percentage on my total volume
    makes_gap = (m_tot_made - o_proj * m_tot_att) if m_tot_att > 0 else 0.0
    live_opp_rate = (opp_made_live / opp_att_live) if opp_att_live > 0 else 0.0
    live_makes_gap = (my_made_live - live_opp_rate * my_att_live) if (my_att_live > 0 and opp_att_live > 0) else 0.0

    return {
        "m_proj": round(m_proj, 4),
        "o_proj": round(o_proj, 4),
        "proj_diff": proj_diff,
        "win_prob": round(win_prob, 3),
        "makes_gap": round(makes_gap, 1),
        "live_makes_gap": round(live_makes_gap, 1),
        "m_live_att": round(my_att_live, 0),
        "o_live_att": round(opp_att_live, 0),
        "m_rem_att": round(my_att_rem, 1),
        "o_rem_att": round(opp_att_rem, 1),
        "my_live_detail": f"{int(round(my_made_live))}/{int(round(my_att_live))}" if my_att_live > 0 else None,
        "opp_live_detail": f"{int(round(opp_made_live))}/{int(round(opp_att_live))}" if opp_att_live > 0 else None,
        "my_proj_detail": f"{round(m_tot_made):.0f}/{round(m_tot_att):.0f}" if m_tot_att > 0 else None,
        "opp_proj_detail": f"{round(o_tot_made):.0f}/{round(o_tot_att):.0f}" if o_tot_att > 0 else None,
    }


def _classify_pct_category(proj_diff: float, win_prob: float, rem_att_total: float) -> tuple[str, str]:
    """Classifies FG%/FT% using shot-volume win probability so early small-sample gaps aren't written off."""
    if win_prob >= 0.85 and proj_diff >= 0.012:
        return "SAFE_WIN", "Safe Win"
    if win_prob >= 0.68:
        return "LEAN_WIN", "Lean Win"
    if proj_diff >= 0 or win_prob >= 0.48:
        return "SWING_WIN", "Swing (Leading)"
    if win_prob >= 0.25 or (rem_att_total >= 45 and proj_diff >= -0.025):
        return "SWING_LOSS", "Swing (Winnable)"
    if win_prob >= 0.12:
        return "LEAN_LOSS", "Lean Loss"
    return "SAFE_LOSS", "Safe Loss (Punt?)"


def _classify_category(cat: str, diff: float, total_rem_games: int) -> tuple[str, str]:
    """
    Classifies counting/TO category outlook realistically:
    diff > 0 means in MY favor (already flipped for TO).
    Returns (status_code, status_label).
    """
    scale = max(0.60, min(1.0, total_rem_games / 35.0))
    thresholds = {
        "PTS": (65.0 * scale, 28.0 * scale),
        "REB": (28.0 * scale, 12.0 * scale),
        "AST": (18.0 * scale, 8.0 * scale),
        "3PM": (9.0 * scale, 4.0 * scale),
        "STL": (5.5 * scale, 2.5 * scale),
        "BLK": (5.0 * scale, 2.5 * scale),
        "TO": (12.0 * scale, 5.0 * scale),
        "FG%": (0.022, 0.010),
        "FT%": (0.030, 0.014),
    }
    safe_th, swing_th = thresholds.get(cat, (10.0, 4.0))

    if diff >= safe_th:
        return "SAFE_WIN", "Safe Win"
    if diff >= swing_th:
        return "LEAN_WIN", "Lean Win"
    if diff >= 0:
        return "SWING_WIN", "Swing (Leading)"
    if diff >= -swing_th:
        return "SWING_LOSS", "Swing (Winnable)"
    if diff >= -safe_th:
        return "LEAN_LOSS", "Lean Loss"
    return "SAFE_LOSS", "Safe Loss (Punt?)"


def _compute_swing_weights(categories: list[dict]) -> dict[str, float]:
    """Concentrates weight on realistic Swing categories and de-emphasizes locked ones."""
    weights = dict(DEFAULT_CAT_WEIGHTS)
    for row in categories:
        cat = row["category"]
        st = row["status"]
        if st in ("SWING_WIN", "SWING_LOSS"):
            weights[cat] = round(weights[cat] * 1.65, 2)
        elif st in ("LEAN_WIN", "LEAN_LOSS"):
            weights[cat] = round(weights[cat] * 1.15, 2)
        elif st in ("SAFE_WIN", "SAFE_LOSS"):
            weights[cat] = round(weights[cat] * 0.45, 2)
    return weights


def _build_defensive_bench_alerts(
    categories: list[dict],
    days_left_in_week: int,
    today_lineup: dict,
) -> list[str]:
    """Flags end-of-week opportunities to protect narrow FG%, FT%, or TO leads."""
    if days_left_in_week > 1:
        return []
    alerts: list[str] = []
    cat_map = {c["category"]: c for c in categories}
    starters = today_lineup.get("starters", [])
    if not starters:
        return []

    to_cat = cat_map.get("TO")
    if to_cat and to_cat["status"] == "SWING_WIN" and 0 < to_cat["proj_diff"] <= 6.0:
        alerts.append(
            f"Turnover Watch (TO): Your projected lead is slim ({to_cat['proj_diff']:.1f}). "
            "If other categories are locked up, consider benching high-turnover ball handlers."
        )

    ft_cat = cat_map.get("FT%")
    if ft_cat and ft_cat["status"] == "SWING_WIN" and 0 < ft_cat["proj_diff"] <= 0.015:
        alerts.append(
            f"FT% Protection: You lead by a narrow margin ({ft_cat['proj_diff']*100:.1f}%). "
            "Watch out for poor free-throw shooters in today's lineup."
        )

    fg_cat = cat_map.get("FG%")
    if fg_cat and fg_cat["status"] == "SWING_WIN" and 0 < fg_cat["proj_diff"] <= 0.012:
        alerts.append(
            f"FG% Protection: Slim lead ({fg_cat['proj_diff']*100:.1f}%). "
            "Consider benching low-efficiency volume shooters if you don't need PTS or 3PM."
        )
    return alerts


def simulate_weekly_matchup(
    client: ESPNClient,
    matchup_period: int | None = None,
    ref_slate_date: date | None = None,
    free_agents: list | None = None,
) -> dict:
    """
    Runs full two-sided weekly simulation combining live matchup stats +
    remaining-week daily 6-slot lineup optimization for both teams.
    """
    today_slate = ref_slate_date if ref_slate_date is not None else get_current_slate_date()
    info = client.get_matchup_info(matchup_period=matchup_period, ref_slate_date=today_slate)
    target_period = info["matchup_period"]
    week_start = info["week_start"]
    week_end = info["week_end"]
    is_current = info["is_current"]

    my_team = info["my_team"]
    opp_team = info["opp_team"]
    my_roster = list(getattr(my_team, "roster", []) or [])
    opp_roster = list(getattr(opp_team, "roster", []) or []) if opp_team is not None else []

    all_players = [
        p
        for t in (getattr(client.league, "teams", []) or [])
        for p in (getattr(t, "roster", []) or [])
    ]
    if free_agents:
        all_players.extend(free_agents)
    sim_start = max(today_slate, week_start)
    days_left = max(0, (week_end - sim_start).days)
    weekly_injury_boosts = build_weekly_injury_boosts(all_players, sim_start, week_end, ref_today=today_slate)
    team_injury_boosts = weekly_injury_boosts.get(str(today_slate), {})

    my_sim = simulate_team_window(
        roster=my_roster,
        start_date=sim_start,
        end_date=week_end,
        cat_weights=DEFAULT_CAT_WEIGHTS,
        today_slate=today_slate,
        only_upcoming_today=is_current,
        team_injury_boosts=weekly_injury_boosts,
    )
    opp_sim = simulate_team_window(
        roster=opp_roster,
        start_date=sim_start,
        end_date=week_end,
        cat_weights=DEFAULT_CAT_WEIGHTS,
        today_slate=today_slate,
        only_upcoming_today=is_current,
        team_injury_boosts=weekly_injury_boosts,
    )

    my_live = info["my_live_stats"] if is_current else {}
    opp_live = info["opp_live_stats"] if is_current else {}

    my_rem = my_sim["totals"]
    opp_rem = opp_sim["totals"]

    categories: list[dict] = []
    live_score = {"wins": 0, "losses": 0, "ties": 0}
    proj_score = {"wins": 0, "losses": 0, "ties": 0}
    total_rem_games = my_sim["total_active_games"] + opp_sim["total_active_games"]
    pct_specs = {
        "FG%": ("FGM", "FGA", 0.47),
        "FT%": ("FTM", "FTA", 0.79),
    }

    for cat in ALL_NINE_CATS:
        pct_extra: dict = {}
        if cat in pct_specs:
            made_k, att_k, default_rate = pct_specs[cat]
            m_live_val = _get_live_val(my_live, cat)
            o_live_val = _get_live_val(opp_live, cat)
            outlook = _estimate_pct_outlook(
                my_made_live=_get_live_val(my_live, made_k),
                my_att_live=_get_live_val(my_live, att_k),
                my_made_rem=my_rem[made_k],
                my_att_rem=my_rem[att_k],
                opp_made_live=_get_live_val(opp_live, made_k),
                opp_att_live=_get_live_val(opp_live, att_k),
                opp_made_rem=opp_rem[made_k],
                opp_att_rem=opp_rem[att_k],
                default_rate=default_rate,
            )
            m_proj = outlook["m_proj"]
            o_proj = outlook["o_proj"]
            live_diff = m_live_val - o_live_val
            proj_diff = outlook["proj_diff"]
            status_code, status_label = _classify_pct_category(
                proj_diff=proj_diff,
                win_prob=outlook["win_prob"],
                rem_att_total=outlook["m_rem_att"] + outlook["o_rem_att"],
            )
            pct_extra = {
                "win_prob": outlook["win_prob"],
                "makes_gap": outlook["makes_gap"],
                "live_makes_gap": outlook["live_makes_gap"],
                "my_live_detail": outlook["my_live_detail"],
                "opp_live_detail": outlook["opp_live_detail"],
                "my_proj_detail": outlook["my_proj_detail"],
                "opp_proj_detail": outlook["opp_proj_detail"],
            }
        else:
            m_live_val = _get_live_val(my_live, cat)
            o_live_val = _get_live_val(opp_live, cat)
            m_proj = round(m_live_val + my_rem.get(cat, 0.0), 1)
            o_proj = round(o_live_val + opp_rem.get(cat, 0.0), 1)
            if cat == "TO":
                live_diff = o_live_val - m_live_val
                proj_diff = o_proj - m_proj
            else:
                live_diff = m_live_val - o_live_val
                proj_diff = m_proj - o_proj
            status_code, status_label = _classify_category(cat, proj_diff, total_rem_games)

        if is_current:
            if live_diff > 1e-6:
                live_score["wins"] += 1
            elif live_diff < -1e-6:
                live_score["losses"] += 1
            else:
                live_score["ties"] += 1

        if proj_diff > 1e-6:
            proj_score["wins"] += 1
        elif proj_diff < -1e-6:
            proj_score["losses"] += 1
        else:
            proj_score["ties"] += 1

        cat_entry = {
            "category": cat,
            "my_live": round(m_live_val, 4 if cat in pct_specs else 1),
            "opp_live": round(o_live_val, 4 if cat in pct_specs else 1),
            "my_proj_rem": round(my_rem.get(cat, 0.0), 4 if cat in pct_specs else 1),
            "opp_proj_rem": round(opp_rem.get(cat, 0.0), 4 if cat in pct_specs else 1),
            "my_proj_final": m_proj,
            "opp_proj_final": o_proj,
            "proj_diff": round(proj_diff, 4 if cat in pct_specs else 1),
            "status": status_code,
            "status_label": status_label,
        }
        cat_entry.update(pct_extra)
        categories.append(cat_entry)

    swing_weights = _compute_swing_weights(categories)

    # Today's full optimal lineup (all scheduled games on today_slate, even if tipped off)
    raw_today_lineup = optimize_daily_lineup(
        roster=my_roster,
        slate_date=today_slate,
        cat_weights=swing_weights,
        exclude_ir=True,
        only_upcoming=False,
        team_injury_boosts=weekly_injury_boosts,
        ref_today=today_slate,
    )

    def _ser_player(pl, ev, slot=None):
        exp = ev.get("expected_stats") or {}
        exp_ret = get_expected_return_date(pl)
        return {
            "slot": slot,
            "name": getattr(pl, "name", ""),
            "pro_team": str(getattr(pl, "proTeam", "") or "").upper(),
            "lineup_slot": getattr(pl, "lineupSlot", None),
            "injury_status": getattr(pl, "injuryStatus", "ACTIVE"),
            "expected_return_date": str(exp_ret) if exp_ret is not None else ev.get("expected_return_date"),
            "opp": ev.get("opp"),
            "play_prob": ev.get("play_prob", 0.0),
            "injury_reason": ev.get("injury_reason", ""),
            "injury_boost_note": ev.get("injury_boost_note"),
            "is_b2b": ev.get("is_b2b", False),
            "matchup_mult": ev.get("matchup_mult", 1.0),
            "expected_score": ev.get("expected_score", 0.0),
            "tipped_off": ev.get("tipped_off", False),
            "pts": round(exp.get("PTS", 0.0), 1),
            "reb": round(exp.get("REB", 0.0), 1),
            "ast": round(exp.get("AST", 0.0), 1),
            "tpm": round(exp.get("3PM", 0.0), 1),
            "stl": round(exp.get("STL", 0.0), 1),
            "blk": round(exp.get("BLK", 0.0), 1),
            "to": round(exp.get("TO", 0.0), 1),
        }

    today_lineup = {
        "starters": [_ser_player(pl, ev, slot=slot) for slot, pl, ev in raw_today_lineup.get("starters", [])],
        "benched_playing": [_ser_player(pl, ev) for pl, ev in raw_today_lineup.get("benched_playing", [])],
        "out_playing": [_ser_player(pl, ev) for pl, ev in raw_today_lineup.get("out_playing", [])],
        "ir_players": [_ser_player(pl, ev) for pl, ev in raw_today_lineup.get("ir_players", [])],
        "projected_totals": raw_today_lineup.get("projected_totals", {}),
        "lineup_score": raw_today_lineup.get("lineup_score", 0.0),
    }

    my_acq = client.get_acquisition_info(team_id=client.cfg["my_team_id"], matchup_period=target_period)
    opp_id = getattr(opp_team, "team_id", None) if opp_team is not None else None
    opp_acq = (
        client.get_acquisition_info(team_id=opp_id, matchup_period=target_period)
        if opp_id is not None
        else {"made": None, "limit": None, "remaining": None}
    )
    opp_recent_moves = (
        client.get_recent_team_moves(team_id=opp_id, since_date=week_start, limit=60)
        if opp_id is not None
        else []
    )
    all_recent_moves = client.get_recent_team_moves(since_date=week_start, limit=40)

    opp_strengths = [c["category"] for c in categories if c["status"] in ("SAFE_LOSS", "LEAN_LOSS")]
    my_strengths = [c["category"] for c in categories if c["status"] in ("SAFE_WIN", "LEAN_WIN")]
    swing_targets = [c["category"] for c in categories if c["status"] in ("SWING_WIN", "SWING_LOSS")]

    ir_alerts = []
    for pl, ev in raw_today_lineup.get("ir_players", []):
        st = str(getattr(pl, "injuryStatus", "OUT") or "OUT").upper()
        exp_ret = get_expected_return_date(pl)
        if st not in ("OUT", "SUSPENSION"):
            ir_alerts.append(f"{pl.name} is on IR with status {st} — check if they can be activated!")
        elif exp_ret is not None and exp_ret <= today_slate + timedelta(days=1):
            ir_alerts.append(
                f"{pl.name} is on IR with expected return {exp_ret} — prepare to activate!"
            )

    defensive_alerts = _build_defensive_bench_alerts(categories, days_left, raw_today_lineup)

    return {
        "slate_date": str(today_slate),
        "matchup_period": target_period,
        "current_matchup_period": info["current_matchup_period"],
        "reg_season_count": info.get("reg_season_count", 20),
        "total_matchup_periods": info.get("total_matchup_periods", 22),
        "total_fantasy_weeks": info.get("total_fantasy_weeks", 24),
        "is_current_week": is_current,
        "week_start": str(week_start),
        "week_end": str(week_end),
        "days_left_in_week": days_left,
        "my_team": {
            "team_id": client.cfg["my_team_id"],
            "team_name": getattr(my_team, "team_name", ""),
            "team_abbrev": getattr(my_team, "team_abbrev", "ME"),
            "standing": getattr(my_team, "standing", None),
            "record": f"{getattr(my_team, 'wins', 0)}-{getattr(my_team, 'losses', 0)}-{getattr(my_team, 'ties', 0)}",
            "acquisitions": my_acq,
            "active_games_remaining": my_sim["total_active_games"],
            "benched_games_remaining": my_sim["total_benched_games"],
        },
        "opponent": {
            "team_id": opp_id,
            "team_name": getattr(opp_team, "team_name", "Unknown") if opp_team else "Unknown",
            "team_abbrev": getattr(opp_team, "team_abbrev", "OPP") if opp_team else "OPP",
            "standing": getattr(opp_team, "standing", None) if opp_team else None,
            "record": (
                f"{getattr(opp_team, 'wins', 0)}-{getattr(opp_team, 'losses', 0)}-{getattr(opp_team, 'ties', 0)}"
                if opp_team
                else ""
            ),
            "acquisitions": opp_acq,
            "active_games_remaining": opp_sim["total_active_games"],
            "benched_games_remaining": opp_sim["total_benched_games"],
            "recent_moves": opp_recent_moves,
        },
        "team_injury_boosts": team_injury_boosts,
        "weekly_injury_boosts": weekly_injury_boosts,
        "live_score": live_score,
        "projected_score": proj_score,
        "categories": categories,
        "swing_weights": swing_weights,
        "strategy_summary": {
            "my_strengths": my_strengths,
            "opp_strengths": opp_strengths,
            "swing_targets": swing_targets,
            "ir_alerts": ir_alerts,
            "defensive_alerts": defensive_alerts,
        },
        "my_schedule_calendar": my_sim["daily"],
        "opp_schedule_calendar": opp_sim["daily"],
        "empty_slots_by_day": my_sim["empty_slots_by_day"],
        "today_lineup": today_lineup,
        "league_recent_moves": all_recent_moves[:15],
    }
