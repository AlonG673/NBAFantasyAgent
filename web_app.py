from datetime import date, datetime
from pathlib import Path
from typing import Any
from fastapi import FastAPI, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from agent_tools import FantasyDataEngine
from config import get_current_slate_date, get_gemini_api_key
from espn_client import ESPNClient
from gemini_agent import build_deterministic_brief, chat_with_agent
from waiver_scanner import scan_waiver_opportunities
from weekly_simulator import simulate_weekly_matchup
from whatif_simulator import compute_playoff_schedule_report, simulate_roster_swap

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

app = FastAPI(title="Fantasy NBA 9-CAT Agent")
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

_state: dict[str, Any] = {
    "client": None,
    "free_agents": None,
    "dashboards": {},
}


class ChatRequest(BaseModel):
    message: str
    history: list[dict[str, str]] = []
    period: int | None = None
    api_key: str | None = None


class WhatIfRequest(BaseModel):
    add_names: list[str] = []
    drop_names: list[str] = []
    period: int | None = None


def _get_client(force_refresh: bool = False) -> ESPNClient:
    if _state["client"] is None:
        _state["client"] = ESPNClient()
    elif force_refresh:
        _state["client"].refresh()
        _state["free_agents"] = None
        _state["dashboards"] = {}
    return _state["client"]


def _build_dashboard(period: int | None = None, force_refresh: bool = False) -> dict[str, Any]:
    client = _get_client(force_refresh=force_refresh)
    target_period = period or client.get_current_matchup_period()

    if not force_refresh and target_period in _state["dashboards"]:
        return _state["dashboards"][target_period]

    slate_date = get_current_slate_date()
    if _state["free_agents"] is None:
        _state["free_agents"] = client.get_free_agents(size=200)

    sim = simulate_weekly_matchup(
        client,
        matchup_period=target_period,
        ref_slate_date=slate_date,
        free_agents=_state["free_agents"],
    )

    week_start = date.fromisoformat(sim["week_start"])
    week_end = date.fromisoformat(sim["week_end"])
    waiver = scan_waiver_opportunities(
        roster=client.get_roster(),
        free_agents=_state["free_agents"],
        lineup_result=sim["today_lineup"],
        slate_date=slate_date,
        acquisition_info=sim["my_team"]["acquisitions"],
        cat_weights=sim["swing_weights"],
        empty_slots_by_day=sim["empty_slots_by_day"],
        swing_targets=sim["strategy_summary"]["swing_targets"],
        week_start=week_start,
        week_end=week_end,
        is_current_week=sim["is_current_week"],
        team_injury_boosts=sim.get("weekly_injury_boosts") or sim.get("team_injury_boosts"),
        top_n=8,
    )

    engine = FantasyDataEngine(client=client, fa_size=200)
    standings = engine.get_league_teams_comparison()
    playoffs = compute_playoff_schedule_report(client, free_agents=_state["free_agents"])
    my_roster_names = sorted({p.name for p in client.get_roster()})
    pool_player_names = sorted({
        p.name
        for t in (getattr(client.league, "teams", []) or [])
        for p in (getattr(t, "roster", []) or [])
        if getattr(t, "team_id", None) != client.cfg["my_team_id"]
    } | {p.name for p in (_state["free_agents"] or [])})

    now_local = datetime.now()
    payload = {
        "simulation": sim,
        "waiver": waiver,
        "standings": standings,
        "playoffs": playoffs,
        "my_roster_names": my_roster_names,
        "pool_player_names": pool_player_names,
        "gemini_configured": bool(get_gemini_api_key()),
        "last_updated": now_local.strftime("%d/%m/%Y %H:%M:%S"),
        "last_updated_iso": now_local.isoformat(timespec="seconds"),
    }
    payload["brief"] = build_deterministic_brief(payload)
    _state["dashboards"][target_period] = payload
    return payload


@app.get("/")
def serve_index():
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        return JSONResponse({"error": "static/index.html not found"}, status_code=404)
    return FileResponse(str(index_path))


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "gemini_configured": bool(get_gemini_api_key()),
    }


@app.get("/api/dashboard")
def get_dashboard(
    period: int | None = Query(default=None),
    refresh: bool = Query(default=False),
):
    return _build_dashboard(period=period, force_refresh=refresh)


@app.post("/api/chat")
def post_chat(req: ChatRequest):
    dashboard = _build_dashboard(period=req.period, force_refresh=False)
    result = chat_with_agent(
        message=req.message,
        history=req.history,
        dashboard_data=dashboard,
        api_key_override=req.api_key,
    )
    return result


@app.post("/api/whatif")
def post_whatif(req: WhatIfRequest):
    client = _get_client(force_refresh=False)
    if _state["free_agents"] is None:
        _state["free_agents"] = client.get_free_agents(size=200)
    return simulate_roster_swap(
        client=client,
        add_names=req.add_names,
        drop_names=req.drop_names,
        matchup_period=req.period,
        free_agents=_state["free_agents"],
    )


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("web_app:app", host="127.0.0.1", port=8000, reload=False)
