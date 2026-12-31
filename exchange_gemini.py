"""
exchange_gemini.py — Gemini API adapter for simplebot
All Gemini-specific API calls live here. simplebot.py calls the
generic interface: get_all_prices(), get_balances(), place_buy(), place_sell()
"""

import hmac
import hashlib
import base64
import math
import time
import requests

# ── Gemini API base ───────────────────────────────────────────
BASE_URL = "https://api.gemini.com"

# Pair names used by Gemini
PAIRS = {
    "BTC":  "btcusd",
    "ETH":  "ethusd",
    "XRP":  "xrpusd",
    "SOL":  "solusd",
    "DOGE": "dogeusd",
    "ADA":  "adausd",
    "XLM":  "xlmusd",
    "HBAR": "hbarusd",
}

# Quantity precision — always floor (never oversell)
QTY_DECIMALS = {
    "btcusd":  6,
    "ethusd":  6,
    "xrpusd":  6,
    "solusd":  6,
    "dogeusd": 2,   # Gemini rejects DOGE beyond 2dp
}

# Price precision — Gemini rejects too many decimal places
PRICE_DECIMALS = {
    "btcusd":  2,   # $63,756.43
    "ethusd":  2,   # $1,865.26
    "xrpusd":  5,   # $1.08598
    "solusd":  2,   # $73.54
    "dogeusd": 6,   # $0.070234
}

# Minimum order sizes (USD)
MIN_ORDER_USD = {
    "btcusd":  5.0,
    "ethusd":  5.0,
    "xrpusd":  5.0,
    "solusd":  5.0,
    "dogeusd": 5.0,
}

_api_key    = None
_api_secret = None

def init(api_key, api_secret):
    global _api_key, _api_secret
    _api_key    = api_key
    _api_secret = api_secret

def name():
    return "GEMINI"

def pair(symbol):
    """Convert symbol to Gemini pair name: XRP → xrpusd"""
    return PAIRS.get(symbol.upper(), f"{symbol.lower()}usd")

def symbol_from_pair(p):
    """Convert pair back to symbol: xrpusd → XRP"""
    reverse = {v: k for k, v in PAIRS.items()}
    return reverse.get(p.lower(), p.replace("usd","").upper())

def _public(endpoint):
    r = requests.get(BASE_URL + endpoint, timeout=10)
    r.raise_for_status()
    return r.json()

def _private(endpoint, payload={}):
    payload["request"] = endpoint
    payload["nonce"]   = str(int(time.time() * 1000))
    encoded = base64.b64encode(json_dumps(payload).encode()).decode()
    sig     = hmac.new(_api_secret.encode(), encoded.encode(), hashlib.sha384).hexdigest()
    headers = {
        "Content-Type":       "text/plain",
        "X-GEMINI-APIKEY":    _api_key,
        "X-GEMINI-PAYLOAD":   encoded,
        "X-GEMINI-SIGNATURE": sig,
        "Cache-Control":      "no-cache",
    }
    r = requests.post(BASE_URL + endpoint, headers=headers, timeout=10)
    r.raise_for_status()
    return r.json()

def json_dumps(obj):
    import json
    return json.dumps(obj)

# ── Price feed ────────────────────────────────────────────────
def get_all_prices(tokens):
    """
    Returns {pair: price} for all tokens.
    tokens = {"BTC": "btcusd", "ETH": "ethusd", ...}
    """
    try:
        data   = _public("/v1/pricefeed")
        result = {}
        for item in data:
            p     = item["pair"].lower()
            price = float(item["price"])
            result[p] = price
        return result
    except Exception:
        # Fallback: individual calls
        result = {}
        for sym, p in tokens.items():
            try:
                r = requests.get(f"{BASE_URL}/v1/pubticker/{p}", timeout=5)
                r.raise_for_status()
                result[p] = float(r.json()["last"])
            except Exception:
                pass
        return result

# ── Historical candles ───────────────────────────────────────
def get_klines(symbol, interval="1m", limit=100, with_volume=False):
    """
    Fetch historical closing prices for a symbol.
    symbol: Gemini pair e.g. "btcusd"
    Returns list of closing prices (floats), oldest first.
    If with_volume=True, returns list of (close, volume) tuples.
    """
    try:
        # Gemini candles: /v1/candles/{symbol}/{interval}
        # interval options: 1m, 5m, 15m, 30m, 1hr, 6hr, 1day
        data = _public(f"/v1/candles/{symbol.lower()}/1m")
        # Returns [[time, open, high, low, close, volume], ...] newest first
        data = list(reversed(data))[-limit:]
        if with_volume:
            return [(float(c[4]), float(c[5])) for c in data]
        return [float(c[4]) for c in data]
    except Exception:
        return []

# ── Balances ──────────────────────────────────────────────────
def get_balances():
    """Returns {currency: available_amount}"""
    data   = _private("/v1/balances")
    result = {}
    for item in data:
        result[item["currency"]] = float(item["available"])
    return result

# ── Precision helpers ─────────────────────────────────────────
def fmt_qty(pair_name, raw_qty):
    """Floor quantity to correct decimal places for this pair."""
    dec    = QTY_DECIMALS.get(pair_name.lower(), 6)
    factor = 10 ** dec
    return math.floor(raw_qty * factor) / factor

def fmt_price(pair_name, raw_price):
    """Format price to correct decimal places — Gemini rejects too many."""
    dec = PRICE_DECIMALS.get(pair_name.lower(), 5)
    return f"{raw_price:.{dec}f}"

def min_order_usd(pair_name):
    return MIN_ORDER_USD.get(pair_name.lower(), 5.0)

# ── Orders ────────────────────────────────────────────────────
def _place_order(payload, label, retries=3, delay=2):
    """Place with retry on network errors. HTTP errors are not retried."""
    import json
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            return _private("/v1/order/new", payload)
        except requests.exceptions.HTTPError as e:
            try:
                body = e.response.json().get("reason", e.response.text)
            except Exception:
                body = getattr(e.response, "text", str(e))
            safe = {k: v for k, v in payload.items() if k != "nonce"}
            raise RuntimeError(f"Gemini rejected {label} [{e.response.status_code}]: {body} | payload={safe}")
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
            last_err = e
            if attempt < retries:
                time.sleep(delay)
        except Exception:
            raise
    raise last_err

def place_buy(pair_name, usd_amount, price, market=False):
    """Place a buy order. Returns order dict."""
    qty = fmt_qty(pair_name, usd_amount / price)
    if qty <= 0:
        raise ValueError(f"Buy qty=0 for {pair_name} usd={usd_amount:.2f} price={price}")
    if market:
        payload = {
            "symbol": pair_name,
            "amount": str(qty),
            "side":   "buy",
            "type":   "exchange market",
        }
    else:
        payload = {
            "symbol":  pair_name,
            "amount":  str(qty),
            "price":   fmt_price(pair_name, price * 1.005),
            "side":    "buy",
            "type":    "exchange limit",
            "options": ["immediate-or-cancel"],
        }
    result = _place_order(payload, f"BUY {pair_name}")
    executed = float(result.get("executed_amount", qty))
    return {"qty": executed, "price": price, "raw": result}

def place_sell(pair_name, qty, price, market=False):
    """Place a sell order. Returns order dict."""
    qty = fmt_qty(pair_name, qty)
    if qty <= 0:
        raise ValueError(f"Sell qty=0 for {pair_name} after precision rounding")
    if market:
        payload = {
            "symbol": pair_name,
            "amount": str(qty),
            "side":   "sell",
            "type":   "exchange market",
        }
    else:
        payload = {
            "symbol":  pair_name,
            "amount":  str(qty),
            "price":   fmt_price(pair_name, price * 0.995),
            "side":    "sell",
            "type":    "exchange limit",
            "options": ["immediate-or-cancel"],
        }
    result = _place_order(payload, f"SELL {pair_name}")
    return {"qty": qty, "price": price, "raw": result}
