import re
import unicodedata
from datetime import date, datetime, timedelta, timezone
import requests
from espn_api.basketball import League
from config import get_current_slate_date, get_nba_slate_date, load_espn_config

_NBA_INJURIES_URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries"
_TEAM_NAME_ALIASES = {
    "atlanta hawks": "ATL",
    "boston celtics": "BOS",
    "brooklyn nets": "BKN",
    "charlotte hornets": "CHA",
    "chicago bulls": "CHI",
    "cleveland cavaliers": "CLE",
    "dallas mavericks": "DAL",
    "denver nuggets": "DEN",
    "detroit pistons": "DET",
    "golden state warriors": "GSW",
    "houston rockets": "HOU",
    "indiana pacers": "IND",
    "la clippers": "LAC",
    "los angeles clippers": "LAC",
    "los angeles lakers": "LAL",
    "memphis grizzlies": "MEM",
    "miami heat": "MIA",
    "milwaukee bucks": "MIL",
    "minnesota timberwolves": "MIN",
    "new orleans pelicans": "NOP",
    "new york knicks": "NYK",
    "oklahoma city thunder": "OKC",
    "orlando magic": "ORL",
    "philadelphia 76ers": "PHL",
    "phoenix suns": "PHO",
    "portland trail blazers": "POR",
    "sacramento kings": "SAC",
    "san antonio spurs": "SAS",
    "toronto raptors": "TOR",
    "utah jazz": "UTA",
    "washington wizards": "WAS",
}
_PRO_TEAM_CANON = {
    "PHI": "PHL",
    "PHX": "PHO",
    "GS": "GSW",
    "NY": "NYK",
    "NO": "NOP",
    "SA": "SAS",
    "UTAH": "UTA",
    "WSH": "WAS",
}


def _norm_name(name: str) -> str:
    s = unicodedata.normalize("NFKD", str(name or "")).encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"[^a-z0-9\s]", " ", s.lower())
    tokens = [t for t in s.split() if t not in ("jr", "sr", "ii", "iii", "iv", "v")]
    return " ".join(tokens)


def _canon_team(team: str | None) -> str:
    t = str(team or "").strip().upper()
    return _PRO_TEAM_CANON.get(t, t)


def _extract_athlete_id(athlete: dict) -> int | None:
    raw_id = athlete.get("id")
    if isinstance(raw_id, int) or (isinstance(raw_id, str) and raw_id.isdigit()):
        return int(raw_id)
    for link in athlete.get("links", []) or []:
        href = str(link.get("href", "") or "")
        m = re.search(r"/id/(\d+)(?:/|$)", href)
        if m:
            return int(m.group(1))
    return None


def _parse_iso_date(val: str | None) -> date | None:
    if not val or not isinstance(val, str):
        return None
    try:
        return date.fromisoformat(val[:10])
    except ValueError:
        return None


def _extract_stat_map(raw_stats: dict | None) -> dict[str, dict]:
    """Normalizes ESPN box-score stats dict into {cat: {'value': float, 'result': str|None}}."""
    out: dict[str, dict] = {}
    if not isinstance(raw_stats, dict):
        return out
    for cat, entry in raw_stats.items():
        if isinstance(entry, dict) and isinstance(entry.get("value"), (int, float)):
            out[cat] = {
                "value": float(entry["value"]),
                "result": entry.get("result"),
            }
        elif isinstance(entry, (int, float)):
            out[cat] = {"value": float(entry), "result": None}
    return out


class ESPNClient:
    """Wrapper around espn_api League with live matchup, transaction, and roster helpers."""

    def __init__(self, cfg: dict | None = None):
        self.cfg = cfg if cfg is not None else load_espn_config()
        self.league: League | None = None
        self.my_team = None
        self._raw_league: dict | None = None
        self._injury_report: dict[str, dict] = {"by_id": {}, "by_name_team": {}, "by_name": {}}
        self.refresh()

    def _fetch_nba_injury_report(self) -> dict[str, dict]:
        """Fetches ESPN NBA public injury feed containing expected returnDate and blurbs."""
        by_id: dict[int, dict] = {}
        by_name_team: dict[tuple[str, str], dict] = {}
        by_name: dict[str, dict] = {}
        try:
            resp = requests.get(_NBA_INJURIES_URL, timeout=6)
            resp.raise_for_status()
            payload = resp.json()
        except Exception:
            return {"by_id": by_id, "by_name_team": by_name_team, "by_name": by_name}

        for team_block in payload.get("injuries", []) or []:
            team_name_key = str(team_block.get("displayName", "") or "").strip().lower()
            team_abbr = _TEAM_NAME_ALIASES.get(team_name_key, "")
            for item in team_block.get("injuries", []) or []:
                athlete = item.get("athlete") or {}
                disp_name = str(athlete.get("displayName") or "").strip()
                if not disp_name:
                    continue
                details = item.get("details") or {}
                ret_date = _parse_iso_date(details.get("returnDate"))
                short_c = str(item.get("shortComment") or "").strip()
                long_c = str(item.get("longComment") or "").strip()
                fantasy_st = str((details.get("fantasyStatus") or {}).get("abbreviation") or "").upper()
                entry = {
                    "return_date": ret_date,
                    "status": str(item.get("status") or "").strip(),
                    "fantasy_status": fantasy_st,
                    "short_comment": short_c,
                    "long_comment": long_c,
                    "updated": str(item.get("date") or "").strip(),
                    "detail": " ".join(
                        p for p in (details.get("side"), details.get("type"), details.get("detail")) if p
                    ),
                }
                aid = _extract_athlete_id(athlete)
                if aid is not None:
                    by_id[aid] = entry
                n_key = _norm_name(disp_name)
                if n_key:
                    if team_abbr:
                        by_name_team[(n_key, team_abbr)] = entry
                    by_name[n_key] = entry
        return {"by_id": by_id, "by_name_team": by_name_team, "by_name": by_name}

    def _apply_injury_report(self, players: list) -> None:
        """Hydrates expected_return_date and injury news onto ESPN Player objects."""
        rep = self._injury_report
        by_id = rep.get("by_id") or {}
        by_name_team = rep.get("by_name_team") or {}
        by_name = rep.get("by_name") or {}
        if not (by_id or by_name_team or by_name):
            return

        for p in players:
            pid = getattr(p, "playerId", None)
            n_key = _norm_name(getattr(p, "name", ""))
            t_key = _canon_team(getattr(p, "proTeam", ""))
            entry = None
            if isinstance(pid, int) and pid in by_id:
                entry = by_id[pid]
            elif n_key and t_key and (n_key, t_key) in by_name_team:
                entry = by_name_team[(n_key, t_key)]
            elif n_key and n_key in by_name:
                entry = by_name[n_key]

            if not entry:
                continue

            if entry.get("return_date") is not None and getattr(p, "expected_return_date", None) is None:
                p.expected_return_date = entry["return_date"]
            comment = entry.get("short_comment") or entry.get("long_comment") or ""
            if comment:
                p.injury_news_comment = comment
                if not getattr(p, "news", None):
                    p.news = [{
                        "published": entry.get("updated", ""),
                        "headline": entry.get("short_comment", ""),
                        "story": entry.get("long_comment", ""),
                    }]
            if entry.get("detail"):
                p.injury_detail = entry["detail"]

    def refresh(self) -> None:
        """Reloads league, teams, injury return dates, and raw transaction metadata from ESPN."""
        self.league = League(
            league_id=self.cfg["league_id"],
            year=self.cfg["year"],
            espn_s2=self.cfg["espn_s2"],
            swid=self.cfg["swid"],
        )
        self.my_team = self.league.get_team_data(self.cfg["my_team_id"])
        try:
            self._raw_league = self.league.espn_request.get_league()
        except Exception:
            self._raw_league = None
        self._injury_report = self._fetch_nba_injury_report()
        all_rostered = [
            p
            for t in (getattr(self.league, "teams", []) or [])
            for p in (getattr(t, "roster", []) or [])
        ]
        self._apply_injury_report(all_rostered)

    def get_team_by_id(self, team_id: int):
        for t in getattr(self.league, "teams", []) or []:
            if getattr(t, "team_id", None) == team_id:
                return t
        return None

    def get_roster(self, team_id: int | None = None) -> list:
        team = self.my_team if team_id is None else self.get_team_by_id(team_id)
        return list(getattr(team, "roster", []) or [])

    def get_free_agents(self, size: int = 200) -> list:
        try:
            fas = list(self.league.free_agents(size=size) or [])
        except Exception:
            return []

        # espn_api omits .schedule on free_agents(); hydrate from rostered NBA team schedules
        team_schedules: dict[str, dict] = {}
        for t in getattr(self.league, "teams", []) or []:
            for p in getattr(t, "roster", []) or []:
                pro_team = getattr(p, "proTeam", None)
                sched = getattr(p, "schedule", None)
                if pro_team and isinstance(sched, dict) and sched and pro_team not in team_schedules:
                    team_schedules[pro_team] = sched

        for fa in fas:
            if not getattr(fa, "schedule", None):
                pro_team = getattr(fa, "proTeam", None)
                if pro_team in team_schedules:
                    fa.schedule = team_schedules[pro_team]
        self._apply_injury_report(fas)
        return fas

    def get_box_scores(self, matchup_period: int | None = None) -> list:
        try:
            if matchup_period is not None:
                return list(self.league.box_scores(matchup_period=matchup_period) or [])
            return list(self.league.box_scores() or [])
        except Exception:
            return []

    def get_current_matchup_period(self) -> int:
        return int(getattr(self.league, "currentMatchupPeriod", 1) or 1)

    def _get_matchup_week_count(self, matchup_period: int) -> int:
        settings = getattr(self.league, "settings", None)
        mp_map = getattr(settings, "matchup_periods", None) or {}
        weeks = mp_map.get(str(matchup_period))
        if isinstance(weeks, list) and weeks:
            return len(weeks)
        return 1

    def get_matchup_date_range(
        self,
        matchup_period: int | None = None,
        ref_slate_date: date | None = None,
    ) -> tuple[date, date]:
        """Returns (week_start_monday, week_end_sunday) for the requested matchup period."""
        current_period = self.get_current_matchup_period()
        target_period = matchup_period if matchup_period is not None else current_period
        today_slate = ref_slate_date if ref_slate_date is not None else get_current_slate_date()

        cur_monday = today_slate - timedelta(days=today_slate.weekday())
        settings = getattr(self.league, "settings", None)
        mp_map = getattr(settings, "matchup_periods", None) or {}

        def _weeks_for(p: int) -> int:
            w = mp_map.get(str(p))
            return len(w) if isinstance(w, list) and w else 1

        if target_period == current_period:
            week_start = cur_monday
        elif target_period > current_period:
            offset_weeks = sum(_weeks_for(p) for p in range(current_period, target_period))
            week_start = cur_monday + timedelta(days=7 * offset_weeks)
        else:
            offset_weeks = sum(_weeks_for(p) for p in range(target_period, current_period))
            week_start = cur_monday - timedelta(days=7 * offset_weeks)

        total_days = 7 * _weeks_for(target_period)
        week_end = week_start + timedelta(days=total_days - 1)
        return week_start, week_end

    def _count_active_nba_days_in_period(self, period: int) -> int:
        """Counts distinct NBA game slate days inside the matchup period (for per-scoring-period limits)."""
        ws, we = self.get_matchup_date_range(period)
        active_days: set[date] = set()
        for t in getattr(self.league, "teams", []) or []:
            for p in getattr(t, "roster", []) or []:
                for game in (getattr(p, "schedule", None) or {}).values():
                    if not isinstance(game, dict):
                        continue
                    game_dt = game.get("date")
                    if isinstance(game_dt, datetime):
                        g_date = get_nba_slate_date(game_dt)
                        if ws <= g_date <= we:
                            active_days.add(g_date)
        return len(active_days) if active_days else (7 * self._get_matchup_week_count(period))

    def get_acquisition_info(
        self,
        team_id: int | None = None,
        matchup_period: int | None = None,
    ) -> dict:
        """Returns exact weekly acquisitions used, limit, and remaining for a team."""
        tid = self.cfg["my_team_id"] if team_id is None else team_id
        period = matchup_period if matchup_period is not None else self.get_current_matchup_period()
        team_obj = self.get_team_by_id(tid)
        season_made = getattr(team_obj, "acquisitions", None)
        if not isinstance(season_made, int):
            season_made = None

        settings = getattr(self.league, "settings", None)
        limit: int | None = None
        if settings is not None:
            raw_limit = getattr(settings, "matchup_acquisition_limit", None)
            per_day = bool(getattr(settings, "matchup_limit_per_scoring_period", False))
            if isinstance(raw_limit, (int, float)) and raw_limit > 0:
                scoring_days = (
                    self._count_active_nba_days_in_period(period)
                    if per_day
                    else 7 * self._get_matchup_week_count(period)
                )
                limit = int(round(raw_limit)) * scoring_days if per_day else int(round(raw_limit))
            else:
                acq_limit = getattr(settings, "acquisition_limit", None)
                if isinstance(acq_limit, int) and acq_limit > 0:
                    limit = acq_limit

        made_in_period: int | None = None
        if isinstance(self._raw_league, dict):
            for raw_team in self._raw_league.get("teams", []) or []:
                if raw_team.get("id") == tid:
                    tx_counter = raw_team.get("transactionCounter") or {}
                    per_period_map = tx_counter.get("matchupAcquisitionTotals") or {}
                    val = per_period_map.get(str(period))
                    if isinstance(val, (int, float)):
                        made_in_period = int(val)
                    elif period >= self.get_current_matchup_period() or isinstance(per_period_map, dict):
                        made_in_period = 0
                    break

        remaining: int | None = None
        if isinstance(made_in_period, int) and isinstance(limit, int):
            remaining = max(0, limit - made_in_period)

        return {
            "team_id": tid,
            "matchup_period": period,
            "made": made_in_period,
            "limit": limit,
            "remaining": remaining,
            "season_made": season_made,
        }

    def get_matchup_info(
        self,
        matchup_period: int | None = None,
        ref_slate_date: date | None = None,
    ) -> dict:
        """Resolves my team, opponent team, live stats, and date window for a matchup period."""
        current_period = self.get_current_matchup_period()
        target_period = matchup_period if matchup_period is not None else current_period
        my_id = self.cfg["my_team_id"]
        week_start, week_end = self.get_matchup_date_range(target_period, ref_slate_date)

        opp_team = None
        my_live: dict[str, dict] = {}
        opp_live: dict[str, dict] = {}
        is_current = target_period == current_period

        if is_current:
            for bs in self.get_box_scores():
                home_team = getattr(bs, "home_team", None)
                away_team = getattr(bs, "away_team", None)
                home_id = getattr(home_team, "team_id", None)
                away_id = getattr(away_team, "team_id", None)
                if home_id == my_id or away_id == my_id:
                    is_home = home_id == my_id
                    opp_team = away_team if is_home else home_team
                    my_live = _extract_stat_map(getattr(bs, "home_stats" if is_home else "away_stats", None))
                    opp_live = _extract_stat_map(getattr(bs, "away_stats" if is_home else "home_stats", None))
                    break

        if opp_team is None:
            schedule = getattr(self.my_team, "schedule", []) or []
            idx = target_period - 1
            if 0 <= idx < len(schedule):
                m = schedule[idx]
                home_team = getattr(m, "home_team", None)
                away_team = getattr(m, "away_team", None)
                if getattr(home_team, "team_id", None) == my_id:
                    opp_team = away_team
                elif getattr(away_team, "team_id", None) == my_id:
                    opp_team = home_team

        settings = getattr(self.league, "settings", None)
        reg_season_count = int(getattr(settings, "reg_season_count", 20) or 20)
        mp_map = getattr(settings, "matchup_periods", None) or {}
        total_periods = len(mp_map) if mp_map else reg_season_count
        total_fantasy_weeks = sum(len(v) if isinstance(v, list) else 1 for v in mp_map.values()) if mp_map else total_periods

        return {
            "matchup_period": target_period,
            "current_matchup_period": current_period,
            "reg_season_count": reg_season_count,
            "total_matchup_periods": total_periods,
            "total_fantasy_weeks": total_fantasy_weeks,
            "is_current": is_current,
            "week_start": week_start,
            "week_end": week_end,
            "my_team": self.my_team,
            "opp_team": opp_team,
            "my_live_stats": my_live,
            "opp_live_stats": opp_live,
        }

    def get_recent_team_moves(
        self,
        team_id: int | None = None,
        since_date: date | None = None,
        limit: int = 60,
    ) -> list[dict]:
        """Returns recent add/drop/trade events, optionally filtered to a team and start date."""
        try:
            activities = list(self.league.recent_activity(size=limit) or [])
        except Exception:
            return []

        moves: list[dict] = []
        for act in activities:
            ts_ms = getattr(act, "date", None)
            if not isinstance(ts_ms, (int, float)):
                continue
            dt_utc = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc).replace(tzinfo=None)
            # ESPN fantasy scoring day rolls over at 08:00 UTC (midnight PST)
            s_date = (dt_utc - timedelta(hours=8)).date()
            if since_date is not None and s_date < since_date:
                continue

            for entry in getattr(act, "actions", []) or []:
                if not isinstance(entry, (tuple, list)) or len(entry) < 3:
                    continue
                t_obj, action, player_name = entry[0], str(entry[1]), str(entry[2])
                tid = getattr(t_obj, "team_id", None)
                tname = getattr(t_obj, "team_name", "")
                if team_id is not None and tid != team_id:
                    continue
                moves.append({
                    "timestamp_ms": int(ts_ms),
                    "slate_date": str(s_date),
                    "time_utc": dt_utc.strftime("%Y-%m-%d %H:%M"),
                    "team_id": tid,
                    "team_name": tname,
                    "action": action,
                    "player_name": player_name,
                })

        moves.sort(key=lambda m: m["timestamp_ms"], reverse=True)
        return moves
