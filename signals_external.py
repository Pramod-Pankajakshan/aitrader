"""
signals_external.py — External market signals for SimpleBot
════════════════════════════════════════════════════════════

Four signal sources, each independently pluggable.
Each returns a standard dict so the bot can use them without caring
about the implementation details.

HOW TO PLUG IN:
  In simplebot.py, after fetching prices each cycle:

    from signals_external import get_all_signals, signal_summary

    # At startup or every N minutes:
    ext = get_all_signals()

    # Use in buy/sell decisions:
    if ext["funding"]["action"] == "avoid":
        return False, "funding rate overextended"
    if ext["oi"]["action"] == "caution":
        raise_entry_bar()
    if ext["market_cap"]["trend"] == "bear":
        reduce_deployment()

UPDATE FREQUENCIES (set the refresh interval per signal):
  funding_rates  — every 5 min  (rate itself updates every 8h but value drifts)
  open_interest  — every 5 min  (changes continuously)
  market_cap     — every 15 min (CoinGecko is slow, rate-limited)
  stablecoin     — every 60 min (moves over hours/days not minutes)

STATUS:
  All four return neutral/safe defaults until implemented.
  Each has an `enabled` flag — flip to True when ready to use live data.
"""

import time
import logging

log = logging.getLogger("simplebot")

# ── Master enable flags — flip each to True when implementing ────────────────
ENABLED = {
    "funding":    False,   # Binance futures funding rates
    "open_interest": False,   # Binance futures open interest
    "market_cap": False,   # CoinGecko total crypto market cap (TOTAL2)
    "stablecoin": False,   # Stablecoin supply changes (USDT/USDC)
}

# ── Cache — avoids hammering APIs every cycle ─────────────────────────────────
_cache: dict = {}
_cache_ttl = {
    "funding":       5 * 60,    # refresh every 5 minutes
    "open_interest": 5 * 60,    # refresh every 5 minutes
    "market_cap":   15 * 60,    # refresh every 15 minutes
    "stablecoin":   60 * 60,    # refresh every 60 minutes
}

def _is_fresh(key: str) -> bool:
    entry = _cache.get(key)
    if not entry:
        return False
    return time.time() - entry["fetched_at"] < _cache_ttl[key]


# ════════════════════════════════════════════════════════════════════════════════
#  1. FUNDING RATES
#  Source: Binance USDⓈ-M Futures — free, no auth needed
#  Endpoint: GET https://fapi.binance.com/fapi/v1/premiumIndex?symbol=BTCUSDT
#
#  What it tells you:
#    Positive funding = longs pay shorts = market leaning long (bullish sentiment)
#    Very high (+0.1%+) = longs OVEREXTENDED = dump likely, avoid buys
#    Negative funding = shorts pay longs = market oversold = bounce likely
#
#  Real-time: YES — check every 5 minutes.
#  ML candidate: YES after 4+ weeks of data (model can learn subtle patterns).
#
#  Pairs to check: BTCUSDT, ETHUSDT (these lead the market)
# ════════════════════════════════════════════════════════════════════════════════

FUNDING_PAIRS = ["BTCUSDT", "ETHUSDT"]

# Thresholds (annualised equivalent in comments):
#   0.01% per 8h = 10.95% APR — normal range
#   0.05% per 8h = 54.75% APR — longs getting expensive, caution
#   0.10% per 8h = 109.5% APR — overextended, expect squeeze / dump
#  -0.03% per 8h           — shorts overextended, bounce likely

FUNDING_THRESHOLDS = {
    "overheated_long":  0.05,    # % — avoid new buys above this
    "extreme_long":     0.10,    # % — strong avoid signal
    "oversold_short":  -0.03,    # % — potential bounce signal
}

def get_funding_rates() -> dict:
    """
    Fetch current funding rates for BTC and ETH futures.

    Returns:
        {
            "enabled": bool,
            "btc_rate": float,      # e.g. 0.0100 = 0.01% per 8h
            "eth_rate": float,
            "avg_rate": float,      # average of BTC + ETH
            "action":  str,         # "buy_boost" | "neutral" | "caution" | "avoid"
            "reason":  str,
        }
    """
    neutral = {
        "enabled": False, "btc_rate": 0.0, "eth_rate": 0.0,
        "avg_rate": 0.0, "action": "neutral", "reason": "disabled",
    }

    if not ENABLED["funding"]:
        return neutral

    if _is_fresh("funding"):
        return _cache["funding"]["data"]

    try:
        import requests
        BASE = "https://fapi.binance.com"
        rates = {}
        for pair in FUNDING_PAIRS:
            r = requests.get(f"{BASE}/fapi/v1/premiumIndex",
                             params={"symbol": pair}, timeout=5)
            r.raise_for_status()
            data = r.json()
            rates[pair] = float(data.get("lastFundingRate", 0)) * 100  # convert to %

        btc_rate = rates.get("BTCUSDT", 0.0)
        eth_rate = rates.get("ETHUSDT", 0.0)
        avg_rate = (btc_rate + eth_rate) / 2

        # Interpret
        if avg_rate >= FUNDING_THRESHOLDS["extreme_long"]:
            action = "avoid"
            reason = f"funding extremely high {avg_rate:.4f}% — longs overextended, dump risk"
        elif avg_rate >= FUNDING_THRESHOLDS["overheated_long"]:
            action = "caution"
            reason = f"funding elevated {avg_rate:.4f}% — raise entry bar"
        elif avg_rate <= FUNDING_THRESHOLDS["oversold_short"]:
            action = "buy_boost"
            reason = f"funding negative {avg_rate:.4f}% — shorts overextended, bounce likely"
        else:
            action = "neutral"
            reason = f"funding normal {avg_rate:.4f}%"

        result = {
            "enabled": True,
            "btc_rate": btc_rate,
            "eth_rate": eth_rate,
            "avg_rate": avg_rate,
            "action":   action,
            "reason":   reason,
        }
        _cache["funding"] = {"data": result, "fetched_at": time.time()}
        return result

    except Exception as e:
        log.warning(f"  ⚠️  Funding rate fetch failed: {e}")
        return neutral


# ════════════════════════════════════════════════════════════════════════════════
#  2. OPEN INTEREST
#  Source: Binance USDⓈ-M Futures — free, no auth needed
#  Endpoint: GET https://fapi.binance.com/fapi/v1/openInterest?symbol=BTCUSDT
#
#  What it tells you:
#    Rising OI + rising price  = strong trend, real buyers entering
#    Rising OI + falling price = short sellers piling in, bearish
#    Falling OI + any price    = positions closing, trend weakening
#    Sudden OI spike (+5%+)    = major liquidation cascade risk
#
#  Real-time: YES — check every 5 minutes.
#  ML candidate: YES — the OI/price divergence pattern is learnable.
#
#  Store previous OI to compute change: _prev_oi dict below.
# ════════════════════════════════════════════════════════════════════════════════

_prev_oi: dict = {}   # {"BTCUSDT": {"oi": float, "price": float, "ts": float}}

OI_SPIKE_PCT = 5.0    # % change in 5 min = cascade risk

def get_open_interest() -> dict:
    """
    Fetch current open interest for BTC and ETH futures.

    Returns:
        {
            "enabled": bool,
            "btc_oi":     float,    # in USD
            "eth_oi":     float,
            "btc_oi_chg": float,    # % change since last check
            "eth_oi_chg": float,
            "action":     str,      # "strong_trend" | "neutral" | "caution" | "cascade_risk"
            "reason":     str,
        }
    """
    neutral = {
        "enabled": False, "btc_oi": 0.0, "eth_oi": 0.0,
        "btc_oi_chg": 0.0, "eth_oi_chg": 0.0,
        "action": "neutral", "reason": "disabled",
    }

    if not ENABLED["open_interest"]:
        return neutral

    if _is_fresh("open_interest"):
        return _cache["open_interest"]["data"]

    try:
        import requests
        BASE = "https://fapi.binance.com"
        oi_data = {}
        for pair in ["BTCUSDT", "ETHUSDT"]:
            r = requests.get(f"{BASE}/fapi/v1/openInterest",
                             params={"symbol": pair}, timeout=5)
            r.raise_for_status()
            d = r.json()
            oi_data[pair] = float(d.get("openInterest", 0))

        btc_oi = oi_data.get("BTCUSDT", 0.0)
        eth_oi = oi_data.get("ETHUSDT", 0.0)

        def pct_chg(pair, current):
            prev = _prev_oi.get(pair, {}).get("oi", current)
            return (current - prev) / prev * 100 if prev > 0 else 0.0

        btc_chg = pct_chg("BTCUSDT", btc_oi)
        eth_chg = pct_chg("ETHUSDT", eth_oi)
        max_chg = max(abs(btc_chg), abs(eth_chg))

        # Update previous values
        _prev_oi["BTCUSDT"] = {"oi": btc_oi, "ts": time.time()}
        _prev_oi["ETHUSDT"] = {"oi": eth_oi, "ts": time.time()}

        if max_chg >= OI_SPIKE_PCT:
            action = "cascade_risk"
            reason = f"OI spike {max_chg:.1f}% in 5min — liquidation cascade risk"
        elif btc_chg > 2.0 or eth_chg > 2.0:
            action = "strong_trend"
            reason = f"OI rising BTC={btc_chg:+.1f}% ETH={eth_chg:+.1f}% — trend has real backing"
        elif btc_chg < -2.0 or eth_chg < -2.0:
            action = "caution"
            reason = f"OI falling BTC={btc_chg:+.1f}% ETH={eth_chg:+.1f}% — trend losing conviction"
        else:
            action = "neutral"
            reason = f"OI stable BTC={btc_chg:+.1f}% ETH={eth_chg:+.1f}%"

        result = {
            "enabled": True,
            "btc_oi": btc_oi, "eth_oi": eth_oi,
            "btc_oi_chg": btc_chg, "eth_oi_chg": eth_chg,
            "action": action, "reason": reason,
        }
        _cache["open_interest"] = {"data": result, "fetched_at": time.time()}
        return result

    except Exception as e:
        log.warning(f"  ⚠️  Open interest fetch failed: {e}")
        return neutral


# ════════════════════════════════════════════════════════════════════════════════
#  3. TOTAL CRYPTO MARKET CAP (TOTAL2 — excludes BTC)
#  Source: CoinGecko free API (no key needed, rate-limited to ~30 req/min)
#  Endpoint: GET https://api.coingecko.com/api/v3/global
#
#  What it tells you:
#    TOTAL2 rising  = altseason — money flowing into altcoins broadly
#    TOTAL2 falling = altcoins losing value even if BTC is stable
#    BTC dominance rising = money rotating INTO BTC, OUT of alts (bad for our tokens)
#    BTC dominance falling = altseason starting (good for our tokens)
#
#  Real-time: NO — update every 15 minutes maximum (CoinGecko rate limits).
#  ML candidate: YES — hourly TOTAL2 trend is a strong altseason predictor.
# ════════════════════════════════════════════════════════════════════════════════

_prev_market_cap: dict = {}

def get_market_cap() -> dict:
    """
    Fetch total crypto market cap and BTC dominance from CoinGecko.

    Returns:
        {
            "enabled":         bool,
            "total2_usd":      float,   # total altcoin market cap (excl BTC) in USD
            "btc_dominance":   float,   # BTC % of total market
            "total2_chg_pct":  float,   # % change since last check
            "dom_chg":         float,   # dominance change (positive = rotating to BTC)
            "trend":           str,     # "altseason" | "neutral" | "btc_dominance" | "bear"
            "action":          str,     # "boost" | "neutral" | "reduce"
            "reason":          str,
        }
    """
    neutral = {
        "enabled": False, "total2_usd": 0.0, "btc_dominance": 0.0,
        "total2_chg_pct": 0.0, "dom_chg": 0.0,
        "trend": "neutral", "action": "neutral", "reason": "disabled",
    }

    if not ENABLED["market_cap"]:
        return neutral

    if _is_fresh("market_cap"):
        return _cache["market_cap"]["data"]

    try:
        import requests
        r = requests.get("https://api.coingecko.com/api/v3/global", timeout=10)
        r.raise_for_status()
        data = r.json().get("data", {})

        total_mcap  = data.get("total_market_cap", {}).get("usd", 0)
        btc_dom     = data.get("market_cap_percentage", {}).get("btc", 50.0)
        btc_mcap    = total_mcap * btc_dom / 100
        total2_usd  = total_mcap - btc_mcap   # TOTAL2 = total minus BTC

        prev_t2  = _prev_market_cap.get("total2", total2_usd)
        prev_dom = _prev_market_cap.get("btc_dom", btc_dom)
        t2_chg   = (total2_usd - prev_t2) / prev_t2 * 100 if prev_t2 > 0 else 0.0
        dom_chg  = btc_dom - prev_dom

        _prev_market_cap["total2"] = total2_usd
        _prev_market_cap["btc_dom"] = btc_dom

        # Interpret
        if t2_chg > 1.0 and dom_chg < 0:
            trend  = "altseason"
            action = "boost"
            reason = f"TOTAL2 +{t2_chg:.1f}%, BTC dom falling {dom_chg:+.2f}% — altseason"
        elif dom_chg > 1.0:
            trend  = "btc_dominance"
            action = "reduce"
            reason = f"BTC dominance rising {dom_chg:+.2f}% — money rotating to BTC, reduce alt exposure"
        elif t2_chg < -1.5:
            trend  = "bear"
            action = "reduce"
            reason = f"TOTAL2 {t2_chg:.1f}% — broad altcoin sell-off"
        else:
            trend  = "neutral"
            action = "neutral"
            reason = f"TOTAL2 {t2_chg:+.1f}%, BTC dom {btc_dom:.1f}%"

        result = {
            "enabled": True,
            "total2_usd": total2_usd, "btc_dominance": btc_dom,
            "total2_chg_pct": t2_chg, "dom_chg": dom_chg,
            "trend": trend, "action": action, "reason": reason,
        }
        _cache["market_cap"] = {"data": result, "fetched_at": time.time()}
        return result

    except Exception as e:
        log.warning(f"  ⚠️  Market cap fetch failed: {e}")
        return neutral


# ════════════════════════════════════════════════════════════════════════════════
#  4. STABLECOIN SUPPLY CHANGES
#  Source: CoinGecko free API (USDT + USDC market cap as proxy for supply)
#  Endpoint: GET https://api.coingecko.com/api/v3/coins/tether
#            GET https://api.coingecko.com/api/v3/coins/usd-coin
#
#  What it tells you:
#    USDT/USDC supply growing = fresh money entering crypto (bullish, 24-48h lag)
#    USDT/USDC supply shrinking = money leaving crypto (bearish)
#    This is a SLOW signal — meaningful over days/weeks, not minutes.
#
#  Real-time: NO — update once per hour, use as background climate only.
#  ML candidate: YES — weekly stablecoin growth rate predicts 2-7 day altcoin moves.
#
#  Note: On-chain minting data (Etherscan) is more accurate but requires API key.
#        CoinGecko market cap is a reasonable free proxy.
# ════════════════════════════════════════════════════════════════════════════════

_prev_stable: dict = {}

def get_stablecoin_supply() -> dict:
    """
    Estimate stablecoin supply change from CoinGecko market caps (USDT + USDC).

    Returns:
        {
            "enabled":     bool,
            "usdt_mcap":   float,   # USDT market cap in USD
            "usdc_mcap":   float,
            "total_stable": float,  # USDT + USDC combined
            "chg_pct":     float,   # % change since last check
            "trend":       str,     # "inflow" | "neutral" | "outflow"
            "action":      str,     # "boost" | "neutral" | "caution"
            "reason":      str,
        }
    """
    neutral = {
        "enabled": False, "usdt_mcap": 0.0, "usdc_mcap": 0.0,
        "total_stable": 0.0, "chg_pct": 0.0,
        "trend": "neutral", "action": "neutral", "reason": "disabled",
    }

    if not ENABLED["stablecoin"]:
        return neutral

    if _is_fresh("stablecoin"):
        return _cache["stablecoin"]["data"]

    try:
        import requests
        mcaps = {}
        for coin_id, key in [("tether", "usdt"), ("usd-coin", "usdc")]:
            r = requests.get(
                f"https://api.coingecko.com/api/v3/coins/{coin_id}",
                params={"localization": "false", "tickers": "false",
                        "community_data": "false", "developer_data": "false"},
                timeout=10
            )
            r.raise_for_status()
            d = r.json()
            mcaps[key] = d.get("market_data", {}).get("market_cap", {}).get("usd", 0)

        usdt   = mcaps.get("usdt", 0.0)
        usdc   = mcaps.get("usdc", 0.0)
        total  = usdt + usdc
        prev   = _prev_stable.get("total", total)
        chg    = (total - prev) / prev * 100 if prev > 0 else 0.0
        _prev_stable["total"] = total

        if chg > 0.5:
            trend  = "inflow"
            action = "boost"
            reason = f"Stablecoin supply +{chg:.2f}% — fresh money entering crypto"
        elif chg < -0.5:
            trend  = "outflow"
            action = "caution"
            reason = f"Stablecoin supply {chg:.2f}% — money leaving crypto"
        else:
            trend  = "neutral"
            action = "neutral"
            reason = f"Stablecoin supply stable ({chg:+.2f}%)"

        result = {
            "enabled": True,
            "usdt_mcap": usdt, "usdc_mcap": usdc, "total_stable": total,
            "chg_pct": chg, "trend": trend, "action": action, "reason": reason,
        }
        _cache["stablecoin"] = {"data": result, "fetched_at": time.time()}
        return result

    except Exception as e:
        log.warning(f"  ⚠️  Stablecoin supply fetch failed: {e}")
        return neutral


# ════════════════════════════════════════════════════════════════════════════════
#  MASTER AGGREGATOR
# ════════════════════════════════════════════════════════════════════════════════

def get_all_signals() -> dict:
    """
    Fetch all enabled external signals in one call.
    Disabled signals return safe neutral defaults — no errors.

    Returns a flat dict the bot can pass around:
        ext = get_all_signals()
        ext["funding"]["action"]      → "neutral" | "caution" | "avoid" | "buy_boost"
        ext["oi"]["action"]           → "neutral" | "caution" | "strong_trend" | "cascade_risk"
        ext["market_cap"]["action"]   → "neutral" | "boost" | "reduce"
        ext["stablecoin"]["action"]   → "neutral" | "boost" | "caution"
    """
    return {
        "funding":    get_funding_rates(),
        "oi":         get_open_interest(),
        "market_cap": get_market_cap(),
        "stablecoin": get_stablecoin_supply(),
    }


def signal_summary(ext: dict) -> str:
    """One-line human-readable summary of all active signals for logging."""
    parts = []
    for key, label in [("funding", "Fund"), ("oi", "OI"),
                        ("market_cap", "Mkt"), ("stablecoin", "Stable")]:
        s = ext.get(key, {})
        if s.get("enabled"):
            parts.append(f"{label}={s.get('action','?')}")
    return "ExtSignals[" + " ".join(parts) + "]" if parts else "ExtSignals[all disabled]"


def apply_to_buy_decision(ext: dict, current_decision: bool, reason: str):
    """
    Take the current rule-based buy decision and apply external signal modifiers.

    Returns (decision: bool, reason: str)

    Precedence (highest to lowest):
      1. OI cascade risk       → block buy
      2. Funding avoid         → block buy
      3. Market cap reduce     → block buy
      4. Funding caution       → allow but log warning
      5. Stablecoin inflow     → boost (already decided to buy — no change needed)
      6. Market cap altseason  → boost (already decided to buy — no change needed)
    """
    if not current_decision:
        return False, reason   # already blocked — externals don't revive it

    f  = ext.get("funding",    {})
    oi = ext.get("oi",         {})
    mc = ext.get("market_cap", {})

    if oi.get("action") == "cascade_risk":
        return False, f"blocked: {oi['reason']}"
    if f.get("action") == "avoid":
        return False, f"blocked: {f['reason']}"
    if mc.get("action") == "reduce" and mc.get("trend") == "bear":
        return False, f"blocked: {mc['reason']}"
    if f.get("action") == "caution":
        reason = f"{reason} [caution: {f['reason']}]"

    return True, reason
