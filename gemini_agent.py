import json
import os
from typing import Any
from config import get_gemini_api_key

DEFAULT_GEMINI_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-3.6-flash",
    "gemini-3.1-flash-lite",
)

SYSTEM_INSTRUCTION = """You are an expert strategic NBA Fantasy coach for a 9-CAT Head-to-Head league (8 teams, top 4 make the playoffs).
League rules:
- Each roster has 12 active players + 2 IR spots, but only 6 active lineup slots count toward scoring each day: C, F, F, G, G, UTIL.
- 9 categories: PTS, REB, AST, 3PM, STL, BLK, FG%, FT%, TO (lower turnovers = better).
- Weekly acquisition limit: typically 7 acquisitions per standard week (1 per active NBA game day).

Ironclad rules for your responses:
1. Rely strictly on the live data and numbers provided by the simulation engine context. Never invent stats or games.
2. Always account for active-slot congestion: on heavy slates extra players sit on the bench and don't count, so games on days with empty slots (empty_slots > 0) are worth far more.
3. Focus on realistic swing categories (SWING_WIN / SWING_LOSS) — be optimistic yet realistic and disciplined. If a category is lost (SAFE_LOSS), advise punting it rather than wasting acquisitions.
4. Answer in clear, concise, actionable English with short bullet points."""


def _compact_context(dashboard_data: dict[str, Any]) -> dict[str, Any]:
    """Builds a compact, token-efficient snapshot of the live dashboard for Gemini."""
    sim = dashboard_data.get("simulation", {})
    waiver = dashboard_data.get("waiver", {})
    today = sim.get("today_lineup", {})

    return {
        "slate_date": sim.get("slate_date"),
        "matchup_period": sim.get("matchup_period"),
        "week_window": f"{sim.get('week_start')} .. {sim.get('week_end')}",
        "is_current_week": sim.get("is_current_week"),
        "days_left_in_week": sim.get("days_left_in_week"),
        "my_team": sim.get("my_team"),
        "opponent": {
            "team_name": sim.get("opponent", {}).get("team_name"),
            "standing": sim.get("opponent", {}).get("standing"),
            "record": sim.get("opponent", {}).get("record"),
            "acquisitions": sim.get("opponent", {}).get("acquisitions"),
            "active_games_remaining": sim.get("opponent", {}).get("active_games_remaining"),
            "recent_moves": sim.get("opponent", {}).get("recent_moves", [])[:8],
        },
        "live_score": sim.get("live_score"),
        "projected_score": sim.get("projected_score"),
        "categories": sim.get("categories"),
        "strategy_summary": sim.get("strategy_summary"),
        "empty_slots_by_day": sim.get("empty_slots_by_day"),
        "today_starters": [
            {
                "slot": s.get("slot"),
                "name": s.get("name"),
                "opp": s.get("opp"),
                "play_prob": s.get("play_prob"),
                "score": s.get("expected_score"),
            }
            for s in today.get("starters", [])
        ],
        "today_benched": [
            {"name": b.get("name"), "opp": b.get("opp"), "play_prob": b.get("play_prob")}
            for b in today.get("benched_playing", [])
        ],
        "today_out": [
            {
                "name": o.get("name"),
                "reason": o.get("injury_reason"),
                "expected_return_date": o.get("expected_return_date"),
            }
            for o in today.get("out_playing", [])
        ],
        "daily_waiver_candidates": waiver.get("daily_candidates", [])[:5],
        "weekly_waiver_candidates": waiver.get("weekly_candidates", [])[:5],
        "team_injury_boosts": sim.get("team_injury_boosts", {}),
        "droppable_bottom_3": waiver.get("droppable_bottom_3", []),
        "league_standings": dashboard_data.get("standings", []),
    }


def build_deterministic_brief(dashboard_data: dict[str, Any]) -> str:
    """Produces a clean English strategy summary directly from simulation math (no LLM required)."""
    sim = dashboard_data.get("simulation", {})
    waiver = dashboard_data.get("waiver", {})
    strat = sim.get("strategy_summary", {})
    opp = sim.get("opponent", {})
    my_acq = sim.get("my_team", {}).get("acquisitions", {})
    opp_acq = opp.get("acquisitions", {})
    proj = sim.get("projected_score", {})

    lines = [
        f"Week {sim.get('matchup_period')} matchup vs **{opp.get('team_name', 'Opponent')}** "
        f"(Record {opp.get('record', '-')}, Standing #{opp.get('standing', '-')}).",
        f"Realistic end-of-week projection: **{proj.get('wins', 0)}-{proj.get('losses', 0)}-{proj.get('ties', 0)}**.",
    ]

    if my_acq.get("remaining") is not None:
        lines.append(
            f"Acquisitions remaining this week: You **{my_acq.get('remaining')}/{my_acq.get('limit')}**, "
            f"Opponent **{opp_acq.get('remaining', '?')}/{opp_acq.get('limit', '?')}**."
        )

    if strat.get("my_strengths"):
        lines.append("Your solid strengths: " + ", ".join(strat["my_strengths"]) + ".")
    if strat.get("opp_strengths"):
        lines.append("Opponent strengths (avoid chasing): " + ", ".join(strat["opp_strengths"]) + ".")
    if strat.get("swing_targets"):
        lines.append("**Key swing categories this week:** " + ", ".join(strat["swing_targets"]) + ".")

    for c in sim.get("categories", []):
        if c.get("category") in ("FG%", "FT%") and c.get("my_live_detail") and c.get("opp_live_detail"):
            if c.get("status") in ("SWING_WIN", "SWING_LOSS", "LEAN_LOSS"):
                wp = round(float(c.get("win_prob", 0.5)) * 100)
                lines.append(
                    f"{c['category']}: Live {c['my_live_detail']} vs {c['opp_live_detail']} "
                    f"(projected gap {c.get('makes_gap', 0):+.1f} makes, win prob ~{wp}%)."
                )

    empty_days = [
        f"{d} ({cnt} slots)"
        for d, cnt in (sim.get("empty_slots_by_day") or {}).items()
        if cnt > 0
    ]
    if empty_days:
        lines.append("Days with open spots in your 6-slot lineup: " + ", ".join(empty_days) + ".")

    top_cands = waiver.get("candidates", [])
    if top_cands:
        top = top_cands[0]
        drop_txt = f" for {top['suggested_drop']}" if top.get("suggested_drop") else ""
        lines.append(
            f"Top Waiver recommendation: **{top['name']}** ({top['pro_team']}, "
            f"{top['games_remaining']} games, {top['empty_slot_games']} on open-slot days){drop_txt}."
        )

    for alert in (strat.get("ir_alerts") or []) + (strat.get("defensive_alerts") or []):
        lines.append(f"Alert: {alert}")

    return "\n".join(f"• {line}" for line in lines)


def chat_with_agent(
    message: str,
    history: list[dict[str, str]],
    dashboard_data: dict[str, Any],
    api_key_override: str | None = None,
) -> dict[str, Any]:
    """Queries Gemini with grounded matchup context, or returns deterministic fallback."""
    api_key = (api_key_override or "").strip() or get_gemini_api_key()
    if not api_key:
        return {
            "reply": (
                "`GEMINI_API_KEY` is not configured in `.env` (or in the API key field above).\n\n"
                "Meanwhile, here is the deterministic analytical summary from live data:\n"
                + build_deterministic_brief(dashboard_data)
            ),
            "used_llm": False,
        }

    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key)
    ctx_json = json.dumps(_compact_context(dashboard_data), ensure_ascii=False)

    contents: list[types.Content] = []
    contents.append(
        types.Content(
            role="user",
            parts=[types.Part.from_text(text=f"Here is the live ESPN matchup data (JSON):\n{ctx_json}")],
        )
    )
    contents.append(
        types.Content(
            role="model",
            parts=[types.Part.from_text(text="I have received the live simulation data. How can I help you win this week?")],
        )
    )

    for msg in history[-8:]:
        role = "user" if msg.get("role") == "user" else "model"
        txt = (msg.get("text") or "").strip()
        if txt:
            contents.append(types.Content(role=role, parts=[types.Part.from_text(text=txt)]))

    contents.append(types.Content(role="user", parts=[types.Part.from_text(text=message)]))

    env_model = os.environ.get("GEMINI_MODEL", "").strip()
    candidate_models = [env_model] if env_model else list(DEFAULT_GEMINI_MODELS)

    last_exc: Exception | None = None
    for model_name in candidate_models:
        try:
            resp = client.models.generate_content(
                model=model_name,
                contents=contents,
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_INSTRUCTION,
                    temperature=0.35,
                ),
            )
            reply_text = (resp.text or "").strip() or build_deterministic_brief(dashboard_data)
            return {"reply": reply_text, "used_llm": True, "model": model_name}
        except Exception as exc:
            last_exc = exc
            err_str = str(exc)
            if any(code in err_str for code in ("404", "NOT_FOUND", "503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED")):
                continue
            break

    return {
        "reply": f"Gemini API error ({last_exc}).\n\nDeterministic summary from live data:\n{build_deterministic_brief(dashboard_data)}",
        "used_llm": False,
        "error": str(last_exc),
    }
