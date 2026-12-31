"""
tokens_config.py — Single source of truth for token registry
═════════════════════════════════════════════════════════════
To add a new token:
  1. Add its symbol to tokens.txt  (comma-separated, comments with #)
  2. Add its data row to TOKEN_DATA below
  3. Add its settings to TOKEN_SETTINGS in simplebot.py (sell_pct, rsi, trade_usd)
  4. Restart bot — tokens.txt is read at startup, no code change needed

exchange_binance.py and simplebot.py now import from here.
Phase 2 migration: COMPLETE.

TOKEN_DATA columns:
  (binance_pair, kraken_pair, qty_dec, price_dec, ml_buy_thr, ml_sell_thr)

ml_buy_thr / ml_sell_thr:
  The % move used to label a candle BUY or SELL during model training.
"""

import os

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))

# ── Per-token data ────────────────────────────────────────────────────────────
# sym: (binance_pair, kraken_pair, qty_dec, price_dec, ml_buy_thr, ml_sell_thr)
TOKEN_DATA = {
    # ── Analysis-only (market context — never traded) ─────────────────────────
    "BTC":    ("BTCUSD",    "XBTUSD",    6, 2, 0.8,  0.6),
    "ETH":    ("ETHUSD",    "ETHUSD",    3, 2, 1.0,  0.7),

    # ── Tier 1 — top oscillators (verified Binance.US) ───────────────────────
    "HBAR":   ("HBARUSD",   "HBARUSD",   0, 5, 1.5,  1.0),
    "THETA":  ("THETAUSD",  "THETAUSD",  2, 3, 2.0,  1.2),
    "FET":    ("FETUSD",    "FETUSD",    2, 3, 2.0,  1.2),
    "UNI":    ("UNIUSD",    "UNIUSD",    2, 3, 2.0,  1.2),
    "NEAR":   ("NEARUSD",   "NEARUSD",   2, 3, 2.0,  1.2),
    "ATOM":   ("ATOMUSD",   "ATOMUSD",   2, 3, 2.0,  1.2),
    "RENDER": ("RENDERUSD", "RENDERUSD", 2, 3, 1.8,  1.0),
    "ALGO":   ("ALGOUSD",   "ALGOUSD",   0, 3, 2.5,  1.5),
    "APT":    ("APTUSD",    "APTUSD",    2, 3, 2.0,  1.2),  # new v4.9.4
    # INJ removed v4.4.2 — pair not found on Binance.US (realtime health check)
    # STX removed v4.4.2 — pair not found on Binance.US (realtime health check)

    # ── Tier 2 — solid mid-range (verified Binance.US) ───────────────────────
    "ADA":    ("ADAUSD",    "ADAUSD",    0, 4, 1.5,  1.0),
    "XLM":    ("XLMUSD",    "XLMUSD",    0, 5, 1.5,  1.0),
    "SOL":    ("SOLUSD",    "SOLUSD",    2, 2, 1.2,  0.8),
    "DOGE":   ("DOGEUSD",   "XDGUSD",    0, 5, 1.5,  1.0),
    "AVAX":   ("AVAXUSD",   "AVAXUSD",   2, 2, 1.8,  1.0),
    "LINK":   ("LINKUSD",   "LINKUSD",   2, 3, 1.5,  1.0),
    "SUI":    ("SUIUSD",    "SUIUSD",    1, 4, 2.0,  1.2),

    # ── Tier 3 — lower priority (verified Binance.US) ────────────────────────
    "XRP":    ("XRPUSD",    "XRPUSD",    0, 4, 1.2,  0.8),
    "DOT":    ("DOTUSD",    "DOTUSD",    2, 3, 1.5,  1.0),
    "LTC":    ("LTCUSD",    "LTCUSD",    3, 2, 1.5,  1.0),
    "ICP":    ("ICPUSD",    "ICPUSD",    2, 3, 2.0,  1.2),

    # ── Tier 2 extended — decimals verified against Binance.US API v4.9.7 ────────
    "FTM":    ("FTMUSD",    "FTMUSD",    0, 4, 2.0,  1.2),  # verified v4.9.7
    # AAVE removed v4.4.2 — zero volume on Binance.US (realtime health check)
    "LDO":    ("LDOUSD",    "LDOUSD",    2, 3, 2.0,  1.2),  # verified v4.9.7 (was 0,4)
    # GRT removed v4.4.2 — zero volume on Binance.US (realtime health check)
    # FIL removed v4.4.2 — zero volume on Binance.US (realtime health check)
    # ETC removed v4.4.2 — zero volume on Binance.US (realtime health check)
    "FLOW":   ("FLOWUSD",   "FLOWUSD",   2, 3, 2.0,  1.2),  # verified v4.9.7 (was 2,4)
    "KAVA":   ("KAVAUSD",   "KAVAUSD",   1, 3, 2.0,  1.2),  # verified v4.9.7 (was 0,4)
    # XTZ — not available on Binance.US (confirmed v4.9.7) — kept for Kraken/backtest only
    "XTZ":    ("XTZUSD",    "XTZUSD",    0, 4, 2.0,  1.2),  # NOT on Binance.US — do not add to tokens.txt

    # ── Tier 2 new — added v5.2.0 (top-25 market cap, USD pair confirmed) ──────
    "TRX":    ("TRXUSD",    "TRXUSD",    0, 5, 1.2,  0.8),   # Tron #8 mktcap
    "BCH":    ("BCHUSD",    "BCHUSD",    3, 2, 1.5,  1.0),   # Bitcoin Cash #18
    "HYPE":   ("HYPEUSD",   "HYPEUSD",   2, 3, 2.0,  1.2),   # Hyperliquid #10
    "SEI":    ("SEIUSD",    "SEIUSD",    0, 5, 2.0,  1.2),   # Sei Network

    # ── Tier 3 extended — added v5.2.0 ──────────────────────────────────────
    "AMP":    ("AMPUSD",    "AMPUSD",    0, 6, 2.5,  1.5),   # Amp token

    # ── Penny / meme ──────────────────────────────────────────────────────────
    # PENGU trades vs USDT on Binance.US (no USD pair) — override in exchange
    "PENGU":  ("PENGUUSDT", "PENGUUSD",  0, 6, 1.5,  1.0),
    # BONK — Solana meme coin, high volatility, whole-number quantities
    "BONK":   ("BONKUSD",   "BONKUSD",   0, 8, 2.5,  1.5),   # added v5.2.0
}

# Tokens that are always analysis-only (tracked for market context, never traded)
ANALYSIS_ONLY = {"BTC", "ETH"}


def _load_tokens_txt():
    """
    Read tokens.txt and return list of tradeable symbols.
    Lines starting with # are ignored. Symbols are comma-separated,
    may span multiple lines. BTC/ETH filtered out defensively.
    """
    path = os.path.join(_THIS_DIR, "tokens.txt")
    symbols = []
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            for sym in line.split(","):
                sym = sym.strip().upper()
                if sym:
                    symbols.append(sym)
    return [s for s in symbols if s not in ANALYSIS_ONLY]


# ── Module-level exports ──────────────────────────────────────────────────────

TRADEABLE_SYMBOLS  = _load_tokens_txt()           # order from tokens.txt
ALL_SYMBOLS        = ["BTC", "ETH"] + TRADEABLE_SYMBOLS
TOKEN_REGISTRY     = {sym: TOKEN_DATA[sym] for sym in ALL_SYMBOLS if sym in TOKEN_DATA}

# ── Convenience accessors ─────────────────────────────────────────────────────

def binance_pair(sym):      return TOKEN_DATA[sym][0]
def kraken_pair(sym):       return TOKEN_DATA[sym][1]
def qty_decimals(sym):      return TOKEN_DATA[sym][2]
def price_decimals(sym):    return TOKEN_DATA[sym][3]
def ml_buy_threshold(sym):  return TOKEN_DATA[sym][4]
def ml_sell_threshold(sym): return TOKEN_DATA[sym][5]

# Kraken TOKENS dict — used by train_model.py and backtest.py
KRAKEN_TOKENS = {sym: v[1] for sym, v in TOKEN_REGISTRY.items()}

# ML label thresholds dict — used by train_model.py
ML_THRESHOLDS = {
    sym: {"buy": v[4], "sell": v[5]}
    for sym, v in TOKEN_REGISTRY.items()
}


def missing_from_token_data():
    """Returns symbols in tokens.txt that have no TOKEN_DATA entry (config error)."""
    return [s for s in TRADEABLE_SYMBOLS if s not in TOKEN_DATA]
