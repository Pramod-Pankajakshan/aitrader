"""
ml_data.py — ML decision data collection module (v4.6.0)

Handles all SQLite operations for buy and skip decision tracking.
simplebot.py imports this module — no SQLite code touches simplebot directly.

Tables:
  buy_decisions  — one row per should_buy() call that returns True
  skip_decisions — one row per should_buy() call that returns False

Usage:
  import ml_data as MLD
  MLD.init_db()
  MLD.insert_buy(log_id, trade_id, symbol, price, reason, indicators)
  MLD.insert_skip(log_id, symbol, price, reason, indicators)
  MLD.run_checks(positions, price_history)   # called every bot iteration
  MLD.write_actual_outcome(trade_id, net_usd, hold_hours, exit_reason)
"""

import os
import json
import sqlite3
import time
from datetime import datetime

VERSION = "4.9.3"

# ── Default paths (overridden in tests via kwargs) ────────────────────────────
_BASE_DIR   = os.path.dirname(os.path.abspath(__file__))
_DS_DIR     = os.path.join(_BASE_DIR, "datastore", "BINANCE.US")
_DEFAULT_DB = os.path.join(_DS_DIR, "training", "ml_decisions.db")
_PENDING_BUY_PATH  = os.path.join(_DS_DIR, "training", "pending_buy_checks.json")
_PENDING_SKIP_PATH = os.path.join(_DS_DIR, "training", "pending_skip_checks.json")
_PENDING_SELL_PATH = os.path.join(_DS_DIR, "training", "pending_sell_checks.json")
_PENDING_HOLD_PATH = os.path.join(_DS_DIR, "training", "pending_hold_checks.json")

# ── Label thresholds ──────────────────────────────────────────────────────────
GREAT_HOLD_HOURS  = 2.0    # profit within 2h = great
GOOD_HOLD_HOURS   = 24.0   # profit within 24h = good
SLOW_HOLD_HOURS   = 72.0   # profit within 72h = slow (capital tied up)
# >72h profitable close = "late" (bad entry — got lucky, do NOT train as win)
MIN_NET_PROFIT    = 0.25   # minimum net USD to count as profit
TRACK_WINDOW_HRS  = 6.0    # hard stop for min/max tracking
NEUTRAL_BAND_PCT  = 1.0    # price move < 1% = neutral verdict

# v4.9.3: 2h entry quality thresholds
ENTRY_UP_PCT   = 1.5    # price must rise >= 1.5% to be bullish
ENTRY_DIP_PCT  = 1.0    # dip > 1.0% on the way up → RECOVERY not CLEAN_BULL
ENTRY_DN_PCT   = 1.5    # price fell >= 1.5% → DOWN
WINDOW_2H_LOW  = 1.833  # 1h50m — earliest we write the 2h outcome
WINDOW_2H_HIGH = 2.25   # 2h15m — latest we write it


# ══════════════════════════════════════════════════════════════════════════════
#  INDICATOR COLUMNS — all 68, same order in both tables
# ══════════════════════════════════════════════════════════════════════════════

_INDICATOR_COLS = [
    # Price action
    "rsi", "macd_line", "macd_signal", "macd_hist",
    "ema9", "ema21", "ema_cross_val",
    "bb_upper", "bb_mid", "bb_lower", "bb_pct", "bb_width",
    "stoch_rsi", "vol_signal", "is_uptrend",
    "roc5", "roc10", "vwap_pct", "atr_pct",
    # Market context
    "market", "btc_price", "btc_rsi", "btc_momentum",
    "btc_drop_pct", "btc_1h_chg", "eth_price", "eth_momentum",
    # Sentiment
    "fg_value", "fg_label", "fg_zone", "is_weekend", "hour_utc",
    # Microstructure
    "ob_imbalance", "flow_ratio", "cx_signal",
    # Signal engine
    "sig_score", "score_floor",
    "score_rsi_pts", "score_roc_pts", "score_vwap_pts",
    "score_volume_pts", "score_bb_pts", "score_atr_pts",
    "score_us_hours_pts", "score_ema_cross_pts",
    "score_btc_pts", "score_fg_pts",
    # ML
    "ml_vote", "ml_accuracy", "ml_trusted", "ml_semi", "ml_ignored",
    # Portfolio
    "is_dca", "n_positions_open", "n_underwater", "pct_underwater", "usd_balance",
    # Gates
    "is_knife", "knife_reason", "hold_chk_score",
]

_MINMAX_COLS = [
    "price_min", "price_min_pct", "price_min_at",
    "price_max", "price_max_pct", "price_max_at",
]


# ══════════════════════════════════════════════════════════════════════════════
#  SCHEMA
# ══════════════════════════════════════════════════════════════════════════════

def _indicator_col_defs():
    return "\n".join(f"    {col} REAL," for col in _INDICATOR_COLS
                     if col not in ("ema_cross_val", "vol_signal", "market",
                                    "btc_momentum", "eth_momentum", "fg_label",
                                    "fg_zone", "cx_signal", "ml_vote",
                                    "knife_reason")) + \
           "\n" + \
           "\n".join(f"    {col} TEXT,"
                     for col in ("ema_cross_val", "vol_signal", "market",
                                 "btc_momentum", "eth_momentum", "fg_label",
                                 "fg_zone", "cx_signal", "ml_vote", "knife_reason")
                     if col in _INDICATOR_COLS)


_BUY_SCHEMA = """
CREATE TABLE IF NOT EXISTS buy_decisions (
    -- Identity
    log_id      TEXT PRIMARY KEY,
    ts          TEXT NOT NULL,
    symbol      TEXT NOT NULL,
    price       REAL NOT NULL,
    decision    TEXT NOT NULL DEFAULT 'BUY',
    reason      TEXT,
    trade_id    TEXT,

    -- Indicators (68 columns, frozen at insert)
    rsi REAL, macd_line REAL, macd_signal REAL, macd_hist REAL,
    ema9 REAL, ema21 REAL, ema_cross_val TEXT,
    bb_upper REAL, bb_mid REAL, bb_lower REAL, bb_pct REAL, bb_width REAL,
    stoch_rsi REAL, vol_signal TEXT, is_uptrend INTEGER,
    roc5 REAL, roc10 REAL, vwap_pct REAL, atr_pct REAL,
    market TEXT, btc_price REAL, btc_rsi REAL, btc_momentum TEXT,
    btc_drop_pct REAL, btc_1h_chg REAL, eth_price REAL, eth_momentum TEXT,
    fg_value REAL, fg_label TEXT, fg_zone TEXT, is_weekend INTEGER, hour_utc INTEGER,
    ob_imbalance REAL, flow_ratio REAL, cx_signal TEXT,
    sig_score REAL, score_floor REAL,
    score_rsi_pts REAL, score_roc_pts REAL, score_vwap_pts REAL,
    score_volume_pts REAL, score_bb_pts REAL, score_atr_pts REAL,
    score_us_hours_pts REAL, score_ema_cross_pts REAL,
    score_btc_pts REAL, score_fg_pts REAL,
    ml_vote TEXT, ml_accuracy REAL, ml_trusted INTEGER, ml_semi INTEGER, ml_ignored INTEGER,
    is_dca INTEGER, n_positions_open INTEGER, n_underwater INTEGER,
    pct_underwater REAL, usd_balance REAL,
    is_knife INTEGER, knife_reason TEXT, hold_chk_score REAL,

    -- 6hr min/max tracking
    price_min REAL, price_min_pct REAL, price_min_at REAL,
    price_max REAL, price_max_pct REAL, price_max_at REAL,

    -- Training outcome (6hr window)
    buy_quality     TEXT,
    hold_hours_6h   REAL,
    label_ts        TEXT,

    -- Actual outcome (whenever trade closes)
    actual_net_usd      REAL,
    actual_hold_hours   REAL,
    actual_exit_reason  TEXT,
    actual_outcome_ts   TEXT,
    actual_quality      TEXT
)
"""

_SKIP_SCHEMA = """
CREATE TABLE IF NOT EXISTS skip_decisions (
    -- Identity
    log_id      TEXT PRIMARY KEY,
    ts          TEXT NOT NULL,
    symbol      TEXT NOT NULL,
    price       REAL NOT NULL,
    decision    TEXT NOT NULL DEFAULT 'SKIP',
    reason      TEXT,

    -- Indicators (68 columns, frozen at insert)
    rsi REAL, macd_line REAL, macd_signal REAL, macd_hist REAL,
    ema9 REAL, ema21 REAL, ema_cross_val TEXT,
    bb_upper REAL, bb_mid REAL, bb_lower REAL, bb_pct REAL, bb_width REAL,
    stoch_rsi REAL, vol_signal TEXT, is_uptrend INTEGER,
    roc5 REAL, roc10 REAL, vwap_pct REAL, atr_pct REAL,
    market TEXT, btc_price REAL, btc_rsi REAL, btc_momentum TEXT,
    btc_drop_pct REAL, btc_1h_chg REAL, eth_price REAL, eth_momentum TEXT,
    fg_value REAL, fg_label TEXT, fg_zone TEXT, is_weekend INTEGER, hour_utc INTEGER,
    ob_imbalance REAL, flow_ratio REAL, cx_signal TEXT,
    sig_score REAL, score_floor REAL,
    score_rsi_pts REAL, score_roc_pts REAL, score_vwap_pts REAL,
    score_volume_pts REAL, score_bb_pts REAL, score_atr_pts REAL,
    score_us_hours_pts REAL, score_ema_cross_pts REAL,
    score_btc_pts REAL, score_fg_pts REAL,
    ml_vote TEXT, ml_accuracy REAL, ml_trusted INTEGER, ml_semi INTEGER, ml_ignored INTEGER,
    is_dca INTEGER, n_positions_open INTEGER, n_underwater INTEGER,
    pct_underwater REAL, usd_balance REAL,
    is_knife INTEGER, knife_reason TEXT, hold_chk_score REAL,

    -- 6hr min/max tracking
    price_min REAL, price_min_pct REAL, price_min_at REAL,
    price_max REAL, price_max_pct REAL, price_max_at REAL,

    -- Skip labels (written at 6hr mark)
    market_verdict  TEXT,
    bot_caught_it   INTEGER,
    label_ts        TEXT,

    -- 2h forward outcome (v4.9.3)
    future_price_2h     REAL,
    future_price_low_2h REAL,
    entry_quality       TEXT
)
"""


_SELL_SCHEMA = """
CREATE TABLE IF NOT EXISTS sell_decisions (
    -- Identity
    log_id      TEXT PRIMARY KEY,
    ts          TEXT NOT NULL,
    symbol      TEXT NOT NULL,
    sell_price  REAL NOT NULL,
    decision    TEXT NOT NULL DEFAULT 'SELL',
    exit_reason TEXT,
    trade_id    TEXT,

    -- Trade context (known at sell time)
    buy_price           REAL,
    net_usd             REAL,
    hold_hours          REAL,
    peak_price_seen     REAL,
    peak_pct            REAL,
    score_hold_at_sell  REAL,

    -- Indicators (68 columns, frozen at sell time)
    rsi REAL, macd_line REAL, macd_signal REAL, macd_hist REAL,
    ema9 REAL, ema21 REAL, ema_cross_val TEXT,
    bb_upper REAL, bb_mid REAL, bb_lower REAL, bb_pct REAL, bb_width REAL,
    stoch_rsi REAL, vol_signal TEXT, is_uptrend INTEGER,
    roc5 REAL, roc10 REAL, vwap_pct REAL, atr_pct REAL,
    market TEXT, btc_price REAL, btc_rsi REAL, btc_momentum TEXT,
    btc_drop_pct REAL, btc_1h_chg REAL, eth_price REAL, eth_momentum TEXT,
    fg_value REAL, fg_label TEXT, fg_zone TEXT, is_weekend INTEGER, hour_utc INTEGER,
    ob_imbalance REAL, flow_ratio REAL, cx_signal TEXT,
    sig_score REAL, score_floor REAL,
    score_rsi_pts REAL, score_roc_pts REAL, score_vwap_pts REAL,
    score_volume_pts REAL, score_bb_pts REAL, score_atr_pts REAL,
    score_us_hours_pts REAL, score_ema_cross_pts REAL,
    score_btc_pts REAL, score_fg_pts REAL,
    ml_vote TEXT, ml_accuracy REAL, ml_trusted INTEGER, ml_semi INTEGER, ml_ignored INTEGER,
    is_dca INTEGER, n_positions_open INTEGER, n_underwater INTEGER,
    pct_underwater REAL, usd_balance REAL,
    is_knife INTEGER, knife_reason TEXT, hold_chk_score REAL,

    -- 6hr post-sell min/max tracking
    price_min REAL, price_min_pct REAL, price_min_at REAL,
    price_max REAL, price_max_pct REAL, price_max_at REAL,

    -- Training label (written at 6hr mark)
    sell_quality TEXT,
    label_ts     TEXT
)
"""

_HOLD_SCHEMA = """
CREATE TABLE IF NOT EXISTS hold_decisions (
    -- Identity
    log_id      TEXT PRIMARY KEY,
    ts          TEXT NOT NULL,
    symbol      TEXT NOT NULL,
    hold_price  REAL NOT NULL,
    decision    TEXT NOT NULL DEFAULT 'HOLD',
    trigger     TEXT,
    trade_id    TEXT,

    -- Hold context at this check
    buy_price    REAL,
    hold_hours   REAL,
    pct_from_buy REAL,
    score_hold   REAL,

    -- Indicators (68 columns, frozen at this check)
    rsi REAL, macd_line REAL, macd_signal REAL, macd_hist REAL,
    ema9 REAL, ema21 REAL, ema_cross_val TEXT,
    bb_upper REAL, bb_mid REAL, bb_lower REAL, bb_pct REAL, bb_width REAL,
    stoch_rsi REAL, vol_signal TEXT, is_uptrend INTEGER,
    roc5 REAL, roc10 REAL, vwap_pct REAL, atr_pct REAL,
    market TEXT, btc_price REAL, btc_rsi REAL, btc_momentum TEXT,
    btc_drop_pct REAL, btc_1h_chg REAL, eth_price REAL, eth_momentum TEXT,
    fg_value REAL, fg_label TEXT, fg_zone TEXT, is_weekend INTEGER, hour_utc INTEGER,
    ob_imbalance REAL, flow_ratio REAL, cx_signal TEXT,
    sig_score REAL, score_floor REAL,
    score_rsi_pts REAL, score_roc_pts REAL, score_vwap_pts REAL,
    score_volume_pts REAL, score_bb_pts REAL, score_atr_pts REAL,
    score_us_hours_pts REAL, score_ema_cross_pts REAL,
    score_btc_pts REAL, score_fg_pts REAL,
    ml_vote TEXT, ml_accuracy REAL, ml_trusted INTEGER, ml_semi INTEGER, ml_ignored INTEGER,
    is_dca INTEGER, n_positions_open INTEGER, n_underwater INTEGER,
    pct_underwater REAL, usd_balance REAL,
    is_knife INTEGER, knife_reason TEXT, hold_chk_score REAL,

    -- 6hr post-hold-check min/max tracking
    price_min REAL, price_min_pct REAL, price_min_at REAL,
    price_max REAL, price_max_pct REAL, price_max_at REAL,

    -- Training label (written at 6hr mark)
    hold_quality TEXT,
    label_ts     TEXT
)
"""


# ══════════════════════════════════════════════════════════════════════════════
#  INIT
# ══════════════════════════════════════════════════════════════════════════════

def init_db(db_path=None):
    """Create tables if they don't exist. Safe to call multiple times."""
    db_path = db_path or _DEFAULT_DB
    parent = os.path.dirname(db_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.execute(_BUY_SCHEMA)
    conn.execute(_SKIP_SCHEMA)
    conn.execute(_SELL_SCHEMA)
    conn.execute(_HOLD_SCHEMA)
    conn.commit()
    conn.close()


def _get_conn(db_path):
    conn = sqlite3.connect(db_path or _DEFAULT_DB)
    conn.row_factory = sqlite3.Row
    return conn


# ══════════════════════════════════════════════════════════════════════════════
#  HELPERS
# ══════════════════════════════════════════════════════════════════════════════

def _now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _ind_val(indicators, key):
    """Safely get indicator value, converting booleans to int for SQLite."""
    v = indicators.get(key)
    if isinstance(v, bool):
        return int(v)
    return v


def _build_ind_params(indicators):
    """Return ordered list of indicator values for SQL insert."""
    return [_ind_val(indicators, col) for col in _INDICATOR_COLS]


# ══════════════════════════════════════════════════════════════════════════════
#  INSERT
# ══════════════════════════════════════════════════════════════════════════════

def insert_buy(log_id, trade_id, symbol, price, reason, indicators,
               pr_vote=None, exp_vote=None, rule_vote=None, db_path=None):
    """
    Insert one BUY decision row.
    All outcome columns are NULL at insert — filled later by update functions.
    pr_vote / exp_vote / rule_vote: per-model vote strings (BUY/HOLD/SELL/None).
    """
    db_path = db_path or _DEFAULT_DB
    cols = ["log_id", "ts", "symbol", "price", "decision", "reason", "trade_id"] + _INDICATOR_COLS
    vals = [log_id, _now_str(), symbol, price, "BUY", reason, trade_id] + _build_ind_params(indicators)
    # Append vote columns only when at least one is provided
    if pr_vote is not None or exp_vote is not None or rule_vote is not None:
        cols += ["pr_vote", "exp_vote", "rule_vote"]
        vals += [pr_vote, exp_vote, rule_vote]
    placeholders = ",".join(["?"] * len(cols))
    col_str = ",".join(cols)
    conn = _get_conn(db_path)
    try:
        conn.execute(f"INSERT INTO buy_decisions ({col_str}) VALUES ({placeholders})", vals)
        conn.commit()
    finally:
        conn.close()


def insert_skip(log_id, symbol, price, reason, indicators,
                pr_vote=None, exp_vote=None, rule_vote=None, db_path=None):
    """
    Insert one SKIP decision row.
    All label columns are NULL at insert — filled at 6hr mark.
    pr_vote / exp_vote / rule_vote: per-model vote strings (BUY/HOLD/SELL/None).
    """
    db_path = db_path or _DEFAULT_DB
    cols = ["log_id", "ts", "symbol", "price", "decision", "reason"] + _INDICATOR_COLS
    vals = [log_id, _now_str(), symbol, price, "SKIP", reason] + _build_ind_params(indicators)
    # Append vote columns only when at least one is provided
    if pr_vote is not None or exp_vote is not None or rule_vote is not None:
        cols += ["pr_vote", "exp_vote", "rule_vote"]
        vals += [pr_vote, exp_vote, rule_vote]
    placeholders = ",".join(["?"] * len(cols))
    col_str = ",".join(cols)
    conn = _get_conn(db_path)
    try:
        conn.execute(f"INSERT INTO skip_decisions ({col_str}) VALUES ({placeholders})", vals)
        conn.commit()
    finally:
        conn.close()


def insert_sell(log_id, trade_id, symbol, sell_price, exit_reason,
                buy_price, net_usd, hold_hours,
                peak_price_seen, score_hold_at_sell,
                indicators, db_path=None):
    """
    Insert one SELL decision row.
    Called the moment a trade closes. All 6hr tracking columns are NULL at insert.
    """
    db_path = db_path or _DEFAULT_DB
    peak_pct = _pct(peak_price_seen, buy_price) if buy_price else None
    cols = (["log_id", "ts", "symbol", "sell_price", "decision", "exit_reason", "trade_id",
             "buy_price", "net_usd", "hold_hours", "peak_price_seen", "peak_pct",
             "score_hold_at_sell"] + _INDICATOR_COLS)
    vals = ([log_id, _now_str(), symbol, sell_price, "SELL", exit_reason, trade_id,
             buy_price, net_usd, hold_hours, peak_price_seen, peak_pct,
             score_hold_at_sell] + _build_ind_params(indicators))
    placeholders = ",".join(["?"] * len(cols))
    col_str = ",".join(cols)
    conn = _get_conn(db_path)
    try:
        conn.execute(f"INSERT INTO sell_decisions ({col_str}) VALUES ({placeholders})", vals)
        conn.commit()
    finally:
        conn.close()


def insert_hold(log_id, trade_id, symbol, hold_price, trigger,
                buy_price, hold_hours, pct_from_buy, score_hold,
                indicators, db_path=None):
    """
    Insert one HOLD decision row (delta-triggered).
    Called when any of the 6 delta triggers fire inside should_sell().
    All 6hr tracking columns are NULL at insert.
    """
    db_path = db_path or _DEFAULT_DB
    cols = (["log_id", "ts", "symbol", "hold_price", "decision", "trigger", "trade_id",
             "buy_price", "hold_hours", "pct_from_buy", "score_hold"] + _INDICATOR_COLS)
    vals = ([log_id, _now_str(), symbol, hold_price, "HOLD", trigger, trade_id,
             buy_price, hold_hours, pct_from_buy, score_hold] + _build_ind_params(indicators))
    placeholders = ",".join(["?"] * len(cols))
    col_str = ",".join(cols)
    conn = _get_conn(db_path)
    try:
        conn.execute(f"INSERT INTO hold_decisions ({col_str}) VALUES ({placeholders})", vals)
        conn.commit()
    finally:
        conn.close()


# ══════════════════════════════════════════════════════════════════════════════
#  MIN/MAX UPDATES
# ══════════════════════════════════════════════════════════════════════════════

def _pct(current, reference):
    if not reference or reference == 0:
        return 0.0
    return round((current - reference) / reference * 100, 4)


def update_minmax_buy(log_id, current_price, buy_price, hours_elapsed, db_path=None):
    """Update price_min/price_max for a buy row if new extremes are hit."""
    db_path = db_path or _DEFAULT_DB
    conn = _get_conn(db_path)
    try:
        row = conn.execute(
            "SELECT price_min, price_max FROM buy_decisions WHERE log_id=?",
            (log_id,)).fetchone()
        if row is None:
            return

        cur_min = row["price_min"]
        cur_max = row["price_max"]

        updates = {}
        if cur_min is None or current_price < cur_min:
            updates["price_min"] = current_price
            updates["price_min_pct"] = _pct(current_price, buy_price)
            updates["price_min_at"] = round(hours_elapsed, 4)

        if cur_max is None or current_price > cur_max:
            updates["price_max"] = current_price
            updates["price_max_pct"] = _pct(current_price, buy_price)
            updates["price_max_at"] = round(hours_elapsed, 4)

        if updates:
            set_clause = ", ".join(f"{k}=?" for k in updates)
            conn.execute(
                f"UPDATE buy_decisions SET {set_clause} WHERE log_id=?",
                list(updates.values()) + [log_id])
            conn.commit()
    finally:
        conn.close()


def update_minmax_skip(log_id, current_price, skip_price, hours_elapsed, db_path=None):
    """Update price_min/price_max for a skip row if new extremes are hit."""
    db_path = db_path or _DEFAULT_DB
    conn = _get_conn(db_path)
    try:
        row = conn.execute(
            "SELECT price_min, price_max FROM skip_decisions WHERE log_id=?",
            (log_id,)).fetchone()
        if row is None:
            return

        cur_min = row["price_min"]
        cur_max = row["price_max"]

        updates = {}
        if cur_min is None or current_price < cur_min:
            updates["price_min"] = current_price
            updates["price_min_pct"] = _pct(current_price, skip_price)
            updates["price_min_at"] = round(hours_elapsed, 4)

        if cur_max is None or current_price > cur_max:
            updates["price_max"] = current_price
            updates["price_max_pct"] = _pct(current_price, skip_price)
            updates["price_max_at"] = round(hours_elapsed, 4)

        if updates:
            set_clause = ", ".join(f"{k}=?" for k in updates)
            conn.execute(
                f"UPDATE skip_decisions SET {set_clause} WHERE log_id=?",
                list(updates.values()) + [log_id])
            conn.commit()
    finally:
        conn.close()


def update_minmax_sell(log_id, current_price, sell_price, hours_since, db_path=None):
    """Update price_min/max for a sell row (post-sell tracking)."""
    db_path = db_path or _DEFAULT_DB
    conn = _get_conn(db_path)
    try:
        row = conn.execute(
            "SELECT price_min, price_max FROM sell_decisions WHERE log_id=?",
            (log_id,)).fetchone()
        if row is None:
            return

        updates = {}
        cur_min, cur_max = row["price_min"], row["price_max"]

        if cur_min is None or current_price < cur_min:
            updates["price_min"] = current_price
            updates["price_min_pct"] = _pct(current_price, sell_price)
            updates["price_min_at"] = round(hours_since, 4)

        if cur_max is None or current_price > cur_max:
            updates["price_max"] = current_price
            updates["price_max_pct"] = _pct(current_price, sell_price)
            updates["price_max_at"] = round(hours_since, 4)

        if updates:
            set_clause = ", ".join(f"{k}=?" for k in updates)
            conn.execute(
                f"UPDATE sell_decisions SET {set_clause} WHERE log_id=?",
                list(updates.values()) + [log_id])
            conn.commit()
    finally:
        conn.close()


def update_minmax_hold(log_id, current_price, hold_price, hours_since, db_path=None):
    """Update price_min/max for a hold row (post-hold-check tracking)."""
    db_path = db_path or _DEFAULT_DB
    conn = _get_conn(db_path)
    try:
        row = conn.execute(
            "SELECT price_min, price_max FROM hold_decisions WHERE log_id=?",
            (log_id,)).fetchone()
        if row is None:
            return

        updates = {}
        cur_min, cur_max = row["price_min"], row["price_max"]

        if cur_min is None or current_price < cur_min:
            updates["price_min"] = current_price
            updates["price_min_pct"] = _pct(current_price, hold_price)
            updates["price_min_at"] = round(hours_since, 4)

        if cur_max is None or current_price > cur_max:
            updates["price_max"] = current_price
            updates["price_max_pct"] = _pct(current_price, hold_price)
            updates["price_max_at"] = round(hours_since, 4)

        if updates:
            set_clause = ", ".join(f"{k}=?" for k in updates)
            conn.execute(
                f"UPDATE hold_decisions SET {set_clause} WHERE log_id=?",
                list(updates.values()) + [log_id])
            conn.commit()
    finally:
        conn.close()


# ══════════════════════════════════════════════════════════════════════════════
#  LABELING
# ══════════════════════════════════════════════════════════════════════════════

def compute_buy_quality(net_usd, hold_hours, trade_closed):
    """
    Compute buy_quality label for training.

    great — profit >= MIN_NET_PROFIT AND closed within 2h    → great entry, train as WIN
    good  — profit >= MIN_NET_PROFIT AND closed within 24h   → acceptable,  train as WIN
    slow  — profit >= MIN_NET_PROFIT AND closed within 72h   → capital tied up, train as LOSS
    late  — profit >= MIN_NET_PROFIT AND closed AFTER 72h    → bad entry (got lucky), train as LOSS
    flat  — closed but net_usd < MIN_NET_PROFIT              → effectively zero, train as LOSS
    loss  — closed at net loss                               → train as LOSS
    slow  — still open (trade not closed yet)                → pending, label updated on close

    NOTE: "late" is the most important signal — a profitable trade that took >72h
    means the entry timing was wrong. The model must learn to AVOID these setups.
    """
    if not trade_closed:
        return "slow"
    if net_usd is None:
        return "slow"
    if net_usd < 0:
        return "loss"
    if net_usd < MIN_NET_PROFIT:
        return "flat"
    if hold_hours is None:
        return "good"
    if hold_hours <= GREAT_HOLD_HOURS:
        return "great"
    if hold_hours <= GOOD_HOLD_HOURS:
        return "good"
    if hold_hours <= SLOW_HOLD_HOURS:
        return "slow"
    # hold_hours > 72h AND profitable = BAD entry — model must treat this as a failure
    return "late"


def compute_market_verdict(price_max_pct, price_min_pct, sell_pct):
    """
    Compute market_verdict for a skip row.

    missed  — price spiked >= sell_pct (missed opportunity)
    correct — price fell > 1% and never spiked to sell_pct (correct skip)
    neutral — price moved < 1% either way
    """
    if price_max_pct is None or price_min_pct is None:
        return "neutral"
    if price_max_pct >= sell_pct:
        return "missed"
    if price_min_pct < -NEUTRAL_BAND_PCT and price_max_pct < sell_pct:
        return "correct"
    if abs(price_max_pct) < NEUTRAL_BAND_PCT and abs(price_min_pct) < NEUTRAL_BAND_PCT:
        return "neutral"
    return "neutral"


def compute_bot_caught_it(symbol, skip_ts_unix, window_hours=6.0, db_path=None):
    """
    Check if bot bought same symbol within window_hours of skip AND made profit.
    Returns True/False.
    """
    db_path = db_path or _DEFAULT_DB
    window_start = datetime.fromtimestamp(skip_ts_unix).strftime("%Y-%m-%d %H:%M:%S")
    window_end   = datetime.fromtimestamp(
        skip_ts_unix + window_hours * 3600).strftime("%Y-%m-%d %H:%M:%S")
    conn = _get_conn(db_path)
    try:
        row = conn.execute("""
            SELECT COUNT(*) as cnt FROM buy_decisions
            WHERE symbol = ?
            AND ts >= ? AND ts <= ?
            AND actual_quality IN ('great', 'good')
        """, (symbol, window_start, window_end)).fetchone()
        return row["cnt"] > 0
    finally:
        conn.close()


def write_training_label_buy(log_id, net_usd, hold_hours, trade_closed, db_path=None):
    """Write buy_quality training label to a buy row."""
    db_path = db_path or _DEFAULT_DB
    quality = compute_buy_quality(net_usd, hold_hours, trade_closed)
    conn = _get_conn(db_path)
    try:
        conn.execute("""
            UPDATE buy_decisions
            SET buy_quality=?, hold_hours_6h=?, label_ts=?
            WHERE log_id=?
        """, (quality, hold_hours, _now_str(), log_id))
        conn.commit()
    finally:
        conn.close()


def compute_entry_quality(entry_price, future_price_2h, future_price_low_2h):
    """
    Compute 2h entry quality label for a skipped row.

    CLEAN_BULL — price rose >= 1.5% AND never dipped > 1.0% on the way up
    RECOVERY   — price rose >= 1.5% BUT dipped > 1.0% first (V-shaped recovery)
    DOWN       — price fell >= 1.5% at T+2h
    FLAT       — price moved < 1.5% either way (discard at training time)
    """
    if not entry_price or entry_price <= 0:
        return "FLAT"
    if future_price_2h is None or future_price_low_2h is None:
        return "FLAT"
    recovery_pct = (future_price_2h - entry_price) / entry_price * 100
    dip_pct      = (future_price_low_2h - entry_price) / entry_price * 100
    if recovery_pct >= ENTRY_UP_PCT:
        if dip_pct >= -ENTRY_DIP_PCT:
            return "CLEAN_BULL"
        else:
            return "RECOVERY"
    elif recovery_pct <= -ENTRY_DN_PCT:
        return "DOWN"
    return "FLAT"


def write_2h_outcome_skip(log_id, future_price_2h, future_price_low_2h,
                           entry_price, db_path=None):
    """
    Write 2h forward outcome to a skip row. Idempotent — only writes
    if future_price_2h IS NULL (first write wins).
    """
    db_path = db_path or _DEFAULT_DB
    quality = compute_entry_quality(entry_price, future_price_2h, future_price_low_2h)
    conn = _get_conn(db_path)
    try:
        conn.execute("""
            UPDATE skip_decisions
            SET future_price_2h=?, future_price_low_2h=?, entry_quality=?
            WHERE log_id=? AND future_price_2h IS NULL
        """, (future_price_2h, future_price_low_2h, quality, log_id))
        conn.commit()
    finally:
        conn.close()


def write_training_label_skip(log_id, market_verdict, bot_caught_it, db_path=None):
    """Write market_verdict and bot_caught_it labels to a skip row."""
    db_path = db_path or _DEFAULT_DB
    conn = _get_conn(db_path)
    try:
        conn.execute("""
            UPDATE skip_decisions
            SET market_verdict=?, bot_caught_it=?, label_ts=?
            WHERE log_id=?
        """, (market_verdict, int(bool(bot_caught_it)), _now_str(), log_id))
        conn.commit()
    finally:
        conn.close()


def compute_sell_quality(price_max_pct, price_min_pct, sell_pct):
    """
    Compute sell_quality label.

    great   — price_max_pct <= 0 (price fell after sell — perfect timing)
    early   — price_max_pct >= sell_pct (price kept running — sold too early)
    correct — price_max_pct < sell_pct AND price_min_pct < -1% (price fell back — good timing)
    neutral — price moved < 1% in either direction (inconclusive)
    """
    if price_max_pct is None or price_min_pct is None:
        return "neutral"
    if price_max_pct <= 0:
        return "great"
    if price_max_pct >= sell_pct:
        return "early"
    if price_min_pct < -NEUTRAL_BAND_PCT:
        return "correct"
    return "neutral"


def compute_hold_quality(price_max_pct, price_min_pct):
    """
    Compute hold_quality label.

    correct — price_max_pct >= 1% (price rose — holding was right)
    wrong   — price_min_pct <= -1% AND price_max_pct < 1% (price dropped — should have sold)
    neutral — price stayed within ±1% (inconclusive)
    """
    if price_max_pct is None or price_min_pct is None:
        return "neutral"
    if price_max_pct >= NEUTRAL_BAND_PCT:
        return "correct"
    if price_min_pct <= -NEUTRAL_BAND_PCT:
        return "wrong"
    return "neutral"


def write_training_label_sell(log_id, sell_pct, db_path=None):
    """Write sell_quality training label to a sell row at the 6hr mark."""
    db_path = db_path or _DEFAULT_DB
    conn = _get_conn(db_path)
    try:
        row = conn.execute(
            "SELECT price_max_pct, price_min_pct FROM sell_decisions WHERE log_id=?",
            (log_id,)).fetchone()
        if row is None:
            return
        quality = compute_sell_quality(
            price_max_pct=row["price_max_pct"],
            price_min_pct=row["price_min_pct"],
            sell_pct=sell_pct)
        conn.execute(
            "UPDATE sell_decisions SET sell_quality=?, label_ts=? WHERE log_id=?",
            (quality, _now_str(), log_id))
        conn.commit()
    finally:
        conn.close()


def write_training_label_hold(log_id, db_path=None):
    """Write hold_quality training label to a hold row at the 6hr mark."""
    db_path = db_path or _DEFAULT_DB
    conn = _get_conn(db_path)
    try:
        row = conn.execute(
            "SELECT price_max_pct, price_min_pct FROM hold_decisions WHERE log_id=?",
            (log_id,)).fetchone()
        if row is None:
            return
        quality = compute_hold_quality(
            price_max_pct=row["price_max_pct"],
            price_min_pct=row["price_min_pct"])
        conn.execute(
            "UPDATE hold_decisions SET hold_quality=?, label_ts=? WHERE log_id=?",
            (quality, _now_str(), log_id))
        conn.commit()
    finally:
        conn.close()


def write_actual_outcome(trade_id, net_usd, hold_hours, exit_reason, db_path=None):
    """
    Write actual trade outcome to buy row by trade_id.
    Called when trade closes — no time limit.
    Unknown trade_id is silently ignored.
    """
    db_path = db_path or _DEFAULT_DB
    quality = compute_buy_quality(net_usd, hold_hours, trade_closed=True)
    conn = _get_conn(db_path)
    try:
        conn.execute("""
            UPDATE buy_decisions
            SET actual_net_usd=?, actual_hold_hours=?,
                actual_exit_reason=?, actual_outcome_ts=?, actual_quality=?
            WHERE trade_id=?
        """, (net_usd, hold_hours, exit_reason, _now_str(), quality, trade_id))
        conn.commit()
    except Exception:
        pass  # unknown trade_id — no-op
    finally:
        conn.close()


# ══════════════════════════════════════════════════════════════════════════════
#  PENDING CHECKS — JSON queue for min/max background tracking
# ══════════════════════════════════════════════════════════════════════════════

def _load_pending(path):
    """Load pending checks JSON. Returns empty list on missing or corrupt file."""
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_pending(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(data, f, indent=2)


def add_pending_buy(log_id, trade_id, symbol, buy_price, pending_path=None):
    """Add a new buy entry to the pending checks queue."""
    path = pending_path or _PENDING_BUY_PATH
    data = _load_pending(path)
    data.append({
        "log_id":        log_id,
        "trade_id":      trade_id,
        "symbol":        symbol,
        "buy_price":     buy_price,
        "buy_time":      time.time(),
        "price_min":     None,
        "price_min_pct": None,
        "price_min_at":  None,
        "price_max":     None,
        "price_max_pct": None,
        "price_max_at":  None,
    })
    _save_pending(path, data)


def add_pending_skip(log_id, symbol, skip_price, pending_path=None):
    """Add a new skip entry to the pending checks queue."""
    path = pending_path or _PENDING_SKIP_PATH
    data = _load_pending(path)
    data.append({
        "log_id":        log_id,
        "symbol":        symbol,
        "skip_price":    skip_price,
        "skip_time":     time.time(),
        "price_min":     None,
        "price_min_pct": None,
        "price_min_at":  None,
        "price_max":     None,
        "price_max_pct": None,
        "price_max_at":  None,
    })
    _save_pending(path, data)


def remove_pending_buy(log_id, pending_path=None):
    """Remove a buy entry from the pending queue by log_id."""
    path = pending_path or _PENDING_BUY_PATH
    data = _load_pending(path)
    data = [e for e in data if e.get("log_id") != log_id]
    _save_pending(path, data)


def remove_pending_skip(log_id, pending_path=None):
    """Remove a skip entry from the pending queue by log_id."""
    path = pending_path or _PENDING_SKIP_PATH
    data = _load_pending(path)
    data = [e for e in data if e.get("log_id") != log_id]
    _save_pending(path, data)


def add_pending_sell(log_id, symbol, sell_price, sell_pct, pending_sell_path=None):
    """Add a new sell entry to the pending sell checks queue."""
    path = pending_sell_path or _PENDING_SELL_PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    data = _load_pending(path)
    data.append({
        "log_id":        log_id,
        "symbol":        symbol,
        "sell_price":    sell_price,
        "sell_time":     time.time(),
        "sell_pct":      sell_pct,
        "price_min":     None,
        "price_min_pct": None,
        "price_min_at":  None,
        "price_max":     None,
        "price_max_pct": None,
        "price_max_at":  None,
    })
    _save_pending(path, data)


def add_pending_hold(log_id, symbol, hold_price, pending_hold_path=None):
    """Add a new hold entry to the pending hold checks queue."""
    path = pending_hold_path or _PENDING_HOLD_PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    data = _load_pending(path)
    data.append({
        "log_id":        log_id,
        "symbol":        symbol,
        "hold_price":    hold_price,
        "hold_time":     time.time(),
        "price_min":     None,
        "price_min_pct": None,
        "price_min_at":  None,
        "price_max":     None,
        "price_max_pct": None,
        "price_max_at":  None,
    })
    _save_pending(path, data)


def remove_pending_sell(log_id, pending_sell_path=None):
    """Remove a sell entry from the pending queue by log_id."""
    path = pending_sell_path or _PENDING_SELL_PATH
    data = _load_pending(path)
    data = [e for e in data if e.get("log_id") != log_id]
    _save_pending(path, data)


def remove_pending_hold(log_id, pending_hold_path=None):
    """Remove a hold entry from the pending queue by log_id."""
    path = pending_hold_path or _PENDING_HOLD_PATH
    data = _load_pending(path)
    data = [e for e in data if e.get("log_id") != log_id]
    _save_pending(path, data)


# ══════════════════════════════════════════════════════════════════════════════
#  BACKGROUND CHECKER — called every bot iteration
# ══════════════════════════════════════════════════════════════════════════════

def run_checks(positions=None, get_price_fn=None,
               pending_buy_path=None, pending_skip_path=None,
               pending_sell_path=None, pending_hold_path=None,
               db_path=None, sell_pct_fn=None):
    """
    Background checker — call every bot iteration (~4 min).

    For each pending buy:
      - Update min/max if new extreme hit
      - If 6hr elapsed → write training label, remove from queue
      - If trade closed (not in positions) → write training label

    For each pending skip:
      - Update min/max if new extreme hit
      - If 6hr elapsed → write market_verdict + bot_caught_it, remove from queue

    For each pending sell:
      - Update min/max if new extreme hit
      - If 6hr elapsed → write sell_quality label, remove from queue

    For each pending hold:
      - Update min/max if new extreme hit
      - If 6hr elapsed → write hold_quality label, remove from queue

    Args:
        positions         (dict): current open positions from simplebot
        get_price_fn      (fn):   callable(symbol) → current price or None
        sell_pct_fn       (fn):   callable(symbol) → sell_pct threshold
        pending_*_path, db_path:  overrides for testing
    """
    positions = positions or {}
    get_price_fn = get_price_fn or (lambda sym: None)
    sell_pct_fn  = sell_pct_fn  or (lambda sym: 3.0)

    buy_path  = pending_buy_path  or _PENDING_BUY_PATH
    skip_path = pending_skip_path or _PENDING_SKIP_PATH
    sell_path = pending_sell_path or _PENDING_SELL_PATH
    hold_path = pending_hold_path or _PENDING_HOLD_PATH
    db        = db_path or _DEFAULT_DB

    now = time.time()

    # ── Process pending buys ──────────────────────────────────────────────────
    buys = _load_pending(buy_path)
    updated_buys = []
    for entry in buys:
        log_id    = entry["log_id"]
        trade_id  = entry["trade_id"]
        symbol    = entry["symbol"]
        buy_price = entry["buy_price"]
        buy_time  = entry["buy_time"]
        hours_elapsed = (now - buy_time) / 3600

        current_price = get_price_fn(symbol)
        if current_price:
            update_minmax_buy(log_id, current_price, buy_price,
                              hours_elapsed, db_path=db)
            # Update entry cache
            conn = sqlite3.connect(db)
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT price_min, price_max FROM buy_decisions WHERE log_id=?",
                (log_id,)).fetchone()
            conn.close()
            if row:
                entry["price_min"] = row["price_min"]
                entry["price_max"] = row["price_max"]

        trade_closed = symbol not in positions
        window_done  = hours_elapsed >= TRACK_WINDOW_HRS

        if trade_closed or window_done:
            # Write training label
            conn = sqlite3.connect(db)
            conn.row_factory = sqlite3.Row
            mm = conn.execute(
                "SELECT price_min, price_max, price_min_pct, price_max_pct "
                "FROM buy_decisions WHERE log_id=?", (log_id,)).fetchone()
            conn.close()
            net_usd = None
            if trade_closed and symbol in positions:
                pass  # position just closed, net_usd comes from write_actual_outcome
            write_training_label_buy(
                log_id,
                net_usd=net_usd,
                hold_hours=min(hours_elapsed, TRACK_WINDOW_HRS),
                trade_closed=trade_closed,
                db_path=db)
            remove_pending_buy(log_id, pending_path=buy_path)
        else:
            updated_buys.append(entry)

    # ── Process pending skips ─────────────────────────────────────────────────
    skips = _load_pending(skip_path)
    for entry in skips:
        log_id     = entry["log_id"]
        symbol     = entry["symbol"]
        skip_price = entry["skip_price"]
        skip_time  = entry["skip_time"]
        hours_elapsed = (now - skip_time) / 3600

        current_price = get_price_fn(symbol)
        if current_price:
            update_minmax_skip(log_id, current_price, skip_price,
                               hours_elapsed, db_path=db)

            # v4.9.3: 2h outcome window — write once when hours_elapsed is 1h50m–2h15m
            if WINDOW_2H_LOW <= hours_elapsed <= WINDOW_2H_HIGH:
                conn2 = _get_conn(db)
                try:
                    row2 = conn2.execute(
                        "SELECT future_price_2h, price_min FROM skip_decisions WHERE log_id=?",
                        (log_id,)).fetchone()
                    if row2 and row2["future_price_2h"] is None:
                        low_2h = row2["price_min"] if row2["price_min"] is not None else current_price
                        write_2h_outcome_skip(
                            log_id,
                            future_price_2h=current_price,
                            future_price_low_2h=low_2h,
                            entry_price=skip_price,
                            db_path=db)
                finally:
                    conn2.close()

        if hours_elapsed >= TRACK_WINDOW_HRS:
            # Fetch final min/max from DB
            conn = sqlite3.connect(db)
            conn.row_factory = sqlite3.Row
            mm = conn.execute(
                "SELECT price_max_pct, price_min_pct FROM skip_decisions WHERE log_id=?",
                (log_id,)).fetchone()
            conn.close()

            if mm:
                verdict = compute_market_verdict(
                    price_max_pct=mm["price_max_pct"],
                    price_min_pct=mm["price_min_pct"],
                    sell_pct=sell_pct_fn(symbol))
                caught = compute_bot_caught_it(
                    symbol=symbol,
                    skip_ts_unix=skip_time,
                    window_hours=TRACK_WINDOW_HRS,
                    db_path=db)
                write_training_label_skip(log_id, verdict, caught, db_path=db)

            remove_pending_skip(log_id, pending_path=skip_path)

    # ── Process pending sells ─────────────────────────────────────────────────
    sells = _load_pending(sell_path)
    for entry in sells:
        log_id     = entry["log_id"]
        symbol     = entry["symbol"]
        sell_price = entry["sell_price"]
        sell_time  = entry["sell_time"]
        s_pct      = entry.get("sell_pct", 3.0)
        hours_elapsed = (now - sell_time) / 3600

        current_price = get_price_fn(symbol)
        if current_price:
            update_minmax_sell(log_id, current_price, sell_price,
                               hours_elapsed, db_path=db)

        if hours_elapsed >= TRACK_WINDOW_HRS:
            write_training_label_sell(log_id, sell_pct=s_pct, db_path=db)
            remove_pending_sell(log_id, pending_sell_path=sell_path)

    # ── Process pending holds ─────────────────────────────────────────────────
    holds = _load_pending(hold_path)
    for entry in holds:
        log_id     = entry["log_id"]
        symbol     = entry["symbol"]
        hold_price = entry["hold_price"]
        hold_time  = entry["hold_time"]
        hours_elapsed = (now - hold_time) / 3600

        current_price = get_price_fn(symbol)
        if current_price:
            update_minmax_hold(log_id, current_price, hold_price,
                               hours_elapsed, db_path=db)

        if hours_elapsed >= TRACK_WINDOW_HRS:
            write_training_label_hold(log_id, db_path=db)
            remove_pending_hold(log_id, pending_hold_path=hold_path)
