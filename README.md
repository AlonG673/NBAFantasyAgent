# NBA Fantasy 9-CAT Agent (`NBAFantasyAgent`)

A local analytics and AI strategy assistant for **ESPN Fantasy Basketball (9-CAT Head-to-Head)** leagues, built to maximize weekly category wins, optimize daily 6-slot active lineups, manage smart streaming, and adapt strategy against each opponent in real time.

## Key Features

- **Two-Sided Weekly Matchup Simulator:** Combines live ESPN box scores with day-by-day remaining-week 6-slot projections for both you and your opponent.
- **Exact 6-Slot Lineup Optimizer:** Optimizes `C`, `G`, `G`, `F`, `F`, `UT` daily using blended recency stats (`30% last_7 + 40% last_15 + 30% season`), opponent defensive/pace multipliers, and back-to-back (B2B) risk.
- **Injury & Usage Boost Engine:** Pulls ESPN's NBA injury feed for expected return dates, return-day minutes ramps, IR activation alerts, and teammate usage boosts when stars are out.
- **Split Daily & Weekly Waiver Scanner:** Separates immediate tonight streams from rest-of-week pickups, weights league-wide 9-CAT Z-scores and FG%/FT% volume risk, and protects core drafted players.
- **What-If Simulator & Playoff Prep:** Tests 1-for-1 or 2-for-1 swaps/trades under the 6-active-slot rule and projects game counts across fantasy playoff periods.
- **AI Strategy Coach (Gemini + Deterministic Fallback):** Answers grounded matchup questions via Google Gemini, with a deterministic analytical brief available even without an API key.

---

## 1. League Rules & Scoring Model

- **Platform:** ESPN Fantasy Basketball (`9-CAT Head-to-Head Each Category`).
- **Scoring Categories:** `PTS`, `REB`, `AST`, `3PM`, `STL`, `BLK`, `FG%`, `FT%`, `TO`.
- **Roster & Active Lineup Structure:**
  - 12 active roster spots + 2 `IR` slots (`12 + 2 IR`).
  - **Only 6 active slots count per day:** `C`, `G`, `G`, `F`, `F`, `UT` (`UTIL`).
  - On heavy NBA game nights, extra players sit on the bench and do not score; games on lighter nights with empty active slots carry full marginal value.
- **Weekly Acquisition Limits:** Dynamically computed from league settings (`matchup_acquisition_limit` and `matchup_limit_per_scoring_period`) using active NBA game days per matchup period (`_count_active_nba_days_in_period`).

---

## 2. Project Structure

```text
NBAFantasyAgent/
├── .env.example            # Template for required environment variables
├── .gitignore              # Excludes .env, .venv, __pycache__, and IDE files
├── requirements.txt        # Python dependencies
├── config.py               # .env loading, 9-CAT constants, 6 active slots, NBA slate date shift (12h)
├── espn_client.py          # ESPN API wrapper: rosters, Free Agents (schedule hydration), box scores, acquisitions, moves
├── injury_model.py         # Play probability estimation + teammate usage/minutes boost when rotation players are OUT
├── matchup_model.py        # 30-team NBA defensive & pace profiles, Back-to-Back (B2B) detection, dynamic category weights
├── lineup_optimizer.py     # Blended stats (30% last_7 + 40% last_15 + 30% total) & exact 6-slot daily optimization
├── zscore_model.py         # League-wide 9-CAT Z-score model & volume-weighted FG%/FT% swing risk evaluation
├── weekly_simulator.py     # Two-sided day-by-day weekly simulator (live + projected end-of-week + IR/bench alerts)
├── whatif_simulator.py     # What-If add/drop/trade simulator (before vs. after) + playoff schedule report
├── waiver_scanner.py       # Split Daily (tonight) & Weekly (rest-of-week) waiver scanner with core-player protection
├── agent_tools.py          # FantasyDataEngine helper methods for league standings and team injury impact
├── gemini_agent.py         # Gemini (google-genai) integration with model fallback + deterministic strategy brief
├── web_app.py              # FastAPI local server (/api/dashboard, /api/chat, /api/whatif, /api/health)
├── FantasyNBA.bat          # Windows launcher script that starts the server and opens the dashboard
├── static/
│   ├── index.html          # English web dashboard: live vs. projected 9-CAT, lineup, waiver wire, What-If, playoffs & chat
│   ├── team_icon.ico       # Desktop/browser icon
│   ├── team_logo.png
│   └── team_logo.svg
├── main.py                 # Terminal (CLI) full matchup summary
├── debug_check.py          # Quick diagnostic script for inspecting ESPN player/league objects
└── Archive/                # Early exploratory prototypes and scratch scripts
```

---

## 3. Setup & Installation

### Prerequisites
- Python 3.11+
- A private or public ESPN Fantasy Basketball league (`ESPN_LEAGUE_ID`, `MY_TEAM_ID`, and for private leagues `ESPN_S2` and `SWID` cookies)
- Optional: a Google AI Studio `GEMINI_API_KEY` for interactive AI strategy chat (the dashboard works in deterministic analytical mode even without it)

### 1. Create a virtual environment and install dependencies

**Windows (PowerShell):**
```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

**macOS / Linux:**
```bash
python3 -m venv .venv
./.venv/bin/python -m pip install -r requirements.txt
```

### 2. Configure `.env`
Copy `.env.example` to `.env` and fill in your credentials (never commit `.env` to Git):

```env
ESPN_LEAGUE_ID=your_league_id
ESPN_YEAR=2027
MY_TEAM_ID=your_team_id
ESPN_S2=your_espn_s2_cookie
SWID={your_swid_cookie}
GEMINI_API_KEY=your_gemini_api_key
# Optional: override default Gemini model fallback chain
# GEMINI_MODEL=gemini-3.5-flash-lite
```

---

## 4. Running the Application

### Option A: Web Dashboard (FastAPI + UI)

**Windows (PowerShell):**
```powershell
.\.venv\Scripts\python.exe -m uvicorn web_app:app --host 127.0.0.1 --port 8000
```

**macOS / Linux:**
```bash
./.venv/bin/python -m uvicorn web_app:app --host 127.0.0.1 --port 8000
```

Then open `http://127.0.0.1:8000/?refresh=true` in your browser (or double-click `FantasyNBA.bat` on Windows).

### Option B: CLI Summary

**Windows (PowerShell):**
```powershell
.\.venv\Scripts\python.exe main.py
```

**macOS / Linux:**
```bash
./.venv/bin/python main.py
```

---

## 5. Core Logic Highlights

1. **Acquisitions, Active Game Days & Schedule Hydration (`espn_client.py`):**
   - Weekly acquisitions are read from `transactionCounter.matchupAcquisitionTotals[str(period)]` (only adds count toward the limit).
   - Weekly acquisition limits scale dynamically with active NBA game days (`_count_active_nba_days_in_period`).
   - Transaction timestamps in `get_recent_team_moves` align to ESPN's `08:00 UTC` scoring rollover.
   - Because `espn_api` omits `.schedule` on `free_agents()`, `get_free_agents` hydrates schedules from rostered NBA teams.
2. **Double-Counting Prevention on Game Days (`weekly_simulator.py`):**
   - On `today_slate` during an active week, end-of-week projections only simulate games that have not tipped off yet (`tipped_off == False`), avoiding double-counting stats already included in live `box_scores`.
   - The **"Today's Optimal Lineup"** panel always displays all 6 optimal starters for the day regardless of tipoff time.
3. **Injury Return Dates, Usage Boosts, Z-Scores & B2B (`espn_client.py`, `injury_model.py`, `zscore_model.py`, `matchup_model.py`):**
   - Pulls ESPN's public NBA injury feed (`_fetch_nba_injury_report`) to inject `expected_return_date` and `injury_news_comment`.
   - Computes per-day play probabilities, return-day minutes ramps, and teammate vacancy boosts (`build_weekly_injury_boosts`).
   - Evaluates league-wide Z-scores and flags FG%/FT% risk (`evaluate_pct_risk`) when shooting percentages are swing categories.
4. **Split Waiver Scanner & Weekly Pacing (`waiver_scanner.py`):**
   - Splits recommendations into **Daily Stream (Tonight)** and **Weekly Stream (Rest of Week)** while protecting drafted/core players via `hold_score`.
   - Recommends `0`, `1`, or `2` moves today based on open lineup slots and remaining acquisitions across remaining game days.
5. **Volume-Aware Category & Shooting Percentage Classification (`weekly_simulator.py`, `lineup_optimizer.py`):**
   - Classifies every category into `SAFE_WIN`, `LEAN_WIN`, `SWING_WIN`, `SWING_LOSS`, `LEAN_LOSS`, or `SAFE_LOSS`, boosting weights (`x1.65`) on realistic swing categories.
   - `FG%` and `FT%` aggregate actual `FGM / FGA` and `FTM / FTA` (live + projected) and estimate win probability using remaining shot volume and variance (`_estimate_pct_outlook`).

---

## 6. Troubleshooting

- **ESPN Auth / 401 Error:** Your `ESPN_S2` cookie expired. Log in to ESPN in your browser, copy the updated `espn_s2` cookie, and update `.env`.
- **Gemini `503` / `404` Error:** The server automatically falls back across `DEFAULT_GEMINI_MODELS` in `gemini_agent.py`. You can also pin a model with `GEMINI_MODEL` in `.env`.
- **Dashboard out of sync after an ESPN roster move:** Click **Refresh from ESPN** in the top bar.
