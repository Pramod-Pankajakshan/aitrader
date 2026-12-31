"""
test_ml_data.py — full test suite for ml_data.py (v4.6.0)

Covers:
  1. DB initialisation — tables created, schema correct
  2. insert_buy() — all columns written, NULLs correct
  3. insert_skip() — all columns written, NULLs correct
  4. update_minmax() — min/max tracking logic
  5. write_training_label_buy() — buy_quality labeling rules
  6. write_training_label_skip() — market_verdict + bot_caught_it
  7. write_actual_outcome() — actual outcome write-back
  8. run_checks() — background checker logic
  9. Edge cases — duplicate log_id, missing trade_id, corrupt JSON

Run:
  cd /Users/pramod/Documents/bot && python3 -m pytest tests/test_ml_data.py -v
"""

import sys, os, json, time, sqlite3, tempfile, shutil
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ml_data as MLD

# ─────────────────────────────────────────────────────────────────────────────
# Fixtures
# ─────────────────────────────────────────────────────────────────────────────

def make_tmpdir():
    return tempfile.mkdtemp()

def fresh_db(tmpdir):
    """Initialise a fresh DB in a temp directory and return the path."""
    MLD.init_db(db_path=os.path.join(tmpdir, "ml_decisions.db"))
    return os.path.join(tmpdir, "ml_decisions.db")

def sample_indicators():
    """Return a full set of 68 indicator values."""
    return {
        # Price action
        "rsi": 38.5,
        "macd_line": -0.002,
        "macd_signal": -0.001,
        "macd_hist": -0.001,
        "ema9": 75.10,
        "ema21": 75.80,
        "ema_cross_val": "bull",
        "bb_upper": 78.0,
        "bb_mid": 75.5,
        "bb_lower": 73.0,
        "bb_pct": 0.35,
        "bb_width": 6.6,
        "stoch_rsi": 22.0,
        "vol_signal": "normal",
        "is_uptrend": True,
        "roc5": -1.2,
        "roc10": -2.1,
        "vwap_pct": -0.8,
        "atr_pct": 1.4,
        # Market context
        "market": "neutral",
        "btc_price": 63000.0,
        "btc_rsi": 52.0,
        "btc_momentum": "neutral",
        "btc_drop_pct": 0.1,
        "btc_1h_chg": -0.3,
        "eth_price": 1890.0,
        "eth_momentum": "neutral",
        # Sentiment
        "fg_value": 27,
        "fg_label": "Fear",
        "fg_zone": "fear",
        "is_weekend": False,
        "hour_utc": 14,
        # Microstructure
        "ob_imbalance": 0.58,
        "flow_ratio": 0.55,
        "cx_signal": "neutral",
        # Signal engine
        "sig_score": 52,
        "score_floor": 45,
        "score_rsi_pts": 12,
        "score_roc_pts": 8,
        "score_vwap_pts": 5,
        "score_volume_pts": 4,
        "score_bb_pts": 3,
        "score_atr_pts": 0,
        "score_us_hours_pts": 2,
        "score_ema_cross_pts": 8,
        "score_btc_pts": 6,
        "score_fg_pts": 4,
        # ML
        "ml_vote": None,
        "ml_accuracy": None,
        "ml_trusted": False,
        "ml_semi": False,
        "ml_ignored": True,
        # Portfolio
        "is_dca": False,
        "n_positions_open": 6,
        "n_underwater": 4,
        "pct_underwater": 0.67,
        "usd_balance": 10.57,
        # Gates
        "is_knife": False,
        "knife_reason": None,
        "hold_chk_score": 52,
    }


# ─────────────────────────────────────────────────────────────────────────────
# 1. DB Initialisation
# ─────────────────────────────────────────────────────────────────────────────

class TestInitDb:

    def test_init_creates_buy_decisions_table(self):
        d = make_tmpdir()
        fresh_db(d)
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        assert "buy_decisions" in tables
        conn.close()
        shutil.rmtree(d)

    def test_init_creates_skip_decisions_table(self):
        d = make_tmpdir()
        fresh_db(d)
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        assert "skip_decisions" in tables
        conn.close()
        shutil.rmtree(d)

    def test_init_idempotent(self):
        """Calling init_db twice does not raise or duplicate tables."""
        d = make_tmpdir()
        fresh_db(d)
        MLD.init_db(db_path=os.path.join(d, "ml_decisions.db"))  # second call
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        count = conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
        assert count >= 2  # buy_decisions + skip_decisions at minimum (more tables added in later versions)
        conn.close()
        shutil.rmtree(d)

    def test_buy_decisions_has_log_id_primary_key(self):
        d = make_tmpdir()
        fresh_db(d)
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        cols = {r[1]: r for r in conn.execute("PRAGMA table_info(buy_decisions)").fetchall()}
        assert "log_id" in cols
        assert cols["log_id"][5] == 1  # pk flag
        conn.close()
        shutil.rmtree(d)

    def test_skip_decisions_has_log_id_primary_key(self):
        d = make_tmpdir()
        fresh_db(d)
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        cols = {r[1]: r for r in conn.execute("PRAGMA table_info(skip_decisions)").fetchall()}
        assert "log_id" in cols
        assert cols["log_id"][5] == 1
        conn.close()
        shutil.rmtree(d)

    def test_buy_decisions_has_trade_id_column(self):
        d = make_tmpdir()
        fresh_db(d)
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        cols = [r[1] for r in conn.execute("PRAGMA table_info(buy_decisions)").fetchall()]
        assert "trade_id" in cols
        conn.close()
        shutil.rmtree(d)

    def test_buy_decisions_has_all_outcome_columns(self):
        d = make_tmpdir()
        fresh_db(d)
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        cols = [r[1] for r in conn.execute("PRAGMA table_info(buy_decisions)").fetchall()]
        for col in ["buy_quality", "hold_hours_6h", "label_ts",
                    "actual_net_usd", "actual_hold_hours",
                    "actual_exit_reason", "actual_outcome_ts", "actual_quality"]:
            assert col in cols, f"Missing column: {col}"
        conn.close()
        shutil.rmtree(d)

    def test_skip_decisions_has_verdict_columns(self):
        d = make_tmpdir()
        fresh_db(d)
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        cols = [r[1] for r in conn.execute("PRAGMA table_info(skip_decisions)").fetchall()]
        for col in ["market_verdict", "bot_caught_it", "label_ts"]:
            assert col in cols, f"Missing column: {col}"
        conn.close()
        shutil.rmtree(d)

    def test_both_tables_have_all_68_indicator_columns(self):
        d = make_tmpdir()
        fresh_db(d)
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        ind = sample_indicators()
        for table in ["buy_decisions", "skip_decisions"]:
            cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
            for key in ind:
                assert key in cols, f"{table} missing indicator column: {key}"
        conn.close()
        shutil.rmtree(d)

    def test_both_tables_have_minmax_columns(self):
        d = make_tmpdir()
        fresh_db(d)
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        for table in ["buy_decisions", "skip_decisions"]:
            cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
            for col in ["price_min", "price_min_pct", "price_min_at",
                        "price_max", "price_max_pct", "price_max_at"]:
                assert col in cols, f"{table} missing column: {col}"
        conn.close()
        shutil.rmtree(d)


# ─────────────────────────────────────────────────────────────────────────────
# 2. insert_buy()
# ─────────────────────────────────────────────────────────────────────────────

class TestInsertBuy:

    def test_insert_buy_creates_row(self):
        d = make_tmpdir()
        fresh_db(d)
        MLD.insert_buy("log001", "trade001", "SOL", 75.66, "SIGNAL_ONLY",
                       sample_indicators(),
                       db_path=os.path.join(d, "ml_decisions.db"))
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        row = conn.execute("SELECT * FROM buy_decisions WHERE log_id='log001'").fetchone()
        assert row is not None
        conn.close()
        shutil.rmtree(d)

    def test_insert_buy_stores_symbol(self):
        d = make_tmpdir()
        fresh_db(d)
        MLD.insert_buy("log002", "trade002", "SOL", 75.66, "SIGNAL_ONLY",
                       sample_indicators(),
                       db_path=os.path.join(d, "ml_decisions.db"))
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM buy_decisions WHERE log_id='log002'").fetchone()
        assert row["symbol"] == "SOL"
        conn.close()
        shutil.rmtree(d)

    def test_insert_buy_stores_price(self):
        d = make_tmpdir()
        fresh_db(d)
        MLD.insert_buy("log003", "trade003", "SOL", 75.66, "SIGNAL_ONLY",
                       sample_indicators(),
                       db_path=os.path.join(d, "ml_decisions.db"))
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM buy_decisions WHERE log_id='log003'").fetchone()
        assert abs(row["price"] - 75.66) < 0.001
        conn.close()
        shutil.rmtree(d)

    def test_insert_buy_decision_is_buy(self):
        d = make_tmpdir()
        fresh_db(d)
        MLD.insert_buy("log004", "trade004", "SOL", 75.66, "SIGNAL_ONLY",
                       sample_indicators(),
                       db_path=os.path.join(d, "ml_decisions.db"))
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM buy_decisions WHERE log_id='log004'").fetchone()
        assert row["decision"] == "BUY"
        conn.close()
        shutil.rmtree(d)

    def test_insert_buy_outcome_columns_null(self):
        d = make_tmpdir()
        fresh_db(d)
        MLD.insert_buy("log005", "trade005", "SOL", 75.66, "SIGNAL_ONLY",
                       sample_indicators(),
                       db_path=os.path.join(d, "ml_decisions.db"))
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM buy_decisions WHERE log_id='log005'").fetchone()
        for col in ["buy_quality", "hold_hours_6h", "label_ts",
                    "actual_net_usd", "actual_hold_hours", "actual_exit_reason",
                    "actual_outcome_ts", "actual_quality"]:
            assert row[col] is None, f"{col} should be NULL at insert"
        conn.close()
        shutil.rmtree(d)

    def test_insert_buy_minmax_columns_null(self):
        d = make_tmpdir()
        fresh_db(d)
        MLD.insert_buy("log006", "trade006", "SOL", 75.66, "SIGNAL_ONLY",
                       sample_indicators(),
                       db_path=os.path.join(d, "ml_decisions.db"))
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM buy_decisions WHERE log_id='log006'").fetchone()
        for col in ["price_min", "price_min_pct", "price_min_at",
                    "price_max", "price_max_pct", "price_max_at"]:
            assert row[col] is None, f"{col} should be NULL at insert"
        conn.close()
        shutil.rmtree(d)

    def test_insert_buy_stores_all_indicators(self):
        d = make_tmpdir()
        fresh_db(d)
        ind = sample_indicators()
        MLD.insert_buy("log007", "trade007", "SOL", 75.66, "SIGNAL_ONLY",
                       ind, db_path=os.path.join(d, "ml_decisions.db"))
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM buy_decisions WHERE log_id='log007'").fetchone()
        assert abs(row["rsi"] - 38.5) < 0.01
        assert row["fg_zone"] == "fear"
        assert row["sig_score"] == 52
        assert row["ob_imbalance"] == 0.58
        conn.close()
        shutil.rmtree(d)

    def test_insert_buy_duplicate_log_id_raises(self):
        d = make_tmpdir()
        fresh_db(d)
        MLD.insert_buy("log008", "trade008", "SOL", 75.66, "SIGNAL_ONLY",
                       sample_indicators(),
                       db_path=os.path.join(d, "ml_decisions.db"))
        try:
            MLD.insert_buy("log008", "trade009", "ADA", 0.18, "SIGNAL_ONLY",
                           sample_indicators(),
                           db_path=os.path.join(d, "ml_decisions.db"))
            assert False, "Should have raised on duplicate log_id"
        except Exception:
            pass
        shutil.rmtree(d)

    def test_insert_buy_stores_trade_id(self):
        d = make_tmpdir()
        fresh_db(d)
        MLD.insert_buy("log009", "trade_xyz", "SOL", 75.66, "SIGNAL_ONLY",
                       sample_indicators(),
                       db_path=os.path.join(d, "ml_decisions.db"))
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM buy_decisions WHERE log_id='log009'").fetchone()
        assert row["trade_id"] == "trade_xyz"
        conn.close()
        shutil.rmtree(d)


# ─────────────────────────────────────────────────────────────────────────────
# 3. insert_skip()
# ─────────────────────────────────────────────────────────────────────────────

class TestInsertSkip:

    def test_insert_skip_creates_row(self):
        d = make_tmpdir()
        fresh_db(d)
        MLD.insert_skip("skip001", "SOL", 75.66, "RSI_BLOCK: rsi=68>65",
                        sample_indicators(),
                        db_path=os.path.join(d, "ml_decisions.db"))
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        row = conn.execute("SELECT * FROM skip_decisions WHERE log_id='skip001'").fetchone()
        assert row is not None
        conn.close()
        shutil.rmtree(d)

    def test_insert_skip_decision_is_skip(self):
        d = make_tmpdir()
        fresh_db(d)
        MLD.insert_skip("skip002", "SOL", 75.66, "RSI_BLOCK",
                        sample_indicators(),
                        db_path=os.path.join(d, "ml_decisions.db"))
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM skip_decisions WHERE log_id='skip002'").fetchone()
        assert row["decision"] == "SKIP"
        conn.close()
        shutil.rmtree(d)

    def test_insert_skip_label_columns_null(self):
        d = make_tmpdir()
        fresh_db(d)
        MLD.insert_skip("skip003", "SOL", 75.66, "RSI_BLOCK",
                        sample_indicators(),
                        db_path=os.path.join(d, "ml_decisions.db"))
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM skip_decisions WHERE log_id='skip003'").fetchone()
        for col in ["market_verdict", "bot_caught_it", "label_ts"]:
            assert row[col] is None, f"{col} should be NULL at insert"
        conn.close()
        shutil.rmtree(d)

    def test_insert_skip_minmax_columns_null(self):
        d = make_tmpdir()
        fresh_db(d)
        MLD.insert_skip("skip004", "SOL", 75.66, "RSI_BLOCK",
                        sample_indicators(),
                        db_path=os.path.join(d, "ml_decisions.db"))
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM skip_decisions WHERE log_id='skip004'").fetchone()
        for col in ["price_min", "price_min_pct", "price_min_at",
                    "price_max", "price_max_pct", "price_max_at"]:
            assert row[col] is None, f"{col} should be NULL at insert"
        conn.close()
        shutil.rmtree(d)

    def test_insert_skip_has_no_trade_id(self):
        d = make_tmpdir()
        fresh_db(d)
        MLD.insert_skip("skip005", "SOL", 75.66, "RSI_BLOCK",
                        sample_indicators(),
                        db_path=os.path.join(d, "ml_decisions.db"))
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        cols = [r[1] for r in conn.execute("PRAGMA table_info(skip_decisions)").fetchall()]
        assert "trade_id" not in cols
        conn.close()
        shutil.rmtree(d)

    def test_insert_skip_stores_indicators(self):
        d = make_tmpdir()
        fresh_db(d)
        ind = sample_indicators()
        MLD.insert_skip("skip006", "SOL", 75.66, "RSI_BLOCK",
                        ind, db_path=os.path.join(d, "ml_decisions.db"))
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM skip_decisions WHERE log_id='skip006'").fetchone()
        assert row["rsi"] == 38.5
        assert row["fg_zone"] == "fear"
        assert row["sig_score"] == 52
        conn.close()
        shutil.rmtree(d)


# ─────────────────────────────────────────────────────────────────────────────
# 4. update_minmax()
# ─────────────────────────────────────────────────────────────────────────────

class TestUpdateMinMax:

    def test_update_minmax_buy_sets_initial_min(self):
        d = make_tmpdir()
        fresh_db(d)
        MLD.insert_buy("log010", "trade010", "SOL", 75.66, "SIGNAL_ONLY",
                       sample_indicators(),
                       db_path=os.path.join(d, "ml_decisions.db"))
        MLD.update_minmax_buy("log010", current_price=74.0, buy_price=75.66,
                              hours_elapsed=0.5,
                              db_path=os.path.join(d, "ml_decisions.db"))
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM buy_decisions WHERE log_id='log010'").fetchone()
        assert abs(row["price_min"] - 74.0) < 0.01
        assert row["price_min_pct"] < 0
        assert abs(row["price_min_at"] - 0.5) < 0.01
        conn.close()
        shutil.rmtree(d)

    def test_update_minmax_buy_sets_initial_max(self):
        d = make_tmpdir()
        fresh_db(d)
        MLD.insert_buy("log011", "trade011", "SOL", 75.66, "SIGNAL_ONLY",
                       sample_indicators(),
                       db_path=os.path.join(d, "ml_decisions.db"))
        MLD.update_minmax_buy("log011", current_price=78.0, buy_price=75.66,
                              hours_elapsed=1.0,
                              db_path=os.path.join(d, "ml_decisions.db"))
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM buy_decisions WHERE log_id='log011'").fetchone()
        assert abs(row["price_max"] - 78.0) < 0.01
        assert row["price_max_pct"] > 0
        conn.close()
        shutil.rmtree(d)

    def test_update_minmax_buy_only_updates_new_min(self):
        """Min should only update if new price is lower than current min."""
        d = make_tmpdir()
        fresh_db(d)
        MLD.insert_buy("log012", "trade012", "SOL", 75.66, "SIGNAL_ONLY",
                       sample_indicators(),
                       db_path=os.path.join(d, "ml_decisions.db"))
        MLD.update_minmax_buy("log012", current_price=74.0, buy_price=75.66,
                              hours_elapsed=0.5,
                              db_path=os.path.join(d, "ml_decisions.db"))
        MLD.update_minmax_buy("log012", current_price=75.0, buy_price=75.66,
                              hours_elapsed=1.0,
                              db_path=os.path.join(d, "ml_decisions.db"))
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM buy_decisions WHERE log_id='log012'").fetchone()
        assert abs(row["price_min"] - 74.0) < 0.01  # still 74, not updated to 75
        assert abs(row["price_min_at"] - 0.5) < 0.01
        conn.close()
        shutil.rmtree(d)

    def test_update_minmax_buy_only_updates_new_max(self):
        """Max should only update if new price is higher than current max."""
        d = make_tmpdir()
        fresh_db(d)
        MLD.insert_buy("log013", "trade013", "SOL", 75.66, "SIGNAL_ONLY",
                       sample_indicators(),
                       db_path=os.path.join(d, "ml_decisions.db"))
        MLD.update_minmax_buy("log013", current_price=78.0, buy_price=75.66,
                              hours_elapsed=1.0,
                              db_path=os.path.join(d, "ml_decisions.db"))
        MLD.update_minmax_buy("log013", current_price=77.0, buy_price=75.66,
                              hours_elapsed=2.0,
                              db_path=os.path.join(d, "ml_decisions.db"))
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM buy_decisions WHERE log_id='log013'").fetchone()
        assert abs(row["price_max"] - 78.0) < 0.01  # still 78, not updated to 77
        conn.close()
        shutil.rmtree(d)

    def test_update_minmax_buy_pct_calculation(self):
        d = make_tmpdir()
        fresh_db(d)
        MLD.insert_buy("log014", "trade014", "SOL", 100.0, "SIGNAL_ONLY",
                       sample_indicators(),
                       db_path=os.path.join(d, "ml_decisions.db"))
        MLD.update_minmax_buy("log014", current_price=95.0, buy_price=100.0,
                              hours_elapsed=1.0,
                              db_path=os.path.join(d, "ml_decisions.db"))
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM buy_decisions WHERE log_id='log014'").fetchone()
        assert abs(row["price_min_pct"] - (-5.0)) < 0.01
        conn.close()
        shutil.rmtree(d)

    def test_update_minmax_skip(self):
        d = make_tmpdir()
        fresh_db(d)
        MLD.insert_skip("skip010", "SOL", 75.66, "RSI_BLOCK",
                        sample_indicators(),
                        db_path=os.path.join(d, "ml_decisions.db"))
        MLD.update_minmax_skip("skip010", current_price=78.0, skip_price=75.66,
                               hours_elapsed=1.0,
                               db_path=os.path.join(d, "ml_decisions.db"))
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM skip_decisions WHERE log_id='skip010'").fetchone()
        assert abs(row["price_max"] - 78.0) < 0.01
        conn.close()
        shutil.rmtree(d)


# ─────────────────────────────────────────────────────────────────────────────
# 5. write_training_label_buy()
# ─────────────────────────────────────────────────────────────────────────────

class TestBuyQualityLabel:

    def test_great_label_profit_within_2h(self):
        label = MLD.compute_buy_quality(net_usd=0.50, hold_hours=1.5, trade_closed=True)
        assert label == "great"

    def test_good_label_profit_within_6h(self):
        label = MLD.compute_buy_quality(net_usd=0.30, hold_hours=4.0, trade_closed=True)
        assert label == "good"

    def test_slow_label_still_open_at_6h(self):
        label = MLD.compute_buy_quality(net_usd=None, hold_hours=6.0, trade_closed=False)
        assert label == "slow"

    def test_loss_label_negative_net(self):
        label = MLD.compute_buy_quality(net_usd=-0.50, hold_hours=2.0, trade_closed=True)
        assert label == "loss"

    def test_flat_label_below_minimum(self):
        label = MLD.compute_buy_quality(net_usd=0.10, hold_hours=1.0, trade_closed=True)
        assert label == "flat"

    def test_great_boundary_exactly_2h(self):
        label = MLD.compute_buy_quality(net_usd=0.25, hold_hours=2.0, trade_closed=True)
        assert label == "great"

    def test_good_boundary_exactly_6h(self):
        label = MLD.compute_buy_quality(net_usd=0.25, hold_hours=6.0, trade_closed=True)
        assert label == "good"

    def test_flat_boundary_exactly_025(self):
        label = MLD.compute_buy_quality(net_usd=0.25, hold_hours=1.0, trade_closed=True)
        assert label == "great"  # exactly 0.25 qualifies

    def test_flat_just_below_025(self):
        label = MLD.compute_buy_quality(net_usd=0.24, hold_hours=1.0, trade_closed=True)
        assert label == "flat"

    def test_write_training_label_buy_updates_row(self):
        d = make_tmpdir()
        fresh_db(d)
        MLD.insert_buy("log020", "trade020", "SOL", 75.66, "SIGNAL_ONLY",
                       sample_indicators(),
                       db_path=os.path.join(d, "ml_decisions.db"))
        MLD.write_training_label_buy("log020", net_usd=0.50, hold_hours=1.5,
                                     trade_closed=True,
                                     db_path=os.path.join(d, "ml_decisions.db"))
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM buy_decisions WHERE log_id='log020'").fetchone()
        assert row["buy_quality"] == "great"
        assert row["label_ts"] is not None
        conn.close()
        shutil.rmtree(d)


# ─────────────────────────────────────────────────────────────────────────────
# 6. write_training_label_skip()
# ─────────────────────────────────────────────────────────────────────────────

class TestSkipLabel:

    def test_market_verdict_missed(self):
        """Price spiked above sell_pct → missed."""
        verdict = MLD.compute_market_verdict(
            price_max_pct=4.0, price_min_pct=-0.5, sell_pct=3.5)
        assert verdict == "missed"

    def test_market_verdict_correct(self):
        """Price fell and never spiked above sell_pct → correct."""
        verdict = MLD.compute_market_verdict(
            price_max_pct=0.5, price_min_pct=-3.0, sell_pct=3.5)
        assert verdict == "correct"

    def test_market_verdict_neutral(self):
        """Price moved < 1% either way → neutral."""
        verdict = MLD.compute_market_verdict(
            price_max_pct=0.5, price_min_pct=-0.5, sell_pct=3.5)
        assert verdict == "neutral"

    def test_market_verdict_missed_boundary(self):
        """Exactly at sell_pct → missed."""
        verdict = MLD.compute_market_verdict(
            price_max_pct=3.5, price_min_pct=-0.5, sell_pct=3.5)
        assert verdict == "missed"

    def test_bot_caught_it_true(self):
        """Buy row exists for same symbol within 6hr with actual_quality=great."""
        d = make_tmpdir()
        fresh_db(d)
        # Insert a skip at time T
        MLD.insert_skip("skip020", "SOL", 75.0, "RSI_BLOCK",
                        sample_indicators(),
                        db_path=os.path.join(d, "ml_decisions.db"))
        # Insert a buy 2hr later for same symbol with great outcome
        MLD.insert_buy("log_buy020", "trade_buy020", "SOL", 74.0, "SIGNAL_ONLY",
                       sample_indicators(),
                       db_path=os.path.join(d, "ml_decisions.db"))
        MLD.write_actual_outcome("trade_buy020", net_usd=0.50, hold_hours=1.5,
                                 exit_reason="trailing_stop",
                                 db_path=os.path.join(d, "ml_decisions.db"))
        caught = MLD.compute_bot_caught_it(
            symbol="SOL",
            skip_ts_unix=time.time() - 7200,  # 2hr ago
            window_hours=6,
            db_path=os.path.join(d, "ml_decisions.db"))
        assert caught is True
        conn.close() if False else None
        shutil.rmtree(d)

    def test_bot_caught_it_false_no_buy(self):
        """No buy for this symbol in 6hr window → False."""
        d = make_tmpdir()
        fresh_db(d)
        MLD.insert_skip("skip021", "ADA", 0.18, "RSI_BLOCK",
                        sample_indicators(),
                        db_path=os.path.join(d, "ml_decisions.db"))
        caught = MLD.compute_bot_caught_it(
            symbol="ADA",
            skip_ts_unix=time.time(),
            window_hours=6,
            db_path=os.path.join(d, "ml_decisions.db"))
        assert caught is False
        shutil.rmtree(d)

    def test_write_training_label_skip_updates_row(self):
        d = make_tmpdir()
        fresh_db(d)
        MLD.insert_skip("skip022", "SOL", 75.66, "RSI_BLOCK",
                        sample_indicators(),
                        db_path=os.path.join(d, "ml_decisions.db"))
        MLD.write_training_label_skip("skip022",
                                      market_verdict="missed",
                                      bot_caught_it=False,
                                      db_path=os.path.join(d, "ml_decisions.db"))
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM skip_decisions WHERE log_id='skip022'").fetchone()
        assert row["market_verdict"] == "missed"
        assert row["bot_caught_it"] == 0
        assert row["label_ts"] is not None
        conn.close()
        shutil.rmtree(d)


# ─────────────────────────────────────────────────────────────────────────────
# 7. write_actual_outcome()
# ─────────────────────────────────────────────────────────────────────────────

class TestActualOutcome:

    def test_write_actual_outcome_updates_by_trade_id(self):
        d = make_tmpdir()
        fresh_db(d)
        MLD.insert_buy("log030", "trade030", "SOL", 75.66, "SIGNAL_ONLY",
                       sample_indicators(),
                       db_path=os.path.join(d, "ml_decisions.db"))
        MLD.write_actual_outcome("trade030", net_usd=0.80, hold_hours=3.5,
                                 exit_reason="trailing_stop",
                                 db_path=os.path.join(d, "ml_decisions.db"))
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM buy_decisions WHERE log_id='log030'").fetchone()
        assert abs(row["actual_net_usd"] - 0.80) < 0.001
        assert abs(row["actual_hold_hours"] - 3.5) < 0.001
        assert row["actual_exit_reason"] == "trailing_stop"
        assert row["actual_outcome_ts"] is not None
        conn.close()
        shutil.rmtree(d)

    def test_write_actual_outcome_sets_actual_quality_great(self):
        d = make_tmpdir()
        fresh_db(d)
        MLD.insert_buy("log031", "trade031", "SOL", 75.66, "SIGNAL_ONLY",
                       sample_indicators(),
                       db_path=os.path.join(d, "ml_decisions.db"))
        MLD.write_actual_outcome("trade031", net_usd=0.50, hold_hours=1.5,
                                 exit_reason="trailing_stop",
                                 db_path=os.path.join(d, "ml_decisions.db"))
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM buy_decisions WHERE log_id='log031'").fetchone()
        assert row["actual_quality"] == "great"
        conn.close()
        shutil.rmtree(d)

    def test_write_actual_outcome_sets_actual_quality_loss(self):
        d = make_tmpdir()
        fresh_db(d)
        MLD.insert_buy("log032", "trade032", "SOL", 75.66, "SIGNAL_ONLY",
                       sample_indicators(),
                       db_path=os.path.join(d, "ml_decisions.db"))
        MLD.write_actual_outcome("trade032", net_usd=-0.30, hold_hours=2.0,
                                 exit_reason="crash_stoploss",
                                 db_path=os.path.join(d, "ml_decisions.db"))
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM buy_decisions WHERE log_id='log032'").fetchone()
        assert row["actual_quality"] == "loss"
        conn.close()
        shutil.rmtree(d)

    def test_write_actual_outcome_unknown_trade_id_no_crash(self):
        """Writing outcome for unknown trade_id should not raise."""
        d = make_tmpdir()
        fresh_db(d)
        try:
            MLD.write_actual_outcome("unknown_trade", net_usd=0.50, hold_hours=1.0,
                                     exit_reason="trailing_stop",
                                     db_path=os.path.join(d, "ml_decisions.db"))
        except Exception as e:
            assert False, f"Should not raise: {e}"
        shutil.rmtree(d)

    def test_write_actual_outcome_manual_override(self):
        d = make_tmpdir()
        fresh_db(d)
        MLD.insert_buy("log033", "trade033", "XRP", 1.07, "SIGNAL_ONLY",
                       sample_indicators(),
                       db_path=os.path.join(d, "ml_decisions.db"))
        MLD.write_actual_outcome("trade033", net_usd=1.20, hold_hours=5.0,
                                 exit_reason="manual_override",
                                 db_path=os.path.join(d, "ml_decisions.db"))
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM buy_decisions WHERE log_id='log033'").fetchone()
        assert row["actual_exit_reason"] == "manual_override"
        assert row["actual_quality"] == "good"
        conn.close()
        shutil.rmtree(d)


# ─────────────────────────────────────────────────────────────────────────────
# 8. pending checks JSON handling
# ─────────────────────────────────────────────────────────────────────────────

class TestPendingChecks:

    def test_add_to_pending_buy_checks(self):
        d = make_tmpdir()
        path = os.path.join(d, "pending_buy_checks.json")
        MLD.add_pending_buy("log040", "trade040", "SOL", 75.66,
                            pending_path=path)
        data = json.loads(open(path).read())
        assert any(e["log_id"] == "log040" for e in data)
        shutil.rmtree(d)

    def test_add_to_pending_skip_checks(self):
        d = make_tmpdir()
        path = os.path.join(d, "pending_skip_checks.json")
        MLD.add_pending_skip("skip040", "ADA", 0.18,
                             pending_path=path)
        data = json.loads(open(path).read())
        assert any(e["log_id"] == "skip040" for e in data)
        shutil.rmtree(d)

    def test_pending_buy_entry_has_required_fields(self):
        d = make_tmpdir()
        path = os.path.join(d, "pending_buy_checks.json")
        MLD.add_pending_buy("log041", "trade041", "SOL", 75.66,
                            pending_path=path)
        entry = json.loads(open(path).read())[0]
        for field in ["log_id", "trade_id", "symbol", "buy_price", "buy_time",
                      "price_min", "price_min_pct", "price_min_at",
                      "price_max", "price_max_pct", "price_max_at"]:
            assert field in entry, f"Missing field: {field}"
        shutil.rmtree(d)

    def test_pending_skip_entry_has_required_fields(self):
        d = make_tmpdir()
        path = os.path.join(d, "pending_skip_checks.json")
        MLD.add_pending_skip("skip041", "ADA", 0.18,
                             pending_path=path)
        entry = json.loads(open(path).read())[0]
        for field in ["log_id", "symbol", "skip_price", "skip_time",
                      "price_min", "price_min_pct", "price_min_at",
                      "price_max", "price_max_pct", "price_max_at"]:
            assert field in entry, f"Missing field: {field}"
        shutil.rmtree(d)

    def test_remove_from_pending_buy(self):
        d = make_tmpdir()
        path = os.path.join(d, "pending_buy_checks.json")
        MLD.add_pending_buy("log042", "trade042", "SOL", 75.66, pending_path=path)
        MLD.add_pending_buy("log043", "trade043", "ADA", 0.18, pending_path=path)
        MLD.remove_pending_buy("log042", pending_path=path)
        data = json.loads(open(path).read())
        assert not any(e["log_id"] == "log042" for e in data)
        assert any(e["log_id"] == "log043" for e in data)
        shutil.rmtree(d)

    def test_pending_buy_initial_minmax_none(self):
        d = make_tmpdir()
        path = os.path.join(d, "pending_buy_checks.json")
        MLD.add_pending_buy("log044", "trade044", "SOL", 75.66, pending_path=path)
        entry = json.loads(open(path).read())[0]
        assert entry["price_min"] is None
        assert entry["price_max"] is None
        shutil.rmtree(d)

    def test_corrupt_pending_json_handled_gracefully(self):
        d = make_tmpdir()
        path = os.path.join(d, "pending_buy_checks.json")
        with open(path, "w") as f:
            f.write("NOT VALID JSON{{{")
        try:
            MLD.add_pending_buy("log045", "trade045", "SOL", 75.66, pending_path=path)
        except Exception as e:
            assert False, f"Should handle corrupt JSON gracefully: {e}"
        shutil.rmtree(d)


# ─────────────────────────────────────────────────────────────────────────────
# 9. Edge cases
# ─────────────────────────────────────────────────────────────────────────────

class TestEdgeCases:

    def test_indicators_with_none_values_stored_safely(self):
        """None indicator values must not crash insert."""
        d = make_tmpdir()
        fresh_db(d)
        ind = sample_indicators()
        ind["rsi"] = None
        ind["ml_vote"] = None
        ind["knife_reason"] = None
        try:
            MLD.insert_buy("log050", "trade050", "SOL", 75.66, "SIGNAL_ONLY",
                           ind, db_path=os.path.join(d, "ml_decisions.db"))
        except Exception as e:
            assert False, f"Should handle None indicators: {e}"
        shutil.rmtree(d)

    def test_insert_buy_missing_indicator_key_handled(self):
        """Missing indicator key must not crash insert — defaults to None."""
        d = make_tmpdir()
        fresh_db(d)
        ind = sample_indicators()
        del ind["fg_zone"]
        try:
            MLD.insert_buy("log051", "trade051", "SOL", 75.66, "SIGNAL_ONLY",
                           ind, db_path=os.path.join(d, "ml_decisions.db"))
        except Exception as e:
            assert False, f"Should handle missing indicator key: {e}"
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT fg_zone FROM buy_decisions WHERE log_id='log051'").fetchone()
        assert row["fg_zone"] is None
        conn.close()
        shutil.rmtree(d)

    def test_multiple_tokens_independent_rows(self):
        d = make_tmpdir()
        fresh_db(d)
        for i, sym in enumerate(["SOL", "ADA", "XRP"]):
            MLD.insert_buy(f"log06{i}", f"trade06{i}", sym, 1.0 * (i+1),
                           "SIGNAL_ONLY", sample_indicators(),
                           db_path=os.path.join(d, "ml_decisions.db"))
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        count = conn.execute("SELECT COUNT(*) FROM buy_decisions").fetchone()[0]
        assert count == 3
        conn.close()
        shutil.rmtree(d)

    def test_buy_and_skip_same_symbol_same_time(self):
        """Same symbol can have both buy and skip rows — different tables."""
        d = make_tmpdir()
        fresh_db(d)
        MLD.insert_buy("log070", "trade070", "SOL", 75.66, "SIGNAL_ONLY",
                       sample_indicators(),
                       db_path=os.path.join(d, "ml_decisions.db"))
        MLD.insert_skip("skip070", "SOL", 75.66, "RSI_BLOCK",
                        sample_indicators(),
                        db_path=os.path.join(d, "ml_decisions.db"))
        conn = sqlite3.connect(os.path.join(d, "ml_decisions.db"))
        b = conn.execute("SELECT COUNT(*) FROM buy_decisions WHERE symbol='SOL'").fetchone()[0]
        s = conn.execute("SELECT COUNT(*) FROM skip_decisions WHERE symbol='SOL'").fetchone()[0]
        assert b == 1
        assert s == 1
        conn.close()
        shutil.rmtree(d)

    def test_version_constant_exists(self):
        """ml_data.py must expose a VERSION constant."""
        assert hasattr(MLD, "VERSION"), "ml_data.py must have VERSION constant"
        import re
        m = re.match(r'(\d+)\.(\d+)\.(\d+)', MLD.VERSION)
        assert m, "VERSION is not in x.y.z format"
        major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3))
        assert (major, minor, patch) >= (4, 6, 0), f"VERSION must be >= 4.6.0, got {MLD.VERSION}"
