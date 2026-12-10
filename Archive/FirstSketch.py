# Initial code skeleton (detecting today's games, injuries, and legal 6-slot assignment)
import os
from itertools import combinations
from dotenv import load_dotenv
from espn_api.basketball import League

load_dotenv()

league_id = int(os.environ["ESPN_LEAGUE_ID"])
year = int(os.environ.get("ESPN_YEAR", "2027"))
my_team_id = int(os.environ["MY_TEAM_ID"])
espn_s2 = os.environ["ESPN_S2"]
swid = os.environ["SWID"]


SLOTS = ["C", "G", "G", "F", "F", "UTIL"]
GUARD_POS = {"PG", "SG", "G"}
FORWARD_POS = {"SF", "PF", "F"}
CENTER_POS = {"C"}


def can_fill_slot(eligible_positions: set[str], slot: str) -> bool:
    if slot == "UTIL":
        return True
    if slot == "C":
        return bool(eligible_positions & CENTER_POS)
    if slot == "G":
        return bool(eligible_positions & GUARD_POS)
    if slot == "F":
        return bool(eligible_positions & FORWARD_POS)
    return False


def assign_lineup(players: list[dict]) -> tuple[dict[str, dict], list[dict]]:
    """
    Attempts to assign up to 6 players into the legal active slots.
    Returns (slot_assignment, remaining_or_benched_players).
    """
    best_assignment: dict[str, dict] = {}
    best_score = -1.0

    # Limited to combinations of up to 6 players available to play today
    available = [p for p in players if p["plays_today"] and p["injury_status"] != "OUT"]
    max_k = min(len(SLOTS), len(available))

    for k in range(max_k, -1, -1):
        for combo in combinations(available, k):
            # Check legal slot fit with simple backtracking
            def backtrack(idx: int, used_slots: set[int], current_map: dict[str, dict]) -> dict[str, dict] | None:
                if idx == len(combo):
                    return current_map
                player = combo[idx]
                for s_idx, slot_name in enumerate(SLOTS):
                    if s_idx not in used_slots and can_fill_slot(player["positions"], slot_name):
                        used_slots.add(s_idx)
                        current_map[f"{slot_name}_{s_idx}"] = player
                        res = backtrack(idx + 1, used_slots, current_map)
                        if res is not None:
                            return res
                        del current_map[f"{slot_name}_{s_idx}"]
                        used_slots.remove(s_idx)
                return None

            valid_map = backtrack(0, set(), {})
            if valid_map is not None:
                combo_score = sum(p["target_score"] for p in combo)
                if combo_score > best_score:
                    best_score = combo_score
                    best_assignment = valid_map

    chosen_ids = {id(p) for p in best_assignment.values()}
    bench_or_unassigned = [p for p in players if id(p) not in chosen_ids]
    return best_assignment, bench_or_unassigned


def preview_my_team():
    league = League(league_id=LEAGUE_ID, year=YEAR, espn_s2=ESPN_S2, swid=SWID)
    my_team = league.get_team_data(MY_TEAM_ID)
    moves_used = getattr(my_team, "acquisitions_this_week", None)
    print(f"Team: {my_team.team_name} | Moves used this week: {moves_used}/7")

    parsed_players = []
    for player in my_team.roster:
        # Note: in espn-api, pro_pos_team / schedule fields may vary by version;
        # inspect the player object to verify available attributes in your environment.
        elig = set(getattr(player, "eligibleSlots", []) or [])
        pos_names = set()
        if getattr(player, "position", None):
            pos_names.add(player.position)

        # Temporary placeholder score before connecting category matchup weights
        avg_stats = player.stats.get(f"{YEAR}_total", {}).get("avg", {})
        temp_score = (
            avg_stats.get("PTS", 0) * 1.0
            + avg_stats.get("REB", 0) * 1.2
            + avg_stats.get("AST", 0) * 1.5
            + avg_stats.get("STL", 0) * 3.0
            + avg_stats.get("BLK", 0) * 3.0
            + avg_stats.get("3PM", 0) * 1.5
            - avg_stats.get("TO", 0) * 1.5
        )

        parsed_players.append({
            "name": player.name,
            "positions": pos_names,
            "lineup_slot": getattr(player, "lineupSlot", ""),
            "injury_status": getattr(player, "injuryStatus", "ACTIVE"),
            "plays_today": getattr(player, "pro_team_playing_today", True),
            "target_score": temp_score,
        })

    lineup, bench = assign_lineup(parsed_players)
    print("\n--- Suggested Active Lineup (Up to 6) ---")
    for slot_key, p in lineup.items():
        print(f"{slot_key}: {p['name']} ({p['injury_status']}) | score={p['target_score']:.1f}")

    print("\n--- Remaining / Bench / Injuries ---")
    for p in bench:
        print(f"{p['name']} | plays_today={p['plays_today']} | status={p['injury_status']}")


if __name__ == "__main__":
    preview_my_team()