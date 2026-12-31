"""
simulate_xrp_crash.py — XRP Crash/Recovery Scenario
=====================================================
Specific price sequence (each candle = 5 min):

  [WARMUP]   30 candles flat @ base — RSI stabilizes
  [CRASH]     4 candles — drops 0.2% each (total -0.8%)
  [FLAT]      4 candles — price holds
  [RISE]      2 candles — rises 1% each (total +2%)
  [DIP]       1 candle  — drops 2%
  [RECOVER]   1 candle  — rises 1%

Assumptions:
  - Monday 9am ET (US hours = +10, most favorable buy window)
  - All gates open: market pulse=CALM, btc=neutral, no cooldowns
  - Starting capital: $20 per trade
  - BUY floor: 50

Run:
    cd /Users/pramod/Documents/bot && python3 simulate_xrp_crash.py
"""

import sys, os, math, time
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import signals as SIG

# ── Config ────────────────────────────────────────────────────────────────────
BASE_XRP   = 0.5500   # starting price
TRADE_USD  = 20.0
SELL_PCT   = 2.5      # sell target %
FEE_RT     = 0.002    # 0.1% buy + 0.1% sell
FG_VALUE   = 50       # Fear & Greed neutral
BUY_FLOOR  = 50
HOLD_LIMIT = 6.0
BTC_SIGNAL = "neutral"
US_HOURS   = 10       # Monday 9am ET — peak buy window

# ── Build price series ────────────────────────────────────────────────────────
def build_prices():
    prices = []
    labels = []

    # WARMUP — 30 candles flat
    for i in range(30):
        prices.append(BASE_XRP)
        labels.append("WARMUP")

    # CRASH — 4 candles, -0.2% each
    p = prices[-1]
    for i in range(4):
        p = p * (1 - 0.002)
        prices.append(p)
        labels.append(f"CRASH  (-0.2% each, total so far: {((p/BASE_XRP)-1)*100:+.2f}%)")

    # FLAT — 4 candles
    for i in range(4):
        prices.append(p)
        labels.append("FLAT")

    # RISE — 2 candles, +1% each (= +2% total)
    for i in range(2):
        p = p * 1.01
        prices.append(p)
        labels.append(f"RISE   (+1% each, total so far: {((p/BASE_XRP)-1)*100:+.2f}%)")

    # DIP — 1 candle, -2%
    p = p * 0.98
    prices.append(p)
    labels.append(f"DIP    (-2%, total so far: {((p/BASE_XRP)-1)*100:+.2f}%)")

    # RECOVER — 1 candle, +1%
    p = p * 1.01
    prices.append(p)
    labels.append(f"RECOVER(+1%, total so far: {((p/BASE_XRP)-1)*100:+.2f}%)")

    return prices, labels

def flat_vols(n, base=800_000.0):
    return [base] * n

def ohlc(prices):
    highs = [p * 1.003 for p in prices]
    lows  = [p * 0.997 for p in prices]
    opens = [prices[max(0, i-1)] for i in range(len(prices))]
    return highs, lows, opens

# ── Simulator ─────────────────────────────────────────────────────────────────
class Position:
    def __init__(self, price, candle_idx):
        self.buy_price  = price
        self.peak_price = price
        self.qty        = TRADE_USD / price
        self.candle_idx = candle_idx
        self.buy_ts     = time.time() - (candle_idx * 300)  # 5 min per candle

def run():
    prices_all, labels = build_prices()
    n = len(prices_all)

    print("\n" + "█"*65)
    print("  XRP CRASH/RECOVERY SCENARIO")
    print(f"  Base=${BASE_XRP}  BTC={BTC_SIGNAL}  US hours=+{US_HOURS} (Mon 9am ET)")
    print(f"  Buy floor={BUY_FLOOR}  Sell target={SELL_PCT}%  Trade=${TRADE_USD}")
    print("█"*65)

    # Print the price map first so we know what we're feeding
    print("\n── PRICE MAP ─────────────────────────────────────────────────────")
    print(f"  {'Candle':>6}  {'Price':>8}  {'vs Base':>8}  Phase")
    print(f"  {'─'*6}  {'─'*8}  {'─'*8}  {'─'*30}")
    for i, (p, lbl) in enumerate(zip(prices_all, labels)):
        if "WARMUP" not in lbl or i in (0, 29):  # show first+last warmup only
            marker = " ◄" if i == 0 or i == 29 or "WARMUP" not in lbl else ""
            print(f"  {i:>6}  {p:>8.5f}  {((p/BASE_XRP)-1)*100:>+7.3f}%  {lbl}{marker}")
        elif i == 1:
            print(f"  {'...':>6}  {'...':>8}  {'...':>8}  (warmup candles 1-28 flat)")

    print("\n── BEHAVIOR ──────────────────────────────────────────────────────")
    print(f"  {'Candle':>6}  {'Price':>8}  {'Phase':<10}  {'Action':<8}  Details")
    print(f"  {'─'*6}  {'─'*8}  {'─'*10}  {'─'*8}  {'─'*40}")

    position  = None
    trades    = []
    issues    = []

    with mock.patch("signals._us_hours_pts", return_value=US_HOURS):
        for i in range(n):
            window_start = max(0, i - 179)
            prices  = prices_all[window_start : i + 1]
            price   = prices[-1]
            phase   = labels[i].split("(")[0].strip()
            volumes = flat_vols(len(prices))
            highs, lows, opens = ohlc(prices)

            if len(prices) < 30:
                continue

            # Update peak
            if position and price > position.peak_price:
                position.peak_price = price

            # ── SELL check ─────────────────────────────────────────────────
            if position:
                gain_pct = (price - position.buy_price) / position.buy_price * 100
                net_pct  = gain_pct - FEE_RT * 100

                sell_score = SIG.score_sell(
                    sym="XRP", price=price, buy_price=position.buy_price,
                    buy_timestamp=position.buy_ts, hold_limit_h=HOLD_LIMIT,
                    prices=prices, volumes=volumes,
                    highs=highs, lows=lows, opens=opens,
                    btc_signal=BTC_SIGNAL, fg_value=FG_VALUE,
                )
                hold_score = SIG.score_hold(
                    sym="XRP", price=price, buy_price=position.buy_price,
                    buy_timestamp=position.buy_ts, hold_limit_h=HOLD_LIMIT,
                    prices=prices, volumes=volumes,
                    highs=highs, lows=lows, opens=opens,
                    btc_signal=BTC_SIGNAL, fg_value=FG_VALUE,
                    peak_price=position.peak_price,
                )

                target_hit  = gain_pct >= SELL_PCT
                fee_covered = gain_pct >= 0.2
                sig_sell    = sell_score >= 65

                should_sell = (fee_covered and target_hit) or (fee_covered and sig_sell)
                sell_reason = ""
                if fee_covered and target_hit:
                    sell_reason = f"TARGET ({gain_pct:+.2f}%)"
                elif fee_covered and sig_sell:
                    sell_reason = f"SIGNAL (sell_score={sell_score})"

                if should_sell:
                    held = i - position.candle_idx
                    net_usd = net_pct / 100 * TRADE_USD
                    print(f"  {i:>6}  {price:>8.5f}  {phase:<10}  {'SELL':<8}  "
                          f"gain={gain_pct:+.2f}% net=${net_usd:+.4f} held={held}c  {sell_reason}")
                    trades.append({"buy": position.buy_price, "sell": price,
                                   "gain": gain_pct, "net_usd": net_usd,
                                   "held": held, "reason": sell_reason})
                    position = None
                else:
                    # Holding — flag anything concerning
                    flag = ""
                    if gain_pct < -1.0:
                        flag = f"  ⚠️  UNDERWATER {gain_pct:+.2f}% — sell_score={sell_score} (need 65)"
                        if gain_pct < -1.5:
                            issues.append(f"Candle {i}: holding at {gain_pct:+.2f}% drawdown, sell_score only {sell_score}")
                    print(f"  {i:>6}  {price:>8.5f}  {phase:<10}  {'HOLD':<8}  "
                          f"gain={gain_pct:+.2f}% hold={hold_score} sell={sell_score}{flag}")
                continue

            # ── BUY check ──────────────────────────────────────────────────
            buy_score = SIG.score_buy(
                sym="XRP", price=price,
                prices=prices, volumes=volumes,
                highs=highs, lows=lows, opens=opens,
                btc_signal=BTC_SIGNAL, fg_value=FG_VALUE,
            )

            if buy_score >= BUY_FLOOR:
                position = Position(price, i)
                print(f"  {i:>6}  {price:>8.5f}  {phase:<10}  {'BUY':<8}  "
                      f"score={buy_score}  ← ENTRY")
            else:
                print(f"  {i:>6}  {price:>8.5f}  {phase:<10}  {'SKIP':<8}  "
                      f"score={buy_score}  (need {BUY_FLOOR})")

    # ── Summary ────────────────────────────────────────────────────────────────
    print(f"\n── RESULT ────────────────────────────────────────────────────────")
    if not trades:
        print(f"  0 trades executed.")
        if position:
            gain = (prices_all[-1] - position.buy_price) / position.buy_price * 100
            print(f"  Still holding from candle {position.candle_idx} — gain={gain:+.2f}% (unrealized)")
    else:
        total = sum(t["net_usd"] for t in trades)
        print(f"  {len(trades)} trade(s) | total net = ${total:+.4f}")
        for t in trades:
            print(f"    buy={t['buy']:.5f} → sell={t['sell']:.5f}  "
                  f"gain={t['gain']:+.2f}%  net=${t['net_usd']:+.4f}  "
                  f"held={t['held']}c  [{t['reason']}]")

    if position:
        gain = (prices_all[-1] - position.buy_price) / position.buy_price * 100
        print(f"\n  ⚠️  Open position at end: bought candle {position.candle_idx} "
              f"@ ${position.buy_price:.5f}, gain={gain:+.2f}% (never exited)")

    print(f"\n── ISSUES FOUND ──────────────────────────────────────────────────")
    if issues:
        for iss in issues:
            print(f"  ❌ {iss}")
    else:
        print(f"  None detected in this run.")
    print()

if __name__ == "__main__":
    run()
