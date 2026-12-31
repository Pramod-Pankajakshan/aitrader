# SimpleBot v5.0.0 — Complete Buy & Sell Rules Reference

**Purpose**: Authoritative reference for all conditions that govern entry and exit decisions.
**Bot**: SimpleBot v5.0.0 · Binance.US · Altcoin pairs (USDT)
**Last updated**: 2026-09-20

---

## RISK MODE PARAMETERS

| Parameter | LOW | MEDIUM | HIGH |
|---|---|---|---|
| `score_floor_base` | 60 | 52 | 45 |
| `max_dca` | 2 | 4 | 4 |
| `dca_ladder` (%) | [5.0, 10.0] | [3.0, 6.0, 10.0, 15.0] | [3.0, 6.0, 10.0, 15.0] |
| `dca_max_token_pct` | 25% | 35% | 40% |
| `trade_usd_cap` | $12 | $20 | $25 |
| `min_sell_pct` | 2.5% | 1.88% | 1.5% |
| `time_penalty` (score pts) | +10 | +8 | +5 |
| `post_ml_cooldown` | 1800s (30m) | 900s (15m) | 600s (10m) |
| `force_sell_roi` | 0.2% | 1.0% | 2.0% |
| `rebuy_cooldown_secs` | 10800s (3h) | 7200s (2h) | 3600s (1h) |

---

## GLOBAL CONSTANTS (never change)

| Constant | Value | Meaning |
|---|---|---|
| `TAKER_FEE` | 0.1% per side | Binance.US standard |
| `MIN_NET_GAIN_PCT` | 0.2% | Break-even after round-trip fees |
| `BTC_CRASH_PCT` | **5.0%** (dip_buy), 4.0% (momentum), 3.0% (scalp) | BTC drop from 20-bar high = crash. Value comes from `ACTIVE_STRATEGY="dip_buy"` → 5.0% is live value |
| `MAX_OPEN_TRADES` | 12 | Hard cap on fresh-buy positions |
| `DAILY_TARGET` | $10 | Day's profit goal |
| `FORCE_SELL_MIN_GAIN` | 0.2% | Minimum profit for time-force sell |
| `STOPLOSS_COOLDOWN_SECS` | 1800s | 30m cooldown after crash stoploss |
| `DCA_SCORE_MIN` | 55 | Minimum RSI-score to allow DCA |
| `DCA_STABILIZE_WINDOW` | 90 min | Window for stabilization check |
| `DCA_STABILIZE_PCT` | 0.5% | Max avg drop to allow DCA |
| `SPIKE_BASE_ACTIVATE_PCT` | 5.0% | Base peak gain to arm spike trailing stop |
| `SPIKE_TRAIL_PCT` | 1.0% | Default trail % below spike peak |
| `SPIKE_COOLDOWN_BASE_MINS` | 20 min | Base cooldown after spike sell |
| `MOMENTUM_HOLD_SURGE_PCT` | 4.0% | BTC/ETH surge % to pause sell |
| `MOMENTUM_HOLD_MINUTES` | 5 min | How long to pause sell during surge |
| `MOMENTUM_HOLD_TARGET_PCT` | 3.5% | Better profit target during surge pause |

---

## DYNAMIC SCORE FLOOR (for buys)

Score floor is computed as: `token_score_floor(sym) + time_risk_floor_penalty()`

### Base floor by Fear & Greed

Offset = `score_floor_base - 52` (MEDIUM=52 baseline → offset 0; LOW=60 → +8; HIGH=45 → -7)

| F&G Range | Label | Base (MEDIUM, offset=0) | LOW (+8) | HIGH (−7) |
|---|---|---|---|---|
| 0–24 | Extreme Fear | 33 | 41 | 26 |
| 25–35 | Fear | 37 | 45 | 30 |
| 36–59 | Neutral | 45 | 53 | 38 |
| 60–79 | Greed | 52 | 60 | 45 |
| 80+ | Extreme Greed | 58 | 66 | 51 |

**These values are confirmed by test_dynamic_score_floor.py** (TestScoreFloorValues — 12 tests covering all F&G band boundaries for MEDIUM mode).

### Per-token floor overrides (takes LOWER of global vs token floor)

| Token | Token Floor |
|---|---|
| ADA, SOL | 43 |
| LINK, XLM, HBAR | 42 |
| XRP, DOGE, RENDER | 40 |

### Time-risk penalty (added to final floor, scales with risk mode)

Formula from `time_risk_floor_penalty()`:
```
_pen = _active_rp["time_penalty"]       # LOW=10, MED=8, HIGH=5
_mon = max(3, _pen - 3)                 # Monday-only (lighter): LOW=7, MED=5, HIGH=3
_cap = _pen + 2                         # both together cap: LOW=12, MED=10, HIGH=7
```

| Condition | LOW | MEDIUM | HIGH |
|---|---|---|---|
| Danger hour only | +10 pts | +8 pts | +5 pts |
| Monday only | +7 pts | +5 pts | +3 pts |
| Both danger hour AND Monday | +12 pts | +10 pts | +7 pts |
| Safe window | +0 | +0 | +0 |

**Effective floor during danger hour (score_floor_base + time_penalty)**:
- LOW: 60 + 10 = **70** (confirmed by test)
- MEDIUM: 52 + 8 = **60** (confirmed by test)
- HIGH: 45 + 5 = **50** (confirmed by test)

**Computed danger hours from dip_windows.json**: [3, 7, 8, 10, 17, 18, 22] UTC (refreshed hourly)  
**Fallback hardcoded hours**: {5, 18, 22} UTC (used if file missing or empty)

---

## DYNAMIC SELL TARGET

Effective sell target = `min(TOKEN_SETTINGS[sym]["sell_pct"], sell_target())`  
`sell_target()` is locked at buy time (stored in position) to prevent regime-shift manipulation.

| F&G Range | Dynamic Target | Enforced Minimum |
|---|---|---|
| 0–24 | 1.2% | LOW=2.5%, MED=1.88%, HIGH=1.5% |
| 25–35 | 1.5% | (same) |
| 36–59 | 2.5% | (same) |
| 60–79 | 3.0% | (same) |
| 80+ | 3.5% | (same) |

---

## DYNAMIC HOLD LIMIT (`hold_limit_hours`)

| F&G Range | Hold Limit |
|---|---|
| 0–24 | 2 hours |
| 25–35 | 3 hours |
| 36–59 | 5 hours |
| 60–79 | 24 hours |
| 80+ | 48 hours |

---

## 3-MODEL ML ARCHITECTURE (v5.0.0)

### Overview

Three models always run on every buy check. Votes always logged to DB regardless of any flag.

```
bot_ml.predict(sym, prices, volumes, context)
  ├── model_price_rise.predict()   ← ALWAYS runs (mandatory)
  ├── model_experience.predict()   ← ALWAYS runs (returns None if no pkl)
  └── model_rule.predict()         ← ALWAYS runs (returns None if no pkl)
       ↓
  votes stored in _last_votes[sym] → written to buy_decisions/skip_decisions DB
       ↓
  3model_decision_enabled?
    false → PriceRise decides alone (old safe behaviour, default)
    true  → full decision table (see below)
```

### Models

| Model | File | Scope | Features |
|---|---|---|---|
| **PriceRise** | `model_price_rise.py` | Per-symbol | OHLCV candle indicators (XGB+RF+GB ensemble) |
| **ExperienceModel** | `model_experience.py` | Per-symbol | Trade history: win_rate, streak, days_since_win, avg_hold + context |
| **RuleModel** | `model_rule.py` | Global (one model) | Market conditions: sig_score, btc_rsi, fg_value, momentum, fg_zone, hour, weekend |

### Decision Table (when `3model_decision_enabled: true`)

| PriceRise | ExperienceModel | RuleModel | Final Decision |
|---|---|---|---|
| BUY | any | any | **BUY** — PR always wins on BUY |
| SELL | any | any | **SELL** — hard veto |
| HOLD | BUY | BUY | **BUY** — both sub-models override HOLD |
| HOLD | BUY | HOLD/None | **HOLD** — need both to override |
| HOLD | HOLD/None | BUY | **HOLD** — need both to override |
| HOLD | HOLD | HOLD | **HOLD** |

### Config (`model_only_config.json`)

| Flag | Default | Effect |
|---|---|---|
| `enabled` | false | Enables model_only buy mode (signal floor bypassed) |
| `experience_model_enabled` | false | Loads `{sym}_experience.pkl` for EXP votes |
| `rule_model_enabled` | false | Loads `rule_model.pkl` for RULE votes |
| `3model_decision_enabled` | **false** | **Controls final decision only** — all 3 models always run and vote regardless. false=PR alone decides; true=full decision table above |
| `min_accuracy` | 20 | Minimum accuracy for model_only mode |

### Training Labels (`compute_buy_quality()`)

Labels stored in `buy_decisions.buy_quality`. Used to train ExperienceModel and RuleModel.

| Label | Condition | Training Signal |
|---|---|---|
| `great` | profit AND hold ≤ 2h | **WIN (1)** — perfect entry |
| `good` | profit AND hold ≤ 24h | **WIN (1)** — good entry |
| `slow` | profit AND hold ≤ 72h | **LOSS (0)** — capital tied up |
| `late` | profit AND hold > 72h | **LOSS (0)** — BAD ENTRY (got lucky, wrong timing) |
| `flat` | closed, profit < $0.25 | **LOSS (0)** — effectively zero |
| `loss` | closed at net loss | **LOSS (0)** |
| `slow` | still open | pending — updated on close |

**`late` is critical**: a profitable trade that took >72h means the entry was wrong. The model must learn to avoid setups that lead to days-long holds even when they eventually pay off. PriceRise is unaffected by this label (it trains on OHLCV only).

### Training Scripts

```bash
python3 train_experience.py   # trains per-symbol models → models/experience/{sym}_experience.pkl
python3 train_rule.py         # trains global model → models/rule/rule_model.pkl
```

Run on Mint (prod) where the real DB lives. No minimum row threshold.

### MODEL ONLY MODE (v4.9.19, still applies)

Enabled via `model_only_config.json: {"enabled": true}` and the dashboard toggle.

When ON, ML is the **sole buy decision-maker** for fresh buys. Signal score floor is bypassed.

**Gate position**: Runs AFTER B15 (BTC 1h dump), BEFORE B16 (score_hold pre-check).

| Condition | Result |
|---|---|
| model_only OFF | Falls through to normal signal path |
| model_only ON, accuracy < min_accuracy | Falls through to normal signal path |
| model_only ON, accuracy OK, score < 20 | **BLOCK** |
| model_only ON, accuracy OK, score ≥ 20, ML=BUY | **BUY** — bypasses score floor |
| model_only ON, accuracy OK, score ≥ 20, ML≠BUY | **BLOCK** |

**Hard gates never bypassed**: B1–B15 always apply regardless of model_only state.

---

## ML ACCURACY TIERS

| ML Accuracy | Tier | Buy Effect | Sell Effect |
|---|---|---|---|
| < 55% | Ignored | ML vote discarded; trade on signals only | ML SELL vote suppressed |
| 55–65% | Semi-trusted | ML HOLD/SELL → buy at 50% size | ML SELL accepted with note |
| ≥ 65% | Trusted | ML HOLD/SELL → full veto, blocks buy | ML SELL → full sell |

---

## BUY RULES

### PHASE 1 — HARD BLOCKS (checked first, in order, for ALL buy types)

These are absolute blocks. If any fires, buy is rejected immediately.

| # | Rule | Applies To | Risk Mode Differences |
|---|---|---|---|
| B1 | **ANALYSIS_ONLY tokens** (BTC, ETH) — never traded | Fresh + DCA | None |
| B2 | **Spike sell cooldown** — token blocked after spike_trail sell | Fresh + DCA | HIGH=shorter cooldown (SPIKE_COOLDOWN_BASE_MINS/risk_mult) |
| B3 | **Rebuy cooldown** — blocked X hours after ANY sell | Fresh only | LOW=3h, MED=2h, HIGH=1h |
| B4 | **Market Pulse = CRASH or DECLINE** — blocks all buys | Fresh + DCA | STABILIZED allowed (size capped at 70%) |
| B5 | **btc_crashing()** — BTC down ≥ 5% from 20-bar high | Fresh + DCA | None |
| B6 | **Stale prices** — `_stale_prices` flag set | Fresh + DCA | None |
| B7 | **Insufficient price history** — `len(prices) < 30` | Fresh + DCA | None |
| B8 | **RSI < 5.0** — data artifact / flatline guard | Fresh + DCA | None |
| B9 | **RSI == 50.0 AND prices < 30** — seeded default RSI with thin history | Fresh + DCA | None |
| B10 | **Market signal = "crash"** — combined_market_signal() returns crash | Fresh + DCA | None |
| B11 | **Stoploss cooldown** — 30 min after crash_stoploss exit | Fresh only | None |
| B12 | **ML-exit cooldown** — blocked after ML-triggered sell | Fresh only | LOW=30m, MED=15m, HIGH=10m; bypassed if ML then flips to BUY |
| B13 | **BTC RSI > 78** — parabolic BTC, don't buy into euphoria | Fresh + DCA | None |
| B14 | **RSI gate** — token RSI too high (standard: >65; Greed F&G≥60: >72) | Fresh + DCA | None |
| B15 | **BTC 1h dump > 1.5%** — BTC dropped hard in last hour | Fresh + DCA | None |
| **M1** | **Model Only Mode gate (v4.9.19)** — if ON + accuracy OK: score ≥ 20 + ≥2 BUY votes → BUY; score < 20 → BLOCK; <2 BUY votes → BLOCK; accuracy < min → fall through | Fresh only | DCA exempt |
| B16 | **Fresh buy pre-score < 45** — score_hold quick-check fails (bypassed when M1 fires) | Fresh only | None |
| B17 | **detect_falling_knife()** — 3-bar RoC acceleration negative | Fresh + DCA | RSI < 20 bypass (when BTC not bearish) |

### PHASE 1B — FRESH-BUY PRICE STABILIZATION (v4.9.11, fresh buys only)

Called immediately after the DCA gate block, before ML. Uses 4-state return from `_is_price_stabilizing(symbol, mkt, rsi, volumes)`.

| Rule | Condition | State | Action |
|---|---|---|---|
| **B18a** | avg(last 90min) dropped > `stabilize_pct` vs avg(prior 90min) | `STILL_FALLING` | Block fresh buy |
| **B18b** | avg_B ≥ avg_A (flat or ticking up) | `AT_BOTTOM` | Allow |
| **B18c** | recovery from recent low ≤ `bounce_top_pct` | `STABILIZED` | Allow |
| **B18d** | recovery from recent low > `bounce_top_pct` | `MISSED_BOTTOM` | Block (boat sailed) |
| **B18e** | `MISSED_BOTTOM` BUT mkt=bull AND volume>0 AND RSI≤70 | Bull run override | Allow (momentum continuation) |

**Thresholds (risk-mode-aware)**:
| Mode | `stabilize_pct` | `bounce_top_pct` |
|------|-----------------|------------------|
| LOW  | 0.3%            | 2.5%             |
| MED  | 0.5%            | 3.5%             |
| HIGH | 0.7%            | 5.0%             |

- **Blocks**: HBAR/DOGE/LINK/XLM/XRP Sep 1-4 pattern — both mid-fall (B18a) and post-bounce entries (B18d)
- **DCA difference**: `_should_dca()` only checks `STILL_FALLING` — MISSED_BOTTOM never blocks DCAs (averaging down is the point)
- **Bypass**: Insufficient history (< 180 candles) → allowed (no data = no block)
- **Same rules as DCAs**: identical thresholds so all buy types are treated consistently

### PHASE 2 — DCA GATE (for existing positions only)

All of these must pass. Checked via `_should_dca()`.

| # | Rule | LOW | MEDIUM | HIGH |
|---|---|---|---|---|
| D1 | **Drop threshold from avg buy** | DCA#1≥5%, DCA#2≥10% | DCA#1≥3%, DCA#2≥6%, DCA#3≥10%, DCA#4≥15% | Same as MED |
| D2 | **Price stabilizing** — `_is_price_stabilizing()`: avg(last 90min) must NOT drop > 0.5% vs avg(prior 90min) | ALL | ALL | ALL |
| D3 | **Max DCA count** | Max 2 DCAs | Max 4 DCAs | Max 4 DCAs |
| D4 | **RSI score** — RSI<15→80pts, RSI<20→70pts, RSI<30→55pts; must be ≥ DCA_SCORE_MIN(55) | ALL | ALL | ALL |
| D5 | **Token concentration** — token value must be < max_token_pct% of total wallet | 25% | 35% | 40% |
| D6 | **Minimum USD** — must have ≥ $10 available | ALL | ALL | ALL |

### PHASE 3 — ML DECISION (when ML model exists and not ignored)

| ML Vote | ML Tier | Result |
|---|---|---|
| BUY | Any tier | Proceed to signal score check (sig_score ≥ 50 required) |
| BUY | Any tier | Microstructure override: if ob_imbalance < 0.40 AND flow_ratio < 0.40 AND cx_signal = bearish → BLOCK |
| HOLD/SELL | Trusted (≥65%) | Full veto — BUY BLOCKED |
| HOLD/SELL | Semi (55-65%) | Buy at 50% size (floored at exchange minimum $20) |
| HOLD/SELL | Ignored (<55%) | Falls through to signal-based path |

### PHASE 4 — SIGNAL SCORE GATE (when ML ignored or ML=BUY)

Score = `SIG.score_buy(...)` must be ≥ `time_risk_token_score_floor(symbol)`.

Score components from signals.py: RSI, MACD, Bollinger Bands, volume, EMA cross, BTC signal, Fear & Greed, VWAP, ATR, US trading hours.

**⚠️ KNOWN ISSUE**: WR (Win Rate) always contributes 20 pts regardless of current conditions, inflating all scores.

### SUMMARY: What actually must happen for a fresh buy to execute

1. Not ANALYSIS_ONLY token ✓
2. No spike/rebuy cooldown ✓
3. Market Pulse not CRASH/DECLINE ✓
4. BTC not crashing ✓
5. Prices fresh and sufficient ✓
6. RSI in valid range (5–65 standard, 5–72 Greed) ✓
7. BTC RSI ≤ 78 ✓
8. BTC not dumped 1.5%+ in last hour ✓
9. No stoploss or ML-exit cooldown ✓
10. **Model Only Mode gate (v4.9.19)** — if ON: score ≥ 20 + ≥2 BUY votes → **BUY immediately** (bypasses steps 11–15); else fall through ✓
11. Score_hold pre-check ≥ 45 ✓ *(bypassed when M1 fires a BUY)*
12. Not a falling knife ✓
13. **Price stabilized** — `_is_price_stabilizing()` returns AT_BOTTOM or STABILIZED (v4.9.11) ✓
14. ML vote allows (or ML ignored) ✓
15. Signal score ≥ dynamic floor (F&G + risk mode + time penalty + per-token) ✓

### SUMMARY: What must happen for a DCA to execute

All fresh buy hard blocks (B4-B17) must pass, PLUS all of D1-D6 above.  
**Note**: `_is_price_stabilizing()` is called for BOTH fresh buys (B18, v4.9.11) and DCAs (D2). Fresh buys block on STILL_FALLING and MISSED_BOTTOM. DCAs only block on STILL_FALLING — MISSED_BOTTOM is not a DCA concern (averaging down is the whole point).

---

## SELL RULES

Sell decisions are evaluated in strict priority order. First rule that fires wins.

### GOLDEN RULES (never bypassed)

| Rule | Detail |
|---|---|
| **NEVER sell at a loss** | Except crash_stoploss (see below) |
| **NEVER sell below fee break-even** | gain_pct must be > MIN_NET_GAIN_PCT (0.2%) |
| **Dollar guard** | Net profit must exceed min(round_trip_fees + 1% of trade_usd, $0.50) |

### SELL RULE PRIORITY ORDER

| Priority | Rule | Condition | Applies To | Risk Differences |
|---|---|---|---|---|
| **S1** | **CRASH STOP-LOSS** (exception to no-loss rule) | BTC down ≥ 5% AND position at a loss AND daily_profit > DAILY_TARGET×1.5 AND (daily_profit - loss) ≥ DAILY_TARGET | All positions | None |
| **S2** | **Fee guard** | gain_pct ≤ 0.2% (round-trip fee cost) | All in-profit positions | None |
| **S3** | **Dollar guard** | Net dollars < min(fees + 1% of trade_usd, $0.50) | All positions | Scales with trade size |
| **S4** | **Spike trailing stop** | peak_gain ≥ spike_activate AND price drops ≤ trail% below peak | All | LOW: activate ≥ 6.25%, HIGH: activate ≥ 3.3%; trail tiers: <10%→1%, 10-20%→0.75%, ≥20%→0.5% |
| **S5** | **Time force sell — 2× fallback** | held ≥ 2× hold_limit AND gain > 0.2% | All | hold_limit scales with F&G |
| **S6** | **Time force sell — primary** | held ≥ hold_limit AND net_dollars ≥ force_sell_roi% of trade_usd | All | LOW=0.2%, MED=1.0%, HIGH=2.0% |
| **S7** | **Hold model exit (hm_exit)** | hm_prob < 0.40 AND hold model trained AND accuracy ≥ 55% | In-profit positions | Model accuracy tiers same as buy ML |
| **S8** | **Hold model hold** | hm_prob ≥ 0.40 → HOLD, defer to trailing stop | In-profit positions | Falls to trailing stop only |
| **S9** | **sig_hold_exit** | hold_score < 45 AND gain ≥ eff_target (when no hold model) | In-profit positions | None |
| **S10** | **Daily target hit** | daily_profit ≥ DAILY_TARGET ($10) AND gain > 0 | All profitable positions | None |
| **S11** | **BTC crash emergency** | btc_crashing() = True AND gain > 0 | All profitable positions | None |
| **S12** | **Trailing stop** | peak > buy×1.01 AND price drops ≤ trail% below peak AND price > buy | All | Trail tiers: peak<5%→1.5%, peak5-10%→1%, peak10-20%→0.75%, peak≥20%→0.5% |
| **S13** | **BTC bear early exit** | BTC market = bear/crash AND gain ≥ 0.5% | All | Suppressed in Greed (F&G≥60) when gain < 5% |
| **S14** | **Momentum hold** (delays sell) | BTC/ETH surging ≥ 4% → pause sell 5 min, chase 3.5% target | All with rule_signal | Target-or-expire logic |
| **S15** | **Rule signal** | Strategy rule fires (RSI overbought, MACD reversal, etc.) | All | Bull market hold override: EMA=bull AND RSI < rsi_sell → don't sell |
| **S16** | **Hold score override** | hold_score ≥ 45 AND rule_signal fires → defer to trailing stop | All | Trailing stop is safety net |
| **S17** | **ML SELL vote** | ml_vote=SELL AND gain > 0 AND accuracy ≥ 55% | All | <55%: suppressed; 55-65%: semi; ≥65%: trusted full sell |

### SELL DECISION FLOWCHART (simplified)

```
Is position at a loss?
├── YES: Is BTC crashing AND we have daily buffer? → CRASH_STOPLOSS (only loss sell allowed)
└── NO: Continue

Does gain ≤ 0.2% (fee guard)?  → HOLD
Does dollar net < min floor?    → HOLD
Is spike_trail armed and hit?   → SELL (bypasses sell_pct)
Held ≥ 2× hold_limit?          → FORCE SELL (0.2% bar)
Held ≥ hold_limit?             → FORCE SELL (force_roi% bar)
Hold model trusted + prob<0.40? → SELL (model exit)
Hold score < 45 + at target?   → SELL (sig_hold_exit)
Daily profit ≥ $10?            → SELL ALL profitable
BTC crashing + in profit?      → EMERGENCY EXIT
Trailing stop hit?             → SELL
BTC bear + gain ≥ 0.5%?       → EARLY EXIT
BTC/ETH surging?               → MOMENTUM HOLD (5 min pause)
Rule signal fires?
├── hold_score ≥ 45 → suppress, use trailing stop instead
├── BTC bull + EMA bull + RSI < rsi_sell + below 1.5×target → HOLD
└── BTC/ETH surge → momentum hold
   └── otherwise → SELL
ML vote = SELL + accuracy ≥ 55%? → SELL
Otherwise: HOLD (no sell signal)
```

---

## KNOWN GAPS / ARCHITECTURAL ISSUES

| Issue | Impact | Status |
|---|---|---|
| WR=100% inflates every buy score by 20 pts | All buy scores overstate signal quality | **Identified, not yet coded** |
| dip_windows.json stale (6 weeks) | Danger hours may be wrong; weekly_train.py not running | **Maintenance needed** |
| XRP bought at 22:30 with score 44.9 | Should have been blocked by danger hour penalty | **Investigate** |
| Bounce-top buys (HBAR 13:45, SOL 15:08) | Price rose ~2% then reversed; no "already recovered" gate | **Identified, not yet coded** |

---

## PROCEDURE REMINDER

Before coding ANY change:
1. Discuss change ✓
2. Add test cases ✓
3. Run `python3 tests/run_tests.py` ✓
4. Fix failures ✓
5. Update CHANGELOG.md ✓
6. Zip as `simplebot_v{VERSION}.zip` ✓
7. Deploy via device bridge ✓
8. Check for regressions ✓

**Do not modify test_signals.py or GOLDEN tests without explicit discussion.**
