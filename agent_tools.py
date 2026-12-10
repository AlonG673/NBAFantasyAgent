from collections import defaultdict
from datetime import date
from config import COUNTING_CATS, DEFAULT_CAT_WEIGHTS
from espn_client import ESPNClient
from injury_model import assess_play_probability, get_expected_return_date
from lineup_optimizer import get_blended_stats
from matchup_model import count_remaining_games_in_week, get_opponent_on_date


def _get_days_left_in_week(slate_date: date) -> int:
    return max(0, 6 - slate_date.weekday())


def _player_pro_team(player) -> str:
    for attr in ("proTeam", "pro_team", "team"):
        val = getattr(player, attr, None)
        if val:
            return str(val).upper()
    return ""


def _summarize_player(player, slate_date: date, days_ahead: int) -> dict:
    opp = get_opponent_on_date(player, slate_date)
    play_prob, reason = assess_play_probability(player, slate_date)
    rem_games = count_remaining_games_in_week(player, slate_date, days_ahead=days_ahead)
    blended = get_blended_stats(player)

    stats_dict = getattr(player, "stats", None) or {}
    s15 = stats_dict.get("2027_last_15", {}).get("avg", {})
    stot = stats_dict.get("2027_total", {}).get("avg", {})

    # Track recent usage trend (last 15 vs season total) on key volume cats
    trend_pts = round((s15.get("PTS", 0.0) - stot.get("PTS", 0.0)), 1) if s15 and stot else 0.0
    trend_ast = round((s15.get("AST", 0.0) - stot.get("AST", 0.0)), 1) if s15 and stot else 0.0
    trend_reb = round((s15.get("REB", 0.0) - stot.get("REB", 0.0)), 1) if s15 and stot else 0.0

    exp_ret = get_expected_return_date(player)
    return {
        "name": getattr(player, "name", "Unknown"),
        "pro_team": _player_pro_team(player),
        "slots": getattr(player, "eligibleSlots", []),
        "lineup_slot": getattr(player, "lineupSlot", None),
        "injury_status": getattr(player, "injuryStatus", None),
        "injured": bool(getattr(player, "injured", False)),
        "expected_return_date": str(exp_ret) if exp_ret is not None else None,
        "playing_today": bool(opp),
        "opp_today": opp,
        "play_prob": play_prob,
        "status_reason": reason,
        "rem_games_week": rem_games,
        "blended_avg": {k: round(v, 2) for k, v in blended.items() if k in COUNTING_CATS + ["TO"]},
        "last15_vs_season_delta": {"PTS": trend_pts, "REB": trend_reb, "AST": trend_ast},
    }


class FantasyDataEngine:
    def __init__(self, client: ESPNClient | None = None, fa_size: int = 200):
        self.client = client or ESPNClient()
        self.fa_size = fa_size
        self._box_scores = None
        self._free_agents = None
        self._all_players_cache = None

    @property
    def box_scores(self):
        if self._box_scores is None:
            self._box_scores = self.client.get_box_scores()
        return self._box_scores

    @property
    def free_agents(self):
        if self._free_agents is None:
            self._free_agents = self.client.get_free_agents(size=self.fa_size)
        return self._free_agents

    def get_all_known_players(self) -> list:
        if self._all_players_cache is not None:
            return self._all_players_cache
        seen = set()
        combined = []
        for p in self.client.get_roster():
            key = (getattr(p, "name", ""), _player_pro_team(p))
            if key not in seen:
                seen.add(key)
                combined.append(p)
        for t in getattr(self.client.league, "teams", []):
            for p in getattr(t, "roster", []):
                key = (getattr(p, "name", ""), _player_pro_team(p))
                if key not in seen:
                    seen.add(key)
                    combined.append(p)
        for p in self.free_agents:
            key = (getattr(p, "name", ""), _player_pro_team(p))
            if key not in seen:
                seen.add(key)
                combined.append(p)
        self._all_players_cache = combined
        return combined

    def get_slate_overview(self, slate_date: date) -> dict:
        days_ahead = _get_days_left_in_week(slate_date)
        my_id = self.client.cfg["my_team_id"]
        acq_info = self.client.get_acquisition_info()

        opp_team_name = None
        my_score_map = {}
        opp_score_map = {}

        for bs in self.box_scores:
            home_team = getattr(bs, "home_team", None)
            away_team = getattr(bs, "away_team", None)
            home_id = getattr(home_team, "team_id", None)
            away_id = getattr(away_team, "team_id", None)
            if home_id == my_id or away_id == my_id:
                is_home = home_id == my_id
                opp_obj = away_team if is_home else home_team
                opp_team_name = getattr(opp_obj, "team_name", None)
                my_score_map = getattr(bs, "home_stats" if is_home else "away_stats", {}) or {}
                opp_score_map = getattr(bs, "away_stats" if is_home else "home_stats", {}) or {}
                break

        my_roster_summary = [
            _summarize_player(p, slate_date, days_ahead) for p in self.client.get_roster()
        ]
        playing_today_count = sum(1 for p in my_roster_summary if p["playing_today"])

        return {
            "slate_date": str(slate_date),
            "days_left_in_week": days_ahead,
            "my_team_id": my_id,
            "my_team_name": getattr(self.client.my_team, "team_name", ""),
            "opponent_team_name": opp_team_name,
            "acquisition_info": acq_info,
            "my_players_playing_today": playing_today_count,
            "my_roster_count": len(my_roster_summary),
            "current_matchup_stats_available": bool(my_score_map and opp_score_map),
        }

    def get_my_roster_breakdown(self, slate_date: date) -> list[dict]:
        days_ahead = _get_days_left_in_week(slate_date)
        return [_summarize_player(p, slate_date, days_ahead) for p in self.client.get_roster()]

    def get_opponent_analysis(self, slate_date: date) -> dict:
        days_ahead = _get_days_left_in_week(slate_date)
        my_id = self.client.cfg["my_team_id"]
        opp_team = None

        for bs in self.box_scores:
            home_team = getattr(bs, "home_team", None)
            away_team = getattr(bs, "away_team", None)
            if getattr(home_team, "team_id", None) == my_id:
                opp_team = away_team
                break
            if getattr(away_team, "team_id", None) == my_id:
                opp_team = home_team
                break

        if opp_team is None:
            return {"found": False, "reason": "No active box score matchup found."}

        opp_roster = getattr(opp_team, "roster", []) or []
        players_info = [_summarize_player(p, slate_date, days_ahead) for p in opp_roster]
        playing_today = [p for p in players_info if p["playing_today"]]
        injured_or_dtd = [
            p for p in players_info if p["injured"] or (p["injury_status"] not in (None, "", "ACTIVE", "NORMAL"))
        ]

        team_stats = getattr(opp_team, "stats", {}) or {}
        cat_snapshot = {
            k: round(float(team_stats[k]), 3)
            for k in COUNTING_CATS + ["FG%", "FT%", "TO"]
            if k in team_stats and isinstance(team_stats[k], (int, float))
        }

        return {
            "found": True,
            "opponent_team_id": getattr(opp_team, "team_id", None),
            "opponent_team_name": getattr(opp_team, "team_name", ""),
            "record": f"{getattr(opp_team, 'wins', 0)}-{getattr(opp_team, 'losses', 0)}",
            "playing_today_count": len(playing_today),
            "playing_today": playing_today,
            "injured_or_dtd": injured_or_dtd,
            "season_team_stats": cat_snapshot,
            "full_roster": players_info,
        }

    def get_team_injury_and_usage_impact(self, nba_team: str, slate_date: date) -> dict:
        target_team = nba_team.strip().upper()
        days_ahead = _get_days_left_in_week(slate_date)
        my_names = {getattr(p, "name", "") for p in self.client.get_roster()}
        fa_names = {getattr(p, "name", "") for p in self.free_agents}

        injured_players = []
        active_teammates = []

        for p in self.get_all_known_players():
            if _player_pro_team(p) != target_team:
                continue
            info = _summarize_player(p, slate_date, days_ahead)
            p_name = info["name"]
            if p_name in my_names:
                info["pool"] = "MY_ROSTER"
            elif p_name in fa_names:
                info["pool"] = "FREE_AGENT"
            else:
                info["pool"] = "OTHER_FANTASY_TEAM"

            if info["injured"] or info["play_prob"] < 0.85:
                injured_players.append(info)
            else:
                active_teammates.append(info)

        active_teammates.sort(key=lambda x: x["blended_avg"].get("PTS", 0.0), reverse=True)
        return {
            "nba_team": target_team,
            "injured_or_questionable": injured_players,
            "active_teammates": active_teammates,
        }

    def search_waiver_targets(
        self,
        slate_date: date,
        required_slots: list[str] | None = None,
        only_playing_today: bool = True,
        limit: int = 10,
    ) -> list[dict]:
        days_ahead = _get_days_left_in_week(slate_date)
        req_set = {s.upper() for s in (required_slots or [])}
        results = []

        for fa in self.free_agents:
            info = _summarize_player(fa, slate_date, days_ahead)
            if only_playing_today and not info["playing_today"]:
                continue
            if info["play_prob"] < 0.55:
                continue

            slots_upper = {str(s).upper() for s in info["slots"]}
            if req_set and not (slots_upper & req_set):
                continue

            avg = info["blended_avg"]
            composite = (
                avg.get("PTS", 0.0) * DEFAULT_CAT_WEIGHTS["PTS"]
                + avg.get("REB", 0.0) * DEFAULT_CAT_WEIGHTS["REB"]
                + avg.get("AST", 0.0) * DEFAULT_CAT_WEIGHTS["AST"]
                + avg.get("STL", 0.0) * DEFAULT_CAT_WEIGHTS["STL"]
                + avg.get("BLK", 0.0) * DEFAULT_CAT_WEIGHTS["BLK"]
                + avg.get("3PM", 0.0) * DEFAULT_CAT_WEIGHTS["3PM"]
                - avg.get("TO", 0.0) * DEFAULT_CAT_WEIGHTS["TO"]
            ) * info["play_prob"]

            info["projected_nightly_value"] = round(composite, 2)
            results.append(info)

        results.sort(key=lambda x: (x["projected_nightly_value"], x["rem_games_week"]), reverse=True)
        return results[:limit]

    def get_league_teams_comparison(self) -> list[dict]:
        teams = getattr(self.client.league, "teams", []) or []
        comparison = []
        for t in teams:
            st = getattr(t, "stats", {}) or {}
            comparison.append({
                "team_id": getattr(t, "team_id", None),
                "team_name": getattr(t, "team_name", ""),
                "record": f"{getattr(t, 'wins', 0)}-{getattr(t, 'losses', 0)}",
                "standing": getattr(t, "standing", None),
                "stats": {
                    k: round(float(st[k]), 3)
                    for k in COUNTING_CATS + ["FG%", "FT%", "TO"]
                    if k in st and isinstance(st[k], (int, float))
                },
            })
        comparison.sort(key=lambda x: (x["standing"] if x["standing"] is not None else 999))
        return comparison