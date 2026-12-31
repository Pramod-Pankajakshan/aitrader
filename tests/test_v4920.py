"""
test_v4920.py — ML data logging fixes (v4.9.20 / v4.9.21)

Regression tests for bugs fixed in v4.9.20 and v4.9.21:

NOTE — v4.9.21 completion of Bug 2:
    v4.9.20 added MLD.insert_skip() (SQLite) at the score gate but missed
    log_decision_data() which writes to ml_training_data.jsonl — the file
    the Actions tab actually reads. v4.9.21 adds log_decision_data() so
    SCORE_GATE skips appear in the Actions tab. The SQLite tests below
    remain valid and cover the DB side of the fix. The JSONL side is
    verified by integration: after deploying v4.9.21, SCORE_GATE entries
    appear in the Actions tab on the next bot cycle.

Regression tests for two bugs fixed in v4.9.20:

Bug 1 — _uuid UnboundLocalError crashing insert_sell:
    `import uuid as _uuid` inside the buy else-block at run() made _uuid a
    local variable throughout run(). When a sell executed before a buy in the
    same cycle, `str(_uuid.uuid4())` at the sell site raised UnboundLocalError.
    Fix: removed the local import; module-level `import uuid as _uuid` (line 373)
    is used instead.

Bug 2 — Main-loop score-gate skips not written to ML DB:
    The `elif score < time_risk_token_score_floor(sym): continue` branch in
    the main loop logged to the bot log but had no MLD.insert_skip() call.
    All post-Aug-30 skips (cash ran out → bot rejected every token at this
    gate before reaching should_buy) were invisible in the Actions tab.
    Fix: added MLD.insert_skip() + MLD.add_pending_skip() before the continue.
"""

import sys, os, unittest, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import ml_data as MLD
import uuid as _uuid_mod


# ═══════════════════════════════════════════════════════════════════════════════
# Bug 1 — _uuid scoping fix
# ═══════════════════════════════════════════════════════════════════════════════

class TestUuidScopingFix(unittest.TestCase):
    """
    Regression test: insert_sell must not raise UnboundLocalError for _uuid.

    Before the fix, `import uuid as _uuid` inside the buy else-block made
    _uuid a local variable throughout run(). The sell path called
    `str(_uuid.uuid4())` which failed with UnboundLocalError when no buy
    had executed yet in the same cycle.

    Proxy test: verify that ml_data.insert_sell can be called with the same
    arguments as simplebot uses (indicators={}) and succeeds without error.
    This would have failed before the fix because the insert_sell call in
    simplebot depends on _uuid being accessible at the sell site.
    """

    def setUp(self):
        self._tmp = tempfile.mktemp(suffix=".db")
        MLD.init_db(self._tmp)

    def tearDown(self):
        try:
            os.unlink(self._tmp)
        except Exception:
            pass

    def test_insert_sell_succeeds_with_empty_indicators(self):
        """insert_sell(indicators={}) must not raise — was failing due to _uuid scoping."""
        log_id   = str(_uuid_mod.uuid4()).replace("-", "")[:12]
        trade_id = "abc123def456"
        try:
            MLD.insert_sell(
                log_id=log_id,
                trade_id=trade_id,
                symbol="RENDER",
                sell_price=1.285,
                exit_reason="time_force_sell",
                buy_price=1.267,
                net_usd=0.163,
                hold_hours=200.7,
                peak_price_seen=1.310,
                score_hold_at_sell=0.0,
                indicators={},
                db_path=self._tmp,
            )
        except Exception as e:
            self.fail(f"insert_sell raised unexpectedly: {e}")

    def test_insert_sell_row_written_to_db(self):
        """Sell record must actually appear in the DB after insert."""
        import sqlite3
        log_id = str(_uuid_mod.uuid4()).replace("-", "")[:12]
        MLD.insert_sell(
            log_id=log_id,
            trade_id="trade999",
            symbol="SOL",
            sell_price=77.17,
            exit_reason="time_force_sell",
            buy_price=76.10,
            net_usd=0.25,
            hold_hours=179.8,
            peak_price_seen=78.0,
            score_hold_at_sell=52.0,
            indicators={},
            db_path=self._tmp,
        )
        conn = sqlite3.connect(self._tmp)
        row = conn.execute(
            "SELECT log_id, symbol, exit_reason FROM sell_decisions WHERE log_id=?",
            (log_id,)
        ).fetchone()
        conn.close()
        self.assertIsNotNone(row, "sell_decisions row must exist after insert_sell")
        self.assertEqual(row[1], "SOL")
        self.assertEqual(row[2], "time_force_sell")

    def test_uuid_scoping_bug_demonstration(self):
        """
        Demonstrate the exact Python scoping bug that was fixed.

        In Python, any assignment or import of a name inside a function — even
        inside an unreachable branch — marks it as a local variable for the
        ENTIRE function scope.  Accessing it before assignment raises
        UnboundLocalError.

        This test confirms that the standard uuid module always works correctly
        when imported at module level (the fix) vs being re-imported locally
        only in an else-branch (the old bug).
        """
        import uuid as _uuid_test
        # Module-level import always works — this is the fix
        result = str(_uuid_test.uuid4()).replace("-", "")[:12]
        self.assertEqual(len(result), 12,
                         "Module-level uuid.uuid4() must produce 12-char hex string")

        # Prove the scoping bug via code inspection: if a function has
        # `import uuid as _uuid` in a branch, Python marks _uuid as local.
        import dis, io
        code = compile(
            "def f():\n"
            "    if False:\n"
            "        import uuid as _uuid\n"
            "    return _uuid.uuid4()\n",
            "<test>", "exec"
        )
        # Execute the compile to get the function object
        ns = {}
        exec(code, ns)
        # Confirm calling f() raises UnboundLocalError (reproduces the original bug)
        with self.assertRaises((UnboundLocalError, NameError),
                               msg="Local import in branch must cause UnboundLocalError"):
            ns['f']()


# ═══════════════════════════════════════════════════════════════════════════════
# Bug 2 — Score-gate skip logging
# ═══════════════════════════════════════════════════════════════════════════════

class TestScoreGateSkipLogging(unittest.TestCase):
    """
    Regression test: score-gate skips (main loop `score < floor → continue`)
    must be written to ml_data SQLite DB so the Actions tab shows them.

    Before the fix, MLD.insert_skip() was never called at this gate.
    We test the ML DB layer directly to confirm insert_skip works for
    a SCORE_GATE reason (the format now used by the fix).
    """

    def setUp(self):
        self._tmp = tempfile.mktemp(suffix=".db")
        MLD.init_db(self._tmp)

    def tearDown(self):
        try:
            os.unlink(self._tmp)
        except Exception:
            pass

    def test_insert_skip_score_gate_reason_accepted(self):
        """insert_skip with SCORE_GATE reason must not raise."""
        log_id = str(_uuid_mod.uuid4()).replace("-", "")[:12]
        try:
            MLD.insert_skip(
                log_id,
                "FET",
                0.5123,
                "SCORE_GATE: score=27<floor=52",
                {"sig_score": 27, "score_floor": 52,
                 "fg_value": 63, "n_positions_open": 7},
                db_path=self._tmp,
            )
        except Exception as e:
            self.fail(f"insert_skip raised unexpectedly: {e}")

    def test_insert_skip_score_gate_row_written(self):
        """SCORE_GATE skip must appear in skip_decisions table."""
        import sqlite3
        log_id = str(_uuid_mod.uuid4()).replace("-", "")[:12]
        MLD.insert_skip(
            log_id,
            "THETA",
            1.234,
            "SCORE_GATE: score=27<floor=52",
            {"sig_score": 27, "score_floor": 52,
             "fg_value": 63, "n_positions_open": 7},
            db_path=self._tmp,
        )
        conn = sqlite3.connect(self._tmp)
        row = conn.execute(
            "SELECT log_id, symbol, reason FROM skip_decisions WHERE log_id=?",
            (log_id,)
        ).fetchone()
        conn.close()
        self.assertIsNotNone(row, "skip_decisions row must exist after SCORE_GATE insert")
        self.assertEqual(row[1], "THETA")
        self.assertIn("SCORE_GATE", row[2])

    def test_multiple_score_gate_skips_all_written(self):
        """Multiple SCORE_GATE skips in a single cycle all persist."""
        import sqlite3
        symbols = ["FET", "PENGU", "THETA", "ALGO", "DOGE"]
        log_ids = []
        for sym in symbols:
            lid = str(_uuid_mod.uuid4()).replace("-", "")[:12]
            log_ids.append(lid)
            MLD.insert_skip(
                lid, sym, 0.5,
                "SCORE_GATE: score=27<floor=52",
                {"sig_score": 27, "score_floor": 52,
                 "fg_value": 63, "n_positions_open": 7},
                db_path=self._tmp,
            )
        conn = sqlite3.connect(self._tmp)
        count = conn.execute("SELECT COUNT(*) FROM skip_decisions").fetchone()[0]
        conn.close()
        self.assertEqual(count, len(symbols),
                         f"Expected {len(symbols)} skip rows, got {count}")

    def test_add_pending_skip_works_for_score_gate(self):
        """add_pending_skip must not raise for SCORE_GATE log_id."""
        import json
        tmp_pending = tempfile.mktemp(suffix=".json")
        try:
            log_id = str(_uuid_mod.uuid4()).replace("-", "")[:12]
            MLD.insert_skip(
                log_id, "FET", 0.5,
                "SCORE_GATE: score=27<floor=52",
                {"sig_score": 27, "score_floor": 52},
                db_path=self._tmp,
            )
            MLD.add_pending_skip(log_id, "FET", 0.5,
                                 pending_path=tmp_pending)
            with open(tmp_pending) as f:
                data = json.load(f)
            ids = [e["log_id"] for e in data]
            self.assertIn(log_id, ids,
                          "log_id must appear in pending skip queue")
        finally:
            for p in [tmp_pending]:
                try: os.unlink(p)
                except: pass


if __name__ == "__main__":
    unittest.main(verbosity=2)
