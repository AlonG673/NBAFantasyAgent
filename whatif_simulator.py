from datetime import date
from config import ALL_NINE_CATS, DEFAULT_CAT_WEIGHTS, get_current_slate_date
from espn_client import ESPNClient
from injury_model import build_weekly_injury_boosts
from matchup_model import get_game_on_date
from weekly_simulator import _get_live_val, simulate_team_window


def _find_players_by_name(names: list[str], pool: list) -> tuple[list, list[str]]:
    by_lower = {getattr(p, "name", "").strip().lower(): p for p in pool if getattr(p, "name", None)}
    found = []
    missing = []
    for raw in names:
        key = raw.strip().lower()
        if not key:
            continue
        if key in by_lower:
            found.append(by_lower[key])
        else:
            # Partial substring fallback
            match = next((p for lname, p in by_lower.items() if key in lname), None)
            if match is not None:
                found.append(match)
            else:
                missing.append(raw)
    return found, missing


def simulate_roster_swap(
    client: ESPNClient,
    add_names: list[str],
    drop_names: list[str],
    matchup_period: int | None = None,
    free_agents: list | None = None,
) -> dict:
    """
    Simulates adding/dropping or trading players on my roster and compares
    Before vs After 9-CAT weekly projections using exact 6-slot daily optimization.
    """
    today_slate = get_current_slate_date()
    info = client.get_matchup_info(matchup_period=matchup_period, ref_slate_date=today_slate)
    is_current = info["is_current"]
    week_start = info["week_start"]
    week_end = info["week_end"]
    sim_start = max(today_slate, week_start)

    my_roster = list(getattr(info["my_team"], "roster", []) or [])
    opp_roster = list(getattr(info["opp_team"], "roster", []) or []) if info["opp_team"] is not None else []

    all_players = [
        p
        for t in (getattr(client.league, "teams", []) or [])
        for p in (getattr(t, "roster", []) or [])
    ]
    if free_agents:
        all_players.extend(free_agents)

    to_add, missing_add = _find_players_by_name(add_names, all_players)
    to_drop, missing_drop = _find_players_by_name(drop_names, my_roster)
    if missing_add or missing_drop:
        return {
            "ok": False,
            "error": f"Players not found: add={missing_add}, drop={missing_drop}",
        }

    drop_set = {p.name for p in to_drop}
    add_set = {p.name for p in to_add}
    modified_roster = [p for p in my_roster if p.name not in drop_set]
    existing_names = {p.name for p in modified_roster}
    for p in to_add:
        if p.name not in existing_names:
            modified_roster.append(p)

    boosts = build_weekly_injury_boosts(all_players, sim_start, week_end, ref_today=today_slate)

    before_sim = simulate_team_window(
        roster=my_roster,
        start_date=sim_start,
        end_date=week_end,
        cat_weights=DEFAULT_CAT_WEIGHTS,
        today_slate=today_slate,
        only_upcoming_today=is_current,
        team_injury_boosts=boosts,
    )
    after_sim = simulate_team_window(
        roster=modified_roster,
        start_date=sim_start,
        end_date=week_end,
        cat_weights=DEFAULT_CAT_WEIGHTS,
        today_slate=today_slate,
        only_upcoming_today=is_current,
        team_injury_boosts=boosts,
    )
    opp_sim = simulate_team_window(
        roster=opp_roster,
        start_date=sim_start,
        end_date=week_end,
        cat_weights=DEFAULT_CAT_WEIGHTS,
        today_slate=today_slate,
        only_upcoming_today=is_current,
        team_injury_boosts=boosts,
    )

    my_live = info["my_live_stats"] if is_current else {}
    opp_live = info["opp_live_stats"] if is_current else {}

    def _total_for(rem_totals: dict, live_map: dict) -> dict[str, float]:
        out: dict[str, float] = {}
        for c in ALL_NINE_CATS:
            if c == "FG%":
                fgm = _get_live_val(live_map, "FGM") + rem_totals["FGM"]
                fga = _get_live_val(live_map, "FGA") + rem_totals["FGA"]
                out[c] = round(fgm / fga, 4) if fga > 0 else 0.0
            elif c == "FT%":
                ftm = _get_live_val(live_map, "FTM") + rem_totals["FTM"]
                fta = _get_live_val(live_map, "FTA") + rem_totals["FTA"]
                out[c] = round(ftm / fta, 4) if fta > 0 else 0.0
            else:
                out[c] = round(_get_live_val(live_map, c) + rem_totals.get(c, 0.0), 1)
        return out

    b_tot = _total_for(before_sim["totals"], my_live)
    a_tot = _total_for(after_sim["totals"], my_live)
    o_tot = _total_for(opp_sim["totals"], opp_live)

    before_score = {"wins": 0, "losses": 0, "ties": 0}
    after_score = {"wins": 0, "losses": 0, "ties": 0}
    category_deltas = []

    for c in ALL_NINE_CATS:
        bv, av, ov = b_tot[c], a_tot[c], o_tot[c]
        b_diff = (ov - bv) if c == "TO" else (bv - ov)
        a_diff = (ov - av) if c == "TO" else (av - ov)

        b_win = b_diff > 1e-6
        a_win = a_diff > 1e-6

        if b_win:
            before_score["wins"] += 1
        elif b_diff < -1e-6:
            before_score["losses"] += 1
        else:
            before_score["ties"] += 1

        if a_win:
            after_score["wins"] += 1
        elif a_diff < -1e-6:
            after_score["losses"] += 1
        else:
            after_score["ties"] += 1

        if not b_win and a_win:
            flip = "WIN_GAINED"
        elif b_win and not a_win:
            flip = "LOSS_CONCEDED"
        else:
            flip = "UNCHANGED"

        category_deltas.append({
            "category": c,
            "before": bv,
            "after": av,
            "opp": ov,
            "change": round(av - bv, 4 if c in ("FG%", "FT%") else 1),
            "before_win": b_win,
            "after_win": a_win,
            "flip": flip,
        })

    return {
        "ok": True,
        "matchup_period": info["matchup_period"],
        "added": sorted(add_set),
        "dropped": sorted(drop_set),
        "before_score": before_score,
        "after_score": after_score,
        "net_wins_delta": after_score["wins"] - before_score["wins"],
        "before_active_games": before_sim["total_active_games"],
        "after_active_games": after_sim["total_active_games"],
        "category_deltas": category_deltas,
    }


def _count_games_in_range(player, start_d: date, end_d: date) -> int:
    from datetime import timedelta
    cnt = 0
    cur = start_d
    while cur <= end_d:
        if get_game_on_date(player, cur) is not None:
            cnt += 1
        cur += timedelta(days=1)
    return cnt


def compute_playoff_schedule_report(client: ESPNClient, free_agents: list | None = None) -> dict:
    """Computes game counts across ESPN playoff matchup periods (e.g. periods 21 and 22)."""
    settings = getattr(client.league, "settings", None)
    reg_count = int(getattr(settings, "reg_season_count", 20) or 20)
    mp_map = getattr(settings, "matchup_periods", None) or {}
    playoff_periods = sorted(int(k) for k in mp_map.keys() if int(k) > reg_count)
    if not playoff_periods:
        playoff_periods = [reg_count + 1, reg_count + 2]

    today_slate = get_current_slate_date()
    ranges = []
    for p in playoff_periods[:2]:
        ws, we = client.get_matchup_date_range(p, ref_slate_date=today_slate)
        ranges.append({"period": p, "start": str(ws), "end": str(we), "ws": ws, "we": we})

    my_roster = client.get_roster()
    roster_rows = []
    for pl in my_roster:
        counts = {f"p{r['period']}": _count_games_in_range(pl, r["ws"], r["we"]) for r in ranges}
        total = sum(counts.values())
        roster_rows.append({
            "name": pl.name,
            "pro_team": str(getattr(pl, "proTeam", "") or "").upper(),
            "lineup_slot": getattr(pl, "lineupSlot", None),
            "counts": counts,
            "total": total,
        })
    roster_rows.sort(key=lambda x: x["total"], reverse=True)

    fa_rows = []
    for fa in (free_agents or [])[:60]:
        counts = {f"p{r['period']}": _count_games_in_range(fa, r["ws"], r["we"]) for r in ranges}
        total = sum(counts.values())
        if total > 0:
            fa_rows.append({
                "name": fa.name,
                "pro_team": str(getattr(fa, "proTeam", "") or "").upper(),
                "counts": counts,
                "total": total,
            })
    fa_rows.sort(key=lambda x: x["total"], reverse=True)

    return {
        "periods": [{"period": r["period"], "start": r["start"], "end": r["end"]} for r in ranges],
        "my_roster": roster_rows,
        "top_free_agents": fa_rows[:8],
    }
