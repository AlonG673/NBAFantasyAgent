import math
from config import COUNTING_CATS, DEFAULT_CAT_WEIGHTS
from lineup_optimizer import get_blended_stats

Z_CATS = COUNTING_CATS + ["TO", "FG_IMP", "FT_IMP"]


def _mean_std(vals: list[float]) -> tuple[float, float]:
    if not vals:
        return 0.0, 1.0
    n = len(vals)
    mean = sum(vals) / n
    var = sum((v - mean) ** 2 for v in vals) / max(1, n)
    std = math.sqrt(var)
    return mean, (std if std > 1e-6 else 1.0)


def build_league_zscore_baseline(all_players: list) -> dict:
    """
    Computes population mean/std across active NBA rotation players (rostered + top FAs)
    for true 9-CAT Z-score normalization, including volume-weighted FG% and FT% impact.
    """
    seen: set[str] = set()
    player_stats: list[dict[str, float]] = []
    tot_fgm = 0.0
    tot_fga = 0.0
    tot_ftm = 0.0
    tot_fta = 0.0

    for p in all_players:
        name = getattr(p, "name", None)
        if not name or name in seen:
            continue
        seen.add(name)
        st = get_blended_stats(p)
        if st.get("PTS", 0.0) <= 0.5 and st.get("FGA", 0.0) <= 0.5:
            continue
        player_stats.append(st)
        tot_fgm += st.get("FGM", 0.0)
        tot_fga += st.get("FGA", 0.0)
        tot_ftm += st.get("FTM", 0.0)
        tot_fta += st.get("FTA", 0.0)

    avg_fg = (tot_fgm / tot_fga) if tot_fga > 0 else 0.47
    avg_ft = (tot_ftm / tot_fta) if tot_fta > 0 else 0.79

    buckets: dict[str, list[float]] = {c: [] for c in Z_CATS}
    for st in player_stats:
        for c in COUNTING_CATS + ["TO"]:
            buckets[c].append(st.get(c, 0.0))
        buckets["FG_IMP"].append(st.get("FGM", 0.0) - avg_fg * st.get("FGA", 0.0))
        buckets["FT_IMP"].append(st.get("FTM", 0.0) - avg_ft * st.get("FTA", 0.0))

    stats_dist = {c: _mean_std(vals) for c, vals in buckets.items()}
    return {
        "avg_fg": round(avg_fg, 4),
        "avg_ft": round(avg_ft, 4),
        "dist": stats_dist,
        "sample_size": len(player_stats),
    }


def compute_player_zscore(
    player,
    baseline: dict,
    swing_weights: dict[str, float] | None = None,
) -> dict:
    """Returns per-category Z-scores and weighted 9-CAT total Z-score for a player."""
    st = get_blended_stats(player)
    dist = baseline["dist"]
    avg_fg = baseline["avg_fg"]
    avg_ft = baseline["avg_ft"]
    weights = swing_weights or DEFAULT_CAT_WEIGHTS

    z_map: dict[str, float] = {}
    for c in COUNTING_CATS:
        m, s = dist[c]
        z_map[c] = round((st.get(c, 0.0) - m) / s, 2)

    m_to, s_to = dist["TO"]
    z_map["TO"] = round((m_to - st.get("TO", 0.0)) / s_to, 2)

    fg_imp = st.get("FGM", 0.0) - avg_fg * st.get("FGA", 0.0)
    m_fg, s_fg = dist["FG_IMP"]
    z_map["FG%"] = round((fg_imp - m_fg) / s_fg, 2)

    ft_imp = st.get("FTM", 0.0) - avg_ft * st.get("FTA", 0.0)
    m_ft, s_ft = dist["FT_IMP"]
    z_map["FT%"] = round((ft_imp - m_ft) / s_ft, 2)

    # Matchup-adjusted multiplier relative to default weights
    total_z = 0.0
    for cat, z_val in z_map.items():
        rel_w = weights.get(cat, DEFAULT_CAT_WEIGHTS.get(cat, 1.0)) / DEFAULT_CAT_WEIGHTS.get(cat, 1.0)
        total_z += z_val * rel_w

    return {
        "total_z": round(total_z, 2),
        "per_cat_z": z_map,
        "fg_pct": round(st["FGM"] / st["FGA"], 3) if st.get("FGA", 0.0) > 0 else None,
        "ft_pct": round(st["FTM"] / st["FTA"], 3) if st.get("FTA", 0.0) > 0 else None,
        "fga": round(st.get("FGA", 0.0), 1),
        "fta": round(st.get("FTA", 0.0), 1),
    }


def evaluate_pct_risk(
    z_info: dict,
    swing_targets: list[str] | None = None,
) -> list[str]:
    """Warns when a pickup threatens a close FG%/FT% swing category, or highlights a boost."""
    swing_set = set(swing_targets or [])
    notes: list[str] = []
    per_z = z_info.get("per_cat_z", {})

    if "FT%" in swing_set and z_info.get("ft_pct") is not None:
        ft_z = per_z.get("FT%", 0.0)
        ft_pct = z_info["ft_pct"] * 100
        if ft_z <= -0.75 and z_info.get("fta", 0.0) >= 2.0:
            notes.append(f"⚠️ FT% risk: {ft_pct:.1f}% (may hurt swing cat)")
        elif ft_z >= 0.65 and z_info.get("fta", 0.0) >= 2.0:
            notes.append(f"✅ Boosts FT%: {ft_pct:.1f}%")

    if "FG%" in swing_set and z_info.get("fg_pct") is not None:
        fg_z = per_z.get("FG%", 0.0)
        fg_pct = z_info["fg_pct"] * 100
        if fg_z <= -0.75 and z_info.get("fga", 0.0) >= 7.0:
            notes.append(f"⚠️ FG% risk: {fg_pct:.1f}% (may hurt swing cat)")
        elif fg_z >= 0.65 and z_info.get("fga", 0.0) >= 6.0:
            notes.append(f"✅ Boosts FG%: {fg_pct:.1f}%")

    return notes
