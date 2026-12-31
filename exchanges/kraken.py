import time

import requests

from .base import BaseExchange

BASE_URL = "https://api.kraken.com"

# Kraken uses its own pair naming convention
PAIRS = {
    "BTC":  "XBTUSD",
    "ETH":  "ETHUSD",
    "SOL":  "SOLUSD",
    "XRP":  "XRPUSD",
    "ADA":  "ADAUSD",
    "AVAX": "AVAXUSD",
    "DOGE": "XDGUSD",
    "DOT":  "DOTUSD",
    "LINK": "LINKUSD",
    "LTC":  "LTCUSD",
    "MATIC": "MATICUSD",
    "UNI":  "UNIUSD",
}

QTY_DECIMALS = {
    "XBTUSD":   8,
    "ETHUSD":   8,
    "SOLUSD":   8,
    "XRPUSD":   8,
    "ADAUSD":   8,
    "AVAXUSD":  8,
    "XDGUSD":   8,
    "DOTUSD":   8,
    "LINKUSD":  8,
    "LTCUSD":   8,
    "MATICUSD": 8,
    "UNIUSD":   8,
}

PRICE_DECIMALS = {
    "XBTUSD":   1,
    "ETHUSD":   2,
    "SOLUSD":   3,
    "XRPUSD":   5,
    "ADAUSD":   5,
    "AVAXUSD":  3,
    "XDGUSD":   6,
    "DOTUSD":   3,
    "LINKUSD":  3,
    "LTCUSD":   2,
    "MATICUSD": 5,
    "UNIUSD":   3,
}

MIN_ORDER_USD = {p: 10.0 for p in PAIRS.values()}


class Kraken(BaseExchange):
    """Public-endpoints-only Kraken adapter. Trading is not supported."""

    def __init__(self):
        pass

    def name(self) -> str:
        return "kraken"

    def pair(self, symbol: str) -> str:
        return PAIRS.get(symbol.upper(), symbol.upper() + "USD")

    def symbol_from_pair(self, pair: str) -> str:
        for sym, p in PAIRS.items():
            if p == pair:
                return sym
        return pair.replace("USD", "")

    def init(self, api_key: str, api_secret: str):
        # Kraken trading not implemented; store creds silently
        pass

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _get_public(self, path: str, params: dict = None):
        r = requests.get(BASE_URL + path, params=params, timeout=10)
        r.raise_for_status()
        data = r.json()
        if data.get("error"):
            raise RuntimeError(f"Kraken API error: {data['error']}")
        return data["result"]

    # ------------------------------------------------------------------
    # Public market data
    # ------------------------------------------------------------------

    def get_all_prices(self, tokens: list) -> dict:
        pairs = [self.pair(sym) for sym in tokens]
        result_data = self._get_public("/0/public/Ticker", {"pair": ",".join(pairs)})
        result = {}
        for sym in tokens:
            p = self.pair(sym)
            # Kraken may return the pair under a slightly different key
            for key, val in result_data.items():
                if p in key or key in p:
                    result[sym] = float(val["c"][0])
                    break
        return result

    def get_klines(self, symbol: str, interval: str, limit: int, with_volume: bool = False) -> list:
        pair = self.pair(symbol)
        # Kraken interval is in minutes; map common strings
        interval_map = {"1m": 1, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "4h": 240, "1d": 1440}
        kraken_interval = interval_map.get(interval, 60)
        data = self._get_public("/0/public/OHLC", {"pair": pair, "interval": kraken_interval})
        rows = list(data.values())[0]
        rows = rows[-limit:] if len(rows) > limit else rows
        if with_volume:
            return [[float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[6])] for r in rows]
        return [[float(r[1]), float(r[2]), float(r[3]), float(r[4])] for r in rows]

    def get_order_book(self, symbol: str, depth: int = 20) -> dict:
        pair = self.pair(symbol)
        data = self._get_public("/0/public/Depth", {"pair": pair, "count": depth})
        book = list(data.values())[0]
        bids = [(float(p), float(q)) for p, q, _ in book["bids"]]
        asks = [(float(p), float(q)) for p, q, _ in book["asks"]]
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
        data = self._get_public("/0/public/Trades", {"pair": pair})
        trades = list(data.values())[0]
        cutoff = time.time() - window_minutes * 60
        buy_vol = sell_vol = 0.0
        trade_count = 0
        total_usd = 0.0
        for t in trades:
            # t = [price, volume, time, buy/sell, market/limit, misc]
            ts = float(t[2])
            if ts < cutoff:
                continue
            price = float(t[0])
            qty = float(t[1])
            trade_count += 1
            total_usd += price * qty
            if t[3] == "b":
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
    # Account / trading — not implemented
    # ------------------------------------------------------------------

    def get_balances(self) -> dict:
        raise NotImplementedError("Kraken trading not implemented")

    def fmt_qty(self, pair_name: str, raw_qty: float) -> str:
        dec = QTY_DECIMALS.get(pair_name, 8)
        return f"{raw_qty:.{dec}f}"

    def fmt_price(self, pair_name: str, raw_price: float) -> str:
        dec = PRICE_DECIMALS.get(pair_name, 2)
        return f"{raw_price:.{dec}f}"

    def min_order_usd(self, pair_name: str) -> float:
        return MIN_ORDER_USD.get(pair_name, 10.0)

    def place_buy(self, pair_name: str, usd_amount: float, price: float, market: bool = False) -> dict:
        raise NotImplementedError("Kraken trading not implemented")

    def place_sell(self, pair_name: str, qty: float, price: float, market: bool = False) -> dict:
        raise NotImplementedError("Kraken trading not implemented")


# ---------------------------------------------------------------------------
# Module-level singleton + flat backward-compat functions
# ---------------------------------------------------------------------------

_ex = Kraken()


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
