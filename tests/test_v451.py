"""
test_v451.py — v4.5.1 new token smoke tests (AVAX, LINK, SUI).

Verifies:
  - All 3 new symbols appear in simplebot TOKEN_SETTINGS
  - All required keys are present and sensibly valued
  - exchange_binance.py has all 3 symbols in PAIRS, QTY_DECIMALS,
    PRICE_DECIMALS, and MIN_ORDER_USD

Run:
  cd /Users/pramod/Documents/bot && python3 -m pytest tests/test_v451.py -v
"""
import sys, os, re
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

NEW_TOKENS = ["AVAX", "LINK", "SUI"]
BOT_DIR    = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ─────────────────────────── exchange_binance.py ─────────────────────────────

import exchange_binance as EX

class TestExchangeBinanceV451:

    def test_pairs_registered(self):
        """All 3 new tokens must appear in PAIRS."""
        for sym in NEW_TOKENS:
            assert sym in EX.PAIRS, f"{sym} missing from PAIRS"

    def test_pair_name_format(self):
        """Each pair name must follow <SYM>USD format."""
        for sym in NEW_TOKENS:
            pair = EX.PAIRS[sym]
            assert pair == f"{sym}USD", f"Expected {sym}USD, got {pair}"

    def test_qty_decimals_present(self):
        """All 3 pair names must be in QTY_DECIMALS."""
        for sym in NEW_TOKENS:
            pair = EX.PAIRS[sym]
            assert pair in EX.QTY_DECIMALS, f"{pair} missing from QTY_DECIMALS"

    def test_qty_decimals_non_negative(self):
        """QTY_DECIMALS must be 0 or positive integer."""
        for sym in NEW_TOKENS:
            pair = EX.PAIRS[sym]
            assert EX.QTY_DECIMALS[pair] >= 0

    def test_price_decimals_present(self):
        """All 3 pair names must be in PRICE_DECIMALS."""
        for sym in NEW_TOKENS:
            pair = EX.PAIRS[sym]
            assert pair in EX.PRICE_DECIMALS, f"{pair} missing from PRICE_DECIMALS"

    def test_min_order_usd_present(self):
        """All 3 pair names must be in MIN_ORDER_USD."""
        for sym in NEW_TOKENS:
            pair = EX.PAIRS[sym]
            assert pair in EX.MIN_ORDER_USD, f"{pair} missing from MIN_ORDER_USD"

    def test_min_order_usd_at_least_10(self):
        """Binance.US minimum is $10 notional."""
        for sym in NEW_TOKENS:
            pair = EX.PAIRS[sym]
            assert EX.MIN_ORDER_USD[pair] >= 10.0, f"{pair} MIN_ORDER_USD < $10"


# ─────────────────────────── simplebot TOKEN_SETTINGS ────────────────────────

class TestTokenSettingsV451:
    """New tokens are registered with valid settings in simplebot.py."""

    # Read TOKEN_SETTINGS by parsing the file (avoids importing simplebot)
    _path = os.path.join(BOT_DIR, "simplebot.py")
    with open(_path) as _f:
        _content = _f.read()

    def _get_token_settings(self):
        """Import signals safely to get TOKEN_SETTINGS via source parse."""
        # Extract TOKEN_SETTINGS block as a quick source check
        content = self._content
        for sym in NEW_TOKENS:
            assert f'"{sym}"' in content, f"{sym} not found anywhere in simplebot.py"
        return True

    def test_all_tokens_present_in_source(self):
        """All 3 new tokens appear in simplebot.py source."""
        for sym in NEW_TOKENS:
            assert f'"{sym}"' in self._content, f"{sym} missing from simplebot.py"

    def test_token_settings_keys(self):
        """Each new token line contains all required keys."""
        required_keys = ["buy_dip", "sell_pct", "rsi_buy", "rsi_sell", "trade_usd"]
        for sym in NEW_TOKENS:
            # Find the line(s) containing this token in TOKEN_SETTINGS
            pattern = rf'"{sym}".*\{{[^}}]+\}}'
            m = re.search(pattern, self._content)
            assert m, f'Could not find TOKEN_SETTINGS entry for "{sym}"'
            entry = m.group(0)
            for key in required_keys:
                assert key in entry, f'"{sym}" TOKEN_SETTINGS missing key: {key}'

    def test_sell_pct_reasonable(self):
        """sell_pct should be between 1.5 and 6.0 (sanity check)."""
        for sym in NEW_TOKENS:
            pattern = rf'"{sym}".*?"sell_pct":\s*([\d.]+)'
            m = re.search(pattern, self._content)
            assert m, f"sell_pct not found for {sym}"
            val = float(m.group(1))
            assert 1.5 <= val <= 6.0, f"{sym} sell_pct={val} out of range [1.5, 6.0]"

    def test_trade_usd_positive(self):
        """trade_usd must be > 0 (tokens are tradeable, not analysis-only)."""
        for sym in NEW_TOKENS:
            pattern = rf'"{sym}".*?"trade_usd":\s*([\d.]+)'
            m = re.search(pattern, self._content)
            assert m, f"trade_usd not found for {sym}"
            val = float(m.group(1))
            assert val > 0, f"{sym} trade_usd={val} — should be > 0 for a live token"

    def test_rsi_buy_below_rsi_sell(self):
        """rsi_buy must be strictly below rsi_sell."""
        for sym in NEW_TOKENS:
            buy_m  = re.search(rf'"{sym}".*?"rsi_buy":\s*(\d+)', self._content)
            sell_m = re.search(rf'"{sym}".*?"rsi_sell":\s*(\d+)', self._content)
            assert buy_m and sell_m, f"rsi_buy/rsi_sell not found for {sym}"
            assert int(buy_m.group(1)) < int(sell_m.group(1)), (
                f"{sym} rsi_buy must be < rsi_sell"
            )

    def test_version_is_451(self):
        """BOT_VERSION bumped to at least 4.5.1 (may be higher in later versions)."""
        import re
        m = re.search(r'BOT_VERSION = "(\d+)\.(\d+)\.(\d+)"', self._content)
        assert m, "BOT_VERSION not found in simplebot.py"
        major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3))
        assert (major, minor, patch) >= (4, 5, 1), "BOT_VERSION must be 4.5.1 or higher"
