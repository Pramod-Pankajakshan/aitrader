import base64
import hashlib
import hmac
import json
import time

import requests

from .base import BaseExchange

BASE_URL = "https://api.gemini.com"

PAIRS = {
    "BTC":  "btcusd",
    "ETH":  "ethusd",
    "SOL":  "solusd",
    "XRP":  "xrpusd",
    "ADA":  "adausd",
    "AVAX": "avaxusd",
    "DOGE": "dogeusd",
    "DOT":  "dotusd",
    "LINK": "linkusd",
    "LTC":  "ltcusd",
    "MATIC": "maticusd",
    "UNI":  "uniusd",
}

QTY_DECIMALS = {
    "btcusd":   6,
    "ethusd":   6,
    "solusd":   6,
    "xrpusd":   6,
    "adausd":   6,
    "avaxusd":  6,
    "dogeusd":  0,
    "dotusd":   6,
    "linkusd":  6,
    "ltcusd":   6,
    "maticusd": 6,
    "uniusd":   6,
}

PRICE_DECIMALS = {
    "btcusd":   2,
    "ethusd":   2,
    "solusd":   3,
    "xrpusd":   5,
    "adausd":   5,
    "avaxusd":  3,
    "dogeusd":  6,
    "dotusd":   3,
    "linkusd":  3,
    "ltcusd":   2,
    "maticusd": 5,
    "uniusd":   3,
}

MIN_ORDER_USD = {
    "btcusd":   10.0,
    "ethusd":   10.0,
    "solusd":   10.0,
    "xrpusd":   10.0,
    "adausd":   10.0,
    "avaxusd":  10.0,
    "dogeusd":  10.0,
    "dotusd":   10.0,
    "linkusd":  10.0,
    "ltcusd":   10.0,
    "maticusd": 10.0,
    "uniusd":   10.0,
}


class Gemini(BaseExchange):

    def __init__(self):
        self._api_key = ""
        self._api_secret = ""

    def name(self) -> str:
        return "gemini"

    def pair(self, symbol: str) -> str:
        return PAIRS.get(symbol.upper(), symbol.lower() + "usd")

    def symbol_from_pair(self, pair: str) -> str:
        for sym, p in PAIRS.items():
            if p == pair:
                return sym
        return pair.replace("usd", "").upper()

    def init(self, api_key: str, api_secret: str):
        self._api_key = api_key
        self._api_secret = api_secret

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _private_headers(self, endpoint: str, payload: dict) -> dict:
        payload["request"] = endpoint
        payload["nonce"] = str(int(time.time() * 1000))
        encoded = base64.b64encode(json.dumps(payload).encode()).decode()
        sig = hmac.new(self._api_secret.encode(), encoded.encode(), hashlib.sha384).hexdigest()
        return {
            "X-GEMINI-APIKEY": self._api_key,
            "X-GEMINI-PAYLOAD": encoded,
            "X-GEMINI-SIGNATURE": sig,
            "Content-Type": "text/plain",
        }

    def _get_public(self, path: str, params: dict = None):
        r = requests.get(BASE_URL + path, params=params, timeout=10)
        r.raise_for_status()
        return r.json()

    def _post_private(self, path: str, payload: dict = None):
        payload = payload or {}
        headers = self._private_headers(path, payload)
        r = requests.post(BASE_URL + path, headers=headers, timeout=10)
        r.raise_for_status()
        return r.json()

    # ------------------------------------------------------------------
    # Public market data
    # ------------------------------------------------------------------

    def get_all_prices(self, tokens: list) -> dict:
        result = {}
        for sym in tokens:
            p = self.pair(sym)
            try:
                data = self._get_public(f"/v1/pubticker/{p}")
                result[sym] = float(data["last"])
            except Exception:
                pass
        return result

    def get_klines(self, symbol: str, interval: str, limit: int, with_volume: bool = False) -> list:
        pair = self.pair(symbol)
        # Gemini uses candlestick endpoint
        data = self._get_public(f"/v2/candles/{pair}/{interval}")
        rows = data[-limit:] if len(data) > limit else data
        if with_volume:
            return [[float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[5])] for k in rows]
        return [[float(k[1]), float(k[2]), float(k[3]), float(k[4])] for k in rows]

    def get_order_book(self, symbol: str, depth: int = 20) -> dict:
        pair = self.pair(symbol)
        data = self._get_public(f"/v1/book/{pair}", {"limit_bids": depth, "limit_asks": depth})
        bids = [(float(e["price"]), float(e["amount"])) for e in data["bids"]]
        asks = [(float(e["price"]), float(e["amount"])) for e in data["asks"]]
        bid = bids[0][0] if bids else 0.0
        ask = asks[0][0] if asks else 0.0
        spread = ask - bid
        spread_pct = (spread / bid * 100) if bid else 0.0
        bid_vol = sum(q for _, q in bids)
        ask_vol = sum(q for _, q in asks)
        imbalance = bid_vol / (bid_vol + ask_vol) if (bid_vol + ask_vol) else 0.5
        return {
            "bid": bid,
            "ask": ask,
            "spread": spread,
            "spread_pct": spread_pct,
            "imbalance": imbalance,
            "bid_vol": bid_vol,
            "ask_vol": ask_vol,
        }

    def get_trade_flow(self, symbol: str, window_minutes: int = 5) -> dict:
        pair = self.pair(symbol)
        data = self._get_public(f"/v1/trades/{pair}", {"limit_trades": 500})
        cutoff = time.time() - window_minutes * 60
        buy_vol = sell_vol = 0.0
        trade_count = 0
        total_usd = 0.0
        for t in data:
            if float(t["timestamp"]) < cutoff:
                continue
            qty = float(t["amount"])
            price = float(t["price"])
            usd = qty * price
            trade_count += 1
            total_usd += usd
            if t["type"] == "buy":
                buy_vol += qty
            else:
                sell_vol += qty
        total = buy_vol + sell_vol
        buy_sell_ratio = buy_vol / total if total else 0.5
        avg_trade_usd = total_usd / trade_count if trade_count else 0.0
        return {
            "buy_vol": buy_vol,
            "sell_vol": sell_vol,
            "buy_sell_ratio": buy_sell_ratio,
            "trade_count": trade_count,
            "avg_trade_usd": avg_trade_usd,
        }

    # ------------------------------------------------------------------
    # Account
    # ------------------------------------------------------------------

    def get_balances(self) -> dict:
        data = self._post_private("/v1/balances")
        return {b["currency"]: float(b["available"]) for b in data if float(b["available"]) > 0}

    # ------------------------------------------------------------------
    # Formatting helpers
    # ------------------------------------------------------------------

    def fmt_qty(self, pair_name: str, raw_qty: float) -> str:
        dec = QTY_DECIMALS.get(pair_name, 6)
        return f"{raw_qty:.{dec}f}"

    def fmt_price(self, pair_name: str, raw_price: float) -> str:
        dec = PRICE_DECIMALS.get(pair_name, 2)
        return f"{raw_price:.{dec}f}"

    def min_order_usd(self, pair_name: str) -> float:
        return MIN_ORDER_USD.get(pair_name, 10.0)

    # ------------------------------------------------------------------
    # Trading
    # ------------------------------------------------------------------

    def place_buy(self, pair_name: str, usd_amount: float, price: float, market: bool = False) -> dict:
        buffered_price = price * 1.005
        qty = usd_amount / buffered_price
        payload = {
            "symbol": pair_name,
            "amount": self.fmt_qty(pair_name, qty),
            "price": self.fmt_price(pair_name, buffered_price),
            "side": "buy",
            "type": "exchange limit",
            "options": ["immediate-or-cancel"],
        }
        if market:
            payload["type"] = "exchange market"
            payload.pop("price", None)
            payload.pop("options", None)
        return self._post_private("/v1/order/new", payload)

    def place_sell(self, pair_name: str, qty: float, price: float, market: bool = False) -> dict:
        buffered_price = price * 0.995
        payload = {
            "symbol": pair_name,
            "amount": self.fmt_qty(pair_name, qty),
            "price": self.fmt_price(pair_name, buffered_price),
            "side": "sell",
            "type": "exchange limit",
            "options": ["immediate-or-cancel"],
        }
        if market:
            payload["type"] = "exchange market"
            payload.pop("price", None)
            payload.pop("options", None)
        return self._post_private("/v1/order/new", payload)


# ---------------------------------------------------------------------------
# Module-level singleton + flat backward-compat functions
# ---------------------------------------------------------------------------

_ex = Gemini()


def init(api_key: str, api_secret: str):           _ex.init(api_key, api_secret)
def name() -> str:                                  return _ex.name()
def pair(symbol: str) -> str:                       return _ex.pair(symbol)
def symbol_from_pair(p: str) -> str:                return _ex.symbol_from_pair(p)
def get_all_prices(tokens: list) -> dict:           return _ex.get_all_prices(tokens)
def get_klines(sym, interval, limit, vol=False):    return _ex.get_klines(sym, interval, limit, vol)
def get_order_book(sym, depth=20):                  return _ex.get_order_book(sym, depth)
def get_trade_flow(sym, window_minutes=5):          return _ex.get_trade_flow(sym, window_minutes)
def get_balances() -> dict:                         return _ex.get_balances()
def fmt_qty(pair_name, raw_qty):                    return _ex.fmt_qty(pair_name, raw_qty)
def fmt_price(pair_name, raw_price):                return _ex.fmt_price(pair_name, raw_price)
def min_order_usd(pair_name) -> float:              return _ex.min_order_usd(pair_name)
def place_buy(pair_name, usd_amount, price, market=False):
    return _ex.place_buy(pair_name, usd_amount, price, market)
def place_sell(pair_name, qty, price, market=False):
    return _ex.place_sell(pair_name, qty, price, market)
