"""
test_token_decimals.py — v4.9.7
Verify TOKEN_DATA decimal values match Binance.US exchange filters.
Decimals verified 2026-08-30 via Binance.US public exchangeInfo API.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["SIMPLEBOT_TEST_MODE"] = "1"

import pytest
from tokens_config import TOKEN_DATA


# Ground truth from Binance.US API 2026-08-30
VERIFIED = {
    # Tier 2 extended (previously unverified)
    "FTM":  (0, 4),
    # AAVE removed v4.4.2 — zero volume on Binance.US
    "LDO":  (2, 3),
    # GRT removed v4.4.2 — zero volume on Binance.US
    # FIL removed v4.4.2 — zero volume on Binance.US
    # ETC removed v4.4.2 — zero volume on Binance.US
    "FLOW": (2, 3),
    "KAVA": (1, 3),
    # Tier 1 spot-check
    "HBAR": (0, 5),
    "ALGO": (0, 3),
    # Tier 2 spot-check
    "ADA":  (0, 4),
    "SOL":  (2, 2),
    "XRP":  (0, 4),
}


@pytest.mark.parametrize("sym,expected", VERIFIED.items())
def test_token_decimals(sym, expected):
    """TOKEN_DATA qty_dec and price_dec must match Binance.US exchange filters."""
    assert sym in TOKEN_DATA, f"{sym} missing from TOKEN_DATA"
    entry = TOKEN_DATA[sym]
    qty_dec, price_dec = entry[2], entry[3]
    assert (qty_dec, price_dec) == expected, (
        f"{sym}: TOKEN_DATA has ({qty_dec},{price_dec}), "
        f"Binance.US requires {expected}"
    )


def test_xtz_not_in_tokens_txt():
    """XTZ is not on Binance.US — must not appear in tokens.txt."""
    tokens_txt = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tokens.txt")
    with open(tokens_txt) as f:
        content = f.read()
    active_lines = [l for l in content.splitlines()
                    if not l.strip().startswith("#") and "XTZ" in l]
    assert not active_lines, f"XTZ found in active (non-comment) line of tokens.txt: {active_lines}"


def test_tier2_extended_all_in_token_data():
    """Active Tier 2 extended tokens exist in TOKEN_DATA (excludes dead tokens removed v4.4.2)."""
    for sym in ["FTM", "LDO", "FLOW", "KAVA"]:
        assert sym in TOKEN_DATA, f"{sym} missing from TOKEN_DATA"


def test_dead_tokens_removed_from_token_data():
    """Tokens removed v4.4.2 (zero volume / not found on Binance.US) must NOT be tradeable."""
    from tokens_config import TRADEABLE_SYMBOLS
    dead = ["INJ", "STX", "AAVE", "GRT", "FIL", "ETC"]
    for sym in dead:
        assert sym not in TRADEABLE_SYMBOLS, f"{sym} should have been removed but is still tradeable"
