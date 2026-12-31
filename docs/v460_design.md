# v4.6.0 — ML Data Collection Design
**SimpleBot | August 2026**

---

## 1. Problem Statement

The current ML pipeline is broken at the data layer:

- `ml_training_data.jsonl` has 79,605 rows — 97.1% HOLD, 0.26% labeled
- Models trained on this data learn nothing useful
- `load_ml_models()` hot-reload was broken since Aug 11 (fixed in v4.5.3)
- `hold_model` had no accuracy gate — blind veto over all rules (fixed in v4.5.3)

The rules engine works. The ML layer does not. v4.6.0 fixes the data foundation.

---

## 2. Design Philosophy

**Rules engine stays as the backbone.** ML advises, rules decide — until models prove themselves with accuracy > 65%.

**6-hour training window.** A buy that takes 3 days to profit teaches the model nothing about entry quality. We only care: did this setup produce profit within 6 hours?

**Two decisions, two tables.** BUY decisions and SKIP decisions have different outcome columns — no NULLs, clean schema, separate training datasets.

**SQLite over JSONL.** Single file, no server, built-in Python. Supports indexed lookups, single-row UPDATEs, concurrent reads. JSONL rewrite-on-update is unacceptable at scale.

**Separate module.** All DB logic lives in `ml_data.py` — simplebot.py imports it. Clean separation, independently testable.

---

## 3. Tables

### 3.1 `buy_decisions`

One row per `should_buy()` call that returns `True`.

#### Identity
| Column | Type | Description |
|--------|------|-------------|
| log_id | TEXT PK | 12-char UUID, unique per decision |
| ts | TEXT | Decision timestamp |
| symbol | TEXT | Token symbol |
| price | REAL | Price at decision time |
| decision | TEXT | Always "BUY" |
| reason | TEXT | Why bot bought |
| trade_id | TEXT | Links to position, used for outcome write-back |

#### 68 Indicators (frozen at insert, never updated)

**Price action:**
| Column | Type |
|--------|------|
| rsi | REAL |
| macd_line | REAL |
| macd_signal | REAL |
| macd_hist | REAL |
| ema9 | REAL |
| ema21 | REAL |
| ema_cross_val | TEXT |
| bb_upper | REAL |
| bb_mid | REAL |
| bb_lower | REAL |
| bb_pct | REAL |
| bb_width | REAL |
| stoch_rsi | REAL |
| vol_signal | TEXT |
| is_uptrend | INTEGER |
| roc5 | REAL |
| roc10 | REAL |
| vwap_pct | REAL |
| atr_pct | REAL |

**Market context:**
| Column | Type |
|--------|------|
| market | TEXT |
| btc_price | REAL |
| btc_rsi | REAL |
| btc_momentum | TEXT |
| btc_drop_pct | REAL |
| btc_1h_chg | REAL |
| eth_price | REAL |
| eth_momentum | TEXT |

**Sentiment:**
| Column | Type |
|--------|------|
| fg_value | REAL |
| fg_label | TEXT |
| fg_zone | TEXT |
| is_weekend | INTEGER |
| hour_utc | INTEGER |

**Microstructure:**
| Column | Type |
|--------|------|
| ob_imbalance | REAL |
| flow_ratio | REAL |
| cx_signal | TEXT |

**Signal engine:**
| Column | Type |
|--------|------|
| sig_score | REAL |
| score_floor | REAL |
| score_rsi_pts | REAL |
| score_roc_pts | REAL |
| score_vwap_pts | REAL |
| score_volume_pts | REAL |
| score_bb_pts | REAL |
| score_atr_pts | REAL |
| score_us_hours_pts | REAL |
| score_ema_cross_pts | REAL |
| score_btc_pts | REAL |
| score_fg_pts | REAL |

**ML:**
| Column | Type |
|--------|------|
| ml_vote | TEXT |
| ml_accuracy | REAL |
| ml_trusted | INTEGER |
| ml_semi | INTEGER |
| ml_ignored | INTEGER |

**Portfolio context:**
| Column | Type |
|--------|------|
| is_dca | INTEGER |
| n_positions_open | INTEGER |
| n_underwater | INTEGER |
| pct_underwater | REAL |
| usd_balance | REAL |

**Gates:**
| Column | Type |
|--------|------|
| is_knife | INTEGER |
| knife_reason | TEXT |
| hold_chk_score | REAL |

#### 6hr Training Window (updated every 4 min for 6 hours)
| Column | Type | Description |
|--------|------|-------------|
| price_min | REAL | Lowest price seen in 6hr window |
| price_min_pct | REAL | % drop from buy price |
| price_min_at | REAL | Hours after buy when min occurred |
| price_max | REAL | Highest price seen in 6hr window |
| price_max_pct | REAL | % spike from buy price |
| price_max_at | REAL | Hours after buy when max occurred |

#### Training Outcome (written at trade close OR 6hr mark, whichever first)
| Column | Type | Description |
|--------|------|-------------|
| buy_quality | TEXT | great / good / slow / loss / flat |
| hold_hours_6h | REAL | Hours held within 6hr window |
| label_ts | TEXT | When label was written |

#### Actual Outcome (written when trade actually closes, no time limit)
| Column | Type | Description |
|--------|------|-------------|
| actual_net_usd | REAL | Real profit after fees |
| actual_hold_hours | REAL | Real hold duration |
| actual_exit_reason | TEXT | trailing_stop / sig_hold_exit / time_force / manual_override / crash_stoploss |
| actual_outcome_ts | TEXT | When trade actually closed |
| actual_quality | TEXT | great / good / slow / loss / flat based on real outcome |

---

### 3.2 `skip_decisions`

One row per `should_buy()` call that returns `False` (after passing price history gate).

#### Identity
| Column | Type | Description |
|--------|------|-------------|
| log_id | TEXT PK | 12-char UUID |
| ts | TEXT | Decision timestamp |
| symbol | TEXT | Token symbol |
| price | REAL | Price at skip time |
| decision | TEXT | Always "SKIP" |
| reason | TEXT | Which gate blocked the buy |

#### 68 Indicators
*(same columns as buy_decisions — frozen at insert)*

#### 6hr Tracking (updated every 4 min for 6 hours)
| Column | Type | Description |
|--------|------|-------------|
| price_min | REAL | Lowest price in 6hr window |
| price_min_pct | REAL | % drop from skip price |
| price_min_at | REAL | Hours after skip when min occurred |
| price_max | REAL | Highest price in 6hr window |
| price_max_pct | REAL | % spike from skip price |
| price_max_at | REAL | Hours after skip when max occurred |

#### Labels (written at 6hr mark)
| Column | Type | Description |
|--------|------|-------------|
| market_verdict | TEXT | missed / correct / neutral |
| bot_caught_it | INTEGER | 1 if bot bought same token within 6hr and profited |
| label_ts | TEXT | When labels were written |

---

## 4. Labeling Rules

### buy_quality
| Label | Condition |
|-------|-----------|
| `great` | net_usd ≥ $0.25 AND closed within 2h |
| `good` | net_usd ≥ $0.25 AND closed within 6h |
| `slow` | still open at 6hr mark (outcome unknown to model) |
| `loss` | closed at net loss |
| `flat` | closed but net_usd < $0.25 after fees |

### market_verdict
| Label | Condition |
|-------|-----------|
| `missed` | price_max_pct ≥ token sell_pct within 6hr |
| `correct` | price_min_pct < -1% AND price_max_pct < sell_pct |
| `neutral` | both within ±1% |

### bot_caught_it
`true` if a BUY row exists in `buy_decisions` for same symbol within 6hr of skip AND that trade closed with `actual_quality` in (great, good).

---

## 5. Background Checker

Runs inside the main bot loop every iteration (~4 min).

**Reads** `pending_buy_checks.json` and `pending_skip_checks.json`.

**For each open entry:**
1. Fetch current price
2. Update price_min / price_max if new extremes hit
3. If 6hr elapsed → write training labels to SQLite, remove from JSON file
4. If trade closed (position deleted) → write actual outcome to SQLite, remove from JSON file

**File format — pending_buy_checks.json:**
```json
[
  {
    "log_id": "abc123def456",
    "trade_id": "xyz789",
    "symbol": "SOL",
    "buy_price": 75.66,
    "buy_time": 1786551898.0,
    "price_min": 74.10,
    "price_min_pct": -2.06,
    "price_min_at": 0.75,
    "price_max": 78.20,
    "price_max_pct": 3.36,
    "price_max_at": 1.5
  }
]
```

**File format — pending_skip_checks.json:**
```json
[
  {
    "log_id": "def456ghi789",
    "symbol": "ADA",
    "skip_price": 0.182,
    "skip_time": 1786551900.0,
    "price_min": 0.179,
    "price_min_pct": -1.65,
    "price_min_at": 0.5,
    "price_max": 0.182,
    "price_max_pct": 0.0,
    "price_max_at": 0.0
  }
]
```

---

## 6. Separate Module — ml_data.py

All SQLite operations live here. simplebot.py imports and calls:

```python
import ml_data as MLD

# At startup
MLD.init_db()

# In should_buy() — BUY path
MLD.insert_buy(log_id, trade_id, symbol, price, reason, indicators)

# In should_buy() — SKIP path  
MLD.insert_skip(log_id, symbol, price, reason, indicators)

# In main loop — background checker
MLD.run_checks()

# When trade closes
MLD.write_actual_outcome(trade_id, net_usd, hold_hours, exit_reason)
```

No SQLite code touches simplebot.py directly.

---

## 7. How Models Use This Data

### Buy model
Trains on `buy_decisions` where `label_ts IS NOT NULL`.

**Features:** all 68 indicators
**Target:** `buy_quality` — predict `great` vs everything else

The model learns: given these market conditions at entry, will this trade produce profit within 2 hours?

### Skip model / gate tuning
Queries `skip_decisions` where `label_ts IS NOT NULL`.

Not a prediction model — an **audit tool**:
```sql
-- Which gate is causing the most missed opportunities?
SELECT reason, COUNT(*) as missed_count
FROM skip_decisions
WHERE market_verdict = 'missed'
GROUP BY reason
ORDER BY missed_count DESC
```

Results feed directly into tuning `score_floor()`, RSI gate thresholds, BTC dump gate thresholds — per token, per market regime.

### Cross-table insights
```sql
-- Does fear zone produce better buys?
SELECT fg_zone, buy_quality, COUNT(*)
FROM buy_decisions
GROUP BY fg_zone, buy_quality

-- Is RSI gate too aggressive?
SELECT market_verdict, COUNT(*)
FROM skip_decisions
WHERE rsi > 60 AND rsi <= 65
GROUP BY market_verdict

-- Per-token entry quality
SELECT symbol, AVG(price_min_pct), AVG(price_max_pct), AVG(hold_hours_6h)
FROM buy_decisions
WHERE buy_quality = 'great'
GROUP BY symbol
```

---

## 8. Future Benefits

### 2 weeks of data
- First meaningful buy model training run
- Gate audit: which thresholds are wrong
- Per-token score_floor calibration

### 1 month of data
- Buy model accuracy > 55% threshold — enters semi-trusted tier
- skip_decisions show which tokens we over-block
- F&G zone tuning: different floors for fear/neutral/greed

### 3 months of data
- Buy model accuracy > 65% — enters full trusted tier
- Per-token RSI thresholds replace the single global RSI > 65 gate
- score_floor() becomes a model output, not a hardcoded lookup
- Portfolio health gate threshold tuned by actual outcome data

### Long term
- Rules engine constants become data-driven
- Every hardcoded threshold has a query that proves or disproves it
- Models trained on clean labeled data, not 97% HOLD noise
- skip_confirmed (bot_caught_it) shows whether recovery logic works

---

## 9. What We Are NOT Doing in v4.6.0

- No sell/exit tracking (parked — future version)
- No hold_snapshots table (parked)
- No changes to rules engine thresholds (data collection first)
- No model retraining (needs 2 weeks of data)
- No changes to weekly_train.py (separate concern)

---

## 10. Files Changed

| File | Change |
|------|--------|
| `ml_data.py` | NEW — all SQLite logic |
| `simplebot.py` | Import ml_data, replace log_decision_data calls in should_buy(), add background checker call in main loop |
| `tests/test_ml_data.py` | NEW — all tests for ml_data.py |
| `CHANGELOG.md` | v4.6.0 entry |

`ml_training_data.jsonl` — kept as-is, no migration. New data goes to SQLite only.

---

*Design finalised: 2026-08-13*
*Version: v4.6.0*
