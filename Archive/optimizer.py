import os
from datetime import datetime, timedelta
from itertools import combinations, permutations
from dotenv import load_dotenv
from espn_api.basketball import League

load_dotenv()

LEAGUE_ID = int(os.environ["ESPN_LEAGUE_ID"])
YEAR = int(os.environ.get("ESPN_YEAR", "2027"))
MY_TEAM_ID = int(os.environ["MY_TEAM_ID"])
ESPN_S2 = os.environ["ESPN_S2"]
SWID = os.environ["SWID"]

ACTIVE_SLOTS = ["C", "G", "G", "F", "F", "UT"]
COUNTING_CATS = ["PTS", "REB", "AST", "STL", "BLK", "3PM"]

# Sample 2026-27 opponent defensive context (pts_allowed, reb_allowed, drtg).
# Higher pts_allowed / higher drtg => softer defense (multiplier > 1.0).
# Unlisted teams default to neutral baseline (113.5 pts allowed, 114.5 drtg).
OPP_DEFENSE_PROFILES = {
    "BOS": {"pts_allowed": 102.9, "reb_allowed": 44.1, "drtg": 107.8},
    "NYK": {"pts_allowed": 103.2, "reb_allowed": 40.7, "drtg": 109.8},
    "SAS": {"pts_allowed": 105.4, "reb_allowed": 42.9, "drtg": 107.1},
    "MIN": {"pts_allowed": 105.8, "reb_allowed": 42.4, "drtg": 105.4},
    "DET": {"pts_allowed": 107.2, "reb_allowed": 45.5, "drtg": 109.5},
    "HOU": {"pts_allowed": 110.2, "reb_allowed": 39.2, "drtg": 112.8},
    "OKC": {"pts_allowed": 110.4, "reb_allowed": 44.8, "drtg": 112.5},
    "POR": {"pts_allowed": 110.4, "reb_allowed": 41.5, "drtg": 110.4},
    "LAL": {"pts_allowed": 112.7, "reb_allowed": 42.2, "drtg": 112.4},
    "PHI": {"pts_allowed": 113.4, "reb_allowed": 45.4, "drtg": 114.6},
    "ATL": {"pts_allowed": 113.6, "reb_allowed": 45.9, "drtg": 109.6},
    "DEN": {"pts_allowed": 115.5, "reb_allowed": 44.1, "drtg": 116.8},
    "WAS": {"pts_allowed": 116.2, "reb_allowed": 46.8, "drtg": 117.5},
    "CLE": {"pts_allowed": 116.8, "reb_allowed": 44.2, "drtg": 118.0},
    "LAC": {"pts_allowed": 117.5, "reb_allowed": 44.1, "drtg": 117.7},
    "SAC": {"pts_allowed": 119.4, "reb_allowed": 43.6, "drtg": 120.7},
    "MIA": {"pts_allowed": 119.4, "reb_allowed": 44.8, "drtg": 116.4},
    "BKN": {"pts_allowed": 120.3, "reb_allowed": 41.6, "drtg": 120.9},
    "MIL": {"pts_allowed": 121.1, "reb_allowed": 47.4, "drtg": 120.5},
    "NOP": {"pts_allowed": 122.5, "reb_allowed": 44.9, "drtg": 119.2},
    "CHI": {"pts_allowed": 123.6, "reb_allowed": 46.4, "drtg": 119.1},
}


def get_nba_slate_date(dt: datetime) -> datetime.date:
    return (dt - timedelta(hours=12)).date()


def get_opponent_today(player, target_date) -> str | None:
    for game in player.schedule.values():
        game_dt = game.get("date")
        if isinstance(game_dt, datetime) and get_nba_slate_date(game_dt) == target_date:
            return game.get("team")
    return None


def get_matchup_multiplier(opp_team: str | None) -> float:
    if not opp_team or opp_team not in OPP_DEFENSE_PROFILES:
        return 1.0
    prof = OPP_DEFENSE_PROFILES[opp_team]
    pts_ratio = prof["pts_allowed"] / 113.5
    drtg_ratio = prof["drtg"] / 114.5
    raw_mult = 0.5 * pts_ratio + 0.5 * drtg_ratio
    # Clamp between 0.90 and 1.12 to avoid over-weighting early-season noise
    return max(0.90, min(1.12, round(raw_mult, 4)))


def get_blended_stats(player) -> dict:
    s15 = player.stats.get("2027_last_15", {}).get("avg", {})
    stot = player.stats.get("2027_total", {}).get("avg", {})
    sproj = player.stats.get("2027_projected", {}).get("avg", {})

    keys = COUNTING_CATS + ["TO", "FGM", "FGA", "FTM", "FTA"]
    result = {}
    for k in keys:
        v15 = s15.get(k)
        vtot = stot.get(k)
        vproj = sproj.get(k, 0.0)
        if v15 is not None and vtot is not None:
            result[k] = 0.6 * v15 + 0.4 * vtot
        elif vtot is not None:
            result[k] = vtot
        else:
            result[k] = vproj
    return result


def score_lineup(players_subset, opp_map: dict[str, str | None]) -> tuple[float, dict]:
    totals = {k: 0.0 for k in COUNTING_CATS + ["TO", "FGM", "FGA", "FTM", "FTA"]}
    weighted_score = 0.0

    for p in players_subset:
        st = get_blended_stats(p)
        opp = opp_map.get(p.name)
        mult = get_matchup_multiplier(opp)

        for k in totals:
            totals[k] += st.get(k, 0.0)

        p_score = (
            st["PTS"] * 1.0
            + st["REB"] * 1.2
            + st["AST"] * 1.5
            + st["STL"] * 3.0
            + st["BLK"] * 3.0
            + st["3PM"] * 1.5
            - st["TO"] * 1.0
        )
        weighted_score += p_score * mult

    fg_pct = (totals["FGM"] / totals["FGA"]) if totals["FGA"] > 0 else 0.0
    ft_pct = (totals["FTM"] / totals["FTA"]) if totals["FTA"] > 0 else 0.0
    weighted_score += (fg_pct - 0.47) * 50.0 + (ft_pct - 0.80) * 40.0

    summary = {
        **{c: round(totals[c], 1) for c in COUNTING_CATS},
        "FG%": round(fg_pct, 3),
        "FT%": round(ft_pct, 3),
        "TO": round(totals["TO"], 1),
    }
    return weighted_score, summary


def main():
    league = League(league_id=LEAGUE_ID, year=YEAR, espn_s2=ESPN_S2, swid=SWID)
    my_team = league.get_team_data(MY_TEAM_ID)

    target_date = (datetime.now() - timedelta(hours=12)).date()
    print(f"=== Lineup Optimization with Opponent Matchup for NBA Slate: {target_date} ===\n")

    healthy_playing = []
    injured_or_out = []
    opp_map = {}

    for p in my_team.roster:
        opp = get_opponent_today(p, target_date)
        if not opp:
            continue
        opp_map[p.name] = opp
        if p.injured or p.injuryStatus in ("OUT", "SUSPENSION"):
            injured_or_out.append((p, opp))
        else:
            healthy_playing.append(p)

    print(f"Healthy playing tonight ({len(healthy_playing)}):")
    for p in healthy_playing:
        opp = opp_map[p.name]
        mult = get_matchup_multiplier(opp)
        print(f"  - {p.name} ({p.proTeam}) vs {opp} | matchup_mult: {mult}")

    if injured_or_out:
        print("\nPlaying tonight but OUT/Injured:")
        for p, opp in injured_or_out:
            print(f"  - {p.name} ({p.proTeam}) vs {opp} | Status: {p.injuryStatus}")

    k = min(len(healthy_playing), len(ACTIVE_SLOTS))
    best_score = float("-inf")
    best_assignment = None
    best_summary = None

    for comb in combinations(healthy_playing, k):
        for slot_subset in combinations(ACTIVE_SLOTS, k):
            for perm in permutations(comb):
                if all(slot in player.eligibleSlots for player, slot in zip(perm, slot_subset)):
                    sc, summ = score_lineup(comb, opp_map)
                    if sc > best_score:
                        best_score = sc
                        best_assignment = list(zip(slot_subset, perm))
                        best_summary = summ
                    break

    print("\n--- Optimal Starting Lineup ---")
    if best_assignment:
        for slot, player in best_assignment:
            opp = opp_map.get(player.name)
            mult = get_matchup_multiplier(opp)
            print(f"{slot:4} -> {player.name} ({player.proTeam}) vs {opp} | mult: {mult}")
        print("\nProjected Tonight Totals:", best_summary)
    else:
        print("No valid lineup found.")


if __name__ == "__main__":
    main()