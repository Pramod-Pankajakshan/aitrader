import hashlib
import hmac
import time
from urllib.parse import urlencode

import requests

from .base import BaseExchange

BASE_URL = "https://api.binance.us"

PAIRS = {
    "BTC":  "BTCUSDT",
    "ETH":  "ETHUSDT",
    "SOL":  "SOLUSDT",
    "XRP":  "XRPUSDT",
    "ADA":  "ADAUSDT",
    "AVAX": "AVAXUSDT",
    "DOGE": "DOGEUSDT",
    "DOT":  "DOTUSDT",
    "LINK": "LINKUSDT",
    "LTC":  "LTCUSDT",
    "MATIC": "MATICUSDT",
    "UNI":  "UNIUSDT",
}

QTY_DECIMALS = {
    "BTCUSDT":  5,
    "ETHUSDT":  4,
    "SOLUSDT":  2,
    "XRPUSDT":  0,
    "ADAUSDT":  0,
    "AVAXUSDT": 2,
    "DOGEUSDT": 0,
    "DOTUSDT":  2,
    "LINKUSDT": 2,
    "LTCUSDT":  3,
    "MATICUSDT": 0,
    "UNIUSDT":  2,
}

PRICE_DECIMALS = {
    "BTCUSDT":  2,
    "ETHUSDT":  2,
    "SOLUSDT":  3,
    "XRPUSDT":  4,
    "ADAUSDT":  4,
    "AVAXUSDT": 3,
    "DOGEUSDT": 5,
    "DOTUSDT":  3,
    "LINKUSDT": 3,
    "LTCUSDT":  2,
    "MATICUSDT": 4,
    "UNIUSDT":  3,
}

MIN_ORDER_USD = {
    "BTCUSDT":  10.0,
    "ETHUSDT":  10.0,
    "SOLUSDT":  10.0,
    "XRPUSDT":  10.0,
    "ADAUSDT":  10.0,
    "AVAXUSDT": 10.0,
    "DOGEUSDT": 10.0,
    "DOTUSDT":  10.0,
    "LINKUSDT": 10.0,
    "LTCUSDT":  10.0,
    "MATICUSDT": 10.0,
    "UNIUSDT":  10.0,
}


class BinanceUS(BaseExchange):

    def __init__(self):
        self._api_key = ""
        self._api_secret = ""

    def name(self) -> str:
        return "binance_us"

    def pair(self, symbol: str) -> str:
        return PAIRS.get(symbol.upper(), symbol.upper() + "USDT")

    def symbol_from_pair(self, pair: str) -> str:
        for sym, p in PAIRS.items():
            if p == pair:
                return sym
        return pair.replace("USDT", "")

    def init(self, api_key: str, api_secret: str):
        self._api_key = api_key
        self._api_secret = api_secret

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _headers(self):
        return {"X-MBX-APIKEY": self._api_key}

    def _sign(self, params: dict) -> dict:
        params["timestamp"] = int(time.time() * 1000)
        query = urlencode(params)
        sig = hmac.new(
            self._api_secret.encode(), query.encode(), hashlib.sha256
        ).hexdigest()
        params["signature"] = sig
        return params

    def _get_public(self, path: str, params: dict = None):
        r = requests.get(BASE_URL + path, params=params, timeout=10)
        r.raise_for_status()
        return r.json()

    def _get_private(self, path: str, params: dict = None):
        params = params or {}
        params = self._sign(params)
        r = requests.get(BASE_URL + path, params=params, headers=self._headers(), timeout=10)
        r.raise_for_status()
        return r.json()

    def _post_private(self, path: str, params: dict = None):
        params = params or {}
        params = self._sign(params)
        r = requests.post(BASE_URL + path, params=params, headers=self._headers(), timeout=10)
        r.raise_for_status()
        return r.json()

    # ------------------------------------------------------------------
    # Public market data
    # ------------------------------------------------------------------

    def get_all_prices(self, tokens: list) -> dict:
        data = self._get_public("/api/v3/ticker/price")
        lookup = {d["symbol"]: float(d["price"]) for d in data}
        result = {}
        for sym in tokens:
            p = self.pair(sym)
            if p in lookup:
                result[sym] = lookup[p]
        return result

    def get_klines(self, symbol: str, interval: str, limit: int, with_volume: bool = False) -> list:
        pair = self.pair(symbol)
        data = self._get_public("/api/v3/klines", {"symbol": pair, "interval": interval, "limit": limit})
        if with_volume:
            return [[float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[5])] for k in data]
        return [[float(k[1]), float(k[2]), float(k[3]), float(k[4])] for k in data]

    def get_order_book(self, symbol: str, depth: int = 20) -> dict:
        pair = self.pair(symbol)
        data = self._get_public("/api/v3/depth", {"symbol": pair, "limit": depth})
        bids = [(float(p), float(q)) for p, q in data["bids"]]
        asks = [(float(p), float(q)) for p, q in data["asks"]]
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
        data = self._get_public("/api/v3/trades", {"symbol": pair, "limit": 500})
        cutoff = (time.time() - window_minutes * 60) * 1000
        buy_vol = sell_vol = 0.0
        trade_count = 0
        total_usd = 0.0
        for t in data:
            if t["time"] < cutoff:
                continue
            qty = float(t["qty"])
            price = float(t["price"])
            usd = qty * price
            trade_count += 1
            total_usd += usd
            # isBuyerMaker=False → taker buy
            if not t["isBuyerMaker"]:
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
        data = self._get_private("/api/v3/account")
        return {b["asset"]: float(b["free"]) for b in data["balances"] if float(b["free"]) > 0}

    # ------------------------------------------------------------------
    # Formatting helpers
    # ------------------------------------------------------------------

    def fmt_qty(self, pair_name: str, raw_qty: float) -> str:
        dec = QTY_DECIMALS.get(pair_name, 4)
        return f"{raw_qty:.{dec}f}"

    def fmt_price(self, pair_name: str, raw_price: float) -> str:
        dec = PRICE_DECIMALS.get(pair_name, 2)
        return f"{raw_price:.{dec}f}"

    def min_order_usd(self, pair_name: str) -> float:
        return MIN_ORDER_USD.get(pair_name, 10.0)

    # ------------------------------------------------------------------
    # Trading — IOC limit orders with 0.5% price buffer
    # ------------------------------------------------------------------

    def place_buy(self, pair_name: str, usd_amount: float, price: float, market: bool = False) -> dict:
        buffered_price = price * 1.005
        qty = usd_amount / buffered_price
        params = {
            "symbol": pair_name,
            "side": "BUY",
            "type": "LIMIT" if not market else "MARKET",
            "timeInForce": "IOC",
            "quantity": self.fmt_qty(pair_name, qty),
            "price": self.fmt_price(pair_name, buffered_price),
        }
        if market:
            params.pop("timeInForce", None)
            params.pop("price", None)
        return self._post_private("/api/v3/order", params)

    def place_sell(self, pair_name: str, qty: float, price: float, market: bool = False) -> dict:
        buffered_price = price * 0.995
        params = {
            "symbol": pair_name,
            "side": "SELL",
            "type": "LIMIT" if not market else "MARKET",
            "timeInForce": "IOC",
            "quantity": self.fmt_qty(pair_name, qty),
            "price": self.fmt_price(pair_name, buffered_price),
        }
        if market:
            params.pop("timeInForce", None)
            params.pop("price", None)
        return self._post_private("/api/v3/order", params)


# ---------------------------------------------------------------------------
# Module-level singleton + flat backward-compat functions
# ---------------------------------------------------------------------------

_ex = BinanceUS()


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
