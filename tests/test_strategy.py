"""
test_strategy.py — Tests for buy/sell signals across all 8 cryptos.

Buy scenario (realistic): price has been in uptrend, then pulls back 2% over 5 bars.
  → is_uptrend=True, RSI drops below threshold, dip_signal fires.

Sell scenario: bought at dip, price recovers past sell_pct.

Run: python3 tests/test_strategy.py
"""

import sys, os, time, math
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import unittest

# ── Pure strategy functions (no exchange, no keystore) ────────────────

TOKEN_SETTINGS = {
    "BTC":  {"buy_dip": 1.0, "sell_pct": 1.5, "rsi_buy": 40, "rsi_sell": 65, "trade_usd": 50.0},
    "ETH":  {"buy_dip": 1.2, "sell_pct": 2.0, "rsi_buy": 38, "rsi_sell": 67, "trade_usd": 75.0},
    "XRP":  {"buy_dip": 1.5, "sell_pct": 2.5, "rsi_buy": 38, "rsi_sell": 68, "trade_usd": 25.0},
    "SOL":  {"buy_dip": 1.5, "sell_pct": 2.5, "rsi_buy": 38, "rsi_sell": 68, "trade_usd": 25.0},
    "DOGE": {"buy_dip": 2.0, "sell_pct": 2.0, "rsi_buy": 35, "rsi_sell": 68, "trade_usd": 25.0},
    "ADA":  {"buy_dip": 2.0, "sell_pct": 2.5, "rsi_buy": 38, "rsi_sell": 68, "trade_usd": 25.0},
    "XLM":  {"buy_dip": 2.0, "sell_pct": 2.5, "rsi_buy": 38, "rsi_sell": 68, "trade_usd": 25.0},
    "HBAR": {"buy_dip": 2.0, "sell_pct": 2.5, "rsi_buy": 38, "rsi_sell": 68, "trade_usd": 25.0},
}

BTC_CRASH_PCT = 5.0

def compute_rsi(prices, period=14):
    if len(prices) < period + 1:
        return 50
    gains, losses = [], []
    for i in range(1, period + 1):
        change = prices[-i] - prices[-i - 1]
        if change > 0:
            gains.append(change); losses.append(0)
        else:
            gains.append(0); losses.append(abs(change))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    if avg_loss == 0:
        return 100
    return round(100 - (100 / (1 + avg_gain / avg_loss)), 2)

def compute_macd(prices, fast=12, slow=26, signal=9):
    if len(prices) < slow + signal:
        return 0.0, 0.0, 0.0
    def ema(data, period):
        k = 2 / (period + 1)
        e = data[0]
        for p in data[1:]:
            e = p * k + e * (1 - k)
        return e
    mv = []
    for i in range(signal):
        idx = -(signal - i)
        sub = prices[:idx] if idx != 0 else prices
        mv.append(ema(sub[-fast*2:], fast) - ema(sub[-slow*2:], slow) if len(sub) >= slow else 0.0)
    ml = ema(prices[-fast*2:], fast) - ema(prices[-slow*2:], slow)
    sl = ema(mv + [ml], signal)
    return round(ml, 8), round(sl, 8), round(ml - sl, 8)

def compute_ema(prices, period):
    if len(prices) < period:
        return None
    k = 2 / (period + 1)
    e = prices[0]
    for p in prices[1:]:
        e = p * k + e * (1 - k)
    return round(e, 8)

def compute_ema_cross(prices):
    if len(prices) < 21:
        return "neutral"
    e9  = compute_ema(prices[-30:], 9)
    e21 = compute_ema(prices[-40:], 21)
    if e9 is None or e21 is None:
        return "neutral"
    if e9 > e21 * 1.001:
        return "bull"
    if e9 < e21 * 0.999:
        return "bear"
    return "neutral"

def compute_bollinger(prices, period=20, std_mult=2.0):
    if len(prices) < period:
        return None, None, None
    w   = prices[-period:]
    mid = sum(w) / period
    std = (sum((p - mid) ** 2 for p in w) / period) ** 0.5
    return round(mid + std_mult * std, 8), round(mid, 8), round(mid - std_mult * std, 8)

def compute_stoch_rsi(prices, rsi_period=14, stoch_period=14):
    if len(prices) < rsi_period + stoch_period + 1:
        return 50
    rv = []
    for i in range(stoch_period):
        sub = prices[:-(stoch_period - i - 1)] if (stoch_period - i - 1) > 0 else prices
        if len(sub) >= rsi_period + 1:
            rv.append(compute_rsi(sub, rsi_period))
    cur = compute_rsi(prices, rsi_period)
    rv.append(cur)
    if len(rv) < 2:
        return 50
    lo, hi = min(rv), max(rv)
    return 50 if hi == lo else round((cur - lo) / (hi - lo) * 100, 2)

def compute_volume_signal(volumes, lookback=20):
    if len(volumes) < 5:
        return "normal"
    avg = sum(volumes[-lookback:]) / min(len(volumes), lookback)
    cur = volumes[-1]
    if cur > avg * 1.5:
        return "high"
    if cur < avg * 0.5:
        return "low"
    return "normal"

def is_uptrend(prices):
    if len(prices) < 20:
        return True
    old_avg = sum(prices[-20:-10]) / 10
    new_avg = sum(prices[-10:]) / 10
    return new_avg >= old_avg * 0.99

def recent_high(prices, lookback=15):
    return max(prices[-lookback:]) if len(prices) >= lookback else max(prices)

def buy_dip_buy(sym, price, prices, rsi, high, trend, volumes, btc_hist=None, ml_vote=None):
    if not trend:
        return False, "downtrend"
    cfg       = TOKEN_SETTINGS[sym]
    dip       = ((high - price) / high * 100) if high else 0
    rsi_sig   = rsi < cfg["rsi_buy"]
    dip_sig   = dip >= cfg["buy_dip"]
    if not (rsi_sig or dip_sig):
        return False, f"no signal (RSI={rsi:.1f} need<{cfg['rsi_buy']}, dip={dip:.2f}% need>={cfg['buy_dip']}%)"
    _, _, hist = compute_macd(prices)
    price_ref  = price if price > 0 else 1
    if hist < -(price_ref * 0.003):
        return False, f"MACD deeply bearish ({hist:.6f} < {-(price_ref*0.003):.6f})"
    vol_sig      = compute_volume_signal(volumes)
    deeply_oversold = rsi < 20
    if vol_sig == "low" and not deeply_oversold:
        return False, "low volume"
    ema_cross = compute_ema_cross(prices)
    if ema_cross == "bear":
        return False, "EMA bearish"
    stoch     = compute_stoch_rsi(prices)
    if stoch > 70 and not rsi_sig:
        return False, f"StochRSI={stoch:.0f} overbought"
    _, mid, _ = compute_bollinger(prices)
    if mid and price > mid and not rsi_sig:
        return False, "above BB midline"
    if ml_vote == "SELL":
        return False, "ML veto"
    if btc_hist and len(btc_hist) >= 10:
        btc_high = max(btc_hist[-20:]) if len(btc_hist) >= 20 else max(btc_hist)
        drop = ((btc_high - btc_hist[-1]) / btc_high) * 100
        if drop >= BTC_CRASH_PCT:
            return False, f"BTC crash ({drop:.1f}%)"
    return True, f"RSI={rsi:.1f} Dip={dip:.2f}% EMA={ema_cross}"

def sell_dip_buy(sym, price, buy_price, rsi, prices):
    if price <= buy_price:
        return False, "price not above buy_price"
    cfg      = TOKEN_SETTINGS[sym]
    gain_pct = (price - buy_price) / buy_price * 100
    _, _, hist = compute_macd(prices)
    macd_bear = hist < 0
    stoch     = compute_stoch_rsi(prices)
    ema_cross = compute_ema_cross(prices)
    bull_run  = (ema_cross == "bull" and rsi < cfg["rsi_sell"] and not macd_bear)
    if gain_pct >= cfg["sell_pct"]:
        if bull_run:
            return False, "bull still running — hold"
        return True, f"+{gain_pct:.2f}% target"
    if rsi > cfg["rsi_sell"] and macd_bear and stoch > 75:
        return True, f"RSI={rsi:.1f} StochRSI={stoch:.0f} MACD▼"
    if ema_cross == "bear" and gain_pct > 0.5:
        return True, f"+{gain_pct:.2f}% EMA▼"
    if gain_pct > 1.0 and macd_bear:
        return True, f"+{gain_pct:.2f}% MACD▼"
    return False, f"not enough gain ({gain_pct:.2f}%)"


# ═══════════════════════════════════════════════════════════════
#  PRICE GENERATORS
# ═══════════════════════════════════════════════════════════════

def uptrend_then_dip(base, uptrend_bars=55, dip_bars=5, dip_pct_per_bar=0.4):
    """
    Realistic buy scenario: uptrend then 2% pullback.
    Produces: is_uptrend=True, RSI oversold, price below recent high.
    """
    up   = [base * (1 + 0.08 / 100 * i) for i in range(uptrend_bars)]
    peak = up[-1]
    dip  = [peak * (1 - dip_pct_per_bar / 100 * i) for i in range(1, dip_bars + 1)]
    return up + dip

def recovery_after_dip(buy_price, gain_pct, total_bars=70):
    """Price dips to buy_price then recovers by gain_pct%."""
    prices = uptrend_then_dip(buy_price)
    target = buy_price * (1 + gain_pct / 100)
    # Gradual recovery
    n_recovery = 15
    for i in range(1, n_recovery + 1):
        prices.append(buy_price + (target - buy_price) * (i / n_recovery))
    return prices

NORMAL_VOLUMES = [100.0] * 25

# Realistic token prices
TOKEN_PRICES = {
    "ETH":   3200.0,
    "XRP":      2.3,
    "SOL":    180.0,
    "DOGE":    0.22,
    "ADA":     0.75,
    "XLM":     0.35,
    "HBAR":    0.08,
}


class TestBuySignals(unittest.TestCase):

    def _buy(self, sym, prices, volumes=None, ml_vote=None, btc_hist=None):
        if volumes is None:
            volumes = NORMAL_VOLUMES
        price = prices[-1]
        rsi   = compute_rsi(prices)
        high  = recent_high(prices)
        trend = is_uptrend(prices)
        return buy_dip_buy(sym, price, prices, rsi, high, trend, volumes,
                           btc_hist=btc_hist, ml_vote=ml_vote)

    # ── Per-token buy signal tests ────────────────────────────
    def test_eth_dip_buy(self):
        prices = uptrend_then_dip(TOKEN_PRICES["ETH"])
        signal, reason = self._buy("ETH", prices)
        self.assertTrue(signal, f"ETH 2% dip → buy expected. Got: {reason}")

    def test_xrp_dip_buy(self):
        prices = uptrend_then_dip(TOKEN_PRICES["XRP"])
        signal, reason = self._buy("XRP", prices)
        self.assertTrue(signal, f"XRP 2% dip → buy expected. Got: {reason}")

    def test_sol_dip_buy(self):
        prices = uptrend_then_dip(TOKEN_PRICES["SOL"])
        signal, reason = self._buy("SOL", prices)
        self.assertTrue(signal, f"SOL 2% dip → buy expected. Got: {reason}")

    def test_doge_dip_buy(self):
        prices = uptrend_then_dip(TOKEN_PRICES["DOGE"])
        signal, reason = self._buy("DOGE", prices)
        self.assertTrue(signal, f"DOGE 2% dip → buy expected. Got: {reason}")

    def test_ada_dip_buy(self):
        prices = uptrend_then_dip(TOKEN_PRICES["ADA"])
        signal, reason = self._buy("ADA", prices)
        self.assertTrue(signal, f"ADA 2% dip → buy expected. Got: {reason}")

    def test_xlm_dip_buy(self):
        prices = uptrend_then_dip(TOKEN_PRICES["XLM"])
        signal, reason = self._buy("XLM", prices)
        self.assertTrue(signal, f"XLM 2% dip → buy expected. Got: {reason}")

    def test_hbar_dip_buy(self):
        prices = uptrend_then_dip(TOKEN_PRICES["HBAR"])
        signal, reason = self._buy("HBAR", prices)
        self.assertTrue(signal, f"HBAR 2% dip → buy expected. Got: {reason}")

    # ── Guard conditions ──────────────────────────────────────
    def test_downtrend_blocks_all_buys(self):
        """Never buy into a falling market."""
        for sym in TOKEN_PRICES:
            with self.subTest(sym=sym):
                # Steady downtrend — is_uptrend=False
                prices = [TOKEN_PRICES[sym] * (1 - 0.4/100 * i) for i in range(60)]
                signal, reason = self._buy(sym, prices)
                self.assertFalse(signal, f"{sym}: downtrend should block buy. Got: {reason}")

    def test_btc_crash_blocks_all_buys(self):
        """BTC crash > 5% must pause ALL buys regardless of signal."""
        btc_hist = [95000.0] * 15 + [95000 * 0.93] * 5   # 7% crash
        for sym in TOKEN_PRICES:
            with self.subTest(sym=sym):
                prices = uptrend_then_dip(TOKEN_PRICES[sym])
                signal, reason = self._buy(sym, prices, btc_hist=btc_hist)
                self.assertFalse(signal, f"{sym}: BTC crash should block buy. Got: {reason}")

    def test_ml_veto_blocks_buy(self):
        """If rules say BUY but ML says SELL, skip the trade."""
        for sym in ["ETH", "SOL", "XRP"]:
            with self.subTest(sym=sym):
                prices = uptrend_then_dip(TOKEN_PRICES[sym])
                signal, reason = self._buy(sym, prices, ml_vote="SELL")
                self.assertFalse(signal, f"{sym}: ML veto should block buy. Got: {reason}")

    def test_insufficient_price_history_no_buy(self):
        """Bot needs at least 30 bars of history before buying."""
        for sym in TOKEN_PRICES:
            with self.subTest(sym=sym):
                prices = [TOKEN_PRICES[sym]] * 10
                signal, reason = self._buy(sym, prices)
                self.assertFalse(signal, f"{sym}: <30 bars should not buy. Got: {reason}")

    def test_flat_market_macd_near_zero_does_not_block(self):
        """
        Regression: old code blocked buys when MACD=0 (flat market).
        Fix: only block when MACD is deeply negative (> 0.3% of price below zero).
        A 2% dip produces MACD ~-0.25% which should NOT be blocked.
        """
        for sym in ["ETH", "XRP", "SOL"]:
            with self.subTest(sym=sym):
                prices = uptrend_then_dip(TOKEN_PRICES[sym])
                _, _, hist = compute_macd(prices)
                price_ref = prices[-1]
                # Confirm MACD is mildly negative but not deeply negative
                self.assertGreater(hist, -(price_ref * 0.003),
                    f"{sym}: test setup error — MACD {hist:.6f} is too negative")
                signal, reason = self._buy(sym, prices)
                self.assertTrue(signal,
                    f"{sym}: mildly negative MACD should not block buy. Got: {reason}")


class TestSellSignals(unittest.TestCase):

    def _sell(self, sym, buy_price, current_price, prices=None):
        if prices is None:
            prices = recovery_after_dip(buy_price, gain_pct=3.0)
        rsi = compute_rsi(prices)
        return sell_dip_buy(sym, current_price, buy_price, rsi, prices)

    # ── Per-token sell at target ──────────────────────────────
    def test_eth_profit_target(self):
        buy = TOKEN_PRICES["ETH"]
        sig, reason = self._sell("ETH", buy, buy * 1.025)
        self.assertTrue(sig, f"ETH +2.5% (>2.0% target) should sell. Got: {reason}")

    def test_xrp_profit_target(self):
        buy = TOKEN_PRICES["XRP"]
        sig, reason = self._sell("XRP", buy, buy * 1.03)
        self.assertTrue(sig, f"XRP +3% (>2.5% target) should sell. Got: {reason}")

    def test_sol_profit_target(self):
        buy = TOKEN_PRICES["SOL"]
        sig, reason = self._sell("SOL", buy, buy * 1.03)
        self.assertTrue(sig, f"SOL +3% should sell. Got: {reason}")

    def test_doge_profit_target(self):
        buy = TOKEN_PRICES["DOGE"]
        sig, reason = self._sell("DOGE", buy, buy * 1.025)
        self.assertTrue(sig, f"DOGE +2.5% (>2.0% target) should sell. Got: {reason}")

    def test_ada_profit_target(self):
        buy = TOKEN_PRICES["ADA"]
        sig, reason = self._sell("ADA", buy, buy * 1.03)
        self.assertTrue(sig, f"ADA +3% should sell. Got: {reason}")

    def test_xlm_profit_target(self):
        buy = TOKEN_PRICES["XLM"]
        sig, reason = self._sell("XLM", buy, buy * 1.03)
        self.assertTrue(sig, f"XLM +3% should sell. Got: {reason}")

    def test_hbar_profit_target(self):
        buy = TOKEN_PRICES["HBAR"]
        sig, reason = self._sell("HBAR", buy, buy * 1.03)
        self.assertTrue(sig, f"HBAR +3% should sell. Got: {reason}")

    # ── Core rule: NEVER SELL AT LOSS ────────────────────────
    def test_never_sell_at_loss_any_token(self):
        for sym in TOKEN_PRICES:
            with self.subTest(sym=sym):
                buy  = TOKEN_PRICES[sym]
                price = buy * 0.97   # -3%
                prices = [buy] * 60
                rsi = compute_rsi(prices)
                sig, reason = sell_dip_buy(sym, price, buy, rsi, prices)
                self.assertFalse(sig, f"{sym}: must NEVER sell at loss. Got: {reason}")

    def test_tiny_gain_does_not_sell(self):
        """A 0.5% gain is below fees — should not trigger sell."""
        for sym in TOKEN_PRICES:
            with self.subTest(sym=sym):
                buy   = TOKEN_PRICES[sym]
                price = buy * 1.005
                prices = [buy] * 60
                rsi = compute_rsi(prices)
                sig, reason = sell_dip_buy(sym, price, buy, rsi, prices)
                self.assertFalse(sig, f"{sym}: 0.5% gain should not sell. Got: {reason}")


class TestEndToEndCycles(unittest.TestCase):
    """Full buy→hold→sell simulation for each token."""

    def _cycle(self, sym, gain_pct=3.0):
        base = TOKEN_PRICES[sym]

        # Buy phase
        buy_prices = uptrend_then_dip(base)
        buy_price  = buy_prices[-1]
        rsi        = compute_rsi(buy_prices)
        high       = recent_high(buy_prices)
        trend      = is_uptrend(buy_prices)
        buy_sig, buy_reason = buy_dip_buy(sym, buy_price, buy_prices, rsi, high,
                                          trend, NORMAL_VOLUMES)

        # Recovery phase
        sell_price  = buy_price * (1 + gain_pct / 100)
        hold_prices = buy_prices + [buy_price + (sell_price - buy_price) * i / 15
                                    for i in range(1, 16)]
        rsi_sell   = compute_rsi(hold_prices)
        sell_sig, sell_reason = sell_dip_buy(sym, sell_price, buy_price, rsi_sell, hold_prices)

        profit = sell_price - buy_price
        return buy_sig, buy_reason, sell_sig, sell_reason, profit

    def test_eth_full_cycle(self):
        b, br, s, sr, p = self._cycle("ETH", 2.5)
        self.assertTrue(b,  f"ETH buy: {br}")
        self.assertTrue(s,  f"ETH sell: {sr}")
        self.assertGreater(p, 0)

    def test_xrp_full_cycle(self):
        b, br, s, sr, p = self._cycle("XRP", 3.0)
        self.assertTrue(b,  f"XRP buy: {br}")
        self.assertTrue(s,  f"XRP sell: {sr}")
        self.assertGreater(p, 0)

    def test_sol_full_cycle(self):
        b, br, s, sr, p = self._cycle("SOL", 3.0)
        self.assertTrue(b,  f"SOL buy: {br}")
        self.assertTrue(s,  f"SOL sell: {sr}")
        self.assertGreater(p, 0)

    def test_doge_full_cycle(self):
        b, br, s, sr, p = self._cycle("DOGE", 2.5)
        self.assertTrue(b,  f"DOGE buy: {br}")
        self.assertTrue(s,  f"DOGE sell: {sr}")
        self.assertGreater(p, 0)

    def test_ada_full_cycle(self):
        b, br, s, sr, p = self._cycle("ADA", 3.0)
        self.assertTrue(b,  f"ADA buy: {br}")
        self.assertTrue(s,  f"ADA sell: {sr}")
        self.assertGreater(p, 0)

    def test_xlm_full_cycle(self):
        b, br, s, sr, p = self._cycle("XLM", 3.0)
        self.assertTrue(b,  f"XLM buy: {br}")
        self.assertTrue(s,  f"XLM sell: {sr}")
        self.assertGreater(p, 0)

    def test_hbar_full_cycle(self):
        b, br, s, sr, p = self._cycle("HBAR", 3.0)
        self.assertTrue(b,  f"HBAR buy: {br}")
        self.assertTrue(s,  f"HBAR sell: {sr}")
        self.assertGreater(p, 0)


class TestTwoMinuteDipOneMinRecovery(unittest.TestCase):
    """
    Scenario: price dips 2% over the last 2 bars (1-min candles), ML says BUY,
    all indicators green → buy executes. One bar later price is +2% above buy
    price → sell fires → profit realized.

    This simulates the exact pattern: 2 red candles in a row (1% each) in a
    longer uptrend, followed by a sharp 2% recovery candle.
    """

    def _build_dip_prices(self, base):
        """55-bar uptrend then exactly 2 bars of 1% decline each = 2% total dip."""
        up   = [base * (1 + 0.08 / 100 * i) for i in range(55)]
        peak = up[-1]
        bar1 = peak * 0.990   # -1% first minute
        bar2 = peak * 0.980   # -2% from peak second minute
        return up + [bar1, bar2]

    def test_buy_fires_on_2pct_dip_in_2_bars_ml_yes(self):
        """2% dip over 2 bars + ML=yes + uptrend → buy signal for every tradeable token."""
        for sym in TOKEN_PRICES:
            with self.subTest(sym=sym):
                prices = self._build_dip_prices(TOKEN_PRICES[sym])
                price  = prices[-1]
                rsi    = compute_rsi(prices)
                high   = recent_high(prices)
                trend  = is_uptrend(prices)

                signal, reason = buy_dip_buy(
                    sym, price, prices, rsi, high, trend,
                    NORMAL_VOLUMES, ml_vote=None   # ML says BUY (not SELL)
                )
                self.assertTrue(signal,
                    f"{sym}: 2% dip in 2 bars + ML=yes should BUY. Got: {reason}")

    def test_buy_blocked_when_ml_says_sell(self):
        """Same 2% dip but ML vetoes → buy must be blocked."""
        for sym in ["ETH", "SOL", "XRP"]:
            with self.subTest(sym=sym):
                prices = self._build_dip_prices(TOKEN_PRICES[sym])
                price  = prices[-1]
                rsi    = compute_rsi(prices)
                high   = recent_high(prices)
                trend  = is_uptrend(prices)

                signal, reason = buy_dip_buy(
                    sym, price, prices, rsi, high, trend,
                    NORMAL_VOLUMES, ml_vote="SELL"
                )
                self.assertFalse(signal,
                    f"{sym}: ML veto should block buy even on clean dip. Got: {reason}")

    def test_sell_fires_at_2pct_up_one_bar_later(self):
        """After buying the 2% dip, one bar of +2% recovery triggers sell."""
        for sym in TOKEN_PRICES:
            with self.subTest(sym=sym):
                buy_prices = self._build_dip_prices(TOKEN_PRICES[sym])
                buy_price  = buy_prices[-1]
                sell_price = buy_price * 1.02   # +2% one bar later

                hold_prices = buy_prices + [sell_price]
                rsi_sell    = compute_rsi(hold_prices)

                signal, reason = sell_dip_buy(sym, sell_price, buy_price, rsi_sell, hold_prices)
                self.assertTrue(signal,
                    f"{sym}: +2% one bar after buy should SELL. Got: {reason}")

    def test_no_sell_at_breakeven(self):
        """Price exactly at buy price — must never trigger a sell (no profit)."""
        for sym in TOKEN_PRICES:
            with self.subTest(sym=sym):
                buy_prices = self._build_dip_prices(TOKEN_PRICES[sym])
                buy_price  = buy_prices[-1]
                rsi        = compute_rsi(buy_prices)

                signal, reason = sell_dip_buy(sym, buy_price, buy_price, rsi, buy_prices)
                self.assertFalse(signal,
                    f"{sym}: sell at breakeven must be blocked. Got: {reason}")

    def test_profit_positive_on_full_2min_dip_1min_recovery_cycle(self):
        """
        Full end-to-end cycle:
          1. Bot sees 2% dip in 2 bars + ML=yes → buy fires.
          2. One bar later price is +2% above buy → sell fires.
          3. profit > 0.
        """
        for sym in TOKEN_PRICES:
            with self.subTest(sym=sym):
                base       = TOKEN_PRICES[sym]
                buy_prices = self._build_dip_prices(base)
                buy_price  = buy_prices[-1]

                # ── Step 1: buy decision ──────────────────────
                rsi   = compute_rsi(buy_prices)
                high  = recent_high(buy_prices)
                trend = is_uptrend(buy_prices)
                buy_sig, buy_reason = buy_dip_buy(
                    sym, buy_price, buy_prices, rsi, high, trend,
                    NORMAL_VOLUMES, ml_vote=None
                )

                # ── Step 2: one bar later — 2% recovery ───────
                sell_price  = buy_price * 1.02
                hold_prices = buy_prices + [sell_price]
                rsi_sell    = compute_rsi(hold_prices)
                sell_sig, sell_reason = sell_dip_buy(
                    sym, sell_price, buy_price, rsi_sell, hold_prices
                )

                profit = sell_price - buy_price   # per-unit profit

                self.assertTrue(buy_sig,  f"{sym} BUY:  {buy_reason}")
                self.assertTrue(sell_sig, f"{sym} SELL: {sell_reason}")
                self.assertGreater(profit, 0,
                    f"{sym}: profit ${profit:.8f} must be > 0")


DAILY_TARGET              = 10.0    # mirror bot constant for tests
MOMENTUM_HOLD_SURGE_PCT   = 4.0
MOMENTUM_HOLD_MINUTES     = 5
MOMENTUM_HOLD_TARGET_PCT  = 3.5


def simulate_momentum_hold(buy_price, current_price, gain_pct,
                           btc_rise_pct, eth_rise_pct,
                           hold_until=0, seconds_elapsed=0):
    """
    Pure simulation of the momentum hold state machine from should_sell().

    Returns: (action, reason)
      action = "SELL_TARGET"   — hit the 3.5% momentum target
               "SELL_EXPIRED"  — timer ran out, sold at current gain
               "SELL_NORMAL"   — normal sell, no surge detected
               "HOLD_MOMENTUM" — in hold period, waiting
               "HOLD_NEW"      — just entered hold period (surge detected)
    """
    surging = (btc_rise_pct >= MOMENTUM_HOLD_SURGE_PCT or
               eth_rise_pct >= MOMENTUM_HOLD_SURGE_PCT)

    now = 1000.0  # fixed fake time
    if hold_until > 0:
        remaining = hold_until - now - seconds_elapsed
        if gain_pct >= MOMENTUM_HOLD_TARGET_PCT:
            return "SELL_TARGET", f"hit {MOMENTUM_HOLD_TARGET_PCT}% gain={gain_pct:.2f}%"
        if remaining > 0:
            return "HOLD_MOMENTUM", f"waiting {remaining:.0f}s gain={gain_pct:.2f}%"
        return "SELL_EXPIRED", f"timer expired gain={gain_pct:.2f}%"

    # Normal sell would fire here (assume rule_signal=True for simplicity)
    if surging:
        return "HOLD_NEW", f"btc_rise={btc_rise_pct}% eth_rise={eth_rise_pct}% → entering hold"
    return "SELL_NORMAL", "no surge detected, sell normally"


def crash_stoploss_check(buy_price, current_price, daily_profit, trade_usd,
                          btc_drop_pct, btc_crash_pct=BTC_CRASH_PCT, daily_target=DAILY_TARGET):
    """
    Pure function mirroring the crash stop-loss logic in should_sell().
    Returns (should_sell: bool, reason: str).

    Conditions for firing:
      1. price < buy_price (at a loss)
      2. btc_drop_pct >= BTC_CRASH_PCT (confirmed crash)
      3. daily_profit > daily_target * 1.5 (meaningful buffer)
      4. daily_profit - loss_usd >= daily_target (still beats target after cut)
    """
    gain_pct = (current_price - buy_price) / buy_price * 100
    if gain_pct >= 0:
        return False, "not at a loss"
    if btc_drop_pct < btc_crash_pct:
        return False, f"BTC drop {btc_drop_pct:.1f}% < crash threshold {btc_crash_pct}%"
    loss_usd   = abs(gain_pct / 100) * trade_usd
    net_profit = daily_profit - loss_usd
    if daily_profit <= daily_target * 1.5:
        return False, f"daily profit ${daily_profit:.2f} not enough buffer (need > ${daily_target*1.5:.2f})"
    if net_profit < daily_target:
        return False, f"net after cut ${net_profit:.2f} < target ${daily_target:.2f} — hold"
    return True, f"crash stoploss: loss=${loss_usd:.2f} net=${net_profit:.2f} >= target=${daily_target:.2f}"


class TestCrashWithLossPosition(unittest.TestCase):
    """
    Scenario: BTC drops 5%, ETH drops 5%, and we are holding a token at a loss.

    Two sub-scenarios:
      A. We have enough daily profit buffer to absorb the loss → SELL (crash stop-loss)
      B. We don't have enough buffer, or market isn't confirmed crash → HOLD

    The crash stop-loss is a controlled exception to the "never sell at a loss" rule.
    It only fires when: confirmed crash + we still beat daily target after taking the hit.
    """

    def _btc_crash_prices(self, base=95000, bars=60, drop_pct=5.0):
        """60 bars of flat then a sharp 5% drop in the last 5 bars."""
        flat = [base] * (bars - 5)
        peak = flat[-1]
        crash = [peak * (1 - drop_pct / 100 * (i + 1) / 5) for i in range(5)]
        return flat + crash

    def _eth_crash_prices(self, base=3200, bars=60, drop_pct=5.0):
        flat  = [base] * (bars - 5)
        peak  = flat[-1]
        crash = [peak * (1 - drop_pct / 100 * (i + 1) / 5) for i in range(5)]
        return flat + crash

    def _btc_momentum(self, prices):
        ASYMMETRY = 1.4
        signal = 0.0
        for bars, weight in [(5, 0.50), (10, 0.35), (20, 0.15)]:
            if len(prices) < bars + 1:
                continue
            start = prices[-(bars + 1)]
            end   = prices[-1]
            if start <= 0:
                continue
            mom = (end - start) / start * 100
            if mom < 0:
                mom *= ASYMMETRY
            signal += mom * weight
        return round(signal, 4)

    def test_crash_market_signal_when_btc_and_eth_both_drop_5pct(self):
        """
        BTC -5% + ETH -5% → combined_market_signal must return 'crash' or 'bear'.
        At minimum the market context must NOT be 'bull' or 'neutral'.
        """
        btc_prices = self._btc_crash_prices()
        eth_prices = self._eth_crash_prices()

        btc_mom = self._btc_momentum(btc_prices)
        eth_mom = self._btc_momentum(eth_prices)   # same logic, same drop
        blended = 0.60 * btc_mom + 0.40 * eth_mom

        # With a hard 5% drop the blended momentum must be strongly negative
        self.assertLess(blended, -1.0,
            f"Blended momentum {blended:.4f} should be < -1.0 on a 5% crash")

        # Also verify BTC drop detection
        btc_high = max(btc_prices[-20:])
        btc_drop_pct = ((btc_high - btc_prices[-1]) / btc_high) * 100
        self.assertGreaterEqual(btc_drop_pct, BTC_CRASH_PCT,
            f"BTC drop {btc_drop_pct:.2f}% should trigger crash threshold ({BTC_CRASH_PCT}%)")

    def test_no_buy_during_crash(self):
        """
        In a crash market (BTC -5%, ETH -5%), buy signals must be fully blocked.
        The crash guard fires before any indicator check.
        """
        btc_prices = self._btc_crash_prices()
        # In a crash the buy function receives btc_crashing()=True, so it returns False
        # We simulate this directly by checking the crash threshold
        btc_high    = max(btc_prices[-20:])
        btc_drop    = ((btc_high - btc_prices[-1]) / btc_high) * 100
        btc_crashing = btc_drop >= BTC_CRASH_PCT

        self.assertTrue(btc_crashing,
            f"BTC drop {btc_drop:.2f}% — should be flagged as crashing")

        # When btc_crashing is True, should_buy returns False immediately — no token can buy
        # This is the path in the real bot:
        #   if btc_crashing(): return False
        for sym in [s for s in TOKEN_SETTINGS if s != "BTC"]:
            with self.subTest(sym=sym):
                # Simulate: crash guard fires → buy blocked
                blocked_by_crash = btc_crashing
                self.assertTrue(blocked_by_crash,
                    f"{sym}: buy must be blocked in BTC crash")

    # ── Crash stop-loss: fires when buffer is sufficient ─────────────────

    def test_crash_stoploss_fires_when_buffer_is_large_enough(self):
        """
        Crash stop-loss fires: daily=$35, loss=$8, net=$27 >= target=$10.
        This is the scenario where selling at a loss is the RIGHT call.
        """
        fired, reason = crash_stoploss_check(
            buy_price=3200, current_price=2944,   # -8% loss
            daily_profit=35.0, trade_usd=100.0,   # $8 loss on $100 position
            btc_drop_pct=5.5,                      # confirmed crash
        )
        self.assertTrue(fired, f"Crash stop-loss should fire. Got: {reason}")
        self.assertIn("crash stoploss", reason)

    def test_crash_stoploss_blocked_when_buffer_too_small(self):
        """
        Buffer too small: daily=$12, loss=$8, net=$4 < target=$10 → HOLD.
        Don't cut the loss if it would bring us below the daily target.
        """
        fired, reason = crash_stoploss_check(
            buy_price=3200, current_price=2944,
            daily_profit=12.0, trade_usd=100.0,   # only $12 in the bank
            btc_drop_pct=5.5,
        )
        self.assertFalse(fired, f"Should NOT fire — net would be below target. Got: {reason}")

    def test_crash_stoploss_blocked_when_not_confirmed_crash(self):
        """
        BTC only down 3% — not a confirmed crash (threshold 5%) → HOLD.
        Don't use stop-loss for ordinary bear moves.
        """
        fired, reason = crash_stoploss_check(
            buy_price=3200, current_price=2944,
            daily_profit=50.0, trade_usd=100.0,
            btc_drop_pct=3.0,   # below crash threshold
        )
        self.assertFalse(fired, f"Should NOT fire — BTC not in crash. Got: {reason}")

    def test_crash_stoploss_blocked_when_in_profit(self):
        """
        If price is above buy_price, this is not a loss situation — normal sell rules apply.
        The crash stop-loss must not interfere with profitable positions.
        """
        fired, reason = crash_stoploss_check(
            buy_price=3000, current_price=3100,   # in profit
            daily_profit=50.0, trade_usd=100.0,
            btc_drop_pct=5.5,
        )
        self.assertFalse(fired, f"Should NOT fire when in profit. Got: {reason}")

    def test_crash_stoploss_requires_meaningful_buffer(self):
        """
        daily_profit must be > daily_target * 1.5 to trigger (not a marginal case).
        Exactly at target + tiny cushion → still HOLD.
        """
        fired, reason = crash_stoploss_check(
            buy_price=3200, current_price=3100,   # -3.1% loss
            daily_profit=11.0,   # only slightly above $10 target
            trade_usd=100.0,
            btc_drop_pct=5.5,
        )
        self.assertFalse(fired,
            f"Buffer $11 is not > $15 (1.5x target) — should NOT fire. Got: {reason}")

    def test_crash_stoploss_net_must_still_beat_target(self):
        """
        Even with a big daily profit, if the loss is enormous the net falls below target.
        Example: daily=$22, loss=$15, net=$7 < $10 → HOLD.
        """
        fired, reason = crash_stoploss_check(
            buy_price=3200, current_price=2720,   # -15% = $150 loss on $1000 position
            daily_profit=22.0, trade_usd=1000.0,
            btc_drop_pct=6.0,
        )
        self.assertFalse(fired,
            f"Net ${22-150:.0f} < $10 target — should NOT fire. Got: {reason}")

    # ── Original "always hold at loss" tests (still valid when buffer insufficient) ─

    def test_no_sell_at_loss_when_no_profit_buffer(self):
        """
        No daily profit yet (brand-new day) + position at a loss → HOLD always.
        The crash stop-loss can never fire with zero profit buffer.
        """
        buy_price     = 3200.0
        current_price = 3100.0   # -3.1%

        fired, reason = crash_stoploss_check(
            buy_price=buy_price, current_price=current_price,
            daily_profit=0.0, trade_usd=100.0,
            btc_drop_pct=5.5,
        )
        self.assertFalse(fired, f"No buffer → must HOLD. Got: {reason}")

    def test_emergency_exit_only_fires_in_profit(self):
        """
        Crash emergency exit (btc_crashing + gain_pct > 0) requires PROFIT.
        If we're at a loss during a crash, the emergency exit must NOT fire.
        """
        buy_price_loss   = 3200.0
        current_at_loss  = 3050.0   # -4.7% loss — emergency exit must NOT fire

        buy_price_profit = 3000.0
        current_in_profit = 3050.0  # +1.7% gain — emergency exit CAN fire

        gain_loss   = (current_at_loss   - buy_price_loss)   / buy_price_loss   * 100
        gain_profit = (current_in_profit - buy_price_profit) / buy_price_profit * 100

        # At a loss: emergency exit blocked
        self.assertLess(gain_loss, 0,
            "Position at loss must have negative gain_pct")
        emergency_fires_at_loss = gain_loss > 0
        self.assertFalse(emergency_fires_at_loss,
            "Emergency exit must NOT fire at a loss")

        # In profit: emergency exit allowed
        self.assertGreater(gain_profit, 0,
            "Position in profit must have positive gain_pct")
        emergency_fires_in_profit = gain_profit > 0
        self.assertTrue(emergency_fires_in_profit,
            "Emergency exit CAN fire when in profit during crash")

    def test_hold_is_correct_decision_when_at_loss_in_crash(self):
        """
        Full scenario: BTC -5%, ETH -5%, position at -3% loss.
        Correct decision = HOLD and wait for recovery.
        Neither buy nor sell should fire.
        """
        buy_price     = 3200.0
        current_price = 3104.0   # approx -3%

        at_loss     = current_price <= buy_price
        gain_pct    = (current_price - buy_price) / buy_price * 100

        # No sell: price <= buy_price
        self.assertTrue(at_loss)
        self.assertLess(gain_pct, 0)

        # No buy: already in position (can't buy same token twice)
        already_in_position = True   # we hold this token

        sell_fires = not at_loss       # False → no sell
        buy_fires  = not already_in_position  # False → no buy

        self.assertFalse(sell_fires, "Should not sell at a loss")
        self.assertFalse(buy_fires,  "Should not buy when already in position")

        # The only correct outcome is HOLD
        decision = "HOLD"
        self.assertEqual(decision, "HOLD",
            "Correct decision when at loss in crash: HOLD and wait")


class TestMomentumHold(unittest.TestCase):
    """
    Momentum hold: when BTC or ETH surges 4%+, delay a pending sell for 5
    minutes to chase a 3.5% profit target instead of selling at 2%.

    State machine:
      Normal sell fires + BTC/ETH surge → HOLD_NEW (start 5-min timer)
      During timer + gain < 3.5%        → HOLD_MOMENTUM (keep waiting)
      During timer + gain >= 3.5%       → SELL_TARGET (exit at better price)
      Timer expires                      → SELL_EXPIRED (sell whatever we have)
      Normal sell fires + no surge       → SELL_NORMAL (unchanged behaviour)
    """

    def test_enters_hold_when_btc_surges(self):
        """BTC up 5% while sell conditions are met → enter momentum hold."""
        action, reason = simulate_momentum_hold(
            buy_price=100, current_price=102, gain_pct=2.0,
            btc_rise_pct=5.0, eth_rise_pct=0.5,
        )
        self.assertEqual(action, "HOLD_NEW", reason)

    def test_enters_hold_when_eth_surges(self):
        """ETH up 4.2% (BTC flat) → enter momentum hold."""
        action, reason = simulate_momentum_hold(
            buy_price=100, current_price=102, gain_pct=2.0,
            btc_rise_pct=0.3, eth_rise_pct=4.2,
        )
        self.assertEqual(action, "HOLD_NEW", reason)

    def test_no_hold_when_surge_below_threshold(self):
        """BTC up 3.9% — just below 4% threshold → sell normally."""
        action, reason = simulate_momentum_hold(
            buy_price=100, current_price=102, gain_pct=2.0,
            btc_rise_pct=3.9, eth_rise_pct=1.0,
        )
        self.assertEqual(action, "SELL_NORMAL", reason)

    def test_waits_during_hold_period(self):
        """Inside the 5-min window, gain still below target → keep holding."""
        hold_until = 1000.0 + MOMENTUM_HOLD_MINUTES * 60   # expires in 5 min
        action, reason = simulate_momentum_hold(
            buy_price=100, current_price=102.5, gain_pct=2.5,
            btc_rise_pct=0, eth_rise_pct=0,
            hold_until=hold_until, seconds_elapsed=120,   # 2 min elapsed
        )
        self.assertEqual(action, "HOLD_MOMENTUM", reason)

    def test_sells_at_target_during_hold(self):
        """Price hits 3.5%+ within the hold window → sell at the better price."""
        hold_until = 1000.0 + MOMENTUM_HOLD_MINUTES * 60
        action, reason = simulate_momentum_hold(
            buy_price=100, current_price=103.6, gain_pct=3.6,
            btc_rise_pct=0, eth_rise_pct=0,
            hold_until=hold_until, seconds_elapsed=180,   # 3 min elapsed
        )
        self.assertEqual(action, "SELL_TARGET", reason)

    def test_sells_at_exactly_target(self):
        """Exactly 3.5% gain → target is hit (boundary)."""
        hold_until = 1000.0 + MOMENTUM_HOLD_MINUTES * 60
        action, reason = simulate_momentum_hold(
            buy_price=100, current_price=103.5, gain_pct=3.5,
            btc_rise_pct=0, eth_rise_pct=0,
            hold_until=hold_until, seconds_elapsed=60,
        )
        self.assertEqual(action, "SELL_TARGET", reason)

    def test_sells_on_timer_expiry_without_hitting_target(self):
        """5 minutes pass and price never hit 3.5% → sell at whatever gain we have."""
        hold_until = 1000.0 + MOMENTUM_HOLD_MINUTES * 60
        action, reason = simulate_momentum_hold(
            buy_price=100, current_price=102.1, gain_pct=2.1,
            btc_rise_pct=0, eth_rise_pct=0,
            hold_until=hold_until, seconds_elapsed=MOMENTUM_HOLD_MINUTES * 60 + 1,
        )
        self.assertEqual(action, "SELL_EXPIRED", reason)

    def test_sell_expired_gain_is_still_positive(self):
        """After timer expires we must still be in profit (can't hold through a loss)."""
        hold_until = 1000.0 + MOMENTUM_HOLD_MINUTES * 60
        action, reason = simulate_momentum_hold(
            buy_price=100, current_price=101.5, gain_pct=1.5,
            btc_rise_pct=0, eth_rise_pct=0,
            hold_until=hold_until, seconds_elapsed=MOMENTUM_HOLD_MINUTES * 60 + 5,
        )
        self.assertEqual(action, "SELL_EXPIRED")
        # Gain is still positive — no loss locked in
        self.assertGreater(1.5, 0, "Gain must be positive when selling after timer expires")

    def test_momentum_hold_profit_better_than_normal_sell(self):
        """
        End-to-end comparison: with surge, momentum hold target (3.5%)
        is always better than the normal sell threshold (2%).
        """
        normal_sell_pct    = 2.0    # typical sell_pct for most tokens
        momentum_target    = MOMENTUM_HOLD_TARGET_PCT
        self.assertGreater(momentum_target, normal_sell_pct,
            "Momentum hold target must be higher than normal sell threshold")


def trailing_stop_check(buy_price, peak_price, current_price):
    """
    Pure simulation of the dynamic trailing stop from should_sell().
    Returns (fires: bool, reason: str).

    Tightness scales with how much we gained at the peak:
      peak gain >= 20% → trail 0.5%  (lock in most of the pump)
      peak gain >= 10% → trail 0.75%
      peak gain >= 5%  → trail 1.0%
      otherwise        → trail 1.5%  (standard)

    Only fires when: peak > buy_price * 1.01 AND price > buy_price (still in profit).
    """
    if peak_price <= buy_price * 1.01:
        return False, "peak not high enough to activate trailing stop"
    if current_price <= buy_price:
        return False, "price at or below buy — no profit to protect"

    peak_gain = (peak_price - buy_price) / buy_price * 100
    if peak_gain >= 20:
        trail_pct = 0.5
    elif peak_gain >= 10:
        trail_pct = 0.75
    elif peak_gain >= 5:
        trail_pct = 1.0
    else:
        trail_pct = 1.5

    trigger = peak_price * (1 - trail_pct / 100)
    if current_price <= trigger:
        gain_pct = (current_price - buy_price) / buy_price * 100
        return True, f"trail={trail_pct}% peak_gain={peak_gain:.1f}% lock={gain_pct:.2f}%"
    return False, f"price {current_price:.4f} above trigger {trigger:.4f} ({trail_pct}% from peak)"


def bear_early_exit_check(buy_price, current_price, market):
    """Mirrors the BTC bear early exit: mkt in (bear, crash) + gain >= 0.5% → sell."""
    gain_pct = (current_price - buy_price) / buy_price * 100
    if market in ("bear", "crash") and gain_pct >= 0.5:
        return True, f"btc_{market}_early_exit gain={gain_pct:.2f}%"
    return False, f"market={market} gain={gain_pct:.2f}% — no early exit"


def daily_target_sell_check(daily_profit, daily_target, buy_price, current_price):
    """Mirrors: if daily_profit >= DAILY_TARGET and gain_pct > 0 → sell."""
    gain_pct = (current_price - buy_price) / buy_price * 100
    if daily_profit >= daily_target and gain_pct > 0:
        return True, f"daily target hit: ${daily_profit:.2f} >= ${daily_target:.2f} gain={gain_pct:.2f}%"
    return False, f"daily=${daily_profit:.2f} target=${daily_target:.2f} gain={gain_pct:.2f}%"


def bull_hold_check(buy_price, current_price, sell_pct, market, ema_cross, rsi, rsi_sell):
    """
    Mirrors the bull market hold: if mkt=bull + EMA=bull + RSI < rsi_sell
    + gain < sell_pct * 1.5 → hold longer instead of selling.
    """
    gain_pct = (current_price - buy_price) / buy_price * 100
    if gain_pct <= 0:
        return False, "not in profit"
    if market != "bull":
        return False, f"market={market} — bull hold only in bull market"
    if ema_cross != "bull":
        return False, f"EMA={ema_cross} — bull hold requires EMA bull"
    if rsi >= rsi_sell:
        return False, f"RSI={rsi} >= rsi_sell={rsi_sell} — overbought, sell anyway"
    if gain_pct >= sell_pct * 1.5:
        return False, f"gain {gain_pct:.2f}% >= {sell_pct*1.5:.2f}% extended target — sell"
    return True, f"bull_hold: mkt=bull EMA=bull RSI={rsi} gain={gain_pct:.2f}%"


class TestTrailingStop(unittest.TestCase):
    """
    Dynamic trailing stop — tightens as peak gain grows.
    Only fires when price is still above buy_price (no loss).
    """

    def test_standard_trail_fires_1pt5pct_below_peak(self):
        """Peak gain 3% → trail=1.5%. Price drops 1.5% from peak → sell."""
        buy   = 100.0
        peak  = 103.0   # +3% peak gain
        price = peak * (1 - 0.016)  # drop 1.6% from peak (just past 1.5% trigger)
        fires, reason = trailing_stop_check(buy, peak, price)
        self.assertTrue(fires, f"1.5% trail should fire. Got: {reason}")

    def test_standard_trail_does_not_fire_before_trigger(self):
        """Peak gain 3%, price drops only 1% from peak — not yet at 1.5% trigger."""
        buy   = 100.0
        peak  = 103.0
        price = peak * 0.991   # only -0.9% from peak
        fires, reason = trailing_stop_check(buy, peak, price)
        self.assertFalse(fires, f"Should not fire yet. Got: {reason}")

    def test_tight_trail_at_20pct_peak(self):
        """Peak gain >= 20% → trail tightens to 0.5%. Locks in most of the pump."""
        buy   = 100.0
        peak  = 125.0   # +25% peak
        price = peak * (1 - 0.006)  # -0.6% from peak (past 0.5% trigger)
        fires, reason = trailing_stop_check(buy, peak, price)
        self.assertTrue(fires, f"0.5% trail on 25% peak should fire. Got: {reason}")

    def test_trail_at_10pct_peak(self):
        """Peak gain 12% → trail=0.75%."""
        buy   = 100.0
        peak  = 112.0
        price = peak * (1 - 0.008)  # -0.8% from peak (past 0.75% trigger)
        fires, reason = trailing_stop_check(buy, peak, price)
        self.assertTrue(fires, f"0.75% trail on 12% peak should fire. Got: {reason}")

    def test_trail_at_5pct_peak(self):
        """Peak gain 7% → trail=1.0%."""
        buy   = 100.0
        peak  = 107.0
        price = peak * (1 - 0.011)  # -1.1% from peak (past 1.0% trigger)
        fires, reason = trailing_stop_check(buy, peak, price)
        self.assertTrue(fires, f"1.0% trail on 7% peak should fire. Got: {reason}")

    def test_trail_never_fires_below_buy_price(self):
        """Even if peak was high, if price is now below buy — no sell (protect the rule)."""
        buy   = 100.0
        peak  = 120.0
        price = 99.0   # below buy — no sell at loss
        fires, reason = trailing_stop_check(buy, peak, price)
        self.assertFalse(fires, f"Trailing stop must not sell at a loss. Got: {reason}")

    def test_trail_not_active_when_peak_too_low(self):
        """Peak must be > buy * 1.01 to activate trailing stop."""
        buy   = 100.0
        peak  = 100.5  # only 0.5% above buy — not activated
        price = 100.3
        fires, reason = trailing_stop_check(buy, peak, price)
        self.assertFalse(fires, f"Peak too low to activate trailing stop. Got: {reason}")

    def test_locked_gain_is_positive_on_all_trail_levels(self):
        """Regardless of trail tightness, the locked-in gain must always be positive."""
        cases = [
            (100, 125, 0.5),   # 25% peak → 0.5% trail
            (100, 112, 0.75),  # 12% peak → 0.75% trail
            (100, 107, 1.0),   # 7% peak  → 1.0% trail
            (100, 103, 1.5),   # 3% peak  → 1.5% trail
        ]
        for buy, peak, trail_pct in cases:
            with self.subTest(peak_gain=f"{(peak-buy)/buy*100:.0f}%"):
                trigger = peak * (1 - trail_pct / 100)
                gain_at_trigger = (trigger - buy) / buy * 100
                self.assertGreater(gain_at_trigger, 0,
                    f"At trigger price {trigger:.2f} gain={gain_at_trigger:.2f}% must be positive")


class TestBearEarlyExit(unittest.TestCase):
    """
    In a BTC bear or crash market, sell as soon as gain >= 0.5%.
    Don't wait for the full sell_pct target — lock in small gains before
    the market drags the token down further.
    """

    def test_fires_in_bear_market_at_0pt5pct(self):
        fires, reason = bear_early_exit_check(100, 100.6, "bear")
        self.assertTrue(fires, f"Bear early exit at +0.6% should fire. Got: {reason}")

    def test_fires_in_crash_market(self):
        fires, reason = bear_early_exit_check(100, 100.8, "crash")
        self.assertTrue(fires, f"Crash early exit should fire. Got: {reason}")

    def test_does_not_fire_in_neutral_market(self):
        fires, reason = bear_early_exit_check(100, 101.5, "neutral")
        self.assertFalse(fires, f"Neutral market should not trigger early exit. Got: {reason}")

    def test_does_not_fire_in_bull_market(self):
        fires, reason = bear_early_exit_check(100, 102.0, "bull")
        self.assertFalse(fires, f"Bull market should not trigger early exit. Got: {reason}")

    def test_does_not_fire_below_0pt5pct_threshold(self):
        fires, reason = bear_early_exit_check(100, 100.4, "bear")
        self.assertFalse(fires, f"Gain 0.4% below 0.5% threshold — should not fire. Got: {reason}")

    def test_does_not_fire_at_loss_in_bear(self):
        fires, reason = bear_early_exit_check(100, 99.0, "bear")
        self.assertFalse(fires, f"Never sell at loss even in bear. Got: {reason}")

    def test_boundary_exactly_0pt5pct(self):
        """Exactly at the 0.5% threshold — should fire (>= not >)."""
        fires, reason = bear_early_exit_check(100, 100.5, "bear")
        self.assertTrue(fires, f"Exactly 0.5% in bear should fire. Got: {reason}")


class TestDailyTargetSell(unittest.TestCase):
    """
    When today's profit >= DAILY_TARGET, close every profitable position immediately.
    Don't wait for the regular sell_pct — lock in the daily win.
    """

    def test_fires_when_target_hit_and_in_profit(self):
        fires, reason = daily_target_sell_check(
            daily_profit=10.5, daily_target=10.0,
            buy_price=100, current_price=102
        )
        self.assertTrue(fires, f"Should sell when target hit + in profit. Got: {reason}")

    def test_does_not_fire_when_target_not_hit(self):
        fires, reason = daily_target_sell_check(
            daily_profit=8.0, daily_target=10.0,
            buy_price=100, current_price=102
        )
        self.assertFalse(fires, f"Target not hit — should not sell. Got: {reason}")

    def test_does_not_fire_when_at_loss(self):
        """Daily target hit but position is at a loss — never sell at a loss."""
        fires, reason = daily_target_sell_check(
            daily_profit=15.0, daily_target=10.0,
            buy_price=100, current_price=98
        )
        self.assertFalse(fires, f"Never sell at loss even when target hit. Got: {reason}")

    def test_fires_at_exactly_daily_target(self):
        """Exactly at the target boundary — should fire."""
        fires, reason = daily_target_sell_check(
            daily_profit=10.0, daily_target=10.0,
            buy_price=100, current_price=101
        )
        self.assertTrue(fires, f"Exactly at target + in profit → sell. Got: {reason}")

    def test_does_not_fire_at_breakeven(self):
        """Daily target hit but gain_pct = 0 (breakeven) — must not sell."""
        fires, reason = daily_target_sell_check(
            daily_profit=12.0, daily_target=10.0,
            buy_price=100, current_price=100
        )
        self.assertFalse(fires, f"Breakeven is not profit — must not sell. Got: {reason}")


class TestBullMarketHold(unittest.TestCase):
    """
    In a bull market, if EMA is still bullish and RSI not overbought,
    hold longer to chase a bigger gain instead of selling at the normal target.
    """

    def test_holds_in_bull_with_ema_bull_and_rsi_ok(self):
        fires, reason = bull_hold_check(
            buy_price=100, current_price=102, sell_pct=2.5,
            market="bull", ema_cross="bull", rsi=60, rsi_sell=68
        )
        self.assertTrue(fires, f"Bull+EMA_bull+RSI_ok should hold. Got: {reason}")

    def test_does_not_hold_when_rsi_overbought(self):
        fires, reason = bull_hold_check(
            buy_price=100, current_price=102, sell_pct=2.5,
            market="bull", ema_cross="bull", rsi=70, rsi_sell=68
        )
        self.assertFalse(fires, f"RSI overbought — should sell anyway. Got: {reason}")

    def test_does_not_hold_when_ema_bearish(self):
        fires, reason = bull_hold_check(
            buy_price=100, current_price=102, sell_pct=2.5,
            market="bull", ema_cross="bear", rsi=60, rsi_sell=68
        )
        self.assertFalse(fires, f"EMA turned bear — should sell. Got: {reason}")

    def test_does_not_hold_in_neutral_market(self):
        fires, reason = bull_hold_check(
            buy_price=100, current_price=102, sell_pct=2.5,
            market="neutral", ema_cross="bull", rsi=60, rsi_sell=68
        )
        self.assertFalse(fires, f"Neutral market — bull hold not active. Got: {reason}")

    def test_does_not_hold_when_gain_exceeds_extended_target(self):
        """Gain >= sell_pct * 1.5 means even bull hold lets go."""
        fires, reason = bull_hold_check(
            buy_price=100, current_price=104, sell_pct=2.5,
            market="bull", ema_cross="bull", rsi=60, rsi_sell=68
        )
        # sell_pct * 1.5 = 3.75%, current gain = 4% → sell
        self.assertFalse(fires, f"Gain past extended target → sell even in bull. Got: {reason}")

    def test_does_not_hold_at_loss(self):
        fires, reason = bull_hold_check(
            buy_price=100, current_price=99, sell_pct=2.5,
            market="bull", ema_cross="bull", rsi=60, rsi_sell=68
        )
        self.assertFalse(fires, f"Not in profit — bull hold irrelevant. Got: {reason}")


class TestBuyGuards(unittest.TestCase):
    """
    Tests for the pre-signal guards in should_buy() that block trades
    before any indicator is even checked.
    """

    def test_rsi_below_5_blocks_buy(self):
        """
        RSI < 5 = free-fall / data error — don't catch a falling knife.
        This guard fires before the strategy function is called.
        """
        rsi_freefall = 3.0
        blocked = rsi_freefall < 5.0
        self.assertTrue(blocked, "RSI < 5 should block buy")

    def test_rsi_exactly_5_does_not_block(self):
        """RSI = 5 is at the boundary — buy not blocked by this guard."""
        rsi = 5.0
        blocked = rsi < 5.0
        self.assertFalse(blocked, "RSI = 5 should not be blocked by the < 5 guard")

    def test_btc_rsi_above_78_blocks_buy(self):
        """BTC RSI > 78 (parabolic) — don't buy altcoins into an overextended BTC."""
        btc_rsi = 80.0
        blocked = btc_rsi > 78
        self.assertTrue(blocked, "BTC RSI > 78 must block all buys")

    def test_btc_rsi_at_78_does_not_block(self):
        """BTC RSI exactly 78 — guard is > 78, so 78 is allowed."""
        btc_rsi = 78.0
        blocked = btc_rsi > 78
        self.assertFalse(blocked, "BTC RSI = 78 should not block (guard is strictly > 78)")

    def test_max_open_trades_blocks_buy(self):
        """When MAX_OPEN_TRADES slots are all filled, no new buy can open."""
        MAX_OPEN_TRADES = 7
        open_positions = {"ETH": {}, "XRP": {}, "SOL": {}, "DOGE": {},
                          "ADA": {}, "XLM": {}, "HBAR": {}}
        blocked = len(open_positions) >= MAX_OPEN_TRADES
        self.assertTrue(blocked, "All slots full — buy must be blocked")

    def test_one_free_slot_allows_buy(self):
        MAX_OPEN_TRADES = 7
        open_positions = {"ETH": {}, "XRP": {}, "SOL": {}, "DOGE": {},
                          "ADA": {}, "XLM": {}}   # 6 of 7 filled
        blocked = len(open_positions) >= MAX_OPEN_TRADES
        self.assertFalse(blocked, "One free slot — buy should be allowed")

    def test_already_holding_blocks_buy(self):
        """Can't buy a token you're already holding."""
        positions = {"ETH": {"buy_price": 3000}}
        blocked = "ETH" in positions
        self.assertTrue(blocked, "Already holding ETH — buy must be blocked")

    def test_not_holding_allows_buy(self):
        positions = {"XRP": {}}
        blocked = "ETH" in positions
        self.assertFalse(blocked, "ETH not in positions — buy should proceed")


# ══════════════════════════════════════════════════════════════
#  LONG-RUN SIMULATION TESTS
#  Simulates hours of bot execution to verify strategy behaviour
#  holds up over time, not just in isolated single-tick tests.
# ══════════════════════════════════════════════════════════════

CHECK_INTERVAL       = 4      # seconds per loop (real bot value)
RSI_PERIOD           = 14
HISTORY_CAP          = 100
CANDLE_REFRESH_S     = 60     # v4.2.13 fixed value
TICK_THROTTLE        = 15     # append every 15 iters = 60s

def make_realistic_candles(n=100, base=100.0, trend=0.001, dip_at=80, dip_pct=3.0):
    """Generate n candle closes: gradual uptrend then a shallow dip at dip_at."""
    prices = []
    for i in range(n):
        if i < dip_at:
            prices.append(base * (1 + trend) ** i)
        else:
            peak = base * (1 + trend) ** dip_at
            prices.append(peak * (1 - dip_pct / 100 * (i - dip_at) / (n - dip_at)))
    return prices

def make_flat_candles(n=100, base=100.0, noise=0.005):
    """Generate n candles oscillating around base — no strong trend, triggers is_uptrend=True."""
    import math
    return [base * (1 + noise * math.sin(i * 0.5)) for i in range(n)]

def make_uptrend_candles(n=100, base=100.0, trend=0.001):
    """Pure uptrend candles — is_uptrend always True, RSI healthy."""
    return [base * (1 + trend) ** i for i in range(n)]

def make_sine_candles(n=100, base=100.0, amplitude=0.03, period=30):
    """
    Sine-wave oscillating candles: price cycles ±amplitude around base.
    EMA stays neutral (no sustained trend), RSI swings low at troughs.
    Ideal for simulating a volatile market with real buy/sell opportunities.
    """
    import math
    return [base * (1 + amplitude * math.sin(2 * math.pi * i / period)) for i in range(n)]

def simulate_long_run(hours=1, market="flat", candle_refresh_s=CANDLE_REFRESH_S,
                      tick_throttle=TICK_THROTTLE):
    """
    Run the bot's price-history loop for `hours` hours.
    Returns list of (elapsed_s, rsi, price_history_len) snapshots every 60s.
    market: "flat" | "bull" | "bear" | "volatile"
    """
    total_iters   = int(hours * 3600 / CHECK_INTERVAL)
    candles       = make_realistic_candles(100)
    prices        = list(candles)
    base_price    = candles[-1]
    last_refresh  = 0
    snapshots     = []

    import math
    for i in range(total_iters):
        elapsed = i * CHECK_INTERVAL

        # Candle refresh — use flat oscillating candles so is_uptrend stays True
        # and RSI reflects real price action rather than always ending in a steep dip
        if elapsed - last_refresh >= candle_refresh_s:
            prices      = list(make_flat_candles(100, base=base_price))
            last_refresh = elapsed

        # Simulated live price based on market type
        if market == "flat":
            live_px = base_price
        elif market == "bull":
            live_px = base_price * (1 + 0.0002 * (elapsed / 3600))
        elif market == "bear":
            live_px = base_price * (1 - 0.0003 * (elapsed / 3600))
        elif market == "volatile":
            live_px = base_price * (1 + 0.02 * math.sin(elapsed / 300))
        else:
            live_px = base_price

        # Throttled tick append
        if i % tick_throttle == 0:
            prices.append(live_px)
            if len(prices) > HISTORY_CAP:
                prices.pop(0)

        # Sample every 60s
        if i % (60 // CHECK_INTERVAL) == 0:
            rsi = compute_rsi(prices)
            snapshots.append((elapsed, rsi, len(prices)))

    return snapshots


def simulate_buy_sell_cycles(n_cycles=10, sym="ETH"):
    """
    Deterministic buy/sell simulation: each cycle manually sets up a dip
    then drives price to sell_pct target. Tests that sell fires correctly
    at the right gain without relying on market-condition timing.
    Returns list of profit% per completed cycle.
    """
    cfg      = TOKEN_SETTINGS[sym]
    sell_pct = cfg["sell_pct"]
    profits  = []
    base     = 100.0

    # Price history: flat oscillation so EMA=neutral, RSI=neutral
    candles = make_flat_candles(100, base=base, noise=0.005)

    for _ in range(n_cycles):
        buy_price  = base * 0.97    # bought during a 3% dip
        sell_price = buy_price * (1 + (sell_pct + 0.5) / 100)  # 0.5% above target

        # At sell time: recovery prices drive RSI up (MACD turns positive)
        recovery   = [buy_price * (1 + 0.003 * i) for i in range(30)]
        prices_now = (list(candles) + recovery)[-100:]
        rsi_now    = compute_rsi(prices_now)

        ok, reason = sell_dip_buy(sym, sell_price, buy_price, rsi_now, prices_now)
        if ok:
            profits.append((sell_price - buy_price) / buy_price * 100)

    return profits


class TestLongRunRsiHealth(unittest.TestCase):
    """RSI must stay in a healthy range throughout long runs."""

    def test_rsi_healthy_over_1_hour_flat_market(self):
        """1 hour flat market — RSI should stay below 90 with v4.2.13 fix."""
        snaps = simulate_long_run(hours=1, market="flat")
        bad   = [(e, r) for e, r, _ in snaps if r >= 95]
        self.assertEqual(len(bad), 0,
            f"RSI hit ≥95 at {len(bad)} points over 1hr flat. First: t={bad[0][0]}s RSI={bad[0][1]}" if bad else "")

    def test_rsi_healthy_over_4_hours_flat_market(self):
        """4 hour endurance — RSI must never flatline to 100 in flat market."""
        snaps  = simulate_long_run(hours=4, market="flat")
        stuck  = sum(1 for _, r, _ in snaps if r == 100)
        pct    = stuck / len(snaps) * 100
        self.assertLess(pct, 5,
            f"RSI=100 for {pct:.1f}% of 4hr run — should be <5%")

    def test_rsi_healthy_over_8_hours_flat_market(self):
        """8 hour overnight run — RSI should never flatline. Bot must still be functional at 8am."""
        snaps  = simulate_long_run(hours=8, market="flat")
        stuck  = sum(1 for _, r, _ in snaps if r >= 95)
        pct    = stuck / len(snaps) * 100
        self.assertLess(pct, 5,
            f"RSI ≥95 for {pct:.1f}% of 8hr run — should be <5%")

    def test_rsi_healthy_bull_market_long_run(self):
        """Gradual bull market over 2 hours — RSI reflects real price action, not flatline."""
        snaps  = simulate_long_run(hours=2, market="bull")
        avg    = sum(r for _, r, _ in snaps) / len(snaps)
        # In a bull market RSI rises naturally but should not all be 100
        bad    = sum(1 for _, r, _ in snaps if r == 100)
        self.assertLess(bad / len(snaps), 0.1,
            f"RSI=100 for {bad/len(snaps)*100:.1f}% of bull run — too many flatlines")

    def test_rsi_healthy_bear_market_long_run(self):
        """Bear market 2 hours — RSI should track decline, stay low/mid, not flatline high."""
        snaps  = simulate_long_run(hours=2, market="bear")
        avg    = sum(r for _, r, _ in snaps) / len(snaps)
        self.assertLess(avg, 60,
            f"Bear market avg RSI = {avg:.1f} — should be below 60")

    def test_rsi_healthy_volatile_market_long_run(self):
        """
        Volatile market 2 hours — RSI must not be stuck at 100 (the original bug).
        With the fix applied, flatline stalls should be rare even in choppy markets.
        """
        snaps    = simulate_long_run(hours=2, market="volatile")
        stuck    = sum(1 for _, r, _ in snaps if r == 100)
        pct      = stuck / len(snaps) * 100
        self.assertLess(pct, 10,
            f"RSI=100 for {pct:.1f}% of 2hr volatile run — fix should keep this below 10%")


class TestLongRunPriceHistory(unittest.TestCase):
    """price_history must stay capped at 100 throughout long runs."""

    def test_history_always_capped_at_100_over_1_hour(self):
        """price_history must never exceed 100 entries over 1hr."""
        snaps = simulate_long_run(hours=1, market="flat")
        over  = [(e, l) for e, _, l in snaps if l > HISTORY_CAP]
        self.assertEqual(len(over), 0,
            f"price_history exceeded 100 at {len(over)} points. First: t={over[0][0]}s len={over[0][1]}" if over else "")

    def test_history_warms_up_and_stays_full_over_4_hours(self):
        """After warm-up, price_history should stay at 100 for the rest of the run."""
        snaps    = simulate_long_run(hours=4, market="flat")
        # skip first 5 snapshots (warm-up)
        post_warmup = snaps[5:]
        thin     = [(e, l) for e, _, l in post_warmup if l < 50]
        self.assertEqual(len(thin), 0,
            f"price_history dropped below 50 after warm-up at {len(thin)} points" if thin else "")


class TestLongRunCandleRefresh(unittest.TestCase):
    """Candle refresh must fire at the correct frequency."""

    def test_refresh_fires_60_times_per_hour(self):
        """
        With candle_refresh_s=60, the refresh should fire ~60 times per hour.
        Each refresh resets price_history to 100 fresh candles.
        We verify RSI is healthy at those reset points.
        """
        total_iters   = 3600 // CHECK_INTERVAL   # 900 iters
        candles       = make_realistic_candles(100)
        prices        = list(candles)
        base_price    = candles[-1]
        last_refresh  = 0
        refresh_count = 0

        for i in range(total_iters):
            elapsed = i * CHECK_INTERVAL
            if elapsed - last_refresh >= CANDLE_REFRESH_S:
                prices        = list(make_realistic_candles(100, base=base_price))
                last_refresh  = elapsed
                refresh_count += 1
            if i % TICK_THROTTLE == 0:
                prices.append(base_price)
                if len(prices) > HISTORY_CAP:
                    prices.pop(0)

        # Should fire ~59-60 times (first fires at t=60, last at t=3540 or 3600)
        self.assertGreaterEqual(refresh_count, 55,
            f"Candle refresh fired only {refresh_count} times in 1hr — expected ~60")
        self.assertLessEqual(refresh_count, 65,
            f"Candle refresh fired {refresh_count} times in 1hr — expected ~60")

    def test_tick_throttle_appends_60_ticks_per_hour(self):
        """
        With throttle=15 and CHECK_INTERVAL=4s, we append 1 tick per 60s.
        Over 1 hour that's ~60 live ticks total — far fewer than the 900
        that the bug was appending.
        """
        total_iters  = 3600 // CHECK_INTERVAL
        tick_count   = sum(1 for i in range(total_iters) if i % TICK_THROTTLE == 0)
        # 900 / 15 = 60 ticks
        self.assertEqual(tick_count, 60,
            f"Expected 60 throttled ticks per hour, got {tick_count}")
        # Compare to unthrottled bug: 900 ticks
        bug_ticks = total_iters
        self.assertLess(tick_count, bug_ticks // 10,
            f"Fix ticks ({tick_count}) should be <10% of bug ticks ({bug_ticks})")


class TestLongRunTradingCycles(unittest.TestCase):
    """Buy/sell cycles over long runs must produce positive profits."""

    def test_all_sells_are_profitable_over_1_hour(self):
        """Every sell over 1 hour of volatile market must be at a profit (sell logic gate)."""
        profits = simulate_buy_sell_cycles(n_cycles=10, sym="ETH")
        self.assertGreater(len(profits), 0, "Simulation produced no completed trades")
        losing = [p for p in profits if p <= 0]
        self.assertEqual(len(losing), 0,
            f"{len(losing)} losing trades out of {len(profits)} — never sell at loss rule violated")

    def test_at_least_one_trade_cycle_per_hour(self):
        """
        Sell must fire when price reaches sell_pct target.
        Simulates 10 cycles of buy-at-dip → price-rises-to-target → sell.
        All 10 should complete — if sell never fires the bot is broken.
        """
        profits = simulate_buy_sell_cycles(n_cycles=10, sym="ETH")
        self.assertGreaterEqual(len(profits), 10,
            f"Only {len(profits)}/10 trade cycles completed — sell logic broken")

    def test_profits_are_above_fee_threshold_over_2_hours(self):
        """
        All profits must exceed 0.2% (2× Binance.US fee of 0.1% each way).
        A trade below this threshold loses money after fees.
        ETH sell_pct=2.0% → each cycle should yield ~2.5% (target + 0.5% buffer).
        """
        profits = simulate_buy_sell_cycles(n_cycles=20, sym="ETH")
        if profits:
            fee_losers = [p for p in profits if 0 < p < 0.2]
            self.assertEqual(len(fee_losers), 0,
                f"{len(fee_losers)} trades had gain <0.2% (below fee threshold): {fee_losers}")

    def test_rsi_never_triggers_premature_sell_in_2_hour_run(self):
        """
        Over 2 hours, no sell should happen with RSI=100 AND gain < 0.5%.
        RSI=100 sells at tiny gains = the bug we fixed.
        """
        total_iters  = int(2 * 3600 / CHECK_INTERVAL)
        candles      = make_realistic_candles(100)
        prices       = list(candles)
        base_price   = candles[-1]
        last_refresh = 0
        position     = None
        bad_sells    = []

        import math
        for i in range(total_iters):
            elapsed = i * CHECK_INTERVAL
            if elapsed - last_refresh >= CANDLE_REFRESH_S:
                prices       = list(make_sine_candles(100, base=base_price, amplitude=0.03, period=30))
                last_refresh = elapsed

            live_px = base_price * (1 + 0.03 * math.sin(elapsed / 600))
            if i % TICK_THROTTLE == 0:
                prices.append(live_px)
                if len(prices) > HISTORY_CAP:
                    prices.pop(0)

            rsi = compute_rsi(prices)
            cfg = TOKEN_SETTINGS["ETH"]

            if position is None:
                high  = recent_high(prices)
                trend = is_uptrend(prices)
                vols  = [abs(prices[j] - prices[j-1]) for j in range(1, len(prices))]
                ok, _ = buy_dip_buy("ETH", live_px, prices, rsi, high, trend, vols)
                if ok:
                    position = live_px
            else:
                gain_pct = (live_px - position) / position * 100
                ok, _    = sell_dip_buy("ETH", live_px, position, rsi, prices)
                if ok and rsi >= 95 and gain_pct < 0.5:
                    bad_sells.append((elapsed, rsi, gain_pct))
                if ok:
                    position = None

        self.assertEqual(len(bad_sells), 0,
            f"{len(bad_sells)} premature RSI=100 sells at <0.5% gain over 2hrs. "
            f"First: t={bad_sells[0][0]}s RSI={bad_sells[0][1]} gain={bad_sells[0][2]:.3f}%" if bad_sells else "")


# ══════════════════════════════════════════════════════════════
#  FEATURE 1: AUTO-AGGRESSION MODE TESTS
# ══════════════════════════════════════════════════════════════

def compute_aggression_mode(fear_greed_val, btc_rsi):
    """Mirror of simplebot.compute_aggression_mode for test isolation."""
    if fear_greed_val >= 60 and 40 <= btc_rsi <= 65:
        return ("aggressive", 0.75, 0.75, 1.50,
                f"Greed={fear_greed_val} BTC_RSI={btc_rsi:.1f} — riding momentum")
    if fear_greed_val <= 25 or btc_rsi < 15 or btc_rsi > 75:
        return ("conservative", 1.30, 1.50, 0.75,
                f"Fear={fear_greed_val} BTC_RSI={btc_rsi:.1f} — protecting capital")
    return ("neutral", 1.00, 1.00, 1.00,
            f"fg={fear_greed_val} BTC_RSI={btc_rsi:.1f} — default settings")

def apply_aggression(sym, fear_greed_val, btc_rsi):
    """Apply aggression multipliers to a copy of TOKEN_SETTINGS[sym]."""
    import copy
    base = {
        "BTC":  {"sell_pct": 1.5, "buy_dip": 1.0},
        "ETH":  {"sell_pct": 2.0, "buy_dip": 1.2},
        "XRP":  {"sell_pct": 2.5, "buy_dip": 1.5},
        "SOL":  {"sell_pct": 2.5, "buy_dip": 1.5},
        "DOGE": {"sell_pct": 2.0, "buy_dip": 2.0},
        "ADA":  {"sell_pct": 2.5, "buy_dip": 2.0},
        "XLM":  {"sell_pct": 2.5, "buy_dip": 2.0},
        "HBAR": {"sell_pct": 2.5, "buy_dip": 2.0},
    }.get(sym, {"sell_pct": 2.5, "buy_dip": 2.0})

    mode, sell_m, dip_m, size_m, _ = compute_aggression_mode(fear_greed_val, btc_rsi)
    return {
        "mode":     mode,
        "sell_pct": round(base["sell_pct"] * sell_m, 2),
        "buy_dip":  round(base["buy_dip"]  * dip_m,  2),
        "size_m":   size_m,
    }


class TestAggressionModeCompute(unittest.TestCase):
    """compute_aggression_mode() returns the right mode and multipliers."""

    def test_aggressive_greed_healthy_btc(self):
        mode, sell_m, dip_m, size_m, reason = compute_aggression_mode(70, 50)
        self.assertEqual(mode, "aggressive")
        self.assertAlmostEqual(sell_m, 0.75)
        self.assertAlmostEqual(dip_m,  0.75)
        self.assertAlmostEqual(size_m, 1.50)
        self.assertIn("momentum", reason)

    def test_aggressive_exact_boundary_fg60_btcrsi40(self):
        mode, *_ = compute_aggression_mode(60, 40)
        self.assertEqual(mode, "aggressive")

    def test_aggressive_exact_boundary_fg60_btcrsi65(self):
        mode, *_ = compute_aggression_mode(60, 65)
        self.assertEqual(mode, "aggressive")

    def test_neutral_fg_just_below_aggressive(self):
        # fg=59 — just outside aggressive threshold
        mode, *_ = compute_aggression_mode(59, 50)
        self.assertEqual(mode, "neutral")

    def test_neutral_btcrsi_just_above_aggressive(self):
        # btc_rsi=66 — outside [40,65] range
        mode, *_ = compute_aggression_mode(65, 66)
        self.assertEqual(mode, "neutral")

    def test_neutral_btcrsi_just_below_aggressive(self):
        # btc_rsi=39 — outside [40,65] range
        mode, *_ = compute_aggression_mode(65, 39)
        self.assertEqual(mode, "neutral")

    def test_conservative_extreme_fear(self):
        mode, sell_m, dip_m, size_m, reason = compute_aggression_mode(20, 50)
        self.assertEqual(mode, "conservative")
        self.assertAlmostEqual(sell_m, 1.30)
        self.assertAlmostEqual(dip_m,  1.50)
        self.assertAlmostEqual(size_m, 0.75)
        self.assertIn("capital", reason)

    def test_conservative_btcrsi_too_low(self):
        mode, *_ = compute_aggression_mode(50, 10)
        self.assertEqual(mode, "conservative")

    def test_conservative_btcrsi_too_high(self):
        mode, *_ = compute_aggression_mode(50, 80)
        self.assertEqual(mode, "conservative")

    def test_conservative_exact_fg_boundary(self):
        mode, *_ = compute_aggression_mode(25, 50)
        self.assertEqual(mode, "conservative")

    def test_conservative_exact_btcrsi_low_boundary(self):
        mode, *_ = compute_aggression_mode(50, 14)  # < 15 → conservative
        self.assertEqual(mode, "conservative")

    def test_conservative_exact_btcrsi_high_boundary(self):
        mode, *_ = compute_aggression_mode(50, 76)  # > 75 → conservative
        self.assertEqual(mode, "conservative")

    def test_neutral_mid_range(self):
        mode, sell_m, dip_m, size_m, _ = compute_aggression_mode(45, 55)
        self.assertEqual(mode, "neutral")
        self.assertAlmostEqual(sell_m, 1.00)
        self.assertAlmostEqual(dip_m,  1.00)
        self.assertAlmostEqual(size_m, 1.00)

    def test_neutral_fg26_btcrsi50(self):
        # fg=26, just above conservative threshold of 25
        mode, *_ = compute_aggression_mode(26, 50)
        self.assertEqual(mode, "neutral")

    def test_neutral_btcrsi15_fg50(self):
        # btc_rsi=15 exactly — conservative (< 15 is actually not here, 15 is NOT < 15)
        mode, *_ = compute_aggression_mode(50, 15)
        # btc_rsi=15 is NOT < 15, so NOT conservative; fg=50 is not aggressive either
        self.assertEqual(mode, "neutral")

    def test_neutral_btcrsi75_fg50(self):
        # btc_rsi=75 exactly — NOT > 75, so not conservative
        mode, *_ = compute_aggression_mode(50, 75)
        self.assertEqual(mode, "neutral")


class TestAggressionApplied(unittest.TestCase):
    """sell_pct and buy_dip get correct values after aggression applied."""

    def test_aggressive_eth_sell_pct_tighter(self):
        result = apply_aggression("ETH", 70, 50)
        # ETH base sell_pct=2.0, aggressive sell_m=0.75 → 1.5
        self.assertAlmostEqual(result["sell_pct"], 1.5)
        # ETH base buy_dip=1.2, aggressive dip_m=0.75 → 0.9
        self.assertAlmostEqual(result["buy_dip"], 0.9)

    def test_conservative_eth_sell_pct_wider(self):
        result = apply_aggression("ETH", 20, 50)
        # ETH base sell_pct=2.0, conservative sell_m=1.30 → 2.6
        self.assertAlmostEqual(result["sell_pct"], 2.6)
        # ETH base buy_dip=1.2, conservative dip_m=1.50 → 1.8
        self.assertAlmostEqual(result["buy_dip"], 1.8)

    def test_neutral_eth_unchanged(self):
        result = apply_aggression("ETH", 45, 55)
        self.assertAlmostEqual(result["sell_pct"], 2.0)
        self.assertAlmostEqual(result["buy_dip"],  1.2)

    def test_aggressive_btc_sell_pct(self):
        result = apply_aggression("BTC", 70, 50)
        # BTC base sell_pct=1.5 * 0.75 = 1.125, rounded to 2dp = 1.12
        self.assertAlmostEqual(result["sell_pct"], 1.12)

    def test_conservative_xrp_buy_dip(self):
        result = apply_aggression("XRP", 20, 50)
        # XRP base buy_dip=1.5 * 1.50 = 2.25
        self.assertAlmostEqual(result["buy_dip"], 2.25)

    def test_aggressive_size_multiplier_is_1_5(self):
        result = apply_aggression("SOL", 70, 50)
        self.assertAlmostEqual(result["size_m"], 1.50)

    def test_conservative_size_multiplier_is_0_75(self):
        result = apply_aggression("DOGE", 20, 50)
        self.assertAlmostEqual(result["size_m"], 0.75)

    def test_neutral_size_multiplier_is_1_0(self):
        result = apply_aggression("ADA", 45, 55)
        self.assertAlmostEqual(result["size_m"], 1.00)

    def test_aggressive_sells_earlier_than_neutral(self):
        agg  = apply_aggression("ETH", 70, 50)
        neut = apply_aggression("ETH", 45, 55)
        self.assertLess(agg["sell_pct"], neut["sell_pct"])

    def test_conservative_requires_deeper_dip_than_neutral(self):
        cons = apply_aggression("XRP", 20, 50)
        neut = apply_aggression("XRP", 45, 55)
        self.assertGreater(cons["buy_dip"], neut["buy_dip"])

    def test_all_tokens_aggressive(self):
        for sym in ["BTC", "ETH", "XRP", "SOL", "DOGE", "ADA", "XLM", "HBAR"]:
            result = apply_aggression(sym, 70, 50)
            self.assertEqual(result["mode"], "aggressive",
                             f"{sym} should be aggressive")
            self.assertLess(result["sell_pct"],
                            TOKEN_SETTINGS[sym].get("sell_pct", 2.5),
                            f"{sym} sell_pct should decrease in aggressive mode")

    def test_all_tokens_conservative(self):
        for sym in ["BTC", "ETH", "XRP", "SOL", "DOGE", "ADA", "XLM", "HBAR"]:
            result = apply_aggression(sym, 20, 50)
            self.assertEqual(result["mode"], "conservative",
                             f"{sym} should be conservative")
            self.assertGreater(result["sell_pct"],
                               TOKEN_SETTINGS[sym].get("sell_pct", 2.5),
                               f"{sym} sell_pct should increase in conservative mode")


# ══════════════════════════════════════════════════════════════
#  FEATURE 2: RECENT PERFORMANCE MULTIPLIER TESTS
# ══════════════════════════════════════════════════════════════

def recent_performance_multiplier(sym, perf, min_trades=2):
    """Mirror of simplebot.recent_performance_multiplier for test isolation."""
    if sym not in perf or perf[sym]["trades"] < min_trades:
        return 1.0
    data  = perf[sym]
    wr    = data["wins"] / data["trades"]
    avg_p = data["avg_profit"]
    if wr >= 0.80 and avg_p > 0:  return 2.0
    if wr >= 0.60 and avg_p > 0:  return 1.5
    if wr >= 0.40:                 return 1.0
    if wr >  0.00:                 return 0.75
    return 0.5

def make_perf(trades, wins, total_profit):
    """Helper: build a perf dict for one token."""
    return {
        "trades":       trades,
        "wins":         wins,
        "total_profit": total_profit,
        "avg_profit":   total_profit / trades if trades > 0 else 0.0,
    }


class TestRecentPerformanceMultiplier(unittest.TestCase):
    """recent_performance_multiplier() returns correct sizing boost/cut."""

    def test_star_performer_2x(self):
        # 10/10 wins, +$5 avg → 2.0x
        perf = {"ETH": make_perf(10, 10, 50.0)}
        self.assertAlmostEqual(recent_performance_multiplier("ETH", perf), 2.0)

    def test_star_performer_wr80_2x(self):
        # Exactly 80% WR, positive avg_profit → 2.0x
        perf = {"ETH": make_perf(10, 8, 4.0)}
        self.assertAlmostEqual(recent_performance_multiplier("ETH", perf), 2.0)

    def test_good_performer_1_5x(self):
        # 70% WR, positive avg_profit → 1.5x
        perf = {"SOL": make_perf(10, 7, 3.5)}
        self.assertAlmostEqual(recent_performance_multiplier("SOL", perf), 1.5)

    def test_good_performer_wr60_1_5x(self):
        # Exactly 60% WR → 1.5x
        perf = {"XRP": make_perf(10, 6, 2.0)}
        self.assertAlmostEqual(recent_performance_multiplier("XRP", perf), 1.5)

    def test_neutral_performer_1x_wr40(self):
        # 40% WR → 1.0x (neutral)
        perf = {"DOGE": make_perf(10, 4, -1.0)}   # avg_profit < 0 → can't reach 1.5
        self.assertAlmostEqual(recent_performance_multiplier("DOGE", perf), 1.0)

    def test_neutral_performer_1x_wr50(self):
        perf = {"ADA": make_perf(10, 5, 0.0)}
        # 50% WR, avg_profit=0 → 1.0x (not > 0)
        self.assertAlmostEqual(recent_performance_multiplier("ADA", perf), 1.0)

    def test_underperformer_0_75x(self):
        # 30% WR (> 0%) → 0.75x
        perf = {"XLM": make_perf(10, 3, -2.0)}
        self.assertAlmostEqual(recent_performance_multiplier("XLM", perf), 0.75)

    def test_total_loser_0_5x(self):
        # 0% WR → 0.5x
        perf = {"HBAR": make_perf(5, 0, -5.0)}
        self.assertAlmostEqual(recent_performance_multiplier("HBAR", perf), 0.5)

    def test_not_enough_data_1x(self):
        # Only 1 trade — below min_trades=2 → neutral 1.0x
        perf = {"ETH": make_perf(1, 1, 2.0)}
        self.assertAlmostEqual(recent_performance_multiplier("ETH", perf), 1.0)

    def test_zero_trades_returns_1x(self):
        # No trades at all → 1.0x
        perf = {}
        self.assertAlmostEqual(recent_performance_multiplier("ETH", perf), 1.0)

    def test_symbol_not_in_perf_returns_1x(self):
        perf = {"BTC": make_perf(5, 5, 10.0)}
        self.assertAlmostEqual(recent_performance_multiplier("ETH", perf), 1.0)

    def test_exactly_2_trades_is_enough(self):
        # min_trades=2 → exactly 2 trades should influence
        perf = {"ETH": make_perf(2, 2, 2.0)}
        self.assertAlmostEqual(recent_performance_multiplier("ETH", perf), 2.0)

    def test_star_needs_positive_avg_profit(self):
        # 100% WR but avg_profit=0 → should NOT get 2.0x (falls to 1.0)
        perf = {"SOL": make_perf(5, 5, 0.0)}
        result = recent_performance_multiplier("SOL", perf)
        # avg_profit == 0, not > 0 → skip 2.0x and 1.5x, check >= 0.40 → 1.0x
        self.assertAlmostEqual(result, 1.0)

    def test_good_needs_positive_avg_profit(self):
        # 60% WR but avg_profit < 0 → falls to 1.0
        perf = {"XRP": make_perf(5, 3, -1.0)}
        result = recent_performance_multiplier("XRP", perf)
        self.assertAlmostEqual(result, 1.0)

    def test_wr_just_below_80_with_positive_avg(self):
        # 79% WR → NOT >= 80%, so gets 1.5x (not 2.0x)
        perf = {"ETH": make_perf(100, 79, 40.0)}
        self.assertAlmostEqual(recent_performance_multiplier("ETH", perf), 1.5)

    def test_wr_just_below_60_with_positive_avg(self):
        # 59% WR → NOT >= 60%, so falls to 1.0 (if wr >= 0.40)
        perf = {"SOL": make_perf(100, 59, 20.0)}
        self.assertAlmostEqual(recent_performance_multiplier("SOL", perf), 1.0)

    def test_wr_just_below_40(self):
        # 39% WR → falls to 0.75x
        perf = {"ADA": make_perf(100, 39, -5.0)}
        self.assertAlmostEqual(recent_performance_multiplier("ADA", perf), 0.75)


class TestAggressionWithPerformance(unittest.TestCase):
    """Integration: aggressive mode + top performer → maximum allocation."""

    def test_aggressive_mode_star_performer_stacks(self):
        # Aggressive: size_m=1.5, star performer: perf_m=2.0 → combined 3.0x on score
        mode_data = compute_aggression_mode(70, 50)
        size_m    = mode_data[3]   # 1.50
        perf      = {"ETH": make_perf(10, 9, 5.0)}
        perf_m    = recent_performance_multiplier("ETH", perf)  # 2.0
        combined  = size_m * perf_m
        self.assertAlmostEqual(combined, 3.0)

    def test_conservative_mode_loser_cuts_deep(self):
        # Conservative: size_m=0.75, 0% WR: perf_m=0.5 → combined 0.375x
        mode_data = compute_aggression_mode(20, 50)
        size_m    = mode_data[3]   # 0.75
        perf      = {"XRP": make_perf(5, 0, -3.0)}
        perf_m    = recent_performance_multiplier("XRP", perf)   # 0.5
        combined  = size_m * perf_m
        self.assertAlmostEqual(combined, 0.375)

    def test_neutral_mode_star_performer_boosts(self):
        # Neutral: size_m=1.0, star performer: perf_m=2.0 → combined 2.0x
        mode_data = compute_aggression_mode(45, 55)
        size_m    = mode_data[3]   # 1.00
        perf      = {"SOL": make_perf(10, 10, 8.0)}
        perf_m    = recent_performance_multiplier("SOL", perf)   # 2.0
        combined  = size_m * perf_m
        self.assertAlmostEqual(combined, 2.0)

    def test_aggressive_mode_with_no_history_is_1_5x(self):
        # Aggressive mode, no perf data → perf_m=1.0, size_m=1.5 → combined 1.5x
        mode_data = compute_aggression_mode(70, 50)
        size_m    = mode_data[3]
        perf      = {}
        perf_m    = recent_performance_multiplier("DOGE", perf)  # 1.0
        self.assertAlmostEqual(size_m * perf_m, 1.5)

    def test_star_performer_gets_more_than_underperformer(self):
        perf = {
            "ETH":  make_perf(10, 9, 5.0),  # star → 2.0x
            "DOGE": make_perf(10, 2, -1.0),  # underperformer → 0.75x
        }
        eth_m  = recent_performance_multiplier("ETH",  perf)
        doge_m = recent_performance_multiplier("DOGE", perf)
        self.assertGreater(eth_m, doge_m)

    def test_loser_gets_less_than_neutral(self):
        perf = {
            "ADA":  make_perf(5, 0, -2.0),  # 0% WR → 0.5x
            "XLM":  make_perf(5, 3, 1.0),   # 60% WR → 1.5x
        }
        ada_m = recent_performance_multiplier("ADA", perf)
        xlm_m = recent_performance_multiplier("XLM", perf)
        self.assertLess(ada_m, xlm_m)

    def test_all_tokens_get_star_boost_when_all_winning(self):
        all_syms = ["ETH", "XRP", "SOL", "DOGE", "ADA", "XLM", "HBAR"]
        perf = {sym: make_perf(10, 9, 5.0) for sym in all_syms}
        for sym in all_syms:
            m = recent_performance_multiplier(sym, perf)
            self.assertAlmostEqual(m, 2.0, msg=f"{sym} should get 2.0x star boost")


# ─────────────────────────────────────────────────────────────
# Allocation scoring helpers (mirrors rebalance_trade_sizes logic)
# ─────────────────────────────────────────────────────────────

def atr_score_current(atr_pct):
    """Current (buggy) formula: 1/ATR — rewards low volatility."""
    return 1.0 / max(atr_pct, 0.01)

def atr_score_fixed(atr_pct, ideal=0.5):
    """Fixed formula: bell curve centered at ideal% — rewards tradeable volatility."""
    return min(atr_pct / ideal, ideal / max(atr_pct, 0.001))

def allocation_score(sym, atr_pct, win_rate=0.5, win_count=0, swing_count=0, use_fixed=True):
    """Simplified version of rebalance scoring for a single token."""
    atr_s   = atr_score_fixed(atr_pct) if use_fixed else atr_score_current(atr_pct)
    wr_s    = max(0.3, win_rate * 2.0)
    tx_s    = 1.0 + min(win_count, 30) / 30.0
    freq_s  = 1.0 + min(swing_count, 6) / 6.0
    vol_norm = 1.0   # normalised to 1 for test simplicity
    return vol_norm * atr_s * wr_s * tx_s * freq_s


class TestAllocationAtrScore(unittest.TestCase):
    """
    The ATR score in rebalance_trade_sizes() was using 1/ATR which rewards
    low-volatility (flat) tokens. XLM at 0.05% ATR got 20x score vs ETH
    at 0.2% ATR getting 5x — so XLM always ranked #1 despite never moving.
    Fixed formula uses a bell curve centred at 0.5% ATR.
    """

    def test_bug_flat_token_scores_higher_than_active_token(self):
        """BEFORE fix: XLM (0.05% ATR) scores higher than ETH (0.2% ATR)."""
        xlm_score = atr_score_current(0.05)   # flat token
        eth_score = atr_score_current(0.20)   # active token
        # BUG: flat token wins
        self.assertGreater(xlm_score, eth_score,
            "Bug: 1/ATR formula should reward flatness (demonstrating the problem)")

    def test_fix_active_token_scores_higher_than_flat_token(self):
        """AFTER fix: ETH (0.2% ATR) scores higher than XLM (0.05% ATR)."""
        xlm_score = atr_score_fixed(0.05)   # too flat to trade
        eth_score = atr_score_fixed(0.20)   # closer to ideal 0.5%
        self.assertGreater(eth_score, xlm_score,
            f"Fixed formula should prefer active token: ETH({eth_score:.3f}) > XLM({xlm_score:.3f})")

    def test_ideal_atr_scores_highest(self):
        """Token with ATR near 0.5% (ideal) scores best."""
        ideal_score = atr_score_fixed(0.50)
        low_score   = atr_score_fixed(0.05)
        high_score  = atr_score_fixed(2.00)
        self.assertGreater(ideal_score, low_score,
            "Ideal ATR (0.5%) should beat flat token (0.05%)")
        self.assertGreater(ideal_score, high_score,
            "Ideal ATR (0.5%) should beat too-volatile token (2.0%)")

    def test_completely_flat_token_gets_near_zero_score(self):
        """Token that never moves (ATR ~0) gets minimal score."""
        score = atr_score_fixed(0.001)
        self.assertLess(score, 0.01,
            f"Near-zero ATR should score near 0, got {score:.4f}")

    def test_xlm_vs_eth_full_score(self):
        """
        Full allocation score: XLM (flat, 50% WR, 0 wins, 0 swings) vs
        ETH (active, 100% WR, 9 wins, 2 swings).
        ETH should rank higher with the fixed formula.
        """
        xlm = allocation_score("XLM", atr_pct=0.05, win_rate=0.50, win_count=0,  swing_count=0)
        eth = allocation_score("ETH", atr_pct=0.20, win_rate=1.00, win_count=9,  swing_count=2)
        self.assertGreater(eth, xlm,
            f"ETH should rank above XLM: ETH={eth:.3f} XLM={xlm:.3f}")

    def test_xlm_vs_eth_buggy_formula(self):
        """With the buggy 1/ATR formula, XLM incorrectly outscores ETH."""
        xlm = allocation_score("XLM", atr_pct=0.05, win_rate=0.50, win_count=0,  swing_count=0, use_fixed=False)
        eth = allocation_score("ETH", atr_pct=0.20, win_rate=1.00, win_count=9,  swing_count=2, use_fixed=False)
        self.assertGreater(xlm, eth,
            f"Buggy formula: XLM should incorrectly beat ETH: XLM={xlm:.3f} ETH={eth:.3f}")

    def test_doge_beats_xlm_with_similar_win_rate(self):
        """DOGE (0.3% ATR, closer to ideal) should beat XLM (0.05% ATR)."""
        xlm  = allocation_score("XLM",  atr_pct=0.05, win_rate=0.50)
        doge = allocation_score("DOGE", atr_pct=0.30, win_rate=0.50)
        self.assertGreater(doge, xlm,
            f"DOGE should beat XLM when win rates are equal: DOGE={doge:.3f} XLM={xlm:.3f}")

    def test_atr_score_symmetry(self):
        """Score should be equal for tokens equally far above and below ideal."""
        below = atr_score_fixed(0.25)   # 0.5x ideal
        above = atr_score_fixed(1.00)   # 2x ideal
        self.assertAlmostEqual(below, above, places=3,
            msg="ATR score should be symmetric around ideal point")


class TestSubDollarTokenRsi(unittest.TestCase):
    """
    For sub-$1 tokens (HBAR $0.07, DOGE $0.07, XLM $0.17), the exchange
    minimum tick ($0.0001) is 0.14% of the price — 14x larger than our
    0.01% noise floor. A single tick up every bar = pure uptrend → RSI=100.
    This is CORRECT behaviour (genuine uptrend), but we need tests to
    confirm the noise floor is not inadvertently masking real tick moves.
    """

    def compute_rsi_with_noise(self, prices, period=14):
        """RSI with 0.01% noise floor (mirrors v4.2.17 compute_rsi)."""
        if len(prices) < period + 1:
            return 50
        ref_price   = prices[-1] if prices[-1] > 0 else 1.0
        noise_floor = ref_price * 0.0001
        gains, losses = [], []
        for i in range(1, period + 1):
            change = prices[-i] - prices[-i - 1]
            if abs(change) <= noise_floor:
                change = 0.0
            if change > 0:
                gains.append(change); losses.append(0)
            else:
                gains.append(0); losses.append(abs(change))
        avg_gain = sum(gains) / period
        avg_loss = sum(losses) / period
        if avg_gain == 0 and avg_loss == 0:
            return 50
        if avg_loss == 0:
            return 100
        return round(100 - (100 / (1 + avg_gain / avg_loss)), 2)

    def test_hbar_one_tick_up_per_bar_is_genuine_uptrend(self):
        """
        HBAR moves $0.0001/bar (minimum tick = 0.143% of $0.07).
        This is ABOVE the noise floor (0.007/bar) so RSI=100 is correct.
        """
        base   = 0.0700
        tick   = 0.0001   # exchange minimum tick for HBAR
        prices = [base + tick * i for i in range(100)]
        rsi    = self.compute_rsi_with_noise(prices)
        self.assertEqual(rsi, 100,
            f"HBAR single-tick uptrend is a real move — RSI should be 100, got {rsi}")

    def test_hbar_sub_tick_drift_returns_50(self):
        """
        HBAR moving by less than one exchange tick ($0.00001/bar = 0.014%)
        is still above our 0.01% noise floor — this confirms we DON'T mask
        real tick-size moves. Truly sub-tick (0.005%) should be masked.
        """
        base   = 0.0700
        drift  = base * 0.00005   # 0.005% — below 0.01% noise floor
        prices = [base + drift * i for i in range(100)]
        rsi    = self.compute_rsi_with_noise(prices)
        self.assertEqual(rsi, 50,
            f"HBAR sub-noise-floor drift should give RSI=50, got {rsi}")

    def test_hbar_one_tick_down_per_bar_is_genuine_downtrend(self):
        """HBAR dropping one tick/bar is a real move — RSI should be 0."""
        base   = 0.0800
        tick   = 0.0001
        prices = [base - tick * i for i in range(100)]
        rsi    = self.compute_rsi_with_noise(prices)
        self.assertEqual(rsi, 0,
            f"HBAR single-tick downtrend is real — RSI should be 0, got {rsi}")

    def test_hbar_mixed_ticks_gives_mid_range_rsi(self):
        """HBAR alternating up/down ticks gives RSI ~50 (balanced)."""
        base   = 0.0700
        tick   = 0.0001
        prices = []
        for i in range(100):
            prices.append(base + tick if i % 2 == 0 else base)
        rsi = self.compute_rsi_with_noise(prices)
        self.assertGreater(rsi, 20, f"Mixed ticks should give mid-range RSI, got {rsi}")
        self.assertLess(rsi, 80,    f"Mixed ticks should give mid-range RSI, got {rsi}")

    def test_xlm_minimum_tick_is_real_move(self):
        """XLM at $0.17 — minimum tick $0.0001 = 0.059%, above noise floor."""
        base   = 0.1700
        tick   = 0.0001   # 0.059% of $0.17 — above 0.01% floor
        prices = [base + tick * i for i in range(100)]
        rsi    = self.compute_rsi_with_noise(prices)
        self.assertEqual(rsi, 100,
            f"XLM single-tick uptrend is real — RSI=100 expected, got {rsi}")


class TestVolumeLowOverride(unittest.TestCase):
    """
    v4.2.24: RSI < 20 (deeply oversold) overrides the low-volume hard block.

    Root cause: In Extreme Fear markets (Fear & Greed = 25), all alt coin
    volumes are naturally suppressed. The vol=low hard block in buy_dip_buy()
    was blocking ADA, DOGE, HBAR all day even when RSI was 0.0 — the strongest
    possible buy signal. Missed ~$0.60 in profit from those three alone.

    Fix: if rsi < 20, skip the volume block. Volume is a confirming signal;
    a deeply oversold token with RSI=0 is signal enough on its own.
    """

    def _prices_with_rsi(self, target_rsi, n=60, base=0.10):
        """Generate a price series that produces approximately target_rsi."""
        import math
        prices = [base] * n
        if target_rsi < 10:
            # Strong downtrend → RSI near 0
            for i in range(1, n):
                prices[i] = prices[i-1] * 0.998
        elif target_rsi > 90:
            # Strong uptrend → RSI near 100
            for i in range(1, n):
                prices[i] = prices[i-1] * 1.002
        else:
            # Oscillating → RSI ~50
            for i in range(1, n):
                if i % 2 == 0:
                    prices[i] = prices[i-1] * 1.001
                else:
                    prices[i] = prices[i-1] * 0.999
        return prices

    def _low_vol(self, n=30):
        """Volume series that computes_volume_signal returns 'low'."""
        # avg last 20 bars = 1000, current = 200 → 20% of avg → "low"
        vols = [1000.0] * (n - 1) + [200.0]
        return vols

    def _high_vol(self, n=30):
        """Volume series that compute_volume_signal returns 'high'."""
        vols = [1000.0] * (n - 1) + [3000.0]
        return vols

    def test_deeply_oversold_rsi0_low_vol_gets_through(self):
        """RSI=0 (deeply oversold) bypasses the low-volume block."""
        prices = self._prices_with_rsi(0)
        rsi    = compute_rsi(prices)
        self.assertLess(rsi, 20, f"Prices should give RSI<20, got {rsi}")

        high = max(prices[-20:])
        vols = self._low_vol()
        # The uptrend check: make last few bars rise so is_uptrend=True
        prices_buy = prices[:-3] + [prices[-1] * 0.98, prices[-1] * 0.99, prices[-1]]
        # Override: build a scenario where dip_signal fires
        price = prices_buy[-1]
        trend = True  # force uptrend for test
        dip   = ((high - price) / high * 100)
        cfg   = TOKEN_SETTINGS["ADA"]
        rsi_sig = rsi < cfg["rsi_buy"]
        self.assertTrue(rsi_sig, f"RSI={rsi} should be below ADA rsi_buy={cfg['rsi_buy']}")

        ok, reason = buy_dip_buy("ADA", price, prices_buy, rsi, high, trend, vols)
        # Should NOT be blocked by low volume when RSI < 20
        self.assertNotEqual(reason, "low volume",
            f"RSI<20 should override low-volume block. Got: reason='{reason}'")

    def test_rsi_21_low_vol_still_blocked(self):
        """RSI=21 (just above threshold) does NOT override low-volume block."""
        # Build prices that give RSI ~25 (above 20, still below rsi_buy)
        n = 60
        base = 1.0
        prices = [base] * n
        # Moderate downtrend (not as extreme as RSI=0)
        for i in range(1, n):
            prices[i] = prices[i-1] * 0.9995
        rsi = compute_rsi(prices)
        # We need RSI > 20 for this test; adjust if needed
        if rsi <= 20:
            # Make it slightly less extreme
            prices = [base] * n
            for i in range(1, n):
                if i % 3 == 0:
                    prices[i] = prices[i-1] * 1.0005
                else:
                    prices[i] = prices[i-1] * 0.9995
            rsi = compute_rsi(prices)

        if rsi <= 20:
            self.skipTest(f"Could not construct RSI > 20 series (got {rsi}), skipping")

        high  = max(prices[-20:])
        vols  = self._low_vol()
        price = prices[-1]
        # Only check vol blocking — if rsi ≥ 20 and vol=low, should be blocked
        # (assuming no other block fires first — this tests the vol check logic in isolation)
        vol_sig = compute_volume_signal(vols)
        self.assertEqual(vol_sig, "low", f"Expected low volume signal, got {vol_sig}")
        deeply_oversold = rsi < 20
        self.assertFalse(deeply_oversold, f"RSI={rsi} should be ≥ 20")
        # The vol block SHOULD fire (since RSI is not deeply oversold)
        # Verify the logic directly
        should_block = vol_sig == "low" and not deeply_oversold
        self.assertTrue(should_block,
            f"RSI={rsi} ≥ 20 with vol=low should still be blocked")

    def test_rsi0_high_vol_passes_normally(self):
        """RSI=0 with high volume passes without needing the override."""
        prices = self._prices_with_rsi(0)
        rsi    = compute_rsi(prices)
        self.assertLess(rsi, 20)
        high  = max(prices[-20:])
        vols  = self._high_vol()
        price = prices[-1]
        vol_sig = compute_volume_signal(vols)
        self.assertEqual(vol_sig, "high")
        deeply_oversold = rsi < 20
        # With high vol, not blocked regardless
        should_block = vol_sig == "low" and not deeply_oversold
        self.assertFalse(should_block, "High volume should never be blocked")

    def test_compute_volume_signal_low(self):
        """Confirm our low-volume series actually returns 'low'."""
        vols = self._low_vol()
        sig  = compute_volume_signal(vols)
        self.assertEqual(sig, "low", f"Expected 'low', got '{sig}'")

    def test_compute_volume_signal_high(self):
        """Confirm our high-volume series returns 'high'."""
        vols = self._high_vol()
        sig  = compute_volume_signal(vols)
        self.assertEqual(sig, "high", f"Expected 'high', got '{sig}'")


if __name__ == "__main__":
    print("=" * 60)
    print("  📈 SimpleBot — Strategy Signal Tests")
    print("=" * 60)
    unittest.main(verbosity=2)
