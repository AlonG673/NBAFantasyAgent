from config import get_current_slate_date
from espn_client import ESPNClient
from matchup_model import get_opponent_on_date

client = ESPNClient()
slate_date = get_current_slate_date()

print("=== MY TEAM ATTRIBUTES ===")
for k, v in vars(client.my_team).items():
    if k != "roster":
        print(f"  {k}: {v}")

print("\n=== LEAGUE SETTINGS ATTRIBUTES ===")
settings = getattr(client.league, "settings", None)
if settings is not None:
    for k, v in vars(settings).items():
        print(f"  {k}: {v}")

print(f"\n=== ROSTER ON {slate_date} ===")
for p in client.get_roster():
    opp = get_opponent_on_date(p, slate_date)
    print(
        f"  {p.name:<22} | opp={str(opp):<4} | slots={getattr(p, 'eligibleSlots', [])} | "
        f"status={getattr(p, 'injuryStatus', None)} | news={getattr(p, 'news', None)}"
    )