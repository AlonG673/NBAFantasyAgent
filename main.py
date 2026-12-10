from config import get_current_slate_date
from espn_client import ESPNClient
from gemini_agent import build_deterministic_brief
from waiver_scanner import scan_waiver_opportunities
from weekly_simulator import simulate_weekly_matchup


def main():
    slate_date = get_current_slate_date()
    print(f"=== NBA Fantasy Agent | Slate Date: {slate_date} ===\n")

    client = ESPNClient()
    free_agents = client.get_free_agents(size=200)
    sim = simulate_weekly_matchup(client, ref_slate_date=slate_date, free_agents=free_agents)

    waiver = scan_waiver_opportunities(
        roster=client.get_roster(),
        free_agents=free_agents,
        lineup_result=sim["today_lineup"],
        slate_date=slate_date,
        acquisition_info=sim["my_team"]["acquisitions"],
        cat_weights=sim["swing_weights"],
        empty_slots_by_day=sim["empty_slots_by_day"],
        swing_targets=sim["strategy_summary"]["swing_targets"],
        is_current_week=sim["is_current_week"],
        team_injury_boosts=sim.get("weekly_injury_boosts") or sim.get("team_injury_boosts"),
        top_n=6,
    )

    print(f"Matchup #{sim['matchup_period']}: {sim['my_team']['team_name']} vs {sim['opponent']['team_name']}")
    print(f"Live: {sim['live_score']} | Projected End-of-Week: {sim['projected_score']}")
    print(f"Acquisitions: Me {sim['my_team']['acquisitions']} | Opp {sim['opponent']['acquisitions']}\n")

    print("[1] 9-CAT WEEKLY OUTLOOK:")
    for c in sim["categories"]:
        print(
            f"  {c['category']:<4} | Live: {c['my_live']:<6} vs {c['opp_live']:<6} | "
            f"Proj: {c['my_proj_final']:<6} vs {c['opp_proj_final']:<6} | {c['status']}"
        )

    print("\n[2] OPTIMAL TODAY LINEUP:")
    for s in sim["today_lineup"]["starters"]:
        print(f"  {s['slot']:<3} | {s['name']:<22} vs {s['opp']:<3} | Prob: {s['play_prob']:.2f} | Score: {s['expected_score']:.1f}")

    print("\n[3] WAIVER WIRE TARGETS:")
    for idx, cand in enumerate(waiver["candidates"], start=1):
        print(
            f"  #{idx} {cand['name']:<22} ({cand['pro_team']}) | "
            f"RemGames: {cand['games_remaining']} (Empty: {cand['empty_slot_games']}) | "
            f"NetGain: {cand['net_weekly_gain']:+.1f} | Drop: {cand['suggested_drop']}"
        )

    print("\n[4] STRATEGY BRIEF:")
    print(build_deterministic_brief({"simulation": sim, "waiver": waiver}))


if __name__ == "__main__":
    main()
