"""
simulate_xrp_win.py — XRP Winning Scenario
============================================
Price sequence designed so the bot makes money:

  [WARMUP]   30 candles flat @ $0.55 — RSI stabilizes
  [DIP 1]    15 candles falling -0.4% each → -6% total (RSI drops, oversold)
  [BOUNCE 1]  1 candle sharp bounce +1%   (reversal signal fires)
  [RISE 1]   12 candles rising +0.5% each → +6% from bottom
  [FLAT 1]    5 candles flat              (consolidation)
  [DIP 2]    10 candles falling -0.3% each → -3%
  [BOUNCE 2]  1 candle sharp bounce +0.8%
  [RISE 2]   10 candles rising +0.4% each → +4% from bottom

Monday 9am ET, all gates open.
Goal: find what the bot actually does when it should be winning.

Run:
    cd /Users/pramod/Documents/bot && python3 simulate_xrp_win.py
"""

import sys, os, time
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import signals as SIG

BASE_XRP   = 0.5500
TRADE_USD  = 20.0
SELL_PCT   = 2.5
FEE_RT     = 0.002
FG_VALUE   = 50
BUY_FLOOR  = 50
HOLD_LIMIT = 6.0
BTC_SIGNAL = "neutral"
US_HOURS   = 10   # Monday 9am ET

def build_prices():
    prices, labels = [], []
    p = BASE_XRP

    # WARMUP — 30 flat
    for _ in range(30):
        prices.append(p); labels.append("WARMUP")

    # DIP 1 — 15 candles -0.4% each
    for i in range(15):
        p *= 0.996
        prices.append(p); labels.append(f"DIP-1  (total {((p/BASE_XRP)-1)*100:+.2f}%)")

    # BOUNCE 1 — 1 candle +1%
    p *= 1.01
    prices.append(p); labels.append(f"BOUNCE-1 ({((p/BASE_XRP)-1)*100:+.2f}%)")

    # RISE 1 — 12 candles +0.5% each
    for _ in range(12):
        p *= 1.005
        prices.append(p); labels.append(f"RISE-1 (total {((p/BASE_XRP)-1)*100:+.2f}%)")

    # FLAT 1 — 5 candles
    for _ in range(5):
        prices.append(p); labels.append(f"FLAT-1 ({((p/BASE_XRP)-1)*100:+.2f}%)")

    # DIP 2 — 10 candles -0.3% each
    for _ in range(10):
        p *= 0.997
        prices.append(p); labels.append(f"DIP-2  (total {((p/BASE_XRP)-1)*100:+.2f}%)")

    # BOUNCE 2 — 1 candle +0.8%
    p *= 1.008
    prices.append(p); labels.append(f"BOUNCE-2 ({((p/BASE_XRP)-1)*100:+.2f}%)")

    # RISE 2 — 10 candles +0.4% each
    for _ in range(10):
        p *= 1.004
        prices.append(p); labels.append(f"RISE-2 (total {((p/BASE_XRP)-1)*100:+.2f}%)")

    return prices, labels

def flat_vols(n): return [800_000.0] * n
def ohlc(prices):
    return ([p*1.003 for p in prices],
            [p*0.997 for p in prices],
            [prices[max(0,i-1)] for i in range(len(prices))])

class Position:
    def __init__(self, price, idx):
        self.buy_price  = price
        self.peak_price = price
        self.qty        = TRADE_USD / price
        self.candle_idx = idx
        self.buy_ts     = time.time() - (idx * 300)

def run():
    prices_all, labels = build_prices()
    n = len(prices_all)

    print("\n" + "█"*65)
    print("  XRP WINNING SCENARIO")
    print(f"  Base=${BASE_XRP}  BTC={BTC_SIGNAL}  US hours=+{US_HOURS} (Mon 9am ET)")
    print(f"  Buy floor={BUY_FLOOR}  Sell target={SELL_PCT}%  Trade=${TRADE_USD}")
    print("█"*65)

    print("\n── PRICE MAP ─────────────────────────────────────────────────────")
    print(f"  {'C':>4}  {'Price':>8}  {'vs Base':>8}  Phase")
    prev_phase = None
    for i, (p, lbl) in enumerate(zip(prices_all, labels)):
        phase = lbl.split("(")[0].strip().split()[0]
        if phase != prev_phase or i == n-1:
            print(f"  {i:>4}  {p:>8.5f}  {((p/BASE_XRP)-1)*100:>+7.3f}%  {lbl}")
            prev_phase = phase

    print("\n── BEHAVIOR ──────────────────────────────────────────────────────")
    print(f"  {'C':>4}  {'Price':>8}  {'Phase':<10}  {'Action':<6}  Details")
    print(f"  {'─'*4}  {'─'*8}  {'─'*10}  {'─'*6}  {'─'*42}")

    position = None
    trades   = []
    issues   = []

    with mock.patch("signals._us_hours_pts", return_value=US_HOURS):
        for i in range(n):
            ws      = max(0, i - 179)
            prices  = prices_all[ws:i+1]
            price   = prices[-1]
            phase   = labels[i].split("(")[0].strip().split("-")[0].strip()
            vols    = flat_vols(len(prices))
            hi, lo, op = ohlc(prices)

            if len(prices) < 30:
                continue

            if position and price > position.peak_price:
                position.peak_price = price

            # ── SELL ──────────────────────────────────────────────────────
            if position:
                gain    = (price - position.buy_price) / position.buy_price * 100
                net_usd = (gain - FEE_RT*100) / 100 * TRADE_USD

                sell_score = SIG.score_sell(
                    sym="XRP", price=price, buy_price=position.buy_price,
                    buy_timestamp=position.buy_ts, hold_limit_h=HOLD_LIMIT,
                    prices=prices, volumes=vols, highs=hi, lows=lo, opens=op,
                    btc_signal=BTC_SIGNAL, fg_value=FG_VALUE,
                )
                hold_score = SIG.score_hold(
                    sym="XRP", price=price, buy_price=position.buy_price,
                    buy_timestamp=position.buy_ts, hold_limit_h=HOLD_LIMIT,
                    prices=prices, volumes=vols, highs=hi, lows=lo, opens=op,
                    btc_signal=BTC_SIGNAL, fg_value=FG_VALUE,
                    peak_price=position.peak_price,
                )

                fee_ok     = gain >= 0.2
                target_hit = gain >= SELL_PCT
                sig_sell   = sell_score >= 65

                if fee_ok and (target_hit or sig_sell):
                    reason = f"TARGET ({gain:+.2f}%)" if target_hit else f"SIGNAL sell={sell_score}"
                    held   = i - position.candle_idx
                    print(f"  {i:>4}  {price:>8.5f}  {phase:<10}  {'SELL':<6}  "
                          f"gain={gain:+.2f}% net=${net_usd:+.4f} held={held}c  {reason}")
                    trades.append({"buy": position.buy_price, "sell": price,
                                   "gain": gain, "net": net_usd, "held": held})
                    position = None
                else:
                    flag = ""
                    if gain < -1.5:
                        flag = f"  ⚠️  DEEP UNDERWATER — sell_score={sell_score}"
                        issues.append(f"Candle {i} [{phase}]: {gain:+.2f}% underwater, sell_score={sell_score}")
                    elif gain < 0:
                        flag = f"  ↓ underwater"
                    elif gain >= SELL_PCT * 0.8 and not target_hit:
                        flag = f"  ↑ close to target"
                    print(f"  {i:>4}  {price:>8.5f}  {phase:<10}  {'HOLD':<6}  "
                          f"gain={gain:+.2f}% hold={hold_score} sell={sell_score}{flag}")
                continue

            # ── BUY ───────────────────────────────────────────────────────
            buy_score = SIG.score_buy(
                sym="XRP", price=price,
                prices=prices, volumes=vols,
                highs=hi, lows=lo, opens=op,
                btc_signal=BTC_SIGNAL, fg_value=FG_VALUE,
            )

            marker = "  ← ENTRY" if buy_score >= BUY_FLOOR else ""
            action = "BUY" if buy_score >= BUY_FLOOR else "SKIP"
            print(f"  {i:>4}  {price:>8.5f}  {phase:<10}  {action:<6}  score={buy_score}{marker}")
            if buy_score >= BUY_FLOOR:
                position = Position(price, i)

    # ── Summary ───────────────────────────────────────────────────────────────
    final_price = prices_all[-1]
    print(f"\n── RESULT ────────────────────────────────────────────────────────")
    if trades:
        total = sum(t["net"] for t in trades)
        print(f"  {len(trades)} trade(s) | total net = ${total:+.4f}")
        for t in trades:
            print(f"    ${t['buy']:.5f} → ${t['sell']:.5f}  "
                  f"gain={t['gain']:+.2f}%  net=${t['net']:+.4f}  held={t['held']} candles")
    else:
        print("  0 trades completed.")

    if position:
        gain = (final_price - position.buy_price) / position.buy_price * 100
        net  = (gain - FEE_RT*100) / 100 * TRADE_USD
        print(f"\n  ⚠️  Still holding at end: bought candle {position.candle_idx} "
              f"@ ${position.buy_price:.5f}  gain={gain:+.2f}%  unrealized net=${net:+.4f}")
        issues.append(f"Open position never sold — gain={gain:+.2f}% at end of scenario")

    print(f"\n── ISSUES FOUND ──────────────────────────────────────────────────")
    if issues:
        for iss in issues:
            print(f"  ❌ {iss}")
    else:
        print("  None detected.")
    print()

if __name__ == "__main__":
    run()
