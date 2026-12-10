import os
import re
from datetime import date, datetime, timedelta
from config import get_current_slate_date

_MULTI_WEEK_RE = re.compile(
    r"\b(\d+\s*-\s*\d+\s*weeks?|two\s+weeks|three\s+weeks|four\s+weeks|"
    r"several\s+weeks|multiple\s+weeks|months?|indefinitely|"
    r"out\s+for\s+the\s+season|rest\s+of\s+the\s+season|torn\s+acl|surgery)\b"
)


def get_expected_return_date(player) -> date | None:
    exp_return = getattr(player, "expected_return_date", None)
    if isinstance(exp_return, datetime):
        return exp_return.date()
    if isinstance(exp_return, date):
        return exp_return
    if isinstance(exp_return, str) and len(exp_return.strip()) >= 10:
        try:
            return date.fromisoformat(exp_return.strip()[:10])
        except ValueError:
            return None
    return None


def _extract_news_text(player) -> str:
    parts: list[str] = []
    comment = getattr(player, "injury_news_comment", None)
    if comment:
        parts.append(str(comment))

    news_obj = getattr(player, "news", None)
    if isinstance(news_obj, dict) and news_obj:
        for key, val in news_obj.items():
            parts.append(str(key))
            if isinstance(val, dict):
                parts.extend(str(v) for v in val.values())
            elif isinstance(val, (list, tuple)):
                parts.extend(str(item) for item in val)
            else:
                parts.append(str(val))
    elif isinstance(news_obj, (list, tuple)) and news_obj:
        for item in news_obj[:3]:
            if isinstance(item, dict):
                for k in ("headline", "story", "description"):
                    if item.get(k):
                        parts.append(str(item[k]))
            else:
                parts.append(str(item))

    return " ".join(parts).lower()


def assess_play_probability(
    player,
    slate_date: date,
    ref_today: date | None = None,
) -> tuple[float, str]:
    today_ref = ref_today if ref_today is not None else get_current_slate_date()
    status = str(getattr(player, "injuryStatus", "ACTIVE") or "ACTIVE").upper()
    is_injured = bool(getattr(player, "injured", False))
    exp_return = get_expected_return_date(player)
    news_text = _extract_news_text(player)
    long_term_hint = bool(_MULTI_WEEK_RE.search(news_text))

    tonight_out_kw = ("out tonight", "ruled out for tonight", "will not play tonight", "shut down", "surgery")
    strong_out_kw = ("ruled out", "will not play", "won't play", "out tonight", "shut down", "surgery")
    doubtful_kw = ("doubtful", "unlikely", "soreness", "swelling", "setback")
    probable_kw = ("probable", "available", "expected to play", "will play", "cleared", "full practice")
    questionable_kw = ("questionable", "game-time decision", "gtd", "day-to-day", "dtd")

    if exp_return is not None and exp_return > slate_date:
        return 0.0, f"expected_return={exp_return} > {slate_date}"

    if status == "ACTIVE" and not is_injured:
        if any(w in news_text for w in ("out tonight", "ruled out", "will not play", "doubtful")):
            return 0.25, "ACTIVE with negative news signal"
        return 1.0, "ACTIVE"

    # Expected return date has arrived or passed (slate_date >= exp_return)
    if exp_return is not None:
        # Guard against ESPN placeholder next-day returnDate when blurb says multi-week absence
        if long_term_hint and exp_return <= today_ref + timedelta(days=2):
            if status in ("OUT", "SUSPENSION"):
                if slate_date <= today_ref:
                    return 0.0, f"status={status} | multi-week timeline"
                days_ahead = (slate_date - today_ref).days
                p_val = 0.15 if days_ahead <= 2 else 0.25
                return p_val, f"status={status} | multi-week timeline (+{days_ahead}d)"

        # Edge case: expected_return_date already passed before today, yet ESPN still lists OUT
        if exp_return < today_ref and status in ("OUT", "SUSPENSION"):
            if slate_date <= today_ref:
                if any(w in news_text for w in probable_kw):
                    return 0.85, f"past expected_return={exp_return} | probable news"
                return 0.05, f"still {status} past expected_return={exp_return}"
            days_from_today = (slate_date - today_ref).days
            ramp = 0.35 if days_from_today == 1 else (0.55 if days_from_today == 2 else 0.70)
            return ramp, f"overdue expected_return={exp_return} | future ramp"

        if slate_date == exp_return:
            if status == "SUSPENSION":
                return 0.90, f"suspension_return={exp_return}"
            if slate_date == today_ref and any(w in news_text for w in tonight_out_kw):
                return 0.05, f"expected_return={exp_return} | ruled out tonight"
            if any(w in news_text for w in probable_kw):
                return 0.85, f"expected_return={exp_return} | probable"
            if status == "OUT":
                prob = 0.55 if slate_date == today_ref else 0.75
                return prob, f"expected_return={exp_return} (return day)"
            if any(w in news_text for w in questionable_kw):
                return 0.58, f"expected_return={exp_return} | questionable"
            return 0.68, f"expected_return={exp_return} ({status})"

        # slate_date > exp_return and exp_return >= today_ref
        days_after = (slate_date - exp_return).days
        if status == "SUSPENSION":
            return 0.95, f"post_suspension_return={exp_return}"
        prob = 0.85 if days_after == 1 else 0.94
        return prob, f"post_expected_return={exp_return} (+{days_after}d)"

    if status in ("OUT", "SUSPENSION"):
        return 0.0, f"status={status}"

    prob = 0.60
    reasons = [f"status={status}", f"injured={is_injured}"]

    if any(w in news_text for w in strong_out_kw):
        prob = 0.10
        reasons.append("news: strong OUT signal")
    elif any(w in news_text for w in doubtful_kw):
        prob = 0.25
        reasons.append("news: doubtful signal")
    elif any(w in news_text for w in probable_kw):
        prob = 0.85
        reasons.append("news: probable/available signal")
    elif any(w in news_text for w in questionable_kw):
        prob = 0.55
        reasons.append("news: questionable/GTD signal")
    else:
        reasons.append("default DTD baseline")

    prob = max(0.0, min(1.0, round(prob, 2)))
    return prob, " | ".join(reasons)


def get_return_minutes_factor(player, slate_date: date) -> float:
    """Applies a gentle minutes-restriction discount on the first game back from an OUT stint."""
    status = str(getattr(player, "injuryStatus", "ACTIVE") or "ACTIVE").upper()
    exp_return = get_expected_return_date(player)
    if exp_return is None or status not in ("OUT", "DAY_TO_DAY"):
        return 1.0
    if slate_date == exp_return and status == "OUT":
        return 0.88
    if slate_date == exp_return + timedelta(days=1) and status == "OUT":
        return 0.94
    return 1.0


def _season_avg_pts_ast_reb(player, year: int) -> tuple[float, float, float]:
    stats_dict = getattr(player, "stats", None) or {}
    for key in (f"{year}_total", f"{year}_last_15", f"{year}_projected"):
        bucket = stats_dict.get(key)
        if isinstance(bucket, dict):
            avg = bucket.get("avg") or {}
            if avg:
                return float(avg.get("PTS", 0.0) or 0.0), float(avg.get("AST", 0.0) or 0.0), float(avg.get("REB", 0.0) or 0.0)
    return 0.0, 0.0, 0.0


def build_team_injury_boosts(
    all_players: list,
    slate_date: date,
    ref_today: date | None = None,
) -> dict[str, dict]:
    """
    Computes per-NBA-team usage/minutes boost when rotation teammates are expected OUT on slate_date.
    Returns {pro_team: {'boost_mult': float, 'missing_players': list[str], 'missing_pts': float}}.
    """
    year = int(os.environ.get("ESPN_YEAR", "2027").strip() or "2027")
    today_ref = ref_today if ref_today is not None else get_current_slate_date()
    by_team: dict[str, list] = {}
    seen_names: set[tuple[str, str]] = set()

    for p in all_players:
        pro_team = str(getattr(p, "proTeam", "") or "").upper()
        name = getattr(p, "name", "")
        if not pro_team or not name:
            continue
        key = (pro_team, name)
        if key in seen_names:
            continue
        seen_names.add(key)
        by_team.setdefault(pro_team, []).append(p)

    boosts: dict[str, dict] = {}
    for pro_team, players in by_team.items():
        missing_players: list[str] = []
        missing_pts = 0.0
        for p in players:
            prob, _ = assess_play_probability(p, slate_date, ref_today=today_ref)
            # Players with >=45% chance to play (including return-day stars) do not create a vacancy boost
            if prob > 0.45:
                continue
            pts, ast, reb = _season_avg_pts_ast_reb(p, year)
            impact = pts + 1.2 * ast + 0.8 * reb
            if pts >= 10.0 or impact >= 16.0:
                miss_weight = 1.0 - prob
                missing_players.append(p.name)
                missing_pts += pts * miss_weight

        if not missing_players or missing_pts < 8.0:
            continue

        # Scale boost smoothly: role players benefit from vacated minutes/shots
        if missing_pts >= 38:
            mult = 1.20
        elif missing_pts >= 24:
            mult = 1.14
        elif missing_pts >= 14:
            mult = 1.09
        else:
            mult = 1.05

        boosts[pro_team] = {
            "boost_mult": mult,
            "missing_players": missing_players[:3],
            "missing_pts": round(missing_pts, 1),
        }

    return boosts


def build_weekly_injury_boosts(
    all_players: list,
    start_date: date,
    end_date: date,
    ref_today: date | None = None,
) -> dict[str, dict[str, dict]]:
    """Computes date-keyed team injury boosts across [start_date, end_date] respecting return dates."""
    today_ref = ref_today if ref_today is not None else get_current_slate_date()
    by_date: dict[str, dict[str, dict]] = {}
    cur = start_date
    while cur <= end_date:
        by_date[str(cur)] = build_team_injury_boosts(all_players, cur, ref_today=today_ref)
        cur += timedelta(days=1)
    return by_date
