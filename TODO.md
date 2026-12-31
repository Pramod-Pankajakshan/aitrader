# Bot TODO — Rally Mode & Open Decisions
_Last updated: 2026-09-19_

---

## 🔴 BUG FIXES (from log analysis 2026-09-19)

- **PENGU buy spam** — bot attempts PENGU every 5 min even with no cash, all rejected
  with `insufficient balance`. Fix: check available capital/slots BEFORE ML evaluation,
  skip token entirely if no capital to deploy. Stops Binance API spam.

- **NEAR LOT_SIZE error** — every NEAR buy attempt fails with `Filter failure: LOT_SIZE`.
  Quantity rounding not respecting Binance step size for NEARUSD. Fix: apply stepSize
  rounding from exchangeInfo before placing order.

- **Connect Mac to Mint** — copy live operation data (ml_decisions.db, models, logs)
  from Mint for Claude to self-analyze performance. Use pull_from_mint.sh (already built,
  needs MINT_IP set).

---

## 🟡 RALLY MODE — IMPLEMENTATION PLAN (v5.0)

### Phase 1 — `rally_detector.py` (new file)
- `compute_rally_score(symbol)` → score 0–4 + features dict
  - Signal 1: MACD line > 0
  - Signal 2: MACD histogram > 0
  - Signal 3: EMA9 > EMA21 (bull cross)
  - Signal 4: mom12 > +0.5%
- `update_rally_state(symbol, price)` → called every 2h, writes `rally_state.json`
- `get_rally_rank()` → ranks confirmed tokens by score desc, then consecutive readings
- **Confirmation rules:**
  - score ≥ 3 for 2 consecutive 2h readings (same for ALL risk modes)
  - confirm_price > prev_confirm_price (price must be rising between readings)
  - If not confirmed → normal trade allowed (Option B), just no rally sizing

### Phase 2 — `simplebot.py` changes

**On BUY:**
```python
rally = get_rally_state(symbol)
if rally["confirmed"] and rally["price_rising"]:
    trade_usd = min(available_balance * 0.40, RALLY_MAX_USD[risk_mode])
    trade_usd = max(trade_usd, min_trade)          # floor: below min_trade → normal $20
    positions[symbol]["rally_mode"] = True
    positions[symbol]["spike_activate_override"] = RALLY_SPIKE_ACTIVATE[risk_mode]
    positions[symbol]["rally_cooldown_override"] = True
else:
    trade_usd = normal trade_size()                # capital manager / rebalancer
```

**On SELL:**
```python
if pos.get("rally_mode"):
    spike_activate = pos.get("spike_activate_override", SPIKE_BASE_ACTIVATE_PCT)
    # trail % also uses RALLY_TRAIL_PCT[risk_mode] instead of SPIKE_TRAIL_PCT
```

**On rebuy cooldown:**
```python
if rally["confirmed"] and pos.get("rally_cooldown_override"):
    cooldown = 0       # no wait, buy again immediately
else:
    cooldown = rebuy_cooldown_secs   # normal 1h/2h/3h by risk mode
```

**9-day high gate (new buy block):**
```python
high_9d = max(price_history[symbol][-12960:])
dist_from_high = (price - high_9d) / high_9d
if dist_from_high > -DIST_HIGH_BLOCK[risk_mode]:
    block_buy("9d_high_block")
```

**ML feature #21:**
```python
# Add to log_decision_data() feature vector
"rally_score": compute_rally_score(symbol)[0]   # 0-4
```

### Phase 3 — Dashboard (`simplebot_dashboard.html`)
- `RALLY_MAX_USD` slider (configurable, default $100)
- Per-token rally badge: 🟢 CONFIRMED / 🟡 LIKELY (score≥3, 1 reading) / ⚪ —
- Rank #1 token highlighted

### Phase 4 — Tests
- `test_rally_detector.py` — score computation, confirmation logic, price-higher filter, ranking, tie-break
- `test_simplebot.py` additions — rally sizing flows through, spike_activate override, zero cooldown, 9d high gate

### Phase 5 — ML (deferred ~4 weeks)
- rally_score logs automatically from Phase 2
- Retrain when 4 weeks of data collected
- If ML accuracy ≥ 65% → ml_trusted=1 → ML gates buys again

---

## 📐 CONSTANTS (per risk mode)

| Constant | LOW | MEDIUM | HIGH |
|----------|-----|--------|------|
| `RALLY_MAX_USD` | $60 (TBD) | $100 (TBD) | $150 (TBD) |
| `RALLY_SPIKE_ACTIVATE` | 2.0% | 2.5% | 3.5% |
| `RALLY_TRAIL_PCT` | 0.75% | 1.0% | 1.5% |
| `DIST_HIGH_BLOCK` | 7% | 5% | 3% |
| Rally rebuy cooldown | 0 / 3h normal | 0 / 2h normal | 0 / 1h normal |

---

## 🟠 RALLY CAPITAL FREEING — sell open trades to fund rally

**Scenario:** Rally confirmed on XRP, but available USDT is only $15 (not enough for meaningful rally sizing). Bot has SOL open at +1.8% (in profit but below sell_pct target).

**Proposed rule:**
- When rally confirmed on token X AND available_balance < min_rally_threshold
- Scan all open positions for "orange" trades — in profit (gain > 0) but below sell_pct target
- Sell the orange trade(s) to free capital → then buy rally token at full rally sizing
- "Orange" = gain > fee_guard (0.2%) AND gain < sell_pct (2.5%) — profitable but waiting

**Open questions:**
- What is `min_rally_threshold`? (e.g. if available < $30 → trigger capital freeing)
- Do we sell ALL orange trades or just enough to cover rally size?
- What if the orange trade is close to sell_pct (e.g. +2.3%)? Still sell early?
- Does the no-loss rule still apply? (yes — only orange = in profit, never sell at loss)
- Priority: sell smallest gain first (protect bigger wins) or largest gain first (lock in more)?

**⚠️ This bypasses sell_pct — needs careful design and test coverage before coding**

---

## 🔵 INVESTIGATE (backtest needed before deciding)

### Rebuy cooldown — is it still needed?
- **Question:** Is `rebuy_cooldown_secs` (1h/2h/3h) still needed given:
  - Falling knife gate
  - bounce_top / 4-state stabilization (STILL_FALLING, MISSED_BOTTOM)
  - 9-day high gate (new)
  - Rally confirmation (2-reading gate)
- **Action:** Run backtest with cooldown = 0 across all modes, count bad re-buys that gates don't catch
- **Decision rule:** If gates catch >90% of bad cases → remove or reduce to 5 mins
- **⚠️ Do NOT remove without backtest data first**

---

## 🔴 ML ENSEMBLE VETO — new buy gate (confirmed 2026-09-07)

**Rule:** If 2 or more of the 3 ML models vote SELL → **block the buy. Period.**
This applies regardless of ML accuracy tier (even when acc < 55% and ML is normally "ignored").

**Why:** Sep 5 22:36 — all 3 models (xgb=SELL, rf=SELL, gb=SELL) were right. Signal-only path bought anyway. Price dropped 3.5%. The unanimity of the ensemble carries real signal even when individual accuracy is low.

**Implementation:**
```python
sell_votes = sum(1 for v in ensemble_votes if v == "SELL")
if sell_votes >= 2:
    block_buy("ml_ensemble_veto")   # hard block, logged, no override
```

- Applies to fresh buys only (not DCA — DCA has its own path, review separately)
- Log reason as `ml_ensemble_veto` so it's visible in dashboard and decision flow
- Add test case: 2/3 SELL → buy blocked; 1/3 SELL → allowed; 0/3 SELL → allowed

---

## ✅ CONFIRMED DECISIONS (locked in)

| Decision | Value |
|----------|-------|
| Rally allocation | 40% of available balance |
| Rally sizing floor | If rally_usd < min_trade → fall back to normal $20 |
| RALLY_MAX_USD | $60 / $100 / $150 by LOW / MEDIUM / HIGH |
| Rank #1 tie-break | Binance 24h volume ranking wins |
| Daily loss buffer in rally | Fixed — no scaling (we never sell at a loss) |
| CM multiplier | Stacks on top of rally sizing, subject to RALLY_MAX_USD ceiling |
| bounce_top during rally | Keep active |
| 9-day high block thresholds | 7% / 5% / 3% by LOW / MEDIUM / HIGH (not flat) |
| Confirmation threshold | score ≥ 3, 2 consecutive 2h readings — same ALL modes |
| Price-higher filter | confirm_price > prev_confirm_price — else normal trade (Option B) |
| Sell in rally | No fixed exit — spike_trail takes over, arms at RALLY_SPIKE_ACTIVATE |
| Rebuy during rally | cooldown = 0 while rally confirmed |
| rally_score as ML feature #21 | Log now, retrain in 4 weeks |
| spike_trail tiers | Already dynamic: <10% → 1.5%, 10-20% → 0.75%, ≥20% → 0.5% (HIGH) |

---

## 📰 CRYPTO NEWS IMPACT — investigate (future)

**Goal:** Know the news on a token before buying and assess if it's positive or negative.

**Options to evaluate:**
- **Source:** CryptoPanic API (free tier), CoinDesk RSS, or LunarCrush — pull headlines per token
- **Sentiment scoring:** Use a lightweight sentiment model or LLM call to classify headline as positive / negative / neutral
- **Integration options:**
  - Gate: block buy if major negative news in last 24h → `news_sentiment_veto`
  - ML feature: add sentiment score as feature #22 → retrain in next cycle
  - Dashboard: show latest headline + sentiment per token alongside buy decision

**Open questions:**
- Which news source has best token-level coverage with free/cheap API?
- Is a keyword rule (e.g. "hack", "SEC", "delisted", "rug") enough, or do we need real sentiment model?
- How stale is acceptable — last 1h? 6h? 24h?

**Action:** Research CryptoPanic API + test sentiment on 5 historical bad-news trades to see if it would have blocked them. Then decide: gate vs ML feature vs both.

---

## 🟣 MODEL ONLY MODE — Phase 6 (future)

**Concept:** ML models are the sole decision-maker. Signals (RSI, EMA, score floor) become informational only.

**Rule:** 2+ models vote BUY → buy. 2+ vote SELL → block. Period.

**Activation:** Dashboard toggle — only enabled when ML accuracy ≥ 60% (configurable threshold).

**Implementation notes:**
- New config flag: `MODEL_ONLY_MODE = False` (default off)
- When on: skip signal score floor, skip EMA/RSI gates — jump straight to ensemble vote
- Existing ML ensemble veto (2+ SELL → block) becomes the full buy gate
- Accuracy threshold to enable: 60% (configurable from dashboard)
- Log all decisions with `mode=model_only` tag for analysis

**⚠️ Do NOT enable live until accuracy ≥ 60% sustained over 2+ weeks of data**
