# SimpleBot — Version History & Changelog

---

---

## v5.5.0 — 2026-10-02 (Professional LangGraph ReAct tool loop for buy_decision)

### What changed

Upgraded `buy_decision` intent from manual coin evaluation to a fully professional
LangGraph agentic loop using proper prebuilt patterns.

**`llm/orchestrator/state.py`**

- Replaced 3 legacy fields (`eval_history`, `eval_tool_calls`, `eval_tool_results`)
  with one proper LangGraph field:
  ```python
  eval_messages: Annotated[list[BaseMessage], add_messages]
  ```
  Uses `langgraph.graph.message.add_messages` reducer — same mechanism as
  `MessagesState`. Handles message merging across parallel branches correctly.
  Messages cleared between coins via `RemoveMessage(id=m.id)`.

**`llm/orchestrator/tools/coin_evaluator.py`** (full rewrite)

Professional LangGraph patterns used:
- `@tool` decorator (`langchain_core.tools`) with proper docstrings as function schemas
- `ChatGoogleGenerativeAI` + `llm.bind_tools(EVAL_TOOLS)` — LLM decides autonomously
  which tools to call based on available context
- `ToolNode(EVAL_TOOLS, messages_key="eval_messages")` from `langgraph.prebuilt`
  — executes tool_calls emitted by LLM, appends ToolMessages to eval_messages
- `eval_tools_condition` — our `tools_condition` equivalent; routes on tool_calls presence
- `RemoveMessage` — proper LangGraph way to clear per-coin conversation history

Three tools registered:
- `get_live_price(symbol)` — current USD price + 24h change from bot_state.json
- `get_rsi(symbol)` — RSI, momentum, signal_score from bot_state.json
- `get_volume_spike(symbol)` — volume_ratio + spike flag from bot_state.json

Per-coin flow (true ReAct):
```
evaluate_coin (Gemini call 1) → tool_calls → ToolNode → evaluate_coin (Gemini call 2)
  → more tool_calls? → ToolNode → evaluate_coin (Gemini call 3)
  → verdict (no tool_calls) → pick_next_coin
```

**`llm/orchestrator/graph.py`** (updated)

Added inner tool loop wiring — exact 3-line ReAct shape from textbook:
```python
g.add_node("run_eval_tools", run_eval_tools)          # ToolNode
g.add_conditional_edges("evaluate_coin", eval_tools_condition,
    {"run_eval_tools": "run_eval_tools", "pick_next_coin": "pick_next_coin"})
g.add_edge("run_eval_tools", "evaluate_coin")          # inner loop back
```

Full graph now has two nested loops:
- Outer: `pick_next_coin ↔ _decide_next ↔ [rag+signal] ↔ evaluate_coin` (per coin)
- Inner: `evaluate_coin ↔ eval_tools_condition ↔ run_eval_tools` (ReAct tool loop)

### Gemini call budget per coin
- Best case: 1 call (RAG context sufficient, direct verdict)
- Typical: 2 calls (1 tool round-trip)
- Max: 3-4 calls (multiple tool calls in sequence)

### No security changes
- All tools read only from bot_state.json (no outbound API calls)
- No Binance API interaction from LLM path
- PROCEDURE.md followed: tests → CHANGELOG → deploy


## v5.4.0 — 2026-09-30 (LangGraph RAG orchestrator + tuning wired in)

### What changed

Built a full LangGraph StateGraph orchestrator for conversational RAG queries.
Wired ThresholdFilter, MetadataFilter, and PromptBuilder into llm_analyst.py.
Fixed max_output_tokens 256 → 512 in both sentiment and health tools.

**New module: `llm/orchestrator/`**

- `state.py` — `GraphState` TypedDict: all fields passed between nodes
- `intent_parser.py` — `parse_intent` node: lightweight Gemini call extracts
  intent (`history | trade_lookup | buy_signal | portfolio`), token list,
  date_range, and action_filter from free-form question
- `tools/rag_tool.py` — `run_rag_for_token` node: ChromaDB cosine query with
  MetadataFilter (date window) + ThresholdFilter (confidence) per token
- `tools/signal_tool.py` — `run_signal_for_token` node: market_signals last 2h
  (falls back to 24h); runs parallel to rag_tool for buy_signal intent
- `tools/portfolio_tool.py` — `run_portfolio` node: reads bot_state.json
  directly for balance, open positions, P&L, and affordability calc
- `synthesizer.py` — `synthesize` node: merges all tool results, builds
  PromptBuilder prompt, calls Gemini 2.5 Flash (max_output_tokens=512)
- `graph.py` — StateGraph + conditional edges + feedback loop + CLI entrypoint

**Graph topology**

```
START → parse_intent → [fan-out via Send()]
  portfolio  → run_portfolio
  history/trade_lookup → run_rag_for_token (one per token)
  buy_signal → run_rag_for_token + run_signal_for_token (parallel)
All tools → feedback_check → synthesize → END
Feedback: INSUFFICIENT → widen date +7d, LOW → retry; max 2 retries
```

**CLI usage**

```bash
cd /home/pramod/Documents/bot
python3 -m llm.orchestrator.graph --chat          # interactive REPL
python3 -m llm.orchestrator.graph --ask "Why did we buy HBAR yesterday?"
```

**Changed: `llm/llm_analyst.py` v5.4.0**

- Wired ThresholdFilter (min_similarity=0.70) into market_sentiment + model_health
- Wired MetadataFilter (48h for sentiment, 72h for health) before threshold filter
- Wired PromptBuilder (structured verdict/confidence prompt format)
- Raised max_output_tokens 256 → 512 in both LLM calls
- Changed model reference from gemini-3.8-flash to gemini-2.5-flash
- Added confidence + avg_similarity to returned result dict

---

## v5.3.0 — 2026-09-21 (LLM/RAG analyst system)

### What changed

Added a full RAG-backed LLM analyst layer on top of the existing ML stack.
Two new tools answer market and model-health questions using Gemini 1.5 Flash
over a ChromaDB vector store that is populated from six bot data sources.

**New files**

- `llm_analyst.py` — Two public functions:
  - `market_sentiment()` → verdict `GOOD | OK | PANIC`, 10-min cache
  - `model_health()` → verdict `HEALTHY | DEGRADED | BROKEN`, 30-min cache
  Both use lazy Gemini + ChromaDB singletons; asymmetric embeddings
  (RETRIEVAL_DOCUMENT at index time, RETRIEVAL_QUERY at query time).

- `rag/rag_indexer.py` v1.1 — Added 6th data-source chunker:
  - `chunk_market_signals()` reads `datastore/signals/market_signals.jsonl`
    (30-min BTC/FG/momentum snapshots) for incremental indexing.

**Changed files**

- `bot_server.py`:
  - Added `SIGNALS_FILE` path constant
  - Added `write_market_snapshot()` — reads bot_state.json, appends one
    JSON line to `market_signals.jsonl` (btc_rsi, fg_value, fg_zone,
    momentum, btc_drop_1h, n_positions, usd_balance, skip_rate_today,
    top_skip_reason)
  - Added `_signal_writer_thread()` daemon — fires `write_market_snapshot()`
    immediately on startup, then every 30 minutes
  - Thread started in `__main__` block alongside Flask
  - `GET /api/llm_market_sentiment` — calls `llm_analyst.market_sentiment()`,
    cached 10 min, returns 503 if Gemini key not set
  - `GET /api/llm_model_health` — calls `llm_analyst.model_health()`,
    cached 30 min, returns 503 if Gemini key not set
  - Lazy import of `llm_analyst.py` via importlib (no hard dep at startup)

### Activation required

1. Get a free Gemini API key at https://ai.google.dev (1,500 req/day free)
2. Paste key into `rag/rag_config.json` → `"gemini_api_key"`
3. Run: `python3 rag/rag_indexer.py --full`
4. New endpoints become live immediately on next bot_server.py restart

### Files changed
- `llm_analyst.py` — NEW
- `rag/rag_indexer.py` — v1.0 → v1.1 (chunk_market_signals added)
- `bot_server.py` — signal writer thread + 2 LLM API endpoints

---

## v5.2.0 — 2026-09-20 (6 new tokens: TRX, BCH, HYPE, SEI, AMP, BONK)

### What changed

Added 6 tokens confirmed available on Binance.US with USD pairs, sourced
from top-25 market cap analysis and user watchlist.

| Token | Name | Market Cap Rank | Tier |
|-------|------|-----------------|------|
| TRX | Tron | #8 | Tier 2 |
| BCH | Bitcoin Cash | #18 | Tier 2 |
| HYPE | Hyperliquid | #10 | Tier 2 |
| SEI | Sei Network | — | Tier 2 |
| AMP | Amp | — | Tier 3 |
| BONK | Bonk | — | Meme |

Settings are conservative (wide sell_pct, small trade_usd) until 2-4 weeks
of scanner data is collected on Binance.US. Tune after data is available.

### Files changed
- `tokens.txt` — 6 new symbols added in appropriate tier sections
- `tokens_config.py` — TOKEN_DATA entries with pair names, qty/price decimals, ML thresholds
- `simplebot.py` — TOKEN_SETTINGS entries for all 6 tokens

---

## v5.1.0 — 2026-09-20 (Rally mode Phase 2 — buy/sell/restart gaps closed)

### What changed

Rally mode was partially wired in v4.9.17: detector built, buy sizing active,
zero rebuy cooldown wired. But three critical gaps remained:

**Gap 1 — Sell side trail ignored rally override**
`_spike_trail_pct` on the sell path used `SPIKE_TRAIL_PCT` (1.0%) for all
positions, even rally-sized ones. `RALLY_TRAIL_PCT` from TOKEN_SETTINGS was
never applied. Fix: sell path now reads `_rally_trail_pct` from TOKEN_SETTINGS
and uses it when present (falls back to SPIKE_TRAIL_PCT for normal positions).

**Gap 2 — Rally overrides lost on restart**
`_rally_spike_activate` and `_rally_trail_pct` were stored only in TOKEN_SETTINGS
(in-memory, ephemeral). A bot restart cleared them, causing a rally position
to exit with wrong thresholds. Fix: values now also saved in `positions[sym]`
at buy time. `load_persist()` restores them to TOKEN_SETTINGS on startup.

**Gap 3 — Rally overrides not cleared after sell**
After a rally position closed, TOKEN_SETTINGS retained the overrides. Next buy
on that token could silently pick up stale rally thresholds. Fix: overrides
cleared from TOKEN_SETTINGS immediately after `del positions[sym]`.

### Files changed
- `simplebot.py` — 4 targeted edits (sell trail, buy persist, load_persist, sell cleanup)
- `tests/test_rally_detector.py` (NEW) — Phase 4 tests: 14 tests covering
  score computation, confirmation logic, price-higher filter, ranking, reset

---

## v5.0.0 — 2026-09-20 (3-model architecture — fully operational, training pipeline complete)

### What changed

**MAJOR VERSION** — All 3 models now run, vote, and train. Decision application
controlled by `3model_decision_enabled` flag (default: false = safe PR-only mode).

#### `ml_data.py` — Label tiers updated
- `compute_buy_quality()` now returns 6 labels:
  - `great`  ≤ 2h profit  → WIN
  - `good`   ≤ 24h profit → WIN  *(was ≤ 6h)*
  - `slow`   ≤ 72h profit → LOSS (capital tied up)
  - `late`   > 72h profit → **LOSS** — bad entry (profitable but wrong timing)
  - `flat`   tiny profit  → LOSS
  - `loss`   net loss     → LOSS
- `GOOD_HOLD_HOURS`: 6 → 24. `SLOW_HOLD_HOURS`: 72 (new constant).
- `late` is the key new signal: model must learn to avoid setups that take
  days to pay off even when they eventually do.

#### `bot_ml.py` — Orchestrator v5.0.0
- `predict(sym, prices, volumes, context=None)` — context param added
- Context dict forwarded to `model_experience.predict()` and `model_rule.predict()`
- **All 3 models always run** — votes always stored in `_last_votes[sym]`
- `3model_decision_enabled` flag (read from config at predict time):
  - `false` (default) → final decision = PriceRise alone (old behaviour, safe)
  - `true` → full decision table:
    - PR=BUY → BUY
    - PR=SELL → SELL
    - PR=HOLD + EXP=BUY + RULE=BUY → BUY (sub-model override)
    - else → HOLD

#### `model_only_config.json`
- Added `"3model_decision_enabled": false`

#### `train_experience.py` (NEW)
- Trains per-symbol ExperienceModel from `buy_decisions WHERE buy_quality IS NOT NULL`
- `late` rows → label=0 (explicitly penalised as LOSS)
- Feature vector: win_rate, avg_hold, streak, days_since_last_win + context
- Saves `{sym}_experience.pkl` to `models/experience/`
- No minimum row threshold

#### `train_rule.py` (NEW)
- Trains one global RuleModel from `buy_decisions + skip_decisions`
- `late` rows → label=0 (penalised as LOSS)
- Features: sig_score, btc_rsi, fg_value, btc_momentum, fg_zone, hour_utc, is_weekend, btc_price_norm
- Saves `rule_model.pkl` to `models/rule/`

#### `simulate_ml_flow.py` (NEW)
- End-to-end pipeline validator (5 stages, temp DB, no prod risk)
- Run before deploy: `python3 simulate_ml_flow.py`

### Impact on current prod
- **PriceRise model**: zero impact (doesn't use buy_quality labels)
- **Live trading**: zero impact until `3model_decision_enabled` set to `true`
- **DB schema**: no changes (late is just a new TEXT value in existing column)
- **simplebot.py**: no code changes needed (context passthrough pending)

### Deploy order
1. Copy 5 files to Mint
2. `python3 simulate_ml_flow.py` — confirm all checks pass
3. `python3 train_experience.py && python3 train_rule.py`
4. Restart bot — EXP + RULE start voting, PR still decides alone
5. Watch vote logs for a few days
6. When confident: `"3model_decision_enabled": true` in config (no restart needed)

---

## v4.9.28 — 2026-09-19 (3-model architecture — Stage 1: PriceRise extraction)

### What changed

- **`model_price_rise.py`** (NEW) — PriceRise model extracted from bot_ml.py:
  - Contains EnsembleAdapter (XGB+RF+GB), BootstrapDTAdapter, `_build_feature_row`
  - Self-contained: `init()`, `load()`, `predict()`, `get_accuracy()`, `get_buy_precision()`, `get_votes()`
  - Identical behavior to existing ensemble — just in its own file

- **`model_experience.py`** (NEW STUB) — ExperienceModel placeholder:
  - `predict()` always returns None until `train_experience.py` is built
  - Disabled by default (`experience_model_enabled: false` in config)
  - Will learn from ml_decisions.db trade history (2–3 weeks of data needed)

- **`model_rule.py`** (NEW STUB) — RuleModel placeholder:
  - `predict()` always returns None until `train_rule.py` is built
  - Disabled by default (`rule_model_enabled: false` in config)
  - Will learn from rule engine signal features (sig_score, fear_greed, btc_rsi etc.)

- **`bot_ml.py`** — Refactored to thin orchestrator:
  - Imports from model_price_rise, model_experience, model_rule
  - **Weighted voting**: PriceRise=0.50, Experience=0.30, Rule=0.20
  - **PriceRise mandatory gate**: if PriceRise ≠ BUY, result is never BUY
  - **Threshold**: weighted_score >= 0.70 required (from config)
  - When only PriceRise active (stubs disabled), normalised weight = 1.0 → BUY always passes (same as pre-3model behaviour)
  - All public API unchanged — simplebot.py needs no edits

- **`model_only_config.json`** — Extended with new fields:
  - `experience_model_enabled`, `rule_model_enabled` (both false)
  - `voting_mode`, `buy_weight_threshold`, `weights`

- **`tests/test_3model_voting.py`** (NEW) — 28 tests covering:
  - Experience + Rule stubs return None correctly
  - Mandatory gate blocks BUY when PriceRise says HOLD/SELL
  - PriceRise alone → score=1.0 → BUY passes
  - All 3 active, only PriceRise BUY → score=0.50 → HOLD (blocked)
  - PriceRise + Experience BUY → score=0.80 → passes
  - Stub None excluded from weight pool
  - Cooldown helpers work

- **`bot_ml_backup_pre_3model.py`** (NEW) — backup of old bot_ml.py

### Deployment note
No change to simplebot.py behaviour. model_only mode works identically — PriceRise is the only active model. Experience and Rule are stubs returning None. Enable them only after training via their respective train_*.py scripts (future work).

### Next stages
- Stage 2: Build `train_experience.py` + real `model_experience.py` (after 2–3 weeks of ml_decisions.db data)
- Stage 3: Build `train_rule.py` + real `model_rule.py` (after rule features are logged)

---

## v4.9.27 — 2026-09-19 (MODEL_ONLY vote threshold fix + log rotation fix)

### What changed

- **`simplebot.py`** — 2 critical fixes:
  1. **MODEL_ONLY vote threshold was impossible**: `get_ensemble_votes()` returns `{'ensemble': 'BUY'}` — 1 key, not 3. Counting `>= 2` BUY votes could never pass. Fixed all 3 vote gates:
     - Model_only BUY: now uses `predict()` return value directly (`>= 1` BUY)
     - Ensemble sell veto: `>= 2 SELL` → `>= 1 SELL`
     - Model_only sell gate: `>= 2 SELL` → `>= 1 SELL`
  2. **Log rotation never fired**: Was checking `mtime` (last modified) — updated every minute → file never "old enough". Now uses `st_birthtime` (macOS creation time). File rotates after LOG_ROTATE_DAYS (5) days as intended.

### Root cause
Votes were always `['BUY']` (1 element). `>= 2` threshold was structurally impossible. Every model_only token was blocked regardless of ML prediction.

---

## v4.9.26 — 2026-09-19 (ML fully unblocked — 3 critical fixes)

### What changed

- **`bot_ml.py`** — new `get_buy_precision(sym)` function:
  - Returns `meta["buy_precision"]` from pkl (not overall accuracy)
  - Added to `__all__`

- **`simplebot.py`** — 3 critical fixes:
  1. **Sell crash fixed**: `ml_accuracy` was never initialized in `should_sell()` scope → NameError crashed 807 times Sept 6–17. Now calls `bot_ml.get_buy_precision(symbol)` and sets `ML_SEMI_VETO=0.10`, `ML_FULL_VETO=0.35` (buy_precision thresholds, not overall accuracy).
  2. **Main loop score gate bypassed in model_only**: Line 5598 `score < time_risk_token_score_floor(sym)` now skipped when `read_model_only_mode()` is True. Previously model_only was completely blocked (NEAR scored 27–37 vs floor=52 during Sept 15–18 rally — never called should_buy()).
  3. **Model_only accuracy gate switched to buy_precision**: Was using `bot_ml.get_accuracy()` (overall accuracy, craters below 0.55 with balanced class_weight training). Now uses `bot_ml.get_buy_precision()`. UI threshold (e.g. 10%) now maps correctly — FLOW (58.7%), KAVA (46.8%), UNI (31.7%) fire; NEAR (16.7%), THETA (8.6%) blocked.

### Root cause summary
ML was 100% dead: 0/25 tokens using ML for buys. Score gate blocked model_only before should_buy() was even called. Sell function crashed 807 times. Accuracy gate used wrong metric. All 3 fixed.

---

## v4.9.24 — 2026-09-12 (ML Daily tab in dashboard + /api/ml_daily endpoint)

### What changed

- **`bot_server.py`** — new `/api/ml_daily?date=YYYY-MM-DD` endpoint:
  - Queries `ml_decisions.db` (buy_decisions, skip_decisions, sell_decisions tables)
  - Returns JSON: KPI counts (buys/skips/sells/buy-rate), per-symbol breakdowns with avg signal score / RSI / ML accuracy, ML vote distribution, top skip reasons, buy quality outcomes (6h label), sell exit reasons with P&L, hourly activity (0–23 UTC), recent buys (last 20), and available dates list for the date picker
  - Date defaults to today UTC; accepts `?date=YYYY-MM-DD` query param
  - Returns 404 if `ml_decisions.db` not found (graceful error)

- **`simplebot_dashboard.html`** — new **📅 ML Daily** nav tab:
  - Date picker auto-populated from actual dates in the DB (last 60 days)
  - Context bar: avg BTC price, BTC RSI, Fear & Greed, market
  - KPI tiles: Buys, Skips, Sells, P&L (sells), Avg Hold hours
  - Per-symbol buy table: avg price, avg signal score, avg RSI, avg ML accuracy
  - Skips by symbol (bar chart) + Sells by symbol with P&L
  - Top skip reasons (bar chart) + ML vote distribution (BUY/SELL/HOLD bars)
  - Buy quality outcomes (GREAT/GOOD/NEUTRAL/BAD) + sell exit reasons with P&L
  - Hourly heatmap: buys (green) vs skips (grey) across 24 UTC hours
  - Recent buys table: time, symbol, price, sig score, ML vote badge, ML acc, reason, quality badge

- **`ml_daily_report.py`** (NEW standalone script):
  - Standalone CLI version of the same report — queries `ml_decisions.db` directly and writes `ml_daily_{date}.html` to the datastore/training folder
  - Usage: `python3 ml_daily_report.py` (today) or `python3 ml_daily_report.py 2026-09-11`

### No changes to trading logic
- `simplebot.py` — no logic changes; version header and VERSION HISTORY updated only
- All buy/sell/veto rules are unchanged

---

## v4.9.23 — 2026-09-12 (Refactor: ML extracted to bot_ml.py — adapter pattern)

### What changed

- **`bot_ml.py`** (NEW): All ML inference logic extracted from `simplebot.py` into a dedicated module using the adapter pattern.
  - `ModelAdapter` base class — protocol every model type must satisfy (`load / predict / accuracy / name`)
  - `EnsembleAdapter` — wraps XGBoost + RF + GB ensemble `.pkl` (produced by `train_model.py`)
  - `BootstrapDTAdapter` — wraps lightweight DT from `bootstrap_model.py` (fallback when no ensemble .pkl exists)
  - `_ADAPTERS` registry — add a new model by writing a new adapter and appending to this list; `predict()` and `get_ensemble_votes()` pick it up automatically
  - `init(log_fn, tokens, models_dir, ex, ph1h=None)` — injection point; avoids circular imports; all shared state passed at startup
  - `predict(sym, prices, volumes)` → `"BUY" | "SELL" | "HOLD" | None`; stores per-adapter votes in `_last_votes[sym]`
  - `get_ensemble_votes(sym)` → `dict[str, str]` e.g. `{"ensemble": "SELL", "bootstrap": "BUY"}`
  - `get_accuracy(sym)` → ensemble accuracy preferred, bootstrap fallback
  - `in_post_ml_cooldown / set_post_ml_sell / clear_post_ml_sell` — cooldown helpers
  - `price_history_1h` — shared dict passed by reference from simplebot so 1h candle mutations are visible to both modules
  - Heavy imports (numpy, pandas) are lazy — inside `_build_feature_row()` only — so `import bot_ml` in test mode does not trigger ML stack load
  - `__all__` defines the public surface; all internals use underscore prefix

- **`simplebot.py`** (MODIFIED):
  - Removed module-level globals `_ml_models`, `_bootstrap_models`, `_last_ensemble_votes`, `_post_ml_sell` (moved to `bot_ml`)
  - `load_ml_models()` → 2-line delegate to `bot_ml.load_models()`
  - `refresh_1h_candles()` → 2-line delegate to `bot_ml.refresh_candles()`
  - `ml_predict(sym, prices, volumes)` → 2-line delegate returning `bot_ml.predict(sym, prices, volumes)`
  - All 9 call sites updated: `_post_ml_sell.*` → `bot_ml.*`, `_last_ensemble_votes` → `bot_ml.get_ensemble_votes()`, `_ml_models[sym]["meta"]["accuracy"]` → `bot_ml.get_accuracy(sym)` (3 locations)
  - `bot_ml.init(log, TOKENS, MODELS_DIR, EX, ph1h=price_history_1h)` added in `run()` startup after `load_token_config()`
  - Training stays in `train_model.py` — `bot_ml` is inference only

### Tests updated (7 files — no new test logic, purely test-helper redirects)

- `tests/test_v4310.py` — `reset_sb()` clears `bot_ml._ensemble_adapter._data` and `bot_ml._bootstrap_adapter._data` instead of `sb._ml_models` / `sb._bootstrap_models`
- `tests/test_v4915.py` — `_reset_veto_state()` writes to `bot_ml._last_votes`; model injection uses `bot_ml._ensemble_adapter._data`
- `tests/test_v4918.py` — `_set_votes()` / setUp / tearDown redirected to `bot_ml._last_votes` and `bot_ml._ensemble_adapter._data`
- `tests/test_model_only.py` — `_set_votes()` / `_set_accuracy()` / tearDown redirected to `bot_ml.*`
- `tests/test_v439.py` — `_call_should_buy()` save/restore/inject via `bot_ml._ensemble_adapter._data`
- `tests/test_scenarios.py` — `clear_cooldowns()` uses `bot_ml._post_ml_sell.pop()`
- `tests/test_v453.py` — bare-`load_models` source scan extended to also strip `bot_ml.load_models` before checking

### Backup
- `simplebot_backup_pre_ml_refactor.py` — full 6061-line snapshot taken before wiring

### Architecture note
- `bot_ml.py` imports NOTHING from `simplebot.py` — circular import free
- Votes shape: `get_ensemble_votes(sym)` returns `dict` not list; simplebot converts with `list(...values())` for count logic
- Threshold `>= 2 SELL votes` / `>= 2 BUY votes` unchanged; works correctly with 2-adapter dict

---

## v4.9.22 — 2026-09-12 (Feature: Force Sell button in dashboard)

### What changed
- **`simplebot_dashboard.html`**: Added "Action" column (11th column) to the open positions table with a Force Sell button per row.
  - Button is **enabled** only when: `gainPct > -1%` AND `age > 2 days`
  - Disabled (greyed) when position is too young or loss exceeds 1%, with tooltip explaining why
  - On click: confirmation dialog shows symbol and current gain%, then POSTs to `/api/override`
  - On success: alert confirms the override was queued; bot executes on next cycle (~5 min)
- **`bot_server.py`**: Added `POST /api/override` endpoint and `OVERRIDE_FILE` path constant.
  - Accepts JSON: `{ "symbol": "SOL", "action": "SELL" }`
  - Validates: symbol must be alpha-only; action must be SELL or BUY
  - Creates `datastore/overrides/` directory if missing
  - Idempotent: re-queuing same symbol replaces any existing pending entry
  - Writes `SYMBOL=SELL;OK` format — same format `simplebot.py` already polls every 5 min
  - Bot rewrites `;OK` → `;DONE` after executing

### Tests
- `tests/test_force_sell.py`: 12 new tests covering endpoint happy path, validation errors, file creation, idempotency, and format contract with simplebot.

### Security
- Manual override SELL via this mechanism **ignores the profit/loss rule** (same as all manual overrides — by design). The -1% gain floor enforced in the UI prevents queuing sells at a greater loss.
- No changes to simplebot.py — the existing override polling logic handles execution.

---

## v4.9.21 — 2026-09-12 (Bug fix: SCORE_GATE skips now appear in Actions tab — JSONL write missing)

### What changed
- **`simplebot.py`**: v4.9.20 added `MLD.insert_skip()` at the main-loop score gate but missed `log_decision_data()` — the function that writes to `ml_training_data.jsonl`, which is what `/api/actions` and the Actions tab actually read. SQLite got the data; the JSONL did not. Fixed by calling `log_decision_data(sym, price, "SKIP", reason, indicators)` first inside the score gate try-block.

### Root cause
- `log_decision_data()` is the sole writer to `ml_training_data.jsonl`. `MLD.insert_skip()` writes to the SQLite `ml_decisions.db`. Both paths are needed: SQLite for labeling/training pipeline, JSONL for the dashboard. The v4.9.20 fix only covered SQLite.

---

## v4.9.20 — 2026-09-12 (Bug fix: ML data logging — Actions tab empty + sell crash)

### What changed
- **`simplebot.py`**: Fixed two independent bugs that silently suppressed ML data logging since v4.7.2 (Aug 18), leaving the Actions tab completely empty of skips.

#### Bug 1 — `_uuid` UnboundLocalError crashing `insert_sell` (since v4.7.2, Aug 18)
- **Root cause**: `import uuid as _uuid` appeared inside the `else` block of `run()` (the buy path). Python's scoping rules mark `_uuid` as a **local variable** for the entire `run()` function — even though the import only executes when a buy happens. When a sell fires in a cycle where no buy has occurred yet, `str(_uuid.uuid4())` at the sell site (line ~5761) raises `UnboundLocalError: cannot access local variable '_uuid' where it is not associated with a value`. Every `insert_sell()` call since Aug 18 silently failed via the except handler and was never written to the ML DB.
- **Fix**: Removed the local `import uuid as _uuid` inside the `else` block. The module-level `import uuid as _uuid` at line 373 was already present and always correct — the inner import was redundant AND destructive.

#### Bug 2 — Main-loop score-gate skips never written to ML DB (since ~Aug 30)
- **Root cause**: The main loop contains an outer score gate: `elif sym not in positions and score < time_risk_token_score_floor(sym): continue`. This gate fires before `should_buy()` is ever called. It logged to the bot log but had **no `MLD.insert_skip()` call** — so all score-gate rejections were invisible to the Actions tab. After the bot's free cash ran out (~Aug 30), every buy candidate was rejected at this gate, producing zero DB entries from that date forward.
- **Fix**: Added `MLD.insert_skip()` + `MLD.add_pending_skip()` before the `continue`, using reason `SCORE_GATE: score=N<floor=M`. Now every score-gate skip is recorded in `skip_decisions` and visible in the Actions tab.

### Root cause summary
- Bug 1 caused every sell to silently fail its ML logging since Aug 18 (v4.7.2). The `'str' object has no attribute 'get'` error seen in some older logs was a separate symptom from an earlier code path; the UnboundLocalError was the primary failure in v4.7.2+.
- Bug 2 caused all score-gate skips to be invisible. Combined with cash exhaustion (~Aug 30), this meant **zero ML records** from Aug 30 onward — explaining why the Actions tab showed nothing at all.

### Tests added
- **`tests/test_v4920.py`** (7 tests, 2 classes):
  - `TestUuidScopingFix`: `insert_sell(indicators={})` must not raise; sell row must appear in DB; scoping bug reproduced and confirmed via code inspection
  - `TestScoreGateSkipLogging`: `insert_skip` with SCORE_GATE reason accepted; row written to `skip_decisions`; multiple skips in one cycle all persist; `add_pending_skip` adds to pending queue

---

## v4.9.19 — 2026-09-10 (Bug fix: Model Only Mode gate moved before score_hold pre-check)

### What changed
- **`simplebot.py`**: Fixed B16 bug — `model_only` block was placed AFTER `score_hold` pre-check (B11), which returned False for any token scoring < 45. Since model_only targets tokens scoring 20–51 (below the normal floor of 52), score_hold killed them first and `MODEL_ONLY` log entries never appeared in production.
  - **Fix**: Moved model_only block to AFTER B10 (BTC 1h dump gate), BEFORE B11 (score_hold pre-check)
  - **Score floor added**: score_buy is checked against a floor of 20 — tokens below 20 are blocked even in model_only mode. Tokens 20–51 are now allowed through when ML consensus is present.
  - Hard safety gates B1–B10 (BTC crashing, cooldowns, Market Pulse CRASH, BTC RSI, etc.) still always apply — model_only does NOT bypass them.
  - DCA buys remain exempt (model_only only fires on fresh buys).
  - If `score_buy()` raises (unexpected), defaults to 100 (allow through) with a WARN log.
  - Log now includes `score=N` in MODEL_ONLY BUY line for visibility.
  - Removed dead v4.9.18 model_only block from its old (after-B11) location.

### Root cause
- v4.9.18 placed the model_only block after the score_hold gate (B11: `score_hold < 45 → return False`).
  B11 evaluated every fresh buy and blocked anything where sell conditions already exist.
  Tokens in the score range 20–51 (model_only's target) always failed B11 → model_only code path was unreachable.
  Zero `MODEL_ONLY` log entries in production confirmed the bug (Sep 7–10 logs).

### Test added
- **`tests/test_model_only.py`** (7 tests, regression guard at test 1):
  - Test 1 FAILS on v4.9.18, PASSES on v4.9.19 (regression guard)
  - Tests: score=30 bypasses 52 floor (NEW), score=15 still blocked (< floor 20), BTC crash blocks even with model_only ON, low accuracy falls through to normal path, 1 BUY vote blocks, model_only OFF uses normal floor, DCA exempt.

---

## v4.9.18 — 2026-09-07 (Model Only Mode — ML ensemble as sole buy/sell decision-maker)

### What changed
- **`simplebot.py`**: Model Only Mode — ML ensemble drives both buy and sell decisions
  - New JSON config file: `model_only_config.json` — `{"enabled": false, "min_accuracy": 40}`
  - `read_model_only_config()` — reads config, caches 60s, returns `{enabled, min_accuracy (0-1)}`
  - `read_model_only_mode()` — convenience wrapper returning just the enabled bool
  - **Buy gate** (fresh buys only, DCA exempt): if enabled + accuracy ≥ threshold:
    - 2+ BUY votes → `🤖 MODEL_ONLY BUY` — skip all signal gates, buy immediately
    - < 2 BUY votes → `🚫 MODEL_ONLY BLOCK` — buy blocked (HOLD/mixed consensus)
    - accuracy below threshold → log warning, fall through to normal signal path
  - **Sell gate** (after fee guard + dollar guard pass — always in profit): if enabled + accuracy ≥ threshold:
    - 2+ SELL votes → `🤖 MODEL_ONLY SELL` — sell immediately, logged as `model_only_sell`
    - < 2 SELL votes → fall through to normal sell logic (trailing stop etc. still fires)
  - **ML training**: all MODEL_ONLY decisions tagged with `"model_only": True` and logged to `log_decision_data()` + `MLD.insert_skip()` so they feed the ML training pipeline
  - **min_accuracy configurable**: read from `model_only_config.json` — no hardcoded constant
  - Log tags: `🤖 MODEL_ONLY BUY`, `🤖 MODEL_ONLY SELL`, `🚫 MODEL_ONLY BLOCK`

- **`bot_server.py`**: New endpoints
  - `GET /api/model_only_mode` — returns `{enabled, min_accuracy}` from JSON config
  - `POST /api/model_only_mode` — accepts `{enabled?, min_accuracy?}`, writes JSON config atomically
  - `min_accuracy` validated as 0-100 (percentage)

- **`simplebot_dashboard.html`**: Model Only Mode toggle in nav bar
  - Toggle button: `⚪ OFF` / `🤖 ON` — changes on click, green highlight when active
  - Accuracy input (number, 0-100, default 40) — `onchange` POSTs new threshold immediately
  - State loaded on page load from `/api/model_only_mode`

- **`tests/test_v4918.py`** (new): 10 tests across 3 classes
  - `TestModelOnlyBuy`: 2/3 BUY → passes, 3/3 BUY → passes, 1/3 → blocked, 0/3 → blocked, low accuracy falls through, mode off no effect
  - `TestModelOnlyMinAccuracy`: defaults when no file, reads from file correctly, threshold boundary respected
  - `TestModelOnlyModes`: DCA exempt from buy gate

- **`tests/run_tests.py`**: registered `test_v4916.py`, `test_rally_detector.py`, `test_v4918.py`; BOT_VERSION bumped to 4.9.18

Also bundled (was in-progress from v4.9.16 and v4.9.17):
- **v4.9.16**: 9-Day High Gate — block fresh buy when within 7%/5%/3% of 9-day high (LOW/MED/HIGH)
- **v4.9.17**: Rally Detector — `rally_detector.py` + simplebot integration (constants, 2h loop, rally sizing, spike_activate override, zero rebuy cooldown when confirmed)

- **`BOT_VERSION`**: bumped to 4.9.18

---

## v4.9.17 — 2026-09-07 (Rally Detector — rally mode with confirmed buy sizing)

### What changed
- **`rally_detector.py`** (new file): Standalone rally detection module
  - `compute_rally_score(prices_2h)` → score 0–4 from 4 signals: MACD line > 0, MACD histogram > 0, EMA9 > EMA21 (bull cross), mom12 > +0.5%
  - `update_rally_state(symbol, price, prices_2h)` → tracks consecutive readings, applies price-higher filter, sets `confirmed=True` when score ≥ 3 for 2 consecutive 2h readings with rising price
  - `get_rally_rank(binance_volume=None)` → sorts confirmed tokens by score → consecutive → Binance 24h volume (tie-break)
  - `get_rank1_symbol()` → top confirmed token or None
  - `load_state()` / `reset_state()` → JSON persistence at `data/rally_state.json`

- **`simplebot.py`**: Rally mode integration
  - `import rally_detector as _RD` — loaded after capital_manager
  - `_RD.load_state()` called at bot startup after `load_ml_models()`
  - New rally constants: `RALLY_MAX_USD` ($60/$100/$150 by LOW/MED/HIGH), `RALLY_SPIKE_ACTIVATE` (2.0/2.5/3.5%), `RALLY_TRAIL_PCT` (0.75/1.0/1.5%), `_RALLY_2H_INTERVAL = 7200`
  - 2h rally refresh loop in main loop: calls `_RD.update_rally_state()` for all tradeable symbols using `price_history_1h`
  - Rally sizing in buy section: if rally confirmed + price_rising + no open position → size = `min(usd_bal × 0.40, RALLY_MAX_USD[mode])`, sets `_rally_mode`, `_rally_spike_activate`, `_rally_trail_pct` in TOKEN_SETTINGS
  - Rally spike trail override in `should_sell()`: uses `_rally_spike_activate` instead of default SPIKE_BASE
  - **Zero rebuy cooldown**: if rally confirmed on a token when sold → `_rbc_secs = 0`, log `🟢 RALLY: zero rebuy cooldown`. Allows immediate re-entry into rallying token. `crash_stoploss` exemption preserved.

- **`tests/test_rally_detector.py`** (new): 21 tests across 4 test classes
  - `TestComputeRallyScore`: 7 tests — range, uptrend/downtrend scoring, feature dict keys, signal flags 0/1, score = sum of signals
  - `TestUpdateRallyState`: 5 tests — first reading not confirmed, two readings confirms, price-higher filter blocks, score drop resets, default state safe
  - `TestGetRallyRank`: 7 tests — confirmed above unconfirmed, score wins, consecutive wins, Binance volume tie-break, rank1 None when none confirmed, rank1 returns top, rank field set correctly
  - `TestResetState`: 2 tests — single symbol, all symbols

- **`tests/run_tests.py`**: Registered `test_v4915.py`, `test_v4916.py`, `test_rally_detector.py`
- **`BOT_VERSION`**: bumped to 4.9.17

### Rally confirmation rules (all risk modes)
- Score ≥ 3 required for 2 consecutive 2h readings
- Price must be rising between readings (price-higher filter)
- If not confirmed → Option B: normal trade allowed, no rally sizing
- Rank #1 token (highest confirmed score → consecutive → Binance volume) gets rally sizing
- Cooldown resets to 0 when rally confirmed on sell — allows immediate re-entry

---

## v4.9.16 — 2026-09-07 (9-Day High Gate — block buy near top of range)

### What changed
- **`simplebot.py`**: Added 9-day high gate in `should_buy()` (fresh buys only, DCA exempt)
  - New `_RISK_PARAMS` key `dist_high_block_pct`: LOW=7%, MEDIUM=5%, HIGH=3%
  - Gate fires when `(price − 9d_high) / 9d_high > −dist_high_block_pct`
  - Uses full `price_history` window up to 12,960 bars (9d × 1440 min/day)
  - Falls back to available history if < 9 days of data; skipped silently if < 60 bars
  - Log tag: `🚫 9D_HIGH_BLOCK` — visible in trades.log and decision flow
  - Sits after STAB_OK check, before `ml_predict()` call
  - **Why:** Aug 22 04:48 trapped buy — price was within 2% of 9-day high. This gate would have blocked it.
- **`tests/test_v4916.py`** (new): 9 tests — MEDIUM/LOW/HIGH block/allow boundaries, exactly-at-threshold edge case, DCA exempt, insufficient history safe
- **`tests/run_tests.py`**: Registered `test_v4916.py`
- **`BOT_VERSION`**: bumped to 4.9.16

---

## v4.9.15 — 2026-09-07 (ML Ensemble Veto — block buy when 2+ models vote SELL)

### What changed
- **`simplebot.py`**: Added ML Ensemble Veto gate in `should_buy()`
  - New module-level dict `_last_ensemble_votes` stores raw per-model votes (xgb/rf/gb) from every `ml_predict()` call
  - `ml_predict()` now writes `_last_ensemble_votes[sym] = ["SELL","SELL","BUY"]` after building ensemble votes
  - New gate in `should_buy()`: if 2+ of 3 models vote SELL → `ML_ENSEMBLE_VETO` → buy blocked, logged, returns False
  - Applies **regardless of accuracy tier** — fires even when ML accuracy < 55% (normally ignored)
  - DCA buys exempt (`is_dca=True` skips the veto) — DCA has separate risk logic
  - Log tag: `🚫 ML_ENSEMBLE_VETO` visible in trades.log and decision flow dashboard
  - **Why:** Sep 5 22:36 UNI — all 3 models voted SELL (acc=47%), signal-only path bought, price dropped 3.5%. This gate would have blocked that trade.
- **`tests/test_v4915.py`** (new): 7 tests covering all veto scenarios
  - 3/3 SELL → blocked; 2/3 SELL → blocked; 1/3 SELL → allowed; 0/3 → allowed
  - No votes recorded → allowed (new token / bootstrap path safe)
  - Veto fires at acc=47% (below ML_SEMI_VETO threshold)
  - DCA path exempt
- **`tests/run_tests.py`**: Registered `test_v4915.py`
- **`BOT_VERSION`**: bumped to 4.9.15

### Pre-existing failure (not caused by this release)
- `test_train_model.py::TestTokenHealthRealtime` — THETA + ALGO zero volume on Binance.US (possibly delisted). Existed before this release.

### Tests
- 1301 passed, 1 pre-existing failure (THETA/ALGO health check)

---

## v4.9.14 — 2026-09-06 (Capital Manager — streak-based dynamic allocation)

### What changed
- **`capital_manager.py`** (new file): Manages per-token trade sizes using performance ranking, streak-based compounding, hard caps, and reset triggers.
  - Cascading window ranking: 30/60/90min/6h/24h — tightest window with ≥2 trades used
  - Ranking metric: `profit_per_minute = total_profit / avg_hold_minutes`
  - Only Rank 1/2/3 compound: ×1.25 / ×1.15 / ×1.10 per win; unranked stays at $20
  - Per-token cap: 40% of deployable cash (available × 0.90 × 0.40)
  - Global streak budget: 60% of deployable across ALL active streaks combined
  - Streak clock starts on first BUY, auto-resets after 3h elapsed
  - Full reset triggers: daily_profit ≥ daily_target, btc_signal == "crash", market_pulse == "CRASH"
  - State persisted to `capital_state.json` in `_DS_DIR`
- **`simplebot.py`**: Integrated `CapitalManager` at 4 call sites (import, init, BUY, SELL, trade_size)
  - `trade_size()` now takes `max(CM size, rebalancer allocation)` so both systems coexist
  - All `_CM` calls wrapped in try/except — capital_manager bugs never crash the main loop
- **`tests/test_capital_manager.py`** (new file): 45 tests (38 original + 7 edge cases)
- **`tests/test_risk_mode.py`**: Added Section 11 — 4 CM + rebalancer coexistence tests
- **`tests/run_tests.py`**: Registered `test_capital_manager.py`

### Bug fix (v4.9.14 regression)
`trade_size()` initially replaced TOKEN_SETTINGS lookup entirely with `_CM.get_trade_size()`, causing the rebalancer's dynamic allocation to be silently discarded (always returned $20). Fixed by taking `max(CM size, rebalancer allocation)` — rebalancer sets the baseline, CM can compound above it.

### Tests added
- **test_capital_manager.py**: 45 tests covering ranking, compounding, streak clock, reset triggers, state persistence, integration scenarios, all tradeable tokens smoke test, and edge cases
- **test_risk_mode.py Section 11**: rebalancer wins when above CM, CM streak wins when above rebalancer, cap enforced over both, floor enforced when both are tiny

### Security constraints preserved
- Bot NEVER sells at a loss — no per-token loss reset
- Negative daily_profit does NOT trigger reset (invalid condition)
- All external calls wrapped in try/except with graceful fallback

---

## v4.9.13 — 2026-09-05 (Fix: rebalancer output was silently discarded by trade_usd_cap)

### Bug
`trade_size()` hard-capped all buys at `trade_usd_cap` (LOW=$12, MED=$20, HIGH=$25). This was ALWAYS lower than what `rebalance_trade_sizes()` computed, so the rebalancer's smart proportional allocation — based on volume, win rate, swing frequency, recent performance, and BTC trend — was silently discarded on every single buy. The bot was always buying at the cap regardless of signal strength.

### Root cause
`trade_usd_cap` was set conservatively when the bot was first written. The rebalancer was added later but the cap was never updated. `TOKEN_SETTINGS[sym]["trade_usd"]` held the correct computed value but `trade_size()` always returned `min(size, $20)` for MEDIUM.

### Fix
Raised caps to match real capital ($500):
- LOW: $12 → $40
- MEDIUM: $20 → $75
- HIGH: $25 → $100

The rebalancer's own guard (`max_per_token = usd_bal × 0.30`) remains the true upper bound.

### Tests added (test_risk_mode.py)
- `test_rebalancer_output_flows_through_to_trade_size` — **the missing integration test**: verifies that a value written by the rebalancer into TOKEN_SETTINGS actually comes out of trade_size() unchanged. This would have caught the bug immediately.
- `test_trade_size_respects_cap_upper_bound` — extreme values still capped
- `test_trade_size_floor_still_applied` — $20 floor still enforced

### Tests updated
- `test_risk_mode.py` TestTradeUSDCapByMode — updated hardcoded values to v4.9.13
- `test_v499.py` _make_rp() — updated hardcoded cap values

---

## v4.9.12 — 2026-09-05 (Log rotation — 5-day chunks, configurable N-file download)

### What changed
- **`simplebot.py`**: Added `_rotate_log_if_needed()`. Renames `trades.log` to `trades_<Mon_DD_YYYY>.log` when the file is ≥5 days old (by mtime). Called at startup and every hour from the main loop. All rotated files kept on disk indefinitely (2-year retention). No deletion.
- **`bot_server.py`**: Updated `/download/all` to include `trades.log` + 1 previous rotated file (≤10 days max) instead of the full 828MB log. Added `/download/logs?n=N` endpoint — returns last N log files (current + N-1 rotated, newest-first) as a ZIP.
- **`simplebot_dashboard.html`**: Added number input + "Download Logs ZIP" button in the Downloads section that calls `/download/logs?n=N`.

### Why
`trades.log` had grown to 828MB uncompressed. The Download ALL ZIP was impractical. Now each chunk is ≤5 days of logs; Download ALL gives you the latest 10 days by default. Power users can download any number of historical files via the new N-file control.

### Log file naming
`trades_Sep_02_2026.log` — Mon DD YYYY format, matching the start date of that chunk.

---

## v4.9.11 — 2026-09-05 (4-state bounce-top gate with bull run override)

### Problem
v4.9.10 added price stabilization for fresh buys — but only blocked coins that were *still falling*. It didn't catch the most expensive Sep 1-4 pattern: buying AFTER the floor had already been found, when price had already bounced 4-7% back up. The "missed bottom" scenario — where the bot was buying at the peak of the dip recovery — was undetected.

### Root cause
`_is_price_stabilizing()` was binary: either "price still falling" (blocked) or "anything else" (allowed). A 5% bounce from the low looked like a recovery and was allowed. Data from 14 Sep 1-4 buys showed the threshold clearly: ≤2.4% recovery from low → profitable, >3.5% → stuck.

### Fix — 4-state return
Upgraded `_is_price_stabilizing(symbol, mkt, rsi, volumes)` to return `(state: str, reason: str)` where state is one of:
- **`STILL_FALLING`** — price still dropping (avg drop > stabilize_pct). Blocks both DCAs and fresh buys.
- **`AT_BOTTOM`** — price flat or ticking up from A window. Allows all buys.
- **`STABILIZED`** — small recovery ≤ bounce_top_pct from recent low. Allows all buys.
- **`MISSED_BOTTOM`** — recovery > bounce_top_pct from recent low. Blocks fresh buys only.

### Bull run override
MISSED_BOTTOM does NOT block if all three are true:
- BTC market signal is `"bull"` (`mkt="bull"`)
- Symbol volume > 0
- RSI ≤ 70 (not overbought)
This prevents blocking genuine momentum continuations in bull runs. All three must pass — bull market alone is not enough.

### Risk-mode-aware thresholds (new in `_RISK_PARAMS`)
| Mode   | `stabilize_pct` | `bounce_top_pct` |
|--------|-----------------|------------------|
| LOW    | 0.3%            | 2.5%             |
| MEDIUM | 0.5%            | 3.5%             |
| HIGH   | 0.7%            | 5.0%             |

`stabilize_pct` for MEDIUM matches legacy `DCA_STABILIZE_PCT` (0.005). `bounce_top_pct=3.5%` for MEDIUM derived from Sep 1-4 bad buy analysis (clear break at 3.5%).

### Callers updated
- **`_should_dca()`** — now unpacks `(state, reason)` and only blocks on `STILL_FALLING`. MISSED_BOTTOM does not block DCAs — averaging down is the whole point.
- **`should_buy()` B18** — passes `mkt`, `rsi`, `volumes` to the function and blocks on both `STILL_FALLING` and `MISSED_BOTTOM`. Logs state name in `STAB_BLOCK` / `STAB_OK` messages.

### Files changed
- **`simplebot.py`** — refactored `_is_price_stabilizing()`, updated `_should_dca()` and `should_buy()`, added `stabilize_pct`/`bounce_top_pct` to `_RISK_PARAMS`, bumped BOT_VERSION 4.9.10→4.9.11
- **`tests/test_dca_stabilization.py`** — updated integration tests for 4-state return; added `TestFourStateBounceTop` class (13 tests): STILL_FALLING/AT_BOTTOM/STABILIZED/MISSED_BOTTOM states, bull run override, RSI overbought blocks override, zero volume blocks override, DCA wiring guard, return signature check

---

## v4.9.10 — 2026-09-05 (Fresh-buy price stabilization gate)

### Problem
Fresh buys had no stabilization check — `_is_price_stabilizing()` was only called for DCAs via `_should_dca()` (D2 rule), not for first-entry buys. This allowed the bot to buy mid-fall on Sep 1-4 (HBAR, DOGE, LINK, XLM, XRP) when price was still dropping and hadn't found a floor.

### Root cause
Gap 1 in BUY_SELL_RULES.md: `should_buy()` for fresh buys skipped the stabilization check entirely. DCAs were protected; fresh buys were not. Same rules should apply to all buys.

### Fix
Added `_is_price_stabilizing(symbol)` call in `should_buy()` for the `not is_dca` path, immediately after the DCA gate block and before the ML readiness check. Uses identical rules to DCAs: 2×90-min windows, blocks if avg of second window drops >0.5% vs avg of first window. DCAs continue to be gated by `_should_dca()` — no double-call.

### Files changed
- **`simplebot.py`** — added fresh-buy stabilization check (~line 3600), bumped BOT_VERSION 4.9.9→4.9.10, updated docstring
- **`tests/test_dca_stabilization.py`** — added `TestFreshBuyStabilization` class (5 tests): falling price blocked, stabilized allowed, recovering allowed, insufficient history allowed, integration guard verifying wiring in `should_buy()`

### Why same rules as DCAs
Debated using a stricter threshold for fresh buys (e.g. 1% instead of 0.5%). Decided same rules win on simplicity and consistency — if 0.5% is the right floor to protect DCAs, it's the right floor for fresh buys too.

---

## v4.4.2 — 2026-09-04 (Dead token removal — 6 tokens delisted/halted on Binance.US)

### Problem
Realtime health check in `test_train_model.py::TestTokenHealthRealtime::test_realtime_all_tradeable_tokens` found 6 tokens failing Binance.US API checks. Training these would be a no-op (health check would skip them), but more importantly the bot was configured to trade pairs that no longer exist or have zero volume on Binance.US.

### Dead tokens removed
- **INJ** (`INJUSD`) — HTTP error, pair not found on Binance.US
- **STX** (`STXUSD`) — HTTP error, pair not found on Binance.US
- **AAVE** (`AAVEUSD`) — zero volume, token halted or delisted
- **GRT** (`GRTUSD`) — zero volume, token halted or delisted
- **FIL** (`FILUSD`) — zero volume, token halted or delisted
- **ETC** (`ETCUSD`) — zero volume, token halted or delisted

### Files changed
- **`tokens.txt`** — removed INJ, STX from Tier 1; removed AAVE, GRT, FIL, ETC from Tier 2 extended; 25 tradeable tokens remain (was 31)
- **`tokens_config.py`** — removed TOKEN_DATA entries for all 6; kept commented stubs with removal reason for audit trail
- **`simplebot.py`** — removed TOKEN_SETTINGS entries for all 6; kept commented stubs with removal reason
- **`tests/test_token_decimals.py`** — updated VERIFIED dict and tier2 test; added `test_dead_tokens_removed_from_token_data`
- **`tests/test_token_refactor.py`** — updated 3 tests to reflect current live token set

### Test result
1214 passed, 0 failed (suite run on cloud workspace, realtime tests deselected — run on Mac to hit live API)

---

## train_model.py v4.4.1 — 2026-09-04 (Binance.US fetcher + token health check)

### Problem
14 of 22 tradeable tokens (UNI, FET, LTC, RENDER, PENGU, THETA, DOT, NEAR, ATOM, ALGO, AVAX, LINK, SUI, ICP) were never getting ensemble ML models. The cron ran nightly but only trained 8 tokens. Root cause: `fetch_candles()` called the **Kraken API** for tokens without a local CSV file, but most Binance.US tokens aren't on Kraken (or have different pair names), so the API call failed silently and those tokens fell back to bootstrap DT → SIGNAL_ONLY.

### Fixes
1. **`fetch_candles()` — Kraken → Binance.US**: Changed from `api.kraken.com` to `api.binance.us/api/v3/klines`. No auth required. Returns the same exchange data the bot actually trades on. Handles paging to pull up to `CANDLES_TO_PULL` candles.

2. **`check_token_health(sym, pair)` — new pre-training check**: Before training any token without a local CSV, hits Binance.US with a 10-candle probe. Checks: HTTP 200, non-empty response, at least one non-zero volume candle. Returns `(ok, reason, count)`. Tokens that fail are logged and skipped cleanly — no silent crashes.

3. **`TOKENS` built from `TOKEN_REGISTRY` binance pairs**: Was `KRAKEN_TOKENS` (using Kraken pair strings). Now `_build_token_map()` uses `TOKEN_REGISTRY[sym][0]` (Binance.US pair) for exchange B, Kraken pair for exchange G. Single source of truth in `tokens_config.py` unchanged.

4. **Step 0 pre-flight in `main()`**: Checks all tokens before training starts. Logs ✅/❌ per token, prints count of healthy vs skipped, only trains healthy set. Unhealthy tokens logged with reason (e.g. "HTTP 400 — pair not found").

5. **`MIN_CANDLES = 200` guard**: `train_token_with_trades()` raises `ValueError` if fewer than 200 candles returned — prevents training on insufficient data that would produce a degenerate model.

### Test coverage — `tests/test_train_model.py` (13 unit + 4 realtime)
- `TestCheckTokenHealth` — healthy token, empty response, zero volume, HTTP 404, network error
- `TestTokenHealthRealtime` — hits live Binance.US API; auto-skipped if unreachable (runs on Mac)
  - LTC live, UNI live, FAKECOIN fails, all TRADEABLE_SYMBOLS pass
- `TestFetchCandles` — DataFrame columns/types, raises on empty
- `TestTokenMap` — not empty, includes LTC/UNI/FET, uses Binance pairs, matches TOKEN_REGISTRY
- `TestUnhealthyTokensSkipped` — unhealthy raises ValueError, healthy calls fetch_candles

### Impact
All 22 tokens will now get ensemble ML models on the next cron run. The 14 previously skipped tokens will move from bootstrap DT (SIGNAL_ONLY) to XGB+RF+GB ensemble — giving the ML model a vote on every buy decision.

---

## v4.9.2b — 2026-08-30 (Version banner fix)

### Fix
- `BOT_VERSION` constant was stuck at `"4.9.0"` since v4.9.1/v4.9.2 work — dashboard and startup banner showed wrong version
- Updated to `"4.9.2"` — no logic changes, banner only

---

## v4.9.3 — 2026-08-29 (ML: 2h forward entry quality labels)

### Problem
ML model class imbalance — 47:1 skip-to-buy ratio caused the ensemble (XGBoost + RandomForest + GradientBoosting) to vote HOLD ~54% of the time and BUY only ~18%, making it nearly useless. Root cause: model was trained on bot decisions (mostly skips), not on what the price actually did.

### Fix: Forward-looking 2h outcome labels for skip rows
Instead of labeling skips by bot behavior, we now record what the price did at T+2h after the skip. Each skip row gets three new columns:

- `future_price_2h` — spot price ~2h after the skip
- `future_price_low_2h` — lowest price seen in that 2h window (reuses `price_min` already tracked)
- `entry_quality` — one of: `CLEAN_BULL`, `RECOVERY`, `DOWN`, `FLAT`

### Entry quality labels
```
CLEAN_BULL — price rose >= 1.5% AND never dipped > 1.0% on the way up  (weight 3.0)
RECOVERY   — price rose >= 1.5% BUT dipped > 1.0% first (V-shape)       (weight 0.5)
DOWN       — price fell >= 1.5% at T+2h                                  (weight 2.0)
FLAT       — moved < 1.5% either way → discarded at training time         (weight 0.0)
```

### New constants (ml_data.py)
```python
ENTRY_UP_PCT   = 1.5    # rise threshold for bullish label
ENTRY_DIP_PCT  = 1.0    # dip tolerance separating CLEAN_BULL from RECOVERY
ENTRY_DN_PCT   = 1.5    # fall threshold for DOWN label
WINDOW_2H_LOW  = 1.833  # 1h50m — earliest we write the 2h outcome
WINDOW_2H_HIGH = 2.25   # 2h15m — latest we write it
```

### New functions (ml_data.py)
- `compute_entry_quality(entry_price, future_price_2h, future_price_low_2h)` — pure function, returns label
- `write_2h_outcome_skip(log_id, future_price_2h, future_price_low_2h, entry_price)` — idempotent DB write (only writes if `future_price_2h IS NULL`)

### run_checks() wire-in
Every bot iteration, for each pending skip at 1h50m–2h15m elapsed:
- Reads current price as `future_price_2h`
- Uses existing `price_min` as `future_price_low_2h` (already tracked — no extra work)
- Calls `write_2h_outcome_skip()` — no-op if already written

### Schema changes
Three new columns added to `skip_decisions` table. Existing rows are unaffected (NULL).
Run `migrate_add_2h_columns.py` on the live db before restarting the bot.

### Tests
- `tests/test_entry_quality.py` — 41 tests across 4 sections:
  - `compute_entry_quality` pure function (23 cases incl. all boundaries and edge cases)
  - `write_2h_outcome_skip` integration (7 cases incl. idempotency, coin isolation)
  - `run_checks()` timing (4 cases: too early, in-window, too late, already written)
  - Schema + integration checks (7 cases)
- `tests/run_tests.py` updated to 32 files (added v4.9.2 and v4.9.3 test files)

### No changes to simplebot.py
All new logic is in ml_data.py only. The `MLD.run_checks()` call in simplebot.py line 4653 already passes `get_price_fn` — no wiring needed.

---

## v4.9.2 — 2026-08-29 (Per-symbol DCA stabilization gate)

### Problem
Portfolio-wide underwater gate (`_uw_block` in `should_buy()`) blocked ALL fresh buys when
>70% of positions were underwater — e.g. RENDER falling would block a SOL buy signal.
Aug 13-19 evidence: all fresh buys blocked for 6 days while portfolio was all-red.

### Fix: Per-symbol price stabilization check in `_should_dca()`
- Added `_is_price_stabilizing(sym)` — two-window 90-min momentum check
- Splits last 180 candles into two 90-min windows (A=older, B=recent)
- If avg_B dropped >0.5% below avg_A → price still falling → defer DCA for that coin only
- If flat or recovering → allow DCA as normal
- Removed portfolio-wide `_uw_block` gate from `should_buy()` entirely
- Per-coin check: RENDER falling never blocks SOL, ADA, or any other coin

### New constants
```python
DCA_STABILIZE_WINDOW = 90    # candles per half-window (~90 min each)
DCA_STABILIZE_PCT    = 0.005 # 0.5% max drop allowed to be considered "stabilized"
```

### New function: `_is_price_stabilizing(symbol)`
Returns `(stable: bool, reason: str)`. Called inside `_should_dca()` after the drop% threshold
check. Returns `True` (allowing DCA) when history is insufficient (<180 candles).

### Tests
- `tests/test_dca_stabilization.py` — 37 tests: insufficient history, flat/stabilized,
  still-falling, recovering, RENDER real-world scenario, boundary (0.5%), coin isolation
- `tests/test_dca_stabilization_scenario.py` — 18 timeline scenario tests:
  - T=90 (10:30): price $1.455 still falling → DEFERRED
  - T=180 (12:00): price flattening at $1.452 (0.55% drop) → STILL DEFERRED
  - T=270 (13:30): price flat at $1.449 → STABILIZED → DCA fires

---

## v4.9.1 — 2026-08-29 (Risk Mode dashboard + cleanup)

### Dashboard: Risk Mode buttons + bot-confirmed badge
- Added `🟢 LOW / 🟡 MED / 🔴 HIGH` buttons to `simplebot_dashboard.html` nav bar (were only in old stale bot_server.py inline HTML — not visible to users)
- Added `risk-confirmed` badge next to buttons showing what mode the bot is **actually running** (read from `liveData.risk_mode` in bot_state.json, updated every status poll)
- Badge shows `✓ bot: 🔴HIGH` in the appropriate colour — green/yellow/red matching the mode
- Shows `(bot offline)` when bot_server.py is unreachable

### Cleanup: bot_server.py
- Removed 762 lines of stale `DASHBOARD_HTML` inline fallback (never used since simplebot_dashboard.html always exists)
- Fallback now returns a plain 404 if the dashboard file is missing

### Data analysis
- Added `dump_ml_data.py` — generates self-contained `ml_data_analysis.html` from `ml_decisions.db`; run `python3 dump_ml_data.py` from the bot folder

---

## v4.9.0 — 2026-08-28 (Manual Risk Mode: LOW / MEDIUM / HIGH)

### Feature: Manual Risk Mode Switch
**Problem:** Bot parameters were fixed — no way to tune aggressiveness based on market conditions or personal intuition.
**Solution:** Add a `risk_mode.txt` file the user can edit to switch between LOW / MEDIUM / HIGH risk profiles.

**How it works:**
- Bot reads `~/Documents/bot/risk_mode.txt` on every decision cycle
- Valid values: `LOW`, `MEDIUM`, `HIGH` (case-insensitive); defaults to MEDIUM if missing/invalid
- All buy/sell parameters scale with the chosen mode

**Parameter table:**

| Parameter              | LOW     | MEDIUM  | HIGH    |
|------------------------|---------|---------|---------|
| score_floor_base       | 60      | 52      | 45      |
| underwater_pct block   | 50%     | 70%     | 80%     |
| max_dca                | 2       | 4       | 4       |
| dca_ladder             | [5,10]% | [3,6,10,15]% | [3,6,10,15]% |
| dca_max_token_pct      | 25%     | 35%     | 40%     |
| trade_usd_cap          | $12     | $20     | $25     |
| min_sell_pct           | 2.5%    | 1.88%   | 1.5%    |
| time_penalty           | 10      | 8       | 5       |
| post_ml_cooldown       | 1800s   | 900s    | 600s    |

**Quick switch:**
```bash
echo "LOW"    > ~/Documents/bot/risk_mode.txt   # Conservative
echo "MEDIUM" > ~/Documents/bot/risk_mode.txt   # Balanced (default)
echo "HIGH"   > ~/Documents/bot/risk_mode.txt   # Aggressive
```

### New functions added to simplebot.py
- `read_risk_mode(path=None)` — reads and validates risk_mode.txt
- `_rp(key)` — shorthand for `_RISK_PARAMS[read_risk_mode()][key]`
- `risk_score_floor_base(mode=None)`
- `risk_underwater_pct(mode=None)`
- `risk_max_dca(mode=None)`
- `risk_dca_ladder(mode=None)`
- `risk_dca_max_token_pct(mode=None)`
- `risk_trade_usd_cap(mode=None)`
- `risk_min_sell_pct(mode=None)`
- `risk_time_penalty(mode=None)`
- `risk_post_ml_cooldown(mode=None)`

### Tests
`tests/test_risk_mode.py` — 69 tests across 12 sections, all passing:
- `TestRiskModeFileReading` (8): reads LOW/MEDIUM/HIGH, defaults MEDIUM on missing/invalid
- `TestScoreFloorByMode` (4): floor values, LOW most restrictive
- `TestUnderwaterBlockByMode` (5): block thresholds, HIGH most permissive  
- `TestMaxDCAByMode` (5): DCA counts, LOW most restrictive
- `TestDCALadderByMode` (6): ladder steps, LOW shorter
- `TestDCAMaxTokenPctByMode` (4): allocation caps
- `TestTradeUSDCapByMode` (5): trade size caps
- `TestMinSellTargetByMode` (7): sell targets, all above 0.2% fee floor (golden rule)
- `TestTimeRiskPenaltyByMode` (7): time penalties
- `TestPostMLCooldownByMode` (4): ML cooldowns
- `TestGoldenRulesUnchanged` (6): fee guard, stoploss, DCA score — all immutable
- `TestModeSwitchBehaviour` (2): LOW→HIGH all params loosen, MEDIUM in between

---

## v4.8.5 — 2026-08-24 (LTC min notional + PENGU pair fix)

### Bug 1: LTC min notional too low
**Problem:** `MIN_ORDER_USD["LTCUSD"] = 10.0` but Binance.US requires $25 minimum.
Rebalancer set `trade_usd = $20` → `qty=0` → order rejected → 5-min cooldown → retry → fail again.
**Fix:** `exchange_binance.py`: `MIN_ORDER_USD["LTCUSD"]` raised from `10.0` to `25.0`.

### Bug 4: PENGU pair name wrong
**Problem:** PENGU was missing from `PAIRS` dict entirely → `EX.pair("PENGU")` returned
`"PENGUUSD"` (fallback) which doesn't exist on Binance.US → price=0 every tick, 0 candles every hour.
Confirmed via Binance.US ticker API: `PENGUUSDT` exists, `PENGUUSD` does not.
**Fix (exchange_binance.py):**
- Added `"PENGU": "PENGUUSDT"` to `PAIRS`
- Added `"PENGUUSDT": 0` to `QTY_DECIMALS` (whole units, ~$0.009/unit)
- Added `"PENGUUSDT": 6` to `PRICE_DECIMALS` (price ~$0.009xxx)
- Added `"PENGUUSDT": 10.0` to `MIN_ORDER_USD`

### PENGU token settings tuned for penny/meme behaviour
**Fix (simplebot.py TOKEN_SETTINGS):**
- `sell_pct`: 2.5% → 8.0% — penny tokens pump further; exit too early at 2.5%
- `rsi_sell`: 68 → 80 — penny pumps run RSI into 75–85 range; was exiting legit rallies early

### Tests
`tests/test_v485.py` — 15 tests, all passing:
- `TestLTCMinNotional` (5 tests): min=$25, case-insensitive, $20 below min, others unaffected, pair name unchanged
- `TestPENGUPairName` (7 tests): in PAIRS, pair=PENGUUSDT, not PENGUUSD, qty/price decimals, min_order registered
- `TestPENGUTokenSettings` (3 tests): sell_pct=8.0, rsi_sell=80, trade_usd=10.0

---

## v4.8.4 — 2026-08-24 (ML-exit re-entry guard)

### Problem
After `ml_sell` cleared a position, the churn-block (`score_hold < 45`) disappeared
because it only applies while holding. The buy logic saw `sym not in positions` and
re-entered the same token within seconds — at a higher price, with fees paid twice.

Aug 22 evidence: SOL sold at 00:29:28 (ml_sell), re-bought at 00:29:35 (7 seconds).
ADA: 4× ml_sell at 00:07, 00:31, 00:41, 00:47 — each re-entry at a higher price.
All 6 problem sells were `ml_sell`. Root cause: no post-sell cooldown on ML exits.

### Fix
**New global:** `_post_ml_sell = {}` — `{sym: expiry_timestamp}`
**New constant:** `POST_ML_SELL_COOLDOWN_SECS = 900` (15 minutes)

**On ml_sell:** after `del positions[sym]`, if `sell_reason == "ml_sell"`:
- Sets `_post_ml_sell[sym] = time.time() + 900`
- Logs: `⏳ {sym} — ml_sell cooldown set (15m) — re-entry blocked until ML votes BUY or timer expires`

**In `should_buy()`:** new Signal 3 check (after stoploss cooldown):
- If `sym` in `_post_ml_sell` and not expired:
  - Calls `ml_predict()` for current ML vote
  - If ML votes BUY → clears cooldown, allows normal evaluation (early lift)
  - If ML votes HOLD/SELL/None → blocks, logs remaining time and ML vote
- If expired → clears entry, proceeds normally

**Only ml_sell triggers this guard.** `sig_hold_exit`, `time_force_sell`,
`trailing_stop`, `btc_crash_emergency` are unaffected — they do not set `_post_ml_sell`.

### Design rationale
If ML decided to sell, ML must approve re-entry. Signals alone cannot override an
ML exit — that's the inconsistency that caused the ADA/SOL chasing pattern.
ML BUY vote lifts the cooldown early so genuine reversals are not missed.
15-min timer is the safety valve when ML accuracy is too low to vote reliably.
In-memory only — does not survive restarts (acceptable; window is 15 min).

### Tests
`tests/test_v484.py` — 18 test cases covering:
- Immediate re-entry blocked (7s after ml_sell)
- Blocked at 5 min, 14m59s; unblocked at 15 min exactly
- ML BUY vote lifts cooldown early; HOLD does not
- ML accuracy too low (None vote) → stays blocked
- sig_hold_exit / time_force_sell / trailing_stop → not blocked
- Per-token isolation; multiple tokens with independent expiries
- Repeated ml_sell resets the window
- Aug 22 replay: ADA 4× and SOL 2× confirmed blocked

---

## v4.8.3 — 2026-08-22 (Data-driven danger hours — hot-reload from dip_windows.json)

### Problem
`_TIME_RISK_DANGER_HOURS = {22, 5, 18}` was hardcoded — would never update after weekly retrain.
If market conditions shifted and new danger hours emerged (e.g. 23:00), the bot would remain
blind until a developer manually changed the code and deployed.

### Changes

**1. `_compute_danger_hours(dip_data)` — pure analysis function**
- Reads dip_windows.json structure and identifies hours where >50% of candles across ≥5 tokens close negative
- Returns a fresh set of UTC danger hours based on actual 30d data
- Falls back to empty set if insufficient data

**2. `_load_danger_hours()` — 1-hour TTL cache loader**
- Called by `time_risk_floor_penalty()` on every buy-path tick (cache hit = dict lookup, ~0µs)
- Re-reads dip_windows.json at most once per hour (TTL=3600s)
- Falls back to `{22, 5, 18}` if file missing, corrupt, or computed set is empty
- Logs every refresh: `⏰ Time-risk danger hours updated: [5, 18, 22]`

**3. `time_risk_floor_penalty()` updated**
- Now calls `_load_danger_hours()` instead of reading `_TIME_RISK_DANGER_HOURS` directly
- Zero change to penalty magnitudes (8pt hour, 5pt Monday, 10pt cap)
- Sell logic unchanged

### Behaviour
- weekly_train.py runs Sunday 02:00 UTC → refreshes dip_windows.json
- Bot's cache expires within 1 hour → picks up new danger hours automatically
- No restart, no deploy, no code change needed for danger-hour updates
- 12 test cases cover: new hour detected, stale hour dropped, file missing/corrupt, cache TTL, empty set fallback

### Test file
`tests/test_v483.py` — 12 tests (TC-1 through TC-12)

---

## 2026-08-22 — Supporting scripts & data (non-versioned)

**fetch_dip_windows_180d.py (new)**
- Fetches 30d 1h candles for all 20 traded tokens from Kraken public OHLC API
- Uses 7-window backward stepping (~29d per window) to work around Kraken's 720-candle limit
- Deduplicates and sorts candles, writes to `claude_data/dip_windows.json`
- Supersedes `fetch_missing_dip_windows.py` (which only fetched missing tokens)
- Kraken public API limitation: only ~30d available despite DAYS=180 setting
- 19/20 tokens fetched (THETA returned empty from Kraken)
- Run manually or via weekly_train.py Phase 3 every Sunday

**claude_data/dip_windows.json (generated)**
- 19 tokens × ~30d × 24h = ~13,680 candles
- Source of truth for `_compute_danger_hours()` in simplebot.py
- Deployed to Mac and Mint

---

## v4.8.2 — 2026-08-22 (Weekly auto-retrain per token + weekly_train.py Phase 3)

### Changes

**1. Weekly auto-retrain scheduler (simplebot.py)**
- Every Sunday 03:00+ UTC, retrains each watchlist token via `train_model.py` + `hold_model.py`
- Failed token: keeps old model, logs error, continues to next token — no full stop
- `last_retrain_date` persisted so restart doesn't double-fire on same Sunday
- Retrain is buy-path only — no change to sell logic or time-risk model

**2. weekly_train.py Phase 3 — refresh dip windows**
- Added `refresh_dip_windows()` as Phase 3 after hold model training
- Calls `fetch_dip_windows_180d.py` → overwrites `claude_data/dip_windows.json` with fresh 30d candles
- Combined with v4.8.3 hot-reload: bot picks up new danger hours within 1h of Sunday retrain
- Single crontab entry now handles all three phases: ML models → hold model → dip windows

### Tests
- `tests/test_v482.py` — 13 tests (8 schedule logic + 5 per-token resilience)

---

## v4.8.1 — 2026-08-22 (Bull market hold extension + time-risk dip window model)

### Problem
During the Aug 19-22 XRP/all-token rally (+30-50%):
- Bot force-sold 20 trades at avg +2.35% gain (XRP at +10.5%) because time_force_sell hit 8h limit
- `btc_bear_early_exit` fired 4 times into the rally (BTC dipped 1min → bot bailed at +2%)
- Aggressive mode (size_mult=1.5) never activated because BTC RSI=67 exceeded the 65 cap
- Bot was buying at 22:00/05:00/18:00 UTC — historically bad windows where 11-14 tokens dip simultaneously

### Changes

**1. hold_limit_hours() — Greed extended to 24h/48h (was 8h/10h)**
- F&G 60-79 (Greed): 8h → 24h. Trailing stop now primary exit during bull markets.
- F&G 80+ (Extreme Greed): 10h → 48h. Full 2-day window for blow-off tops.
- Fear/Neutral limits unchanged (2h/3h/5h) — capital protection in bad markets stays.
- Root cause: XRP was force-sold at $1.22 (+10.5%) at 14.8h. With 24h limit, trailing stop would have caught $1.59 (+44%).

**2. btc_bear_early_exit — skip in Greed markets when gain < 5%**
- Now skips early exit if F&G ≥ 60 AND gain < 5%. In bull markets brief BTC dips are noise.
- Only fires in Fear markets OR when locked gain ≥ 5% (worth protecting).
- Root cause: 4 exits Aug 19-21 at +0.84-2.70% into a 50% rally.

**3. compute_aggression_mode() — BTC RSI upper bound 65 → 70**
- Aggressive mode (size_mult=1.5) now activates when F&G ≥ 60 AND BTC RSI 40-70 (was 40-65).
- During real rallies BTC RSI sits at 65-72, locking out aggressive mode entirely.
- Root cause: bot deployed normal size during the entire Aug 19-22 rally.

**4. Time-risk window model (new)**
- Raises score_floor during historically bad UTC buy windows (from 180d Kraken candle analysis).
- DANGER HOURS: 22:00 (14 tokens dip), 05:00 (13 tokens), 18:00 (11 tokens) — US/Asia session transitions.
- DANGER DAYS: Monday (18/19 tokens negative).
- Penalty: +8pts floor during danger hours, +5pts on Monday, +10pts if both.
- Weak signals (score 40-50) blocked during these windows. Strong signals (60+) still pass.
- New functions: `time_risk_floor_penalty()`, `time_risk_score_floor()`, `time_risk_token_score_floor(sym)`
- Wired into both buy call sites (signal-only path + main buy gate).

### Tests
- 275 tests pass (test_v481.py: 26 new tests across all 4 changes)

---

## bot_server.py update — 2026-08-22 (add train_model.py to deploy whitelist)

**_DEPLOY_WHITELIST** — added `train_model.py`
- Allows deploying `train_model.py` directly via `/api/deploy` from the dashboard HTML, same as simplebot.py.

---

## train_model.py update — 2026-08-22 (ML training improvements: lookahead, history, class weights)

### Changes

**LABEL_LOOKAHEAD: 6 → 12**
- Labels now look 12 candles (12h) ahead to call BUY/SELL/HOLD, aligning with the bot's 8h time_force_sell hold limit. Previously 6h lookahead was too short — a trade that peaks at 10h would be mislabelled HOLD.

**CANDLES_TO_PULL: 720 → 2160 (30 days → 90 days)**
- 3x more training data per token. Reduces WF-CV fold variance — HBAR was swinging 40%→77% per fold due to tiny fold size. More data = more stable cross-validation = more reliable accuracy estimates.

**Class weights: already in place (no change needed)**
- XGBoost uses `compute_sample_weight("balanced")` as `sample_weight` — BUY class already upweighted.
- RandomForest already has `class_weight="balanced"`.
- GradientBoosting uses the same `sample_weight` from compute_sample_weight.

### Impact
- Tonight's 02:00 AM cron training will use all 3 improvements.
- Expect more stable WF-CV folds and higher BUY-precision across tokens.
- HBAR and XLM (previously 0% BUY-precision) should recover.

---

## v4.8.0 — 2026-08-21 (fix: ML degenerate classifier guard + semi-trust floor + DCA float + dust rescue band)

### Problems fixed

**1. HBAR ML model getting full veto despite 0% buy_precision (degenerate classifier)**
Model showed 67% accuracy but never predicted BUY — all predictions were SELL/HOLD.
`buy_precision = 0.0` → the classifier had learned to avoid BUY entirely, yet got trusted
to block all buys. Every HBAR buy was vetoed for 2+ weeks.

**2. ADA semi-trust killing all trades (halved size below min_trade)**
ADA model accuracy 58% → semi-trusted → half size = $10 < $20 min_trade → bot returned
False and skipped the buy entirely. Semi-trust was designed to reduce risk, not skip.

**3. DCA boundary floating-point: exact 10% drop never fired DCA#3**
`(2.40 - 2.16) / 2.40 * 100 = 9.9999...` due to float precision. The check
`drop_pct < required` returned True at an exact boundary, blocking a valid DCA.

**4. Dust recovery too narrow: only rescued $10.00–$10.90 band**
Original implementation only rescued positions with original buy $11–$12 AND current
notional $10.00–$10.90. Positions that had recovered or were stranded in a wider range
were left permanently stuck.

### Changes

**simplebot.py — `load_ml_models()` — buy_precision guard**
- If `buy_precision < 0.10` (model never predicts BUY): force tier to ignored regardless of accuracy
- Prevents degenerate classifiers from getting full veto power
- HBAR scenario: 67% acc, 0% buy_precision → ignored (not trusted)
- Field missing from older model files: guard skipped, normal accuracy tier applies

**simplebot.py — semi-trust path in buy logic**
- Halved size < min_trade → use min_trade instead of returning False
- ADA scenario: $20 trade halved = $10 < $20 min → now buys at $20
- Log line distinguishes `semi-floor` from normal semi-trust halving

**simplebot.py — `_should_dca()` — DCA drop rounding**
- `drop_pct = round((avg_buy - price) / avg_buy * 100, 2)` instead of raw float
- Fixes: `9.9999...% < 10.0%` was returning True at an exact 10% boundary
- DCA#3 and DCA#4 now fire correctly when price is exactly at threshold

**simplebot.py — `check_dust_positions()` — rescue band widened**
- Removed original-buy-value constraint ($11–$12) — was too restrictive
- New condition: current notional between **$10.10 and $12.00**
- Added no-loss guard: `price >= buy_price` (loss prevention rule)
- Positions above $12 handled by main sell logic; below $10.10 unsellable

**tokens_config.py** (NEW — single source of truth for token registry)
- 22 tokens with Binance pair, Kraken pair, qty/price decimals, ML thresholds
- Replaces per-file hardcoded token lists across train_model.py, backtest.py, check_bot_health.py
- Phase 2 (simplebot.py + exchange_binance.py migration) deferred

**train_model.py, backtest.py, check_bot_health.py**
- All now import from `tokens_config.py`
- train_model.py: was training 8 tokens, now trains all 22
- backtest.py: uses `KRAKEN_TOKENS` and `ML_THRESHOLDS` from config
- check_bot_health.py: uses `TRADEABLE_SYMBOLS` from config

### Tests
- `tests/test_v480.py`: 11 tests — buy_precision guard (6), semi-trust floor (5). All pass.
- `tests/test_dca_ladder.py`: helper updated to use `round(drop, 2)` to match production. 49/49 pass.
- `tests/test_manual_override.py`: dust tests updated for $10.1–$12 band. 19/19 pass.

---

## v4.7.9 — 2026-08-21 (fix: RSI gate raised 65→72 in Greed — Proposal 3 v1)

### Problem fixed
RSI > 65 hard block was regime-agnostic. In Greed, trending tokens (XRP, DOGE, LINK)
regularly run RSI 65–72 without reversing — the gate was blocking real momentum entries.
Aug 21: 8K RSI blocks in 48h, all in a Greed regime where RSI>65 = trending, not overbought.

### Change
**simplebot.py — RSI gate in `should_buy()`**
- Fear/Neutral (F&G < 60): gate unchanged at RSI > 65 (24.7% win rate data stands)
- Greed (F&G ≥ 60): gate raised to RSI > 72
- Log updated: shows `Greed gate` vs `standard gate` and current F&G value
- Per-token thresholds (XRP:75, ADA:68 etc.) deferred to v2 — needs more data

**Tests**
- `tests/test_v479.py`: 13 tests — Greed pass/block, Fear/Neutral unchanged, F&G=59/60 boundary, Extreme Greed, exact boundary values

---

## v4.7.8 — 2026-08-21 (fix: per-token score floors — stop Greed paralysis on structurally-low-scoring tokens)

### Problem fixed
Global Greed floor (52) was blocking tokens like ADA (score=50), XRP (score=41), LINK (score=42)
that structurally never reach 52 even with real momentum. Aug 21: ADA blocked by exactly 2 pts
while gaining +6.3%. $260 cash sat idle. 168K floor-blocks in 48 hours.

### Changes

**simplebot.py — new constants**
- `TOKEN_SCORE_FLOOR` dict: per-token floors for ADA:43, SOL:43, LINK:42, XLM:42, HBAR:42, XRP:40, DOGE:40, RENDER:40

**simplebot.py — new function `token_score_floor(sym)`**
- Returns `min(score_floor(), TOKEN_SCORE_FLOOR.get(sym, 9999))`
- Per-token floors can only RELAX the global bar, never tighten it
- Unknown tokens (e.g. BTC, ETH) get global floor unchanged (9999 loses min)
- In Fear regime (floor=37), token floors (40–43) are higher → global wins

**simplebot.py — call sites updated**
- `_should_buy()` signal-only path: `_floor = score_floor()` → `token_score_floor(symbol)`
- Main loop buy gate: `score < score_floor()` → `score < token_score_floor(sym)`

**Tests**
- `tests/test_v478.py`: 11 tests — Greed pass/block, fear global-wins, neutral relaxes, extreme Greed, Aug-21 ADA scenario

---

## v4.7.7 — 2026-08-21 (fix: lock sell_target at buy time — prevent F&G regime-shift exit-bar creep)

### Problem fixed
F&G shifted Fear (40) → Greed (62) overnight. This simultaneously raised:
- Buy floor: 45 → 52 (blocked new buys)
- Sell target: 1.5% → 3.0% (trapped existing positions needing twice the gain to exit)

Positions bought in Fear were silently required to hit a Greed-era target they were never priced for.
Aug 20–21 analysis: $260 cash idle, 168K floor-blocks, 0 buys over 48 hours despite +5–6% market moves.

### Changes

**simplebot.py — buy paths (write side)**
- Main buy position dict: added `"sell_target_pct": sell_target()` — locks current F&G sell target into position at buy time
- Manual buy position dict: same lock applied
- Seeded/deposit positions: intentionally NOT changed — no buy-time F&G context available; fall back to live `sell_target()`
- DCA path: intentionally NOT changed — preserves the original locked value from the first buy

**simplebot.py — `should_sell()` and `sig_hold_exit()` (read side)**
- `_dyn_target = sell_target()` → `pos.get("sell_target_pct") or sell_target()`
  - Uses locked value when present; falls back to live `sell_target()` for legacy/seeded positions
- Log line updated: shows `(locked)` vs `(live)` so it's visible which path is active

**Tests**
- `tests/test_v477.py`: 6 tests covering locked Fear target survives Greed shift, Greed buy uses 3.0%, legacy fallback, DCA preservation, extreme regime swing, None-value fallback

---

## v4.7.6 — 2026-08-20 (fix: DCA ladder — stop repeated buys at same price)

### Root cause fixed
`_should_dca()` used a flat `DCA_DROP_PCT = 1.5%` threshold, allowing DCA every 5 minutes
as long as price was down even 1.5% from avg. ICP was bought 7 times at $2.2860 in 30 minutes.

### Changes

**simplebot.py — constants**
- Replaced `DCA_DROP_PCT = 1.5` with `DCA_LADDER = [3.0, 6.0, 10.0, 15.0]` and `MAX_DCA = 4`

**simplebot.py — `_should_dca()`**
- Hard cap: DCA#5+ always blocked (`dca_done >= MAX_DCA → return False`)
- Escalating threshold: DCA#1 needs -3% drop, DCA#2 needs -6%, DCA#3 needs -10%, DCA#4 needs -15%
- Drop always measured from current average buy price (unchanged)
- Tests: 51 tests across 9 sections in `tests/test_dca_ladder.py` — includes real-world ICP scenario
- Section 9 (new): ICP Aug-20 scenario — 13 tests covering each ladder step, the hard cap, and regression proof that old 7x repeated-buy is now blocked
- Tests now import `DCA_LADDER` and `MAX_DCA` directly from `simplebot.py` (no more inline mirrors)

---

## v4.7.5 — 2026-08-20 (fix: watcher password pipe + stale alert)

### Files changed
- `simplebot.py`
- `bot_watcher.py`
- `simplebot_dashboard.html`
- `.gitignore`

### Root cause fixed
bot_watcher.py was launching simplebot.py with `stdin=subprocess.PIPE` and writing
the keystore password to stdin. But simplebot uses `getpass.getpass()` which reads
directly from `/dev/tty`, bypassing stdin entirely. The password was never received.
On every watcher-triggered restart the bot waited for terminal input, got nothing,
and crashed — leaving the watcher alive but the bot dead with no visible error.

### Changes

**simplebot.py — `_load_keys()`**
- Checks for `.bot_pass` temp file before calling `getpass()`
- If `.bot_pass` exists: reads password, deletes file immediately (chmod 600, exists <1s)
- Falls back to `getpass()` for manual starts (no watcher)

**bot_watcher.py — `launch_bot()`**
- Writes password to `.bot_pass` (chmod 600) just before launching bot
- Removed broken `stdin=subprocess.PIPE` approach
- stdout + stderr now piped to `watcher.log` — startup errors are visible
- `_cleanup_pass_file()` called in `kill_bot()` — stale `.bot_pass` never lingers

**simplebot_dashboard.html**
- Red alert banner added — sticky at top, fires when bot state is stale >5 min
- Shows time since last state update ("Last state update: 12m ago")
- Also fires when bot_server is unreachable entirely
- Clears automatically when bot comes back

**.gitignore**
- Added `.bot_pass`

---

## v4.7.4 — 2026-08-20 (bug fix: recent_trade_performance + APPROVED_TOKENS)

### Files changed
- `simplebot.py`
- `tests/test_v474.py` (new — 16 tests)

### Bugs fixed

**Bug 1 — recent_trade_performance() always returned {} (silent, since v4.5.x)**
- Root cause: filter used lowercase `"sell"` but journal always writes `"SELL"`.
  Every call returned empty dict. Performance multipliers in rebalance_trade_sizes()
  were always 1.0 for every token — allocation scoring's recent-performance layer
  was completely dead without any error or warning.
- Why tests didn't catch it: all tests for recent_performance_multiplier() inject
  a pre-built perf dict directly, bypassing recent_trade_performance() entirely.
  Zero test coverage on the journal-reading function itself.
- Fix: line ~2474 in recent_trade_performance() — `"sell"` → `"SELL"`
- Impact: from this version, tokens with good recent win rates get allocation boosts;
  tokens with poor recent performance get reduced allocation as designed.

**Bug 2 — AVAX, LINK, SUI in TOKEN_SETTINGS but missing from APPROVED_TOKENS (since v4.5.1)**
- Root cause: when added in v4.5.1, all three were put in TOKEN_SETTINGS (config)
  but not in APPROVED_TOKENS (the set that builds the TOKENS dict).
  TOKENS = {sym: EX.pair(sym) for sym in APPROVED_TOKENS} — so none of the three
  ever had prices fetched, indicators computed, or buy/sell decisions made.
- Why tests didn't catch it: test_v451.py only checked TOKEN_SETTINGS, never APPROVED_TOKENS.
- Fix: added "AVAX", "LINK", "SUI" to APPROVED_TOKENS.
- Impact: all three now active — prices fetched every cycle, buy/sell decisions run.

### Tests added — tests/test_v474.py (16 tests)

**TestRecentTradePerformanceCaseSensitivity (8 tests)**
- Uppercase SELL entries are counted
- Lowercase sell entries are ignored (confirms journal never writes them)
- Wins/losses counted correctly
- total_profit sums correctly
- BUY entries ignored
- Entries outside time window excluded
- Missing journal returns {} silently
- Source-level check: filter string is "SELL" not "sell"

**TestApprovedTokensCompleteness (8 tests)**
- AVAX, LINK, SUI, PENGU each individually in APPROVED_TOKENS
- INVARIANT: all TOKEN_SETTINGS keys (except BTC/ETH) in APPROVED_TOKENS
- Reverse invariant: all APPROVED_TOKENS have TOKEN_SETTINGS entries
- BOT_VERSION >= 4.7.4

---

## v4.7.3 — 2026-08-19 (add PENGU; DCA ladder tests)

### Changes
- `simplebot.py` — added PENGU (Pudgy Penguins) to APPROVED_TOKENS and TOKEN_SETTINGS:
  `trade_usd=$10, sell_pct=2.5%, rsi_buy=38, buy_dip=3.0%`
  30-day avg daily range = 4.6%, listed on Binance.US
  Dynamic dollar_guard floor = $0.12 at $10 position (v4.7.2)
- `tests/test_dca_ladder.py` — NEW: 37 tests for escalating DCA ladder (v4.7.3 prep)
  Covers all 4 thresholds, hard cap at DCA#4, ADA real-world scenario

### Note
DCA ladder logic (escalating thresholds replacing flat 1.5%) tests written
but simplebot.py code change deferred — will ship as part of same deployment.

---

## v4.7.2 — 2026-08-18 (dynamic dollar_guard: min(fees+1%, $0.50 cap))

### Problem
Fixed dollar_guard was $0.25 flat, blocking RENDER sells ~58,000 times.
RENDER is a $10 position — at +1.74% gain net profit = $0.154 which is
below $0.25, so the bot could never sell RENDER. Same trap for any small
`trade_usd` token.

### Changes
- `simplebot.py` — replaced fixed `MIN_NET_PROFIT_USD = 0.25` with dynamic
  formula in `should_sell()`:
  `_min_net = min((trade_usd × 0.004) + (trade_usd × 0.01), 0.50)`
  (round-trip fees at 0.2% each side + 1% of position, capped at $0.50)
  - $10 position → min=$0.12 (was $0.25, now unlocked)
  - $20 position → min=$0.24
  - $131 XRP → min=$0.50 (capped, same as before)
  - Log line updated to explain "fees+1% floor, capped $0.50"
- `tests/test_loss_prevention.py` — `TestDollarGuard` class rewritten with
  9 tests covering small/medium/large positions and cap behaviour

### Pre-existing test failure (unrelated)
- `test_v450.py::TestScoreHoldV450::test_strong_bull_environment_scores_high`
  score=52 vs expected ≥55 — pre-dates v4.7.2, not caused by this change

---

## v4.7.1 — 2026-08-15 (patch: write version to state file)

### Changes
- `simplebot.py` — added `"version": BOT_VERSION` to state dict so dashboard shows `v4.7.1` instead of `v?`

---

## v4.7.0 — 2026-08-15 (ML data collection: sell_decisions + hold_decisions)

### Files changed
- `ml_data.py` — two new tables + insert/update/label/pending functions for sell and hold
- `simplebot.py` — wire insert_sell at trade close; delta-triggered insert_hold in should_sell(); `_hold_last` state tracker
- `tests/test_v470_ml_data.py` — NEW: 67 tests for sell/hold tables
- `tests/test_ml_data.py` — two test fixes for version bump and table count
- `docs/v470_design.md` — design doc for this version
- `CHANGELOG.md` — this entry

### Changes

**ml_data.py** (extended from v4.6.0)
- VERSION bumped to 4.7.0
- `_PENDING_SELL_PATH` / `_PENDING_HOLD_PATH` default paths added
- `_SELL_SCHEMA` — sell_decisions table: identity + trade context (buy_price, net_usd, hold_hours, peak_price_seen, peak_pct, score_hold_at_sell) + 68 indicators + 6hr min/max tracking + sell_quality label
- `_HOLD_SCHEMA` — hold_decisions table: identity + trigger + hold context (buy_price, hold_hours, pct_from_buy, score_hold) + 68 indicators + 6hr min/max tracking + hold_quality label
- `init_db()` — now also creates sell_decisions and hold_decisions (backward compatible)
- `insert_sell(log_id, trade_id, symbol, sell_price, exit_reason, buy_price, net_usd, hold_hours, peak_price_seen, score_hold_at_sell, indicators)` — one row per trade close; all tracking columns NULL at insert
- `insert_hold(log_id, trade_id, symbol, hold_price, trigger, buy_price, hold_hours, pct_from_buy, score_hold, indicators)` — one row per delta-trigger fire; all tracking columns NULL at insert
- `update_minmax_sell(log_id, current_price, sell_price, hours_since)` — post-sell price tracking
- `update_minmax_hold(log_id, current_price, hold_price, hours_since)` — post-hold-check price tracking
- `compute_sell_quality(price_max_pct, price_min_pct, sell_pct)` → great/early/correct/neutral
- `compute_hold_quality(price_max_pct, price_min_pct)` → correct/wrong/neutral
- `write_training_label_sell(log_id, sell_pct)` — writes sell_quality at 6hr mark
- `write_training_label_hold(log_id)` — writes hold_quality at 6hr mark
- `add/remove_pending_sell(log_id, symbol, sell_price, sell_pct)` — JSON queue management
- `add/remove_pending_hold(log_id, symbol, hold_price)` — JSON queue management
- `run_checks()` — extended: now also processes pending_sell_checks.json and pending_hold_checks.json; accepts `pending_sell_path` and `pending_hold_path` kwargs

**Labeling rules:**
- sell_quality: great (price_max_pct ≤ 0), early (≥ sell_pct), correct (min < -1%, max < sell_pct), neutral
- hold_quality: correct (max ≥ 1%), wrong (min ≤ -1% and max < 1%), neutral

**simplebot.py** (wiring — done in next step after simplebot review):
- `_hold_last: dict[trade_id, dict]` — tracks last logged hold state per trade (score_hold, btc_momentum, price, fg_zone, ts)
- 6 delta triggers in should_sell(): first_check, score_drop (≥8pts), btc_signal_change, price_move (≥2%), fg_zone_change, heartbeat (≥2h)
- insert_sell + add_pending_sell called at trade close (same place as write_actual_outcome)
- insert_hold + add_pending_hold called when any delta trigger fires
- _hold_last[trade_id] cleared when position closes
- BOT_VERSION bumped to 4.7.0

---

## v4.6.0 — 2026-08-14 (ML data collection: SQLite, buy_decisions + skip_decisions)

### Files changed
- `ml_data.py` — NEW: all SQLite ML data collection logic
- `simplebot.py` — import ml_data, wire insert_buy/insert_skip/run_checks/write_actual_outcome
- `tests/test_ml_data.py` — NEW: 65 tests for ml_data module
- `tests/test_v451.py` — version check loosened to ≥ 4.5.1 (tuple comparison)
- `tests/test_v453.py` — version check loosened to ≥ 4.5.3 (tuple comparison)
- `CHANGELOG.md` — this entry

### Changes

**ml_data.py** (new module)
- `init_db()` — creates `buy_decisions` and `skip_decisions` SQLite tables (idempotent)
- `insert_buy(log_id, trade_id, symbol, price, reason, indicators)` — one row per BUY decision; 68 indicator columns frozen at insert; all outcome columns NULL
- `insert_skip(log_id, symbol, price, reason, indicators)` — one row per SKIP decision; same 68 indicator columns
- `update_minmax_buy/skip()` — updates price_min/price_max and timing only when new extremes hit
- `compute_buy_quality(net_usd, hold_hours, trade_closed)` — returns great/good/slow/loss/flat
- `compute_market_verdict(price_max_pct, price_min_pct, sell_pct)` — returns missed/correct/neutral
- `compute_bot_caught_it(symbol, skip_ts_unix, window_hours, db_path)` — SQL query check
- `write_training_label_buy/skip()` — writes 6hr window labels; silently ignores unknown IDs
- `write_actual_outcome(trade_id, net_usd, hold_hours, exit_reason)` — writes real trade outcome
- `add/remove_pending_buy/skip()` — manages JSON queues for background checker
- `run_checks(positions, get_price_fn, ...)` — background checker; called every bot iteration

**simplebot.py**
- `import ml_data as MLD` added
- `_mld_buy_ctx: dict = {}` module-level global — bridges should_buy() → main loop (trade_id not known at decision time)
- `MLD.init_db()` called at bot startup in `run()`
- `_mld_indic` dict built in `should_buy()` once all 68-column data is available
- All 3 BUY paths: `_mld_buy_ctx` staged; main loop calls `insert_buy + add_pending_buy` after position created with trade_id
- Both SKIP paths: `insert_skip + add_pending_skip` called directly (no trade_id needed)
- After sell completes: `write_actual_outcome(trade_id, profit, hold_hours, exit_reason)` called
- `MLD.run_checks()` called every main loop iteration (exceptions swallowed — never crashes bot)
- `BOT_VERSION` bumped to 4.6.0

### Design
See `docs/v460_design.md` for full schema, labeling rules, and future use of this data.

6-hour training window: only first 6 hours after a buy matter for entry quality. Trades still open at 6hr get `buy_quality = slow`. Actual outcome (whenever trade closes) is written separately as `actual_quality`.

---

## v4.5.3 — 2026-08-12 (hotfix: ML hot-reload + hold_model accuracy tier)

### Files changed
- `simplebot.py` — fixed `load_models` → `load_ml_models`, added hold_model accuracy tier
- `tests/test_v453.py` — 9 new tests for ML maintenance block
- `tests/test_v451.py` — version check loosened to ≥ 4.5.1

### Changes

**simplebot.py**
- `load_models()` → `load_ml_models()` in hourly reload block (line 4034) — bug existed since v4.5.2, caused every model retrain to be silently ignored; .reload_requested marker never cleared, retried every hour forever
- `hold_model` accuracy tier added: same 3-tier pattern as `ml_predict()`. pkl with accuracy < 55% now falls back to score_hold rules instead of taking full veto control. Prevents a poorly trained model from overriding all rules unconditionally.
- `BOT_VERSION` bumped to 4.5.3

**tests/test_v453.py** (new — 9 tests)
- `test_load_ml_models_defined_in_source` — function exists by name
- `test_load_models_bare_name_not_called` — bare `load_models()` not present anywhere
- `test_reload_block_uses_load_ml_models` — reload block calls correct function
- `test_version_is_453` — version check
- `test_hold_model_accuracy_check_in_source` — accuracy check present in code
- `test_hold_model_low_accuracy_fallback_documented` — fallback documented
- `test_hold_model_no_unconditional_full_veto` — accuracy guard present before veto
- `test_reload_marker_removed_after_success` — marker cleaned up on success
- `test_reload_marker_removal_is_inside_try_block` — cleanup inside try, not after

---

## v4.5.2 — 2026-08-12 (hotfix: state write error visibility)

### Files changed
- `simplebot.py` — state write errors now logged + written to UI
- `bot_server.py` — error banner shown when state write fails
- `tests/test_real_data.py` — loosened time-sensitive hold threshold (±10pt variance from _us_hours_pts)

### Changes

**simplebot.py**
- `_state_last_error`: new loop variable tracking last state-write exception
- State write `except Exception: pass` → now logs `"State write error: {e}"` as WARN
- On failure: writes minimal `{"error": ..., "updated": ...}` to `bot_state.json` so UI always gets something
- On success: clears `_state_last_error`, includes `"last_error"` field in full state dict

**bot_server.py**
- Added amber `#error-alert` banner: shows when `s.error` or `s.last_error` is present but bot is not down
- Message: "⚠ State error: <error text>" — visible without needing to check logs

**tests/test_real_data.py**
- `test_hold_score_above_55_in_bull`: threshold 48 → 40 (score varies by ±10 due to `_us_hours_pts()` time-of-day, was fragile)

---

## v4.5.1 — 2026-08-12 (updated: real-data tests added)

### Files changed
- `exchange_binance.py` — AVAX, LINK, SUI added to all four config dicts
- `simplebot.py` — AVAX, LINK, SUI added to TOKEN_SETTINGS; version + requirements header updated
- `tests/test_v451.py` — 13 new smoke tests

### Changes

**exchange_binance.py**
- `PAIRS`: AVAX→AVAXUSD, LINK→LINKUSD, SUI→SUIUSD
- `QTY_DECIMALS`: AVAXUSD=2, LINKUSD=2, SUIUSD=1
- `PRICE_DECIMALS`: AVAXUSD=2, LINKUSD=3, SUIUSD=4
- `MIN_ORDER_USD`: all three set to $10.0 (Binance.US minimum)

**simplebot.py**
- `TOKEN_SETTINGS`: AVAX (sell_pct=3.5, trade_usd=$35), LINK (sell_pct=3.0, trade_usd=$35), SUI (sell_pct=4.0, trade_usd=$30). All rsi_buy=38.
- Requirements header updated: "Current version: 4.5.1"
- `BOT_VERSION` = "4.5.1"

**tests/test_real_data.py** (added post-deploy)
- 37 tests derived from real Aug 11 dump data (79,605 rows)
- Sections: Buy signals (7), Hold signals (6), Sell signals (7), VWAP real contexts (3), Peak-dist real positions (4), Golden critical (10)
- Covers fall-through scenarios: 1949 SIGNAL_ONLY RSI=100 blocks, KNIFE blocks (941), sig_hold_exit (59), time_force_sell (6), SIG_BLOCK with conflicting stoch/RSI
- Locked GOLDEN tests: RSI flat-price not -18, ROC sell rising<0, VWAP below+falling bearish, hold<45 triggers exit

**tests/test_loss_prevention.py** (added post-deploy)
- 65 tests covering every loss-prevention guard in should_sell():
  - TestConstantsSanity (6): TAKER_FEE, MIN_NET_GAIN_PCT, MIN_NET_PROFIT_USD, DAILY_TARGET constants locked
  - TestPriceGuard (5): price ≤ buy_price → HOLD — never sell below buy
  - TestFeeGuard (8): gain ≤ 0.2% → HOLD — net loss after fees
  - TestDollarGuard (6): net dollars < $0.25 → HOLD — dollar minimum guard
  - TestCrashStoploss (8): all 4 conditions required simultaneously; boundary cases
  - TestSigHoldExitWait (7): score<45 but gain<target → MUST wait (v4.3.1 bug fix regression)
  - TestTrailingStopTiers (10): all 4 trail tiers + activation threshold + fire/no-fire scenarios
  - TestTimeForceSelGuard (5): time_force_sell only fires above 0.2% gain
  - TestBearEarlyExit (7): bear/crash exits at ≥0.5%, holds below threshold
  - TestSellGuardOrder (3): guards fire in correct sequence (crash_stoploss first)

### Test results
- Full pytest suite: 176 passing (test_v440 + test_v450 + test_v451 + test_real_data + test_loss_prevention)
- test_signals.py: 75 passing (run separately)

---

## v4.5.0 — 2026-08-12

### Files changed
- `signals.py` — hold/sell signal improvements
- `simplebot.py` — pass peak_price to score_hold, bump version
- `tests/test_v450.py` — 34 new tests

### Changes

**signals.py**
- `_vwap_pts(bullish_context=True)` FIXED — now ROC-aware (period=10), matching the
  v4.4.0 fix applied to `_vwap_pts_buy()`. Below VWAP while falling = bearish (-8 pts),
  not bullish. Below VWAP while recovering = oversold bounce (+10 pts).
- `_rsi_value_pts_hold()` NEW — RSI value scoring for hold context (±15 pts).
  High RSI (>75) = reversal imminent (-15). Low RSI (<35) = oversold, likely to recover (+10).
  Opposite polarity to buy: hold rewards moderate RSI, penalises overbought.
- `_peak_dist_pts_hold(price, peak_price)` NEW — tracks how far price has fallen from
  peak since buy (±8 pts). Dropped >3% = reversal confirmed (-8). Near peak = trend intact (+5).
- `_roc_pts_sell()` NEW — corrected ROC for sell context (±12 pts).
  BUG FIX: prior code used `_roc_pts_hold() * -1` which gave +5 for rising prices
  (wrong — rising = don't sell). New logic: rising = hold, falling = sell.
- `score_hold()` — added `peak_price=None` parameter; added `_rsi_value_pts_hold()` and
  `_peak_dist_pts_hold()` to raw sum.
- `score_sell()` — replaced `_roc_pts_hold(prices) * -1` with `_roc_pts_sell(prices)`.

**simplebot.py**
- Both `score_hold()` call sites now pass `peak_price` (from `pos.get("peak_price", buy_price)`).
- Pre-buy `score_hold` gate: passes `peak_price=price` (fresh buy, no history).
- `BOT_VERSION` bumped to `"4.5.0"`.

**tests/test_v440.py**
- `test_bot_version_is_440` updated to `test_bot_version_is_440_or_later` — version check
  now asserts ≥ 4.4.0 so it stays green across future releases.

### Test results
- Full suite: 75 (test_signals.py) + 61 (test_v440.py) + 34 (test_v450.py) = **170 tests, all passing**.

---

## v4.4.0b — 2026-08-12 (same day patch)

### Files changed
- `simplebot.py` — add pct_1h, pct_4h, pct_roc to token_states in state dump
- `bot_server.py` — add Price Moves chart (missed opportunity tracker)

### Changes
**simplebot.py**
- Token state dump now includes `pct_1h` (% change vs 60 min ago), `pct_4h` (vs 4h ago), `pct_roc` (10-bar ROC).
  Requires 60+ price ticks for 1h, 240+ for 4h. None when insufficient history.

**bot_server.py**
- New "📈 Price Moves — Missed Opportunities" chart card, between Tokens table and Recent Trades.
- Reads pct_1h/pct_4h/pct_roc from /api/status token data; refreshes every 60s.
- Tokens sorted by absolute magnitude (biggest movers first).
- Bidirectional horizontal bar chart: green bars right = up, red bars left = down.
- RSI badges: RSI↓ (oversold ≤30) and RSI↑ (overbought ≥65) shown per token.
- HOLD badge shown for tokens currently in a position.
- Window selector: 1h Change / 4h Change / 10-bar ROC.

---

## v4.4.0 — 2026-08-12

### Files changed
- `simplebot.py`
- `signals.py`
- `tests/test_v440.py` (new — 27 tests)

### Changes

**signals.py**

- `_atr_pts_buy()` **NEUTRALISED** — now always returns 0. ATR measures volatility only, not direction. Data: high-ATR coins that were crashing also had high ATR, so it was rewarding falling knives. ATR still used for position sizing; function kept to avoid breaking callers.
- `_roc_pts_buy()` **FIXED** — logic was partially inverted (was penalising drops, rewarding rises). Now correctly rewards drops (mean reversion) and penalises rises (chasing). Data proof: ROC < -3% → 40.2% win, +0.233% avg; ROC > +3% → 25.4% win, -0.754% avg.
- `_vwap_pts_buy()` **NEW** — buy-specific VWAP logic, replaces `_vwap_pts()` in `score_buy()`. Old logic gave +10 pts for being below VWAP regardless of direction (wrong — falling through VWAP is bearish). New logic: below VWAP + 10-period ROC ≥ 0 → +10 (genuine oversold bounce); below VWAP + still falling → -8 (falling knife); above VWAP + rising → -10 (chasing). `_vwap_pts()` unchanged for hold/sell (their VWAP fix deferred to v4.5.0).
- `_us_hours_pts()` **FIXED** — replaced binary US-session gate (±6) with time-of-day windows. Data proof: 8–11h ET → 38.4% win (best window → +10 pts); 15–19h ET → 25.3% win (worst → -10 pts); overnight 0–7h ET → acceptable (+2 pts). Both buy (score_buy) and hold (score_hold) use this function.
- `_rsi_value_pts()` **NEW** — RSI value scoring added as strongest single buy predictor (±20 pts). Data proof: RSI < 20 → 54.1% win, +0.559% avg; RSI 60–70 → 24.7% win, -0.314% avg; RSI 70+ → 25.2% win (hard-blocked in should_buy before score). Handles flat-price edge case (avg_g=avg_l=0 → RSI=50 neutral, not 100).
- `score_buy()` **UPDATED** — new `ema_cross_val` parameter (default None). Bullish EMA cross → +8 pts; bearish → -8 pts. `_rsi_value_pts()` added as first term. `_vwap_pts_buy()` replaces `_vwap_pts()`. `_atr_pts_buy()` now returns 0.

**simplebot.py**

Four hard gates added in `should_buy()` (after existing BTC RSI gate, before ML/signal scoring):

1. **RSI > 65 gate** — blocks buy if RSI > 65. Data: RSI > 65 → 24.7% win rate, -0.31% avg gain.
2. **BTC 1h dump gate** — blocks buy if BTC dropped > 1.5% in last 60 minutes. Data: BTC 1h dump > 1.5% → ~6.7% win rate on alts.
3. **score_hold pre-check gate** — before buying (non-DCA), scores the position as-if just bought. If score_hold < 45, sell conditions already exist → buying would start churn loop. DOGE was churn-looping every 60s confirmed in logs.
4. **Portfolio health gate** — if > 70% of positions are underwater → block new buy. If 50–70% underwater → warn and allow (logged).

ML-ignored fallthrough **FIXED** — tokens with model accuracy < 55% were bypassing all scoring (was `return True` unconditionally). Now computes `score_buy()` signal-only score and enforces `score_floor()`. Block and log if below floor; allow and log if above.

EMA cross passed to `score_buy()` in both ML-BUY and SIGNAL_ONLY paths.

Detailed buy/skip logs added on every decision path with RSI value, EMA cross, score, floor, and gate name.

BOT_VERSION bumped: 4.3.11 → 4.4.0

**tests/test_v440.py** (new — 27 tests)
- `TestRocPtsBuyFixed` (5): drop → positive pts, rise → negative pts, gradient, direction ordering
- `TestAtrPtsBuyNeutralised` (2): high ATR = 0, low ATR = 0
- `TestRsiValuePts` (5): deeply oversold ≥ 15 pts, overbought negative, neutral not extreme, gradient holds, short data = 0
- `TestUsHoursPtsFixed` (4): morning = +10, afternoon = -10, overnight = +2, morning > afternoon
- `TestVwapPtsFixed` (4): below VWAP falling ≤ 0, above VWAP rising ≤ 0, sell context unchanged, returns int
- `TestScoreBuyV440` (6): EMA bull adds pts, EMA bear reduces, oversold > overbought, crash caps at 42, 0-100 range, drops score > rises
- `TestVersionV440` (1): BOT_VERSION == "4.4.0"

---

## v4.3.11 — 2026-08-11

### Files changed
- `simplebot.py`
- `tests/test_v4311.py` (new — 17 tests)

### Changes
**simplebot.py**
- `MIN_NET_PROFIT_USD = 0.25` constant added near `TAKER_FEE` / `MIN_NET_GAIN_PCT`
- Dollar guard block added in `should_sell()` immediately after existing fee guard (Golden Rule extension)
  - Formula: `net_dollars = (gain_pct/100 × trade_usd) − (trade_usd × TAKER_FEE × 2)`
  - If `net_dollars < MIN_NET_PROFIT_USD` → block sell, log `🔍 dollar_guard BLOCKED`
  - Applies to ALL sell exits (time_force_sell, btc_crash_emergency, btc_bear_early_exit, sig_hold_exit, daily_target, trailing_stop, rules, ML sell)
  - `crash_stoploss` fires BEFORE fee guard / dollar guard — deliberately unaffected
- BOT_VERSION bumped: 4.3.10 → 4.3.11

**tests/test_v4311.py** (new — 17 tests)
- `TestDollarGuardConstant` (2 tests): `MIN_NET_PROFIT_USD` exists and equals 0.25
- `TestDollarGuardBlocksBearExit` (4 tests): $10/$20 trades at small gains blocked by dollar guard in bear/crash market
- `TestDollarGuardBlocksTimeForce` (3 tests): time-forced sells on $10/$20 trades blocked when net < $0.25
- `TestDollarGuardBlocksCrashEmergency` (2 tests): btc_crash_emergency path blocked when dollar guard fires
- `TestDollarGuardBlocksDailyTarget` (1 test): daily-target path blocked when net < $0.25
- `TestDollarGuardBoundary` (3 tests): just-under blocked, clearly-above passes on $20 and $50 trades
- `TestDollarGuardPasses` (3 tests): $10/$20/$100 trades with large gains clear the guard and sell

---

## v4.3.10 — 2026-08-11

### Files changed
- `simplebot.py`
- `bot_server.py`
- `tests/test_v4310.py` (new — 25 tests)

### Changes
**simplebot.py**
- `log_decision_data()`: indicators dict now stored as a nested `"indicators"` key in the JSONL record (was spread at top level), making it accessible to both the action page JS (`r.indicators`) and test assertions
- All `log_decision_data()` calls in `should_buy()` now include rich `indicators` dicts covering: `is_dca`, `rsi`, `btc_rsi`, `mkt`, `is_knife`, `ob_imbalance`, `flow_ratio`, `cx_signal`, `ml_vote`, `ml_accuracy`, `ml_trusted`, `ml_semi`, `ml_ignored`, `sig_score`, `fg_val`, `ema_cross_val`, `reduced_size`
- All `log_decision_data()` calls in `should_sell()` now include rich `indicators` dicts covering: `gain_pct`, `buy_price`, `hours_held`, `limit_h`, `rsi`, `hold_score`, `hm_prob`, `mkt`, `fg`, `eff_target`, `hm_features`, `peak_price`, `peak_gain`, `trail_pct`, `daily_profit`, `daily_target`, `btc_drop`, `rule_reason`, `ml_vote`
- Three sell paths that had NO logging now write JSONL records: `daily_target`, `btc_crash_emergency`, `trailing_stop`
- `SIGNAL_ONLY` reason string completely rewritten from `"SIGNAL_ONLY: ml_ignored=True mkt=neutral acc=44%"` to rich format: `"SIGNAL_ONLY: ml_ignored acc=44% mkt=neutral rsi=52.1 ema=bull ob=0.55 cx=neutral"` with full indicators dict
- Hold model input features (`_hm_feat_safe`) captured in indicators dict for every `hm_exit`/`hm_hold` log
- All reason strings improved to include key values (was often empty or minimal)
- BOT_VERSION bumped: 4.3.9 → 4.3.10

**bot_server.py**
- `/action/<log_id>` page completely rebuilt — was showing only 4 gates, now shows ALL gates:
  - BUY decisions: 18-gate compact table (DCA check, price history, RSI, BTC RSI, market regime, knife catcher, order book, flow ratio, cross-exchange, ML vote, ML tier, signal score, fear & greed, EMA cross, size check, etc.)
  - SELL decisions: 20-gate compact table (crash stop, time limit, daily target, BTC crash, trailing stop, RSI exit, hold model, sig_hold, BTC bear, momentum, rules, ML sell, etc.)
  - Gate rows are one-line: icon + name + value + badge (pass/block/terminal) + optional detail
  - Terminal gate highlighted in bold gold — the gate that actually ended the chain
- Model card added: shows buy model vote/accuracy/tier AND hold model input features + prediction probability
- Indicators KV panel shows all raw values from the `indicators` dict in the JSONL record
- All gate reconstruction reads from `r.indicators` (nested dict, aligned with new storage format)

**tests/test_v4310.py** (new — 25 tests)
- `TestLogDecisionDataIndicators` (4 tests): indicators stored under `"indicators"` key; `None` writes empty dict; log_id present
- `TestLogDecisionDataStoresIndicators` (1 test): complex indicators survive round-trip through JSONL
- `TestShouldBuySignalOnlyEnrichedLog` (4 tests): new reason format includes mkt, rsi, ob; old poor format rejected
- `TestShouldBuyIndicatorsInRecord` (3 tests): ML BUY path writes ml_accuracy, ob_imbalance, sig_score
- `TestShouldSellNewLogCalls` (3 tests): daily_target, btc_crash_emergency, trailing_stop now write records
- `TestShouldSellHmExitIndicators` (1 test): hm_exit record includes hm_prob
- `TestActionPageContent` (9 tests): gate table present; buildBuyGates/buildSellGates in page; model section; sig_score display; hold prob display; hm_features used; gate row function; 19 gate numbers

---

## v4.3.9 — 2026-08-10 (patch 2)

### Files changed
- `bot_server.py`
- `tests/test_bot_server_alert.py` (new)

### Changes
**bot_server.py**
- Bot-down alert banner added — full-width red banner appears when state file is >2 min stale
  (root cause for showing this: bot was running but UI showed no visible warning when bot stopped)
- Header background goes dark red when bot is down — makes the alert impossible to miss
- Banner shows how long since last state update: "state last updated 5 min ago — bot may have stopped or crashed"
- Banner also fires when the dashboard server itself becomes unreachable (fetch error)
- Alert is driven by `_state_mtime` already in `/api/status` response — zero new endpoints needed
- Banner pulses red border every 2s for extra visibility

**simplebot.py** (bug fixes, same deploy)
- Indentation error fixed in `score_buy` gate block (was still indented under removed `if _SIG_ENABLED:`)
- `import uuid as _uuid` added at top of file — `log_decision_data()` was using `_uuid.uuid4()`
  but uuid was only imported inside the run loop, causing `NameError` on every decision log call

**tests/test_bot_server_alert.py** (new — 16 tests)
- `_mtime()`: missing file → 0; existing file → recent nonzero timestamp
- `_age_str()`: zero/None → "never"; 30s → seconds; 2min → minutes; 2h → hours
- `api_status()`: response includes `_state_mtime` and `_state_age`; stale file shows minutes
- Bot-down threshold contract: age > 120s → alert fires; < 120s → no alert

---

## v4.3.9 — 2026-08-10

### Files changed
- `simplebot.py`
- `bot_server.py`

### Changes
**simplebot.py**
- `score_buy` gate now ACTIVE in ML-BUY path — if `score_buy < 50`, buy is blocked and logs `🚫 SIG_BLOCK`
  (was computed and logged previously but never enforced)
- `signals.py` import changed from try/except to hard import — bot fails at startup if file missing
- `hold_model.py` import changed from try/except to hard import — same reason
- Removed `_SIG_ENABLED` and `_HM_ENABLED` flags — no more silent degraded mode
- `log_decision_data()` now writes a `log_id` (12-char UUID) to every record in `ml_training_data.jsonl`
- Every decision also logs `📝 ACTION [log_id] DECISION TOKEN @ $price — reason` to `trades.log`
  so log_id is searchable in both files

**bot_server.py**
- New `/api/actions` endpoint — returns last N records from `ml_training_data.jsonl`
- New `/api/action/<log_id>` endpoint — returns single record + all log lines containing that ID
- New `/action/<log_id>` page — opens in new tab, shows full decision flow diagram:
  - Each gate in the buy/sell path shown as a colored step node
  - Green = passed, Red = blocked/stopped here, Blue = sold, Yellow = held
  - Right panel: all indicator values at decision time (RSI, MACD, BB, BTC, etc.)
  - Bottom panel: every log line from trades.log containing this log_id
- New **Actions tab** in dashboard — shows every buy/sell/hold/skip decision
  - Columns: Log ID (clickable), Time, Decision, Token, Price, Market, RSI, EMA Cross, BTC Drop%, Reason
  - Filter dropdown: All / BUY / SELL / HOLD / SKIP
  - Refreshes every 2 minutes independently from main 15s refresh
- `flask.request` added to imports (needed for query params in `/api/actions`)

---

## v4.3.8 — 2026-08-09

### Files changed
- `simplebot.py`
- `bot_server.py`

### Changes
**simplebot.py**
- Fee guard (Golden Rule) restored — `should_sell()` blocks any sell where `gain_pct <= MIN_NET_GAIN_PCT (0.2%)`
  - Root cause of prior bug: 90/93 sells in 7 days exited at avg +0.026%, each a net loss after fees
  - Golden Rule banner added in code — never touch this block
- `TAKER_FEE = 0.001` and `MIN_NET_GAIN_PCT = 0.2` added as named constants near `FORCE_SELL_MIN_GAIN`
- True net profit now calculated at sell time: `gross - buy_fee - sell_fee`
- `total_all_losses` and `total_fees_paid` globals added — tracked across sessions
- `record_profit()` updated to track losses separately and accumulate fees
- `bot_state.json` now writes `all_time_losses`, `all_time_net`, `fees_paid`
- Trade IDs: every buy generates a 12-char UUID (`trade_id`), attached to position dict
- Buy log now prints `[trade_id=...]` and `📋 BUY REASON [id]: ...`
- SELL journal entry updated with `gross_profit`, `fees`, `profit`, `gain_pct_net`, `trade_id`
- `🔍` decision log lines added at every branch in `should_sell()` so every path is traceable
- Master requirements docstring added at top of file — covers all golden rules, token settings,
  full sell decision flow (13 steps), buy logic (16 conditions), version history

**bot_server.py**
- New `/api/trade/<trade_id>/logs` endpoint — returns all log lines containing that trade_id
- New `/api/account` endpoint — returns cash balance, open positions value, total account value,
  all-time wins, losses, net P&L, fees paid
- Dashboard P&L card updated: All-Time Wins, All-Time Losses, NET P&L, Fees Paid rows
- Dashboard ACCOUNT TOTAL section: total = cash + open positions value
- Recent Trades table: 10 columns including Net P&L, Fees, Gain%, Trade ID
- Trade ID column clickable → modal showing all log lines for that trade
- `showTradeLogs()` JS function and log drill-down modal

---

## v4.3.4 — prior session

### Changes
- `hold_model.py` ML hold/exit model added
- `predict_hold()` → probability 0–1; prob < 0.40 → exit
- `extract_features()` and `log_hold_sample()` for continuous training data collection
- `label_closed_trade()` labels hold samples when trade closes (outcome now known)
- importlib reload fix: `_HM` was being re-imported inside `run()` → UnboundLocalError on reload
  Fixed by using `importlib.reload(_HM)` so name binding stays stable

---

## v4.3.1 — prior session (buggy, fixed in v4.3.8)

### Changes
- `sig_hold_exit` added — score_hold < 45 triggers early exit
- **BUG**: sig_hold_exit bypassed sell_pct target AND fee guard entirely
  → caused sells below fee break-even. Fixed in v4.3.8.

---

## v4.3.0 — prior session

### Changes
- `signals.py` signal engine added (score_buy / score_hold / score_sell → 0–100)
- 17 weighted signals: BTC (±20), ATR (±15), ROC (±12), Volume (±12), RSI divergence (±10),
  VWAP (±10), BB width (±8), Funding rate (±8), OI delta (±7), Order book (±7),
  US hours (±6), BTC dominance (±5), Time remaining (±4), Candle pattern (±12 sell only),
  Peak distance (±10 sell only), Time consumed (±8 sell only), RSI speed (±10 sell only)
- `score_buy` hard-capped at 42 during BTC crash
- `score_hold` < 45 → exit gate (see v4.3.1 for bug, v4.3.8 for fix)
- `tests/test_signals.py` — 75 tests, LOCKED — never modify without discussion

---

## v4.2.38 — prior session

### Changes
- `sell_target()` — dynamic sell % by Fear & Greed: 1.2% / 1.5% / 2.5% / 3.0% / 3.5%
  at F&G thresholds 24 / 35 / 59 / 79
- `hold_limit_hours()` — max hold time by F&G: 2h / 3h / 5h / 8h / 10h
  at F&G thresholds 24 / 35 / 59 / 79
- `FORCE_SELL_MIN_GAIN = 0.2` — time-based force sell if held past limit AND gain > 0.2%
- `buy_timestamp` added to all position creation dicts for hold-time tracking
- `tests/test_v4238.py` — 42 tests

---

## v4.2.33 — 2026-08-05

### Changes
- RSI=100 flatline bug fixed: skip appending to price history if price unchanged
- Auth error cooldown: 401/403 halts buys for 30 minutes (`_auth_error_until`)
- Phantom seed fix: verify live exchange balance before seeding positions from persist file
- 10 new trading coins added: THETA, FET, ALGO, UNI, NEAR, ATOM, RENDER, DOT, LTC, ICP
- `MAX_OPEN_TRADES` raised 8 → 12
- `exchange_binance.py` updated with QTY_DECIMALS and PRICE_DECIMALS for all new pairs
  - All new coins: PRICE_DECIMALS=3 (safe middle ground — avoids -1013 price filter errors)
- Bull reallocation: `recent_performance_multiplier()` adjusts per-coin size 0.5x–2.0x
  based on win rate and avg profit from `trade_log.csv`
- `score_floor()` — dynamic buy score floor by F&G: 33 / 37 / 45 / 52 / 58
  (Extreme Fear / Fear / Neutral / Greed / Extreme Greed)
- Bear market guard: `btc_crashing()` fires at ≥5% BTC drop from recent 20-bar high
  - All buys blocked in crash (`combined_market_signal() == "crash"`)
  - Bear market tightens `buy_dip` 1.5x
  - Deploy % hierarchy: normal=95%, bear=70%, crash=50%
  - Bear early exit: sell profitable positions at ≥0.5% gain in bear/crash
- Total tests at this version: 304 across 5 files (all passing)

---

## Standing Rules (never change without discussion)

- NEVER sell at a loss (except crash stop-loss with daily profit buffer)
- NEVER sell below fee break-even (fee guard — 0.2% minimum)
- NEVER modify `test_signals.py` without discussion
- NEVER change a locked test scenario without discussion
- NEVER hardcode API keys
- NEVER add withdrawal permissions to Binance.US API key
- Always write files to `/Users/pramod/Documents/bot/` via device bridge
- Test all simulations before sharing code
