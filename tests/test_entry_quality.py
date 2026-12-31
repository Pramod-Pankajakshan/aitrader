"""
test_entry_quality.py — Tests for 2h entry quality labeling (v4.9.3)

Logic:
  After a skip decision is logged, the bot waits 1h50m–2h15m then writes
  three columns to skip_decisions:

    future_price_2h     — current price at that moment (T+2h snapshot)
    future_price_low_2h — lowest price seen since insert (price_min in pending)
    entry_quality       — CLEAN_BULL / RECOVERY / DOWN / FLAT

  compute_entry_quality(entry_price, future_price_2h, future_price_low_2h):
    CLEAN_BULL — rose >= 1.5% AND never dipped > 1.0% on the way up
    RECOVERY   — rose >= 1.5% BUT dipped > 1.0% first
    DOWN       — fell >= 1.5% at T+2h
    FLAT       — moved < 1.5% either way (discard at training time)

  write_2h_outcome_skip() is idempotent — only writes if future_price_2h IS NULL.
  run_checks() fires the write when 1.833h <= hours_elapsed <= 2.25h.

Run:
  cd /Users/pramod/Documents/bot && python3 -m pytest tests/test_entry_quality.py -v
"""

import sys, os, sqlite3, time, unittest, tempfile
from datetime import datetime, timedelta

# ── Bootstrap: import ml_data directly ───────────────────────────────────────
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ml_data as MLD


# ══════════════════════════════════════════════════════════════════════════════
#  SECTION 1: compute_entry_quality — pure function, no db
# ══════════════════════════════════════════════════════════════════════════════

class TestComputeEntryQuality(unittest.TestCase):
    """Pure unit tests — no db, no file I/O."""

    def q(self, entry, future, low):
        return MLD.compute_entry_quality(entry, future, low)

    # ── CLEAN_BULL cases ──────────────────────────────────────────────────────

    def test_clean_bull_basic(self):
        """Rose 2%, dipped only 0.5% — CLEAN_BULL."""
        self.assertEqual(self.q(100, 102, 99.5), "CLEAN_BULL")

    def test_clean_bull_exactly_at_thresholds(self):
        """Rose exactly 1.5%, dipped exactly 1.0% — still CLEAN_BULL (boundary inclusive)."""
        self.assertEqual(self.q(100, 101.5, 99.0), "CLEAN_BULL")

    def test_clean_bull_no_dip_at_all(self):
        """Rose straight up, never dipped below entry."""
        self.assertEqual(self.q(100, 103, 100.5), "CLEAN_BULL")

    def test_clean_bull_penny_coin(self):
        """Works correctly with very small prices (penny coins)."""
        self.assertEqual(self.q(0.009, 0.00914, 0.00895), "CLEAN_BULL")

    def test_clean_bull_large_price(self):
        """Works correctly with large prices (BTC-range)."""
        self.assertEqual(self.q(78000, 79200, 77600), "CLEAN_BULL")

    # ── RECOVERY cases ────────────────────────────────────────────────────────

    def test_recovery_dipped_then_rose(self):
        """Rose 2% but dipped 1.5% first — RECOVERY."""
        self.assertEqual(self.q(100, 102, 98.5), "RECOVERY")

    def test_recovery_deep_dip(self):
        """Rose 3% but dipped 5% first — RECOVERY."""
        self.assertEqual(self.q(100, 103, 95), "RECOVERY")

    def test_recovery_just_over_dip_threshold(self):
        """Dipped 1.01% then recovered — RECOVERY not CLEAN_BULL."""
        self.assertEqual(self.q(100, 101.6, 98.99), "RECOVERY")

    # ── DOWN cases ────────────────────────────────────────────────────────────

    def test_down_basic(self):
        """Fell 2% at T+2h — DOWN."""
        self.assertEqual(self.q(100, 98, 97), "DOWN")

    def test_down_exactly_at_threshold(self):
        """Fell exactly 1.5% — DOWN."""
        self.assertEqual(self.q(100, 98.5, 98), "DOWN")

    def test_down_stayed_down(self):
        """Fell 5%, low was 6% — DOWN."""
        self.assertEqual(self.q(100, 95, 94), "DOWN")

    def test_down_penny_coin(self):
        """Down works for penny coin prices."""
        self.assertEqual(self.q(0.009, 0.00885, 0.0088), "DOWN")

    # ── FLAT cases ────────────────────────────────────────────────────────────

    def test_flat_barely_moved_up(self):
        """Rose only 1.0% — FLAT (below 1.5% threshold)."""
        self.assertEqual(self.q(100, 101.0, 99.5), "FLAT")

    def test_flat_barely_moved_down(self):
        """Fell only 1.0% — FLAT (below 1.5% threshold)."""
        self.assertEqual(self.q(100, 99.0, 98.5), "FLAT")

    def test_flat_no_movement(self):
        """Price unchanged — FLAT."""
        self.assertEqual(self.q(100, 100, 100), "FLAT")

    def test_flat_tiny_gain(self):
        """Rose 0.5% — FLAT."""
        self.assertEqual(self.q(100, 100.5, 99.8), "FLAT")

    # ── Edge cases ────────────────────────────────────────────────────────────

    def test_entry_price_zero(self):
        """Zero entry price — FLAT (degenerate)."""
        self.assertEqual(self.q(0, 102, 99), "FLAT")

    def test_entry_price_none(self):
        """None entry price — FLAT."""
        self.assertEqual(self.q(None, 102, 99), "FLAT")

    def test_future_price_none(self):
        """None future_price_2h — FLAT."""
        self.assertEqual(self.q(100, None, 99), "FLAT")

    def test_future_low_none(self):
        """None future_price_low_2h — FLAT."""
        self.assertEqual(self.q(100, 102, None), "FLAT")

    def test_all_none(self):
        """All None — FLAT."""
        self.assertEqual(self.q(None, None, None), "FLAT")

    def test_low_equals_entry(self):
        """Low exactly at entry (no dip) — CLEAN_BULL if rise >= 1.5%."""
        self.assertEqual(self.q(100, 102, 100), "CLEAN_BULL")

    def test_low_equals_future(self):
        """Low equals future price — still computes correctly."""
        self.assertEqual(self.q(100, 98, 98), "DOWN")


# ══════════════════════════════════════════════════════════════════════════════
#  SECTION 2: write_2h_outcome_skip — db integration
# ══════════════════════════════════════════════════════════════════════════════

class TestWrite2hOutcomeSkip(unittest.TestCase):
    """Integration tests using a temp-file SQLite db."""

    def setUp(self):
        """Create a fresh temp db with the full skip_decisions schema."""
        self._tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.db = self._tmp.name
        self._tmp.close()
        MLD.init_db(db_path=self.db)
        # Insert a test skip row
        MLD.insert_skip(
            log_id="test001",
            symbol="SOL",
            price=100.0,
            reason="test skip",
            indicators={},
            db_path=self.db,
        )

    def tearDown(self):
        try:
            os.unlink(self.db)
        except Exception:
            pass

    def _fetch(self):
        conn = sqlite3.connect(self.db)
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT future_price_2h, future_price_low_2h, entry_quality "
            "FROM skip_decisions WHERE log_id='test001'"
        ).fetchone()
        conn.close()
        return row

    def test_write_sets_all_three_columns(self):
        """All three columns written correctly."""
        MLD.write_2h_outcome_skip("test001", 102.0, 99.5, 100.0, db_path=self.db)
        row = self._fetch()
        self.assertAlmostEqual(row["future_price_2h"], 102.0)
        self.assertAlmostEqual(row["future_price_low_2h"], 99.5)
        self.assertEqual(row["entry_quality"], "CLEAN_BULL")

    def test_write_is_idempotent(self):
        """Second write is a no-op — first value preserved."""
        MLD.write_2h_outcome_skip("test001", 102.0, 99.5, 100.0, db_path=self.db)
        MLD.write_2h_outcome_skip("test001", 90.0, 85.0, 100.0, db_path=self.db)  # should not overwrite
        row = self._fetch()
        self.assertAlmostEqual(row["future_price_2h"], 102.0)
        self.assertEqual(row["entry_quality"], "CLEAN_BULL")

    def test_write_recovery_quality(self):
        """RECOVERY label written when dip > 1%."""
        MLD.write_2h_outcome_skip("test001", 102.0, 98.5, 100.0, db_path=self.db)
        row = self._fetch()
        self.assertEqual(row["entry_quality"], "RECOVERY")

    def test_write_down_quality(self):
        """DOWN label written when price fell."""
        MLD.write_2h_outcome_skip("test001", 98.0, 97.0, 100.0, db_path=self.db)
        row = self._fetch()
        self.assertEqual(row["entry_quality"], "DOWN")

    def test_write_flat_quality(self):
        """FLAT label written when price barely moved."""
        MLD.write_2h_outcome_skip("test001", 100.8, 99.8, 100.0, db_path=self.db)
        row = self._fetch()
        self.assertEqual(row["entry_quality"], "FLAT")

    def test_unknown_log_id_is_noop(self):
        """Unknown log_id silently does nothing."""
        MLD.write_2h_outcome_skip("DOESNOTEXIST", 102.0, 99.5, 100.0, db_path=self.db)
        row = self._fetch()
        self.assertIsNone(row["future_price_2h"])  # original row untouched

    def test_multiple_rows_independent(self):
        """Writing outcome to one row doesn't affect another."""
        MLD.insert_skip("test002", "ADA", 0.25, "skip2", {}, db_path=self.db)
        MLD.write_2h_outcome_skip("test001", 102.0, 99.5, 100.0, db_path=self.db)
        conn = sqlite3.connect(self.db)
        conn.row_factory = sqlite3.Row
        row2 = conn.execute(
            "SELECT future_price_2h FROM skip_decisions WHERE log_id='test002'"
        ).fetchone()
        conn.close()
        self.assertIsNone(row2["future_price_2h"])  # test002 untouched


# ══════════════════════════════════════════════════════════════════════════════
#  SECTION 3: run_checks timing — 2h window fires correctly
# ══════════════════════════════════════════════════════════════════════════════

class TestRunChecks2hTiming(unittest.TestCase):
    """Tests that run_checks() fires the 2h write at the right time."""

    def setUp(self):
        self._tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.db = self._tmp.name
        self._tmp.close()
        MLD.init_db(db_path=self.db)
        self.skip_time = time.time()

    def tearDown(self):
        try:
            os.unlink(self.db)
        except Exception:
            pass

    def _insert_skip(self, log_id, symbol="SOL", price=100.0):
        MLD.insert_skip(log_id, symbol, price, "test", {}, db_path=self.db)
        return {
            "log_id": log_id, "symbol": symbol,
            "skip_price": price, "skip_time": self.skip_time,
        }

    def _fetch_quality(self, log_id):
        conn = sqlite3.connect(self.db)
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT future_price_2h, entry_quality FROM skip_decisions WHERE log_id=?",
            (log_id,)
        ).fetchone()
        conn.close()
        return row

    def _run_at_hours(self, entries, hours, price=102.0):
        """Simulate run_checks at T + hours."""
        import unittest.mock as mock
        fake_now = self.skip_time + hours * 3600
        with mock.patch("time.time", return_value=fake_now):
            MLD.run_checks(
                positions={},
                get_price_fn=lambda sym: price,
                pending_skip_path=None,
                db_path=self.db,
            )

    def test_too_early_no_write(self):
        """At T+1h49m — outside window, no 2h write."""
        entry = self._insert_skip("early001")
        import json, os
        # Manually inject into pending
        pending = [{"log_id": "early001", "symbol": "SOL",
                    "skip_price": 100.0, "skip_time": self.skip_time}]
        tmp_path = "/tmp/test_pending_skip_early.json"
        with open(tmp_path, "w") as f:
            json.dump(pending, f)
        import unittest.mock as mock
        fake_now = self.skip_time + 1.816 * 3600  # 1h49m
        with mock.patch("time.time", return_value=fake_now):
            MLD.run_checks(
                positions={},
                get_price_fn=lambda sym: 102.0,
                pending_skip_path=tmp_path,
                db_path=self.db,
            )
        row = self._fetch_quality("early001")
        self.assertIsNone(row["future_price_2h"])

    def test_in_window_writes(self):
        """At T+1h55m — inside window, 2h write fires."""
        import json, unittest.mock as mock
        pending = [{"log_id": "inwin001", "symbol": "SOL",
                    "skip_price": 100.0, "skip_time": self.skip_time}]
        tmp_path = "/tmp/test_pending_skip_inwin.json"
        with open(tmp_path, "w") as f:
            json.dump(pending, f)
        MLD.insert_skip("inwin001", "SOL", 100.0, "test", {}, db_path=self.db)
        fake_now = self.skip_time + 1.917 * 3600  # 1h55m
        with mock.patch("time.time", return_value=fake_now):
            MLD.run_checks(
                positions={},
                get_price_fn=lambda sym: 102.0,
                pending_skip_path=tmp_path,
                db_path=self.db,
            )
        row = self._fetch_quality("inwin001")
        self.assertIsNotNone(row["future_price_2h"])
        self.assertEqual(row["entry_quality"], "CLEAN_BULL")

    def test_too_late_no_write(self):
        """At T+2h20m — past window, no 2h write (already missed)."""
        import json, unittest.mock as mock
        pending = [{"log_id": "late001", "symbol": "SOL",
                    "skip_price": 100.0, "skip_time": self.skip_time}]
        tmp_path = "/tmp/test_pending_skip_late.json"
        with open(tmp_path, "w") as f:
            json.dump(pending, f)
        MLD.insert_skip("late001", "SOL", 100.0, "test", {}, db_path=self.db)
        fake_now = self.skip_time + 2.35 * 3600  # 2h21m
        with mock.patch("time.time", return_value=fake_now):
            MLD.run_checks(
                positions={},
                get_price_fn=lambda sym: 102.0,
                pending_skip_path=tmp_path,
                db_path=self.db,
            )
        row = self._fetch_quality("late001")
        self.assertIsNone(row["future_price_2h"])

    def test_already_written_not_overwritten(self):
        """If future_price_2h already set, second run_checks doesn't overwrite."""
        MLD.insert_skip("idem001", "SOL", 100.0, "test", {}, db_path=self.db)
        MLD.write_2h_outcome_skip("idem001", 102.0, 99.5, 100.0, db_path=self.db)
        import json, unittest.mock as mock
        pending = [{"log_id": "idem001", "symbol": "SOL",
                    "skip_price": 100.0, "skip_time": self.skip_time}]
        tmp_path = "/tmp/test_pending_skip_idem.json"
        with open(tmp_path, "w") as f:
            json.dump(pending, f)
        fake_now = self.skip_time + 2.0 * 3600
        with mock.patch("time.time", return_value=fake_now):
            MLD.run_checks(
                positions={},
                get_price_fn=lambda sym: 90.0,  # very different price
                pending_skip_path=tmp_path,
                db_path=self.db,
            )
        row = self._fetch_quality("idem001")
        self.assertAlmostEqual(row["future_price_2h"], 102.0)  # original preserved


# ══════════════════════════════════════════════════════════════════════════════
#  SECTION 4: schema + integration checks
# ══════════════════════════════════════════════════════════════════════════════

class TestSchemaAndIntegration(unittest.TestCase):

    def _tmpdb(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        path = f.name
        f.close()
        MLD.init_db(db_path=path)
        self.addCleanup(lambda: os.unlink(path) if os.path.exists(path) else None)
        return path

    def test_new_columns_exist_in_schema(self):
        """New columns present in skip_decisions schema."""
        db = self._tmpdb()
        conn = sqlite3.connect(db)
        cols = [row[1] for row in conn.execute("PRAGMA table_info(skip_decisions)")]
        conn.close()
        self.assertIn("future_price_2h",     cols)
        self.assertIn("future_price_low_2h", cols)
        self.assertIn("entry_quality",       cols)

    def test_new_columns_null_at_insert(self):
        """New columns are NULL at insert time."""
        db = self._tmpdb()
        MLD.insert_skip("nulltest", "ETH", 2500.0, "test", {}, db_path=db)
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT future_price_2h, future_price_low_2h, entry_quality "
            "FROM skip_decisions WHERE log_id='nulltest'"
        ).fetchone()
        conn.close()
        self.assertIsNone(row["future_price_2h"])
        self.assertIsNone(row["future_price_low_2h"])
        self.assertIsNone(row["entry_quality"])

    def test_constants_exist(self):
        """Required constants defined in ml_data."""
        self.assertTrue(hasattr(MLD, "ENTRY_UP_PCT"))
        self.assertTrue(hasattr(MLD, "ENTRY_DIP_PCT"))
        self.assertTrue(hasattr(MLD, "ENTRY_DN_PCT"))
        self.assertTrue(hasattr(MLD, "WINDOW_2H_LOW"))
        self.assertTrue(hasattr(MLD, "WINDOW_2H_HIGH"))

    def test_window_values_sensible(self):
        """Window bounds are in expected range."""
        self.assertGreater(MLD.WINDOW_2H_LOW,  1.5)   # at least 1.5h
        self.assertLess(MLD.WINDOW_2H_LOW,     2.0)   # but less than 2h
        self.assertGreater(MLD.WINDOW_2H_HIGH, 2.0)   # at least 2h
        self.assertLess(MLD.WINDOW_2H_HIGH,    2.5)   # but less than 2.5h

    def test_functions_exist(self):
        """New functions exported from ml_data."""
        self.assertTrue(callable(getattr(MLD, "compute_entry_quality", None)))
        self.assertTrue(callable(getattr(MLD, "write_2h_outcome_skip", None)))

    def test_existing_label_columns_untouched(self):
        """Original market_verdict and bot_caught_it still exist."""
        db = self._tmpdb()
        conn = sqlite3.connect(db)
        cols = [row[1] for row in conn.execute("PRAGMA table_info(skip_decisions)")]
        conn.close()
        self.assertIn("market_verdict", cols)
        self.assertIn("bot_caught_it",  cols)

    def test_coin_isolation(self):
        """Writing 2h outcome for SOL doesn't affect ADA row."""
        db = self._tmpdb()
        MLD.insert_skip("sol001", "SOL", 100.0, "test", {}, db_path=db)
        MLD.insert_skip("ada001", "ADA", 0.25,  "test", {}, db_path=db)
        MLD.write_2h_outcome_skip("sol001", 102.0, 99.5, 100.0, db_path=db)
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        ada_row = conn.execute(
            "SELECT future_price_2h FROM skip_decisions WHERE log_id='ada001'"
        ).fetchone()
        conn.close()
        self.assertIsNone(ada_row["future_price_2h"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
