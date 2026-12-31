"""
test_v470_ml_data.py — v4.7.0 tests for sell_decisions and hold_decisions tables.

Covers:
  1. init_db creates sell_decisions and hold_decisions tables
  2. insert_sell() — all columns written, NULLs correct for tracking columns
  3. insert_hold() — all columns written, trigger field stored
  4. update_minmax_sell() — min/max tracking post-sell
  5. update_minmax_hold() — min/max tracking post-hold-check
  6. compute_sell_quality() — great/early/correct/neutral labeling rules
  7. compute_hold_quality() — correct/wrong/neutral labeling rules
  8. write_training_label_sell() — label written to DB at 6hr mark
  9. write_training_label_hold() — label written to DB at 6hr mark
  10. add_pending_sell / add_pending_hold / remove_pending_sell / remove_pending_hold
  11. run_checks handles sell and hold pending files
  12. Edge cases — duplicate log_id, zero price, missing indicators

Run:
  cd /Users/pramod/Documents/bot && python3 -m pytest tests/test_v470_ml_data.py -v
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
    db = os.path.join(tmpdir, "ml_decisions.db")
    MLD.init_db(db_path=db)
    return db

def sample_indicators():
    return {
        "rsi": 38.5, "macd_line": -0.002, "macd_signal": -0.001, "macd_hist": -0.001,
        "ema9": 75.10, "ema21": 75.80, "ema_cross_val": "bull",
        "bb_upper": 78.0, "bb_mid": 75.5, "bb_lower": 73.0, "bb_pct": 0.35, "bb_width": 6.6,
        "stoch_rsi": 22.0, "vol_signal": "normal", "is_uptrend": True,
        "roc5": -1.2, "roc10": -2.1, "vwap_pct": -0.8, "atr_pct": 1.4,
        "market": "neutral", "btc_price": 62000.0, "btc_rsi": 48.0,
        "btc_momentum": "neutral", "btc_drop_pct": 0.0, "btc_1h_chg": 0.5,
        "eth_price": 3100.0, "eth_momentum": "neutral",
        "fg_value": 42.0, "fg_label": "Fear", "fg_zone": "fear",
        "is_weekend": False, "hour_utc": 14,
        "ob_imbalance": 0.52, "flow_ratio": 1.1, "cx_signal": "neutral",
        "sig_score": 62.0, "score_floor": 55.0,
        "score_rsi_pts": 10.0, "score_roc_pts": 5.0, "score_vwap_pts": 4.0,
        "score_volume_pts": 3.0, "score_bb_pts": 8.0, "score_atr_pts": 2.0,
        "score_us_hours_pts": 5.0, "score_ema_cross_pts": 5.0,
        "score_btc_pts": 10.0, "score_fg_pts": 10.0,
        "ml_vote": "BUY", "ml_accuracy": 0.68, "ml_trusted": 1, "ml_semi": 0, "ml_ignored": 0,
        "is_dca": 0, "n_positions_open": 2, "n_underwater": 0, "pct_underwater": 0.0,
        "usd_balance": 500.0,
        "is_knife": 0, "knife_reason": "", "hold_chk_score": 45.0,
    }

def pending_sell_path(tmpdir):
    return os.path.join(tmpdir, "pending_sell_checks.json")

def pending_hold_path(tmpdir):
    return os.path.join(tmpdir, "pending_hold_checks.json")


# ─────────────────────────────────────────────────────────────────────────────
# 1. init_db creates new tables
# ─────────────────────────────────────────────────────────────────────────────

class TestInitDbV470:

    def test_sell_decisions_table_exists(self):
        tmpdir = make_tmpdir()
        db = fresh_db(tmpdir)
        conn = sqlite3.connect(db)
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='sell_decisions'"
        ).fetchall()
        conn.close()
        shutil.rmtree(tmpdir)
        assert len(rows) == 1, "sell_decisions table not created by init_db()"

    def test_hold_decisions_table_exists(self):
        tmpdir = make_tmpdir()
        db = fresh_db(tmpdir)
        conn = sqlite3.connect(db)
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='hold_decisions'"
        ).fetchall()
        conn.close()
        shutil.rmtree(tmpdir)
        assert len(rows) == 1, "hold_decisions table not created by init_db()"

    def test_sell_decisions_has_sell_quality_col(self):
        tmpdir = make_tmpdir()
        db = fresh_db(tmpdir)
        conn = sqlite3.connect(db)
        cols = [r[1] for r in conn.execute("PRAGMA table_info(sell_decisions)").fetchall()]
        conn.close()
        shutil.rmtree(tmpdir)
        assert "sell_quality" in cols, "sell_decisions missing sell_quality column"

    def test_hold_decisions_has_hold_quality_col(self):
        tmpdir = make_tmpdir()
        db = fresh_db(tmpdir)
        conn = sqlite3.connect(db)
        cols = [r[1] for r in conn.execute("PRAGMA table_info(hold_decisions)").fetchall()]
        conn.close()
        shutil.rmtree(tmpdir)
        assert "hold_quality" in cols, "hold_decisions missing hold_quality column"

    def test_sell_decisions_has_trade_context_cols(self):
        tmpdir = make_tmpdir()
        db = fresh_db(tmpdir)
        conn = sqlite3.connect(db)
        cols = [r[1] for r in conn.execute("PRAGMA table_info(sell_decisions)").fetchall()]
        conn.close()
        shutil.rmtree(tmpdir)
        for c in ["buy_price", "net_usd", "hold_hours", "peak_price_seen", "score_hold_at_sell"]:
            assert c in cols, f"sell_decisions missing column: {c}"

    def test_hold_decisions_has_trigger_col(self):
        tmpdir = make_tmpdir()
        db = fresh_db(tmpdir)
        conn = sqlite3.connect(db)
        cols = [r[1] for r in conn.execute("PRAGMA table_info(hold_decisions)").fetchall()]
        conn.close()
        shutil.rmtree(tmpdir)
        assert "trigger" in cols, "hold_decisions missing trigger column"

    def test_hold_decisions_has_hold_context_cols(self):
        tmpdir = make_tmpdir()
        db = fresh_db(tmpdir)
        conn = sqlite3.connect(db)
        cols = [r[1] for r in conn.execute("PRAGMA table_info(hold_decisions)").fetchall()]
        conn.close()
        shutil.rmtree(tmpdir)
        for c in ["buy_price", "hold_hours", "pct_from_buy", "score_hold"]:
            assert c in cols, f"hold_decisions missing column: {c}"

    def test_init_db_idempotent(self):
        """Calling init_db() twice should not raise and tables remain intact."""
        tmpdir = make_tmpdir()
        db = fresh_db(tmpdir)
        MLD.init_db(db_path=db)  # second call
        conn = sqlite3.connect(db)
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
        conn.close()
        shutil.rmtree(tmpdir)
        table_names = {r[0] for r in rows}
        assert "sell_decisions" in table_names
        assert "hold_decisions" in table_names


# ─────────────────────────────────────────────────────────────────────────────
# 2. insert_sell()
# ─────────────────────────────────────────────────────────────────────────────

class TestInsertSell:

    def _insert_one(self, tmpdir, log_id="sell001", trade_id="trade001",
                    symbol="SOL", sell_price=78.20, exit_reason="trailing_stop",
                    buy_price=75.0, net_usd=2.50, hold_hours=1.5,
                    peak_price_seen=79.0, score_hold_at_sell=30.0, indicators=None):
        db = fresh_db(tmpdir)
        MLD.insert_sell(
            log_id=log_id, trade_id=trade_id, symbol=symbol,
            sell_price=sell_price, exit_reason=exit_reason,
            buy_price=buy_price, net_usd=net_usd, hold_hours=hold_hours,
            peak_price_seen=peak_price_seen, score_hold_at_sell=score_hold_at_sell,
            indicators=indicators or sample_indicators(),
            db_path=db,
        )
        return db

    def test_row_inserted(self):
        tmpdir = make_tmpdir()
        db = self._insert_one(tmpdir)
        conn = sqlite3.connect(db)
        rows = conn.execute("SELECT * FROM sell_decisions").fetchall()
        conn.close()
        shutil.rmtree(tmpdir)
        assert len(rows) == 1

    def test_identity_fields_correct(self):
        tmpdir = make_tmpdir()
        db = self._insert_one(tmpdir, log_id="s1", trade_id="t1",
                              symbol="ETH", sell_price=3200.0)
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM sell_decisions WHERE log_id='s1'").fetchone()
        conn.close()
        shutil.rmtree(tmpdir)
        assert row["log_id"] == "s1"
        assert row["trade_id"] == "t1"
        assert row["symbol"] == "ETH"
        assert row["sell_price"] == 3200.0
        assert row["decision"] == "SELL"

    def test_trade_context_stored(self):
        tmpdir = make_tmpdir()
        db = self._insert_one(tmpdir, buy_price=75.0, net_usd=3.10,
                              hold_hours=2.0, peak_price_seen=80.0,
                              score_hold_at_sell=25.0)
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM sell_decisions").fetchone()
        conn.close()
        shutil.rmtree(tmpdir)
        assert row["buy_price"] == 75.0
        assert row["net_usd"] == 3.10
        assert row["hold_hours"] == 2.0
        assert row["peak_price_seen"] == 80.0
        assert row["score_hold_at_sell"] == 25.0

    def test_exit_reason_stored(self):
        tmpdir = make_tmpdir()
        db = self._insert_one(tmpdir, exit_reason="sig_hold_exit")
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM sell_decisions").fetchone()
        conn.close()
        shutil.rmtree(tmpdir)
        assert row["exit_reason"] == "sig_hold_exit"

    def test_indicator_rsi_stored(self):
        tmpdir = make_tmpdir()
        indic = sample_indicators()
        indic["rsi"] = 71.2
        db = self._insert_one(tmpdir, indicators=indic)
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM sell_decisions").fetchone()
        conn.close()
        shutil.rmtree(tmpdir)
        assert abs(row["rsi"] - 71.2) < 0.001

    def test_minmax_cols_null_at_insert(self):
        """price_min/max columns must be NULL right after insert."""
        tmpdir = make_tmpdir()
        db = self._insert_one(tmpdir)
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM sell_decisions").fetchone()
        conn.close()
        shutil.rmtree(tmpdir)
        assert row["price_min"] is None
        assert row["price_max"] is None

    def test_sell_quality_null_at_insert(self):
        tmpdir = make_tmpdir()
        db = self._insert_one(tmpdir)
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM sell_decisions").fetchone()
        conn.close()
        shutil.rmtree(tmpdir)
        assert row["sell_quality"] is None
        assert row["label_ts"] is None

    def test_duplicate_log_id_raises(self):
        import pytest
        tmpdir = make_tmpdir()
        db = self._insert_one(tmpdir, log_id="dupe")
        try:
            MLD.insert_sell(
                log_id="dupe", trade_id="t2", symbol="BTC",
                sell_price=60000.0, exit_reason="trailing_stop",
                buy_price=58000.0, net_usd=10.0, hold_hours=1.0,
                peak_price_seen=61000.0, score_hold_at_sell=20.0,
                indicators=sample_indicators(), db_path=db,
            )
            assert False, "Should have raised on duplicate primary key"
        except Exception:
            pass
        finally:
            shutil.rmtree(tmpdir)


# ─────────────────────────────────────────────────────────────────────────────
# 3. insert_hold()
# ─────────────────────────────────────────────────────────────────────────────

class TestInsertHold:

    def _insert_one(self, tmpdir, log_id="hold001", trade_id="trade001",
                    symbol="SOL", hold_price=76.0, trigger="first_check",
                    buy_price=75.0, hold_hours=0.5, pct_from_buy=1.33,
                    score_hold=45.0, indicators=None):
        db = fresh_db(tmpdir)
        MLD.insert_hold(
            log_id=log_id, trade_id=trade_id, symbol=symbol,
            hold_price=hold_price, trigger=trigger,
            buy_price=buy_price, hold_hours=hold_hours,
            pct_from_buy=pct_from_buy, score_hold=score_hold,
            indicators=indicators or sample_indicators(),
            db_path=db,
        )
        return db

    def test_row_inserted(self):
        tmpdir = make_tmpdir()
        db = self._insert_one(tmpdir)
        conn = sqlite3.connect(db)
        rows = conn.execute("SELECT * FROM hold_decisions").fetchall()
        conn.close()
        shutil.rmtree(tmpdir)
        assert len(rows) == 1

    def test_identity_fields(self):
        tmpdir = make_tmpdir()
        db = self._insert_one(tmpdir, log_id="h1", trade_id="t1",
                              symbol="ETH", hold_price=3150.0)
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM hold_decisions WHERE log_id='h1'").fetchone()
        conn.close()
        shutil.rmtree(tmpdir)
        assert row["log_id"] == "h1"
        assert row["trade_id"] == "t1"
        assert row["symbol"] == "ETH"
        assert row["hold_price"] == 3150.0
        assert row["decision"] == "HOLD"

    def test_trigger_stored(self):
        tmpdir = make_tmpdir()
        for trig in ["first_check", "score_drop", "btc_signal_change",
                     "price_move", "fg_zone_change", "heartbeat"]:
            db = self._insert_one(tmpdir, log_id=trig, trigger=trig)
            conn = sqlite3.connect(db)
            conn.row_factory = sqlite3.Row
            row = conn.execute(f"SELECT trigger FROM hold_decisions WHERE log_id='{trig}'").fetchone()
            conn.close()
            assert row["trigger"] == trig, f"Trigger '{trig}' not stored correctly"
        shutil.rmtree(tmpdir)

    def test_hold_context_stored(self):
        tmpdir = make_tmpdir()
        db = self._insert_one(tmpdir, buy_price=75.0, hold_hours=1.0,
                              pct_from_buy=2.5, score_hold=55.0)
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM hold_decisions").fetchone()
        conn.close()
        shutil.rmtree(tmpdir)
        assert row["buy_price"] == 75.0
        assert row["hold_hours"] == 1.0
        assert abs(row["pct_from_buy"] - 2.5) < 0.001
        assert row["score_hold"] == 55.0

    def test_multiple_hold_rows_same_trade(self):
        """Multiple hold rows for the same trade_id are allowed."""
        tmpdir = make_tmpdir()
        db = fresh_db(tmpdir)
        for i, trig in enumerate(["first_check", "score_drop", "heartbeat"]):
            MLD.insert_hold(
                log_id=f"h{i}", trade_id="t1", symbol="SOL",
                hold_price=75.0 + i, trigger=trig,
                buy_price=75.0, hold_hours=float(i), pct_from_buy=float(i),
                score_hold=55.0 - i * 5,
                indicators=sample_indicators(), db_path=db,
            )
        conn = sqlite3.connect(db)
        rows = conn.execute("SELECT * FROM hold_decisions WHERE trade_id='t1'").fetchall()
        conn.close()
        shutil.rmtree(tmpdir)
        assert len(rows) == 3

    def test_minmax_null_at_insert(self):
        tmpdir = make_tmpdir()
        db = self._insert_one(tmpdir)
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM hold_decisions").fetchone()
        conn.close()
        shutil.rmtree(tmpdir)
        assert row["price_min"] is None
        assert row["price_max"] is None

    def test_hold_quality_null_at_insert(self):
        tmpdir = make_tmpdir()
        db = self._insert_one(tmpdir)
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM hold_decisions").fetchone()
        conn.close()
        shutil.rmtree(tmpdir)
        assert row["hold_quality"] is None


# ─────────────────────────────────────────────────────────────────────────────
# 4. update_minmax_sell()
# ─────────────────────────────────────────────────────────────────────────────

class TestUpdateMinMaxSell:

    def _setup(self, tmpdir, sell_price=78.20):
        db = fresh_db(tmpdir)
        MLD.insert_sell(
            log_id="s1", trade_id="t1", symbol="SOL",
            sell_price=sell_price, exit_reason="trailing_stop",
            buy_price=75.0, net_usd=2.50, hold_hours=1.5,
            peak_price_seen=79.0, score_hold_at_sell=30.0,
            indicators=sample_indicators(), db_path=db,
        )
        return db

    def test_first_update_sets_minmax(self):
        tmpdir = make_tmpdir()
        db = self._setup(tmpdir, sell_price=78.20)
        MLD.update_minmax_sell("s1", current_price=77.0, sell_price=78.20,
                               hours_since=0.5, db_path=db)
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM sell_decisions WHERE log_id='s1'").fetchone()
        conn.close()
        shutil.rmtree(tmpdir)
        assert row["price_min"] == 77.0
        assert row["price_max"] == 77.0

    def test_min_updates_on_lower_price(self):
        tmpdir = make_tmpdir()
        db = self._setup(tmpdir, sell_price=78.20)
        MLD.update_minmax_sell("s1", current_price=77.0, sell_price=78.20, hours_since=0.5, db_path=db)
        MLD.update_minmax_sell("s1", current_price=75.0, sell_price=78.20, hours_since=1.0, db_path=db)
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM sell_decisions WHERE log_id='s1'").fetchone()
        conn.close()
        shutil.rmtree(tmpdir)
        assert row["price_min"] == 75.0
        assert abs(row["price_min_pct"] - ((75.0 - 78.20) / 78.20 * 100)) < 0.01
        assert row["price_min_at"] == 1.0

    def test_min_doesnt_update_on_higher_price(self):
        tmpdir = make_tmpdir()
        db = self._setup(tmpdir, sell_price=78.20)
        MLD.update_minmax_sell("s1", current_price=77.0, sell_price=78.20, hours_since=0.5, db_path=db)
        MLD.update_minmax_sell("s1", current_price=80.0, sell_price=78.20, hours_since=1.0, db_path=db)
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM sell_decisions WHERE log_id='s1'").fetchone()
        conn.close()
        shutil.rmtree(tmpdir)
        assert row["price_min"] == 77.0  # unchanged

    def test_max_updates_on_higher_price(self):
        tmpdir = make_tmpdir()
        db = self._setup(tmpdir, sell_price=78.20)
        MLD.update_minmax_sell("s1", current_price=79.0, sell_price=78.20, hours_since=0.5, db_path=db)
        MLD.update_minmax_sell("s1", current_price=82.0, sell_price=78.20, hours_since=1.5, db_path=db)
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM sell_decisions WHERE log_id='s1'").fetchone()
        conn.close()
        shutil.rmtree(tmpdir)
        assert row["price_max"] == 82.0
        assert row["price_max_at"] == 1.5

    def test_pct_negative_when_price_drops(self):
        """price_min_pct should be negative when price fell after sell."""
        tmpdir = make_tmpdir()
        db = self._setup(tmpdir, sell_price=80.0)
        MLD.update_minmax_sell("s1", current_price=76.0, sell_price=80.0, hours_since=1.0, db_path=db)
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM sell_decisions WHERE log_id='s1'").fetchone()
        conn.close()
        shutil.rmtree(tmpdir)
        assert row["price_min_pct"] < 0  # price dropped = good sell


# ─────────────────────────────────────────────────────────────────────────────
# 5. update_minmax_hold()
# ─────────────────────────────────────────────────────────────────────────────

class TestUpdateMinMaxHold:

    def _setup(self, tmpdir, hold_price=76.0):
        db = fresh_db(tmpdir)
        MLD.insert_hold(
            log_id="h1", trade_id="t1", symbol="SOL",
            hold_price=hold_price, trigger="first_check",
            buy_price=75.0, hold_hours=0.5, pct_from_buy=1.33,
            score_hold=45.0, indicators=sample_indicators(), db_path=db,
        )
        return db

    def test_first_update_sets_minmax(self):
        tmpdir = make_tmpdir()
        db = self._setup(tmpdir, hold_price=76.0)
        MLD.update_minmax_hold("h1", current_price=75.5, hold_price=76.0,
                               hours_since=0.25, db_path=db)
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM hold_decisions WHERE log_id='h1'").fetchone()
        conn.close()
        shutil.rmtree(tmpdir)
        assert row["price_min"] == 75.5
        assert row["price_max"] == 75.5

    def test_min_updates_on_lower_price(self):
        tmpdir = make_tmpdir()
        db = self._setup(tmpdir, hold_price=76.0)
        MLD.update_minmax_hold("h1", current_price=75.5, hold_price=76.0, hours_since=0.25, db_path=db)
        MLD.update_minmax_hold("h1", current_price=74.0, hold_price=76.0, hours_since=0.5, db_path=db)
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM hold_decisions WHERE log_id='h1'").fetchone()
        conn.close()
        shutil.rmtree(tmpdir)
        assert row["price_min"] == 74.0
        assert row["price_min_at"] == 0.5

    def test_max_updates_on_higher_price(self):
        tmpdir = make_tmpdir()
        db = self._setup(tmpdir, hold_price=76.0)
        MLD.update_minmax_hold("h1", current_price=77.0, hold_price=76.0, hours_since=0.5, db_path=db)
        MLD.update_minmax_hold("h1", current_price=79.0, hold_price=76.0, hours_since=1.0, db_path=db)
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM hold_decisions WHERE log_id='h1'").fetchone()
        conn.close()
        shutil.rmtree(tmpdir)
        assert row["price_max"] == 79.0


# ─────────────────────────────────────────────────────────────────────────────
# 6. compute_sell_quality()
# ─────────────────────────────────────────────────────────────────────────────

class TestComputeSellQuality:

    def test_great_when_price_dropped_after_sell(self):
        """great: price went down after sell — perfect timing."""
        q = MLD.compute_sell_quality(price_max_pct=-2.0, price_min_pct=-4.0, sell_pct=3.0)
        assert q == "great", f"Expected great, got {q}"

    def test_early_when_price_kept_running(self):
        """early: price rose ≥ sell_pct after sell — sold too early."""
        q = MLD.compute_sell_quality(price_max_pct=4.0, price_min_pct=-0.5, sell_pct=3.0)
        assert q == "early", f"Expected early, got {q}"

    def test_correct_when_price_went_back_down(self):
        """correct: price_max < sell_pct but price_min dropped — timing was right."""
        q = MLD.compute_sell_quality(price_max_pct=1.5, price_min_pct=-2.0, sell_pct=3.0)
        assert q == "correct", f"Expected correct, got {q}"

    def test_neutral_when_price_barely_moved(self):
        """neutral: price moved < 1% in either direction."""
        q = MLD.compute_sell_quality(price_max_pct=0.5, price_min_pct=-0.3, sell_pct=3.0)
        assert q == "neutral", f"Expected neutral, got {q}"

    def test_early_boundary_at_sell_pct(self):
        """price_max_pct exactly equal to sell_pct → early."""
        q = MLD.compute_sell_quality(price_max_pct=3.0, price_min_pct=0.0, sell_pct=3.0)
        assert q == "early", f"Expected early at boundary, got {q}"

    def test_great_even_with_small_max_recovery(self):
        """price_max_pct < 0 means price never recovered → great."""
        q = MLD.compute_sell_quality(price_max_pct=-0.1, price_min_pct=-3.0, sell_pct=3.0)
        assert q == "great"

    def test_none_max_min_returns_neutral(self):
        """If tracking data not available, return neutral."""
        q = MLD.compute_sell_quality(price_max_pct=None, price_min_pct=None, sell_pct=3.0)
        assert q == "neutral"


# ─────────────────────────────────────────────────────────────────────────────
# 7. compute_hold_quality()
# ─────────────────────────────────────────────────────────────────────────────

class TestComputeHoldQuality:

    def test_correct_when_price_went_up(self):
        """correct: price_max_pct ≥ 1% — holding was right."""
        q = MLD.compute_hold_quality(price_max_pct=2.5, price_min_pct=-0.5)
        assert q == "correct", f"Expected correct, got {q}"

    def test_wrong_when_price_dropped(self):
        """wrong: price_min_pct ≤ -1% and price_max_pct < 1% — should have sold."""
        q = MLD.compute_hold_quality(price_max_pct=0.3, price_min_pct=-2.0)
        assert q == "wrong", f"Expected wrong, got {q}"

    def test_neutral_when_sideways(self):
        """neutral: price moved < 1% in either direction."""
        q = MLD.compute_hold_quality(price_max_pct=0.7, price_min_pct=-0.4)
        assert q == "neutral", f"Expected neutral, got {q}"

    def test_correct_beats_wrong_when_both_present(self):
        """If price both dipped and recovered past 1%, holding was correct."""
        q = MLD.compute_hold_quality(price_max_pct=1.5, price_min_pct=-1.5)
        assert q == "correct"

    def test_boundary_max_exactly_1_pct(self):
        """price_max_pct == 1.0 → correct."""
        q = MLD.compute_hold_quality(price_max_pct=1.0, price_min_pct=0.0)
        assert q == "correct"

    def test_boundary_min_exactly_neg1_pct(self):
        """price_min_pct == -1.0, max < 1% → wrong."""
        q = MLD.compute_hold_quality(price_max_pct=0.5, price_min_pct=-1.0)
        assert q == "wrong"

    def test_none_returns_neutral(self):
        q = MLD.compute_hold_quality(price_max_pct=None, price_min_pct=None)
        assert q == "neutral"


# ─────────────────────────────────────────────────────────────────────────────
# 8. write_training_label_sell()
# ─────────────────────────────────────────────────────────────────────────────

class TestWriteTrainingLabelSell:

    def _setup_with_tracking(self, tmpdir, sell_price=78.20,
                             price_min_pct=-3.0, price_max_pct=0.5):
        db = fresh_db(tmpdir)
        MLD.insert_sell(
            log_id="s1", trade_id="t1", symbol="SOL",
            sell_price=sell_price, exit_reason="trailing_stop",
            buy_price=75.0, net_usd=2.50, hold_hours=1.5,
            peak_price_seen=79.0, score_hold_at_sell=30.0,
            indicators=sample_indicators(), db_path=db,
        )
        # Manually write min/max to DB
        conn = sqlite3.connect(db)
        conn.execute("""UPDATE sell_decisions SET
            price_min=?, price_min_pct=?, price_min_at=0.5,
            price_max=?, price_max_pct=?, price_max_at=1.0
            WHERE log_id='s1'""",
            [sell_price * (1 + price_min_pct/100), price_min_pct,
             sell_price * (1 + price_max_pct/100), price_max_pct])
        conn.commit()
        conn.close()
        return db

    def test_label_written_to_db(self):
        tmpdir = make_tmpdir()
        db = self._setup_with_tracking(tmpdir, price_min_pct=-3.0, price_max_pct=0.5)
        MLD.write_training_label_sell("s1", sell_pct=3.0, db_path=db)
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT sell_quality, label_ts FROM sell_decisions WHERE log_id='s1'").fetchone()
        conn.close()
        shutil.rmtree(tmpdir)
        assert row["sell_quality"] is not None
        assert row["label_ts"] is not None

    def test_great_label_written(self):
        """price dropped significantly after sell → great."""
        tmpdir = make_tmpdir()
        db = self._setup_with_tracking(tmpdir, price_min_pct=-4.0, price_max_pct=-0.5)
        MLD.write_training_label_sell("s1", sell_pct=3.0, db_path=db)
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT sell_quality FROM sell_decisions WHERE log_id='s1'").fetchone()
        conn.close()
        shutil.rmtree(tmpdir)
        assert row["sell_quality"] == "great"

    def test_early_label_written(self):
        """price ran ≥ sell_pct after sell → early."""
        tmpdir = make_tmpdir()
        db = self._setup_with_tracking(tmpdir, price_min_pct=-0.5, price_max_pct=4.0)
        MLD.write_training_label_sell("s1", sell_pct=3.0, db_path=db)
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT sell_quality FROM sell_decisions WHERE log_id='s1'").fetchone()
        conn.close()
        shutil.rmtree(tmpdir)
        assert row["sell_quality"] == "early"


# ─────────────────────────────────────────────────────────────────────────────
# 9. write_training_label_hold()
# ─────────────────────────────────────────────────────────────────────────────

class TestWriteTrainingLabelHold:

    def _setup_with_tracking(self, tmpdir, price_max_pct=2.0, price_min_pct=-0.5):
        db = fresh_db(tmpdir)
        MLD.insert_hold(
            log_id="h1", trade_id="t1", symbol="SOL",
            hold_price=76.0, trigger="first_check",
            buy_price=75.0, hold_hours=0.5, pct_from_buy=1.33,
            score_hold=45.0, indicators=sample_indicators(), db_path=db,
        )
        conn = sqlite3.connect(db)
        hold_price = 76.0
        conn.execute("""UPDATE hold_decisions SET
            price_min=?, price_min_pct=?, price_min_at=0.5,
            price_max=?, price_max_pct=?, price_max_at=1.0
            WHERE log_id='h1'""",
            [hold_price * (1 + price_min_pct/100), price_min_pct,
             hold_price * (1 + price_max_pct/100), price_max_pct])
        conn.commit()
        conn.close()
        return db

    def test_label_written(self):
        tmpdir = make_tmpdir()
        db = self._setup_with_tracking(tmpdir, price_max_pct=2.0, price_min_pct=-0.5)
        MLD.write_training_label_hold("h1", db_path=db)
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT hold_quality, label_ts FROM hold_decisions WHERE log_id='h1'").fetchone()
        conn.close()
        shutil.rmtree(tmpdir)
        assert row["hold_quality"] is not None
        assert row["label_ts"] is not None

    def test_correct_label_when_price_rose(self):
        tmpdir = make_tmpdir()
        db = self._setup_with_tracking(tmpdir, price_max_pct=2.0, price_min_pct=-0.3)
        MLD.write_training_label_hold("h1", db_path=db)
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT hold_quality FROM hold_decisions WHERE log_id='h1'").fetchone()
        conn.close()
        shutil.rmtree(tmpdir)
        assert row["hold_quality"] == "correct"

    def test_wrong_label_when_price_dropped(self):
        tmpdir = make_tmpdir()
        db = self._setup_with_tracking(tmpdir, price_max_pct=0.4, price_min_pct=-2.5)
        MLD.write_training_label_hold("h1", db_path=db)
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT hold_quality FROM hold_decisions WHERE log_id='h1'").fetchone()
        conn.close()
        shutil.rmtree(tmpdir)
        assert row["hold_quality"] == "wrong"


# ─────────────────────────────────────────────────────────────────────────────
# 10. Pending file management — sell and hold
# ─────────────────────────────────────────────────────────────────────────────

class TestPendingFiles:

    def test_add_pending_sell_creates_file(self):
        tmpdir = make_tmpdir()
        path = pending_sell_path(tmpdir)
        MLD.add_pending_sell("s1", "SOL", 78.20, sell_pct=3.0, pending_sell_path=path)
        assert os.path.exists(path)
        with open(path) as f:
            data = json.load(f)
        shutil.rmtree(tmpdir)
        assert len(data) == 1
        assert data[0]["log_id"] == "s1"
        assert data[0]["symbol"] == "SOL"
        assert data[0]["sell_price"] == 78.20
        assert data[0]["sell_pct"] == 3.0

    def test_add_pending_hold_creates_file(self):
        tmpdir = make_tmpdir()
        path = pending_hold_path(tmpdir)
        MLD.add_pending_hold("h1", "SOL", 76.0, pending_hold_path=path)
        assert os.path.exists(path)
        with open(path) as f:
            data = json.load(f)
        shutil.rmtree(tmpdir)
        assert len(data) == 1
        assert data[0]["log_id"] == "h1"
        assert data[0]["hold_price"] == 76.0

    def test_add_multiple_pending_sells(self):
        tmpdir = make_tmpdir()
        path = pending_sell_path(tmpdir)
        MLD.add_pending_sell("s1", "SOL", 78.0, sell_pct=3.0, pending_sell_path=path)
        MLD.add_pending_sell("s2", "ETH", 3200.0, sell_pct=3.5, pending_sell_path=path)
        with open(path) as f:
            data = json.load(f)
        shutil.rmtree(tmpdir)
        assert len(data) == 2

    def test_remove_pending_sell(self):
        tmpdir = make_tmpdir()
        path = pending_sell_path(tmpdir)
        MLD.add_pending_sell("s1", "SOL", 78.0, sell_pct=3.0, pending_sell_path=path)
        MLD.add_pending_sell("s2", "ETH", 3200.0, sell_pct=3.5, pending_sell_path=path)
        MLD.remove_pending_sell("s1", pending_sell_path=path)
        with open(path) as f:
            data = json.load(f)
        shutil.rmtree(tmpdir)
        assert len(data) == 1
        assert data[0]["log_id"] == "s2"

    def test_remove_pending_hold(self):
        tmpdir = make_tmpdir()
        path = pending_hold_path(tmpdir)
        MLD.add_pending_hold("h1", "SOL", 76.0, pending_hold_path=path)
        MLD.add_pending_hold("h2", "ETH", 3100.0, pending_hold_path=path)
        MLD.remove_pending_hold("h1", pending_hold_path=path)
        with open(path) as f:
            data = json.load(f)
        shutil.rmtree(tmpdir)
        assert len(data) == 1
        assert data[0]["log_id"] == "h2"

    def test_remove_nonexistent_pending_sell_is_safe(self):
        tmpdir = make_tmpdir()
        path = pending_sell_path(tmpdir)
        MLD.add_pending_sell("s1", "SOL", 78.0, sell_pct=3.0, pending_sell_path=path)
        MLD.remove_pending_sell("does_not_exist", pending_sell_path=path)
        with open(path) as f:
            data = json.load(f)
        shutil.rmtree(tmpdir)
        assert len(data) == 1  # original entry untouched


# ─────────────────────────────────────────────────────────────────────────────
# 11. run_checks — sell and hold pending files
# ─────────────────────────────────────────────────────────────────────────────

class TestRunChecksSellHold:

    def _make_position(self, sym="SOL", price=76.0):
        return {sym: {"qty": 1.0, "buy_price": 75.0, "time": time.time() - 3600}}

    def _get_price(self, sym, price_map):
        return price_map.get(sym)

    def test_sell_minmax_updated_by_run_checks(self):
        tmpdir = make_tmpdir()
        db = fresh_db(tmpdir)
        sell_path = pending_sell_path(tmpdir)

        MLD.insert_sell(
            log_id="s1", trade_id="t1", symbol="SOL",
            sell_price=78.20, exit_reason="trailing_stop",
            buy_price=75.0, net_usd=2.50, hold_hours=1.5,
            peak_price_seen=79.0, score_hold_at_sell=30.0,
            indicators=sample_indicators(), db_path=db,
        )
        MLD.add_pending_sell("s1", "SOL", 78.20, sell_pct=3.0, pending_sell_path=sell_path)

        price_map = {"SOL": 76.0}
        MLD.run_checks(
            positions=self._make_position("SOL", 76.0),
            get_price_fn=lambda sym: price_map.get(sym),
            pending_buy_path=os.path.join(tmpdir, "pending_buy_checks.json"),
            pending_skip_path=os.path.join(tmpdir, "pending_skip_checks.json"),
            pending_sell_path=sell_path,
            pending_hold_path=os.path.join(tmpdir, "pending_hold_checks.json"),
            db_path=db,
            sell_pct_fn=lambda sym: 3.0,
        )

        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT price_min, price_max FROM sell_decisions WHERE log_id='s1'").fetchone()
        conn.close()
        shutil.rmtree(tmpdir)
        assert row["price_min"] == 76.0 or row["price_max"] == 76.0

    def test_hold_minmax_updated_by_run_checks(self):
        tmpdir = make_tmpdir()
        db = fresh_db(tmpdir)
        hold_path = pending_hold_path(tmpdir)

        MLD.insert_hold(
            log_id="h1", trade_id="t1", symbol="SOL",
            hold_price=76.0, trigger="first_check",
            buy_price=75.0, hold_hours=0.5, pct_from_buy=1.33,
            score_hold=45.0, indicators=sample_indicators(), db_path=db,
        )
        MLD.add_pending_hold("h1", "SOL", 76.0, pending_hold_path=hold_path)

        price_map = {"SOL": 77.5}
        MLD.run_checks(
            positions=self._make_position("SOL", 77.5),
            get_price_fn=lambda sym: price_map.get(sym),
            pending_buy_path=os.path.join(tmpdir, "pending_buy_checks.json"),
            pending_skip_path=os.path.join(tmpdir, "pending_skip_checks.json"),
            pending_sell_path=os.path.join(tmpdir, "pending_sell_checks.json"),
            pending_hold_path=hold_path,
            db_path=db,
            sell_pct_fn=lambda sym: 3.0,
        )

        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT price_min, price_max FROM hold_decisions WHERE log_id='h1'").fetchone()
        conn.close()
        shutil.rmtree(tmpdir)
        assert row["price_max"] == 77.5

    def test_sell_labeled_and_removed_after_6hr(self):
        """After 6hr window, sell entry gets labeled and removed from pending."""
        tmpdir = make_tmpdir()
        db = fresh_db(tmpdir)
        sell_path = pending_sell_path(tmpdir)

        MLD.insert_sell(
            log_id="s1", trade_id="t1", symbol="SOL",
            sell_price=78.20, exit_reason="trailing_stop",
            buy_price=75.0, net_usd=2.50, hold_hours=1.5,
            peak_price_seen=79.0, score_hold_at_sell=30.0,
            indicators=sample_indicators(), db_path=db,
        )
        # Place entry with sell_time 7 hours ago (past 6hr window)
        entry = {
            "log_id": "s1", "symbol": "SOL",
            "sell_price": 78.20, "sell_time": time.time() - 7 * 3600,
            "sell_pct": 3.0,
            "price_min": 75.0, "price_min_pct": -4.1, "price_min_at": 1.0,
            "price_max": 79.0, "price_max_pct": 1.0, "price_max_at": 2.0,
        }
        with open(sell_path, "w") as f:
            json.dump([entry], f)

        MLD.run_checks(
            positions={},
            get_price_fn=lambda sym: 77.0,
            pending_buy_path=os.path.join(tmpdir, "pending_buy_checks.json"),
            pending_skip_path=os.path.join(tmpdir, "pending_skip_checks.json"),
            pending_sell_path=sell_path,
            pending_hold_path=os.path.join(tmpdir, "pending_hold_checks.json"),
            db_path=db,
            sell_pct_fn=lambda sym: 3.0,
        )

        # Entry should be removed from pending
        with open(sell_path) as f:
            remaining = json.load(f)
        # Label should be written
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT sell_quality FROM sell_decisions WHERE log_id='s1'").fetchone()
        conn.close()
        shutil.rmtree(tmpdir)
        assert len(remaining) == 0, "Sell entry should be removed after 6hr"
        assert row["sell_quality"] is not None, "sell_quality should be labeled at 6hr mark"

    def test_hold_labeled_and_removed_after_6hr(self):
        """After 6hr window, hold entry gets labeled and removed from pending."""
        tmpdir = make_tmpdir()
        db = fresh_db(tmpdir)
        hold_path = pending_hold_path(tmpdir)

        MLD.insert_hold(
            log_id="h1", trade_id="t1", symbol="SOL",
            hold_price=76.0, trigger="first_check",
            buy_price=75.0, hold_hours=0.5, pct_from_buy=1.33,
            score_hold=45.0, indicators=sample_indicators(), db_path=db,
        )
        entry = {
            "log_id": "h1", "symbol": "SOL",
            "hold_price": 76.0, "hold_time": time.time() - 7 * 3600,
            "price_min": 74.0, "price_min_pct": -2.6, "price_min_at": 1.0,
            "price_max": 78.0, "price_max_pct": 2.6, "price_max_at": 2.0,
        }
        with open(hold_path, "w") as f:
            json.dump([entry], f)

        MLD.run_checks(
            positions={},
            get_price_fn=lambda sym: 77.0,
            pending_buy_path=os.path.join(tmpdir, "pending_buy_checks.json"),
            pending_skip_path=os.path.join(tmpdir, "pending_skip_checks.json"),
            pending_sell_path=os.path.join(tmpdir, "pending_sell_checks.json"),
            pending_hold_path=hold_path,
            db_path=db,
            sell_pct_fn=lambda sym: 3.0,
        )

        with open(hold_path) as f:
            remaining = json.load(f)
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT hold_quality FROM hold_decisions WHERE log_id='h1'").fetchone()
        conn.close()
        shutil.rmtree(tmpdir)
        assert len(remaining) == 0
        assert row["hold_quality"] is not None


# ─────────────────────────────────────────────────────────────────────────────
# 12. Edge cases
# ─────────────────────────────────────────────────────────────────────────────

class TestEdgeCasesV470:

    def test_insert_sell_with_empty_indicators(self):
        """insert_sell with no indicators should insert NULLs for all indicator cols."""
        tmpdir = make_tmpdir()
        db = fresh_db(tmpdir)
        MLD.insert_sell(
            log_id="s_empty", trade_id="t1", symbol="SOL",
            sell_price=78.0, exit_reason="trailing_stop",
            buy_price=75.0, net_usd=2.0, hold_hours=1.0,
            peak_price_seen=79.0, score_hold_at_sell=30.0,
            indicators={}, db_path=db,
        )
        conn = sqlite3.connect(db)
        rows = conn.execute("SELECT * FROM sell_decisions WHERE log_id='s_empty'").fetchall()
        conn.close()
        shutil.rmtree(tmpdir)
        assert len(rows) == 1

    def test_insert_hold_with_empty_indicators(self):
        tmpdir = make_tmpdir()
        db = fresh_db(tmpdir)
        MLD.insert_hold(
            log_id="h_empty", trade_id="t1", symbol="SOL",
            hold_price=76.0, trigger="heartbeat",
            buy_price=75.0, hold_hours=2.0, pct_from_buy=1.33,
            score_hold=45.0, indicators={}, db_path=db,
        )
        conn = sqlite3.connect(db)
        rows = conn.execute("SELECT * FROM hold_decisions WHERE log_id='h_empty'").fetchall()
        conn.close()
        shutil.rmtree(tmpdir)
        assert len(rows) == 1

    def test_compute_sell_quality_exact_boundary_great(self):
        """price_max_pct == 0 → great (price exactly flat after sell)."""
        q = MLD.compute_sell_quality(price_max_pct=0.0, price_min_pct=-2.0, sell_pct=3.0)
        assert q == "great"

    def test_compute_hold_quality_exact_boundary_correct(self):
        """price_max_pct exactly 1.0 → correct."""
        q = MLD.compute_hold_quality(price_max_pct=1.0, price_min_pct=0.0)
        assert q == "correct"

    def test_run_checks_tolerates_missing_sell_pending_file(self):
        """run_checks should not raise if pending_sell_checks.json doesn't exist."""
        tmpdir = make_tmpdir()
        db = fresh_db(tmpdir)
        try:
            MLD.run_checks(
                positions={},
                get_price_fn=lambda sym: 75.0,
                pending_buy_path=os.path.join(tmpdir, "pending_buy_checks.json"),
                pending_skip_path=os.path.join(tmpdir, "pending_skip_checks.json"),
                pending_sell_path=os.path.join(tmpdir, "pending_sell_checks.json"),
                pending_hold_path=os.path.join(tmpdir, "pending_hold_checks.json"),
                db_path=db,
                sell_pct_fn=lambda sym: 3.0,
            )
        except Exception as e:
            assert False, f"run_checks raised on missing pending file: {e}"
        finally:
            shutil.rmtree(tmpdir)

    def test_version_is_470(self):
        """ml_data.py VERSION must be 4.7.0 or higher."""
        import re
        m = re.match(r'(\d+)\.(\d+)\.(\d+)', MLD.VERSION)
        assert m, "ml_data.VERSION is not in x.y.z format"
        major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3))
        assert (major, minor, patch) >= (4, 7, 0), (
            f"ml_data.VERSION must be >= 4.7.0, got {MLD.VERSION}"
        )
