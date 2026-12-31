import time

from .base import BaseExchange


class CrossExchangeSignals:
    """
    Aggregates order-book and trade-flow signals across multiple exchange sources
    and produces a cross-exchange directional signal.

    Signal logic (2-of-3 conditions required):
      Bullish:  price_divergence > 0.1%  AND  ob_imbalance_avg > 0.55  AND  flow_ratio_avg > 0.55
      Bearish:  price_divergence < -0.1% AND  ob_imbalance_avg < 0.45  AND  flow_ratio_avg < 0.45
      Neutral:  otherwise
    """

    _CACHE_TTL = 60  # seconds

    def __init__(self):
        self._sources: dict[str, BaseExchange] = {}
        self._cache: dict[str, tuple[float, dict]] = {}  # symbol -> (timestamp, result)

    def add_source(self, name: str, exchange: BaseExchange):
        self._sources[name] = exchange

    def get_signals(self, symbol: str, primary_price: float = 0.0) -> dict:
        now = time.time()
        cached = self._cache.get(symbol)
        if cached and (now - cached[0]) < self._CACHE_TTL:
            return cached[1]

        ob_imbalances = []
        flow_ratios = []
        mid_prices = []
        sources_ok = 0

        for name, ex in self._sources.items():
            try:
                ob = ex.get_order_book(symbol)
                tf = ex.get_trade_flow(symbol)
                ob_imbalances.append(ob["imbalance"])
                flow_ratios.append(tf["buy_sell_ratio"])
                mid = (ob["bid"] + ob["ask"]) / 2 if ob["bid"] and ob["ask"] else 0.0
                if mid:
                    mid_prices.append(mid)
                sources_ok += 1
            except Exception:
                pass

        ob_imbalance_avg = sum(ob_imbalances) / len(ob_imbalances) if ob_imbalances else 0.5
        flow_ratio_avg = sum(flow_ratios) / len(flow_ratios) if flow_ratios else 0.5

        agg_price = sum(mid_prices) / len(mid_prices) if mid_prices else 0.0
        if primary_price and agg_price:
            price_divergence = (agg_price - primary_price) / primary_price * 100
        else:
            price_divergence = 0.0

        # Score bullish / bearish conditions
        bullish_score = sum([
            price_divergence > 0.1,
            ob_imbalance_avg > 0.55,
            flow_ratio_avg > 0.55,
        ])
        bearish_score = sum([
            price_divergence < -0.1,
            ob_imbalance_avg < 0.45,
            flow_ratio_avg < 0.45,
        ])

        if bullish_score >= 2:
            signal = "bullish"
        elif bearish_score >= 2:
            signal = "bearish"
        else:
            signal = "neutral"

        result = {
            "price_divergence": price_divergence,
            "ob_imbalance_avg": ob_imbalance_avg,
            "flow_ratio_avg": flow_ratio_avg,
            "sources_ok": sources_ok,
            "signal": signal,
        }
        self._cache[symbol] = (now, result)
        return result


# ---------------------------------------------------------------------------
# Module-level singleton + flat functions
# ---------------------------------------------------------------------------

_cx = CrossExchangeSignals()


def add_source(name: str, exchange: BaseExchange):
    _cx.add_source(name, exchange)


def get_signals(symbol: str, primary_price: float = 0.0) -> dict:
    return _cx.get_signals(symbol, primary_price)
