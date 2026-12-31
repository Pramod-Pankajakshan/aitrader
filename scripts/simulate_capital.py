"""
simulate_capital.py — Capital Flow Simulation
===============================================
Scenario:
  - Start with $100 USD available
  - 2 other tokens already held (LTC $20, SOL $20) — capital deployed = $40
  - XRP makes several profitable buy/sell cycles
  - Track: USD balance, trade size, daily profit, what happens to XRP allocation

Each candle = 5 min. XRP does 3 profitable cycles then goes flat.

Run:
    cd /Users/pramod/Documents/bot && python3 simulate_capital.py
"""

import sys, os, time, math
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import signals as SIG

# ── Starting state ────────────────────────────────────────────────────────────
USD_BAL       = 100.0    # cash available to deploy
HELD_CAPITAL  = 40.0     # LTC($20) + SOL($20) already deployed
TRADE_USD     = 20.0     # XRP allocation per trade (fixed for now)
SELL_PCT      = 2.5
FEE_RATE      = 0.001    # 0.1% per side
FEE_RT        = FEE_RATE * 2
FG_VALUE      = 50
BUY_FLOOR     = 50
HOLD_LIMIT    = 6.0
BTC_SIGNAL    = "neutral"
US_HOURS      = 10
BASE_XRP      = 0.55

# ── Price series: 3 dip/rise cycles then flat ─────────────────────────────────
def build_prices():
    prices, labels = [], []
    p = BASE_XRP

    # Warmup
    for _ in range(30):
        prices.append(p); labels.append("WARMUP")

    # Cycle 1: dip 4%, rise 7%
    for i in range(8):
        p *= 0.995
        prices.append(p); labels.append(f"CYCLE1-DIP  ({((p/BASE_XRP)-1)*100:+.2f}%)")
    for i in range(14):
        p *= 1.005
        prices.append(p); labels.append(f"CYCLE1-RISE ({((p/BASE_XRP)-1)*100:+.2f}%)")

    # Cycle 2: dip 3%, rise 6%
    for i in range(6):
        p *= 0.995
        prices.append(p); labels.append(f"CYCLE2-DIP  ({((p/BASE_XRP)-1)*100:+.2f}%)")
    for i in range(12):
        p *= 1.005
        prices.append(p); labels.append(f"CYCLE2-RISE ({((p/BASE_XRP)-1)*100:+.2f}%)")

    # Cycle 3: dip 3%, rise 5%
    for i in range(6):
        p *= 0.995
        prices.append(p); labels.append(f"CYCLE3-DIP  ({((p/BASE_XRP)-1)*100:+.2f}%)")
    for i in range(10):
        p *= 1.005
        prices.append(p); labels.append(f"CYCLE3-RISE ({((p/BASE_XRP)-1)*100:+.2f}%)")

    # Flat — XRP stalls
    for _ in range(20):
        prices.append(p); labels.append(f"FLAT        ({((p/BASE_XRP)-1)*100:+.2f}%)")

    return prices, labels

def flat_vols(n): return [800_000.0] * n
def ohlc(prices):
    return ([p*1.003 for p in prices],
            [p*0.997 for p in prices],
            [prices[max(0,i-1)] for i in range(len(prices))])

class Position:
    def __init__(self, price, idx, trade_usd):
        self.buy_price  = price
        self.peak_price = price
        self.qty        = trade_usd / price
        self.trade_usd  = trade_usd
        self.candle_idx = idx
        self.buy_ts     = time.time() - (idx * 300)

def run():
    prices_all, labels = build_prices()
    n = len(prices_all)

    print("\n" + "█"*70)
    print("  CAPITAL FLOW SIMULATION — XRP + $100 pool + LTC/SOL already held")
    print(f"  Start: ${USD_BAL:.2f} cash | LTC+SOL holding ${HELD_CAPITAL:.2f} | XRP trade size=${TRADE_USD:.2f}")
    print("█"*70)

    usd_bal      = USD_BAL
    daily_profit = 0.0
    trade_usd    = TRADE_USD   # XRP allocation — would be set by rebalance in real bot
    position     = None
    trades       = []
    issues       = []

    print(f"\n── CANDLE LOG ────────────────────────────────────────────────────────")
    print(f"  {'C':>4}  {'Price':>8}  {'Phase':<12}  {'Action':<6}  {'USD Bal':>8}  {'Daily $':>8}  Details")
    print(f"  {'─'*4}  {'─'*8}  {'─'*12}  {'─'*6}  {'─'*8}  {'─'*8}  {'─'*35}")

    def log_line(i, price, phase, action, details=""):
        print(f"  {i:>4}  {price:>8.5f}  {phase:<12}  {action:<6}  "
              f"${usd_bal:>7.2f}  ${daily_profit:>7.4f}  {details}")

    with mock.patch("signals._us_hours_pts", return_value=US_HOURS):
        for i in range(n):
            ws     = max(0, i - 179)
            prices = prices_all[ws:i+1]
            price  = prices[-1]
            phase  = labels[i].split("(")[0].strip()
            vols   = flat_vols(len(prices))
            hi, lo, op = ohlc(prices)

            if len(prices) < 30:
                continue

            if position and price > position.peak_price:
                position.peak_price = price

            # ── SELL ──────────────────────────────────────────────────────────
            if position:
                gain     = (price - position.buy_price) / position.buy_price * 100
                gross    = (price - position.buy_price) * position.qty
                fees     = (position.buy_price * position.qty * FEE_RATE +
                            price * position.qty * FEE_RATE)
                net_usd  = gross - fees
                net_pct  = gain - FEE_RT * 100

                target_hit  = gain >= SELL_PCT
                fee_covered = gain >= FEE_RT * 100

                if fee_covered and target_hit:
                    usd_bal      += position.trade_usd + net_usd   # capital back + profit
                    daily_profit += net_usd
                    held = i - position.candle_idx
                    log_line(i, price, phase, "SELL",
                             f"gain={gain:+.2f}% net=${net_usd:+.4f} "
                             f"held={held}c | cash now=${usd_bal:.2f}")
                    trades.append({
                        "candle": i, "buy": position.buy_price, "sell": price,
                        "gain": gain, "net_usd": net_usd,
                        "usd_bal_after": usd_bal,
                        "daily_after": daily_profit,
                        "trade_usd": position.trade_usd,
                    })

                    # ── What happens to XRP allocation after profit? ──────────
                    # Real bot calls rebalance_trade_sizes() after each sell.
                    # We simulate that: new allocation = 90% of usd_bal / n_tokens
                    # but capped at 30% of usd_bal per token.
                    n_tokens    = 10   # approximate — bot has ~10 tradeable tokens
                    deployable  = usd_bal * 0.90
                    raw_alloc   = deployable / n_tokens
                    max_alloc   = usd_bal * 0.30
                    new_trade_usd = min(raw_alloc, max_alloc)
                    new_trade_usd = max(new_trade_usd, 5.0)   # min order

                    print(f"  {'':>4}  {'':>8}  {'REBALANCE':<12}  {'':6}  "
                          f"${usd_bal:>7.2f}  {'':>8}  "
                          f"XRP alloc: ${trade_usd:.2f} → ${new_trade_usd:.2f} "
                          f"(90% of ${usd_bal:.2f} / {n_tokens} tokens, cap 30%)")

                    if new_trade_usd != trade_usd:
                        if new_trade_usd > trade_usd:
                            print(f"  {'':>4}  {'':>8}  {'':12}  {'':6}  "
                                  f"{'':>8}  {'':>8}  "
                                  f"  ↑ XRP gets MORE capital (profits reinvested)")
                        else:
                            print(f"  {'':>4}  {'':>8}  {'':12}  {'':6}  "
                                  f"{'':>8}  {'':>8}  "
                                  f"  ↓ XRP gets LESS capital")
                    trade_usd = new_trade_usd
                    position  = None
                    continue
                else:
                    flag = ""
                    if gain < -1.5:
                        flag = f"⚠️  DEEP UNDERWATER"
                        issues.append(f"Candle {i}: {gain:+.2f}% underwater")
                    log_line(i, price, phase, "HOLD",
                             f"gain={gain:+.2f}% {flag}")
                    continue

            # ── BUY ───────────────────────────────────────────────────────────
            if usd_bal < trade_usd:
                log_line(i, price, phase, "SKIP",
                         f"score=? — INSUFFICIENT CASH (${usd_bal:.2f} < ${trade_usd:.2f})")
                continue

            buy_score = SIG.score_buy(
                sym="XRP", price=price,
                prices=prices, volumes=vols,
                highs=hi, lows=lo, opens=op,
                btc_signal=BTC_SIGNAL, fg_value=FG_VALUE,
            )

            if buy_score >= BUY_FLOOR:
                usd_bal  -= trade_usd   # deploy capital
                position  = Position(price, i, trade_usd)
                log_line(i, price, phase, "BUY",
                         f"score={buy_score} trade=${trade_usd:.2f} | cash now=${usd_bal:.2f}")
            else:
                if i % 10 == 0:
                    log_line(i, price, phase, "SKIP", f"score={buy_score}")

    # ── Summary ───────────────────────────────────────────────────────────────
    print(f"\n── CAPITAL SUMMARY ───────────────────────────────────────────────────")
    print(f"  Started with:  ${USD_BAL:.2f} cash + ${HELD_CAPITAL:.2f} in LTC/SOL = ${USD_BAL+HELD_CAPITAL:.2f} total")
    print(f"  Ended with:    ${usd_bal:.2f} cash + ${HELD_CAPITAL:.2f} in LTC/SOL = ${usd_bal+HELD_CAPITAL:.2f} total")
    print(f"  XRP profits:   ${daily_profit:.4f}")
    print(f"  Trades:        {len(trades)}")
    print()

    if trades:
        print(f"  {'Trade':<6}  {'Buy':>8}  {'Sell':>8}  {'Gain':>7}  {'Net $':>7}  {'Size':>6}  {'Cash after':>10}  {'Daily':>8}")
        print(f"  {'─'*6}  {'─'*8}  {'─'*8}  {'─'*7}  {'─'*7}  {'─'*6}  {'─'*10}  {'─'*8}")
        for idx, t in enumerate(trades, 1):
            print(f"  {idx:<6}  {t['buy']:>8.5f}  {t['sell']:>8.5f}  "
                  f"{t['gain']:>+6.2f}%  ${t['net_usd']:>6.4f}  "
                  f"${t['trade_usd']:>5.2f}  ${t['usd_bal_after']:>9.2f}  "
                  f"${t['daily_after']:>7.4f}")

    if position:
        gain = (prices_all[-1] - position.buy_price) / position.buy_price * 100
        print(f"\n  ⚠️  Open position: bought @ ${position.buy_price:.5f} gain={gain:+.2f}% (unrealized)")
        issues.append(f"Open position at end, gain={gain:+.2f}%")

    print(f"\n── ISSUES ────────────────────────────────────────────────────────────")
    if issues:
        for iss in issues: print(f"  ❌ {iss}")
    else:
        print("  None detected.")
    print()

if __name__ == "__main__":
    run()
