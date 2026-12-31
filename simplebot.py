"""
╔══════════════════════════════════════════════════════════════════════════════════╗
║          SimpleBot — Master Requirements & Decision Log                         ║
║          Last updated: 2026-09-20  |  Current version: 5.2.0                   ║
╚══════════════════════════════════════════════════════════════════════════════════╝

PURPOSE
───────
Automated spot trading bot on Binance.US.
Capital: ~$192 live (started $500, compounding from profits).
Daily target: $10 minimum. Monthly income withdrawal: $300 when available.
Everything above $300/month is compounded back into trading capital.

EXCHANGE & API SECURITY
───────────────────────
• Binance.US ONLY — Read + Spot Trading permissions ONLY. No withdrawals ever.
• Gemini supported as fallback (pass "G" as CLI argument).
• API keys are NEVER hardcoded. Loaded from keystore via stdin password prompt.
• All API calls use exchange_binance.py (or exchange_gemini.py) — no direct
  Binance SDK calls inside simplebot.py.

═══════════════════════════════════════════════════════════════════════════════════
  ★★★  GOLDEN RULES — NEVER CHANGE WITHOUT EXPLICIT DISCUSSION  ★★★
═══════════════════════════════════════════════════════════════════════════════════

  RULE 1 — NEVER SELL AT A LOSS (except crash stop-loss buffer, see below).
           Price must be strictly above buy_price before any sell logic runs.

  RULE 2 — FEE GUARD: NEVER sell if gain does not cover round-trip fees.
           Binance.US taker fee = 0.1% per side = 0.2% round-trip minimum.
           Any sell below MIN_NET_GAIN_PCT (0.2%) is a net loss even if price
           moved up. This rule was violated in v4.3.1 → caused 90/93 sells in 7
           days to exit at avg +0.026%, each a real money loss after fees.
           The fee guard block in should_sell() is the enforcement point.
           DO NOT REMOVE OR BYPASS IT.

  RULE 3 — NEVER sell below the token's sell_pct target unless a defined
           exception fires (sig_hold_exit, time_force_sell, BTC crash emergency,
           etc.). Every exception must log "⚠️ BYPASSES sell_pct" so it is
           visible in the trade logs.

  RULE 4 — NEVER touch test_signals.py (75 tests) without discussion.
           This file is the source of truth for signal engine behaviour.
           All other test files may be updated as logic evolves.

  RULE 5 — NEVER change a locked test scenario without discussing first.

  RULE 6 — NEVER hardcode API keys or passwords anywhere in any file.

  RULE 7 — NEVER add withdrawal permissions to the Binance.US API key.

  RULE 8 — NEVER change core trading logic in simplebot.py without running
           all tests first and confirming all pass.
           Run: python3 tests/run_tests.py (covers all 24 test files)

  RULE 9 — ALWAYS write updated files to /Users/pramod/Documents/bot/
           via the device bridge before telling the user the change is done.

═══════════════════════════════════════════════════════════════════════════════════

APPROVED TRADING TOKENS (as of v4.7.3)
────────────────────────────────────────
20 tokens traded + 2 analysis-only. BTC and ETH are ANALYSIS_ONLY (tracked, never traded).
Token settings (sell_pct, rsi_buy, rsi_sell, trade_usd) live in TOKEN_SETTINGS.

  HBAR   sell=2.0%  rsi_buy=40  rsi_sell=65  trade=$50   ← most reliable oscillator (3.7-4.1 swings/day)
  SOL    sell=2.5%  rsi_buy=38  rsi_sell=72  trade=$50
  ADA    sell=3.0%  rsi_buy=38  rsi_sell=70  trade=$40
  XRP    sell=2.5%  rsi_buy=38  rsi_sell=70  trade=$40
  DOGE   sell=3.0%  rsi_buy=38  rsi_sell=70  trade=$30
  LINK   sell=3.0%  rsi_buy=38  rsi_sell=70  trade=$40
  AVAX   sell=3.0%  rsi_buy=38  rsi_sell=70  trade=$40
  XLM    sell=3.0%  rsi_buy=38  rsi_sell=70  trade=$30
  THETA  sell=3.5%  rsi_buy=38  rsi_sell=68  trade=$50   ← added v4.2.33
  FET    sell=4.0%  rsi_buy=38  rsi_sell=70  trade=$50   ← added v4.2.33
  ALGO   sell=5.0%  rsi_buy=38  rsi_sell=70  trade=$50   ← added v4.2.33
  UNI    sell=4.0%  rsi_buy=38  rsi_sell=70  trade=$40   ← added v4.2.33
  NEAR   sell=4.0%  rsi_buy=38  rsi_sell=70  trade=$40   ← added v4.2.33
  ATOM   sell=4.0%  rsi_buy=38  rsi_sell=70  trade=$40   ← added v4.2.33
  RENDER sell=3.5%  rsi_buy=38  rsi_sell=70  trade=$40   ← added v4.2.33
  DOT    sell=3.0%  rsi_buy=38  rsi_sell=68  trade=$30   ← added v4.2.33
  LTC    sell=3.0%  rsi_buy=38  rsi_sell=68  trade=$30   ← added v4.2.33
  ICP    sell=3.5%  rsi_buy=38  rsi_sell=70  trade=$30   ← added v4.2.33
  PENGU  sell=2.5%  rsi_buy=38  rsi_sell=68  trade=$10   ← added v4.7.3 (penny/meme, avg 4.6% daily range)

  Coins were selected by running top100_scanner.py against Binance.US
  listings. Only coins with sufficient liquidity and Binance.US listing
  are approved. Adding a new coin requires updating TOKEN_SETTINGS,
  TOKENS dict, and QTY_DECIMALS/PRICE_DECIMALS in exchange_binance.py.

BUY LOGIC
─────────
  Strategy: dip_buy (default) | momentum | scalp — set in ACTIVE_STRATEGY.
  A buy fires when ALL of these are true (checked in should_buy + main loop):

  Inside should_buy():
    1. Not ANALYSIS_ONLY (BTC/ETH never traded)
    2. No BTC crash in progress (mkt != "crash" and btc_crashing() == False)
    3. Prices not stale (_stale_prices == False)
    4. ≥ 30 price bars available
    5. RSI not invalid (not < 5.0 or flat-50)
    6. Not in stop-loss cooldown for this symbol
    7. BTC RSI not overbought (btc_rsi ≤ 78)
    8. Not a falling knife (detect_falling_knife) — unless RSI < 20 + BTC neutral
    9. If already holding (DCA): smart DCA conditions met (_should_dca)
   10. ML model: if trusted (acc ≥ 65%) and says HOLD/SELL → buy blocked
       If semi-trusted (55–65%) and says HOLD/SELL → size halved
       If ignored (< 55%) → ML has no say, trade on signals
   11. signal engine score_buy computed — if score_buy < 50, buy is BLOCKED (v4.3.9)
       Gate fires in ML-BUY path. Logs 🚫 SIG_BLOCK with score and reason.

  In main loop (before calling should_buy):
   12. MAX_OPEN_TRADES (12) not exceeded
   13. Auth error cooldown not active (_auth_error_until)
   14. Per-symbol buy error cooldown not active (_buy_error_cooldown)
   15. USD balance sufficient for trade size
   16. Score floor (dynamic): score_token() ≥ score_floor()
       score_floor() is F&G-dependent: Extreme Fear→33, Fear→37, Neutral→45,
       Greed→52, Extreme Greed→58. NOT a fixed 45.
       DCA buys skip this floor check.

  v4.3.9 — score_buy gate ACTIVE (added 2026-08-10, discussed with user):
  score_buy < 50 now blocks the buy in the ML-BUY path.
  Logs 🚫 SIG_BLOCK with score, BTC state, and F&G value.
  This enforces the original v4.3.0 intent that was logged-only until now.

  Trade size is dynamic via rebalance_trade_sizes():
    • 90% of usd_bal distributed proportionally across tokens
    • recent_performance_multiplier() adjusts per-coin 0.5x–2.0x
      based on win rate and avg profit from trade log
    • Clamped to [min_order, 40% of usd_bal] per token

SELL LOGIC — DECISION FLOW (in order)
──────────────────────────────────────
  should_sell() evaluates these in strict order. First True returned wins.

  0. Pre-checks: ANALYSIS_ONLY tokens → False. Symbol not in positions → False.
     buy_price <= 0 → skip.

  [DECISION LOG] 🔍 SELL? token @ price | gain=X% | target=Y% | F&G=Z

  1. CRASH STOP-LOSS (only exception to the no-loss rule):
     - BTC down ≥ BTC_CRASH_PCT AND we are at a loss AND
       daily_profit > DAILY_TARGET * 1.5 AND (daily_profit - loss) ≥ DAILY_TARGET
     → Sell at a loss to protect the day's profits. Sets 30-min cooldown.

  2. PRICE GUARD: price ≤ buy_price → HOLD. No loss sell.

  3. ★ FEE GUARD (GOLDEN RULE): gain ≤ 0.2% → HOLD. Would lose after fees.

  4. TIME FORCE SELL: held ≥ hold_limit_hours() AND gain > FORCE_SELL_MIN_GAIN (0.2%)
     → Sell to free capital. Fear markets = 2h limit, Greed = 10h limit.
     ⚠️ BYPASSES sell_pct — only needs 0.2% which is the fee break-even.

  5. SIGNAL ENGINE (v4.3.0+) hold check:
     score_hold < 45 AND gain ≥ eff_target → sig_hold_exit: sell now.
     score_hold < 45 AND gain < eff_target → wait for target, do not sell early.
     score_hold ≥ 45 → defer to trailing stop (healthy market).

  6. hold_model ML (v4.3.4+): if model trained, prob < 0.40 → exit.
     Model overrides rule signals when it exists. Trailing stop still active.

  7. DAILY TARGET HIT: daily_profit ≥ DAILY_TARGET AND gain > 0 → sell to lock in.

  8. BTC CRASH EMERGENCY: btc_crashing() AND gain > 0 → exit immediately.

  9. TRAILING STOP: peak > buy * 1.01. Trail distance by peak gain:
     ≥20% peak → 0.5% trail | ≥10% → 0.75% | ≥5% → 1.0% | else → 1.5%

  10. BEAR EARLY EXIT: BTC market = "bear" or "crash" AND gain ≥ 0.5% → sell now.
      Fires after trailing stop, before rule signal. Logs: btc_bear_early_exit.
      ⚠️ BYPASSES sell_pct — locks in any gain ≥ 0.5% in a bear environment.

  11. MOMENTUM HOLD: if BTC/ETH surging 4%+, pause sell for up to 5 min to chase
      a higher target (MOMENTUM_HOLD_TARGET_PCT). If target not reached in time,
      sells at whatever gain is available. Fires between bear exit and rule signal.

  12. RULE SIGNAL (strategy sell function):
      sell_dip_buy checks sell_pct (with dynamic adjustment via sell_target()).
      Additional conditions (RSI overbought, EMA bear, MACD bear) can fire below
      sell_pct — these log "⚠️ BYPASSES sell_pct".
      If score_hold ≥ 45, rule signal is suppressed (trail override).

  13. ML VOTE: ml_vote == "SELL" AND gain > 0 → sell.
      ⚠️ BYPASSES sell_pct.

  [DECISION LOG] Every path logs 🔍 before it fires or blocks.

PROFIT TARGETS (dynamic via sell_target())
──────────────────────────────────────────
  sell_target() adjusts minimum sell % by Fear & Greed:
    F&G ≤ 24 (Extreme Fear): 1.2%  (tiny bounces, exit fast)
    F&G ≤ 35 (Fear):         1.5%  (modest bounces, don't overstay)
    F&G ≤ 59 (Neutral):      2.5%  (default target)
    F&G ≤ 79 (Greed):        3.0%  (momentum runs further)
    F&G > 79 (Extreme Greed):3.5%  (strong momentum, let it ride)

  Effective target = min(token sell_pct, sell_target())
  This is lower in fear (quicker exits) and higher in greed (ride the wave).

FEE ACCOUNTING
──────────────
  TAKER_FEE     = 0.001  (0.1% per side — Binance.US standard)
  MIN_NET_GAIN  = 0.2%   (break-even minimum)
  On every sell: gross_profit, buy_fee, sell_fee, net_profit all logged and
  saved to journal. total_fees_paid is tracked across all sessions in persist.

CRASH & EMERGENCY HANDLING
───────────────────────────
  BTC_CRASH_PCT = 5.0% drop from 20-bar high → all buys blocked.
  btc_crashing() uses a fast 3-candle confirmation to avoid false triggers.
  Bear market (not crash): buy_dip tightened 1.5x, deploy % drops to 70%.
  Crash: deploy % drops to 50%.
  Emergency mode: CHECK_INTERVAL drops from 60s → 3s.
  Crash stop-loss: only fires with large daily profit buffer (see sell flow #1).

SIGNAL ENGINE (signals.py — v4.3.0)
─────────────────────────────────────
  Fully independent module. score_buy / score_hold / score_sell → 0–100.
  Key weights: BTC signal (±20), ATR (±15), ROC (±12), Volume (±12),
               RSI divergence (±10), VWAP (±10), BB width (±8).
  score_buy hard-capped at 42 during BTC crash — never enter in a crash.
  score_hold < 45 → exit. score_hold ≥ 45 → defer to trailing stop.
  score_buy gate ACTIVE since v4.3.9: score_buy < 50 blocks the ML-BUY path.
  Logs 🚫 SIG_BLOCK. score_buy hard-capped at 42 during BTC crash (in signals.py).

HOLD MODEL (hold_model.py — v4.3.4)
─────────────────────────────────────
  ML model trained on hold_sample data. predict_hold() → probability 0–1.
  prob < 0.40 → exit. prob ≥ 0.40 → hold (trail stop is safety net).
  When model exists, rule-based sell signals do not get a vote.
  Reload bug fixed in v4.3.8: use importlib.reload() not re-import.
  signals.py is a hard dependency — imported directly (no try/except). If the
  file is missing the bot fails at startup, which is intentional. Both SIG and
  hold_model always run; there is no fallback mode.

INFRASTRUCTURE
──────────────
  Price history: duplicate prices are NOT appended (fixes RSI=100 flatline bug).
  Persist file (bot_persist.json): survives restarts. Stores capital, P&L,
    positions, price/volume history. Also tracks total_all_losses and
    total_fees_paid separately from profits.
  State file (bot_state.json): written every cycle for dashboard.
  Journal (trade_journal.jsonl): every BUY and SELL with trade_id, reason,
    score_detail, fees, net profit.
  Log file (trades.log): every decision logged with 🔍 prefix.
  Manual override: manual_override.txt — COIN=SELL;OK or COIN=BUY;OK.
    Bot rewrites ;OK → ;DONE after executing. Checked every 5 minutes.
    SELL via manual override ignores the profit/loss rule.

DASHBOARD (bot_server.py)
─────────────────────────
  Flask server on port 8080. Zero coupling to simplebot.py — reads files only.
  start_dashboard.sh: auto-detects Mint LAN IP, installs Flask if needed.
  Endpoints: /api/status, /api/trades, /api/logs, /api/events,
             /api/account, /api/trade/<trade_id>/logs
  Download: /download/all → timestamped ZIP with logs + models + reports.
  Trade drill-down: click any trade row → modal shows all log lines for
    that trade_id (buy reason, all 🔍 decision logs, sell reason).
  Account panel shows: total account value = cash + open positions value,
    all-time wins, all-time losses, net P&L, total fees paid.

TRADE IDs
─────────
  Every new position gets a UUID trade_id (12-char, e.g. "a3f1-bc29-44d").
  trade_id is stored in the position dict, carried into the sell journal entry,
  and logged at buy time and sell time. Use /api/trade/<id>/logs to retrieve
  all log lines for any trade.

KNOWN BUGS — FIXED IN v4.3.8
──────────────────────────────
  • UNI qty=0 infinite loop: buy returned qty=0, no cooldown, retried every 4s.
    Fix: 5-min per-symbol _buy_error_cooldown when qty=0 returned.
  • FET LOT_SIZE infinite loop: exchange rejected buy, no cooldown, retried.
    Fix: 30-min cooldown on LOT_SIZE/-1013/-1100/MIN_NOTIONAL/PRICE_FILTER.
  • hold_model UnboundLocalError: `import hold_model as _HM` inside run()
    made Python treat _HM as local → unbound in cycles where reload block
    didn't run. Fix: importlib.reload(_HM) — reloads in-place, no rebind.
  • sig_hold_exit bypassed sell_pct: score_hold < 45 path fired at ANY gain > 0.
    Fix: check min(sell_pct, sell_target()) before firing sig_hold_exit.
  • Fee guard missing: bot was selling at 0.02%–0.15% gains — all net losses
    after 0.2% round-trip fees. Fix: fee guard block (GOLDEN RULE #2).
  • Loss tracking missing: record_profit() only tracked wins.
    Fix: total_all_losses and total_fees_paid now tracked separately.
  • RSI=100 flatline bug (v4.2.33): stale prices → all identical → avg_loss=0
    Fix: skip appending if new price equals last stored price.

SIMULATION RESULTS (pre-fix, used to prove the bugs)
──────────────────────────────────────────────────────
  7-day simulation on real journal data:
    Sells that BYPASSED sell_pct: 90/93
    Sells that respected sell_pct: 3/93
    Average gain on bypassed sells: 0.026%  ← a loss after 0.2% fees
    Breakdown: sig_hold_exit=58, RSI overbought=24, other=8

VERSION HISTORY (decisions made in each version)
──────────────────────────────────────────────────
  v4.2.33  Added 10 new tokens (THETA, FET, ALGO, UNI, NEAR, ATOM,
           RENDER, DOT, LTC, ICP). MAX_OPEN_TRADES 8→12. Score floor.
           Fixed RSI=100 flatline. Auth error cooldown. Phantom seed fix.
           Bull reallocation (0.5x–2.0x multiplier by win rate).
  v4.2.38  sell_target() dynamic % by F&G. hold_limit_hours(). buy_timestamp.
           FORCE_SELL_MIN_GAIN=0.2%.
  v4.3.0   signals.py signal engine. score_buy gate. score_hold hold gate.
  v4.3.1   sig_hold_exit added (score_hold < 45 exits early) — BUG: bypassed
           sell_pct and fee guard entirely. Fixed in v4.3.8.
  v4.3.4   hold_model.py ML hold/exit model. Replaces rule signals when trained.
  v4.3.8   Fee guard (golden rule). Trade IDs. Cumulative loss tracking.
           Fees tracked in journal and persist. importlib reload fix.
  v4.3.9   score_buy gate ACTIVE: ML-BUY path blocked when score_buy < 50.
           Enforces original v4.3.0 intent. Logs 🚫 SIG_BLOCK with full context.
           Full 🔍 decision logging on every sell path. Dashboard upgraded:
           account total, losses, fees, trade log drill-down modal.
  v4.3.11  MIN_NET_PROFIT_USD = $0.25 dollar guard added as golden rule extension.
           All sell paths block if net dollars < $0.25. Crash stop-loss exempt.
  v4.4.0   BUY LOGIC OVERHAUL — data-driven rewrite of signal scoring + 4 hard gates.
           DATA BASIS: 14,130 labelled entry points, 15 tokens, ~41 days, 1h candles.

           HARD GATES (should_buy, checked before scoring):
             Gate 1 — RSI > 65: blocked. Data: RSI>65 = 24.7% win, -0.31% avg.
             Gate 2 — BTC 1h dump > 1.5%: blocked. Data: ~6.7% alt win rate.
             Gate 3 — score_hold pre-check < 45: blocked to prevent churn loops.
                       DOGE was re-buying every 60s, confirmed from logs.
             Gate 4 — Portfolio health: >70% positions underwater = block;
                       50-70% = warn. Prevents buying during portfolio stress.

           SIGNAL FIXES (signals.py):
             _atr_pts_buy()      NEUTRALISED → always returns 0.
                                 Data: ATR rewards volatility only, not direction.
                                 High-ATR falling knives were scored as "good entries".
             _roc_pts_buy()      FIXED — logic was inverted.
                                 Data: ROC<-3% = 40.2% win vs ROC>+3% = 25.4% win.
                                 Now rewards drops, penalises rises (mean reversion).
             _vwap_pts_buy()     NEW — buy-specific VWAP with ROC direction.
                                 Old: below VWAP = +10 always (wrong in downtrends).
                                 New: below VWAP + recovering (10-period ROC≥0) = +10;
                                      below VWAP + still falling = -8 (knife).
                                 score_hold/sell still use original _vwap_pts().
             _us_hours_pts()     FIXED — replaced binary US gate with time windows.
                                 8-11h ET = +10 (38.4% win); 15-19h ET = -10 (25.3% win);
                                 overnight 0-7h ET = +2 (acceptable).
             _rsi_value_pts()    NEW — RSI value as strongest single predictor (±20 pts).
                                 Data: RSI<20 = 54.1% win; RSI 60-70 = 24.7% win.
                                 RSI>65 is hard-blocked before score runs.
             score_buy()         NEW param ema_cross_val (bull=+8, bear=-8, None=0).
                                 EMA cross now wired in from both ML-BUY and SIGNAL_ONLY.

           ML-IGNORED FALLTHROUGH FIXED:
             Tokens with accuracy < 55% bypassed scoring (return True unconditionally).
             Now enforces score_buy() signal-only score >= score_floor().
             Detailed log on every buy/skip: gate, RSI, EMA, score, floor, BTC signal.

           NEW TESTS: test_v440.py — 27 tests across 7 classes (all pass).
  v4.4.2   Dead token removal — 6 tokens no longer live on Binance.US removed:
           INJ, STX (pair not found); AAVE, GRT, FIL, ETC (zero volume).
           Detected by test_realtime_all_tradeable_tokens health check.
           Removed from: TOKEN_SETTINGS, tokens_config.py, tokens.txt.
           25 tradeable tokens remain. No logic changes.
  v4.9.x   (see CHANGELOG.md for full v4.9.0–v4.9.23 history)
  v4.9.24  ML Daily dashboard tab. bot_server.py: /api/ml_daily endpoint
           (daily buys/skips/sells stats, per-symbol breakdown, ML vote
           distribution, buy quality outcomes, hourly activity, recent buys).
           simplebot_dashboard.html: new 📅 ML Daily nav tab with date picker,
           KPI tiles, skip-reason bars, hourly heatmap, recent buys table.
           No changes to simplebot.py trading logic.

  v5.0.0  3-model architecture fully operational — training pipeline complete.
           MAJOR: All 3 models (PriceRise, ExperienceModel, RuleModel) always
           run and vote on every buy check. Votes always logged to DB.

           ml_data.py — compute_buy_quality() new label tiers:
             great  ≤ 2h profit  → WIN (train as 1)
             good   ≤ 24h profit → WIN (train as 1)
             slow   ≤ 72h profit → LOSS (capital tied up, train as 0)
             late   > 72h profit → LOSS (BAD ENTRY — profitable but wrong
                                         timing, model must learn to avoid)
             flat / loss         → LOSS as before
             GOOD_HOLD_HOURS: 6h → 24h. SLOW_HOLD_HOURS: 72h added.

           bot_ml.py — predict() changes:
             • Accepts context: dict param (market state from should_buy)
             • context forwarded to ExperienceModel and RuleModel
             • 3model_decision_enabled flag (from model_only_config.json):
                 false (default) → PR-only final decision (old behaviour)
                 true            → full 3-model decision table:
                                     PR=BUY → BUY
                                     PR=SELL → SELL
                                     PR=HOLD + EXP=BUY + RULE=BUY → BUY
                                     else → HOLD
             • All 3 models always run regardless of flag
             • Votes always stored in _last_votes[sym]

           model_only_config.json — added: "3model_decision_enabled": false

           train_experience.py (NEW) — per-symbol sklearn training:
             Reads buy_decisions WHERE buy_quality IS NOT NULL.
             late rows → label=0 (explicitly penalised as LOSS).
             Saves {sym}_experience.pkl to models/experience/.
             No minimum row threshold.

           train_rule.py (NEW) — global market-condition model:
             Reads buy_decisions + skip_decisions.
             late rows → label=0 (penalised as LOSS).
             Saves rule_model.pkl to models/rule/.

           simulate_ml_flow.py (NEW) — end-to-end pipeline validator:
             5-stage test: labels, DB logging, training, decision table,
             PriceRise regression. Run before deploy to confirm plumbing.

           PriceRise model: UNAFFECTED by any of these changes.

  v5.2.0  6 new tokens added — TRX, BCH, HYPE, SEI, AMP, BONK.
           All verified on Binance.US with USD pairs. Conservative
           settings until scanner data collected (2-4 weeks).
           tokens.txt, tokens_config.py, TOKEN_SETTINGS updated.

  v5.1.0  Rally mode — Phase 2 complete. All buy/sell/restart gaps closed.
           simplebot.py changes:
             • Sell side: spike_trail now uses RALLY_TRAIL_PCT when position
               has rally_mode=True (was silently using SPIKE_TRAIL_PCT=1.0%
               for all — rally-sized positions now exit with correct trail).
             • Buy side: rally_mode=True, _rally_spike_activate, _rally_trail_pct
               now saved in positions[sym] dict at buy time so they persist
               across bot restarts.
             • load_persist(): restores TOKEN_SETTINGS rally overrides from
               position dict on startup — rally exits work correctly after restart.
             • Sell cleanup: TOKEN_SETTINGS rally overrides cleared after position
               close so next fresh buy uses normal sizing rules.
           tests/test_rally_detector.py (NEW) — Phase 4 tests:
             score computation, confirmation logic, price-higher filter,
             ranking, tie-break, state persistence (reset).

Usage:
  python3 simplebot.py       → Binance.US (default)
  python3 simplebot.py G     → Gemini
  python3 simplebot.py --max=192  → cap balance at $192
"""

BOT_VERSION = "5.2.0"

import sys
import time
import json
import os
import uuid as _uuid
import requests
from datetime import datetime, date
import signals as SIG   # v4.3 signal engine (score_buy / score_hold / score_sell)
import ml_data as MLD                 # v4.6.0 SQLite ML data collection
import bot_ml                         # v4.9.23 ML adapter (ensemble + bootstrap DT)
from tokens_config import TRADEABLE_SYMBOLS, TOKEN_REGISTRY  # v4.9.4 token registry (tokens.txt)

import hold_model as _HM              # ML hold/exit decision engine
from capital_manager import CapitalManager  # v4.9.14 streak-based capital allocation
import rally_detector as _RD               # v4.9.17 rally mode detector

# v4.6.0 — should_buy() populates this so the main loop can call insert_buy
# after the trade_id is known (trade_id is only created once the order fills).
_mld_buy_ctx: dict = {}

# v4.7.0 — tracks last logged hold state per open position (delta logging).
# Keys: trade_id → {"ts", "score_hold", "btc_momentum", "price", "fg_zone"}
# Cleared when the position closes.
_hold_last: dict = {}

# ══════════════════════════════════════════════════════════════
#  ARGUMENT PARSING
# ══════════════════════════════════════════════════════════════
# Usage:
#   python3 simplebot.py              → Binance.US, use persisted balance
#   python3 simplebot.py G            → Gemini, use persisted balance
#   python3 simplebot.py --max=192    → Binance.US, cap at $192
#   python3 simplebot.py G --max=150  → Gemini, cap at $150
# ══════════════════════════════════════════════════════════════
_args      = sys.argv[1:]
_exch_arg  = ""
_max_bal   = None   # None = use whatever the exchange reports (no cap override)

for _a in _args:
    if _a.upper() == "G":
        _exch_arg = "G"
    elif _a.lower().startswith("--max="):
        try:
            _max_bal = float(_a.split("=", 1)[1])
        except ValueError:
            print(f"⚠️  Invalid --max value: {_a}  — ignoring, using live balance")

if _exch_arg == "G":
    import exchange_gemini as EX
    _EXCH_NAME = "GEMINI"
    _EXCH_KEY_PREFIX = "gemini"
    _EXCH_DIR = "gemini"
else:
    import exchange_binance as EX
    _EXCH_NAME = "BINANCE.US"
    _EXCH_KEY_PREFIX = "binance"
    _EXCH_DIR = "binance"

# Anchor ALL file paths to the script's own directory
_BOT_DIR = os.path.dirname(os.path.abspath(__file__))
_DS_DIR  = os.path.join(_BOT_DIR, "datastore")   # all data — never overwrite on deploy

# Create exchange-specific subfolder
# Create datastore subdirectories
for _ds_sub in ("trades", "training", "overrides", "reports",
                "models/market", "models/hold"):
    os.makedirs(os.path.join(_DS_DIR, _ds_sub), exist_ok=True)

LOG_FILE      = os.path.join(_DS_DIR, "trades", "trades.log")
JOURNAL_FILE  = os.path.join(_DS_DIR, "trades", "trade_journal.jsonl")
PERSIST_FILE  = os.path.join(_DS_DIR, "trades", "bot_persist.json")
STATE_FILE    = os.path.join(_DS_DIR, "trades", "bot_state.json")
ML_DATA_FILE  = os.path.join(_DS_DIR, "training", "ml_training_data.jsonl")
OVERRIDE_FILE = os.path.join(_DS_DIR, "overrides", "manual_override.txt")   # manual BUY/SELL commands

# ══════════════════════════════════════════════════════════════
#  CONFIG — keys loaded from encrypted keystore
# ══════════════════════════════════════════════════════════════
import json as _json, base64 as _b64, getpass as _getpass, os as _os

KEYSTORE_FILE = os.path.join(_BOT_DIR, "trading.keystore")

def _password_to_key(password: str, salt: bytes) -> bytes:
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    from cryptography.hazmat.primitives import hashes
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=480_000,
    )
    return _b64.urlsafe_b64encode(kdf.derive(password.encode()))

def _save_keystore(data, password):
    from cryptography.fernet import Fernet
    salt      = _os.urandom(16)
    key       = _password_to_key(password, salt)
    encrypted = Fernet(key).encrypt(_json.dumps(data).encode())
    ks = {
        "salt": _b64.b64encode(salt).decode(),
        "data": _b64.b64encode(encrypted).decode(),
    }
    tmp = KEYSTORE_FILE + ".tmp"
    with open(tmp, "w") as f:
        _json.dump(ks, f)
    _os.replace(tmp, KEYSTORE_FILE)

def _load_keys():
    # Test mode: skip all keystore I/O
    if _os.environ.get("SIMPLEBOT_TEST_MODE") == "1":
        return "test_key", "test_secret"

    try:
        from cryptography.fernet import Fernet, InvalidToken
    except ImportError:
        _os.system("pip3 install cryptography --break-system-packages -q")
        from cryptography.fernet import Fernet, InvalidToken

    print(f"\n🔐 SimpleBot v{BOT_VERSION} [{_EXCH_NAME}]")

    # ── First run: no keystore yet ────────────────────────────
    if not _os.path.exists(KEYSTORE_FILE):
        print("   No keystore found — first-time setup.")
        print(f"   Enter your {_EXCH_NAME} API credentials.\n")
        api_key    = input(  f"   {_EXCH_NAME} API key    : ").strip()
        api_secret = _getpass.getpass(f"   {_EXCH_NAME} API secret : ").strip()
        if not api_key or not api_secret:
            raise ValueError("\n❌ API key/secret cannot be empty.\n")
        print()
        while True:
            pw1 = _getpass.getpass("   Set a keystore password : ")
            pw2 = _getpass.getpass("   Confirm password        : ")
            if pw1 == pw2 and pw1:
                break
            print("   ❌ Passwords don't match — try again.\n")
        data = {
            f"{_EXCH_KEY_PREFIX}_api_key":    api_key,
            f"{_EXCH_KEY_PREFIX}_api_secret": api_secret,
        }
        _save_keystore(data, pw1)
        print(f"   ✅ Keystore saved to {KEYSTORE_FILE}\n")
        return api_key, api_secret

    # ── Subsequent runs: decrypt existing keystore ────────────
    with open(KEYSTORE_FILE) as f:
        ks = _json.load(f)
    salt      = _b64.b64decode(ks["salt"])
    encrypted = _b64.b64decode(ks["data"])

    # Check for watcher-written temp password file — read and delete immediately
    _pass_file = _os.path.join(_BOT_DIR, ".bot_pass")
    if _os.path.exists(_pass_file):
        try:
            with open(_pass_file) as _pf:
                password = _pf.read().strip()
            _os.remove(_pass_file)
            print("   🔑 Password loaded from watcher (temp file deleted).")
        except Exception as _pe:
            try: _os.remove(_pass_file)
            except Exception: pass
            raise RuntimeError(f"Failed to read .bot_pass: {_pe}")
    else:
        password = _getpass.getpass("   Enter keystore password: ")
    try:
        key  = _password_to_key(password, salt)
        data = _json.loads(Fernet(key).decrypt(encrypted).decode())
    except InvalidToken:
        raise ValueError("\n❌ Wrong password. Bot will not start.\n")

    # If this exchange's keys aren't in the keystore yet, ask for them now
    key_field    = f"{_EXCH_KEY_PREFIX}_api_key"
    secret_field = f"{_EXCH_KEY_PREFIX}_api_secret"
    if key_field not in data or secret_field not in data:
        print(f"\n   ⚠️  No {_EXCH_NAME} keys found in keystore.")
        print(f"   Enter your {_EXCH_NAME} API credentials to add them.\n")
        api_key    = input(  f"   {_EXCH_NAME} API key    : ").strip()
        api_secret = _getpass.getpass(f"   {_EXCH_NAME} API secret : ").strip()
        if not api_key or not api_secret:
            raise ValueError("\n❌ API key/secret cannot be empty.\n")
        data[key_field]    = api_key
        data[secret_field] = api_secret
        _save_keystore(data, password)
        print(f"   ✅ {_EXCH_NAME} keys added to keystore.\n")
    else:
        api_key    = data[key_field]
        api_secret = data[secret_field]
        print("   ✅ Keystore unlocked.\n")

    return api_key, api_secret

_API_KEY, _API_SECRET = _load_keys()
EX.init(_API_KEY, _API_SECRET)

# ══════════════════════════════════════════════════════════════
#  TOKEN SETUP
# ══════════════════════════════════════════════════════════════
# Analysis-only coins — tracked for market context, NEVER bought or sold
ANALYSIS_ONLY = {"BTC", "ETH"}

# Approved tokens — monitored; only non-ANALYSIS_ONLY are traded.
# Priority order based on 6-month Binance.US scanner data:
#   HBAR  — 3.7-4.1 swings/day, avg 2.1% gain — most reliable oscillator
#   THETA — 4.7 swings/day, avg 3.75% gain, 38 ten-percent moves
#   ALGO  — 2.6 swings/day, avg 6.49% gain — high yield per trade
#   FET   — 3.2 swings/day, avg 5.8% gain
#   ADA, XLM, SOL, DOGE — mid tier
#   XRP   — low priority (bottom-third performer)
#   BTC, ETH — analysis only (never traded)
# v4.9.4 — auto-built from tokens.txt via tokens_config.TRADEABLE_SYMBOLS
# To add/remove a token edit tokens.txt only. BTC and ETH added here for
# analysis (market context); they are never traded (trade_usd=0).
APPROVED_TOKENS = {"BTC", "ETH"} | set(TRADEABLE_SYMBOLS)
TOKENS = {sym: EX.pair(sym) for sym in APPROVED_TOKENS}

# ── CUSTOM TOKEN CONFIG FILE ──────────────────────────────────
TOKEN_CONFIG_FILE = os.path.join(_BOT_DIR, "tokens.conf")

DEFAULT_TOKEN_SETTINGS = {
    "buy_dip": 2.0, "sell_pct": 2.5,
    "rsi_buy": 38,  "rsi_sell": 68,
    "trade_usd": 25.0,
}

def load_token_config():
    """
    Read tokens.conf and add any new tokens to TOKENS + TOKEN_SETTINGS.
    Safe to call multiple times — skips tokens already registered.
    Format:  SYMBOL=amount   e.g.  ADA=25
    """
    if not os.path.exists(TOKEN_CONFIG_FILE):
        return

    added = []
    with open(TOKEN_CONFIG_FILE) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                sym, amount = line.split("=", 1)
                sym    = sym.strip().upper()
                amount = float(amount.strip())
            except ValueError:
                log(f"  ⚠️  tokens.conf bad line: '{line}' — skipping", "WARN")
                continue

            pair = EX.pair(sym)

            # Verify the pair exists on the exchange before adding
            if sym not in TOKENS:
                try:
                    prices = EX.get_all_prices({sym: pair})
                    if not prices.get(pair):
                        log(f"  ⚠️  {sym} not found on {_EXCH_NAME} (pair: {pair}) — skipping", "WARN")
                        continue
                except Exception as e:
                    log(f"  ⚠️  Could not verify {sym} on {_EXCH_NAME}: {e} — skipping", "WARN")
                    continue

                TOKENS[sym] = pair
                price_history[sym]  = []
                volume_history[sym] = []
                added.append(sym)

            # Always update trade size (user may have changed it in the file)
            if sym not in TOKEN_SETTINGS:
                TOKEN_SETTINGS[sym] = dict(DEFAULT_TOKEN_SETTINGS)
            TOKEN_SETTINGS[sym]["trade_usd"] = amount

    if added:
        log(f"  📋 tokens.conf: added {', '.join(added)} to trading list")


def discover_wallet_tokens():
    """
    Check exchange balances for any crypto not already in TOKENS.
    If found with a valid pair, add it dynamically.
    Runs on startup and every hour.
    """
    try:
        balances = EX.get_balances()
    except Exception as e:
        log(f"  ⚠️  Wallet discovery failed: {e}", "WARN")
        return

    skip = {"USD", "GUSD", "USDC", "USDT", "BUSD"}
    added = []

    for currency, qty in balances.items():
        sym = currency.upper()
        if sym not in APPROVED_TOKENS:
            continue   # only ever trade approved tokens
        if sym in TOKENS or sym in skip or qty < 0.0001:
            continue

        pair = EX.pair(sym)
        try:
            prices = EX.get_all_prices({sym: pair})
            price  = prices.get(pair, 0)
            if not price:
                continue
        except Exception:
            continue

        TOKENS[sym] = pair
        price_history[sym]  = []
        volume_history[sym] = []
        if sym not in TOKEN_SETTINGS:
            TOKEN_SETTINGS[sym] = dict(DEFAULT_TOKEN_SETTINGS)

        positions[sym] = {
            "buy_price":    price,
            "qty":          qty,
            "time":         time.time(),
            "buy_timestamp": time.time(),
            "seeded":       True,
        }
        added.append(f"{sym}({qty:.4f}@${price:.4f})")

    if added:
        log(f"  🔍 Wallet discovery: found new tokens — {', '.join(added)}")

# ══════════════════════════════════════════════════════════════
#  STRATEGY ADAPTER
# ══════════════════════════════════════════════════════════════
ACTIVE_STRATEGY = "dip_buy"

# ── dip_buy — safe default ────────────────────────────────────
def detect_falling_knife(prices):
    """
    Returns (is_falling: bool, reason: str).
    True = token's decline is ACCELERATING — do NOT buy yet.

    Signal: 3-bar rate-of-change (RoC) must be getting more negative each
    step AND each step must deepen by at least MIN_ACCEL percentage points.

    MIN_ACCEL = 0.03 percentage-points per step:
      • constant-rate 0.4%/bar dip: step ≈ 0.005 pp → does NOT fire ✓
      • ADA/XRP accelerating drop:  step ≈ 0.04–0.15 pp → fires ✓
      • flat bottom or bounce:      roc1 ≈ 0 or positive → does NOT fire ✓

    RSI < 20 bypass + BTC neutral gate applied in should_buy() before calling this.
    """
    if len(prices) < 7:
        return False, ""

    def _roc(a, b):
        return (a - b) / b * 100 if b > 0 else 0.0

    roc1 = _roc(prices[-1], prices[-4])
    roc2 = _roc(prices[-2], prices[-5])
    roc3 = _roc(prices[-3], prices[-6])

    MIN_ACCEL = 0.03   # percentage-points per step
    if (roc1 < roc2 < roc3 < 0
            and (roc2 - roc1) >= MIN_ACCEL
            and (roc3 - roc2) >= MIN_ACCEL):
        return True, (f"RoC accelerating "
                      f"({roc3:.2f}%→{roc2:.2f}%→{roc1:.2f}%, "
                      f"step>{MIN_ACCEL}pp)")

    return False, ""


# Stop-loss cooldown tracker: sym → timestamp when cooldown expires
# Set after a crash stop-loss exit; blocks re-entry for STOPLOSS_COOLDOWN_SECS
STOPLOSS_COOLDOWN_SECS  = 1800   # 30 minutes
POST_ML_SELL_COOLDOWN_SECS = 900  # 15 minutes — blocks re-entry after ml_sell
_stoploss_cooldown  = {}         # {sym: expiry_timestamp}
# _post_ml_sell moved to bot_ml — use bot_ml.in_post_ml_cooldown() / set_post_ml_sell() / clear_post_ml_sell()
_rebuy_cooldown     = {}         # v4.9.9 Bug 3: {sym: expiry_ts} — general re-buy block after any sell
_auth_error_until   = 0.0        # halt all buys for 30 min on 401/403
_buy_error_cooldown = {}         # {sym: expiry_ts} — per-symbol cooldown after exchange rejects buy


def buy_dip_buy(sym, price, prices, rsi, high, trend, volumes):
    if not trend:
        return False, "downtrend"

    cfg        = TOKEN_SETTINGS[sym]
    dip        = ((high - price) / high * 100) if high else 0
    rsi_signal = rsi < cfg["rsi_buy"]

    # When BTC is in a moderate dip (2–5%), altcoins often dip in sympathy.
    # We still allow buys but raise the entry bar to 1.5× the normal dip threshold,
    # so we only enter on a genuine altcoin pullback, not a minor blip.
    # (btc_moderate_dip is defined later in the file; Python resolves at call time.)
    try:
        effective_buy_dip = cfg["buy_dip"] * (1.5 if btc_moderate_dip() else 1.0)
    except NameError:
        effective_buy_dip = cfg["buy_dip"]
    dip_signal = dip >= effective_buy_dip
    if not (rsi_signal or dip_signal):
        return False, ""

    _, _, histogram = compute_macd(prices)
    # Block only on deeply negative MACD (>0.3% of price below zero).
    # A 2% dip gives MACD ~-0.25% which is still tradeable.
    # A real crash gives MACD -1%+ which we skip.
    price_ref = price if price > 0 else 1
    macd_deeply_negative = histogram < -(price_ref * 0.003)
    if macd_deeply_negative:
        return False, "MACD deeply bearish"

    vol_sig = compute_volume_signal(volumes)
    if vol_sig == "low":
        return False, "low volume"

    ema_cross = compute_ema_cross(prices)
    if ema_cross == "bear":
        return False, "EMA bearish"

    stoch = compute_stoch_rsi(prices)
    if stoch > 70 and not rsi_signal:
        return False, f"StochRSI={stoch:.0f} overbought"

    _, mid, lower = compute_bollinger(prices)
    if lower and price > mid and not rsi_signal:
        return False, "above BB midline"

    fg_mult = fear_greed_buy_multiplier()
    if fg_mult == 0.0:
        return False, "Extreme Greed — sitting out"

    reason = f"RSI={rsi:.1f}" if rsi_signal else f"Dip={dip:.2f}%"
    reason += f" StochRSI={stoch:.0f} EMA={ema_cross} MACD▲ Vol={vol_sig}"
    return True, reason

def sell_dip_buy(sym, price, buy_price, rsi, prices):
    if price <= buy_price:
        return False, ""
    cfg      = TOKEN_SETTINGS[sym]
    gain_pct = (price - buy_price) / buy_price * 100

    _, _, histogram = compute_macd(prices)
    macd_bearish  = histogram < 0
    stoch         = compute_stoch_rsi(prices)
    ema_cross     = compute_ema_cross(prices)

    bull_running = (
        ema_cross == "bull"
        and rsi < cfg["rsi_sell"]
        and not macd_bearish
    )

    # Dynamic sell target — lower in fear, higher in greed
    effective_sell_pct = min(cfg["sell_pct"], sell_target())
    if gain_pct >= effective_sell_pct:
        if bull_running:
            return False, ""
        return True, f"+{gain_pct:.2f}% target(dyn={effective_sell_pct}%)"

    if rsi > cfg["rsi_sell"] and macd_bearish and stoch > 75:
        return True, f"RSI={rsi:.1f} StochRSI={stoch:.0f} MACD▼"
    if ema_cross == "bear" and gain_pct > 0.5:
        return True, f"+{gain_pct:.2f}% EMA▼"
    if gain_pct > 1.0 and macd_bearish:
        return True, f"+{gain_pct:.2f}% MACD▼"
    return False, ""

# ── momentum — catch pumps early ──────────────────────────────
def buy_momentum(sym, price, prices, rsi, high, trend, volumes):
    if not trend or len(prices) < 5:
        return False, ""
    avg5 = sum(prices[-5:]) / 5
    vol_sig = compute_volume_signal(volumes)
    _, _, histogram = compute_macd(prices)
    if rsi > 55 and rsi < 72 and price > avg5 and histogram > 0 and vol_sig == "high":
        return True, f"RSI={rsi:.1f} HighVol MACD▲"
    return False, ""

def sell_momentum(sym, price, buy_price, rsi, prices):
    if price <= buy_price:
        return False, ""
    gain_pct = (price - buy_price) / buy_price * 100
    _, _, histogram = compute_macd(prices)
    if rsi > 72 or (gain_pct >= TOKEN_SETTINGS[sym]["sell_pct"] and histogram < 0):
        return True, f"+{gain_pct:.2f}%"
    return False, ""

# ── scalp — tiny fast gains ───────────────────────────────────
def buy_scalp(sym, price, prices, rsi, high, trend, volumes):
    if not trend or len(prices) < 5:
        return False, ""
    avg5 = sum(prices[-5:]) / 5
    _, _, histogram = compute_macd(prices)
    if rsi < 42 and price < avg5 and histogram > 0:
        return True, f"RSI={rsi:.1f} MACD▲"
    return False, ""

def sell_scalp(sym, price, buy_price, rsi, prices):
    if price <= buy_price:
        return False, ""
    gain_pct = (price - buy_price) / buy_price * 100
    if gain_pct >= 0.8 or rsi > 65:
        return True, f"+{gain_pct:.2f}%"
    return False, ""

# ── strategy registry ─────────────────────────────────────────
STRATEGIES = {
    "dip_buy":  {"buy": buy_dip_buy,  "sell": sell_dip_buy,  "rsi_period": 14, "trend_lookback": 20, "btc_crash_pct": 5.0},
    "momentum": {"buy": buy_momentum, "sell": sell_momentum, "rsi_period": 14, "trend_lookback": 10, "btc_crash_pct": 4.0},
    "scalp":    {"buy": buy_scalp,    "sell": sell_scalp,    "rsi_period":  7, "trend_lookback": 10, "btc_crash_pct": 3.0},
}

_strat         = STRATEGIES[ACTIVE_STRATEGY]
RSI_PERIOD     = _strat["rsi_period"]
TREND_LOOKBACK = _strat["trend_lookback"]
BTC_CRASH_PCT  = _strat["btc_crash_pct"]

# ── OTHER SETTINGS ────────────────────────────────────────────
CHECK_INTERVAL           = 60   # 60s idle sleep — reduces CPU ~50%; data shows only 2.7% of 5% moves happen within 1 min
CHECK_INTERVAL_EMERGENCY = 3    # drop to 3s during BTC crash / spike emergency
MAX_OPEN_TRADES   = 12
MODELS_DIR        = os.path.join(_DS_DIR, "models", "market")

# ── SMART DCA SETTINGS ────────────────────────────────────────
# Instead of a hard "never buy a token you're holding" rule, the bot
# can add to a position when multiple independent signals align.
# v4.8.0: ML + DCA + dust fixes (test_v480.py, test_dca_ladder.py, test_manual_override.py)
#   1. buy_precision < 0.10 guard in load_ml_models(): any model that never predicts BUY
#      (buy_precision < 10%) is auto-downgraded to ignored regardless of accuracy.
#      Prevents HBAR-style degenerate classifiers (67% acc, 0% buy_prec) from
#      getting full veto power and permanently blocking a token's buys.
#   2. Semi-trust halved size floored at min_trade instead of skipping:
#      When ml_semi=True and halved size < min_trade, buy at min_trade instead of
#      returning False. Fixes ADA: semi-trust was halving $20→$10 < $20 min → skip.
#      ADA buy_precision=75% — when it says SELL, the signal still deserves a chance.
#   3. DCA drop_pct rounded to 2 decimal places: fixes float precision where exact
#      10% or 15% drop computed as 9.9999...% and failed the < threshold check.
#   4. Dust rescue band widened: $10.10–$12.00 notional (was $10.00–$10.90), no-loss guard
#      (price >= buy_price). Removed restrictive original-buy-value constraint ($11–$12).
#   5. tokens_config.py: single source of truth for 22-token registry. train_model.py
#      now trains all 22 tokens (was 8). backtest.py + check_bot_health.py also migrated.
# v4.7.9: RSI gate relaxed in Greed (Proposal 3 v1 — test_v479.py)
#   Fear/Neutral: RSI > 65 still blocked (24.7% win rate data stands)
#   Greed (F&G ≥ 60): gate raised to RSI > 72 — trending tokens run 65–72 without reversing
#   Per-token thresholds (XRP:75, ADA:68 etc.) deferred to v2 pending more data
# v4.7.8: per-token score floors — TOKEN_SCORE_FLOOR dict + token_score_floor(sym) (Proposal 1 — test_v478.py)
#   Tokens like ADA, XRP, LINK structurally score 38–50 in Greed and were blocked by global floor=52.
#   Per-token floors relax the bar for known-lower-scoring tokens; global floor unchanged for all others.
#   Edits: new TOKEN_SCORE_FLOOR dict + token_score_floor() after score_floor(); 2 call sites in buy logic.
# v4.7.7: sell_target_pct locked into position dict at buy time (Proposal 2 — test_v477.py, 6 tests)
#   Prevents overnight F&G regime shifts (e.g. Fear→Greed) from silently raising the
#   exit bar on existing positions. Legacy/seeded positions fall back to live sell_target().
#   Edits: main buy (line ~4851), manual buy (line ~1390), should_sell (line ~3351),
#          sig_hold_exit (line ~3576). DCA path intentionally untouched (keeps original lock).
# v4.7.6: DCA_DROP_PCT replaced by escalating DCA_LADDER (test_dca_ladder.py, 51 tests, 9 sections)
#   DCA#1 → -3%  |  DCA#2 → -6%  |  DCA#3 → -10%  |  DCA#4 → -15%  |  DCA#5+ → BLOCKED
DCA_LADDER        = [3.0, 6.0, 10.0, 15.0]   # per-DCA drop thresholds (%)
MAX_DCA           = len(DCA_LADDER)            # = 4; DCA#5+ always blocked
DCA_SCORE_MIN     = 55    # RSI must be genuinely oversold (RSI<30 → score=55+)
DCA_MAX_TOKEN_PCT = 35.0  # single token value can't exceed 35% of total wallet
# v4.9.2: per-symbol DCA stabilization check (replaces portfolio-wide underwater gate)
DCA_STABILIZE_WINDOW = 90    # candles per half-window (~90 min each, 3h total lookback)
DCA_STABILIZE_PCT    = 0.005 # 0.5% — max allowed avg drop between windows to be "stable"

# ══════════════════════════════════════════════════════════════
#  RISK MODE  (v4.9.0)
#  Manual override: write LOW / MEDIUM / HIGH to risk_mode.txt
#  Bot reads it every cycle — no restart needed.
#  MEDIUM is the default (missing file, blank, or invalid value).
#
#  Parameter matrix:
#    score_floor_base   LOW=60   MED=52   HIGH=45
#    underwater_block%  LOW=50   MED=70   HIGH=80
#    max_dca            LOW=2    MED=4    HIGH=4
#    dca_ladder         LOW=[5,10] MED=[3,6,10,15] HIGH=[3,6,10,15]
#    dca_max_token_pct  LOW=25   MED=35   HIGH=40
#    trade_usd_cap      LOW=12   MED=20   HIGH=25
#    min_sell_pct       LOW=2.5  MED=1.88 HIGH=1.5
#    time_penalty       LOW=10   MED=8    HIGH=5
#    post_ml_cooldown   LOW=1800 MED=900  HIGH=600
#    force_sell_roi     LOW=0.002 MED=0.01 HIGH=0.02  (v4.9.9 Bug 1)
#    rebuy_cooldown_secs LOW=10800 MED=7200 HIGH=3600  (v4.9.9 Bug 3)
#
#  Golden rules (never change): TAKER_FEE, MIN_NET_GAIN_PCT,
#    MIN_NET_PROFIT_USD, STOPLOSS_COOLDOWN_SECS, DCA_SCORE_MIN,
#    BTC_CRASH_PCT, never-sell-at-loss.
# ══════════════════════════════════════════════════════════════

_RISK_MODE_FILE      = os.path.join(os.path.dirname(os.path.abspath(__file__)), "risk_mode.txt")
_MODEL_ONLY_FILE     = os.path.join(os.path.dirname(os.path.abspath(__file__)), "model_only_config.json")  # v4.9.18

_RISK_PARAMS = {
    "LOW": {
        "score_floor_base":   60,
        "underwater_pct":     50,
        "max_dca":            2,
        "dca_ladder":         [5.0, 10.0],
        "dca_max_token_pct":  25.0,
        "trade_usd_cap":      40.0,    # v4.9.13: raised from 12 — lets rebalancer output flow through
        "min_sell_pct":       2.5,
        "time_penalty":       10,
        "post_ml_cooldown":   1800,
        "force_sell_roi":     0.002,   # v4.9.9 Bug 1: 0.2% unchanged for LOW
        "rebuy_cooldown_secs": 10800,  # v4.9.9 Bug 3: 3h re-buy block after sell
        "stabilize_pct":      0.003,   # v4.9.11: 0.3% max drop to be "stabilized" (stricter for LOW)
        "bounce_top_pct":     0.025,   # v4.9.11: 2.5% max recovery before "missed bottom"
        "dist_high_block_pct": 0.07,  # v4.9.16: block buy if within 7% of 9-day high
    },
    "MEDIUM": {
        "score_floor_base":   52,
        "underwater_pct":     70,
        "max_dca":            4,
        "dca_ladder":         [3.0, 6.0, 10.0, 15.0],
        "dca_max_token_pct":  35.0,
        "trade_usd_cap":      75.0,    # v4.9.13: raised from 20 — lets rebalancer output flow through
        "min_sell_pct":       1.88,
        "time_penalty":       8,
        "post_ml_cooldown":   900,
        "force_sell_roi":     0.01,    # v4.9.9 Bug 1: 1% of trade_usd for MEDIUM
        "rebuy_cooldown_secs": 7200,   # v4.9.9 Bug 3: 2h re-buy block after sell
        "stabilize_pct":      0.005,   # v4.9.11: 0.5% — matches legacy DCA_STABILIZE_PCT
        "bounce_top_pct":     0.035,   # v4.9.11: 3.5% — derived from Sep 1-4 bad buy analysis
        "dist_high_block_pct": 0.05,  # v4.9.16: block buy if within 5% of 9-day high
    },
    "HIGH": {
        "score_floor_base":   45,
        "underwater_pct":     80,
        "max_dca":            4,
        "dca_ladder":         [3.0, 6.0, 10.0, 15.0],
        "dca_max_token_pct":  40.0,
        "trade_usd_cap":      100.0,   # v4.9.13: raised from 25 — lets rebalancer output flow through
        "min_sell_pct":       1.5,
        "time_penalty":       5,
        "post_ml_cooldown":   600,
        "force_sell_roi":     0.02,    # v4.9.9 Bug 1: 2% of trade_usd for HIGH
        "rebuy_cooldown_secs": 3600,   # v4.9.9 Bug 3: 1h re-buy block after sell
        "stabilize_pct":      0.007,   # v4.9.11: 0.7% — looser for HIGH (more aggressive)
        "bounce_top_pct":     0.050,   # v4.9.11: 5.0% — allows chasing more of a move in HIGH
        "dist_high_block_pct": 0.03,  # v4.9.16: block buy if within 3% of 9-day high
    },
}

def read_risk_mode(path=None):
    """Read risk_mode.txt and return LOW / MEDIUM / HIGH. Defaults to MEDIUM."""
    _path = path or _RISK_MODE_FILE
    try:
        with open(_path) as f:
            val = f.read().strip().upper()
        return val if val in _RISK_PARAMS else "MEDIUM"
    except Exception:
        return "MEDIUM"

def _rp(key):
    """Return the current risk mode's value for a parameter key."""
    return _RISK_PARAMS[read_risk_mode()][key]

# ── Active risk params — loaded once per bot cycle ─────────────────────────
# Call refresh_active_rp() at the top of each cycle. All bot logic reads from
# _active_rp instead of calling read_risk_mode() repeatedly.
# File is re-read at most every 3 minutes to catch dashboard changes.
_active_rp         = _RISK_PARAMS["MEDIUM"]   # safe default before first cycle
_active_rp_mode    = "MEDIUM"
_active_rp_refresh = 0.0                       # epoch seconds of last file read

def refresh_active_rp():
    """Read risk_mode.txt at most every 3 minutes; return current mode string."""
    global _active_rp, _active_rp_mode, _active_rp_refresh
    now = time.time()
    if now - _active_rp_refresh >= 180:        # 3 minutes
        mode = read_risk_mode()
        _active_rp         = _RISK_PARAMS[mode]
        _active_rp_mode    = mode
        _active_rp_refresh = now
    return _active_rp_mode

# v4.9.18: Model Only Mode — ML ensemble is sole decision-maker (buy + sell)
# Config stored in model_only_config.json: {"enabled": false, "min_accuracy": 40}
# min_accuracy is integer percentage (e.g. 40 = 40%), configurable from dashboard.
_model_only_cache = {"enabled": False, "min_accuracy": 40, "ts": 0.0}

def read_model_only_config() -> dict:
    """
    Read model_only_config.json. Cached 60s.
    Returns {"enabled": bool, "min_accuracy": float (0-1 scale)}
    """
    now = time.time()
    if now - _model_only_cache["ts"] < 60:
        return {"enabled": _model_only_cache["enabled"],
                "min_accuracy": _model_only_cache["min_accuracy"] / 100.0}
    try:
        import json as _json
        with open(_MODEL_ONLY_FILE) as _f:
            cfg = _json.load(_f)
        enabled     = bool(cfg.get("enabled", False))
        min_acc_pct = float(cfg.get("min_accuracy", 40))
    except FileNotFoundError:
        enabled, min_acc_pct = False, 40.0
    except Exception:
        enabled, min_acc_pct = False, 40.0
    _model_only_cache["enabled"]      = enabled
    _model_only_cache["min_accuracy"] = min_acc_pct
    _model_only_cache["ts"]           = now
    return {"enabled": enabled, "min_accuracy": min_acc_pct / 100.0}

def read_model_only_mode() -> bool:
    """Convenience — return just the enabled flag."""
    return read_model_only_config()["enabled"]

def risk_score_floor_base(mode=None):
    return _RISK_PARAMS[mode or read_risk_mode()]["score_floor_base"]

def risk_underwater_pct(mode=None):
    return _RISK_PARAMS[mode or read_risk_mode()]["underwater_pct"]

def risk_max_dca(mode=None):
    return _RISK_PARAMS[mode or read_risk_mode()]["max_dca"]

def risk_dca_ladder(mode=None):
    return _RISK_PARAMS[mode or read_risk_mode()]["dca_ladder"]

def risk_dca_max_token_pct(mode=None):
    return _RISK_PARAMS[mode or read_risk_mode()]["dca_max_token_pct"]

def risk_trade_usd_cap(mode=None):
    return _RISK_PARAMS[mode or read_risk_mode()]["trade_usd_cap"]

def risk_min_sell_pct(mode=None):
    return _RISK_PARAMS[mode or read_risk_mode()]["min_sell_pct"]

def risk_time_penalty(mode=None):
    return _RISK_PARAMS[mode or read_risk_mode()]["time_penalty"]

def risk_post_ml_cooldown(mode=None):
    return _RISK_PARAMS[mode or read_risk_mode()]["post_ml_cooldown"]

# ══════════════════════════════════════════════════════════════
#  ML MODEL LOADER
# ══════════════════════════════════════════════════════════════
# _ml_models, _bootstrap_models, _last_ensemble_votes moved to bot_ml (v4.9.23)
# Use: bot_ml.get_accuracy(sym), bot_ml.get_ensemble_votes(sym)

def load_ml_models():
    """Delegate to bot_ml adapter (v4.9.23)."""
    bot_ml.load_models()

def refresh_1h_candles():
    """Delegate to bot_ml adapter (v4.9.23)."""
    bot_ml.refresh_candles()


def ml_predict(sym, prices, volumes):
    """Delegate to bot_ml adapter (v4.9.23)."""
    return bot_ml.predict(sym, prices, volumes)

# Per-token overrides — tuned from 6-month Binance.US scanner (1h candles)
TOKEN_SETTINGS = {
    # Analysis-only (market context — NEVER traded, trade_usd=0)
    "BTC":    {"buy_dip": 1.0, "sell_pct": 1.5, "rsi_buy": 40, "rsi_sell": 65, "trade_usd":  0.0},
    "ETH":    {"buy_dip": 1.2, "sell_pct": 2.0, "rsi_buy": 38, "rsi_sell": 67, "trade_usd":  0.0},

    # Tier 1 — top oscillators (3-month scanner, avg gain >4%)
    "HBAR":   {"buy_dip": 1.5, "sell_pct": 2.0, "rsi_buy": 40, "rsi_sell": 65, "trade_usd": 50.0},
    "THETA":  {"buy_dip": 2.5, "sell_pct": 3.5, "rsi_buy": 38, "rsi_sell": 68, "trade_usd": 50.0},
    "FET":    {"buy_dip": 2.0, "sell_pct": 4.0, "rsi_buy": 38, "rsi_sell": 70, "trade_usd": 50.0},
    "UNI":    {"buy_dip": 2.5, "sell_pct": 4.0, "rsi_buy": 38, "rsi_sell": 70, "trade_usd": 40.0},
    "NEAR":   {"buy_dip": 2.0, "sell_pct": 4.0, "rsi_buy": 38, "rsi_sell": 70, "trade_usd": 40.0},
    "ATOM":   {"buy_dip": 2.5, "sell_pct": 4.0, "rsi_buy": 38, "rsi_sell": 70, "trade_usd": 40.0},
    "RENDER": {"buy_dip": 2.0, "sell_pct": 3.5, "rsi_buy": 38, "rsi_sell": 70, "trade_usd": 40.0},
    "ALGO":   {"buy_dip": 2.0, "sell_pct": 5.0, "rsi_buy": 38, "rsi_sell": 70, "trade_usd": 50.0},

    # Tier 2 — mid priority
    "ADA":    {"buy_dip": 2.5, "sell_pct": 3.0, "rsi_buy": 36, "rsi_sell": 68, "trade_usd": 35.0},
    "XLM":    {"buy_dip": 2.5, "sell_pct": 3.0, "rsi_buy": 36, "rsi_sell": 68, "trade_usd": 35.0},
    "SOL":    {"buy_dip": 1.5, "sell_pct": 2.5, "rsi_buy": 38, "rsi_sell": 68, "trade_usd": 35.0},
    "DOGE":   {"buy_dip": 2.0, "sell_pct": 2.0, "rsi_buy": 35, "rsi_sell": 68, "trade_usd": 30.0},

    # Added v4.5.1
    "AVAX":   {"buy_dip": 2.0, "sell_pct": 3.5, "rsi_buy": 38, "rsi_sell": 70, "trade_usd": 35.0},
    "LINK":   {"buy_dip": 2.0, "sell_pct": 3.0, "rsi_buy": 38, "rsi_sell": 68, "trade_usd": 35.0},
    "SUI":    {"buy_dip": 2.5, "sell_pct": 4.0, "rsi_buy": 38, "rsi_sell": 70, "trade_usd": 30.0},

    # Tier 3 — lower priority
    "DOT":    {"buy_dip": 2.0, "sell_pct": 3.0, "rsi_buy": 38, "rsi_sell": 68, "trade_usd": 30.0},
    "LTC":    {"buy_dip": 1.5, "sell_pct": 3.0, "rsi_buy": 38, "rsi_sell": 68, "trade_usd": 30.0},
    "ICP":    {"buy_dip": 2.0, "sell_pct": 3.5, "rsi_buy": 38, "rsi_sell": 70, "trade_usd": 30.0},
    "XRP":    {"buy_dip": 1.5, "sell_pct": 2.0, "rsi_buy": 38, "rsi_sell": 68, "trade_usd": 20.0},

    # Penny/meme — added v4.7.3
    # PENGU avg daily range 4.6% over 30 days, stable price ~$0.006
    # Small position — dynamic dollar_guard floor = $0.12 at $10 trade
    "PENGU":  {"buy_dip": 3.0, "sell_pct": 8.0, "rsi_buy": 38, "rsi_sell": 80, "trade_usd": 10.0},  # v4.8.5: wider targets for penny token

    # ── New Tier 1 — added v4.9.4 (verified Binance.US) ───────────────────────
    "APT":    {"buy_dip": 2.0, "sell_pct": 3.5, "rsi_buy": 38, "rsi_sell": 70, "trade_usd": 40.0},
    # INJ removed v4.4.2 — pair not found on Binance.US (realtime health check)
    # STX removed v4.4.2 — pair not found on Binance.US (realtime health check)

    # ── Tier 2 extended — added v4.9.4 (verified Binance.US) ─────────────────
    "FTM":    {"buy_dip": 2.5, "sell_pct": 4.0, "rsi_buy": 38, "rsi_sell": 70, "trade_usd": 30.0},
    # AAVE removed v4.4.2 — zero volume on Binance.US (realtime health check)
    "LDO":    {"buy_dip": 2.5, "sell_pct": 4.0, "rsi_buy": 38, "rsi_sell": 70, "trade_usd": 30.0},
    # GRT removed v4.4.2 — zero volume on Binance.US (realtime health check)
    # FIL removed v4.4.2 — zero volume on Binance.US (realtime health check)
    # ETC removed v4.4.2 — zero volume on Binance.US (realtime health check)
    "FLOW":   {"buy_dip": 2.5, "sell_pct": 4.0, "rsi_buy": 38, "rsi_sell": 70, "trade_usd": 25.0},
    "KAVA":   {"buy_dip": 2.5, "sell_pct": 4.0, "rsi_buy": 38, "rsi_sell": 70, "trade_usd": 25.0},
    # XTZ removed v4.9.7 — not available on Binance.US

    # ── New tokens added v5.2.0 ───────────────────────────────────────────────
    # Tier 2 new (top-25 market cap, conservative settings until scanner data)
    "TRX":    {"buy_dip": 1.5, "sell_pct": 2.5, "rsi_buy": 38, "rsi_sell": 68, "trade_usd": 25.0},  # Tron — stable, like XRP
    "BCH":    {"buy_dip": 2.0, "sell_pct": 3.0, "rsi_buy": 38, "rsi_sell": 68, "trade_usd": 30.0},  # Bitcoin Cash — like LTC
    "HYPE":   {"buy_dip": 2.0, "sell_pct": 3.5, "rsi_buy": 38, "rsi_sell": 70, "trade_usd": 30.0},  # Hyperliquid — active top-10
    "SEI":    {"buy_dip": 2.5, "sell_pct": 4.0, "rsi_buy": 38, "rsi_sell": 70, "trade_usd": 25.0},  # Sei — L1 like NEAR/APT
    # Tier 3 extended
    "AMP":    {"buy_dip": 3.0, "sell_pct": 5.0, "rsi_buy": 38, "rsi_sell": 75, "trade_usd": 20.0},  # Amp — small cap, wider targets
    # Meme
    "BONK":   {"buy_dip": 3.0, "sell_pct": 8.0, "rsi_buy": 38, "rsi_sell": 80, "trade_usd": 10.0},  # Bonk — like PENGU
}

# Money rules
STARTING_CAPITAL = 192.0
MONTHLY_INCOME   = 300.0
DAILY_TARGET     = 10.0

# v4.9.14 — Capital Manager: streak-based compounding, rank-driven allocation
_CM = CapitalManager(
    journal_file=JOURNAL_FILE,
    state_file=os.path.join(_DS_DIR, "capital_state.json"),
    trade_usd_config=20.0,
    daily_target=DAILY_TARGET,
)

# ── Momentum hold settings ─────────────────────────────────────────────────
# When BTC or ETH surges 4%+ we delay a pending sell by up to 5 minutes,
# hoping the altcoin follows the pump and hits a better 3.5% profit target.
MOMENTUM_HOLD_SURGE_PCT    = 4.0   # BTC or ETH must rise this much (over 20 bars)
MOMENTUM_HOLD_MINUTES      = 5     # how long to wait for the better exit
MOMENTUM_HOLD_TARGET_PCT   = 3.5   # the better profit target we're chasing

def journal(entry: dict):
    """Append a trade event to the permanent journal."""
    entry["ts"] = datetime.now().isoformat()
    with open(JOURNAL_FILE, "a") as f:
        f.write(json.dumps(entry) + "\n")

# ══════════════════════════════════════════════════════════════
#  TOKEN SCORING
# ══════════════════════════════════════════════════════════════
_win_rates:    dict = {}
_trade_counts: dict = {}   # total completed trades per token (wins + losses)
_swing_counts: dict = {}   # accumulated quality reversals per token (never resets)

def _load_win_rates():
    """
    Read trade_journal.jsonl and compute:
      _win_rates    — win-rate per token (0.0–1.0)
      _trade_counts — total completed trades per token (used for allocation weighting)
    """
    global _win_rates, _trade_counts
    if not os.path.exists(JOURNAL_FILE):
        return
    wins  = {}
    total = {}
    try:
        with open(JOURNAL_FILE) as f:
            for line in f:
                try:
                    t = json.loads(line)
                except Exception:
                    continue
                if t.get("type") != "SELL":
                    continue
                sym = t.get("sym", "")
                if not sym:
                    continue
                total[sym] = total.get(sym, 0) + 1
                if t.get("profit", 0) > 0:
                    wins[sym] = wins.get(sym, 0) + 1
        _win_rates    = {s: wins.get(s, 0) / total[s] for s in total}
        _trade_counts = dict(total)
        if _win_rates:
            ranked = sorted(_win_rates.items(), key=lambda x: -x[1])
            log("  📊 Win rates: " + "  ".join(
                f"{s}={v*100:.0f}%({_trade_counts.get(s,0)}tx)" for s, v in ranked))
    except Exception as e:
        log(f"  ⚠️  Win-rate load error: {e}", "WARN")

def check_manual_overrides():
    """
    Manual override system — checked every 5 minutes.

    File: manual_override.txt in the bot directory.
    Format (one command per line):
        THETA=BUY;OK      → buy THETA immediately using normal trade size
        THETA=SELL;OK     → sell ALL THETA held, regardless of profit/loss
        THETA=SELL;DONE   → already processed (bot writes this back)
        THETA=BUY;DONE    → already processed

    Rules:
        - Only lines ending in ;OK are acted on
        - After execution, the bot rewrites the line as ;DONE
        - SELL: sells full live balance via market order (bypasses profit rule)
        - BUY: uses trade_size(sym) at current price (bypasses all signal gates)
        - Works for any coin including ANALYSIS_ONLY (BTC/ETH)
        - If the coin isn't on the exchange (no price), marks ERROR
    """
    if not os.path.exists(OVERRIDE_FILE):
        return
    try:
        with open(OVERRIDE_FILE, "r") as f:
            lines = f.readlines()

        updated = False
        new_lines = []
        for raw in lines:
            line = raw.strip()
            if not line or line.startswith("#"):
                new_lines.append(raw)
                continue

            # Only process ;OK lines
            if ";OK" not in line.upper():
                new_lines.append(raw)
                continue

            try:
                sym_part, action_part = line.split("=", 1)
                sym    = sym_part.strip().upper()
                action = action_part.split(";")[0].strip().upper()
            except ValueError:
                log(f"  ⚠️  Override: bad format: {line!r}", "WARN")
                new_lines.append(raw.rstrip() + "  # BAD FORMAT\n")
                updated = True
                continue

            pair = EX.pair(sym)
            price = get_price(pair)

            if not price:
                log(f"  ⚠️  Override: no price for {sym} — marking ERROR", "WARN")
                new_lines.append(f"{sym}={action};ERROR (no price)\n")
                updated = True
                continue

            # ── SELL ─────────────────────────────────────────────
            if action == "SELL":
                try:
                    live_bal = EX.get_balances()
                    qty = live_bal.get(sym, 0.0)
                    fmt_qty = EX.fmt_qty(pair, qty)
                    if fmt_qty <= 0:
                        log(f"  ⚠️  Override SELL {sym}: no balance to sell ({qty:.6f})", "WARN")
                        new_lines.append(f"{sym}=SELL;ERROR (no balance)\n")
                        updated = True
                        continue
                    result  = EX.place_sell(pair, fmt_qty, price, market=True)
                    proceeds = fmt_qty * price
                    # Update internal position tracking
                    buy_price = positions.get(sym, {}).get("buy_price", price)
                    profit    = (price - buy_price) * fmt_qty
                    log(f"  🎯 MANUAL SELL {sym}: {fmt_qty} @ ${price:.4f} = ${proceeds:.2f} "
                        f"({'+'if profit>=0 else ''}{profit:.2f})", "WARN")
                    notify(f"🎯 Manual SELL {sym}",
                           f"Sold {fmt_qty} {sym} @ ${price:.4f} = ${proceeds:.2f} profit={profit:+.2f}")
                    journal({"type": "MANUAL_SELL", "sym": sym, "price": price,
                             "qty": fmt_qty, "proceeds": round(proceeds, 2),
                             "profit": round(profit, 4)})
                    if sym in positions:
                        record_profit(profit)
                        del positions[sym]
                    new_lines.append(f"{sym}=SELL;DONE\n")
                    updated = True
                except Exception as e:
                    log(f"  ❌ Override SELL {sym} failed: {e}", "ERROR")
                    new_lines.append(f"{sym}=SELL;ERROR ({e})\n")
                    updated = True

            # ── BUY ──────────────────────────────────────────────
            elif action == "BUY":
                try:
                    size = trade_size(sym) if sym not in ANALYSIS_ONLY else 50.0
                    if usd_bal < size:
                        size = usd_bal * 0.90   # use 90% of what's left
                    if size < EX.min_order_usd(pair):
                        log(f"  ⚠️  Override BUY {sym}: insufficient balance (${usd_bal:.2f})", "WARN")
                        new_lines.append(f"{sym}=BUY;ERROR (insufficient balance)\n")
                        updated = True
                        continue
                    order = EX.place_buy(pair, size, price)
                    qty   = float(order.get("qty", size / price))
                    if sym in positions:
                        old_qty  = positions[sym]["qty"]
                        old_cost = positions[sym]["buy_price"] * old_qty
                        new_qty  = old_qty + qty
                        new_avg  = (old_cost + size) / new_qty if new_qty > 0 else price
                        positions[sym]["buy_price"] = new_avg
                        positions[sym]["qty"]       = new_qty
                    else:
                        positions[sym] = {
                            "buy_price":       price,
                            "peak_price":      price,
                            "qty":             qty,
                            "time":            time.time(),
                            "buy_timestamp":   time.time(),
                            "dca_count":       0,
                            "seeded":          False,
                            # v4.7.7: lock sell target at buy time
                            "sell_target_pct": sell_target(),
                        }
                    log(f"  🎯 MANUAL BUY {sym}: {qty:.4f} @ ${price:.4f} (${size:.2f})", "WARN")
                    notify(f"🎯 Manual BUY {sym}",
                           f"Bought {qty:.4f} {sym} @ ${price:.4f} (${size:.2f})")
                    journal({"type": "MANUAL_BUY", "sym": sym, "price": price,
                             "qty": qty, "spent": round(size, 2)})
                    new_lines.append(f"{sym}=BUY;DONE\n")
                    updated = True
                except Exception as e:
                    log(f"  ❌ Override BUY {sym} failed: {e}", "ERROR")
                    new_lines.append(f"{sym}=BUY;ERROR ({e})\n")
                    updated = True
            else:
                log(f"  ⚠️  Override: unknown action {action!r} for {sym}", "WARN")
                new_lines.append(raw.rstrip() + "  # UNKNOWN ACTION\n")
                updated = True

        if updated:
            with open(OVERRIDE_FILE, "w") as f:
                f.writelines(new_lines)

    except Exception as e:
        log(f"  ⚠️  Override file error: {e}", "WARN")


def check_dust_positions():
    """
    Dust rescue — sells small positions that are above the exchange minimum
    and at or above breakeven. Widens the rescue band vs the original
    $10.00–$10.90 ceiling so recovered positions don't sit stranded.

    ONLY triggers when ALL of these are true:
      1. Current notional is between $10.10 and $12.00
         ($10.10 = safely above the $10 exchange floor; $12 = hand off to main logic)
      2. Price >= buy_price (no loss — never sell at a loss)

    Everything else is left alone:
      - Notional < $10.10: below or at exchange minimum — can't be sold
      - Notional > $12.00: normal-sized position — main sell logic handles it
      - Price < buy_price: at a loss — never sell at a loss (loss prevention rule)
    """
    DUST_NOW_MIN  = 10.1   # must be above $10 exchange floor to be sellable
    DUST_NOW_MAX  = 12.0   # above this, main sell logic handles it
    try:
        for sym in list(positions.keys()):
            pos   = positions[sym]
            pair  = TOKENS.get(sym) or EX.pair(sym)
            price = get_price(pair)
            if not price:
                continue
            qty      = pos.get("qty", 0.0)
            notional = qty * price
            buy_p    = pos.get("buy_price", price)
            # ── Condition 1: current notional in rescue band ───────────────────
            if not (DUST_NOW_MIN <= notional <= DUST_NOW_MAX):
                continue
            # ── Condition 2: no loss (loss prevention rule) ────────────────────
            if price < buy_p:
                continue
            fmt_qty = EX.fmt_qty(pair, qty)
            if fmt_qty <= 0:
                continue
            gain_pct = (price - buy_p) / buy_p * 100 if buy_p > 0 else 0
            log(f"  🚨 Dust rescue: {sym} notional=${notional:.2f} gain={gain_pct:+.1f}% — rescuing", "WARN")
            try:
                EX.place_sell(pair, fmt_qty, price, market=True)
                profit = (price - pos["buy_price"]) * fmt_qty
                journal({"type": "DUST_SELL", "sym": sym, "price": price,
                         "qty": fmt_qty, "profit": round(profit, 4)})
                record_profit(profit)
                del positions[sym]
            except Exception as e:
                log(f"  ⚠️  Dust sell {sym} failed: {e}", "WARN")
                # ── Auto-correct stale position (-2010 / insufficient balance) ──
                if "insufficient balance" in str(e).lower() or "-2010" in str(e):
                    try:
                        real_bal = EX.get_balances()
                        real_qty = real_bal.get(sym, 0.0)
                        step_qty = EX.fmt_qty(pair, real_qty)
                        if step_qty <= 0:
                            log(f"  🗑  {sym}: no balance on exchange — removing stale position & saving", "WARN")
                            del positions[sym]
                            save_persist()
                        else:
                            old_qty = positions[sym]["qty"]
                            positions[sym]["qty"] = real_qty
                            log(f"  🔧 {sym}: corrected qty {old_qty:.6f} → {real_qty:.6f} (from exchange) & saving", "WARN")
                            save_persist()
                    except Exception as e2:
                        log(f"  ⚠️  Could not verify {sym} balance: {e2}", "WARN")
    except Exception as e:
        log(f"  ⚠️  Dust check error: {e}", "WARN")


def score_token(sym, price):
    """Score a token 0–100. Higher = better buy opportunity right now."""
    prices  = price_history[sym]
    volumes = volume_history[sym]
    if len(prices) < 15:
        return 0.0, "warming up"

    rsi      = compute_rsi(prices)
    high     = recent_high(prices)
    _, _, hist = compute_macd(prices)
    ema      = compute_ema_cross(prices)
    vol      = compute_volume_signal(volumes)
    cfg      = TOKEN_SETTINGS.get(sym, {})
    rsi_buy  = cfg.get("rsi_buy", 38)

    if rsi < rsi_buy:
        rsi_score = min(30.0, (rsi_buy - rsi) * 2.0)
    elif 55 <= rsi <= 72:
        rsi_score = 15.0
    else:
        rsi_score = max(0.0, 10.0 - abs(rsi - rsi_buy) * 0.5)

    if hist > 0:
        ref = price if price > 0 else 1
        macd_score = min(20.0, (hist / ref) * 10000)
    else:
        macd_score = 0.0

    ema_score = {"bull": 15.0, "neutral": 5.0, "bear": 0.0}.get(ema, 0.0)
    vol_score = {"high": 15.0, "normal": 8.0, "low": 0.0}.get(vol, 0.0)

    wr = _win_rates.get(sym)
    if wr is None:
        wr_score = 10.0
    else:
        wr_score = wr * 20.0

    total = rsi_score + macd_score + ema_score + vol_score + wr_score
    detail = (f"RSI={rsi:.1f}({rsi_score:.0f}) MACD({macd_score:.0f}) "
              f"EMA={ema}({ema_score:.0f}) Vol={vol}({vol_score:.0f}) "
              f"WR={wr*100:.0f}%({wr_score:.0f})" if wr is not None else
              f"RSI={rsi:.1f}({rsi_score:.0f}) MACD({macd_score:.0f}) "
              f"EMA={ema}({ema_score:.0f}) Vol={vol}({vol_score:.0f}) WR=n/a({wr_score:.0f})")
    return round(total, 1), detail

def save_persist():
    """Save everything to disk so no effort is lost on restart."""
    data = {
        "trading_capital":  trading_capital,
        "daily_profit":     daily_profit,
        "monthly_profit":   monthly_profit,
        "total_all_profit": total_all_profit,
        "total_all_losses": total_all_losses,
        "total_fees_paid":  total_fees_paid,
        "total_income":     total_income,
        "total_compounded": total_compounded,
        "today":            today.isoformat(),
        "current_month":    current_month,
        "positions":        positions,
        "price_history":    {sym: list(v) for sym, v in price_history.items()},
        "volume_history":   {sym: list(v) for sym, v in volume_history.items()},
        "btc_history":      list(btc_history),
        "eth_history":      list(eth_history),
        "saved_at":         datetime.now().isoformat(),
    }
    tmp = PERSIST_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, PERSIST_FILE)

def load_persist():
    """Load capital, P&L, and open positions from disk on startup."""
    global trading_capital, daily_profit, monthly_profit
    global total_all_profit, total_all_losses, total_fees_paid
    global total_income, total_compounded
    global today, current_month

    if not os.path.exists(PERSIST_FILE):
        log("  ℹ️  No persist file — starting fresh (first run)")
        return

    try:
        with open(PERSIST_FILE) as f:
            data = json.load(f)

        trading_capital  = data.get("trading_capital",  STARTING_CAPITAL)
        total_all_profit = data.get("total_all_profit", 0.0)
        total_all_losses = data.get("total_all_losses", 0.0)
        total_fees_paid  = data.get("total_fees_paid",  0.0)
        total_income     = data.get("total_income",     0.0)
        total_compounded = data.get("total_compounded", 0.0)
        current_month    = data.get("current_month",    datetime.now().month)

        saved_today = data.get("today", "")
        if saved_today == date.today().isoformat():
            daily_profit   = data.get("daily_profit",   0.0)
            monthly_profit = data.get("monthly_profit", 0.0)
            log(f"  ✅ Restored — capital:${trading_capital:.2f}  "
                f"today:${daily_profit:.2f}  month:${monthly_profit:.2f}  "
                f"all-time:${total_all_profit:.2f}")
        else:
            daily_profit   = 0.0
            monthly_profit = data.get("monthly_profit", 0.0)
            log(f"  ✅ Restored — capital:${trading_capital:.2f}  "
                f"month:${monthly_profit:.2f}  all-time:${total_all_profit:.2f}  "
                f"(new day — daily reset to $0)")

        saved_positions = data.get("positions", {})
        if saved_positions:
            skipped = []
            for sym, pos in saved_positions.items():
                if sym not in APPROVED_TOKENS:
                    skipped.append(sym)
                    continue   # drop non-approved tokens (e.g. REEF) from old persist
                positions[sym] = pos
                if "peak_price" not in positions[sym]:
                    positions[sym]["peak_price"] = pos.get("buy_price", 0)
                # v5.1.0: restore rally TOKEN_SETTINGS overrides from position
                if pos.get("rally_mode"):
                    TOKEN_SETTINGS.setdefault(sym, {})["_rally_spike_activate"] = pos.get("_rally_spike_activate")
                    TOKEN_SETTINGS.setdefault(sym, {})["_rally_trail_pct"]      = pos.get("_rally_trail_pct")
                    log(f"  🟢 RALLY: restored overrides for {sym} (spike={pos.get('_rally_spike_activate')}% trail={pos.get('_rally_trail_pct')}%)")
            if skipped:
                log(f"  🚫 Dropped non-approved positions from persist: {', '.join(skipped)}")
            # Startup phantom cleanup: drop any positions with qty=0
            # These are stale entries from orders that were rejected by the exchange
            # (e.g. price filter errors) but were incorrectly recorded.
            phantoms = [s for s, p in list(positions.items()) if p.get("qty", 0) <= 0]
            for s in phantoms:
                log(f"  🗑  {s}: qty=0 phantom position detected on startup — removing", "WARN")
                del positions[s]
            if phantoms:
                log(f"  ✅ Cleaned up {len(phantoms)} phantom position(s): {', '.join(phantoms)}")
            syms = ", ".join(f"{s} @${p['buy_price']:.4f}" for s, p in positions.items())
            log(f"  📦 Restored {len(positions)} open position(s): {syms}")
        else:
            log(f"  ℹ️  No saved positions — will scan wallet for existing holdings")

        saved_ph = data.get("price_history", {})
        saved_vh = data.get("volume_history", {})
        saved_bh = data.get("btc_history", [])
        saved_eh = data.get("eth_history", [])
        for sym in price_history:
            if sym in saved_ph and saved_ph[sym]:
                price_history[sym].extend(saved_ph[sym][-100:])
        for sym in volume_history:
            if sym in saved_vh and saved_vh[sym]:
                volume_history[sym].extend(saved_vh[sym][-100:])
        if saved_bh:
            btc_history.extend(saved_bh[-120:])
        if saved_eh:
            eth_history.extend(saved_eh[-120:])
        ph_restored = [s for s in price_history if len(price_history[s]) >= 15]
        if ph_restored:
            log(f"  📈 Price history restored: {', '.join(ph_restored)} — RSI/MACD ready immediately")

    except Exception as e:
        log(f"  ⚠️  Could not load persist file: {e} — starting fresh", "WARN")

# ── NTFY PUSH NOTIFICATIONS ───────────────────────────────────
NTFY_TOPIC = "your-topic-here"   # ← set to your ntfy.sh topic

def notify(title, message, priority="high"):
    """Send a push notification via ntfy.sh. Silent fail — never crashes the bot."""
    if NTFY_TOPIC == "your-topic-here":
        return
    try:
        requests.post(
            f"https://ntfy.sh/{NTFY_TOPIC}",
            data=message.encode("utf-8"),
            headers={
                "Title":    title,
                "Priority": priority,
                "Tags":     "rotating_light",
            },
            timeout=5,
        )
    except Exception:
        pass

# ══════════════════════════════════════════════════════════════
#  STATE
# ══════════════════════════════════════════════════════════════
trading_capital   = STARTING_CAPITAL
usd_bal           = 0.0
positions         = {}
price_history     = {sym: [] for sym in TOKENS}
volume_history    = {sym: [] for sym in TOKENS}
price_history_1h  = {sym: [] for sym in TOKENS}   # hourly candles — fed to ML models
btc_history       = []
eth_history       = []   # ETH 1-min price history — second market leader signal

daily_profit      = 0.0
today             = date.today()

monthly_profit    = 0.0
current_month     = datetime.now().month
total_income      = 0.0
total_compounded  = 0.0
total_all_profit  = 0.0
total_all_losses  = 0.0   # cumulative losses (negative sells — crash stop-loss etc)
total_fees_paid   = 0.0   # estimated fees paid (both sides, every trade)

# ══════════════════════════════════════════════════════════════
#  LOGGING
# ══════════════════════════════════════════════════════════════
def log(msg, level="INFO"):
    ts   = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] [{level}] {msg}"
    print(line)
    with open(LOG_FILE, "a") as f:
        f.write(line + "\n")


# ── Log rotation (v4.9.27) ────────────────────────────────────────────────────
LOG_ROTATE_DAYS  = 1   # rotate after this many days (daily)

def _rotate_log_if_needed():
    """
    Rotate trades.log every LOG_ROTATE_DAYS days, delete old rotated files.

    v4.9.27: uses st_birthtime (macOS creation time) — mtime is refreshed on
    every write so the old mtime check never fired. Rotated files older than
    LOG_KEEP_DAYS are deleted to keep disk usage low.
    Called at startup and every hour from the main loop.
    """
    log_dir = os.path.dirname(LOG_FILE)

    # ── 1. Rotate active log if old enough ───────────────────────────────────
    if os.path.exists(LOG_FILE):
        try:
            stat    = os.stat(LOG_FILE)
            created = getattr(stat, "st_birthtime", stat.st_ctime)
            age_days = (time.time() - created) / 86400
            if age_days >= LOG_ROTATE_DAYS:
                label = datetime.fromtimestamp(created).strftime("%Y_%m_%d")
                dest  = os.path.join(log_dir, f"trades_{label}.log")
                if os.path.exists(dest):
                    dest = dest.replace(".log", f"_{int(time.time())}.log")
                os.rename(LOG_FILE, dest)
                log(f"📁 Log rotated → {os.path.basename(dest)} ({age_days:.1f} days old)", "INFO")
        except Exception as _e:
            print(f"[WARN] log rotation failed: {_e}")

    # Old rotated logs are kept forever on disk — never deleted.
    # The download UI filters them by age (bot_server.py _get_rotated_log_files).


def log_decision_data(symbol, price, decision, reason, indicators=None):
    """
    Record every buy/sell/hold decision with ALL feature values to a JSONL file.

    This is the data source for training a future ML model. Each row is one
    decision point with the full market context at that instant.

    File: ml_training_data.jsonl (one JSON object per line)

    HOW TO USE THIS FOR ML TRAINING (in ~2 weeks):
      1. Run the bot for a few weeks collecting data here
      2. Open trainer/train_model.py and point it at this file
      3. Features = all the indicator columns
      4. Label    = "outcome" column (filled in retrospectively by log_trade_outcome())
         - The bot doesn't know the outcome at decision time, so we record the
           decision now and update the row with profit/loss after the trade closes.
      5. Train a classifier: features → buy/sell/hold
      6. Replace the rule-based should_buy()/should_sell() with model prediction

    Args:
        symbol    (str):   Token symbol, e.g. "ETH"
        price     (float): Current price at decision time
        decision  (str):   "BUY", "SELL", or "HOLD"
        reason    (str):   Human-readable reason string from should_buy/should_sell
        indicators (dict): Optional extra indicators to include (e.g. from signals_external)
    """
    try:
        prices_list = list(price_history.get(symbol, []))
        vols_list   = list(volume_history.get(symbol, []))

        # ── All indicator values at decision time ───────────────────────────
        rsi      = compute_rsi(prices_list)          if len(prices_list) > 14  else None
        macd_l, macd_s, macd_h = compute_macd(prices_list) if len(prices_list) > 35 else (None, None, None)
        ema9     = compute_ema(prices_list, 9)       if len(prices_list) >= 9   else None
        ema21    = compute_ema(prices_list, 21)      if len(prices_list) >= 21  else None
        bb_up, bb_mid, bb_lo = compute_bollinger(prices_list) if len(prices_list) >= 20 else (None, None, None)
        srsi     = compute_stoch_rsi(prices_list)    if len(prices_list) > 28   else None
        vol_sig  = compute_volume_signal(vols_list)  if vols_list                else None
        ema_cross = compute_ema_cross(prices_list)   if len(prices_list) >= 21  else None
        uptrend  = is_uptrend(prices_list)           if len(prices_list) >= 20  else None

        btc_mom  = btc_momentum_signal()
        eth_mom  = eth_momentum_signal()
        mkt      = combined_market_signal()

        # Price relative to Bollinger bands (0=at lower, 1=at upper)
        bb_pct = None
        if bb_up is not None and bb_lo is not None and bb_up != bb_lo:
            bb_pct = round((price - bb_lo) / (bb_up - bb_lo), 4)

        # ── Additional ML features (v4.5.1) ────────────────────────────────
        # ROC-5 and ROC-10 for multi-period momentum context
        roc5  = round(SIG.compute_roc(prices_list, period=5),  4) if len(prices_list) >= 6  else None
        roc10 = round(SIG.compute_roc(prices_list, period=10), 4) if len(prices_list) >= 11 else None

        # BB width % — how volatile/ranging the market is
        bb_width = round((bb_up - bb_lo) / bb_mid * 100, 4) if (
            bb_up is not None and bb_mid and bb_mid > 0) else None

        # VWAP position — is price above/below VWAP? (pct diff)
        vwap_val = SIG.compute_vwap(prices_list, vols_list) if (
            len(prices_list) >= 10 and len(vols_list) >= 10) else None
        vwap_pct = round((price - vwap_val) / vwap_val * 100, 4) if (
            vwap_val and vwap_val > 0) else None

        # ATR-14 normalised to price (volatility %)
        atr_raw = SIG.compute_atr(prices_list, prices_list, prices_list, period=14) if (
            len(prices_list) >= 15) else None
        atr_pct = round(atr_raw / price * 100, 4) if (atr_raw and price > 0) else None

        # Fear & Greed index at decision time
        fg_val = _fear_greed_cache.get("value")
        fg_label = _fear_greed_cache.get("label")

        record = {
            # ── Metadata ───────────────────────────────────────────────────
            "log_id":      str(_uuid.uuid4())[:12],   # unique ID for this decision record
            "ts":          datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "symbol":      symbol,
            "price":       round(price, 6),
            "decision":    decision,
            "reason":      reason,
            "market":      mkt,
            # ── Price action indicators ────────────────────────────────────
            "rsi":         rsi,
            "macd_line":   macd_l,
            "macd_signal": macd_s,
            "macd_hist":   macd_h,
            "ema9":        ema9,
            "ema21":       ema21,
            "ema_cross":   ema_cross,
            "bb_upper":    bb_up,
            "bb_mid":      bb_mid,
            "bb_lower":    bb_lo,
            "bb_pct":      bb_pct,    # where price sits in the band (0–1)
            "stoch_rsi":   srsi,
            "vol_signal":  vol_sig,
            "is_uptrend":  uptrend,
            # ── v4.5.1 additions: momentum, volatility, VWAP, sentiment ──
            "roc5":        roc5,        # 5-bar rate-of-change %
            "roc10":       roc10,       # 10-bar rate-of-change %
            "bb_width":    bb_width,    # Bollinger Band width % (volatility proxy)
            "vwap_pct":    vwap_pct,    # % above/below VWAP (+ve = above, -ve = below)
            "atr_pct":     atr_pct,     # ATR-14 as % of price (normalised volatility)
            "fg_value":    fg_val,      # Fear & Greed index 0–100
            "fg_label":    fg_label,    # "Extreme Fear" / "Fear" / "Neutral" / "Greed" / "Extreme Greed"
            # ── Market leader context ──────────────────────────────────────
            "btc_price":   round(btc_history[-1], 2) if btc_history else None,
            "btc_momentum": btc_mom,
            "btc_drop_pct": round(btc_drop_pct(), 4),
            "eth_price":   round(eth_history[-1], 2) if eth_history else None,
            "eth_momentum": eth_mom,
            # ── Extra indicators (from signals_external / should_sell) ─────
            "indicators": indicators or {},
            # ── Outcome — filled in later by log_trade_outcome() ──────────
            "outcome_pct":  None,   # % gain/loss when trade closes
            "outcome_label": None,  # "profit" / "loss" / "flat"
            "trade_id":     None,   # links to journal entry for outcome update
        }

        with open(ML_DATA_FILE, "a") as f:
            f.write(json.dumps(record) + "\n")

        log(f"  📝 ACTION [{record['log_id']}] {decision} {symbol} @ ${price:.6f} — {reason}")

    except Exception as e:
        log(f"ML data log error ({symbol}): {e}", "WARN")


def log_trade_outcome(trade_id, outcome_pct):
    """
    Go back and fill in the outcome for a previously logged decision.

    Called when a SELL completes — reads ml_training_data.jsonl, finds the
    matching BUY row by trade_id, and updates its outcome_pct / outcome_label.
    This is what turns raw decision logs into supervised training data.

    Args:
        trade_id    (str):   Unique ID linking the BUY decision to this SELL
        outcome_pct (float): % gain (positive) or loss (negative)
    """
    try:
        rows = []
        updated = False
        with open(ML_DATA_FILE, "r") as f:
            for line in f:
                try:
                    row = json.loads(line.strip())
                except Exception:
                    rows.append(line)
                    continue
                if row.get("trade_id") == trade_id and row.get("decision") == "BUY":
                    row["outcome_pct"]   = round(outcome_pct, 4)
                    row["outcome_label"] = "profit" if outcome_pct > 0.1 else \
                                           "loss"   if outcome_pct < -0.1 else "flat"
                    updated = True
                rows.append(json.dumps(row) + "\n")

        if updated:
            with open(ML_DATA_FILE, "w") as f:
                f.writelines(rows)
    except FileNotFoundError:
        pass
    except Exception as e:
        log(f"ML outcome update error (trade_id={trade_id}): {e}", "WARN")


# ══════════════════════════════════════════════════════════════
#  PRICE FEED — delegates to exchange module with failover cache
# ══════════════════════════════════════════════════════════════
_price_feed_cache  = {}
_last_price_source = "none"
_stale_prices      = False
_in_emergency      = False
_prev_prices       = {}
_spike_token       = None
_spike_sell_cooldown: dict = {}   # v4.9.6: sym → epoch when re-buy cooldown expires after spike sell
_market_pulse: dict = {           # v4.9.8 Market Pulse Detector state machine
    "state":          "NEUTRAL",  # NEUTRAL | DECLINE | CRASH | STABILIZED
    "flat_count":     0,           # consecutive flat ticks toward STABILIZED (target: PULSE_FLAT_CONFIRMS)
    "recovery_count": 0,           # consecutive rising ticks toward NEUTRAL (target: PULSE_RECOVERY_CONFIRMS)
    "dip_buy_count":  0,           # buys placed since STABILIZED unlock (resets on new CRASH)
}

def get_all_prices():
    """
    Fetch all token prices via the exchange module.
    Falls back to stale cache if the exchange call fails.
    """
    global _price_feed_cache, _last_price_source, _stale_prices

    try:
        prices = EX.get_all_prices(TOKENS)
        btc_pair = TOKENS.get("BTC", "")
        if prices.get(btc_pair) and len(prices) >= 2:
            src = EX.name().lower()
            if _last_price_source != src:
                log(f"  📡 Price source: {src}" +
                    (f" (was {_last_price_source})" if _last_price_source != "none" else ""))
            _price_feed_cache  = prices
            _last_price_source = src
            _stale_prices      = False
            return prices
        else:
            raise ValueError("Incomplete price data from exchange")
    except Exception as e:
        log(f"  ⚠️  {EX.name()} price fetch failed: {e}", "WARN")

    # Fallback: stale cache
    if _price_feed_cache:
        if not _stale_prices:
            log("  🔴 Price fetch failed — using stale cache (sell-only mode)", "ERROR")
        _stale_prices = True
        return _price_feed_cache

    log("  🔴 No price data available — skipping this cycle", "ERROR")
    return {}

def get_price(pair):
    return _price_feed_cache.get(pair, 0.0)

# ══════════════════════════════════════════════════════════════
#  INDICATORS
# ══════════════════════════════════════════════════════════════
def compute_rsi(prices, period=RSI_PERIOD):
    if len(prices) < period + 1:
        return 50
    gains, losses = [], []
    for i in range(1, period + 1):
        change = prices[-i] - prices[-i - 1]
        if change > 0:
            gains.append(change); losses.append(0)
        else:
            gains.append(0); losses.append(abs(change))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    if avg_loss == 0 and avg_gain == 0:
        return 50   # flat market — no movement at all → neutral RSI
    if avg_loss == 0:
        return 100  # pure uptrend — no losses
    return round(100 - (100 / (1 + avg_gain / avg_loss)), 2)

def is_uptrend(prices):
    if len(prices) < TREND_LOOKBACK:
        return True
    half    = TREND_LOOKBACK // 2
    old_avg = sum(prices[-TREND_LOOKBACK:-half]) / half
    new_avg = sum(prices[-half:]) / half
    return new_avg >= old_avg * 0.99

def btc_drop_pct():
    """Return BTC's current % drop from recent high (0.0 if not enough data)."""
    if len(btc_history) < 10:
        return 0.0
    high = max(btc_history[-20:]) if len(btc_history) >= 20 else max(btc_history)
    return ((high - btc_history[-1]) / high) * 100 if high > 0 else 0.0

def btc_momentum_signal():
    """
    Multi-window weighted BTC momentum — the primary leading indicator for altcoins.

    Research basis:
      - BTC is the market leader; altcoins follow its moves with a short lag
      - The lag is NOT a fixed time — it varies from seconds (ETH) to ~20 min (HBAR/XLM)
      - Down moves propagate faster than up moves (fear spreads quicker than greed)
      - Moves <0.5% on BTC are mostly noise and don't reliably propagate

    Windows (on 1-minute candles):
      5-bar  weight 50% — recent fast move, most predictive
      10-bar weight 35% — confirms the move is sustained
      20-bar weight 15% — gives longer context, prevents reacting to old moves

    Returns a float. Interpretation:
      >= +0.50  → BTC leading UP   — buy altcoin dips sooner, hold longer
       < +0.50
       > -0.50  → BTC neutral      — normal rules
      <= -0.50  → BTC falling      — raise altcoin entry bar, exit faster
      <= -1.50  → BTC hard drop    — hold off all new buys
    """
    if len(btc_history) < 21:
        return 0.0

    ASYMMETRY = 1.4   # fear propagates faster than greed
    signal    = 0.0
    for bars, weight in [(5, 0.50), (10, 0.35), (20, 0.15)]:
        start = btc_history[-(bars + 1)]
        end   = btc_history[-1]
        if start <= 0:
            continue
        mom = (end - start) / start * 100
        if mom < 0:
            mom *= ASYMMETRY
        signal += mom * weight

    return round(signal, 4)

def btc_trend():
    """
    PRIMARY MARKET CONTEXT — shapes every buy and sell decision.

    BTC is the market leader. When it rises, altcoins tend to follow.
    When it falls, altcoins fall harder. So BTC's direction is the
    single most important context signal the bot uses.

    Returns one of four states based on BTC's 1-minute price history:
      "bull"    — BTC rising consistently → buy dips sooner, hold longer
      "neutral" — BTC sideways → normal rules apply
      "bear"    — BTC falling moderately → raise entry bar, sell faster
      "crash"   — BTC down ≥5% from recent high → block all buys, emergency exits

    Method: combines three signals to avoid false readings from single spikes:
      1. is_uptrend() over BTC's last 20 bars (new avg vs old avg)
      2. BTC RSI — overbought (>65) = bull, oversold (<40) = bear
      3. Drop from recent 20-bar high — >5% = crash, >2% = bear pressure
    """
    if len(btc_history) < 21:
        return "neutral"   # not enough data yet — don't interfere

    drop = btc_drop_pct()
    if drop >= BTC_CRASH_PCT:
        return "crash"

    mom      = btc_momentum_signal()
    btc_rsi  = compute_rsi(list(btc_history))
    uptrend  = is_uptrend(list(btc_history))

    # Hard drop momentum — stop buying regardless of RSI
    if mom <= -1.50:
        return "bear"

    # Bear: momentum falling AND broader trend confirms
    if mom <= -0.50 and (not uptrend or btc_rsi < 48):
        return "bear"

    # Bull: momentum clearly rising AND RSI not overbought (not a late pump)
    if mom >= 0.50 and uptrend and btc_rsi < 75:
        return "bull"

    return "neutral"

def btc_crashing():
    """Hard crash guard — blocks all buys. Use btc_trend() for nuanced decisions."""
    if btc_trend() == "crash":
        drop = btc_drop_pct()
        log(f"⚠️  BTC down {drop:.1f}% — pausing ALL buys (crash threshold {BTC_CRASH_PCT}%)", "WARN")
        return True
    return False

def btc_moderate_dip():
    """True when BTC is in bear or crash territory (used to tighten entry bar)."""
    return btc_trend() in ("bear", "crash")

# ── ETH as second market leader ───────────────────────────────────────────────
def eth_momentum_signal():
    """
    ETH weighted momentum — same multi-window logic as BTC.

    ETH leads a different set of altcoins than BTC:
      - Tokens with DeFi/smart-contract exposure (ADA, XLM, HBAR) often
        follow ETH more closely than BTC in calm markets.
      - XRP, DOGE, SOL tend to follow BTC more.
      - During large macro moves, everything follows BTC regardless.

    Same asymmetry (1.4×) and window weights as btc_momentum_signal().
    Returns a float on the same scale — combine with BTC signal to get
    the composite market direction.
    """
    if len(eth_history) < 21:
        return 0.0
    ASYMMETRY = 1.4
    signal    = 0.0
    for bars, weight in [(5, 0.50), (10, 0.35), (20, 0.15)]:
        start = eth_history[-(bars + 1)]
        end   = eth_history[-1]
        if start <= 0:
            continue
        mom = (end - start) / start * 100
        if mom < 0:
            mom *= ASYMMETRY
        signal += mom * weight
    return round(signal, 4)

def eth_trend():
    """
    ETH market context: "bull", "neutral", "bear".
    No "crash" state — ETH doesn't trigger the hard block, only BTC does.
    ETH bear adds extra caution on top of normal rules.
    """
    if len(eth_history) < 21:
        return "neutral"
    mom     = eth_momentum_signal()
    uptrend = is_uptrend(list(eth_history))
    eth_rsi = compute_rsi(list(eth_history))
    if mom <= -0.50 and (not uptrend or eth_rsi < 48):
        return "bear"
    if mom >= 0.50 and uptrend and eth_rsi < 75:
        return "bull"
    return "neutral"

def combined_market_signal():
    """
    Blend BTC and ETH momentum into one market verdict using numeric weighting.

    Weighting rationale (BTC 60% / ETH 40%):
      - BTC is the macro market leader — when BTC drops, everything drops
        regardless of ETH's state. BTC dominates in fear moves.
      - ETH leads the smart-contract ecosystem (ADA, XLM, HBAR correlate
        directly to ETH in calm markets), so ETH deserves meaningful weight.
      - 50/50 would overweight ETH: it can pump on ETH-specific catalysts
        while BTC is flat/bearish, pulling us into a false "bull" call.
      - 60/40 gives ETH real influence without letting it override BTC macro.

    Method: blend raw momentum floats, then classify (same thresholds as
    individual btc_trend/eth_trend, applied to the blended score).

    BTC crash overrides everything — that hard block is always BTC-only.

    Returns: "bull", "neutral", "bear", "crash"
    """
    # Hard crash check first — BTC-only, no blending
    if btc_trend() == "crash":
        return "crash"

    btc_mom = btc_momentum_signal()
    eth_mom = eth_momentum_signal()

    # Weighted blend: BTC 60%, ETH 40%
    blended = round(0.60 * btc_mom + 0.40 * eth_mom, 4)

    # Classify using same thresholds as individual trend functions
    btc_up  = is_uptrend(list(btc_history))
    eth_up  = is_uptrend(list(eth_history)) if len(eth_history) >= 21 else True
    both_up = btc_up or eth_up   # at least one uptrend for bull

    btc_rsi = compute_rsi(list(btc_history)) if len(btc_history) > 14 else 50
    eth_rsi = compute_rsi(list(eth_history)) if len(eth_history) > 14 else 50
    avg_rsi = 0.60 * btc_rsi + 0.40 * eth_rsi

    if blended <= -1.50 or (blended <= -0.50 and (not both_up or avg_rsi < 45)):
        return "bear"
    if blended >= 0.50 and both_up and avg_rsi < 75:
        return "bull"
    return "neutral"

def btc_or_eth_surging(threshold_pct=None, lookback=20):
    """
    Returns True if BTC or ETH has risen >= threshold_pct over the last `lookback`
    1-minute bars. Used to detect a market pump that altcoins are likely to follow.

    Default threshold: MOMENTUM_HOLD_SURGE_PCT (4.0%)

    Why 20-bar lookback (20 minutes)?
    - A 4% BTC move in 5 minutes is a flash pump; altcoins may not follow.
    - A 4% move sustained over 20 minutes is a real pump; alts lag by 2-15 min.
    - 20 bars is wide enough to catch the move without reacting to instant spikes.
    """
    if threshold_pct is None:
        threshold_pct = MOMENTUM_HOLD_SURGE_PCT

    def _pct_change(history):
        h = list(history)
        if len(h) < lookback + 1:
            return 0.0
        start = h[-(lookback + 1)]
        end   = h[-1]
        if start <= 0:
            return 0.0
        return (end - start) / start * 100

    btc_rise = _pct_change(btc_history)
    eth_rise = _pct_change(eth_history)
    return btc_rise >= threshold_pct or eth_rise >= threshold_pct


def recent_high(prices, lookback=15):
    if not prices:
        return None
    return max(prices[-lookback:]) if len(prices) >= lookback else max(prices)

def compute_macd(prices, fast=12, slow=26, signal=9):
    """
    Returns (macd_line, signal_line, histogram).
    Returns (0, 0, 0) if not enough data.
    """
    if len(prices) < slow + signal:
        return 0.0, 0.0, 0.0

    def ema(data, period):
        k = 2 / (period + 1)
        e = data[0]
        for p in data[1:]:
            e = p * k + e * (1 - k)
        return e

    macd_values = []
    for i in range(signal):
        idx    = -(signal - i)
        subset = prices[:idx] if idx != 0 else prices
        if len(subset) < slow:
            macd_values.append(0.0)
            continue
        fast_ema = ema(subset[-fast*2:], fast)
        slow_ema = ema(subset[-slow*2:], slow)
        macd_values.append(fast_ema - slow_ema)

    fast_ema   = ema(prices[-fast*2:],  fast)
    slow_ema   = ema(prices[-slow*2:],  slow)
    macd_line  = fast_ema - slow_ema
    signal_line = ema(macd_values + [macd_line], signal)
    histogram   = macd_line - signal_line

    return round(macd_line, 8), round(signal_line, 8), round(histogram, 8)

def compute_volume_signal(volumes, lookback=20):
    """Returns 'high', 'normal', or 'low'."""
    if len(volumes) < 5:
        return "normal"
    avg = sum(volumes[-lookback:]) / min(len(volumes), lookback)
    cur = volumes[-1]
    if cur > avg * 1.5:
        return "high"
    if cur < avg * 0.5:
        return "low"
    return "normal"

def compute_bollinger(prices, period=20, std_mult=2.0):
    """Returns (upper_band, middle_band, lower_band)."""
    if len(prices) < period:
        return None, None, None
    window = prices[-period:]
    mid    = sum(window) / period
    std    = (sum((p - mid) ** 2 for p in window) / period) ** 0.5
    return round(mid + std_mult * std, 8), round(mid, 8), round(mid - std_mult * std, 8)

def compute_ema(prices, period):
    """Exponential Moving Average."""
    if len(prices) < period:
        return None
    k = 2 / (period + 1)
    e = prices[0]
    for p in prices[1:]:
        e = p * k + e * (1 - k)
    return round(e, 8)

def compute_ema_cross(prices):
    """Returns 'bull', 'bear', or 'neutral'."""
    if len(prices) < 21:
        return "neutral"
    ema9  = compute_ema(prices[-30:], 9)
    ema21 = compute_ema(prices[-40:], 21)
    if ema9 is None or ema21 is None:
        return "neutral"
    if ema9 > ema21 * 1.001:
        return "bull"
    if ema9 < ema21 * 0.999:
        return "bear"
    return "neutral"

def compute_stoch_rsi(prices, rsi_period=14, stoch_period=14):
    """Stochastic RSI — returns 0–100."""
    if len(prices) < rsi_period + stoch_period + 1:
        return 50

    rsi_values = []
    for i in range(stoch_period):
        subset = prices[:-(stoch_period - i - 1)] if (stoch_period - i - 1) > 0 else prices
        if len(subset) < rsi_period + 1:
            continue
        rsi_values.append(compute_rsi(subset, rsi_period))

    current_rsi = compute_rsi(prices, rsi_period)
    rsi_values.append(current_rsi)

    if len(rsi_values) < 2:
        return 50

    min_rsi = min(rsi_values)
    max_rsi = max(rsi_values)
    if max_rsi == min_rsi:
        return 50

    stoch_rsi = ((current_rsi - min_rsi) / (max_rsi - min_rsi)) * 100
    return round(stoch_rsi, 2)

# Fear & Greed Index
_fear_greed_cache = {"value": 50, "label": "Neutral", "date": None}

def get_fear_greed():
    """Fetch Crypto Fear & Greed Index from alternative.me (cached daily)."""
    global _fear_greed_cache
    today_str = datetime.now().strftime("%Y-%m-%d")
    if _fear_greed_cache["date"] == today_str:
        return _fear_greed_cache["value"], _fear_greed_cache["label"]

    try:
        r = requests.get("https://api.alternative.me/fng/?limit=1", timeout=8)
        r.raise_for_status()
        data  = r.json()["data"][0]
        value = int(data["value"])
        label = data["value_classification"]
        _fear_greed_cache = {"value": value, "label": label, "date": today_str}
        log(f"  🌡️  Fear & Greed Index: {value} ({label})")
        return value, label
    except Exception as e:
        log(f"  Fear & Greed fetch failed: {e} — using cached {_fear_greed_cache['value']}", "WARN")
        return _fear_greed_cache["value"], _fear_greed_cache["label"]

def fear_greed_buy_multiplier():
    """Returns buy aggressiveness multiplier from Fear & Greed index."""
    value, _ = get_fear_greed()
    if value <= 24: return 1.3
    if value <= 49: return 1.1
    if value <= 74: return 1.0
    return 0.0

def score_floor():
    """
    Dynamic minimum score required before placing a buy.

    In fear markets, tokens fluctuate at lower score levels but real dip
    opportunities still exist — the fixed floor of 45 blocks too much.
    In greed markets, we raise the bar to avoid chasing low-quality signals.

    Fear & Greed → Base Floor (MEDIUM / neutral risk):
      0–24  Extreme Fear  → 33  (deep dips, buy the panic)
      25–35 Fear          → 37  (allow fear-market dips, block junk <37)
      36–59 Neutral       → 45  (default, require a real signal)
      60–79 Greed         → 52  (be selective, market is frothy)
      80+   Extreme Greed → 58  (very selective, avoid FOMO buys)

    Risk mode shifts the whole curve:
      LOW    score_floor_base=60 → offset +8  (stricter — only strong signals)
      MEDIUM score_floor_base=52 → offset  0  (baseline, no change)
      HIGH   score_floor_base=45 → offset -7  (looser — more buys allowed)
    """
    fg = _fear_greed_cache["value"]  # use cached value — no network call
    if fg <= 24: _base = 33
    elif fg <= 35: _base = 37
    elif fg <= 59: _base = 45
    elif fg <= 79: _base = 52
    else: _base = 58
    # Shift by risk mode offset (MEDIUM=52 is the neutral baseline → offset=0)
    _offset = _active_rp["score_floor_base"] - 52
    return _base + _offset

# v4.7.8: Per-token score floors for tokens that structurally score lower in Greed regimes.
# The global floor (52 in Greed) blocks these tokens even when they have real momentum.
# Each value is the token-specific floor; token_score_floor() takes the LOWER of global vs token floor,
# so per-token floors can only RELAX the global floor, never tighten it.
# Rationale per token (from Aug 19–21 backtest):
#   ADA, SOL, LINK: typically 43–50 in Greed — blocked by 2–9 pts; missed +6% moves
#   XRP, DOGE, RENDER: score 38–43 in Greed — missed +5–10% moves
#   XLM, HBAR: similar profile to XRP
TOKEN_SCORE_FLOOR = {
    "ADA":    43,
    "SOL":    43,
    "LINK":   42,
    "XLM":    42,
    "HBAR":   42,
    "XRP":    40,
    "DOGE":   40,
    "RENDER": 40,
}

def token_score_floor(sym):
    """
    Per-token buy floor. Takes the LOWER of the global score_floor() and any
    token-specific override in TOKEN_SCORE_FLOOR. This means per-token floors
    can only relax the global bar — never tighten it. Tokens not in the dict
    use the global floor unchanged (TOKEN_SCORE_FLOOR.get(sym, 9999) → 9999 loses min).
    """
    return min(score_floor(), TOKEN_SCORE_FLOOR.get(sym, 9999))


# ── v4.8.1: Time-Risk Window Model ────────────────────────────────────────────
# Analysis of 180d Kraken candles shows recurring dip windows where 11-18 tokens
# simultaneously drop. Buying into these windows produces weak entries.
# Strategy: raise score_floor during danger windows — only high-conviction buys pass.
#
# DANGER HOURS (UTC) — tokens dropping simultaneously:
#   22:00  14 tokens: XRP SOL DOGE ADA XLM LINK RENDER AVAX SUI ALGO DOT FET BTC ETH
#   05:00  13 tokens: XRP DOGE ADA XLM HBAR UNI LTC ICP RENDER AVAX SUI ALGO FET
#   18:00  11 tokens: XRP DOGE XLM HBAR ICP LINK RENDER AVAX SUI NEAR FET
#
# DANGER DAYS:
#   Monday: 18/19 tokens negative — worst day to buy
#
# Score floor penalty (added on top of existing F&G-based floor):
#   Danger hour only: +8 pts
#   Monday only:      +5 pts
#   Both:             +10 pts (cap — overlapping penalty, not additive)
#
# These numbers were chosen so that:
#   - Score 50 (weak neutral signal) gets blocked during danger hours
#   - Score 60+ (strong signal) still passes even during danger hours
#   - Monday + danger hour requires score 62+ in neutral market

_TIME_RISK_DANGER_HOURS  = {22, 5, 18}  # UTC hours — fallback only (used if dip_windows.json missing)
_TIME_RISK_HOUR_PENALTY  = 8            # pts added to score_floor during danger hours
_TIME_RISK_MON_PENALTY   = 5            # pts added on Mondays
_TIME_RISK_BOTH_CAP      = 10           # max combined penalty (don't double-stack)

# Data-driven danger hours — hot-reloaded from dip_windows.json every hour.
# weekly_train.py refreshes dip_windows.json each Sunday; bot picks up within 1h.
_DIP_WINDOWS_FILE = os.path.join(_BOT_DIR, "claude_data", "dip_windows.json")
_TIME_RISK_MIN_TOKENS = 5              # min tokens that must contribute data for an hour to count
_TIME_RISK_NEG_THRESHOLD = 0.50        # fraction of negative candles required (strictly >)
_time_risk_cache = {"hours": _TIME_RISK_DANGER_HOURS, "loaded_at": 0.0}


def _compute_danger_hours(dip_data: dict) -> set:
    """
    Compute danger UTC hours from dip_windows dict.
    An hour is dangerous when >50% of candles at that hour (across >=5 tokens) close negative.
    """
    import collections as _col
    neg_count   = _col.defaultdict(int)
    total_count = _col.defaultdict(int)
    token_count = _col.defaultdict(set)

    for sym, dates in dip_data.items():
        for date_str, candles in dates.items():
            for c in candles:
                h = c.get("hour")
                o = c.get("open", 0)
                cl = c.get("close", 0)
                if h is None or o == 0:
                    continue
                total_count[h] += 1
                token_count[h].add(sym)
                if cl < o:
                    neg_count[h] += 1

    danger = set()
    for h in range(24):
        if len(token_count[h]) < _TIME_RISK_MIN_TOKENS:
            continue
        if total_count[h] > 0 and neg_count[h] / total_count[h] > _TIME_RISK_NEG_THRESHOLD:
            danger.add(h)
    return danger


def _load_danger_hours() -> set:
    """
    Return the current danger-hour set, refreshing from dip_windows.json at most once per hour.
    Falls back to _TIME_RISK_DANGER_HOURS if file is missing, corrupt, or analysis yields empty set.
    Safe to call on every buy-path tick — cache hit is a dict lookup.
    """
    import time as _time
    now = _time.time()
    if now - _time_risk_cache["loaded_at"] < 3600:
        return _time_risk_cache["hours"]

    try:
        import json as _json
        with open(_DIP_WINDOWS_FILE) as _f:
            data = _json.load(_f)
        hours = _compute_danger_hours(data)
        _time_risk_cache["hours"] = hours if hours else _TIME_RISK_DANGER_HOURS
        _time_risk_cache["loaded_at"] = now
        log(f"⏰ Time-risk danger hours updated from dip_windows.json: {sorted(_time_risk_cache['hours'])}")
    except Exception as _e:
        log(f"⏰ Time-risk: could not load dip_windows.json ({_e}) — using fallback {sorted(_TIME_RISK_DANGER_HOURS)}")
        _time_risk_cache["hours"] = _TIME_RISK_DANGER_HOURS
        _time_risk_cache["loaded_at"] = now

    return _time_risk_cache["hours"]


def time_risk_floor_penalty():
    """
    Return extra score_floor penalty for current UTC time.
    0 = safe window, 5-10 = risky window.
    Uses utcnow() — Kraken candles and dip analysis are all UTC.
    Danger hours are data-driven from dip_windows.json (refreshed hourly, no restart needed).
    """
    import datetime as _dt
    now     = _dt.datetime.utcnow()
    hour    = now.hour
    weekday = now.weekday()   # 0=Mon

    danger_hour = hour in _load_danger_hours()
    danger_day  = (weekday == 0)   # Monday

    # Penalty scales with risk mode: LOW=10, MEDIUM=8, HIGH=5
    _pen   = _active_rp["time_penalty"]
    _mon   = max(3, _pen - 3)          # Monday-only penalty (lighter)
    _cap   = _pen + 2                  # both together cap (slight stack)

    if danger_hour and danger_day:
        return _cap
    if danger_hour:
        return _pen
    if danger_day:
        return _mon
    return 0


def time_risk_score_floor():
    """
    Full score floor including time-risk penalty.
    Call sites should use this instead of score_floor() directly for buy gating.
    sell logic is unaffected — time risk only raises the BUY bar.
    """
    return score_floor() + time_risk_floor_penalty()


def time_risk_token_score_floor(sym):
    """
    Per-token floor with time-risk penalty applied.
    Replaces token_score_floor(sym) at buy call sites.
    """
    base = token_score_floor(sym)   # already takes min(global, token-specific)
    return base + time_risk_floor_penalty()


def sell_target():
    """
    Dynamic sell % target based on Fear & Greed.

    In fear markets bounces are small and short — take profit quickly.
    In greed markets momentum carries further — hold for more.

    Fear & Greed → Sell target:
      0–24  Extreme Fear  → 1.2%  (tiny bounces, exit fast)
      25–35 Fear          → 1.5%  (modest bounces, don't overstay)
      36–59 Neutral       → 2.5%  (default target)
      60–79 Greed         → 3.0%  (momentum runs further)
      80+   Extreme Greed → 3.5%  (strong momentum, let it ride)
    """
    fg = _fear_greed_cache["value"]
    if fg <= 24: _target = 1.2
    elif fg <= 35: _target = 1.5
    elif fg <= 59: _target = 2.5
    elif fg <= 79: _target = 3.0
    else: _target = 3.5
    # Risk mode sets a minimum sell threshold — never exit below this % regardless of F&G
    # LOW=2.5% (patient, wait for bigger moves), HIGH=1.5% (quick exits OK)
    return max(_target, _active_rp["min_sell_pct"])

def hold_limit_hours():
    """
    Maximum hours to hold a position before force-selling (if in profit > 0.2%).

    In fear markets recoveries are short — don't sit in a losing trade waiting.
    In greed markets give the trailing stop room to work; time_force_sell is
    a safety net, not the primary exit.

    Fear & Greed → Hold limit:
      0–24  Extreme Fear  → 2h
      25–35 Fear          → 3h
      36–59 Neutral       → 5h
      60–79 Greed         → 24h  (v4.8.1: was 8h — trailing stop is primary exit)
      80+   Extreme Greed → 48h  (v4.8.1: was 10h — full 2-day window for rallies)
    """
    fg = _fear_greed_cache["value"]
    if fg <= 24: return 2
    if fg <= 35: return 3
    if fg <= 59: return 5
    if fg <= 79: return 24   # v4.8.1: extended from 8h — let trailing stop work
    return 48                # v4.8.1: extended from 10h — ride extreme greed rallies

FORCE_SELL_MIN_GAIN      = 0.2   # % minimum profit to trigger time-based force sell
# ── Spike trailing stop constants (v4.9.6) ────────────────────────────────
# Replaces v4.9.5 PROFIT_OVERRIDE_PCT (immediate sell). Now trails from peak.
# Both threshold and cooldown scale INVERSELY with risk_mult so that:
#   HIGH risk (1.5x) → threshold=3.3%  cooldown=13min  (volatile, capture early, bounce quick)
#   MED  risk (1.0x) → threshold=5.0%  cooldown=20min
#   LOW  risk (0.8x) → threshold=6.25% cooldown=25min  (stable, need bigger move, slower recovery)
# Trail % tiers (same as trailing_stop, applied dynamically once spike is armed):
#   peak_gain < 10%  → SPIKE_TRAIL_PCT (1.0%)   peak 10-19.9% → 0.75%   peak ≥ 20% → 0.5%
SPIKE_BASE_ACTIVATE_PCT  = 5.0   # base spike threshold before risk scaling
SPIKE_TRAIL_PCT          = 1.0   # default trail % below peak (peaks < 10% use this; 10-20% → 0.75%, ≥20% → 0.5%)
SPIKE_COOLDOWN_BASE_MINS = 20    # base cooldown minutes after spike sell

# v4.9.17: Rally mode constants — per-risk-mode sizing and spike overrides
RALLY_MAX_USD        = {"LOW": 60.0,  "MEDIUM": 100.0, "HIGH": 150.0}
RALLY_SPIKE_ACTIVATE = {"LOW": 2.0,   "MEDIUM": 2.5,   "HIGH": 3.5}
RALLY_TRAIL_PCT      = {"LOW": 0.75,  "MEDIUM": 1.0,   "HIGH": 1.5}
_RALLY_2H_INTERVAL   = 7200   # seconds between rally state refreshes

# ── Market Pulse Detector constants (v4.9.8) ──────────────────────────────────
PULSE_DECLINE_PCT        = 75.0  # % of tradeable symbols falling → DECLINE (buys blocked)
PULSE_CRASH_PCT          = 85.0  # % of tradeable symbols falling → CRASH (hard block + alert)
PULSE_FLAT_THRESHOLD_PCT = 0.3   # ±% per-token move threshold to classify a token as "flat"
PULSE_FLAT_CONFIRMS      = 6     # consecutive flat ticks for STABILIZED (6 × ~5 min = 30 min)
PULSE_RECOVERY_PCT       = 75.0  # % of tradeable symbols rising → NEUTRAL recovery
PULSE_RECOVERY_CONFIRMS  = 3     # consecutive rising ticks to exit STABILIZED → NEUTRAL
PULSE_DIP_BUY_MAX        = 2     # max buys at reduced size post-unlock (then full size resumes)
PULSE_DIP_BUY_SIZE_PCT   = 0.70  # 70% of normal trade_usd for first PULSE_DIP_BUY_MAX buys


def _risk_mult(symbol: str) -> float:
    """Return token risk multiplier from TOKEN_REGISTRY (index 4). Default 1.0."""
    entry = TOKEN_REGISTRY.get(symbol)
    return float(entry[4]) if entry and len(entry) > 4 else 1.0


# Binance.US charges 0.1% taker fee on BOTH sides of a round trip.
# We must clear 0.2% gain just to break even. Selling below this is a guaranteed loss.
TAKER_FEE          = 0.001              # 0.1% per side
MIN_NET_GAIN_PCT   = TAKER_FEE * 2 * 100  # 0.2% — minimum gain to profit after fees
MIN_NET_PROFIT_USD = 0.25               # legacy — superseded by dynamic dollar_guard in should_sell()
# v4.7.2: dynamic floor = min(fees + 1% of trade_usd, $0.50)
# ensures small trades ($10) need only $0.12 net; large positions capped at $0.50

# ══════════════════════════════════════════════════════════════
#  AUTO-AGGRESSION MODE  (Feature 1)
# ══════════════════════════════════════════════════════════════

def compute_aggression_mode(fear_greed_val, btc_rsi):
    """
    Determine trading aggression based on Fear & Greed + BTC RSI.

    Aggressive  : Greed market + healthy BTC RSI → tighter targets, bigger sizes, shallower dips
    Conservative: Fear market OR extreme BTC RSI → wider targets, smaller sizes, deeper dips
    Neutral     : Everything else → default TOKEN_SETTINGS unchanged

    Returns (mode, sell_mult, dip_mult, size_mult, reason)
      sell_mult : multiplier on sell_pct  (<1 = sell sooner, >1 = wait for bigger move)
      dip_mult  : multiplier on buy_dip   (<1 = buy shallower dips, >1 = only buy deep dips)
      size_mult : multiplier on trade_usd (<1 = deploy less, >1 = deploy more)
    """
    # ── Aggressive: greed is up, BTC healthy ──────────────────
    if fear_greed_val >= 60 and 40 <= btc_rsi <= 70:   # v4.8.1: upper bound 65→70 (rally RSI sits 65-72)
        return (
            "aggressive",
            0.75,   # sell sooner — more cycles
            0.75,   # buy shallower dips — more entries
            1.50,   # deploy 50% more per trade
            f"Greed={fear_greed_val} BTC_RSI={btc_rsi:.1f} — riding momentum",
        )

    # ── Conservative: extreme fear OR BTC crashing/parabolic ──
    if fear_greed_val <= 25 or btc_rsi < 15 or btc_rsi > 75:
        return (
            "conservative",
            1.30,   # wait for bigger move before selling
            1.50,   # only buy real dips
            0.75,   # deploy 25% less per trade
            f"Fear={fear_greed_val} BTC_RSI={btc_rsi:.1f} — protecting capital",
        )

    # ── Neutral: in between ────────────────────────────────────
    return (
        "neutral",
        1.00,
        1.00,
        1.00,
        f"fg={fear_greed_val} BTC_RSI={btc_rsi:.1f} — default settings",
    )


# Current aggression mode — updated each cycle, read by should_buy/allocation
_aggression_mode    = "neutral"
_aggression_sell_m  = 1.0
_aggression_dip_m   = 1.0
_aggression_size_m  = 1.0

def apply_aggression_to_settings():
    """
    Apply current aggression multipliers to TOKEN_SETTINGS in place.
    Called once per cycle after compute_aggression_mode().
    """
    global _aggression_mode, _aggression_sell_m, _aggression_dip_m, _aggression_size_m

    fg_val, _  = get_fear_greed()
    btc_prices = price_history.get("BTC", [])
    btc_rsi    = compute_rsi(btc_prices) if len(btc_prices) >= 15 else 50.0

    mode, sell_m, dip_m, size_m, reason = compute_aggression_mode(fg_val, btc_rsi)

    if mode != _aggression_mode:
        log(f"  🎚️  Aggression mode → {mode.upper()} ({reason})", "INFO")

    _aggression_mode   = mode
    _aggression_sell_m = sell_m
    _aggression_dip_m  = dip_m
    _aggression_size_m = size_m

    for sym, cfg in TOKEN_SETTINGS.items():
        base = {
            "BTC":  {"sell_pct": 1.5, "buy_dip": 1.0},
            "ETH":  {"sell_pct": 2.0, "buy_dip": 1.2},
            "XRP":  {"sell_pct": 2.5, "buy_dip": 1.5},
            "SOL":  {"sell_pct": 2.5, "buy_dip": 1.5},
            "DOGE": {"sell_pct": 2.0, "buy_dip": 2.0},
            "ADA":  {"sell_pct": 2.5, "buy_dip": 2.0},
            "XLM":  {"sell_pct": 2.5, "buy_dip": 2.0},
            "HBAR": {"sell_pct": 2.5, "buy_dip": 2.0},
        }.get(sym, {"sell_pct": 2.5, "buy_dip": 2.0})

        cfg["sell_pct"] = round(base["sell_pct"] * sell_m, 2)
        cfg["buy_dip"]  = round(base["buy_dip"]  * dip_m,  2)
        # trade_usd size_m applied during allocation, not here


# ══════════════════════════════════════════════════════════════
#  RECENT PERFORMANCE ALLOCATION  (Feature 2)
# ══════════════════════════════════════════════════════════════

def recent_trade_performance(window_hours=2):
    """
    Read JOURNAL_FILE and compute per-token metrics over the last window_hours.
    Returns dict: {sym: {"trades": N, "wins": N, "total_profit": $, "avg_profit": $}}
    Minimum 2 trades required to influence allocation (avoids overreacting to 1 lucky trade).
    """
    cutoff = time.time() - window_hours * 3600
    perf   = {}

    if not os.path.exists(JOURNAL_FILE):
        return perf

    try:
        with open(JOURNAL_FILE) as f:
            for line in f:
                try:
                    entry = json.loads(line.strip())
                    if entry.get("type") != "SELL":
                        continue
                    ts = datetime.fromisoformat(entry["ts"]).timestamp()
                    if ts < cutoff:
                        continue
                    sym    = entry.get("sym")
                    profit = float(entry.get("profit", 0))
                    if not sym:
                        continue
                    if sym not in perf:
                        perf[sym] = {"trades": 0, "wins": 0, "total_profit": 0.0}
                    perf[sym]["trades"]       += 1
                    perf[sym]["total_profit"] += profit
                    if profit > 0:
                        perf[sym]["wins"] += 1
                except Exception:
                    continue
    except Exception:
        pass

    # Compute avg_profit for convenience
    for sym in perf:
        t = perf[sym]["trades"]
        perf[sym]["avg_profit"] = perf[sym]["total_profit"] / t if t > 0 else 0.0

    return perf


def recent_performance_multiplier(sym, perf, min_trades=2):
    """
    Returns a trade_usd size multiplier (0.5–2.0) based on recent 2h performance.

    Thresholds:
      win_rate >= 80% + avg_profit > 0  → 2.0x (star performer)
      win_rate >= 60% + avg_profit > 0  → 1.5x (good)
      win_rate >= 40%                   → 1.0x (neutral)
      win_rate <  40%                   → 0.75x (underperforming)
      win_rate == 0% + losing trades    → 0.5x  (cut back)

    Needs at least min_trades completed trades to affect allocation.
    Returns 1.0 (neutral) if not enough data.
    """
    if sym not in perf or perf[sym]["trades"] < min_trades:
        return 1.0

    data     = perf[sym]
    wr       = data["wins"] / data["trades"]
    avg_p    = data["avg_profit"]

    if wr >= 0.80 and avg_p > 0:   return 2.0
    if wr >= 0.60 and avg_p > 0:   return 1.5
    if wr >= 0.40:                  return 1.0
    if wr >  0.00:                  return 0.75
    return 0.5


# ══════════════════════════════════════════════════════════════
#  MONTHLY SETTLEMENT
# ══════════════════════════════════════════════════════════════
def check_month_end():
    global monthly_profit, current_month, trading_capital
    global total_income, total_compounded

    now_month = datetime.now().month
    if now_month == current_month:
        return

    log("=" * 55)
    log(f"📅 MONTH END SETTLEMENT")
    log(f"   Monthly profit: ${monthly_profit:.2f}")

    if monthly_profit >= MONTHLY_INCOME:
        compound_amount = monthly_profit - MONTHLY_INCOME
        income_amount   = MONTHLY_INCOME
        log(f"   💵 Your income:    ${income_amount:.2f} — WITHDRAW THIS!")
        log(f"   📈 Compounded:     ${compound_amount:.2f} added to capital")
        trading_capital  += compound_amount
        total_income     += income_amount
        total_compounded += compound_amount
        log(f"   💼 New capital:    ${trading_capital:.2f}")
    else:
        log(f"   ⚠️  Below $300 target this month (${monthly_profit:.2f})")
        log(f"   No income withdrawn — all stays in capital")
        trading_capital  += monthly_profit
        total_compounded += monthly_profit

    log(f"   Total income earned: ${total_income:.2f}")
    log(f"   Total compounded:    ${total_compounded:.2f}")
    log("=" * 55)

    monthly_profit = 0.0
    current_month  = now_month
    save_persist()

# ══════════════════════════════════════════════════════════════
#  DAILY RESET
# ══════════════════════════════════════════════════════════════
def check_day_reset():
    global daily_profit, today
    if date.today() != today:
        status = "✅ GOAL HIT" if daily_profit >= DAILY_TARGET else "⚠️  below target"
        log(f"📅 Day ended — Profit: ${daily_profit:.2f} {status}")
        daily_profit = 0.0
        today = date.today()
    check_month_end()

# ══════════════════════════════════════════════════════════════
#  TRADE SIZE — scales with capital, uses exchange minimum
# ══════════════════════════════════════════════════════════════
def rebalance_trade_sizes():
    """
    Recalculate trade_usd for each token every 2 hours and after each sell.
    Reads the module-level usd_bal set by run_bot().

    Scoring per token (higher = more allocation):
      - Volume score   : 24h quote volume from exchange (liquidity)
      - Volatility     : recent ATR% from price_history (inverse — more volatile = less)
      - Win rate       : historical win rate from journal (direct)

    Total deployable = 90% of usd_bal, distributed proportionally.
    Clamped to [min_order, 40% of usd_bal] per token.
    """
    global usd_bal
    tradeable = [s for s in TOKENS if s not in ANALYSIS_ONLY]
    if not tradeable:
        return

    # ── Fetch 24h volume from exchange ───────────────────────
    volumes = {}
    try:
        data = requests.get(f"{EX.BASE_URL}/api/v3/ticker/24hr", timeout=10).json() \
               if hasattr(EX, 'BASE_URL') and 'binance' in EX.BASE_URL.lower() \
               else []
        lookup = {item["symbol"]: float(item.get("quoteVolume", 0)) for item in data} \
                 if isinstance(data, list) else {}
        for sym in tradeable:
            pair = TOKENS[sym].upper()
            volumes[sym] = lookup.get(pair, 0)
    except Exception:
        pass

    # ── Score each token ──────────────────────────────────────
    scores = {}
    for sym in tradeable:
        prices = price_history.get(sym, [])

        # ── Oscillation frequency: how many 2%+ moves in last 100 bars ──────────────
        # We scan the 1-minute candle history for windows where price moved >=2%
        # from a local reference point, alternating direction (up then down or vice versa).
        # More 2%+ swings = more buy/sell opportunities = higher allocation priority.
        #
        # Algorithm: walk the price series and track a "reference" price.
        # Each time price moves 2%+ from the reference in either direction, count it
        # as one swing and reset the reference to the current price.
        # This is similar to ZigZag indicator logic.
        # Asymmetric thresholds:
        #   DIP  threshold = 1% — catch smaller pullbacks as buy entries
        #   BOUNCE threshold = 2% — only count a recovery if it's a strong 2%+ bounce
        #
        # A quality oscillation = price dips ≥1% THEN bounces ≥2%.
        # This filters for tokens that recover strongly after small dips.
        # Three such dip+bounce cycles = near-maximum allocation boost.
        #
        # Pure uptrend (bounce+bounce+bounce) = 0 quality reversals.
        # Pure downtrend (dip+dip+dip)        = 0 quality reversals.
        DIP_THRESHOLD    = 0.01   # 1% — entry trigger
        BOUNCE_THRESHOLD = 0.02   # 2% — recovery required to count
        # Count new quality reversals since the last rebalance (last 5 bars only)
        # and ADD them to the running total in _swing_counts.
        # This way the count is monotonically increasing and never jumps around.
        if len(prices) >= 10:
            new_reversals = 0
            check_window  = list(prices)[-6:]   # last 5 moves
            ref      = check_window[0]
            last_dir = _swing_counts.get(f"_dir_{sym}", 0)
            for p in check_window[1:]:
                if ref <= 0:
                    ref = p
                    continue
                move = (p - ref) / ref
                if move <= -(DIP_THRESHOLD - 1e-9):
                    if last_dir == 1:
                        new_reversals += 1
                    last_dir = -1
                    ref = p
                elif move >= (BOUNCE_THRESHOLD - 1e-9):
                    if last_dir == -1:
                        new_reversals += 1
                    last_dir = 1
                    ref = p
            _swing_counts[f"_dir_{sym}"] = last_dir   # persist direction state
            _swing_counts[sym] = _swing_counts.get(sym, 0) + new_reversals
            freq_score = 1.0 + min(_swing_counts[sym], 6) / 6.0
        else:
            freq_score = 1.0
            if sym not in _swing_counts:
                _swing_counts[sym] = 0

        # ── Volatility: ATR% over last 20 candles (lower = safer = more allocation) ──
        if len(prices) >= 20:
            diffs   = [abs(prices[i] - prices[i-1]) / prices[i-1] * 100
                       for i in range(1, min(20, len(prices))) if prices[i-1] > 0]
            atr_pct = sum(diffs) / len(diffs) if diffs else 1.0
        else:
            atr_pct = {"ETH": 0.15, "XRP": 0.20, "SOL": 0.25, "DOGE": 0.30}.get(sym, 0.20)

        vol_score  = volumes.get(sym, 1.0)
        # Normalize volume to avoid one token dominating
        vol_norm   = min(vol_score, 1e8) / 1e6 + 1.0   # range ~1-100

        # Volatility score: inverse — 1% ATR gets score 1.0, 0.1% gets 10.0
        atr_score  = 1.0 / max(atr_pct, 0.01)

        # Win rate bonus: 50% WR = neutral (1.0x), 80% WR = 1.6x, 30% WR = 0.6x
        wr         = _win_rates.get(sym, 0.5)
        wr_score   = max(0.3, wr * 2.0)

        # Successful-trade count multiplier: more proven wins → more allocation
        # 0 trades → 1.0x, 10 wins → 1.5x, 30+ wins → 2.0x (caps out)
        win_count  = int(_trade_counts.get(sym, 0) * _win_rates.get(sym, 0.5))
        tx_score   = 1.0 + min(win_count, 30) / 30.0

        scores[sym] = vol_norm * atr_score * wr_score * freq_score * tx_score

    # ── Recent 2h performance boost ───────────────────────────
    recent_perf = recent_trade_performance(window_hours=2)
    for sym in tradeable:
        perf_m = recent_performance_multiplier(sym, recent_perf)
        if perf_m != 1.0:
            log(f"  📈 {sym}: recent-perf multiplier {perf_m:.1f}x "
                f"(trades={recent_perf.get(sym,{}).get('trades',0)} "
                f"wr={int(recent_perf.get(sym,{}).get('wins',0)/max(recent_perf.get(sym,{}).get('trades',1),1)*100)}%)")
        scores[sym] = scores[sym] * perf_m

    # ── Apply aggression size multiplier ─────────────────────
    if _aggression_size_m != 1.0:
        for sym in tradeable:
            scores[sym] = scores[sym] * _aggression_size_m

    # ── Allocate proportionally — scale with BTC trend ───────
    # BTC bull: deploy more aggressively (95% of cash, bigger per-token)
    # BTC bear: pull back hard (70% of cash, smaller per-token)
    # BTC neutral/unknown: default (90%)
    mkt = combined_market_signal()
    deploy_pct = {"bull": 0.95, "neutral": 0.90, "bear": 0.70, "crash": 0.50}.get(mkt, 0.90)
    total_score    = sum(scores.values()) or 1.0
    deployable     = usd_bal * deploy_pct
    min_trade      = 10.0                    # Binance minimum
    max_per_token  = usd_bal * 0.30          # no single trade > 30% of total capital

    # ── Apply sizes and log ranking ──────────────────────────
    ranked = sorted(tradeable, key=lambda s: -scores[s])
    changed = []
    for sym in tradeable:
        raw_size = (scores[sym] / total_score) * deployable
        size     = round(max(min_trade, min(raw_size, max_per_token)), 2)
        old_size = TOKEN_SETTINGS[sym].get("trade_usd", 0)
        TOKEN_SETTINGS[sym]["trade_usd"] = size
        if abs(size - old_size) >= 1.0:
            changed.append(sym)

    # Always log the ranked breakdown so you can see why each token got its allocation
    rank_str = "  ".join(
        f"#{i+1} {s}:${TOKEN_SETTINGS[s]['trade_usd']:.0f}"
        f"(swings={_swing_counts.get(s,0)} wr={int(_win_rates.get(s,0.5)*100)}%)"
        for i, s in enumerate(ranked)
    )
    if changed:
        log(f"  ⚖️  Allocation rebalanced → {rank_str}")
    else:
        log(f"  ⚖️  Allocation unchanged  → {rank_str}")


def trade_size(symbol):
    """
    Return current trade size for symbol.

    v4.9.14: uses CapitalManager (_CM) for dynamic streak-based sizing.
      - Rank 1/2/3 tokens compound up on each win (×1.25/×1.15/×1.10)
      - Per-token cap: 40% of deployable cash
      - Global streak budget: 60% of deployable across all streaks
      - Streak clock resets after 3h, daily target, or crash signal
      - Falls back to TOKEN_SETTINGS if _CM raises an exception

    Still capped at risk-profile trade_usd_cap (LOW=$40 MED=$75 HIGH=$100).
    Still floored at exchange minimum ($20).
    """
    pair      = TOKENS[symbol]
    min_trade = max(EX.min_order_usd(pair), 20.0)   # hard floor: never buy less than $20
    usd_cap   = _active_rp["trade_usd_cap"]          # v4.9.13: LOW=$40 MED=$75 HIGH=$100

    # v4.9.14 — dynamic size from capital_manager
    try:
        cm_size       = _CM.get_trade_size(
            symbol, usd_bal, daily_profit,
            combined_market_signal(), _market_pulse,
        )
        rebalancer_sz = TOKEN_SETTINGS[symbol].get("trade_usd", 20.0)
        # Take the higher of CM (streak compounding) and rebalancer allocation
        # so both systems coexist: rebalancer sets the baseline, CM can compound above it
        size = max(cm_size, rebalancer_sz)
    except Exception as _cm_e:
        log(f"  ⚠️  capital_manager trade_size error for {symbol}: {_cm_e}", "WARN")
        size = TOKEN_SETTINGS[symbol].get("trade_usd", 20.0)

    return round(max(min_trade, min(size, usd_cap)), 2)

# ══════════════════════════════════════════════════════════════
#  MARKET PULSE DETECTOR (v4.9.8)
# ══════════════════════════════════════════════════════════════

def _update_market_pulse(prices_now: dict, prev_prices: dict) -> None:
    """
    v4.9.8 — Market Pulse Detector.

    Called each main-loop cycle (before _prev_prices is overwritten) to compare
    prices_now vs prev_prices for all TRADEABLE_SYMBOLS and advance the state machine:

      NEUTRAL    → DECLINE if PULSE_DECLINE_PCT% of tokens are falling
      NEUTRAL    → CRASH   if PULSE_CRASH_PCT% of tokens are falling
      DECLINE    → CRASH   if PULSE_CRASH_PCT% of tokens are falling
      CRASH/DECLINE → STABILIZED after PULSE_FLAT_CONFIRMS consecutive flat ticks (~30 min)
      STABILIZED  → NEUTRAL after PULSE_RECOVERY_CONFIRMS consecutive rising ticks

    "Falling" = moved < -PULSE_FLAT_THRESHOLD_PCT% vs previous cycle.
    "Rising"  = moved > +PULSE_FLAT_THRESHOLD_PCT% vs previous cycle.
    Otherwise the token is "flat" (holding the floor).

    Side effects: writes _market_pulse in-place. No exchange calls. No sell-logic changes.
    """
    global _market_pulse

    if not prev_prices:
        return   # first cycle — no comparison data yet

    falling = rising = counted = 0
    for sym in TRADEABLE_SYMBOLS:
        prev = prev_prices.get(sym)
        now  = prices_now.get(sym)
        if not prev or not now or prev == 0:
            continue
        pct = (now - prev) / prev * 100
        counted += 1
        if pct < -PULSE_FLAT_THRESHOLD_PCT:
            falling += 1
        elif pct > PULSE_FLAT_THRESHOLD_PCT:
            rising += 1

    if counted == 0:
        return

    falling_pct = falling / counted * 100
    rising_pct  = rising  / counted * 100
    state = _market_pulse["state"]

    # ── 1. CRASH — highest priority, overrides all other transitions ──────────
    if falling_pct >= PULSE_CRASH_PCT:
        if state != "CRASH":
            log(f"  🚨 MARKET CRASH — {falling_pct:.0f}% of tokens falling. Hard buy block.", "WARN")
        _market_pulse.update({
            "state":          "CRASH",
            "flat_count":     0,
            "recovery_count": 0,
            "dip_buy_count":  0,   # reset quota so next unlock is fresh
        })
        return

    # ── 2. DECLINE ────────────────────────────────────────────────────────────
    if falling_pct >= PULSE_DECLINE_PCT:
        if state not in ("CRASH", "DECLINE"):
            log(f"  📉 MARKET DECLINE — {falling_pct:.0f}% of tokens falling. Buys blocked.", "WARN")
        # Don't downgrade CRASH → DECLINE until the floor confirms (handled via flat ticks)
        if state != "CRASH":
            _market_pulse["state"] = "DECLINE"
        _market_pulse["flat_count"]     = 0
        _market_pulse["recovery_count"] = 0
        return

    # ── 3. STABILIZATION — only from CRASH or DECLINE ────────────────────────
    if state in ("CRASH", "DECLINE"):
        # Neither crash nor decline threshold triggered → floor may be holding flat
        _market_pulse["flat_count"] += 1
        log(f"  🟡 MARKET stabilizing: tick {_market_pulse['flat_count']}/{PULSE_FLAT_CONFIRMS} "
            f"(↓{falling_pct:.0f}% ↑{rising_pct:.0f}% of {counted} tokens)")
        if _market_pulse["flat_count"] >= PULSE_FLAT_CONFIRMS:
            log(
                f"  ✅ MARKET STABILIZED — {PULSE_FLAT_CONFIRMS}-tick floor confirmed. "
                f"Dip-buy gate open: max {PULSE_DIP_BUY_MAX} buys at {int(PULSE_DIP_BUY_SIZE_PCT*100)}% size.",
                "INFO",
            )
            _market_pulse["state"]      = "STABILIZED"
            _market_pulse["flat_count"] = 0
        return

    # ── 4. RECOVERY from STABILIZED → NEUTRAL ────────────────────────────────
    if state == "STABILIZED":
        if rising_pct >= PULSE_RECOVERY_PCT:
            _market_pulse["recovery_count"] += 1
            log(f"  📈 MARKET recovery tick {_market_pulse['recovery_count']}/{PULSE_RECOVERY_CONFIRMS} "
                f"(↑{rising_pct:.0f}% of {counted} tokens)")
            if _market_pulse["recovery_count"] >= PULSE_RECOVERY_CONFIRMS:
                log(f"  🟢 MARKET NEUTRAL — recovery confirmed. Full buy mode restored.", "INFO")
                _market_pulse["state"]          = "NEUTRAL"
                _market_pulse["recovery_count"] = 0
                _market_pulse["dip_buy_count"]  = 0
        else:
            _market_pulse["recovery_count"] = 0
        return

    # ── NEUTRAL — reset counters defensively ─────────────────────────────────
    _market_pulse["flat_count"]     = 0
    _market_pulse["recovery_count"] = 0


def _pulse_size_factor() -> float:
    """
    v4.9.8: Return buy-size multiplier based on Market Pulse state.
    Returns PULSE_DIP_BUY_SIZE_PCT (0.70) during the post-stabilization
    dip-buy window (first PULSE_DIP_BUY_MAX buys). Otherwise 1.0.
    """
    if (_market_pulse["state"] == "STABILIZED"
            and _market_pulse["dip_buy_count"] < PULSE_DIP_BUY_MAX):
        return PULSE_DIP_BUY_SIZE_PCT
    return 1.0


# ══════════════════════════════════════════════════════════════
#  STRATEGY — should_buy / should_sell
# ══════════════════════════════════════════════════════════════
def _portfolio_total(current_prices=None):
    """Estimate total wallet value: USD balance + all open positions at current price."""
    total = 0.0
    for sym, pos in positions.items():
        p = (current_prices or {}).get(sym) or (price_history[sym][-1] if price_history.get(sym) else pos["buy_price"])
        total += pos["qty"] * p
    return total   # caller adds usd_bal


def _is_price_stabilizing(symbol, mkt=None, rsi=None, volumes=None):
    """
    v4.9.11 — 4-state momentum check: where is this coin relative to its recent floor?

    Splits the last 3 hours of price_history[symbol] into two 90-min windows:
      Window A (older): candles from 3h ago → 1.5h ago
      Window B (recent): candles from 1.5h ago → now

    Returns (state: str, reason: str) where state is one of:
      STILL_FALLING  — avg_B dropped more than stabilize_pct below avg_A
      AT_BOTTOM      — avg_B >= avg_A (price flat or ticking up)
      STABILIZED     — price recovered 0% to bounce_top_pct above recent low
      MISSED_BOTTOM  — recovery > bounce_top_pct from recent low AND no bull run

    Bull run override for MISSED_BOTTOM — allows if ALL true:
      mkt == "bull"  AND  volume > 0  AND  rsi <= 70

    Thresholds from _RISK_PARAMS (risk-mode-aware):
      stabilize_pct  — 0.003/0.005/0.007 for LOW/MED/HIGH
      bounce_top_pct — 0.025/0.035/0.050 for LOW/MED/HIGH

    Edge cases:
      - Not enough history (< 180 candles) → STABILIZED (no data to block on)
      - avg_A = 0 (degenerate) → STABILIZED
    """
    stabilize_pct  = _active_rp.get("stabilize_pct",  DCA_STABILIZE_PCT)
    bounce_top_pct = _active_rp.get("bounce_top_pct", 0.035)

    prices = price_history.get(symbol, [])
    needed = DCA_STABILIZE_WINDOW * 2
    if len(prices) < needed:
        return "STABILIZED", f"insufficient history ({len(prices)}<{needed} candles) — allowing buy"
    window_a = prices[-(needed):-(DCA_STABILIZE_WINDOW)]   # older half
    window_b = prices[-(DCA_STABILIZE_WINDOW):]            # recent half
    avg_a = sum(window_a) / len(window_a)
    avg_b = sum(window_b) / len(window_b)
    if avg_a <= 0:
        return "STABILIZED", "avg_A=0 (degenerate) — allowing buy"

    drop = (avg_a - avg_b) / avg_a   # positive = price fell from A→B

    # State 1: STILL_FALLING
    if drop > stabilize_pct + 1e-9:
        return "STILL_FALLING", (
            f"price still falling: avg_A=${avg_a:.4f} avg_B=${avg_b:.4f} "
            f"drop={drop*100:.2f}%>{stabilize_pct*100:.1f}% — waiting for floor"
        )

    # State 2: AT_BOTTOM (flat or ticking up — drop <= 0)
    if drop <= 0:
        return "AT_BOTTOM", (
            f"price at bottom/ticking up: avg_A=${avg_a:.4f} avg_B=${avg_b:.4f} "
            f"change={-drop*100:.2f}% up from A"
        )

    # Small positive drop — check bounce magnitude from recent low
    recent_low = min(prices[-(needed):])
    recovery_pct = (avg_b - recent_low) / recent_low if recent_low > 0 else 0.0

    # State 3: STABILIZED (small bounce — ideal entry)
    if recovery_pct <= bounce_top_pct + 1e-9:
        return "STABILIZED", (
            f"price stabilized: avg_A=${avg_a:.4f} avg_B=${avg_b:.4f} "
            f"drop={drop*100:.2f}% low=${recent_low:.4f} recovery={recovery_pct*100:.2f}%<={bounce_top_pct*100:.1f}%"
        )

    # State 4: MISSED_BOTTOM — check bull run override
    is_bull_run = False
    if mkt == "bull":
        sym_vol    = (volumes or {}).get(symbol, None)
        has_volume = (sym_vol is None) or (sym_vol > 0)
        rsi_ok     = (rsi is None) or (rsi <= 70)
        is_bull_run = has_volume and rsi_ok

    if is_bull_run:
        return "STABILIZED", (
            f"MISSED_BOTTOM overridden — bull run: avg_B=${avg_b:.4f} "
            f"recovery={recovery_pct*100:.2f}%>{bounce_top_pct*100:.1f}% "
            f"mkt={mkt} RSI={rsi} — allowing momentum continuation"
        )

    return "MISSED_BOTTOM", (
        f"boat sailed: avg_A=${avg_a:.4f} avg_B=${avg_b:.4f} "
        f"recovery={recovery_pct*100:.2f}%>{bounce_top_pct*100:.1f}% from low=${recent_low:.4f} "
        f"[mkt={mkt} rsi={rsi}] — entry too late"
    )


def _should_dca(symbol, price, rsi, usd_available):
    """
    Smart DCA gate — called when symbol is already in positions.
    Returns (allowed: bool, reason: str).

    Factors checked (all must pass):
      1. Position is down >= DCA_LADDER[dca_count]% from average buy price (escalating)
      2. v4.9.2: Price has stabilized (not still falling) — per-symbol momentum check
      3. Hard cap: max 4 DCAs (DCA#5+ always blocked)
      4. RSI is genuinely oversold → score >= DCA_SCORE_MIN (RSI < 30)
      5. This token's current value < DCA_MAX_TOKEN_PCT% of total wallet
      6. Enough USD to place a minimum trade ($10)
      7. Knife must NOT be active (checked in should_buy before this is called)
      8. BTC signal must not be bear/crash (checked in should_buy before this)
    """
    pos       = positions.get(symbol)
    if not pos:
        return False, "no position"

    dca_done  = pos.get("dca_count", 0)
    # Hard cap — driven by risk mode (LOW=2, MEDIUM/HIGH=4)
    _max_dca    = _active_rp["max_dca"]
    _dca_ladder = _active_rp["dca_ladder"]
    if dca_done >= _max_dca:
        return False, f"max DCA reached ({dca_done}/{_max_dca}) [{read_risk_mode()} mode]"
    if dca_done >= len(_dca_ladder):
        return False, f"DCA ladder exhausted ({dca_done} steps, mode={read_risk_mode()})"

    required  = _dca_ladder[dca_done]
    avg_buy   = pos["buy_price"]
    drop_pct  = round((avg_buy - price) / avg_buy * 100, 2) if avg_buy > 0 else 0

    if drop_pct < required:
        return False, f"drop {drop_pct:.2f}% < {required}% (DCA#{dca_done+1} threshold)"

    # v4.9.11: per-symbol stabilization check — only STILL_FALLING blocks DCA
    # MISSED_BOTTOM does NOT block DCAs — averaging down is the whole point.
    _stab_state, _stab_reason = _is_price_stabilizing(symbol)
    if _stab_state == "STILL_FALLING":
        return False, f"DCA deferred — {_stab_reason}"

    # RSI-based score: must be genuinely oversold
    if rsi < 5.0:
        return False, f"RSI={rsi:.1f} too extreme (data artifact)"
    if rsi < 15:   score = 80
    elif rsi < 20: score = 70
    elif rsi < 30: score = 55
    elif rsi < 40: score = 35
    else:          score = 15
    if score < DCA_SCORE_MIN:
        return False, f"score {score} < {DCA_SCORE_MIN} (RSI={rsi:.1f} not oversold enough)"

    # Concentration check — don't pile too much into one token
    token_val  = pos["qty"] * price
    port_total = _portfolio_total() + usd_available
    token_pct  = token_val / port_total * 100 if port_total > 0 else 100.0
    _dca_max_pct = _active_rp["dca_max_token_pct"]   # LOW=25% MED=35% HIGH=40%
    if token_pct >= _dca_max_pct:
        return False, f"token already {token_pct:.1f}% of wallet (max {_dca_max_pct}% in {read_risk_mode()} mode)"

    if usd_available < 10.0:
        return False, f"insufficient USD ${usd_available:.2f}"

    dca_num = dca_done + 1
    return True, (f"DCA#{dca_num} drop={drop_pct:.2f}%>={required}% RSI={rsi:.1f} "
                  f"score={score} token={token_pct:.1f}%")


def should_buy(symbol, price):
    if symbol in ANALYSIS_ONLY:
        return False  # BTC/ETH: analysis only — never traded

    # ── Spike sell cooldown gate (v4.9.6) ─────────────────────────────────────
    # Block re-buy after a spike_trail sell for the risk-scaled cooldown period.
    # Prevents chasing a token that just had a spike reversal.
    if symbol in _spike_sell_cooldown:
        _cd_remaining = _spike_sell_cooldown[symbol] - time.time()
        if _cd_remaining > 0:
            log(f"  ⏳ SPIKE_COOLDOWN {symbol}: {_cd_remaining/60:.1f} min remaining — buy blocked")
            return False
        else:
            del _spike_sell_cooldown[symbol]   # cooldown expired, allow re-buy

    # ── General re-buy cooldown gate (v4.9.9 Bug 3) ──────────────────────────
    # Block fresh re-entry for 1-3h after any sell to prevent chasing the rally.
    # Pattern we saw: time_force_sell fired at 1.5% → bot immediately rebought
    # the same token 1 minute later at a higher price → underwater position.
    # crash_stoploss sells are exempt (we set no cooldown for those).
    if symbol in _rebuy_cooldown:
        _rbc_remaining = _rebuy_cooldown[symbol] - time.time()
        if _rbc_remaining > 0:
            log(f"  ⏳ REBUY_COOLDOWN {symbol}: {_rbc_remaining/3600:.1f}h remaining — buy blocked")
            return False
        else:
            del _rebuy_cooldown[symbol]   # cooldown expired, allow re-buy

    # ── Market Pulse gate (v4.9.8) ────────────────────────────────────────────
    # Block all new buys during correlated market decline or crash.
    # STABILIZED state is allowed through (size capped via _pulse_size_factor in main loop).
    _pulse_state = _market_pulse["state"]
    if _pulse_state in ("CRASH", "DECLINE"):
        log(f"  🚫 MARKET_PULSE {_pulse_state} — buy blocked for {symbol}")
        return False

    is_dca = symbol in positions        # True → adding to existing position
    if not is_dca and len(positions) >= MAX_OPEN_TRADES:
        return False
    if btc_crashing():
        return False
    if _stale_prices:
        return False

    prices  = price_history[symbol]
    volumes = volume_history[symbol]
    if len(prices) < 30:
        return False

    rsi = compute_rsi(prices)
    if rsi < 5.0:
        return False
    if rsi == 50.0 and len(prices) < 30:
        return False
    high  = recent_high(prices)
    trend = is_uptrend(prices)

    mkt = combined_market_signal()   # primary market context

    # Hard crash — block everything
    if mkt == "crash":
        return False

    # ── Signal 2: Stop-loss cooldown ──────────────────────────────────────
    # After a crash stop-loss exit, block re-entry on the same token for
    # STOPLOSS_COOLDOWN_SECS (30 min). Prevents repeated dead-cat bounce
    # losses in a sustained bear run.
    cooldown_expiry = _stoploss_cooldown.get(symbol, 0)
    if cooldown_expiry and time.time() < cooldown_expiry:
        remaining = int(cooldown_expiry - time.time()) // 60
        log(f"  ⏳ {symbol} — stop-loss cooldown active ({remaining}m left) — skipping buy")
        return False

    # ── Signal 3: ML-exit re-entry guard (v4.8.4) ─────────────────────────
    # If ML triggered the sell (ml_sell), ML must approve re-entry.
    # Rationale: we trusted ML to exit — signals alone cannot override that
    # decision. ML vote=BUY lifts the cooldown early; HOLD/SELL/None keeps
    # it active. After 15 min the cooldown expires and normal eval resumes.
    if bot_ml.in_post_ml_cooldown(symbol):
        # Get current ML vote for this symbol
        _ml_vote_now = None
        try:
            _ml_vote_now = bot_ml.predict(symbol,
                price_history.get(symbol, []),
                volume_history.get(symbol, []))
        except Exception:
            pass
        if _ml_vote_now == "BUY":
            # ML has flipped — lift the cooldown early and allow normal eval
            bot_ml.clear_post_ml_sell(symbol)
            log(f"  ✅ {symbol} — ML flipped to BUY, ml_sell cooldown lifted early")
        else:
            log(f"  ⏳ {symbol} — ml_sell cooldown active "
                f"(ml_vote={_ml_vote_now}) — re-entry blocked")
            return False

    # BTC overbought guard (RSI > 78) — don't buy into a parabolic move
    btc_prices = price_history.get("BTC", [])
    btc_rsi    = compute_rsi(btc_prices) if len(btc_prices) >= 15 else 50
    if btc_rsi > 78:
        log(f"  🚫 BUY BLOCKED {symbol}: BTC RSI={btc_rsi:.1f} > 78 — parabolic BTC, don't chase")
        return False

    # ── GATE: RSI value at entry (v4.4.0, relaxed in Greed v4.7.9) ───────────────
    # Data proof: RSI > 65 at entry → 24.7% win rate, -0.31% avg 6h gain.
    # In Fear/Neutral this hard block stays — RSI>65 entries are losers.
    # In Greed (F&G ≥ 60): trending tokens regularly run RSI 65–72 without
    # reversing. Raising the gate to 72 in Greed captures these momentum moves
    # while still blocking genuinely overbought entries (RSI > 72).
    # v2 (per-token thresholds like XRP:75, ADA:68) deferred until more data.
    _fg_now    = _fear_greed_cache["value"]
    _rsi_gate  = 72 if _fg_now >= 60 else 65
    if rsi > _rsi_gate:
        log(f"  🚫 BUY BLOCKED {symbol}: RSI={rsi:.1f} > {_rsi_gate} — overbought entry "
            f"(F&G={_fg_now} {'Greed gate' if _fg_now >= 60 else 'standard gate'}, "
            f"data: RSI>65 = 24.7% win rate, -0.31% avg gain)")
        return False

    # ── GATE: BTC 1h dump (v4.4.0) ────────────────────────────────────────────
    # If BTC dropped > 1.5% in the last 60 bars (1-min candles = ~1h),
    # altcoins follow down immediately. Win rate drops to ~7% in this window.
    # btc_history holds 1-min BTC candles from btc_momentum tracking.
    if len(btc_history) >= 60:
        btc_1h_start = btc_history[-60]
        btc_1h_now   = btc_history[-1]
        btc_1h_chg   = (btc_1h_now - btc_1h_start) / btc_1h_start * 100 if btc_1h_start > 0 else 0
        if btc_1h_chg < -1.5:
            log(f"  🚫 BUY BLOCKED {symbol}: BTC dropped {btc_1h_chg:.1f}% in last 1h "
                f"(data: BTC 1h dump >1.5% = ~7% win rate on alts)")
            return False

    # ── v4.9.19: Model Only Mode — ML as sole buy decision-maker ──────────────
    # Placed HERE (after B10, before B11 score_hold gate) so that score_hold
    # never kills model_only tokens with scores 20–51.
    # Bug fixed: in v4.9.18 this block was AFTER score_hold (B11), which ran first
    # and returned False for any token scoring < 45 — so MODEL_ONLY never fired.
    # Hard gates B1–B10 (BTC crash, cooldowns, Market Pulse, BTC RSI, etc.) still apply.
    # Score floor: 20 (not 0) — tokens below 20 blocked even in model_only.
    # DCA exempt: model_only only fires on fresh buys (not is_dca).
    # Accuracy must be >= min_accuracy from model_only_config.json; below → fall through.
    if not is_dca and read_model_only_mode():
        _mo_cfg  = read_model_only_config()
        _mo_min  = _mo_cfg["min_accuracy"]
        # v4.9.19 fix: ml_accuracy is assigned later in should_buy() (after ml_predict).
        # Fetch it inline here so model_only block is self-contained and order-independent.
        # v4.9.26: prefer buy_precision over overall accuracy.
        # Overall accuracy craters below 0.55 with balanced training even when
        # buy_precision is meaningful (FLOW=58.7%, KAVA=46.8%, UNI=31.7%).
        # Fall back to get_accuracy() if buy_precision not in pkl (older models).
        # Normalize _mo_min: UI stores as integer % (e.g. 40), tests pass decimal (e.g. 0.70)
        if _mo_min > 1.0:
            _mo_min = _mo_min / 100.0
        _mo_acc  = bot_ml.get_buy_precision(symbol) or bot_ml.get_accuracy(symbol)
        _acc_ok  = _mo_acc is not None and _mo_acc >= _mo_min
        if _acc_ok:
            # v4.9.31: removed sig_score < 20 gate — MODEL_ONLY means ML decides, not signals.py
            # v4.9.27 fix: predict() returns 1 consensus vote (not 3 separate votes).
            # get_ensemble_votes() returns {'ensemble': 'BUY'} — 1 entry always.
            # Counting >= 2 was impossible. Use predict() return value directly.
            _ml_result = bot_ml.predict(symbol, prices, volumes)
            _ens_v     = [_ml_result] if _ml_result else []
            _buy_votes = 1 if _ml_result == "BUY" else 0
            _mo_indic  = {"is_dca": is_dca, "len_prices": len(prices), "rsi": rsi,
                          "btc_rsi": btc_rsi, "mkt": mkt, "is_knife": False,
                          "ml_accuracy": _mo_acc, "model_only": True,
                          "model_only_min_acc": _mo_min}
            if _buy_votes >= 1:
                log(f"  🤖 MODEL_ONLY BUY {symbol}: {_buy_votes}/3 BUY "
                    f"acc={_mo_acc*100:.0f}% {_ens_v}")
                log_decision_data(symbol, price, "BUY",
                    f"MODEL_ONLY: {_buy_votes}/3 BUY {_ens_v} acc={_mo_acc*100:.0f}%",
                    indicators=_mo_indic)
                _mld_buy_ctx.clear()
                _mld_buy_ctx.update({"log_id": str(_uuid.uuid4()).replace("-","")[:12],
                                     "symbol": symbol, "price": price,
                                     "reason": f"MODEL_ONLY: {_buy_votes}/3 BUY acc={_mo_acc*100:.0f}%",
                                     "indicators": _mo_indic})
                return True
            else:
                log(f"  🚫 MODEL_ONLY BLOCK {symbol}: {_buy_votes}/3 BUY votes — "
                    f"insufficient consensus {_ens_v} acc={_mo_acc*100:.0f}%")
                log_decision_data(symbol, price, "SKIP",
                    f"MODEL_ONLY_BLOCK: {_buy_votes}/3 BUY {_ens_v} acc={_mo_acc*100:.0f}%",
                    indicators=_mo_indic)
                try:
                    _sk_id = str(_uuid.uuid4()).replace("-","")[:12]
                    MLD.insert_skip(_sk_id, symbol, price,
                                    f"MODEL_ONLY_BLOCK: {_buy_votes}/3 BUY", _mo_indic,
                                    **bot_ml.get_last_votes(symbol))
                    MLD.add_pending_skip(_sk_id, symbol, price)
                except Exception as _me:
                    log(f"  ⚠️  model_only skip log error: {_me}", "WARN")
                return False
        else:
            _acc_str2 = f"{_mo_acc*100:.0f}%" if _mo_acc is not None else "n/a"
            log(f"  ⚠️  MODEL_ONLY: {symbol} accuracy {_acc_str2} < "
                f"{_mo_min*100:.0f}% threshold — falling back to signal path")

    # v4.9.31: score_hold pre-buy gate removed.
    # Churn loop is already prevented by _rebuy_cooldown (1-3h after any sell),
    # _spike_sell_cooldown, and bot_ml.in_post_ml_cooldown. No need to run
    # the old signal engine (SIG.score_hold) as an extra gate here.

    # v4.9.2: portfolio-wide underwater gate REMOVED.
    # Replaced by per-symbol price stabilization check inside _should_dca().
    # Rationale: blocking ALL coins because one coin is red was too blunt —
    # e.g. RENDER falling should never block a SOL buy signal.
    # The new check defers DCA only for the specific coin that is still falling.

    # ── Falling knife check ────────────────────────────────────────────────
    # RSI < 20 bypass: deeply oversold skips the knife check ONLY when BTC
    # is neutral/bull — in a bear market even RSI<20 bounces usually fail.
    # Signal 1: if BTC is bearish, RSI<20 bypass is suppressed.
    is_knife, knife_reason = detect_falling_knife(prices)
    if is_knife:
        btc_is_bearish = mkt in ("bear", "crash")
        if rsi >= 20 or btc_is_bearish:
            log(f"  🔪 {symbol} — falling knife blocked ({knife_reason}"
                + (" + BTC bearish" if btc_is_bearish else "") + ")")
            log_decision_data(symbol, price, "HOLD", f"KNIFE: {knife_reason}",
                indicators={"is_dca": is_dca, "len_prices": len(prices), "rsi": rsi,
                            "btc_rsi": btc_rsi, "mkt": mkt, "is_knife": True,
                            "knife_reason": knife_reason})
            return False
        # rsi < 20 AND BTC neutral/bull — allow the deeply oversold bypass
        log(f"  ⚡ {symbol} — knife detected but RSI={rsi:.1f}<20 + BTC={mkt} → oversold bypass")

    # ── Smart DCA gate ─────────────────────────────────────────────────────
    # If already holding this token, run the DCA factor check instead of
    # blocking outright. All the hard guards above (crash, knife, cooldown,
    # BTC overbought) still apply — the DCA path just replaces the old hard
    # "if symbol in positions: return False" block.
    if is_dca:
        ok, dca_reason = _should_dca(symbol, price, rsi, usd_bal)
        if not ok:
            log(f"  ↩️  {symbol} — DCA blocked: {dca_reason}")
            return False
        log(f"  ➕ {symbol} — DCA conditions met: {dca_reason}")

    # ── Fresh-buy price stabilization check (v4.9.11) ─────────────────────────
    # 4-state gate: STILL_FALLING and MISSED_BOTTOM block fresh buys.
    # Bull run override built into _is_price_stabilizing() — MISSED_BOTTOM allowed
    # when BTC=bull + volume present + RSI<=70 (genuine momentum continuation).
    if not is_dca:
        _stab_state, _stab_reason = _is_price_stabilizing(symbol, mkt=mkt, rsi=rsi, volumes=volumes)
        if _stab_state in ("STILL_FALLING", "MISSED_BOTTOM"):
            log(f"  🚫 STAB_BLOCK {symbol} [{_stab_state}] — {_stab_reason}")
            return False
        log(f"  ✅ STAB_OK {symbol} [{_stab_state}] — {_stab_reason}")

    # v4.9.16: 9-day high gate — block fresh buys near top of recent range (DCA exempt)
    if not is_dca:
        _9d_bars = 9 * 24 * 60   # 12,960 one-minute bars
        _ph = price_history.get(symbol, [])
        if len(_ph) >= 60:
            _window   = _ph[-_9d_bars:] if len(_ph) >= _9d_bars else _ph
            _high_9d  = max(_window)
            _dist_from_high = (price - _high_9d) / _high_9d
            _block_pct = _active_rp.get("dist_high_block_pct", 0.05)
            if _dist_from_high > -_block_pct:
                log(f"  🚫 9D_HIGH_BLOCK {symbol}: price within {abs(_dist_from_high)*100:.1f}% "
                    f"of 9d high (block threshold={_block_pct*100:.0f}%)")
                log_decision_data(symbol, price, "SKIP",
                    f"9D_HIGH_BLOCK: dist={_dist_from_high:.4f} threshold={_block_pct}",
                    indicators={"is_dca": is_dca, "len_prices": len(prices), "rsi": rsi,
                                "btc_rsi": btc_rsi, "mkt": mkt, "is_knife": is_knife})
                return False

    ml_vote = ml_predict(symbol, prices, volumes)

    # ── v4.9.15: ML Ensemble Veto — 2+ SELL models block fresh buy ────────────
    # Applies regardless of ML accuracy tier. Proven: Sep 5 22:36 — all 3 models
    # voted SELL (acc=47%, ignored), signal-only path bought, price dropped 3.5%.
    # DCA excluded — DCA has its own path with separate risk logic.
    if not is_dca:
        _ens_votes = list(bot_ml.get_ensemble_votes(symbol).values())
        _sell_votes = _ens_votes.count("SELL")
        if _sell_votes >= 1:
            log(f"  🚫 ML_ENSEMBLE_VETO {symbol}: {_sell_votes}/3 models voted SELL "
                f"{_ens_votes} — buy blocked")
            log_decision_data(symbol, price, "SKIP",
                f"ML_ENSEMBLE_VETO: {_sell_votes}/3 SELL {_ens_votes} mkt={mkt} rsi={rsi:.1f}",
                indicators={"is_dca": is_dca, "len_prices": len(prices), "rsi": rsi,
                            "btc_rsi": btc_rsi, "mkt": mkt, "is_knife": is_knife,
                            "ml_vote": ml_vote, "ml_accuracy": None,
                            "ml_trusted": False, "ml_semi": False, "ml_ignored": True,
                            "ensemble_votes": str(_ens_votes), "sell_vote_count": _sell_votes})
            return False

    # ── Order book + trade flow signals ───────────────────────────────────────
    # Call exchange for live microstructure data. Non-blocking: any failure
    # returns neutral values and does NOT block the buy decision.
    ob_imbalance  = 0.5   # 0=all asks, 1=all bids; >0.55 = buy pressure
    flow_ratio    = 0.5   # fraction of volume that is taker buys; >0.55 = buying
    ob_note       = ""
    try:
        pair_name = EX.pair(symbol)
        ob  = EX.get_order_book(pair_name, depth=20)
        tf  = EX.get_trade_flow(pair_name, window_minutes=5)
        if ob:
            ob_imbalance = ob.get("imbalance", 0.5)
        if tf:
            flow_ratio = tf.get("buy_sell_ratio", 0.5)
        ob_note = f" ob={ob_imbalance:.2f} flow={flow_ratio:.2f}"
    except Exception:
        pass   # exchange call failed — proceed with neutral values

    # ── Cross-exchange signal ──────────────────────────────────────────────────
    cx_signal = "neutral"
    cx_note   = ""
    try:
        from exchanges.aggregator import get_signals as cx_get_signals
        cx = cx_get_signals(symbol, primary_price=price)
        cx_signal = cx.get("signal", "neutral")
        if cx_signal != "neutral":
            cx_note = f" cx={cx_signal}"
    except Exception:
        pass

    # ── ML readiness check ────────────────────────────────────────────────────
    # v4.9.31 — accuracy tiers removed. 3-model voting is the trust mechanism.
    # ML always decides. Only fall back to signals if predict() returns None (no pkl).
    ml_accuracy = bot_ml.get_accuracy(symbol)   # for logging only
    acc_note    = f" acc={ml_accuracy*100:.0f}%" if ml_accuracy is not None else " acc=?"

    # ── v4.6.0: Build common ML indicator context for insert_buy / insert_skip ─
    # All 68 columns captured at decision time. NULLs for values not computed
    # in should_buy() (e.g. MACD, BB). Those come from signals.py internals
    # and will be wired when score_buy() exposes component breakdown.
    _btc_now = btc_history[-1] if btc_history else None
    _eth_now = price_history.get("ETH", [None])[-1] if price_history.get("ETH") else None
    _fg_val  = _fear_greed_cache.get("value", 50)
    _fg_lab  = _fear_greed_cache.get("label", "")
    _fg_zone = (
        "fear"    if _fg_val < 40 else
        "greed"   if _fg_val > 60 else
        "neutral"
    )
    _n_open   = len(positions)
    _n_uw     = sum(
        1 for _s, _p in positions.items()
        if price_history.get(_s) and price_history[_s]
        and price_history[_s][-1] < _p.get("buy_price", 0)
    )
    _pct_uw   = _n_uw / _n_open if _n_open > 0 else 0.0
    _mld_indic = {
        # ── Price action ──────────────────────────────────────────
        "rsi": rsi,
        "macd_line": None, "macd_signal": None, "macd_hist": None,
        "ema9": None, "ema21": None,
        "ema_cross_val": None,          # filled below if available
        "bb_upper": None, "bb_mid": None, "bb_lower": None,
        "bb_pct": None, "bb_width": None,
        "stoch_rsi": None,
        "vol_signal": None,
        "is_uptrend": 1 if trend else 0,
        "roc5": None, "roc10": None,
        "vwap_pct": None, "atr_pct": None,
        # ── Market context ────────────────────────────────────────
        "market": mkt,
        "btc_price": _btc_now,
        "btc_rsi": btc_rsi,
        "btc_momentum": mkt,
        "btc_drop_pct": None,           # filled below if btc_history long enough
        "btc_1h_chg": None,
        "eth_price": _eth_now,
        "eth_momentum": None,
        # ── Sentiment ─────────────────────────────────────────────
        "fg_value": _fg_val,
        "fg_label": _fg_lab,
        "fg_zone": _fg_zone,
        "is_weekend": 1 if date.today().weekday() >= 5 else 0,
        "hour_utc": datetime.utcnow().hour,
        # ── Microstructure ────────────────────────────────────────
        "ob_imbalance": ob_imbalance,
        "flow_ratio": flow_ratio,
        "cx_signal": cx_signal,
        # ── Signal engine ─────────────────────────────────────────
        "sig_score": None,              # filled at call site
        "score_floor": None,
        "score_rsi_pts": None,          # not yet exposed by score_buy()
        "score_roc_pts": None,
        "score_vwap_pts": None,
        "score_volume_pts": None,
        "score_bb_pts": None,
        "score_atr_pts": None,
        "score_us_hours_pts": None,
        "score_ema_cross_pts": None,
        "score_btc_pts": None,
        "score_fg_pts": None,
        # ── ML ────────────────────────────────────────────────────
        "ml_vote": str(ml_vote) if ml_vote is not None else None,
        "ml_accuracy": ml_accuracy,
        "ml_trusted": None,   # removed v4.9.31
        "ml_semi": None,
        "ml_ignored": None,
        # ── Portfolio ─────────────────────────────────────────────
        "is_dca": 1 if is_dca else 0,
        "n_positions_open": _n_open,
        "n_underwater": _n_uw,
        "pct_underwater": round(_pct_uw, 4),
        "usd_balance": usd_bal,
        # ── Gates ─────────────────────────────────────────────────
        "is_knife": 1 if is_knife else 0,
        "knife_reason": knife_reason if is_knife else None,
        "hold_chk_score": None,         # filled below if score_hold ran
    }
    # Patch btc_1h_chg if we have enough history
    if len(btc_history) >= 60:
        _b1s = btc_history[-60]
        _b1n = btc_history[-1]
        _b1c = (_b1n - _b1s) / _b1s * 100 if _b1s > 0 else 0
        _mld_indic["btc_1h_chg"] = round(_b1c, 4)
    # hold_chk_score removed in v4.9.31 (score_hold gate removed)

    # ── ML buy decision (v4.9.31 — accuracy tiers removed) ───────────────────
    # ml_vote is set at top of should_buy(). None means no pkl file trained yet.
    # BUY → buy. HOLD/SELL → block. None → fall through to SIGNAL_ONLY bootstrap.
    if ml_vote is not None:
        if ml_vote == "BUY":
            log(f"  🤖 ML BUY {symbol} @ ${price:.6f} — ml=BUY BTC={mkt}{acc_note}"
                f"{ob_note}{cx_note}")
            log_decision_data(symbol, price, "BUY",
                f"ml=BUY mkt={mkt}{acc_note} ob={ob_imbalance:.2f} cx={cx_signal}",
                indicators={"is_dca": is_dca, "len_prices": len(prices), "rsi": rsi,
                            "btc_rsi": btc_rsi, "mkt": mkt, "is_knife": is_knife,
                            "ob_imbalance": ob_imbalance, "flow_ratio": flow_ratio,
                            "cx_signal": cx_signal, "ml_vote": ml_vote,
                            "ml_accuracy": ml_accuracy})
            _mld_buy_ctx.clear()
            _mld_buy_ctx.update({
                "log_id": str(_uuid.uuid4()).replace("-", "")[:12],
                "symbol": symbol, "price": price,
                "reason": f"ml=BUY mkt={mkt}",
                "indicators": dict(_mld_indic),
            })
            return True
        else:
            # HOLD or SELL — block the buy
            log(f"  🤖 ML {ml_vote} {symbol} — buy blocked (ml={ml_vote} BTC={mkt}{acc_note})")
            log_decision_data(symbol, price, "HOLD",
                f"ML_BLOCK: ml={ml_vote}{acc_note} mkt={mkt}",
                indicators={"is_dca": is_dca, "len_prices": len(prices), "rsi": rsi,
                            "btc_rsi": btc_rsi, "mkt": mkt, "is_knife": is_knife,
                            "ob_imbalance": ob_imbalance, "flow_ratio": flow_ratio,
                            "cx_signal": cx_signal, "ml_vote": ml_vote,
                            "ml_accuracy": ml_accuracy})
            return False

    # ── No ML model yet (pkl missing) — bootstrap with signals ────────────────
    log(f"  📊 {symbol} — no ML model yet, trading on signals (bootstrap)")

    # ── ML-ignored fallthrough: signal-based buy with price gates (v4.4.0) ───────
    # FIXED: previously returned True unconditionally when ML was ignored.
    # This meant 90% of tokens bypassed all price-quality checks.
    # Now: compute score_buy with EMA cross wired in, enforce score floor,
    # and log exactly WHY we buy or skip.
    _sig_ema = compute_ema_cross(prices) if len(prices) >= 21 else "n/a"
    _acc_str = f"{ml_accuracy*100:.0f}%" if ml_accuracy is not None else "n/a"

    fg_val_s   = _fear_greed_cache["value"]
    sig_score  = SIG.score_buy(
        sym=symbol, price=price,
        prices=prices, volumes=volumes,
        highs=prices, lows=prices, opens=prices,
        btc_signal=mkt, fg_value=fg_val_s,
        ema_cross_val=_sig_ema,
    )
    # v4.7.8: use per-token floor (relaxes global for structurally-lower-scoring tokens)
    # v4.8.1: add time-risk penalty during danger hours/days (dip window model)
    _floor = time_risk_token_score_floor(symbol)
    _time_penalty = time_risk_floor_penalty()
    if _time_penalty > 0:
        log(f"  ⏰ TIME-RISK: floor raised +{_time_penalty}pts → {_floor} (danger window)")

    if sig_score < _floor:
        log(f"  🚫 BUY BLOCKED {symbol}: SIGNAL_ONLY score={sig_score} < floor={_floor} "
            f"(mkt={mkt} rsi={rsi:.1f} ema={_sig_ema} F&G={fg_val_s} ml_ignored acc={_acc_str})"
            f"{ob_note}{cx_note}")
        log_decision_data(symbol, price, "SKIP",
            f"SIGNAL_ONLY_BLOCK: score={sig_score}<floor={_floor} mkt={mkt} rsi={rsi:.1f} ema={_sig_ema}",
            indicators={"is_dca": is_dca, "len_prices": len(prices), "rsi": rsi,
                        "btc_rsi": btc_rsi, "mkt": mkt, "is_knife": is_knife,
                        "ob_imbalance": ob_imbalance, "flow_ratio": flow_ratio, "cx_signal": cx_signal,
                        "ml_vote": ml_vote, "ml_accuracy": ml_accuracy, "sig_score": sig_score,
                        "ema_cross_val": _sig_ema, "ml_trusted": False, "ml_semi": False, "ml_ignored": True})
        # v4.6.0 — record skip in SQLite
        try:
            _sk_id = str(_uuid.uuid4()).replace("-", "")[:12]
            _mld_si = dict(_mld_indic)
            _mld_si.update({"sig_score": sig_score, "score_floor": _floor,
                            "ema_cross_val": _sig_ema})
            MLD.insert_skip(_sk_id, symbol, price,
                            f"SIGNAL_ONLY_BLOCK: score={sig_score}<floor={_floor}", _mld_si,
                            **bot_ml.get_last_votes(symbol))
            MLD.add_pending_skip(_sk_id, symbol, price)
        except Exception as _me:
            log(f"  ⚠️  ml_data skip error: {_me}", "WARN")
        return False

    log(f"  ✅ BUY {symbol} @ ${price:.6f} — SIGNAL_ONLY score={sig_score} >= floor={_floor} "
        f"(mkt={mkt} rsi={rsi:.1f} ema={_sig_ema} F&G={fg_val_s} ml_ignored acc={_acc_str})"
        f"{ob_note}{cx_note}")
    log_decision_data(symbol, price, "BUY",
        f"SIGNAL_ONLY: score={sig_score} mkt={mkt} rsi={rsi:.1f} ema={_sig_ema} ob={ob_imbalance:.2f} cx={cx_signal} acc={_acc_str}",
        indicators={"is_dca": is_dca, "len_prices": len(prices), "rsi": rsi,
                    "btc_rsi": btc_rsi, "mkt": mkt, "is_knife": is_knife,
                    "ob_imbalance": ob_imbalance, "flow_ratio": flow_ratio, "cx_signal": cx_signal,
                    "ml_vote": ml_vote, "ml_accuracy": ml_accuracy, "sig_score": sig_score,
                    "ema_cross_val": _sig_ema, "ml_trusted": False, "ml_semi": False, "ml_ignored": True})
    # v4.6.0 — stage buy context for main loop
    _mld_buy_ctx.clear()
    _mld_buy_ctx.update({
        "log_id": str(_uuid.uuid4()).replace("-", "")[:12],
        "symbol": symbol, "price": price,
        "reason": f"SIGNAL_ONLY: score={sig_score} mkt={mkt} ema={_sig_ema}",
        "indicators": dict(_mld_indic) | {"sig_score": sig_score,
            "score_floor": _floor, "ema_cross_val": _sig_ema},
    })
    return True

def should_sell(symbol, price):
    """Only sell in profit — NEVER sell at a loss."""
    if symbol in ANALYSIS_ONLY:
        return False  # analysis-only coins are never bought, so never sold
    if symbol not in positions:
        return False

    pos       = positions[symbol]
    buy_price = pos["buy_price"]

    if buy_price <= 0:
        log(f"  ⚠️  {symbol} buy_price is 0 — skipping sell check", "WARN")
        return False

    gain_pct    = ((price - buy_price) / buy_price) * 100
    _tok_target = TOKEN_SETTINGS[symbol].get("sell_pct", 2.5)
    # v4.7.7: use sell_target locked at buy time so overnight F&G regime shifts
    # (e.g. Fear→Greed) don't silently raise the exit bar on existing positions.
    # Falls back to live sell_target() for legacy/seeded positions with no stored value.
    _dyn_target = pos.get("sell_target_pct") or sell_target()
    _eff_target = min(_tok_target, _dyn_target)
    _fg         = _fear_greed_cache["value"]
    _locked     = "locked" if pos.get("sell_target_pct") else "live"
    log(f"  🔍 SELL? {symbol} @ ${price:.6f} | gain={gain_pct:+.3f}% | "
        f"target={_tok_target}% dyn={_dyn_target}%({_locked}) eff={_eff_target}% | F&G={_fg}")

    # ── Crash profit-buffer stop-loss ─────────────────────────────────────
    # Normally we NEVER sell at a loss. But in a CONFIRMED crash, if today's
    # profits are large enough to absorb this loss AND still exceed the daily
    # target, cutting now prevents a small loss from becoming a catastrophic one.
    #
    # Conditions (ALL must be true):
    #   1. Confirmed crash (BTC down ≥ BTC_CRASH_PCT from recent high)
    #   2. We are AT A LOSS on this position (price < buy_price)
    #   3. daily_profit - loss_usd >= DAILY_TARGET  (we keep our target even after cut)
    #   4. daily_profit > DAILY_TARGET * 1.5        (meaningful buffer, not a marginal case)
    #
    # Example: target=$10, made=$35 today, this position at -$8
    #   $35 - $8 = $27 >= $10 → cut it. Walk away with $27 profit on the day.
    if gain_pct < 0 and btc_drop_pct() >= BTC_CRASH_PCT:
        log(f"  🔍   → crash_stoploss check: gain={gain_pct:+.3f}% BTC_drop={btc_drop_pct():.1f}% >= {BTC_CRASH_PCT}%")
        trade_usd  = TOKEN_SETTINGS[symbol].get("trade_usd", 20.0)
        loss_usd   = abs(gain_pct / 100) * trade_usd
        net_profit = daily_profit - loss_usd
        if daily_profit > DAILY_TARGET * 1.5 and net_profit >= DAILY_TARGET:
            reason = (f"crash_stoploss: mkt=crash daily=${daily_profit:.2f} "
                      f"loss=-${loss_usd:.2f} net=${net_profit:.2f} >= target=${DAILY_TARGET:.2f}")
            log(f"  🛑 CRASH STOP-LOSS {symbol} @ ${price:.6f} — "
                f"taking -{abs(gain_pct):.2f}% loss (${loss_usd:.2f}) "
                f"| daily ${daily_profit:.2f} → net ${net_profit:.2f} still beats ${DAILY_TARGET:.2f} target")
            # Signal 2: set 30-min cooldown so we don't immediately re-enter
            _stoploss_cooldown[symbol] = time.time() + STOPLOSS_COOLDOWN_SECS
            log(f"  ⏳ {symbol} — stop-loss cooldown set for {STOPLOSS_COOLDOWN_SECS//60}m")
            positions[symbol]["sell_reason"] = reason
            log_decision_data(symbol, price, "SELL", reason,
                indicators={"gain_pct": round(gain_pct, 4), "buy_price": buy_price,
                            "eff_target": _eff_target, "fg": _fg,
                            "daily_profit": round(daily_profit, 2), "daily_target": DAILY_TARGET,
                            "loss_usd": round(loss_usd, 2), "net_profit": round(net_profit, 2),
                            "btc_drop": round(btc_drop_pct(), 4)})
            return True

    # Standard guard — no sell at a loss unless crash stop-loss above fired
    if price <= buy_price:
        log(f"  🔍   → price=${price:.6f} <= buy=${buy_price:.6f} — HOLD (no loss sell)")
        return False

    # ╔══════════════════════════════════════════════════════════════════════════╗
    # ║  ★ GOLDEN RULE — NEVER TOUCH ★                                         ║
    # ║                                                                          ║
    # ║  WE DO NOT SELL IF THE GAIN DOES NOT COVER EXCHANGE FEES.               ║
    # ║                                                                          ║
    # ║  Binance.US charges 0.1% taker fee on BOTH the buy AND the sell.        ║
    # ║  Round-trip cost = 0.2%. Any sell below 0.2% gain is a NET LOSS         ║
    # ║  even if the raw price moved up.                                         ║
    # ║                                                                          ║
    # ║  Example: bought $100, selling at $100.15 (+0.15%)                      ║
    # ║           fees = $0.10 buy + $0.10 sell = $0.20                         ║
    # ║           net result = -$0.05 LOSS                                       ║
    # ║                                                                          ║
    # ║  This rule was skipped in v4.3.1 and caused 90/93 sells in 7 days to    ║
    # ║  exit at an average gain of 0.026% — a loss after fees every single     ║
    # ║  time. DO NOT REMOVE OR BYPASS THIS BLOCK.                              ║
    # ║                                                                          ║
    # ║  The ONLY intentional exception is crash_stoploss (above), which        ║
    # ║  already fired before this point and returned True directly.             ║
    # ╚══════════════════════════════════════════════════════════════════════════╝
    if gain_pct <= MIN_NET_GAIN_PCT:
        log(f"  🔍   → fee_guard BLOCKED: gain={gain_pct:+.3f}% <= break-even={MIN_NET_GAIN_PCT:.2f}% "
            f"— selling here would LOSE money after fees (buy_fee+sell_fee={MIN_NET_GAIN_PCT:.2f}%)")
        return False

    # ── Dollar guard (part of golden rule) ────────────────────────────────────
    # v4.7.2: dynamic minimum — scales with position size so small trades
    # ($10 RENDER) aren't trapped by a fixed $0.25 bar, and large DCA'd
    # positions (XRP $131) still need a meaningful absolute minimum.
    # Formula: min(round_trip_fees + 1% of trade_usd, $0.50 cap)
    _trade_usd   = TOKEN_SETTINGS[symbol].get("trade_usd", 20.0)
    _net_dollars = (gain_pct / 100 * _trade_usd) - (_trade_usd * TAKER_FEE * 2)
    _min_net     = min((_trade_usd * TAKER_FEE * 2) + (_trade_usd * 0.01), 0.50)
    if _net_dollars < _min_net:
        log(f"  🔍   → dollar_guard BLOCKED: net=${_net_dollars:.3f} < ${_min_net:.3f} "
            f"(fees+1% floor, capped $0.50) on ${_trade_usd:.0f} trade gain={gain_pct:.3f}%")
        return False

    # ── v4.9.18: Model Only Mode — ML ensemble drives sell decisions ───────────
    # Fee guard and dollar guard already passed — we are in profit.
    # min_accuracy is configurable from dashboard (same threshold as buy side).
    # Decisions tagged "model_only":True so they feed ML training data.
    if read_model_only_mode():
        _mo_cfg2 = read_model_only_config()
        _mo_min2 = _mo_cfg2["min_accuracy"]
        _mo_acc  = bot_ml.get_accuracy(symbol)
        if _mo_acc is not None and _mo_acc >= _mo_min2:
            _mo_votes = list(bot_ml.get_ensemble_votes(symbol).values())
            _mo_sell  = _mo_votes.count("SELL")
            if _mo_sell >= 1:
                pos["sell_reason"] = "model_only_sell"
                log(f"  🤖 MODEL_ONLY SELL {symbol}: {_mo_sell}/3 models voted SELL "
                    f"acc={_mo_acc*100:.0f}% gain={gain_pct:+.3f}% threshold={_mo_min2*100:.0f}%")
                return True
            # < 2 SELL votes — fall through to normal sell logic (trailing stop etc. may still fire)

    # ── Spike trailing stop (v4.9.6) ──────────────────────────────────────────
    # Replaces v4.9.5 immediate profit_override. Risk-scaled threshold and cooldown.
    # Once peak_gain >= spike_activate_pct, we arm a trailing stop at SPIKE_TRAIL_PCT%
    # below peak. Sell only when price drops through that trail — capturing more upside
    # while still locking in profits when the spike reverses.
    # After spike sell, block re-buy for risk-scaled cooldown period.
    _risk  = _risk_mult(symbol)
    # v4.9.17: rally mode uses lower spike_activate threshold (arms trailing stop sooner)
    _rally_spike_override = TOKEN_SETTINGS.get(symbol, {}).get("_rally_spike_activate")
    _spike_activate = _rally_spike_override if _rally_spike_override else (SPIKE_BASE_ACTIVATE_PCT / _risk)
    _peak  = pos.get("peak_price", buy_price)
    _peak_gain = (_peak - buy_price) / buy_price * 100 if buy_price > 0 else 0.0

    if _peak_gain >= _spike_activate:
        # Dynamic trail % — same tiers as the regular trailing_stop so large spikes
        # are tracked MORE tightly, not less. spike_trail runs first so must be at
        # least as tight as the regular trailing_stop for any given peak_gain.
        if _peak_gain >= 20:
            _spike_trail_pct = 0.5
        elif _peak_gain >= 10:
            _spike_trail_pct = 0.75
        else:
            # v5.1.0: rally positions use their own trail pct (stored at buy time)
            _rally_trail_override = TOKEN_SETTINGS.get(symbol, {}).get("_rally_trail_pct")
            _spike_trail_pct = _rally_trail_override if _rally_trail_override else SPIKE_TRAIL_PCT
        _trail_trigger = _peak * (1.0 - _spike_trail_pct / 100.0)
        log(f"  🔍   → spike_trail: peak=${_peak:.6f} peak_gain={_peak_gain:+.2f}% "
            f"(threshold={_spike_activate:.1f}%) trail={_spike_trail_pct}% "
            f"trail_trigger=${_trail_trigger:.6f} current=${price:.6f} risk={_risk}")
        if price <= _trail_trigger:
            _cd_mins = SPIKE_COOLDOWN_BASE_MINS / _risk   # HIGH risk → shorter cooldown
            _spike_sell_cooldown[symbol] = time.time() + _cd_mins * 60
            reason = (f"spike_trail peak={_peak:.6f} trail_trigger={_trail_trigger:.6f} "
                      f"peak_gain={_peak_gain:.2f}% threshold={_spike_activate:.1f}% "
                      f"trail_pct={_spike_trail_pct}% "
                      f"cooldown={_cd_mins:.0f}min risk={_risk}")
            log(f"  💰 SPIKE_TRAIL {symbol} @ ${price:.6f} peak_gain={_peak_gain:+.2f}% "
                f"(threshold={_spike_activate:.1f}%) trail={_spike_trail_pct}% hit — selling. "
                f"Cooldown={_cd_mins:.0f}min ⚠️ BYPASSES sell_pct")
            positions[symbol]["sell_reason"] = reason
            log_decision_data(symbol, price, "SELL", reason,
                indicators={"gain_pct": round(gain_pct, 4), "buy_price": buy_price,
                            "peak_price": round(_peak, 6), "peak_gain": round(_peak_gain, 2),
                            "spike_activate_pct": round(_spike_activate, 2),
                            "spike_trail_pct": _spike_trail_pct,
                            "trail_trigger": round(_trail_trigger, 6),
                            "cooldown_mins": round(_cd_mins, 1),
                            "risk_mult": _risk})
            return True

    # ── Time-based force sell (v4.9.9 Bug 1 — dynamic dollar floor) ──────────
    # v4.2.38 original: fired at any gain > 0.2% — too low during rallies,
    # sold LINK/DOGE/XRP/XLM at 1.44-1.68% while BTC was still running.
    # v4.9.9 fix: dollar-based floor scales with risk mode and position size.
    #   LOW    → 0.2% of trade_usd (unchanged — conservative mode keeps old bar)
    #   MEDIUM → 1.0% of trade_usd ($1 per $100 invested)
    #   HIGH   → 2.0% of trade_usd ($2 per $100 invested)
    # 2× hold_limit fallback: if capital has been stuck 2× the normal limit,
    # fall back to 0.2% bar to prevent permanent capital lock-up.
    buy_ts     = pos.get("buy_timestamp", pos.get("time", time.time()))
    hours_held = (time.time() - buy_ts) / 3600
    limit_h    = hold_limit_hours()
    _force_roi     = _active_rp.get("force_sell_roi", 0.01)
    _force_min_usd = _trade_usd * _force_roi
    _absolute_max_h = limit_h * 2   # 2× fallback — capital stuck too long

    if hours_held >= _absolute_max_h and gain_pct > FORCE_SELL_MIN_GAIN:
        # 2× fallback — use original 0.2% bar to unblock stuck capital
        reason = (f"time_force_sell_fallback: held {hours_held:.1f}h >= 2x limit {_absolute_max_h:.0f}h "
                  f"gain={gain_pct:.2f}% > {FORCE_SELL_MIN_GAIN}% (2x fallback)")
        log(f"  🔍   → time_force_sell 2x fallback: held={hours_held:.1f}h "
            f"limit×2={_absolute_max_h:.0f}h gain={gain_pct:+.2f}% — unblocking stuck capital")
        log(f"  ⏰ FORCE SELL {symbol} @ ${price:.6f} — stuck {hours_held:.1f}h "
            f"(2× limit {_absolute_max_h:.0f}h, F&G={_fear_greed_cache['value']}) +{gain_pct:.2f}%")
        positions[symbol]["sell_reason"] = reason
        log_decision_data(symbol, price, "SELL", reason,
            indicators={"gain_pct": round(gain_pct, 4), "buy_price": buy_price,
                        "hours_held": round(hours_held, 2), "limit_h": round(limit_h, 2),
                        "absolute_max_h": round(_absolute_max_h, 1),
                        "eff_target": _eff_target, "fg": _fg,
                        "force_min_gain": FORCE_SELL_MIN_GAIN, "mode": "2x_fallback"})
        return True
    elif hours_held >= limit_h and _net_dollars >= _force_min_usd:
        # Primary — dollar-based bar: must earn at least force_sell_roi% of investment
        reason = (f"time_force_sell: held {hours_held:.1f}h >= limit {limit_h}h "
                  f"net=${_net_dollars:.2f} >= ${_force_min_usd:.2f} ({_force_roi*100:.1f}% of ${_trade_usd:.0f})")
        log(f"  🔍   → time_force_sell: held={hours_held:.1f}h limit={limit_h}h "
            f"net=${_net_dollars:.2f} >= ${_force_min_usd:.2f} floor "
            f"({_active_rp_mode} {_force_roi*100:.1f}%×${_trade_usd:.0f})")
        log(f"  ⏰ FORCE SELL {symbol} @ ${price:.6f} — held {hours_held:.1f}h "
            f"(limit {limit_h}h, F&G={_fear_greed_cache['value']}) +{gain_pct:.2f}% net=${_net_dollars:.2f}")
        positions[symbol]["sell_reason"] = reason
        log_decision_data(symbol, price, "SELL", reason,
            indicators={"gain_pct": round(gain_pct, 4), "buy_price": buy_price,
                        "hours_held": round(hours_held, 2), "limit_h": round(limit_h, 2),
                        "net_dollars": round(_net_dollars, 3),
                        "force_min_usd": round(_force_min_usd, 3),
                        "force_roi_pct": round(_force_roi * 100, 2),
                        "eff_target": _eff_target, "fg": _fg,
                        "risk_mode": _active_rp_mode})
        return True

    prices   = price_history[symbol]
    volumes  = volume_history[symbol]
    rsi      = compute_rsi(prices)

    # ── Signal engine hold check (v4.3.1) ─────────────────────────────────
    # score_hold < 45  → environment deteriorated, exit now while profitable.
    # score_hold >= 45 → market still healthy, switch to trailing stop so we
    #                    ride bull runs instead of exiting at the fixed target.
    # Stored on position dict so the rule-signal block below can read it.
    _hold_score = None
    if gain_pct > 0 and len(prices) >= 30:
        buy_ts    = pos.get("buy_timestamp", pos.get("time", time.time()))
        limit_h   = hold_limit_hours()
        fg_val    = _fear_greed_cache["value"]
        mkt_now   = combined_market_signal()
        _hold_score = SIG.score_hold(
            sym=symbol, price=price, buy_price=buy_price,
            buy_timestamp=buy_ts, hold_limit_h=limit_h,
            prices=prices, volumes=volumes,
            highs=prices, lows=prices, opens=prices,
            btc_signal=mkt_now, fg_value=fg_val,
            peak_price=pos.get("peak_price", buy_price),
        )
        positions[symbol]["last_hold_score"] = _hold_score

        # ── hold_model decision ────────────────────────────────────────────
        # When model exists:
        #   prob < 0.40 → EXIT  (model says get out)
        #   prob >= 0.40 → HOLD (model uncertain or says hold — default to holding)
        #   prob is None → model not trained, fall back to score_hold rules
        #
        # We do NOT fall back to rule-based sell signals when the model exists
        # because rules are exactly what we built the model to replace.
        # Trailing stop remains active regardless — it's the safety net.
        _hm_prob = None
        try:
            peak_price = pos.get("peak_price", buy_price)
            _, _, macd_h = compute_macd(prices)
            bb_up, bb_mid, bb_lo = compute_bollinger(prices)
            bb_w = ((bb_up - bb_lo) / bb_mid * 100) if (bb_mid and bb_mid > 0) else 2.0
            atr  = sum(abs(prices[i] - prices[i-1]) for i in range(1, min(15, len(prices)))) / min(14, len(prices) - 1) if len(prices) > 1 else 0
            score_hist = pos.get("hold_score_history", [_hold_score])
            feat = _HM.extract_features(
                sym=symbol, price=price, buy_price=buy_price,
                peak_price=peak_price,
                hours_held=hours_held, hold_limit_h=limit_h,
                prices=list(prices), volumes=list(volumes),
                hold_score_history=score_hist,
                rsi=rsi, macd_histogram=macd_h, bb_width=bb_w, atr=atr,
                btc_signal=mkt_now, fg_value=fg_val,
                us_hours=(8 <= datetime.now().hour <= 16),
            )
            _hm_prob = _HM.predict_hold(feat)
            # Always log sample for continuous training
            _HM.log_hold_sample(feat)
            score_hist = score_hist[-9:] + [_hold_score]
            positions[symbol]["hold_score_history"] = score_hist
        except Exception as _hm_e:
            log(f"  ⚠️  hold_model error: {_hm_e}", "WARN")

        # ── hold_model accuracy tier (v4.5.3) ─────────────────────────────────
        # Same pattern as ml_predict() accuracy tiers — model only gets control
        # when it has proven itself on real outcome data:
        #   < 55% accuracy  → fallback to score_hold rules (model ignored)
        #   55% – 65%       → model advises but rules also get a say
        #   ≥ 65% accuracy  → model takes full control
        _hm_accuracy = None
        try:
            _hm_accuracy = _HM._model_cache.get("accuracy", None)
        except Exception:
            pass
        _hm_trusted = _hm_accuracy is not None and _hm_accuracy >= ML_FULL_VETO
        _hm_semi    = _hm_accuracy is not None and ML_SEMI_VETO <= _hm_accuracy < ML_FULL_VETO
        _hm_ignored = _hm_accuracy is not None and _hm_accuracy < ML_SEMI_VETO

        if _hm_prob is not None and _hm_ignored:
            # Model exists but accuracy too low — fall through to score_hold rules
            log(f"  📊 hold_model ignored (accuracy={_hm_accuracy} < {ML_SEMI_VETO}) — using score_hold rules")
            _hm_prob = None   # clear so the else block (rules fallback) runs below

        if _hm_prob is not None:
            # Model is trained and accurate enough — it decides
            # Capture hold model features for analysis (filter out list fields)
            _hm_feat_safe = {k: (round(v, 4) if isinstance(v, float) else v)
                             for k, v in (feat.items() if 'feat' in dir() and feat else {}.items())
                             if not isinstance(v, list)}
            if _hm_prob < 0.40:
                reason = f"hm_exit: prob={_hm_prob:.2f} score={_hold_score} gain={gain_pct:.2f}%"
                log(f"  🤖 HM EXIT {symbol} @ ${price:.6f} — prob={_hm_prob:.2f} "
                    f"score={_hold_score} +{gain_pct:.2f}%")
                positions[symbol]["sell_reason"] = reason
                log_decision_data(symbol, price, "SELL", reason,
                    indicators={"gain_pct": round(gain_pct, 4), "buy_price": buy_price,
                                "hours_held": round(hours_held, 2), "limit_h": round(limit_h, 2),
                                "rsi": rsi, "hold_score": _hold_score, "hm_prob": _hm_prob,
                                "mkt": mkt_now, "fg": fg_val, "eff_target": _eff_target,
                                "hm_features": _hm_feat_safe})
                return True
            else:
                # >= 0.40: hold — uncertain or confident, either way default is trail
                label = "HM HOLD" if _hm_prob > 0.60 else "HM TRAIL"
                log(f"  🤖 {label} {symbol} — prob={_hm_prob:.2f} "
                    f"score={_hold_score} +{gain_pct:.2f}%")
                log_decision_data(symbol, price, "HOLD",
                    f"hm_hold: prob={_hm_prob:.2f} score={_hold_score} gain={gain_pct:.2f}%",
                    indicators={"gain_pct": round(gain_pct, 4), "buy_price": buy_price,
                                "hours_held": round(hours_held, 2), "limit_h": round(limit_h, 2),
                                "rsi": rsi, "hold_score": _hold_score, "hm_prob": _hm_prob,
                                "mkt": mkt_now, "fg": fg_val, "eff_target": _eff_target,
                                "hm_features": _hm_feat_safe})
                return False  # trailing stop is the only exit from here
        else:
            # No model yet — fall back to score_hold rules
            if _hold_score < 45:
                # v4.7.7: use sell_target locked at buy time (falls back to live for legacy positions)
                _sell_target = pos.get("sell_target_pct") or sell_target()
                _tok_target  = TOKEN_SETTINGS[symbol].get("sell_pct", _sell_target)
                _eff_target  = min(_tok_target, _sell_target)
                if gain_pct < _eff_target:
                    # Haven't hit the profit target yet — hold regardless of score
                    log(f"  ⏳ SIG HOLD {symbol} — score={_hold_score} < 45 but gain={gain_pct:.2f}% "
                        f"< {_eff_target:.1f}% target — waiting for profit target")
                else:
                    reason = f"sig_hold_exit: score={_hold_score} < 45 gain={gain_pct:.2f}%"
                    log(f"  📉 SIG SELL {symbol} @ ${price:.6f} — hold score={_hold_score} < 45 "
                        f"+{gain_pct:.2f}% >= {_eff_target:.1f}% target (F&G={fg_val} BTC={mkt_now})")
                    positions[symbol]["sell_reason"] = reason
                    log_decision_data(symbol, price, "SELL", reason,
                        indicators={"gain_pct": round(gain_pct, 4), "buy_price": buy_price,
                                    "hours_held": round(hours_held, 2), "limit_h": round(limit_h, 2),
                                    "rsi": rsi, "hold_score": _hold_score, "hm_prob": None,
                                    "mkt": mkt_now, "fg": fg_val, "eff_target": _eff_target})
                    return True
            else:
                log(f"  🟢 SIG TRAIL {symbol} — score={_hold_score} >= 45, "
                    f"trailing stop active +{gain_pct:.2f}% (no model yet)")

    # Daily target hit — close everything profitable
    if daily_profit >= DAILY_TARGET and gain_pct > 0:
        log(f"  🔍   → daily_target check: daily=${daily_profit:.2f} >= target=${DAILY_TARGET:.2f} — selling all profitable positions")
        log(f"  🎯 TARGET HIT — selling {symbol} to lock in +{gain_pct:.2f}% (today: ${daily_profit:.2f})")
        positions[symbol]["sell_reason"] = "daily_target"
        log_decision_data(symbol, price, "SELL",
            f"daily_target: profit=${daily_profit:.2f} >= ${DAILY_TARGET:.2f} gain={gain_pct:.2f}%",
            indicators={"gain_pct": round(gain_pct, 4), "buy_price": buy_price,
                        "hours_held": round(hours_held, 2), "rsi": rsi,
                        "hold_score": _hold_score, "hm_prob": _hm_prob,
                        "daily_profit": round(daily_profit, 2), "daily_target": DAILY_TARGET})
        return True

    # BTC crash emergency exit
    if btc_crashing() and gain_pct > 0:
        log(f"  🔍   → btc_crash_emergency: btc_crashing()=True gain={gain_pct:+.2f}% — emergency exit regardless of sell_pct")
        log(f"  🚨 EMERGENCY EXIT {symbol} @ ${price:.6f} — BTC crashing! Locking +{gain_pct:.2f}% profit now")
        positions[symbol]["sell_reason"] = "btc_crash_emergency"
        log_decision_data(symbol, price, "SELL",
            f"btc_crash_emergency: BTC crashing gain={gain_pct:.2f}% btc_drop={btc_drop_pct():.2f}%",
            indicators={"gain_pct": round(gain_pct, 4), "buy_price": buy_price,
                        "hours_held": round(hours_held, 2), "rsi": rsi,
                        "hold_score": _hold_score, "hm_prob": _hm_prob,
                        "btc_drop": round(btc_drop_pct(), 4)})
        return True

    # Dynamic trailing stop
    peak = pos.get("peak_price", buy_price)
    log(f"  🔍   → trailing_stop check: peak=${peak:.6f} buy=${buy_price:.6f} gain={gain_pct:+.2f}% target={_eff_target}%")
    if peak > buy_price * 1.01:
        peak_gain = (peak - buy_price) / buy_price * 100
        if peak_gain >= 20:
            trail_pct = 0.5
        elif peak_gain >= 10:
            trail_pct = 0.75
        elif peak_gain >= 5:
            trail_pct = 1.0
        else:
            trail_pct = 1.5
        trail_trigger = peak * (1 - trail_pct / 100)
        if price <= trail_trigger and price > buy_price:
            log(f"  📈 TRAILING STOP {symbol} @ ${price:.6f} — "
                f"dropped {trail_pct}% from peak ${peak:.6f} "
                f"(peak gain was +{peak_gain:.1f}%), locking +{gain_pct:.2f}%")
            positions[symbol]["sell_reason"] = f"trailing_stop peak={peak:.4f} trail={trail_pct}%"
            log_decision_data(symbol, price, "SELL",
                f"trailing_stop: peak={peak:.4f} dropped {trail_pct}% peak_gain={peak_gain:.1f}% locked={gain_pct:.2f}%",
                indicators={"gain_pct": round(gain_pct, 4), "buy_price": buy_price,
                            "peak_price": round(peak, 6), "peak_gain": round(peak_gain, 2),
                            "trail_pct": trail_pct, "hours_held": round(hours_held, 2),
                            "rsi": rsi, "hold_score": _hold_score, "hm_prob": _hm_prob})
            return True

    mkt     = combined_market_signal()
    ml_vote = ml_predict(symbol, prices, volumes)

    # BTC bear market — sell faster, don't wait for the full target
    # If BTC is falling and we have any meaningful gain, lock it in now.
    # v4.8.1: In Greed markets (F&G >= 60) brief BTC dips are noise during a rally.
    #         Skip early exit unless gain >= 5% (worth protecting) OR market is Fear.
    #         Without this, bot was bailing on 50% XRP rally because BTC dipped 1%.
    _fg_now = _fear_greed_cache.get("value", 50)
    _greed_guard = (_fg_now >= 60 and gain_pct < 5.0)
    if mkt in ("bear", "crash") and gain_pct >= 0.5 and not _greed_guard:
        reason = f"btc_{mkt}_early_exit gain={gain_pct:.2f}%"
        log(f"  📈 SELL {symbol} @ ${price:.6f} — BTC={mkt} locking +{gain_pct:.2f}% early")
        positions[symbol]["sell_reason"] = reason
        log_decision_data(symbol, price, "SELL", reason,
            indicators={"gain_pct": round(gain_pct, 4), "buy_price": buy_price,
                        "rsi": rsi, "mkt": mkt, "hours_held": round(hours_held, 2),
                        "hold_score": _hold_score, "hm_prob": _hm_prob})
        return True

    # ── Momentum hold: BTC or ETH surging 4%+ → wait 5 min for better exit ──
    # If market is pumping hard and we're already in profit, pause the sell
    # for up to MOMENTUM_HOLD_MINUTES minutes to chase MOMENTUM_HOLD_TARGET_PCT.
    # After the timer expires we sell at whatever gain we have (don't hold forever).
    now = time.time()
    hold_until  = positions[symbol].get("momentum_hold_until", 0)
    hold_target = positions[symbol].get("momentum_hold_target_pct", MOMENTUM_HOLD_TARGET_PCT)

    if hold_until > 0:
        # We're already in a momentum hold period
        remaining = hold_until - now
        if gain_pct >= hold_target:
            reason = f"momentum_hold_target_hit gain={gain_pct:.2f}% >= {hold_target}%"
            log(f"  🚀 MOMENTUM SELL {symbol} @ ${price:.6f} — hit {hold_target}% target! +{gain_pct:.2f}%")
            positions[symbol].pop("momentum_hold_until", None)
            positions[symbol].pop("momentum_hold_target_pct", None)
            positions[symbol]["sell_reason"] = reason
            log_decision_data(symbol, price, "SELL", reason,
                indicators={"gain_pct": round(gain_pct, 4), "buy_price": buy_price,
                            "hold_target": hold_target, "rsi": rsi, "mkt": mkt,
                            "hours_held": round(hours_held, 2)})
            return True
        if remaining > 0:
            log(f"  ⏳ MOMENTUM HOLD {symbol} — waiting for {hold_target}% "
                f"(now +{gain_pct:.2f}%, {remaining:.0f}s left)")
            log_decision_data(symbol, price, "HOLD",
                f"momentum_hold waiting gain={gain_pct:.2f}% target={hold_target}% secs_left={remaining:.0f}",
                indicators={"gain_pct": round(gain_pct, 4), "buy_price": buy_price,
                            "hold_target": hold_target, "secs_left": round(remaining, 0),
                            "rsi": rsi, "mkt": mkt})
            return False
        else:
            # Timer expired — sell at whatever we have
            reason = f"momentum_hold_expired gain={gain_pct:.2f}% (target {hold_target}% not reached in {MOMENTUM_HOLD_MINUTES}min)"
            log(f"  📈 SELL {symbol} @ ${price:.6f} — momentum hold expired, locking +{gain_pct:.2f}%")
            positions[symbol].pop("momentum_hold_until", None)
            positions[symbol].pop("momentum_hold_target_pct", None)
            positions[symbol]["sell_reason"] = reason
            log_decision_data(symbol, price, "SELL", reason,
                indicators={"gain_pct": round(gain_pct, 4), "buy_price": buy_price,
                            "hold_target": hold_target, "rsi": rsi, "mkt": mkt,
                            "hours_held": round(hours_held, 2)})
            return True

    # BTC bull market — hold through normal sell signal if trend still strong
    # Lower the effective sell threshold slightly to ride the bull run.
    rule_signal, rule_reason = _strat["sell"](symbol, price, buy_price, rsi, prices)
    if rule_signal:
        bypasses = gain_pct < _eff_target
        log(f"  🔍   → rule_signal FIRED: reason='{rule_reason}' gain={gain_pct:+.2f}% target={_eff_target}% "
            f"{'⚠️ BYPASSES sell_pct' if bypasses else '✅ target met'} RSI={rsi:.1f} BTC={mkt}")
    else:
        log(f"  🔍   → rule_signal=False RSI={rsi:.1f} gain={gain_pct:+.2f}% BTC={mkt}")

    # When SIG says environment is healthy (score >= 45), suppress the fixed
    # sell target and let the trailing stop (below) handle the exit instead.
    if rule_signal and _hold_score is not None and _hold_score >= 45:
        log(f"  ⏳ TRAIL OVERRIDE {symbol} — rule says sell ({rule_reason}) but "
            f"hold score={_hold_score} >= 45, deferring to trailing stop")
        log_decision_data(symbol, price, "HOLD",
            f"trail_override: hold_score={_hold_score} >= 45 rule={rule_reason} gain={gain_pct:.2f}%",
            indicators={"gain_pct": round(gain_pct, 4), "buy_price": buy_price,
                        "hold_score": _hold_score, "hm_prob": _hm_prob,
                        "rsi": rsi, "mkt": mkt, "rule_reason": rule_reason,
                        "hours_held": round(hours_held, 2)})
        rule_signal = False

    if rule_signal:
        # In a bull market, if EMA is still bullish and RSI not overbought, hold a bit longer
        if mkt == "bull":
            ema_cross = compute_ema_cross(prices)
            if ema_cross == "bull" and rsi < TOKEN_SETTINGS[symbol]["rsi_sell"] and gain_pct < TOKEN_SETTINGS[symbol]["sell_pct"] * 1.5:
                log(f"  ⏳ HOLD {symbol} — BTC bull + EMA bull, waiting for bigger gain (now +{gain_pct:.2f}%)")
                log_decision_data(symbol, price, "HOLD",
                    f"bull_hold: mkt=bull ema=bull rsi={rsi:.1f} gain={gain_pct:.2f}% < {TOKEN_SETTINGS[symbol]['sell_pct']*1.5:.2f}%",
                    indicators={"gain_pct": round(gain_pct, 4), "buy_price": buy_price,
                                "rsi": rsi, "mkt": mkt, "ema_cross": ema_cross,
                                "hours_held": round(hours_held, 2)})
                return False

        # Check for BTC/ETH surge — enter momentum hold instead of selling now
        if btc_or_eth_surging():
            hold_end = now + MOMENTUM_HOLD_MINUTES * 60
            positions[symbol]["momentum_hold_until"]      = hold_end
            positions[symbol]["momentum_hold_target_pct"] = MOMENTUM_HOLD_TARGET_PCT
            log(f"  🚀 MOMENTUM HOLD {symbol} — BTC/ETH surging {MOMENTUM_HOLD_SURGE_PCT}%+! "
                f"Pausing sell for {MOMENTUM_HOLD_MINUTES}min to chase {MOMENTUM_HOLD_TARGET_PCT}% "
                f"(currently +{gain_pct:.2f}%)")
            log_decision_data(symbol, price, "HOLD",
                f"momentum_hold_start surge={MOMENTUM_HOLD_SURGE_PCT}%+ gain={gain_pct:.2f}% "
                f"target={MOMENTUM_HOLD_TARGET_PCT}% wait={MOMENTUM_HOLD_MINUTES}min",
                indicators={"gain_pct": round(gain_pct, 4), "buy_price": buy_price,
                            "rsi": rsi, "mkt": mkt, "hours_held": round(hours_held, 2),
                            "hold_target": MOMENTUM_HOLD_TARGET_PCT,
                            "momentum_wait_min": MOMENTUM_HOLD_MINUTES})
            return False

        log(f"  📈 SELL {symbol} @ ${price:.6f} — BTC={mkt} Rules✅ {rule_reason} ML={ml_vote or 'n/a'} +{gain_pct:.2f}%")
        positions[symbol]["sell_reason"] = rule_reason
        log_decision_data(symbol, price, "SELL",
            f"rules mkt={mkt} {rule_reason} ml={ml_vote} gain={gain_pct:.2f}%",
            indicators={"gain_pct": round(gain_pct, 4), "buy_price": buy_price,
                        "rsi": rsi, "mkt": mkt, "ml_vote": str(ml_vote),
                        "rule_reason": rule_reason, "hours_held": round(hours_held, 2),
                        "hold_score": _hold_score, "hm_prob": _hm_prob})
        return True

    # ── ml_sell accuracy gate (v4.9.9 Bug 2) ─────────────────────────────────
    # v4.8.4 original: ml_vote=SELL fired with zero accuracy check — coin-flip
    # models (0.51 accuracy) were selling XRP/LINK at 1.46-1.48% during a rally.
    # Buy side already has 3-tier accuracy gating; sell side now mirrors it.
    #   < ML_SEMI_VETO (0.55) → suppressed — model is noise, ignore vote
    #   ML_SEMI_VETO–ML_FULL_VETO → semi — vote accepted with note
    #   >= ML_FULL_VETO (0.65) → trusted — full confidence sell
    # v4.9.26 FIX: ml_accuracy was never initialized in should_sell() scope
    #              → NameError crash 807 times Sept 6-17. Now uses buy_precision.
    ML_SEMI_VETO = 0.10   # sell gate now uses buy_precision threshold (not overall acc)
    ML_FULL_VETO = 0.35
    ml_accuracy  = bot_ml.get_buy_precision(symbol)
    if ml_vote == "SELL" and gain_pct > 0:
        _ml_sell_acc = ml_accuracy if ml_accuracy is not None else 0.0
        if _ml_sell_acc < ML_SEMI_VETO:
            log(f"  ⚠️  ml_sell SUPPRESSED {symbol} — accuracy={_ml_sell_acc:.3f} < {ML_SEMI_VETO} "
                f"(coin-flip, buy side would ignore this too) gain={gain_pct:.2f}%")
        else:
            _ml_sell_tier = "trusted" if _ml_sell_acc >= ML_FULL_VETO else "semi"
            reason = f"ml_sell RSI={rsi:.1f} gain={gain_pct:.2f}% acc={_ml_sell_acc:.2f} [{_ml_sell_tier}]"
            log(f"  🔍   → ml_sell fired gain={gain_pct:+.2f}% target={_eff_target}% "
                f"acc={_ml_sell_acc:.2f} [{_ml_sell_tier}] "
                f"{'⚠️ BYPASSES sell_pct' if gain_pct < _eff_target else '✅ target met'}")
            log(f"  📈 SELL {symbol} @ ${price:.6f} — BTC={mkt} ML=SELL +{gain_pct:.2f}% RSI={rsi:.1f} acc={_ml_sell_acc:.2f}")
            positions[symbol]["sell_reason"] = reason
            log_decision_data(symbol, price, "SELL",
                f"ml_sell: mkt={mkt} RSI={rsi:.1f} gain={gain_pct:.2f}% acc={_ml_sell_acc:.2f} tier={_ml_sell_tier}",
                indicators={"gain_pct": round(gain_pct, 4), "buy_price": buy_price,
                            "rsi": rsi, "mkt": mkt, "ml_vote": str(ml_vote),
                            "ml_accuracy": round(_ml_sell_acc, 4),
                            "ml_sell_tier": _ml_sell_tier,
                            "hours_held": round(hours_held, 2),
                            "hold_score": _hold_score, "hm_prob": _hm_prob})
            return True

    # ── v4.7.0 — delta hold logging (6 triggers) ──────────────────────────────
    # Only log a hold row when something meaningful changed since the last logged
    # hold row for this trade. All 6 triggers checked every should_sell() call.
    try:
        _tid = pos.get("trade_id", "")
        if _tid and gain_pct > 0:
            _last_h = _hold_last.get(_tid, {})
            _sh     = _hold_score if _hold_score is not None else 0.0
            _btc_m  = combined_market_signal() if "mkt" not in dir() else mkt
            _fg_z   = _fear_greed_cache.get("zone", "")
            _h_trig = None
            if not _last_h:
                _h_trig = "first_check"
            elif _sh - _last_h.get("score_hold", _sh) <= -8:
                _h_trig = "score_drop"
            elif _btc_m != _last_h.get("btc_momentum", _btc_m):
                _h_trig = "btc_signal_change"
            elif abs(price - _last_h.get("price", price)) / max(_last_h.get("price", price), 0.001) >= 0.02:
                _h_trig = "price_move"
            elif _fg_z != _last_h.get("fg_zone", _fg_z):
                _h_trig = "fg_zone_change"
            elif (time.time() - _last_h.get("ts", time.time())) >= 7200:
                _h_trig = "heartbeat"

            if _h_trig:
                _h_id  = str(_uuid.uuid4()).replace("-", "")[:12]
                _h_hrs = (time.time() - pos.get("buy_timestamp", pos.get("time", time.time()))) / 3600
                _h_pct = ((price - buy_price) / buy_price * 100) if buy_price else 0.0
                MLD.insert_hold(
                    log_id=_h_id, trade_id=_tid, symbol=symbol,
                    hold_price=price, trigger=_h_trig,
                    buy_price=buy_price, hold_hours=round(_h_hrs, 4),
                    pct_from_buy=round(_h_pct, 4), score_hold=_sh,
                    indicators={},
                )
                MLD.add_pending_hold(log_id=_h_id, symbol=symbol, hold_price=price)
                _hold_last[_tid] = {
                    "ts": time.time(), "score_hold": _sh,
                    "btc_momentum": _btc_m, "price": price, "fg_zone": _fg_z,
                }
    except Exception as _mld_hold_e:
        pass  # never let hold logging crash should_sell()

    return False

# ══════════════════════════════════════════════════════════════
#  PROFIT RECORDING
# ══════════════════════════════════════════════════════════════
def record_profit(amount, fees=0.0):
    global daily_profit, monthly_profit, total_all_profit, total_all_losses, total_fees_paid
    daily_profit     += amount
    monthly_profit   += amount
    total_fees_paid  += fees
    if amount >= 0:
        total_all_profit += amount
        emoji = "🚀" if amount > 50 else "💰" if amount > 10 else "✅"
        log(f"  {emoji} Net Profit: +${amount:.2f} (fees: ${fees:.4f}) | "
            f"Today: ${daily_profit:.2f} | Month: ${monthly_profit:.2f} | "
            f"All wins: ${total_all_profit:.2f} | All losses: ${total_all_losses:.2f} | "
            f"Fees paid: ${total_fees_paid:.2f}")
    else:
        total_all_losses += amount   # amount is negative, so this accumulates losses
        log(f"  📉 Net Loss: ${amount:.2f} (fees: ${fees:.4f}) | "
            f"Today: ${daily_profit:.2f} | Month: ${monthly_profit:.2f} | "
            f"All wins: ${total_all_profit:.2f} | All losses: ${total_all_losses:.2f} | "
            f"Fees paid: ${total_fees_paid:.2f}", "WARN")

    if daily_profit >= DAILY_TARGET:
        log(f"  🎯 Daily target hit! ${daily_profit:.2f} today")
    if daily_profit >= 100:
        log(f"  🔥 BIG DAY! ${daily_profit:.2f} profit today!")

    save_persist()

# ══════════════════════════════════════════════════════════════
#  DASHBOARD
# ══════════════════════════════════════════════════════════════
def print_dashboard(prices_now):
    days_in_month = 30
    projected     = (monthly_profit / max(datetime.now().day, 1)) * days_in_month

    print("\n" + "═"*60)
    print(f"  🤖 SIMPLEBOT v{BOT_VERSION} [{_EXCH_NAME}]  |  {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("═"*60)
    _cap_display = f"${usd_bal:.2f} deployed"
    if _max_bal is not None:
        _cap_display += f"  (--max=${_max_bal:.0f})"
    print(f"  💼 Trading Capital   : {_cap_display}")
    print(f"  📅 Today's Profit    : ${daily_profit:.2f}  (target: ${DAILY_TARGET:.0f}+)")
    print(f"  📆 Month Profit      : ${monthly_profit:.2f}  (projected: ${projected:.0f}/mo)")
    print(f"  💵 Monthly Income    : ${MONTHLY_INCOME:.0f} withdrawn  |  rest compounded")
    print(f"  📈 Total Compounded  : ${total_compounded:.2f}")
    print(f"  💰 Total Income Paid : ${total_income:.2f}")
    print(f"  🏆 All-time Profit   : ${total_all_profit:.2f}")
    fg_val, fg_label = get_fear_greed()
    fg_icon = "🟢" if fg_val <= 24 else "🔵" if fg_val <= 49 else "🟡" if fg_val <= 74 else "🔴"
    src_icon  = "🔴 STALE" if _stale_prices else f"✅ {_last_price_source}"
    print(f"  Strategy: [{ACTIVE_STRATEGY}]  |  {fg_icon} Fear & Greed: {fg_val} ({fg_label})")
    print(f"  📡 Price source: {src_icon}  |  Mode: {'⚡ EMERGENCY' if _in_emergency else '🟢 normal'}")
    print("─"*60)
    for sym in TOKENS:
        price  = prices_now.get(sym, 0)
        prices = price_history[sym]
        rsi    = compute_rsi(prices)
        stoch  = compute_stoch_rsi(prices)
        trend  = "↑" if is_uptrend(prices) else "↓"
        _, _, macd_hist = compute_macd(prices)
        macd_arrow  = "▲" if macd_hist > 0 else "▼"
        ema_cross   = compute_ema_cross(prices)
        ema_icon    = {"bull": "▲", "bear": "▼", "neutral": "·"}.get(ema_cross, "·")
        vol_sig     = compute_volume_signal(volume_history[sym])
        vol_icon    = {"high": "🔥", "normal": "·", "low": "↘"}.get(vol_sig, "·")
        if sym in positions:
            pos      = positions[sym]
            gain_pct = ((price - pos["buy_price"]) / pos["buy_price"]) * 100 if pos["buy_price"] > 0 else 0.0
            peak     = pos.get("peak_price", pos["buy_price"])
            trail    = f" ⛰{((price-peak)/peak*100):+.1f}%" if peak > pos["buy_price"] * 1.01 else ""
            status   = f"HOLDING {gain_pct:+.2f}%{trail}"
        else:
            status = "watching"
        print(f"  {sym:<5} ${price:<10.4f} RSI:{rsi:<5.1f} StRSI:{stoch:<5.0f} MACD:{macd_arrow} EMA:{ema_icon} Vol:{vol_icon} {trend} {status}")
    btc     = btc_history[-1] if btc_history else 0
    eth     = eth_history[-1] if eth_history else 0
    mkt     = combined_market_signal()
    btc_mom = btc_momentum_signal()
    eth_mom = eth_momentum_signal()
    mkt_icons = {
        "bull":    "🟢 BULL  — deploying more, holding longer",
        "neutral": "⬜ neutral — normal rules",
        "bear":    "🟠 BEAR  — raising entry bar, exiting faster",
        "crash":   "🔴 CRASH — all buys paused, emergency exits active",
    }
    print(f"\n  BTC ${btc:<10.2f} mom={btc_mom:+.3f}  |  ETH ${eth:<8.2f} mom={eth_mom:+.3f}  |  Market: {mkt_icons.get(mkt, mkt)}")
    print("═"*60 + "\n")

# ══════════════════════════════════════════════════════════════
#  RUN SUMMARY
# ══════════════════════════════════════════════════════════════
def _runtime_str(start):
    secs = int(time.time() - start)
    h, m = divmod(secs // 60, 60)
    s    = secs % 60
    return f"{h}h {m}m {s}s"

def _print_run_summary(run_start, run_start_str, trades):
    duration = _runtime_str(run_start)
    buys     = [t for t in trades if t["side"] == "BUY"]
    sells    = [t for t in trades if t["side"] == "SELL"]
    profit   = sum(t["profit"] for t in sells)

    lines = []
    lines.append("═" * 55)
    lines.append("📋  RUN SUMMARY")
    lines.append("═" * 55)
    lines.append(f"  Started    : {run_start_str}")
    lines.append(f"  Stopped    : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append(f"  Runtime    : {duration}")
    lines.append(f"  Exchange   : {_EXCH_NAME}")
    lines.append(f"  Strategy   : {ACTIVE_STRATEGY}")
    lines.append("")
    lines.append(f"  Trades     : {len(trades)} total  ({len(buys)} buys / {len(sells)} sells)")
    lines.append(f"  Profit     : ${profit:.2f} this run")
    lines.append(f"  Today      : ${daily_profit:.2f}")
    lines.append(f"  This month : ${monthly_profit:.2f}")
    lines.append(f"  All time   : ${total_all_profit:.2f}")
    lines.append(f"  Capital    : ${trading_capital:.2f}")
    lines.append("")

    if sells:
        lines.append("  Closed trades:")
        for t in sells:
            arrow = "✅" if t["profit"] >= 0 else "❌"
            lines.append(f"    {arrow} {t['sym']:<5} SELL ${t['price']:.6f}  qty:{t['qty']:.4f}  P&L: ${t['profit']:.2f}")

    if positions:
        lines.append("")
        lines.append("  Open positions (still holding):")
        for sym, pos in positions.items():
            lines.append(f"    🔵 {sym:<5} bought @ ${pos['buy_price']:.6f}  qty:{pos['qty']:.4f}"
                         + ("  [seeded]" if pos.get("seeded") else ""))

    lines.append("")
    lines.append(f"  Tokens traded : {', '.join(TOKENS.keys())}")
    lines.append("═" * 55)

    summary = "\n".join(lines)
    print("\n" + summary)

    summary_file = os.path.join(_DS_DIR, "reports", f"run_summary_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt")
    with open(summary_file, "w") as f:
        f.write(summary + "\n")
    log(f"  📄 Summary saved → {summary_file}")

# ══════════════════════════════════════════════════════════════
#  MAIN LOOP
# ══════════════════════════════════════════════════════════════
def seed_existing_positions():
    """
    On startup, check exchange balances for any tokens we trade.
    If we already hold some, register them at today's live price as baseline.
    The bot will sell when price rises above that — never below.
    """
    log("🔍 Checking existing token balances...")
    try:
        balances = EX.get_balances()
    except Exception as e:
        log(f"   Could not fetch balances: {e}", "WARN")
        return

    for sym, pair in TOKENS.items():
        if sym == "BTC":
            log(f"   ⏭  BTC — skipped (used as market signal only, not traded)")
            continue
        if sym in positions:
            pos = positions[sym]
            log(f"   ✅ {sym}: already restored from persist — buy_price=${pos['buy_price']:.6f}  qty={pos['qty']:.4f}")
            continue
        qty = balances.get(sym, 0.0)
        if qty < 0.01:
            log(f"   —  {sym}: no balance ({qty:.6f})")
            continue
        if EX.fmt_qty(pair, qty) <= 0:
            log(f"   ⚠️  {sym}: balance {qty:.6f} is dust (below step size) — skipping seed, slot stays free", "WARN")
            continue

        # Bug 4: verify live balance matches persist before seeding to avoid phantoms
        try:
            live_verify = EX.get_balances()
            live_qty    = live_verify.get(sym, 0.0)
            if live_qty < 0.01:
                log(f"   ⚠️  {sym}: persist shows {qty:.4f} but exchange balance is {live_qty:.6f} — skipping phantom seed", "WARN")
                continue
            if abs(live_qty - qty) / max(qty, 0.0001) > 0.05:
                log(f"   🔧 {sym}: qty corrected {qty:.4f} → {live_qty:.4f} (live balance)", "WARN")
            qty = live_qty
        except Exception as e:
            log(f"   ⚠️  {sym}: could not verify live balance ({e}) — skipping seed to be safe", "WARN")
            continue

        price = get_price(pair)
        if not price:
            log(f"   ⚠️  {sym}: found {qty:.4f} but price not available yet — will pick up next cycle", "WARN")
            continue

        positions[sym] = {
            "buy_price":    price,
            "peak_price":   price,
            "qty":          qty,
            "time":         time.time(),
            "buy_timestamp": time.time(),
            "seeded":       True,
        }
        log(f"   📦 {sym}: found {qty:.4f} — tracking at ${price:.6f} (will sell on rise)")

    seeded = [s for s, p in positions.items() if p.get("seeded")]
    if seeded:
        log(f"   ✅ Seeded positions: {', '.join(seeded)}")
    else:
        log("   No existing token holdings found.")

    # ── Startup dust sweep ────────────────────────────────────────
    # Remove any positions whose qty is below the exchange step size
    # (rounds to 0 via fmt_qty). These are un-sellable dust that would
    # otherwise block fresh buys for that token indefinitely.
    _dust_removed = []
    for _sym in list(positions.keys()):
        try:
            _pair     = EX.pair(_sym)
            _qty      = positions[_sym].get("qty", 0.0)
            _rounded  = EX.fmt_qty(_pair, _qty)
            if _rounded <= 0:
                _dust_removed.append(_sym)
                del positions[_sym]
        except Exception:
            pass
    if _dust_removed:
        log(f"   🧹 Startup dust sweep: removed {_dust_removed} "
            f"— slots freed for fresh buys", "WARN")
        save_persist()
    else:
        log("   ✅ No dust positions found.")


def run():
    global _auth_error_until
    _rotate_log_if_needed()   # v4.9.12: rotate before first write if overdue
    log(f"🚀 SimpleBot v{BOT_VERSION} [{_EXCH_NAME}] starting...")
    log(f"   Capital: ${trading_capital:.2f}")
    log(f"   Monthly income: ${MONTHLY_INCOME:.0f} | Rest compounded")
    log(f"   Daily target: ${DAILY_TARGET:.0f}+ (no ceiling)")
    log(f"   Rule: NEVER sell at a loss")
    log(f"   Datastore     : {_DS_DIR}/")
    log("   Press Ctrl+C to stop\n")

    load_persist()

    # v4.6.0 — initialise SQLite ML database (idempotent)
    try:
        MLD.init_db()
        log("   ML data store : ml_training.db (SQLite)")
    except Exception as _mld_init_e:
        log(f"   ⚠️  ml_data init failed: {_mld_init_e}", "WARN")

    notify(f"✅ Bot started",
           f"SimpleBot v{BOT_VERSION} [{_EXCH_NAME}] running\nCapital: ${trading_capital:.2f} | Strategy: {ACTIVE_STRATEGY}",
           priority="default")

    load_token_config()

    # v4.9.23 — wire ML adapter; shares price_history_1h dict by reference
    bot_ml.init(log, TOKENS, MODELS_DIR, EX, ph1h=price_history_1h)

    load_ml_models()
    _RD.load_state()   # v4.9.17: restore rally state from disk

    # ── Cross-exchange signal sources ──────────────────────────────────────────
    # Register Gemini + Kraken as passive signal sources (no trading, public API).
    # Failures are silent — signals just return "neutral" if exchange is unreachable.
    try:
        from exchanges.aggregator import add_source as cx_add_source
        from exchanges.gemini     import Gemini
        from exchanges.kraken     import Kraken
        cx_add_source("gemini", Gemini())
        cx_add_source("kraken", Kraken())
        log("📡 Cross-exchange signals: Gemini + Kraken registered")
    except Exception as _cx_err:
        log(f"  ℹ️  Cross-exchange signals unavailable: {_cx_err}", "WARN")

    log("📡 Fetching initial prices and history...")
    try:
        feed = get_all_prices()
        btc_pair = TOKENS.get("BTC", "")
        btc_now  = feed.get(btc_pair, 0)
        if btc_now:
            btc_history.append(btc_now)
        eth_pair = TOKENS.get("ETH", "")
        eth_now  = feed.get(eth_pair, 0)
        if eth_now:
            eth_history.append(eth_now)
        log(f"   Prices loaded from {_last_price_source}")
    except Exception as e:
        log(f"   Initial price fetch failed: {e} — seed may be incomplete", "WARN")

    # Pre-load real historical candles so indicators are meaningful from minute 1
    log("   Loading historical candles for warm indicators...")
    # All tokens use 5m candles for RSI/MACD.
    # 1m candles in a flat market are often all-gains or identical → avg_loss=0 → RSI=100.
    # 5m bars aggregate enough real trading activity to show meaningful price deltas,
    # even for liquid tokens like BTC/ETH during quiet periods.
    # 100 × 5m = ~8h of history — more than enough for RSI(14) and MACD(26+9).
    _CANDLE_INTERVAL = "5m"
    warmed = []
    failed = []
    for sym, pair in TOKENS.items():
        try:
            candles  = EX.get_klines(pair, interval=_CANDLE_INTERVAL, limit=100, with_volume=True)
            if candles and len(candles) >= 15:
                price_history[sym]  = [c[0] for c in candles]
                volume_history[sym] = [c[1] for c in candles]
                warmed.append(f"{sym}({len(candles)}@{_CANDLE_INTERVAL})")
            else:
                failed.append(f"{sym}(got {len(candles) if candles else 0})")
        except Exception as e:
            failed.append(f"{sym}(err:{e})")
    # Fallback: seed from 1h CSV data if live klines failed
    if failed:
        import csv as _csv
        data_dir = os.path.join(_BOT_DIR, "data")
        for entry in list(failed):
            sym = entry.split("(")[0]
            csv_path = os.path.join(data_dir, f"{sym}_1h.csv")
            if os.path.exists(csv_path):
                try:
                    closes = []
                    with open(csv_path) as _f:
                        reader = _csv.DictReader(_f)
                        for row in reader:
                            closes.append(float(row["close"]))
                    if len(closes) >= 15:
                        price_history[sym] = closes[-100:]
                        failed.remove(entry)
                        warmed.append(f"{sym}(csv:{len(closes[-100:])})")
                except Exception:
                    pass
    if warmed:
        log(f"   ✅ Candles loaded: {' '.join(warmed)} — RSI/MACD ready immediately")
    if failed:
        log(f"   ⚠️  Candle load failed: {' '.join(failed)} — RSI needs warmup", "WARN")

    # Load 1h candles for ML models (trained on hourly data)
    log("   Loading 1h candles for ML models...")
    refresh_1h_candles()

    seed_existing_positions()
    discover_wallet_tokens()

    iteration           = 0
    sleep_interval      = CHECK_INTERVAL
    run_start           = time.time()
    run_start_str       = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    trades_this_run     = []
    _last_config_reload   = time.time()
    _last_history_save    = time.time()
    _last_state_write     = 0
    _state_last_error     = None   # last state-write error — shown in UI
    _last_deposit_check   = 0
    _last_rebalance       = 0
    _last_rally_refresh   = 0             # v4.9.17: 2h rally state refresh
    _last_1h_refresh      = time.time()   # just loaded at startup
    _last_candle_refresh  = time.time()   # 5-min candle refresh
    _last_override_check  = 0             # manual override file check (every 5 min)
    global usd_bal

    # Seed usd_bal from exchange at startup so deposit watcher
    # doesn't false-fire on every restart (comparing real balance vs 0.0)
    try:
        _startup_bal  = EX.get_balances()
        _live_usd     = _startup_bal.get("USD", 0.0)

        if _max_bal is not None:
            # --max flag: use the lower of live balance and the requested cap
            usd_bal = min(_live_usd, _max_bal)
            if _live_usd < _max_bal:
                log(f"   💵 --max=${_max_bal:.2f} requested but live balance is only ${_live_usd:.2f} — using ${usd_bal:.2f}")
            else:
                log(f"   💵 Starting cash: ${usd_bal:.2f} (capped at --max=${_max_bal:.2f}, live=${_live_usd:.2f})")
        else:
            usd_bal = _live_usd
            log(f"   💵 Starting cash: ${usd_bal:.2f}")

    except Exception as _e:
        usd_bal = 0.0
        log(f"   ⚠️  Could not fetch startup balance: {_e} — deposit watcher will skip first check", "WARN")

    _last_balance_check = time.time()   # suppress immediate balance refresh too

    _load_win_rates()

    while True:
        try:
            iteration += 1
            # ── Load risk mode once per cycle — all logic reads from _active_rp ──
            _cur_mode = refresh_active_rp()
            if iteration == 1 or iteration % 10 == 0:
                log(f"  🎛️  Risk mode: {_cur_mode} | score_floor_base={_active_rp['score_floor_base']} "
                    f"underwater={_active_rp['underwater_pct']}% max_dca={_active_rp['max_dca']} "
                    f"trade_cap=${_active_rp['trade_usd_cap']}")
            check_day_reset()
            prices_now = {}

            # v4.6.0 — ML background checker: update min/max, write labels at 6hr mark
            try:
                def _get_sym_price(sym):
                    ph = price_history.get(sym, [])
                    return ph[-1] if ph else None
                def _get_sell_pct(sym):
                    return TOKEN_SETTINGS.get(sym, {}).get("sell_pct",
                           TOKENS.get(sym, {}).get("sell_pct", 3.0))
                MLD.run_checks(
                    positions=positions,
                    get_price_fn=_get_sym_price,
                    pending_buy_path=None,   # uses default path
                    pending_skip_path=None,
                    db_path=None,
                    sell_pct_fn=_get_sell_pct,
                )
            except Exception as _mld_rc_e:
                pass  # never let background checker crash the main loop

            # Save persist every 5 minutes
            if time.time() - _last_history_save > 300:
                save_persist()
                _last_history_save = time.time()

            # ── Deposit watcher — every 5 minutes ────────────────
            if time.time() - _last_deposit_check > 300:
                try:
                    live_bal = EX.get_balances()
                    new_usd  = live_bal.get("USD", 0.0)
                    # Respect --max cap: never auto-expand above the requested ceiling
                    if _max_bal is not None:
                        new_usd = min(new_usd, _max_bal)
                    if new_usd > usd_bal + 1.0:
                        log(f"  💵 New cash detected: ${usd_bal:.2f} → ${new_usd:.2f} — rebalancing and looking to buy")
                        usd_bal = new_usd
                        _last_balance_check = time.time()
                        # Rebalance so new cash is distributed across tokens immediately
                        rebalance_trade_sizes()
                        _last_rebalance = time.time()
                    for sym, pair in list(TOKENS.items()):
                        if sym in ANALYSIS_ONLY:
                            continue
                        qty = live_bal.get(sym, 0.0)
                        if qty < 0.01:
                            continue
                        if EX.fmt_qty(pair, qty) <= 0:
                            continue  # dust balance — don't seed, slot stays free
                        if sym not in positions:
                            price = get_price(pair)
                            if price:
                                positions[sym] = {
                                    "buy_price":     price,
                                    "peak_price":    price,
                                    "qty":           qty,
                                    "time":          time.time(),
                                    "buy_timestamp": time.time(),
                                    "seeded":        True,
                                }
                                log(f"  📦 Deposit detected: {qty:.4f} {sym} @ ${price:.6f} — tracking, will sell on profit")
                        else:
                            known_qty = positions[sym].get("qty", 0)
                            if qty > known_qty * 1.05:
                                log(f"  📦 {sym} balance increased: {known_qty:.4f} → {qty:.4f} (deposit)")
                                positions[sym]["qty"] = qty
                    _last_deposit_check = time.time()
                except Exception as e:
                    log(f"  ⚠️  Deposit check failed: {e}", "WARN")

            # Every 5 min: check manual_override.txt for BUY/SELL commands
            if time.time() - _last_override_check > 300:
                check_manual_overrides()
                _last_override_check = time.time()

            # Every loop: sell dust positions that have crossed the $1 threshold
            check_dust_positions()

            # Every 60s: refresh candles so RSI/MACD use real OHLC data.
            # Low-volume tokens (ADA, HBAR, DOGE, XLM) use 5m candles because their
            # All tokens use 5m candles — even liquid tokens (BTC/ETH/SOL) produce
            # RSI=100 flatlines in quiet markets when 1m bars show no losses.
            # 5m bars aggregate enough activity for reliable RSI/MACD signals.
            if time.time() - _last_candle_refresh > 60:
                for sym, pair in list(TOKENS.items()):
                    try:
                        candles  = EX.get_klines(pair, interval="5m", limit=100,
                                                 with_volume=True)
                        if candles and len(candles) >= 15:
                            price_history[sym]  = [c[0] for c in candles]
                            volume_history[sym] = [c[1] for c in candles]
                    except Exception:
                        pass
                _last_candle_refresh = time.time()

            # Hourly: reload token config + wallet discovery + win rates
            if time.time() - _last_config_reload > 3600:
                log("🔄 Hourly refresh — reloading token config + wallet scan + win rates")
                load_token_config()
                discover_wallet_tokens()
                _load_win_rates()

                # Hot-reload models if weekly_train.py has written a reload marker
                _reload_marker = os.path.join(MODELS_DIR, ".reload_requested")
                if os.path.exists(_reload_marker):
                    log("🧠 Model reload requested — loading fresh pkl files...")
                    try:
                        load_ml_models()   # reloads per-token market models
                        # Invalidate hold_model cache so it picks up new pkl on next predict
                        import importlib
                        importlib.reload(_HM)          # reload in-place — does NOT rebind the name
                        _HM._model_cache["model"]     = None
                        _HM._model_cache["loaded_at"] = 0
                        log("  ✅ hold_model cache cleared — will reload on next predict")
                        os.remove(_reload_marker)
                        log("  ✅ Model hot-reload complete — marker cleared")
                    except Exception as _e:
                        log(f"  ⚠️  Model reload failed: {_e}", "WARN")
                try:
                    live_bal = EX.get_balances()
                    for sym, pair in list(TOKENS.items()):
                        if sym in ANALYSIS_ONLY:
                            continue
                        qty = live_bal.get(sym, 0.0)
                        if qty < 0.01:
                            continue
                        if EX.fmt_qty(pair, qty) <= 0:
                            log(f"  ⚠️  {sym}: hourly balance {qty:.6f} is dust (below step size) — skipping pick-up", "WARN")
                            continue
                        if sym not in positions:
                            price = get_price(pair)
                            if price:
                                positions[sym] = {
                                    "buy_price":     price,
                                    "peak_price":    price,
                                    "qty":           qty,
                                    "time":          time.time(),
                                    "buy_timestamp": time.time(),
                                    "seeded":        True,
                                }
                                log(f"  📦 Hourly pick-up: {sym} {qty:.4f} @ ${price:.6f} — will sell on profit")
                        else:
                            known_qty = positions[sym].get("qty", 0)
                            if qty > known_qty * 1.05:
                                log(f"  📦 {sym} balance grew: {known_qty:.4f} → {qty:.4f} (deposit detected)")
                                positions[sym]["qty"] = qty
                except Exception as e:
                    log(f"  ⚠️  Mid-run balance check failed: {e}", "WARN")
                _last_config_reload = time.time()

            # ── Fetch all prices ──────────────────────────────────
            try:
                feed = get_all_prices()

                btc_pair = TOKENS.get("BTC", "")
                btc_now  = feed.get(btc_pair, 0)
                # Only append if price changed — stale repeats cause avg_loss=0 → RSI=100
                if btc_now and btc_now != (btc_history[-1] if btc_history else None):
                    btc_history.append(btc_now)
                    if len(btc_history) > 120:
                        btc_history.pop(0)

                eth_pair = TOKENS.get("ETH", "")
                eth_now  = feed.get(eth_pair, 0)
                if eth_now and eth_now != (eth_history[-1] if eth_history else None):
                    eth_history.append(eth_now)
                    if len(eth_history) > 120:
                        eth_history.pop(0)

                global _prev_prices, _spike_token
                _spike_token = None
                for sym, pair in TOKENS.items():
                    price = feed.get(pair, 0)
                    if not price:
                        continue
                    prices_now[sym] = price

                    prev = _prev_prices.get(sym)
                    if prev and prev > 0:
                        cycle_move = abs(price - prev) / prev * 100
                        if cycle_move >= 2.0:
                            direction = "▲" if price > prev else "▼"
                            log(f"  ⚡ SPIKE {sym} {direction}{cycle_move:.1f}% in {sleep_interval}s — emergency mode!")
                            _spike_token = sym

                    if iteration % 15 == 0:   # throttle: append live tick every ~60s not every 4s
                        # Skip if price unchanged — identical repeats cause RSI=100 (avg_loss=0)
                        if not price_history[sym] or price != price_history[sym][-1]:
                            price_history[sym].append(price)
                    # Approximate volume tick: price delta as proxy (real volume fetched at startup)
                    if len(price_history[sym]) >= 2:
                        vol_tick = abs(price_history[sym][-1] - price_history[sym][-2]) * price
                        volume_history[sym].append(vol_tick)
                        if len(volume_history[sym]) > 100:
                            volume_history[sym].pop(0)
                    if len(price_history[sym]) > 100:
                        price_history[sym].pop(0)

                _update_market_pulse(prices_now, _prev_prices)   # v4.9.8: compare BEFORE overwriting
                _prev_prices = dict(prices_now)

            except Exception as e:
                log(f"Price feed error: {e} — using cache", "WARN")
                for sym, pair in TOKENS.items():
                    price = get_price(pair)
                    if price:
                        prices_now[sym] = price

            # ── Two-speed interval ────────────────────────────────
            btc_drop = 0.0
            if len(btc_history) >= 10:
                recent_peak = max(btc_history[-10:])
                btc_drop    = ((recent_peak - btc_history[-1]) / recent_peak) * 100

            in_emergency  = btc_drop >= 2.0 or _spike_token is not None
            _in_emergency = in_emergency
            sleep_interval = CHECK_INTERVAL_EMERGENCY if in_emergency else CHECK_INTERVAL

            if in_emergency and iteration % 5 == 0:
                reason = f"BTC down {btc_drop:.1f}%" if btc_drop >= 2.0 else f"spike on {_spike_token}"
                log(f"  ⚡ EMERGENCY MODE ({reason}) — checking every {sleep_interval}s")

            # Dashboard
            dash_every = 20 if in_emergency else 60
            if iteration % dash_every == 1:
                print_dashboard(prices_now)
                min_trade = min(trade_size(s) for s in TOKENS if s not in ANALYSIS_ONLY)
                if usd_bal < min_trade and len(positions) >= 1:
                    log(f"  💤 Waiting — ${usd_bal:.2f} USD available, need ${min_trade:.2f} to buy. Holding {len(positions)} position(s).")

            # ── Write live state file every 2 minutes ────────────
            if time.time() - _last_state_write >= 120:
                try:
                    token_states = {}
                    for sym in TOKENS:
                        price  = prices_now.get(sym, 0)
                        prices = price_history[sym]
                        rsi    = compute_rsi(prices)
                        stoch  = compute_stoch_rsi(prices)
                        _, _, macd_hist = compute_macd(prices)
                        ema    = compute_ema_cross(prices)
                        vol    = compute_volume_signal(volume_history[sym])
                        trend  = is_uptrend(prices)
                        _, mid, lower = compute_bollinger(prices)
                        pos    = positions.get(sym)

                        skip_reason = ""
                        if sym in positions:
                            gain = ((price - pos["buy_price"]) / pos["buy_price"] * 100) if pos and pos["buy_price"] > 0 else 0
                            skip_reason = f"holding {gain:+.2f}%"
                        elif _stale_prices:
                            skip_reason = "stale prices"
                        elif len(positions) >= MAX_OPEN_TRADES:
                            skip_reason = "max trades open"
                        elif sym not in ANALYSIS_ONLY and btc_crashing():
                            skip_reason = "BTC crashing"
                        elif not trend:
                            skip_reason = "downtrend"
                        elif macd_hist <= 0:
                            skip_reason = "MACD bearish"
                        elif ema == "bear":
                            skip_reason = "EMA bearish"
                        elif stoch > 70:
                            skip_reason = f"StochRSI={stoch:.0f} overbought"
                        elif rsi == 50 and len(prices) < 15:
                            skip_reason = "warming up..."
                        else:
                            skip_reason = "watching for signal"

                        # % change windows — for missed-opportunity chart in UI
                        _ph = price_history[sym]
                        _ph_len = len(_ph)
                        _pct_1h  = round((_ph[-1] - _ph[-60]) / _ph[-60] * 100, 2) if _ph_len >= 60 and _ph[-60] > 0 else None
                        _pct_4h  = round((_ph[-1] - _ph[-240]) / _ph[-240] * 100, 2) if _ph_len >= 240 and _ph[-240] > 0 else None
                        _pct_roc = round(SIG.compute_roc(_ph, period=10), 2) if _ph_len >= 12 else None

                        token_states[sym] = {
                            "price":       price,
                            "rsi":         round(rsi, 1),
                            "stoch_rsi":   round(stoch, 1),
                            "macd_hist":   round(macd_hist, 8),
                            "ema":         ema,
                            "volume":      vol,
                            "trend":       "up" if trend else "down",
                            "skip_reason": skip_reason,
                            "holding":     pos is not None,
                            "buy_price":   pos["buy_price"] if pos else 0,
                            "qty":         pos["qty"] if pos else 0,
                            "seeded":      pos.get("seeded", False) if pos else False,
                            "pct_1h":      _pct_1h,   # % change vs 60 min ago
                            "pct_4h":      _pct_4h,   # % change vs 4h ago
                            "pct_roc":     _pct_roc,  # 10-period ROC (most recent momentum)
                        }

                    fg_val, fg_label = _fear_greed_cache["value"], _fear_greed_cache["label"]
                    state = {
                        "updated":          datetime.now().isoformat(),
                        "version":          BOT_VERSION,
                        "iteration":        iteration,
                        "exchange":         _EXCH_NAME,
                        "mode":             "emergency" if in_emergency else "normal",
                        "btc_drop":         round(btc_drop, 2),
                        "price_source":     _last_price_source,
                        "stale":            _stale_prices,
                        "capital":          trading_capital,
                        "usd_balance":      usd_bal,
                        "daily_profit":     daily_profit,
                        "monthly_profit":   monthly_profit,
                        "all_time":         total_all_profit,
                        "all_time_losses":  total_all_losses,
                        "all_time_net":     round(total_all_profit + total_all_losses, 4),
                        "fees_paid":        round(total_fees_paid, 4),
                        "fear_greed":       fg_val,
                        "fear_greed_label": fg_label,
                        "strategy":         ACTIVE_STRATEGY,
                        "risk_mode":        _cur_mode,
                        "open_positions":   len(positions),
                        "tokens":           token_states,
                        "trades_this_run":  trades_this_run[-50:],
                        "allocation":       {s: TOKEN_SETTINGS[s].get("trade_usd", 0)
                                             for s in TOKEN_SETTINGS if s not in ANALYSIS_ONLY},
                    }
                    state["last_error"] = _state_last_error
                    with open(STATE_FILE, "w") as f:
                        json.dump(state, f, indent=2, default=str)
                    _last_state_write = time.time()
                    _state_last_error = None   # clear on success
                except Exception as _e:
                    _state_last_error = str(_e)
                    log(f"State write error: {_e}", "WARN")
                    # Write minimal error state so UI always has something to show
                    try:
                        with open(STATE_FILE, "w") as f:
                            json.dump({
                                "updated":    datetime.now().isoformat(),
                                "error":      str(_e),
                                "last_error": str(_e),
                            }, f)
                        _last_state_write = time.time()
                    except Exception:
                        pass

            # Balance refresh every 30 minutes
            if time.time() - _last_balance_check > 1800:
                try:
                    balances = EX.get_balances()
                    usd_bal  = balances.get("USD", 0)
                    _last_balance_check = time.time()
                    log(f"  💰 Balance refresh: ${usd_bal:.2f} USD available")
                except Exception as e:
                    log(f"Balance error: {e}", "WARN")

            # Rebalance trade sizes every 2 hours
            if time.time() - _last_rebalance > 7200:
                rebalance_trade_sizes()
                _last_rebalance = time.time()

            # Rotate log if overdue (v4.9.12)
            if time.time() - _last_1h_refresh > 3600:
                _rotate_log_if_needed()

            # Refresh 1h candles for ML models every hour
            if time.time() - _last_1h_refresh > 3600:
                refresh_1h_candles()
                _last_1h_refresh = time.time()

            # Warn if 1h candles are stale (no successful refresh in >2h)
            stale_syms = [sym for sym, h in price_history_1h.items()
                          if sym not in ANALYSIS_ONLY and len(h) < 30]
            if stale_syms and time.time() - _last_1h_refresh > 7200:
                log(f"  ⚠️  ML DATA STALE — 1h candles missing for: {', '.join(stale_syms)}"
                    f" — ML predictions disabled for these tokens. Check exchange connection.", "WARN")

            # v4.9.17: Rally state refresh — every 2h using hourly candle data
            if time.time() - _last_rally_refresh >= _RALLY_2H_INTERVAL:
                for _sym in TRADEABLE_SYMBOLS:
                    _ph2h = price_history_1h.get(_sym, [])
                    _pr   = prices_now.get(_sym, 0.0)
                    if _ph2h and _pr > 0:
                        _RD.update_rally_state(_sym, _pr, _ph2h)
                _last_rally_refresh = time.time()

            # ── Auto-aggression: adjust sell_pct / buy_dip each cycle ──
            apply_aggression_to_settings()

            # ── Score & rank all tokens ───────────────────────────
            scored = []
            for sym in TOKENS:
                if sym in ANALYSIS_ONLY:
                    continue  # BTC/ETH: market context only
                price = prices_now.get(sym)
                if not price:
                    continue
                sc, detail = score_token(sym, price)
                scored.append((sym, price, sc, detail))
            scored.sort(key=lambda x: -x[2])

            if iteration % 15 == 1:
                ranking = "  ".join(f"{s}={sc:.0f}" for s, _, sc, _ in scored)
                log(f"  📊 Token ranking: {ranking}")

            # ── Signals (scored order) ────────────────────────────
            for sym, price, score, score_detail in scored:
                pair = TOKENS[sym]

                if sym in positions and positions[sym]["buy_price"] <= 0:
                    positions[sym]["buy_price"] = price
                    log(f"  🔧 Fixed {sym} buy_price → ${price:.6f}")

                if sym in positions:
                    current_peak = positions[sym].get("peak_price", positions[sym]["buy_price"])
                    if price > current_peak:
                        positions[sym]["peak_price"] = price

                # SELL
                cooldown_until = positions.get(sym, {}).get("_sell_cooldown", 0)
                if cooldown_until and time.time() < cooldown_until:
                    pass  # skip sell attempt during cooldown
                elif should_sell(sym, price):
                    pos    = positions[sym]
                    # ── Qty guard: verify sell qty is valid before placing order ──
                    # pos["qty"] is what we recorded at buy time. After exchange fills
                    # there can be tiny rounding differences. Always check the actual
                    # exchange balance first; fall back to pos["qty"] only if unavailable.
                    sell_qty = pos["qty"]
                    try:
                        live_bal = EX.get_balances()
                        live_qty = live_bal.get(sym, 0.0)
                        if live_qty > 0:
                            sell_qty = live_qty
                    except Exception:
                        pass  # network error — use stored qty
                    # Verify the final qty rounds to something positive
                    rounded_qty = EX.fmt_qty(pair, sell_qty)
                    if rounded_qty <= 0:
                        log(f"  ⚠️  {sym}: sell qty rounds to 0 (raw={sell_qty:.8f}) — "
                            f"position is dust, removing", "WARN")
                        del positions[sym]
                        save_persist()
                        continue

                    gross_profit = (price - pos["buy_price"]) * sell_qty if pos["buy_price"] > 0 else 0.0
                    buy_fee      = pos["buy_price"] * sell_qty * TAKER_FEE
                    sell_fee     = price * sell_qty * TAKER_FEE
                    total_fees   = buy_fee + sell_fee
                    profit       = gross_profit - total_fees   # TRUE net profit after fees
                    gain_pct_net = ((price * (1 - TAKER_FEE) - pos["buy_price"] * (1 + TAKER_FEE))
                                    / (pos["buy_price"] * (1 + TAKER_FEE)) * 100) if pos["buy_price"] > 0 else 0.0
                    trade_id     = pos.get("trade_id", "")
                    log(f"  💸 FEE CHECK {sym}: gross={gross_profit:+.4f} buy_fee={buy_fee:.4f} "
                        f"sell_fee={sell_fee:.4f} → net={profit:+.4f} | gain_net={gain_pct_net:+.3f}%"
                        + (f" | trade_id={trade_id}" if trade_id else ""))
                    try:
                        use_market = in_emergency and btc_crashing()
                        if use_market:
                            log(f"  🚨 Market sell {sym} — emergency exit, guarantee fill")
                        result = EX.place_sell(pair, sell_qty, price, market=use_market)
                        trades_this_run.append({"sym": sym, "side": "SELL", "price": price,
                                                "qty": sell_qty, "profit": profit,
                                                "trade_id": trade_id})
                        journal({"type": "SELL", "sym": sym, "price": price,
                                 "qty": sell_qty, "buy_price": pos["buy_price"],
                                 "gross_profit": round(gross_profit, 4),
                                 "fees": round(total_fees, 4),
                                 "profit": round(profit, 4),
                                 "gain_pct_net": round(gain_pct_net, 4),
                                 "held_secs": int(time.time() - pos["time"]),
                                 "seeded": pos.get("seeded", False),
                                 "emergency": use_market,
                                 "score": score,
                                 "reason": pos.get("sell_reason", "rule"),
                                 "trade_id": trade_id})
                        # Label hold_model samples from this trade now that outcome is known
                        try:
                            buy_ts = pos.get("buy_timestamp", pos.get("time", 0))
                            n_labeled = _HM.label_closed_trade(buy_ts, price, pos["buy_price"])
                            if n_labeled:
                                log(f"  🧠 hold_model: {n_labeled} hold samples labeled for {sym}")
                        except Exception as _hm_e:
                            log(f"  ⚠️  hold_model label error: {_hm_e}", "WARN")
                        # v4.6.0 — write actual outcome to SQLite ML database
                        if trade_id:
                            try:
                                _held_h = (time.time() - pos.get("time", time.time())) / 3600
                                MLD.write_actual_outcome(
                                    trade_id=trade_id,
                                    net_usd=round(profit, 4),
                                    hold_hours=round(_held_h, 4),
                                    exit_reason=pos.get("sell_reason", "rule"),
                                )
                            except Exception as _mld_e:
                                log(f"  ⚠️  ml_data outcome error: {_mld_e}", "WARN")
                        # v4.7.0 — log sell decision and start 6hr post-sell tracking
                        try:
                            _held_h_sell = (time.time() - pos.get("time", time.time())) / 3600
                            _sell_log_id = str(_uuid.uuid4()).replace("-", "")[:12]
                            _sell_indic = {}  # indicators not available at this scope; use empty
                            MLD.insert_sell(
                                log_id=_sell_log_id,
                                trade_id=trade_id or "",
                                symbol=sym,
                                sell_price=price,
                                exit_reason=pos.get("sell_reason", "rule"),
                                buy_price=pos.get("buy_price", price),
                                net_usd=round(profit, 4),
                                hold_hours=round(_held_h_sell, 4),
                                peak_price_seen=pos.get("peak_price", price),
                                score_hold_at_sell=pos.get("last_score_hold", 0.0),
                                indicators=_sell_indic,
                            )
                            MLD.add_pending_sell(
                                log_id=_sell_log_id,
                                symbol=sym,
                                sell_price=price,
                                sell_pct=TOKEN_SETTINGS.get(sym, {}).get("sell_pct",
                                         TOKENS.get(sym, {}).get("sell_pct", 3.0)),
                            )
                            log(f"  🗄  ML data: sell recorded [{_sell_log_id}]")
                        except Exception as _mld_sell_e:
                            log(f"  ⚠️  ml_data insert_sell error: {_mld_sell_e}", "WARN")
                        # v4.7.0 — clear hold state tracker for this trade
                        if trade_id:
                            _hold_last.pop(trade_id, None)
                        # v5.1.0: clear rally overrides so next fresh buy uses normal sizing
                        if pos.get("rally_mode"):
                            TOKEN_SETTINGS.get(sym, {}).pop("_rally_spike_activate", None)
                            TOKEN_SETTINGS.get(sym, {}).pop("_rally_trail_pct", None)
                            log(f"  🟢 RALLY: cleared overrides for {sym} after sell")
                        del positions[sym]
                        # v4.8.4 — ML-exit re-entry guard
                        # If ML triggered this sell, block fresh re-entry for
                        # 15 min (or until ML votes BUY). Prevents the pattern
                        # where ml_sell clears position and signals immediately
                        # re-enter the same token 7 seconds later at a higher
                        # price. Only ml_sell sets this — other sell reasons
                        # (time_force_sell, trailing_stop, sig_hold_exit) do not.
                        _sell_reason = pos.get("sell_reason", "")
                        if _sell_reason == "ml_sell":
                            _ml_cd = _active_rp["post_ml_cooldown"]   # LOW=1800 MED=900 HIGH=600
                            bot_ml.set_post_ml_sell(sym, _ml_cd)
                            log(f"  ⏳ {sym} — ml_sell cooldown set ({_ml_cd//60}m, {read_risk_mode()} mode) "
                                f"— re-entry blocked until ML votes BUY or timer expires")
                        # v4.9.9 Bug 3: general re-buy cooldown after any sell
                        # Prevents chasing rally by immediately rebuying a token just sold.
                        # crash_stoploss is exempt — we want to re-enter after a crash.
                        # v4.9.17: rally confirmed tokens also skip cooldown (zero rebuy delay)
                        if "crash_stoploss" not in _sell_reason:
                            _rbc_secs = _active_rp.get("rebuy_cooldown_secs", 7200)
                            if _RD.get_rally_state(sym).get("confirmed"):
                                _rbc_secs = 0
                                log(f"  🟢 RALLY: zero rebuy cooldown for {sym} (rally confirmed)")
                            if _rbc_secs > 0:
                                _rebuy_cooldown[sym] = time.time() + _rbc_secs
                                log(f"  ⏳ {sym} — rebuy cooldown set ({_rbc_secs//3600:.1f}h, "
                                    f"{read_risk_mode()} mode) — re-buy blocked")
                        record_profit(profit, fees=total_fees)
                        # Refresh cash balance immediately after sell
                        _sell_proceeds = sell_qty * price
                        try:
                            _post_sell_bal = EX.get_balances()
                            usd_bal = _post_sell_bal.get("USD", usd_bal + _sell_proceeds)
                            _last_balance_check = time.time()
                        except Exception:
                            usd_bal += _sell_proceeds  # estimate
                        # Rebalance trade sizes after every sell
                        rebalance_trade_sizes()
                        _last_rebalance = time.time()
                        # v4.9.14 — notify capital_manager of win, check reset conditions
                        try:
                            _cm_held = int(time.time() - pos.get("time", time.time()))
                            _CM.record_win(sym, profit, _cm_held)
                            _CM.check_and_reset(daily_profit, combined_market_signal(), _market_pulse)
                        except Exception as _cm_e:
                            log(f"  ⚠️  capital_manager record_win error: {_cm_e}", "WARN")
                    except Exception as e:
                        log(f"  ❌ Sell error {sym}: {e}", "ERROR")
                        # If exchange says insufficient balance, verify actual qty
                        if "insufficient balance" in str(e).lower() or "-2010" in str(e):
                            try:
                                real_bal = EX.get_balances()
                                real_qty = real_bal.get(sym, 0.0)
                                min_qty  = EX.fmt_qty(pair, real_qty)
                                if min_qty <= 0:
                                    log(f"  🗑  {sym}: no balance on exchange — removing position", "WARN")
                                    del positions[sym]
                                    save_persist()
                                else:
                                    notional = real_qty * price
                                    min_usd  = EX.min_order_usd(pair)
                                    if notional < min_usd:
                                        log(f"  🗑  {sym}: dust position ${notional:.2f} < ${min_usd:.0f} minimum — dropping", "WARN")
                                        del positions[sym]
                                        save_persist()
                                    else:
                                        old_qty = positions[sym]["qty"]
                                        positions[sym]["qty"] = real_qty
                                        log(f"  🔧 {sym}: corrected qty {old_qty:.4f} → {real_qty:.4f} (from exchange)", "WARN")
                                        save_persist()
                            except Exception as e2:
                                log(f"  ⚠️  Could not verify {sym} balance: {e2}", "WARN")
                                positions[sym]["_sell_cooldown"] = time.time() + 60
                        # MIN_NOTIONAL = position is dust, not sellable
                        elif "MIN_NOTIONAL" in str(e) or "-1013" in str(e):
                            notional = positions[sym]["qty"] * price
                            log(f"  🗑  {sym}: dust position ${notional:.4f} below exchange minimum — dropping", "WARN")
                            del positions[sym]

                # BUY (fresh entry) or DCA (add to existing position)
                # Bug 6 fix: dynamic score floor — threshold adjusts with Fear & Greed
                # v4.7.8: per-token floor — ADA/XRP/etc. have lower structural scores in Greed
                # v4.8.1: time-risk floor — raises bar during dip windows (22:00, 05:00, 18:00 UTC, Mon)
                elif sym not in positions and not read_model_only_mode() and score < time_risk_token_score_floor(sym):
                    _floor = time_risk_token_score_floor(sym)
                    _tr_pen = time_risk_floor_penalty()
                    fg_val, fg_lbl = _fear_greed_cache["value"], _fear_greed_cache["label"]
                    _tr_note = f" +{_tr_pen}pts time-risk" if _tr_pen > 0 else ""
                    log(f"  ⛔ {sym}: score={score:.0f} below floor ({_floor}{_tr_note}) "
                        f"[F&G={fg_val} {fg_lbl}] — skip buy")
                    # v4.9.20 — record main-loop score-gate skip in ML DB (was missing, Actions tab empty)
                    # v4.9.21 — also write to JSONL via log_decision_data() so Actions tab sees it
                    #            (v4.9.20 only wrote to SQLite; log_decision_data feeds the JSONL)
                    try:
                        _sg_reason = f"SCORE_GATE: score={score:.0f}<floor={_floor}"
                        _sg_indic  = {"sig_score": score, "score_floor": _floor,
                                      "fg_value": fg_val, "n_positions_open": len(positions)}
                        log_decision_data(sym, price, "SKIP", _sg_reason, indicators=_sg_indic)
                        _sk_id = str(_uuid.uuid4()).replace("-", "")[:12]
                        MLD.insert_skip(_sk_id, sym, price, _sg_reason, _sg_indic,
                                        **bot_ml.get_last_votes(sym))
                        MLD.add_pending_skip(_sk_id, sym, price)
                    except Exception as _sg_e:
                        log(f"  ⚠️  ml_data score_gate skip error: {_sg_e}", "WARN")
                    continue
                elif sym not in positions or _should_dca(sym, price, compute_rsi(price_history[sym]), usd_bal)[0]:
                    if sym in positions:
                        # DCA path: log reason, real USD already checked in _should_dca above
                        _, dca_reason = _should_dca(sym, price, compute_rsi(price_history[sym]), usd_bal)
                        log(f"  ➕ {sym} — DCA check: {dca_reason}")
                    # Use ML semi-veto reduced size if set, then clear it
                    _override = TOKEN_SETTINGS[sym].pop("_size_override", None)
                    size = _override if _override else trade_size(sym)
                    size *= _pulse_size_factor()   # v4.9.8: 70% during post-STABILIZED dip-buy window
                    # v4.9.17: Rally mode — override size when rally confirmed on this token
                    _rally_st = _RD.get_rally_state(sym)
                    _is_rally_buy = (_rally_st.get("confirmed") and _rally_st.get("price_rising")
                                     and sym not in positions)
                    if _is_rally_buy:
                        _rmode = read_risk_mode()
                        _rally_usd = min(usd_bal * 0.40, RALLY_MAX_USD.get(_rmode, 100.0))
                        _min_trade = max(EX.min_order_usd(TOKENS[sym]), 20.0)
                        if _rally_usd >= _min_trade:
                            size = _rally_usd
                            TOKEN_SETTINGS[sym]["_rally_spike_activate"] = RALLY_SPIKE_ACTIVATE.get(_rmode, 2.5)
                            TOKEN_SETTINGS[sym]["_rally_trail_pct"]      = RALLY_TRAIL_PCT.get(_rmode, 1.0)
                            log(f"  🟢 RALLY BUY {sym}: size=${size:.2f} "
                                f"spike_activate={TOKEN_SETTINGS[sym]['_rally_spike_activate']}% "
                                f"trail={TOKEN_SETTINGS[sym]['_rally_trail_pct']}%")
                    if usd_bal < size:
                        continue
                    # ── Pre-buy qty sanity check ───────────────────────────────
                    # Whole-number tokens (XRP, DOGE, ADA, XLM, HBAR) need at
                    # least 1 full unit AFTER exchange fees (~0.1% taker).
                    # If $size / price < 1.005, the fill may land below 1 unit
                    # and create a dust position immediately.  Skip that buy.
                    raw_qty_estimate = size / price if price > 0 else 0
                    if EX.fmt_qty(pair, raw_qty_estimate * 0.999) <= 0:
                        log(f"  ⚠️  {sym}: ${size:.2f} @ ${price:.4f} would yield dust qty "
                            f"({raw_qty_estimate:.4f} → rounds to 0 after fees) — skipping buy", "WARN")
                        continue
                    if time.time() < _auth_error_until:
                        remaining = int((_auth_error_until - time.time()) / 60)
                        if sym == list(TOKENS.keys())[0]:
                            log(f"  🔐 Auth error cooldown active — buys paused {remaining}m", "WARN")
                        continue
                    if time.time() < _buy_error_cooldown.get(sym, 0):
                        continue   # exchange rejected this sym recently — wait it out silently
                    if not should_buy(sym, price):
                        continue
                    try:
                        order = EX.place_buy(pair, size, price)
                        qty   = float(order.get("qty", size / price))
                        # Phantom prevention (Bug fix): if exchange rejected the order
                        # and returned qty=0, do NOT create a position — it will be
                        # stuck forever since there is nothing to sell.
                        if qty <= 0:
                            _buy_error_cooldown[sym] = time.time() + 300   # 5-min cooldown
                            log(f"  ⚠️  {sym}: buy returned qty=0 — order likely rejected, "
                                f"skipping position creation (5 min cooldown)", "WARN")
                            continue
                        if sym in positions:
                            # DCA: update weighted-average buy price and total qty
                            old_qty  = positions[sym]["qty"]
                            old_cost = positions[sym]["buy_price"] * old_qty
                            new_qty  = old_qty + qty
                            new_avg  = (old_cost + size) / new_qty if new_qty > 0 else price
                            dca_n    = positions[sym].get("dca_count", 0) + 1
                            positions[sym]["buy_price"] = new_avg
                            positions[sym]["qty"]       = new_qty
                            positions[sym]["dca_count"] = dca_n
                            log(f"  ➕ DCA#{dca_n} {qty:.4f} {sym} @ ${price:.6f} "
                                f"(${size:.2f}) new_avg=${new_avg:.6f} [score={score:.0f}]")
                            journal({"type": "DCA", "sym": sym, "price": price,
                                     "qty": qty, "spent": round(size, 2), "score": score,
                                     "dca_n": dca_n, "new_avg": new_avg})
                        else:
                            # v4.9.20 fix: removed `import uuid as _uuid` here — it made _uuid a
                            # local variable throughout run(), causing UnboundLocalError at the sell
                            # path (line ~5761) when a sell executed before a buy in the same cycle.
                            # _uuid is already imported at module level (line 373).
                            _trade_id = str(_uuid.uuid4())[:12]   # short unique ID e.g. "a3f1-bc29-44d"
                            positions[sym] = {
                                "buy_price":       price,
                                "peak_price":      price,
                                "qty":             qty,
                                "time":            time.time(),
                                "buy_timestamp":   time.time(),
                                "dca_count":       0,
                                "trade_id":        _trade_id,
                                # v4.7.7: lock sell target at buy time so F&G
                                # regime shifts don't silently raise the exit bar
                                "sell_target_pct": sell_target(),
                            }
                            # v5.1.0: persist rally overrides in position so they
                            # survive a bot restart (TOKEN_SETTINGS is ephemeral)
                            if _is_rally_buy:
                                positions[sym]["rally_mode"]            = True
                                positions[sym]["_rally_spike_activate"] = TOKEN_SETTINGS[sym].get("_rally_spike_activate")
                                positions[sym]["_rally_trail_pct"]      = TOKEN_SETTINGS[sym].get("_rally_trail_pct")
                            log(f"  ✅ BOUGHT {qty:.4f} {sym} @ ${price:.6f} (${size:.2f}) "
                                f"[score={score:.0f}] [trade_id={_trade_id}]")
                            log(f"  📋 BUY REASON [{_trade_id}]: {score_detail} | F&G={_fear_greed_cache['value']} BTC={combined_market_signal()}")
                            journal({"type": "BUY", "sym": sym, "price": price,
                                     "qty": qty, "spent": round(size, 2), "score": score,
                                     "score_detail": score_detail, "trade_id": _trade_id,
                                     "fg": _fear_greed_cache["value"],
                                     "btc_signal": combined_market_signal()})
                            # v4.9.14 — notify capital_manager of new buy (starts streak clock)
                            try:
                                _CM.record_buy(sym)
                            except Exception as _cm_e:
                                log(f"  ⚠️  capital_manager record_buy error: {_cm_e}", "WARN")
                            # v4.6.0 — write buy decision to SQLite ML database
                            if _mld_buy_ctx.get("symbol") == sym:
                                try:
                                    MLD.insert_buy(
                                        log_id=_mld_buy_ctx["log_id"],
                                        trade_id=_trade_id,
                                        symbol=sym,
                                        price=price,
                                        reason=_mld_buy_ctx.get("reason", ""),
                                        indicators=_mld_buy_ctx.get("indicators", {}),
                                        **bot_ml.get_last_votes(sym),
                                    )
                                    MLD.add_pending_buy(
                                        log_id=_mld_buy_ctx["log_id"],
                                        trade_id=_trade_id,
                                        symbol=sym,
                                        buy_price=price,
                                    )
                                    log(f"  🗄  ML data: buy recorded [{_mld_buy_ctx['log_id']}]")
                                except Exception as _mld_e:
                                    log(f"  ⚠️  ml_data insert_buy error: {_mld_e}", "WARN")
                                finally:
                                    _mld_buy_ctx.clear()
                        # v4.9.8: track post-STABILIZED dip-buy quota
                        if _market_pulse["state"] == "STABILIZED":
                            _market_pulse["dip_buy_count"] += 1
                            _dib_remaining = PULSE_DIP_BUY_MAX - _market_pulse["dip_buy_count"]
                            if _dib_remaining > 0:
                                log(f"  📊 PULSE dip-buy #{_market_pulse['dip_buy_count']}/{PULSE_DIP_BUY_MAX} "
                                    f"at {int(PULSE_DIP_BUY_SIZE_PCT*100)}% size — {_dib_remaining} remaining")
                            else:
                                log(f"  📊 PULSE dip-buy quota reached ({PULSE_DIP_BUY_MAX}/{PULSE_DIP_BUY_MAX}) "
                                    f"— subsequent buys at full size")
                        trades_this_run.append({"sym": sym, "side": "BUY", "price": price,
                                                "qty": qty, "profit": 0,
                                                "trade_id": positions[sym].get("trade_id", "")})
                        usd_bal -= size
                    except Exception as e:
                        log(f"  ❌ Buy error {sym}: {e}", "ERROR")
                        if any(x in str(e) for x in ("401", "403", "Invalid API-key", "IP")):
                            _auth_error_until = time.time() + 1800
                            msg = (f"🚨 AUTH ERROR on {sym} buy: {e} — "
                                   f"check API key/IP whitelist. Halting buys 30 min.")
                            log(msg, "ERROR")
                            notify("🚨 Auth Error — buys halted", msg)
                        elif any(x in str(e) for x in ("LOT_SIZE", "-1013", "-1100", "MIN_NOTIONAL", "PRICE_FILTER")):
                            _buy_error_cooldown[sym] = time.time() + 1800   # 30-min cooldown — exchange rule mismatch
                            log(f"  ⏸  {sym}: exchange rejected buy ({e}) — 30 min cooldown", "WARN")
                        elif "-2010" in str(e) or "insufficient balance" in str(e).lower():
                            # v4.9.27: Binance rejected due to low balance. Refresh real balance
                            # and add a 5-min cooldown so we don't retry every cycle.
                            try:
                                real_usdt = EX.get_balances().get("USDT", 0.0)
                                usd_bal   = real_usdt
                                log(f"  💵 Balance refreshed after -2010: ${usd_bal:.2f} USDT", "WARN")
                            except Exception as _be:
                                log(f"  ⚠️  Balance refresh failed: {_be}", "WARN")
                            _buy_error_cooldown[sym] = time.time() + 300   # 5-min cooldown
                            log(f"  ⏸  {sym}: insufficient balance — 5 min cooldown", "WARN")

        except KeyboardInterrupt:
            log("\n🛑 Ctrl+C received — saving state before exit...")
            save_persist()
            log(f"   ✅ State saved → {PERSIST_FILE}")
            _print_run_summary(run_start, run_start_str, trades_this_run)
            notify("🛑 Bot stopped",
                   f"Stopped after {_runtime_str(run_start)}\n"
                   f"Trades: {len(trades_this_run)} | Profit: ${daily_profit:.2f} today",
                   priority="default")
            break
        except Exception as e:
            log(f"Loop error: {e}", "ERROR")
            notify("🚨 Bot crashed!", f"Error: {e}\nToday: ${daily_profit:.2f} | Capital: ${trading_capital:.2f}")

        time.sleep(sleep_interval)


# ══════════════════════════════════════════════════════════════
if __name__ == "__main__":
    run()