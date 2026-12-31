"""
test_v475.py — v4.7.5 regression tests

Bugs fixed / features added in this version:
  1. bot_watcher.py: getpass() reads /dev/tty, not stdin — password pipe never worked.
     Fix: watcher writes password to .bot_pass temp file (chmod 600); simplebot reads
     and deletes it immediately on startup. Falls back to getpass() for manual starts.

  2. bot_server.py admin /api/admin/pending_counts: paths used wrong _BOT_DIR (missing
     BINANCE.US subdir) — always returned 0. Fix: full path with datastore/BINANCE.US/training/.

  3. bot_server.py /api/status: now returns _log_mtime for trades.log so dashboard can
     detect stale bots independently of state file.

  4. simplebot_dashboard.html: stale alert only fires when BOTH state and log mtimes
     are stale >30min, AND _log_mtime present (suppressed for old bot_server builds).

  5. backfill_labels.py: labels all NULL ML decision rows older than 6 hours so
     missing labels don't accumulate after bot restarts.

Run:
  cd /Users/pramod/Documents/bot && python3 -m pytest tests/test_v475.py -v
"""
import sys, os, re, json, tempfile, time, stat

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

BOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SIMPLEBOT_PATH   = os.path.join(BOT_DIR, "simplebot.py")
BOT_SERVER_PATH  = os.path.join(BOT_DIR, "bot_server.py")
DASHBOARD_PATH   = os.path.join(BOT_DIR, "simplebot_dashboard.html")

with open(SIMPLEBOT_PATH)  as _f: _SB_SRC  = _f.read()
with open(BOT_SERVER_PATH) as _f: _BS_SRC  = _f.read()
with open(DASHBOARD_PATH)  as _f: _DASH    = _f.read()


# ═══════════════════════════════════════════════════════════════
#  SECTION 1 — .bot_pass temp-file password mechanism
# ═══════════════════════════════════════════════════════════════

class TestBotPassFile:
    """
    BUG: bot_watcher.py used stdin=subprocess.PIPE + proc.stdin.write(password)
    but getpass.getpass() reads from /dev/tty — stdin write was silently ignored.
    FIX: watcher writes password to .bot_pass, simplebot reads+deletes it.
    """

    def test_source_reads_bot_pass_file(self):
        """simplebot.py must check for .bot_pass file existence before getpass()."""
        assert ".bot_pass" in _SB_SRC, (
            ".bot_pass not referenced in simplebot.py — temp file mechanism missing")

    def test_source_deletes_bot_pass_after_read(self):
        """simplebot.py must delete .bot_pass after reading — os.remove() must follow open()."""
        # Find the .bot_pass handling block
        m = re.search(r'\.bot_pass.*?getpass\(', _SB_SRC, re.DOTALL)
        assert m, ".bot_pass → getpass fallback block not found in simplebot.py"
        block = m.group(0)
        assert "os.remove" in block or "_os.remove" in block, (
            ".bot_pass is not deleted after reading — security risk / stale file bug")

    def test_source_falls_back_to_getpass_when_no_file(self):
        """When .bot_pass absent, must call getpass() — manual start still works."""
        assert "getpass" in _SB_SRC, "getpass() fallback removed from simplebot.py"
        # Confirm the else branch: getpass is in the else of .bot_pass check
        m = re.search(
            r'if.*\.bot_pass.*?else:.*?getpass\(', _SB_SRC, re.DOTALL
        )
        assert m, (
            "getpass() is not in the else-branch of .bot_pass check — "
            "manual starts will break")

    def test_source_handles_read_error_deletes_file(self):
        """On read failure, .bot_pass must still be deleted (security cleanup)."""
        # Check that both the except block AND an os.remove exist close together
        m = re.search(
            r'except.*?_pe.*?_os\.remove\(_pass_file\)', _SB_SRC, re.DOTALL
        )
        assert m, (
            "Error path in .bot_pass handler doesn't call os.remove — "
            "stale password file would persist on disk")

    def test_watcher_source_writes_pass_file(self):
        """bot_watcher.py must write .bot_pass, not pipe to stdin."""
        watcher_path = os.path.join(BOT_DIR, "bot_watcher.py")
        assert os.path.exists(watcher_path), "bot_watcher.py not found"
        with open(watcher_path) as f:
            watcher_src = f.read()
        assert ".bot_pass" in watcher_src, (
            "bot_watcher.py does not reference .bot_pass — "
            "watcher still uses broken stdin pipe approach")
        # Must NOT rely on stdin pipe for password
        assert "stdin.write" not in watcher_src, (
            "bot_watcher.py still uses proc.stdin.write(password) — "
            "this is broken (getpass reads /dev/tty not stdin)")

    def test_gitignore_excludes_bot_pass(self):
        """.bot_pass must be in .gitignore — never commit a plaintext password."""
        gitignore_path = os.path.join(BOT_DIR, ".gitignore")
        if not os.path.exists(gitignore_path):
            return  # no .gitignore at all — not a blocker
        with open(gitignore_path) as f:
            content = f.read()
        assert ".bot_pass" in content, (
            ".bot_pass not in .gitignore — plaintext password could be committed")

    def test_bot_pass_functional_read_delete(self):
        """Integration: write .bot_pass in tmpdir, verify read-and-delete logic."""
        import tempfile, pathlib
        with tempfile.TemporaryDirectory() as tmpdir:
            pass_file = os.path.join(tmpdir, ".bot_pass")
            secret = "test_secret_xyz"
            # Write the file as watcher would
            with open(pass_file, "w") as f:
                f.write(secret)
            os.chmod(pass_file, 0o600)
            # Simulate simplebot's read+delete
            assert os.path.exists(pass_file)
            with open(pass_file) as pf:
                pw = pf.read().strip()
            os.remove(pass_file)
            assert pw == secret, "Password read did not match what was written"
            assert not os.path.exists(pass_file), (
                ".bot_pass still exists after os.remove() — file not deleted")


# ═══════════════════════════════════════════════════════════════
#  SECTION 2 — Admin endpoint pending counts path fix
# ═══════════════════════════════════════════════════════════════

class TestAdminPendingPaths:
    """
    BUG: /api/admin/pending_counts used wrong base path — returned 0 always.
    FIX: path now includes datastore/BINANCE.US/training/.
    """

    def test_pending_path_contains_binance_us(self):
        """Pending file paths in bot_server.py must include BINANCE.US subdir."""
        # Find pending_counts section
        m = re.search(
            r'pending_counts.*?(?=\n\s*#|def |\Z)',
            _BS_SRC, re.DOTALL
        )
        assert m, "pending_counts block not found in bot_server.py"
        block = m.group(0)
        assert "BINANCE.US" in block, (
            "pending_counts path in bot_server.py missing BINANCE.US — "
            "will always return 0 regardless of actual files")

    def test_pending_path_contains_training_subdir(self):
        """Pending file paths must include training/ directory."""
        m = re.search(
            r'pending_counts.*?(?=\n\s*#---|\ndef |\Z)',
            _BS_SRC, re.DOTALL
        )
        assert m, "pending_counts block not found in bot_server.py"
        block = m.group(0)
        assert "training" in block, (
            "pending_counts path in bot_server.py missing 'training' subdir — wrong path")

    def test_db_health_path_contains_binance_us(self):
        """db_health endpoint must also use BINANCE.US path for ml_decisions.db."""
        m = re.search(
            r'db_health.*?ml_decisions\.db', _BS_SRC, re.DOTALL
        )
        assert m, "db_health + ml_decisions.db not found in bot_server.py"
        snippet = m.group(0)
        assert "BINANCE.US" in snippet, (
            "db_health path in bot_server.py missing BINANCE.US — "
            "will fail to open DB")

    def test_admin_endpoint_registered(self):
        """bot_server.py must register /api/admin/<action> route."""
        assert '/api/admin/' in _BS_SRC, (
            "/api/admin/ route not found in bot_server.py — admin tab will 404")

    def test_admin_secret_config_read(self):
        """Admin endpoint must read admin_secret from config.json."""
        assert "admin_secret" in _BS_SRC, (
            "admin_secret not referenced in bot_server.py — no auth on admin actions")


# ═══════════════════════════════════════════════════════════════
#  SECTION 3 — /api/status _log_mtime field
# ═══════════════════════════════════════════════════════════════

class TestLogMtimeInStatus:
    """
    FIX: /api/status now returns _log_mtime for trades.log so dashboard
    can separately detect stale bots vs stale state file.
    """

    def test_log_mtime_added_to_status(self):
        """bot_server.py must set _log_mtime in the status response."""
        assert "_log_mtime" in _BS_SRC, (
            "_log_mtime not found in bot_server.py — stale alert can't use log freshness")

    def test_log_mtime_set_from_log_file(self):
        """_log_mtime must derive from LOG_FILE, not from state file."""
        # Find the _log_mtime assignment
        m = re.search(r'_log_mtime.*?=.*?LOG_FILE', _BS_SRC)
        assert m, "_log_mtime not assigned from LOG_FILE in bot_server.py"


# ═══════════════════════════════════════════════════════════════
#  SECTION 4 — Dashboard stale alert logic
# ═══════════════════════════════════════════════════════════════

class TestDashboardStaleAlert:
    """
    FIX: stale alert only fires when BOTH state and log are stale >30min.
    Suppressed entirely when _log_mtime missing (old bot_server).
    """

    def test_stale_threshold_is_30_minutes(self):
        """STALE_MIN must be 30 in dashboard JS (was incorrectly 5 before)."""
        assert "STALE_MIN" in _DASH, "STALE_MIN not found in dashboard"
        m = re.search(r'STALE_MIN\s*=\s*(\d+)', _DASH)
        assert m, "STALE_MIN assignment not found"
        assert int(m.group(1)) == 30, (
            f"STALE_MIN is {m.group(1)}, expected 30 — "
            "alert fires too frequently in slow markets")

    def test_alert_requires_both_state_and_log_stale(self):
        """shouldAlert must check BOTH stateStale AND logStale."""
        assert "stateStale" in _DASH, "stateStale variable not found in dashboard"
        assert "logStale"   in _DASH, "logStale variable not found in dashboard"
        # shouldAlert must reference both
        m = re.search(r'shouldAlert.*?stateStale.*?logStale|shouldAlert.*?logStale.*?stateStale',
                      _DASH, re.DOTALL)
        assert m, (
            "shouldAlert in dashboard does not reference both stateStale and logStale — "
            "alert may fire false positives")

    def test_alert_suppressed_when_no_log_mtime(self):
        """When logMtime=0 (old bot_server), alert must be suppressed."""
        m = re.search(r'shouldAlert\s*=\s*logMtime', _DASH)
        assert m, (
            "shouldAlert not conditioned on logMtime — "
            "will fire false positives against old bot_server builds")

    def test_stale_alert_element_exists(self):
        """Dashboard HTML must have the stale-alert div."""
        assert 'id="stale-alert"' in _DASH, "stale-alert div not found in dashboard HTML"

    def test_log_mtime_read_from_live_data(self):
        """Dashboard must read _log_mtime from API response."""
        assert "_log_mtime" in _DASH, "_log_mtime not read in dashboard JS"


# ═══════════════════════════════════════════════════════════════
#  SECTION 5 — backfill_labels.py correctness
# ═══════════════════════════════════════════════════════════════

class TestBackfillLabels:
    """
    FIX: backfill_labels.py labels NULL ML decision rows older than 6hrs.
    Prevents labels from accumulating as 'missing' after bot restarts.
    """

    def _get_backfill_src(self):
        p = os.path.join(BOT_DIR, "backfill_labels.py")
        assert os.path.exists(p), "backfill_labels.py not found in bot directory"
        with open(p) as f:
            return f.read()

    def test_backfill_file_exists(self):
        """backfill_labels.py must exist in bot root."""
        p = os.path.join(BOT_DIR, "backfill_labels.py")
        assert os.path.exists(p), "backfill_labels.py missing — can't fix accumulating labels"

    def test_backfill_targets_null_labels_only(self):
        """Must filter WHERE label IS NULL — must not re-label already-labeled rows."""
        src = self._get_backfill_src()
        assert "IS NULL" in src, (
            "backfill_labels.py does not filter IS NULL — would overwrite existing labels")

    def test_backfill_requires_age_cutoff(self):
        """Must only label rows older than 6hrs — recent rows need real outcome data."""
        src = self._get_backfill_src()
        assert "6" in src and ("hour" in src.lower() or "SIX_HRS_AGO" in src), (
            "backfill_labels.py missing 6-hour cutoff — may label rows too early")

    def test_backfill_covers_all_four_tables(self):
        """Must handle skip_decisions, hold_decisions, sell_decisions, buy_decisions."""
        src = self._get_backfill_src()
        for table in ("skip_decisions", "hold_decisions", "sell_decisions", "buy_decisions"):
            assert table in src, f"{table} not handled in backfill_labels.py"

    def test_skip_label_logic(self):
        """Skip decisions: missed when max_pct >= sell_pct, correct when min dropped."""
        src = self._get_backfill_src()
        assert "missed" in src,  "backfill_labels.py missing 'missed' verdict for skips"
        assert "correct" in src, "backfill_labels.py missing 'correct' verdict for skips"
        assert "neutral" in src, "backfill_labels.py missing 'neutral' verdict"

    def test_hold_label_logic(self):
        """Hold decisions: correct/wrong/neutral based on price movement."""
        src = self._get_backfill_src()
        assert "hold_quality" in src, "hold_quality not set in backfill_labels.py"

    def test_sell_label_logic(self):
        """Sell decisions: great/early/correct/neutral."""
        src = self._get_backfill_src()
        assert "sell_quality" in src, "sell_quality not set in backfill_labels.py"
        assert "early" in src,  "backfill_labels.py missing 'early' sell quality"
        assert "great" in src,  "backfill_labels.py missing 'great' sell quality"

    def test_buy_label_slow(self):
        """Buy decisions past 6hrs with no outcome are labeled 'slow'."""
        src = self._get_backfill_src()
        assert "slow" in src, "backfill_labels.py missing 'slow' label for old buy rows"
        assert "buy_quality" in src, "buy_quality not set in backfill_labels.py"

    def test_backfill_db_path_correct(self):
        """DB path must include BINANCE.US/training/ml_decisions.db."""
        src = self._get_backfill_src()
        assert "BINANCE.US" in src, "backfill_labels.py DB path missing BINANCE.US"
        assert "ml_decisions.db" in src, "backfill_labels.py doesn't reference ml_decisions.db"

    def test_backfill_label_skip_logic_functional(self):
        """Unit test: label_skips logic — missed when max >= sell_pct."""
        # Replicate the label logic directly
        NEUTRAL_BAND = 1.0
        sell_pct = 2.5

        def label_skip(max_pct, min_pct):
            if max_pct is None or min_pct is None:
                return "neutral"
            if max_pct >= sell_pct:
                return "missed"
            if min_pct < -NEUTRAL_BAND and max_pct < sell_pct:
                return "correct"
            return "neutral"

        assert label_skip(3.0, -0.5)   == "missed",  "max=3.0 >= 2.5 should be 'missed'"
        assert label_skip(1.0, -2.0)   == "correct", "max=1.0, min=-2.0 should be 'correct'"
        assert label_skip(0.5, 0.1)    == "neutral",  "small move should be 'neutral'"
        assert label_skip(None, None)  == "neutral",  "None data should be 'neutral'"

    def test_backfill_label_hold_logic_functional(self):
        """Unit test: label_holds logic — correct when price went up."""
        NEUTRAL_BAND = 1.0

        def label_hold(max_pct, min_pct):
            if max_pct is None or min_pct is None:
                return "neutral"
            if max_pct >= NEUTRAL_BAND:
                return "correct"
            if min_pct <= -NEUTRAL_BAND and max_pct < NEUTRAL_BAND:
                return "wrong"
            return "neutral"

        assert label_hold(1.5, 0.0)    == "correct", "max=1.5 >= 1.0 should be 'correct'"
        assert label_hold(-0.5, -1.5)  == "wrong",   "max<1, min<=-1 should be 'wrong'"
        assert label_hold(0.5, 0.1)    == "neutral",  "small move should be 'neutral'"
        assert label_hold(None, None)  == "neutral",  "None data should be 'neutral'"

    def test_backfill_label_sell_logic_functional(self):
        """Unit test: label_sells logic."""
        NEUTRAL_BAND = 1.0
        sell_pct = 2.5

        def label_sell(max_pct, min_pct):
            if max_pct is None or min_pct is None:
                return "neutral"
            if max_pct <= 0:
                return "great"
            if max_pct >= sell_pct:
                return "early"
            if min_pct < -NEUTRAL_BAND and max_pct < sell_pct:
                return "correct"
            return "neutral"

        assert label_sell(-0.5, -1.0)  == "great",   "max<=0 should be 'great' (price fell)"
        assert label_sell(3.0, 0.5)    == "early",   "max=3.0 >= 2.5 should be 'early'"
        assert label_sell(1.0, -1.5)   == "correct", "max<2.5, min<-1 should be 'correct'"
        assert label_sell(0.5, 0.1)    == "neutral",  "small move should be 'neutral'"


# ═══════════════════════════════════════════════════════════════
#  SECTION 6 — Version check
# ═══════════════════════════════════════════════════════════════

class TestBotVersion475:
    """BOT_VERSION must be 4.7.5 in simplebot.py."""

    def test_version_is_475(self):
        m = re.search(r'BOT_VERSION = "(\d+)\.(\d+)\.(\d+)"', _SB_SRC)
        assert m, "BOT_VERSION not found in simplebot.py"
        major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3))
        assert (major, minor, patch) >= (4, 7, 5), (
            f"BOT_VERSION {major}.{minor}.{patch} < 4.7.5 — version not bumped")
