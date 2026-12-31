"""
test_v474.py — v4.7.4 regression tests

Bugs fixed in this version:
  1. recent_trade_performance() used lowercase "sell" to filter journal entries,
     but journal always writes uppercase "SELL" — function always returned {}.
     Fix: changed to "SELL". This test proves the function reads live data.

  2. AVAX, LINK, SUI were in TOKEN_SETTINGS since v4.5.1 but missing from
     APPROVED_TOKENS — bot never fetched their prices or traded them.
     Fix: added all three to APPROVED_TOKENS.

  3. Invariant test: every token in TOKEN_SETTINGS (except BTC/ETH analysis-only)
     must appear in APPROVED_TOKENS. Catches this class of bug automatically.

Run:
  cd /Users/pramod/Documents/bot && python3 -m pytest tests/test_v474.py -v
"""
import sys, os, re, json, tempfile, time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

BOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SIMPLEBOT_PATH = os.path.join(BOT_DIR, "simplebot.py")

with open(SIMPLEBOT_PATH) as _f:
    _SOURCE = _f.read()


# ═══════════════════════════════════════════════════════════════
#  SECTION 1 — recent_trade_performance() case-sensitivity bug
# ═══════════════════════════════════════════════════════════════

class TestRecentTradePerformanceCaseSensitivity:
    """
    BUG: recent_trade_performance() filtered with entry.get("type") != "sell"
    but journal writes uppercase "SELL". Function always returned {}.
    FIX: changed filter to "SELL".
    """

    def _make_journal(self, entries, tmpdir):
        path = os.path.join(tmpdir, "trade_journal.jsonl")
        with open(path, "w") as f:
            for e in entries:
                f.write(json.dumps(e) + "\n")
        return path

    def _call_fn(self, journal_path, window_hours=2):
        """Call recent_trade_performance() with a patched JOURNAL_FILE."""
        import simplebot as sb
        orig = sb.JOURNAL_FILE
        sb.JOURNAL_FILE = journal_path
        try:
            return sb.recent_trade_performance(window_hours=window_hours)
        finally:
            sb.JOURNAL_FILE = orig

    def test_uppercase_SELL_is_counted(self):
        """Journal entry with type=SELL (uppercase) must be counted."""
        now_iso = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        with tempfile.TemporaryDirectory() as tmpdir:
            path = self._make_journal([
                {"type": "SELL", "sym": "HBAR", "profit": 1.50, "ts": now_iso},
                {"type": "SELL", "sym": "HBAR", "profit": 0.80, "ts": now_iso},
            ], tmpdir)
            perf = self._call_fn(path, window_hours=24)
        assert "HBAR" in perf, (
            "recent_trade_performance() returned {} for SELL entries — "
            "lowercase 'sell' filter bug not fixed")
        assert perf["HBAR"]["trades"] == 2

    def test_lowercase_sell_was_the_bug(self):
        """Confirm that lowercase 'sell' entries are NOT counted (journal never writes them)."""
        now_iso = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        with tempfile.TemporaryDirectory() as tmpdir:
            path = self._make_journal([
                {"type": "sell", "sym": "HBAR", "profit": 1.50, "ts": now_iso},
            ], tmpdir)
            perf = self._call_fn(path, window_hours=24)
        assert "HBAR" not in perf, (
            "lowercase 'sell' should not be counted — journal always writes 'SELL'")

    def test_wins_counted_correctly(self):
        """Profitable SELL entries increment wins; losses do not."""
        now_iso = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        with tempfile.TemporaryDirectory() as tmpdir:
            path = self._make_journal([
                {"type": "SELL", "sym": "SOL", "profit":  2.00, "ts": now_iso},
                {"type": "SELL", "sym": "SOL", "profit":  1.50, "ts": now_iso},
                {"type": "SELL", "sym": "SOL", "profit": -0.50, "ts": now_iso},
            ], tmpdir)
            perf = self._call_fn(path, window_hours=24)
        assert perf["SOL"]["trades"] == 3
        assert perf["SOL"]["wins"]   == 2

    def test_total_profit_sums_correctly(self):
        """total_profit sums all profit values including losses."""
        now_iso = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        with tempfile.TemporaryDirectory() as tmpdir:
            path = self._make_journal([
                {"type": "SELL", "sym": "XRP", "profit": 1.00, "ts": now_iso},
                {"type": "SELL", "sym": "XRP", "profit": 0.50, "ts": now_iso},
            ], tmpdir)
            perf = self._call_fn(path, window_hours=24)
        assert abs(perf["XRP"]["total_profit"] - 1.50) < 0.001

    def test_BUY_entries_are_ignored(self):
        """BUY journal entries must not be counted."""
        now_iso = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        with tempfile.TemporaryDirectory() as tmpdir:
            path = self._make_journal([
                {"type": "BUY",  "sym": "ADA", "profit": 0.0, "ts": now_iso},
                {"type": "SELL", "sym": "ADA", "profit": 1.2, "ts": now_iso},
            ], tmpdir)
            perf = self._call_fn(path, window_hours=24)
        assert perf["ADA"]["trades"] == 1, "Only SELL entries should count"

    def test_old_entries_outside_window_excluded(self):
        """Entries older than window_hours are excluded."""
        old_iso = "2020-01-01T00:00:00"
        now_iso = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        with tempfile.TemporaryDirectory() as tmpdir:
            path = self._make_journal([
                {"type": "SELL", "sym": "DOGE", "profit": 5.0, "ts": old_iso},
                {"type": "SELL", "sym": "DOGE", "profit": 1.0, "ts": now_iso},
            ], tmpdir)
            perf = self._call_fn(path, window_hours=2)
        assert perf["DOGE"]["trades"] == 1, "Only recent entry should count"

    def test_missing_journal_returns_empty(self):
        """Missing journal file must return {} silently."""
        import simplebot as sb
        orig = sb.JOURNAL_FILE
        sb.JOURNAL_FILE = "/tmp/does_not_exist_ever.jsonl"
        try:
            perf = sb.recent_trade_performance(window_hours=2)
        finally:
            sb.JOURNAL_FILE = orig
        assert perf == {}

    def test_source_uses_uppercase_SELL(self):
        """Verify the fix is present in source: filter must use 'SELL' not 'sell'."""
        # Find recent_trade_performance function and check the filter line
        fn_match = re.search(
            r'def recent_trade_performance.*?(?=\ndef |\Z)',
            _SOURCE, re.DOTALL
        )
        assert fn_match, "recent_trade_performance() not found in simplebot.py"
        fn_body = fn_match.group(0)
        assert '"SELL"' in fn_body or "'SELL'" in fn_body, (
            "recent_trade_performance() must filter with uppercase 'SELL' — bug not fixed in source")
        assert '"sell"' not in fn_body and "'sell'" not in fn_body, (
            "Lowercase 'sell' still present in recent_trade_performance() — bug not fully fixed")


# ═══════════════════════════════════════════════════════════════
#  SECTION 2 — APPROVED_TOKENS completeness
# ═══════════════════════════════════════════════════════════════

class TestApprovedTokensCompleteness:
    """
    BUG: AVAX, LINK, SUI added to TOKEN_SETTINGS in v4.5.1 but never added
    to APPROVED_TOKENS. TOKENS dict built from APPROVED_TOKENS so these three
    were never fetched or traded.
    FIX: added all three to APPROVED_TOKENS in v4.7.4.
    """

    def _extract_approved_tokens(self):
        """
        Parse APPROVED_TOKENS from simplebot.py source.

        Handles two forms:
          1. Legacy literal set: APPROVED_TOKENS = {"BTC", "ETH", "HBAR", ...}
          2. v4.9.4+ dynamic set: APPROVED_TOKENS = {"BTC", "ETH"} | set(TRADEABLE_SYMBOLS)
             In this case, read TRADEABLE_SYMBOLS from tokens_config at runtime.
        """
        m = re.search(r'APPROVED_TOKENS\s*=\s*\{([^}]+)\}', _SOURCE, re.DOTALL)
        assert m, "APPROVED_TOKENS not found in simplebot.py"
        # Check for the dynamic pattern (v4.9.4+)
        full_line = _SOURCE[m.start():_SOURCE.find('\n', m.end())]
        if 'TRADEABLE_SYMBOLS' in full_line:
            # Dynamic build: read TRADEABLE_SYMBOLS from tokens_config
            import tokens_config as tc
            return {"BTC", "ETH"} | set(tc.TRADEABLE_SYMBOLS)
        # Legacy: extract quoted tokens from literal set
        block = m.group(1)
        return set(re.findall(r'"([A-Z]+)"', block))

    def _extract_token_settings_keys(self):
        """Parse TOKEN_SETTINGS keys from source — find all 'SYM': { entries."""
        # Find start of TOKEN_SETTINGS block (not DEFAULT_TOKEN_SETTINGS)
        start = _SOURCE.find('\nTOKEN_SETTINGS = {')
        assert start != -1, "TOKEN_SETTINGS not found in simplebot.py"
        # Find end: the first lone '}' on its own line after the opening
        block_end = _SOURCE.find('\n}\n', start)
        if block_end == -1:
            block_end = _SOURCE.find('\n}\r\n', start)
        assert block_end != -1, "TOKEN_SETTINGS closing brace not found"
        block = _SOURCE[start:block_end]
        # Keys are lines like:  "SYM":   {
        return set(re.findall(r'"([A-Z]+)"\s*:\s*\{', block))

    def test_AVAX_in_approved_tokens(self):
        approved = self._extract_approved_tokens()
        assert "AVAX" in approved, "AVAX missing from APPROVED_TOKENS — never traded"

    def test_LINK_in_approved_tokens(self):
        approved = self._extract_approved_tokens()
        assert "LINK" in approved, "LINK missing from APPROVED_TOKENS — never traded"

    def test_SUI_in_approved_tokens(self):
        approved = self._extract_approved_tokens()
        assert "SUI" in approved, "SUI missing from APPROVED_TOKENS — never traded"

    def test_PENGU_in_approved_tokens(self):
        """PENGU was correctly added in v4.7.3 — regression guard."""
        approved = self._extract_approved_tokens()
        assert "PENGU" in approved, "PENGU missing from APPROVED_TOKENS"

    def test_all_token_settings_in_approved_tokens(self):
        """
        INVARIANT: every token in TOKEN_SETTINGS (except BTC/ETH analysis-only)
        must appear in APPROVED_TOKENS. Catches this exact class of bug automatically
        for any future token additions.
        """
        approved  = self._extract_approved_tokens()
        ts_keys   = self._extract_token_settings_keys()
        analysis  = {"BTC", "ETH"}   # never traded, intentionally excluded
        tradeable = ts_keys - analysis
        missing   = tradeable - approved
        assert not missing, (
            f"Tokens in TOKEN_SETTINGS but missing from APPROVED_TOKENS: {sorted(missing)}\n"
            f"These tokens have config but are NEVER traded. Add them to APPROVED_TOKENS.")

    def test_no_approved_token_missing_settings(self):
        """
        Reverse invariant: every token in APPROVED_TOKENS (except BTC/ETH)
        must have an entry in TOKEN_SETTINGS.
        """
        approved = self._extract_approved_tokens()
        ts_keys  = self._extract_token_settings_keys()
        analysis = {"BTC", "ETH"}
        missing  = (approved - analysis) - ts_keys
        assert not missing, (
            f"Tokens in APPROVED_TOKENS but missing from TOKEN_SETTINGS: {sorted(missing)}\n"
            f"These tokens will use DEFAULT_TOKEN_SETTINGS — likely an oversight.")

    def test_version_is_474(self):
        """BOT_VERSION must be at least 4.7.4."""
        m = re.search(r'BOT_VERSION = "(\d+)\.(\d+)\.(\d+)"', _SOURCE)
        assert m, "BOT_VERSION not found"
        major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3))
        assert (major, minor, patch) >= (4, 7, 4), (
            f"BOT_VERSION {major}.{minor}.{patch} < 4.7.4 — version not bumped")
