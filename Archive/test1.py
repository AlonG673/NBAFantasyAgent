import os
from dotenv import load_dotenv
from espn_api.basketball import League

load_dotenv()

league_id = int(os.environ["ESPN_LEAGUE_ID"])
year = int(os.environ.get("ESPN_YEAR", "2027"))
my_team_id = int(os.environ["MY_TEAM_ID"])
espn_s2 = os.environ["ESPN_S2"]
swid = os.environ["SWID"]


def main():
    league = League(league_id=league_id, year=year, espn_s2=espn_s2, swid=swid)
    my_team = league.get_team_data(my_team_id)

    print(f"Team: {my_team.team_name}")
    print("Roster:", [p.name for p in my_team.roster])

    if my_team.roster:
        first_player = my_team.roster[0]
        print("\n--- First player fields ---")
        print(first_player.name, vars(first_player))


if __name__ == "__main__":
    main()