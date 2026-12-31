"""
exchange_binance.py — Binance.US API adapter for simplebot
Same interface as exchange_gemini.py — simplebot.py calls identically.

Binance.US base URL : https://api.binance.us
Auth               : HMAC-SHA256, timestamp + signature as query params
Header             : X-MBX-APIKEY

Token data (pairs, qty/price decimals) is now auto-built from tokens_config.TOKEN_REGISTRY.
To add a new token: update tokens.txt and tokens_config.TOKEN_DATA only.
"""

import hmac
import hashlib
import math
import time
import requests
import urllib.parse

from tokens_config import TOKEN_REGISTRY

BASE_URL = "https://api.binance.us"

# ── Auto-built from TOKEN_REGISTRY ────────────────────────────────────────────
# sym → binance_pair  (e.g. "XRP" → "XRPUSD")
PAIRS = {sym: v[0] for sym, v in TOKEN_REGISTRY.items()}

# binance_pair → qty decimal places  (e.g. "XRPUSD" → 0)
QTY_DECIMALS = {v[0]: v[2] for sym, v in TOKEN_REGISTRY.items()}

# binance_pair → price decimal places  (e.g. "XRPUSD" → 4)
PRICE_DECIMALS = {v[0]: v[3] for sym, v in TOKEN_REGISTRY.items()}

# Minimum order sizes (USD notional) — default $10, exceptions listed below
_MIN_ORDER_OVERRIDES = {
    "LTCUSD": 25.0,    # Binance.US rejects LTC below $25 (v4.8.5)
}
MIN_ORDER_USD = {v[0]: _MIN_ORDER_OVERRIDES.get(v[0], 10.0)
                 for sym, v in TOKEN_REGISTRY.items()}

# ─────────────────────────────────────────────────────────────────────────────

_api_key    = None
_api_secret = None

def init(api_key, api_secret):
    global _api_key, _api_secret
    _api_key    = api_key
    _api_secret = api_secret

def name():
    return "BINANCE.US"

def pair(symbol):
    """Convert symbol to Binance.US pair: XRP → XRPUSD"""
    return PAIRS.get(symbol.upper(), f"{symbol.upper()}USD")

def symbol_from_pair(p):
    """Convert pair back to symbol: XRPUSD → XRP"""
    reverse = {v: k for k, v in PAIRS.items()}
    return reverse.get(p.upper(), p.replace("USD","").upper())

# ── Auth helpers ──────────────────────────────────────────────
def _sign(params):
    query = urllib.parse.urlencode(params)
    return hmac.new(_api_secret.encode(), query.encode(), hashlib.sha256).hexdigest()

def _headers():
    return {"X-MBX-APIKEY": _api_key}

def _public_get(endpoint, params=None):
    r = requests.get(BASE_URL + endpoint, params=params, timeout=10)
    r.raise_for_status()
    return r.json()

def _private_get(endpoint, params=None):
    if params is None:
        params = {}
    params["timestamp"] = int(time.time() * 1000)
    params["signature"] = _sign(params)
    r = requests.get(BASE_URL + endpoint, params=params,
                     headers=_headers(), timeout=10)
    r.raise_for_status()
    return r.json()

def _private_post(endpoint, params):
    params["timestamp"] = int(time.time() * 1000)
    params["signature"] = _sign(params)
    r = requests.post(BASE_URL + endpoint, params=params,
                      headers=_headers(), timeout=10)
    r.raise_for_status()
    return r.json()

def _private_delete(endpoint, params):
    params["timestamp"] = int(time.time() * 1000)
    params["signature"] = _sign(params)
    r = requests.delete(BASE_URL + endpoint, params=params,
                        headers=_headers(), timeout=10)
    r.raise_for_status()
    return r.json()

# ── Price feed ────────────────────────────────────────────────
def get_all_prices(tokens):
    """
    Returns {pair: price} for all tokens.
    tokens = {"BTC": "BTCUSD", "ETH": "ETHUSD", ...}
    """
    try:
        data   = _public_get("/api/v3/ticker/price")
        lookup = {item["symbol"]: float(item["price"]) for item in data}
        result = {}
        for sym, p in tokens.items():
            bn_pair = PAIRS.get(sym.upper(), f"{sym.upper()}USD")
            price   = lookup.get(bn_pair, 0.0)
            if price:
                result[p] = price
        return result
    except Exception:
        result = {}
        for sym, p in tokens.items():
            try:
                bn_pair = PAIRS.get(sym.upper(), f"{sym.upper()}USD")
                data    = _public_get("/api/v3/ticker/price", {"symbol": bn_pair})
                result[p] = float(data["price"])
            except Exception:
                pass
        return result

# ── Historical candles ───────────────────────────────────────
def get_klines(symbol, interval="1m", limit=100, with_volume=False):
    """
    Fetch historical candle data for a symbol.
    symbol: Binance.US pair e.g. "BTCUSD"
    Returns list of closing prices (floats) by default.
    If with_volume=True, returns list of (close, volume) tuples.
    """
    try:
        bn_pair = symbol.upper()
        data = _public_get("/api/v3/klines", {
            "symbol":   bn_pair,
            "interval": interval,
            "limit":    limit,
        })
        if not data or not isinstance(data, list):
            print(f"[exchange_binance] get_klines {bn_pair}: unexpected response: {str(data)[:120]}")
            return []
        if with_volume:
            return [(float(candle[4]), float(candle[5])) for candle in data]
        return [float(candle[4]) for candle in data]
    except Exception as e:
        print(f"[exchange_binance] get_klines {symbol} failed: {e}")
        return []

# ── Balances ──────────────────────────────────────────────────
def get_balances():
    """Returns {currency: free_amount}"""
    data   = _private_get("/api/v3/account")
    result = {}
    for item in data.get("balances", []):
        free = float(item["free"])
        if free > 0:
            result[item["asset"]] = free
    return result

# ── Precision helpers ─────────────────────────────────────────
def fmt_qty(pair_name, raw_qty):
    """Floor quantity to correct decimal places for this pair."""
    dec    = QTY_DECIMALS.get(pair_name.upper(), 2)
    factor = 10 ** dec
    return math.floor(raw_qty * factor) / factor

def fmt_price(pair_name, raw_price):
    """Format price string for Binance.US."""
    dec = PRICE_DECIMALS.get(pair_name.upper(), 4)
    return f"{raw_price:.{dec}f}"

def min_order_usd(pair_name):
    return MIN_ORDER_USD.get(pair_name.upper(), 10.0)

# ── Orders ────────────────────────────────────────────────────
def _place_order(params, label, retries=3, delay=2):
    """Place with retry on network errors."""
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            return _private_post("/api/v3/order", params.copy())
        except requests.exceptions.HTTPError as e:
            try:
                body = e.response.json()
            except Exception:
                body = e.response.text
            raise RuntimeError(
                f"Binance.US rejected {label} [{e.response.status_code}]: {body}"
            )
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
            last_err = e
            if attempt < retries:
                time.sleep(delay)
        except Exception:
            raise
    raise last_err

def place_buy(pair_name, usd_amount, price, market=False):
    """Place a buy order. Returns {qty, price, raw}."""
    bn_pair = pair_name.upper()
    qty     = fmt_qty(bn_pair, usd_amount / price)
    if qty <= 0:
        raise ValueError(f"Buy qty=0 for {bn_pair} usd={usd_amount:.2f} price={price}")
    if market:
        params = {
            "symbol":   bn_pair,
            "side":     "BUY",
            "type":     "MARKET",
            "quantity": str(qty),
        }
    else:
        params = {
            "symbol":      bn_pair,
            "side":        "BUY",
            "type":        "LIMIT",
            "timeInForce": "IOC",
            "quantity":    str(qty),
            "price":       fmt_price(bn_pair, price * 1.005),
        }
    result   = _place_order(params, f"BUY {bn_pair}")
    executed = float(result.get("executedQty", qty))
    return {"qty": executed, "price": price, "raw": result}

def place_sell(pair_name, qty, price, market=False):
    """Place a sell order. Returns {qty, price, raw}."""
    bn_pair = pair_name.upper()
    qty     = fmt_qty(bn_pair, qty)
    if qty <= 0:
        raise ValueError(f"Sell qty=0 for {bn_pair} after precision rounding")
    if market:
        params = {
            "symbol":   bn_pair,
            "side":     "SELL",
            "type":     "MARKET",
            "quantity": str(qty),
        }
    else:
        params = {
            "symbol":      bn_pair,
            "side":        "SELL",
            "type":        "LIMIT",
            "timeInForce": "IOC",
            "quantity":    str(qty),
            "price":       fmt_price(bn_pair, price * 0.995),
        }
    result = _place_order(params, f"SELL {bn_pair}")
    return {"qty": qty, "price": price, "raw": result}
