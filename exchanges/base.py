from abc import ABC, abstractmethod


class BaseExchange(ABC):

    @abstractmethod
    def name(self) -> str: ...

    @abstractmethod
    def pair(self, symbol: str) -> str: ...

    @abstractmethod
    def symbol_from_pair(self, pair: str) -> str: ...

    @abstractmethod
    def init(self, api_key: str, api_secret: str): ...

    @abstractmethod
    def get_all_prices(self, tokens: list) -> dict: ...

    @abstractmethod
    def get_klines(self, symbol: str, interval: str, limit: int, with_volume: bool = False) -> list: ...

    @abstractmethod
    def get_order_book(self, symbol: str, depth: int = 20) -> dict:
        """
        Returns dict with keys:
          bid, ask, spread, spread_pct,
          imbalance (bid_vol / (bid_vol + ask_vol)),
          bid_vol, ask_vol
        """
        ...

    @abstractmethod
    def get_trade_flow(self, symbol: str, window_minutes: int = 5) -> dict:
        """
        Returns dict with keys:
          buy_vol, sell_vol, buy_sell_ratio, trade_count, avg_trade_usd
        """
        ...

    @abstractmethod
    def get_balances(self) -> dict: ...

    @abstractmethod
    def fmt_qty(self, pair_name: str, raw_qty: float) -> str: ...

    @abstractmethod
    def fmt_price(self, pair_name: str, raw_price: float) -> str: ...

    @abstractmethod
    def min_order_usd(self, pair_name: str) -> float: ...

    @abstractmethod
    def place_buy(self, pair_name: str, usd_amount: float, price: float, market: bool = False) -> dict: ...

    @abstractmethod
    def place_sell(self, pair_name: str, qty: float, price: float, market: bool = False) -> dict: ...
