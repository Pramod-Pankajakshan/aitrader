"""
simulate.py — Bot Behavior Simulator
=====================================
Runs 5 price scenarios through the real signal scoring logic and prints
a candle-by-candle timeline of what the bot would decide.

No asserts. No exchange calls. Pure signal analysis.

Run:
    cd /Users/pramod/Documents/bot && python3 simulate.py

Scenarios:
    1. Bull run — 1 token (LTC)
    2. Bull run — 2 tokens (LTC + XRP)
    3. Crash
    4. 2% oscillation (up/down cycle)
    5. 5% oscillation (up/down cycle)
"""

import sys, os, math, time
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import signals as SIG

# ─────────────────────────────────────────────────────────────────────────────
#  Constants (mirrors bot defaults)
# ─────────────────────────────────────────────────────────────────────────────
BUY_FLOOR      = 50      # score >= 50 → buy signal
SELL_TARGET    = 2.5     # % gain to sell
FEE_RT         = 0.002   # 0.1% buy + 0.1% sell round-trip
HOLD_LIMIT_H   = 6.0     # max hold hours
FG_VALUE       = 50      # Fear & Greed neutral
TRADE_USD      = 20.0    # USD per trade

# ─────────────────────────────────────────────────────────────────────────────
#  Price series builders
# ─────────────────────────────────────────────────────────────────────────────
def _bull_run(base, candles=180, gain_pct=20.0):
    """Steady climb from base → base*(1+gain_pct/100) over `candles` steps."""
    target = base * (1 + gain_pct / 100)
    step   = (target - base) / candles
    return [base + step * i for i in range(candles)]

def _crash(base, candles=180, rise_pct=5.0, crash_pct=20.0, crash_at=60):
    """Rises gently then crashes hard at candle `crash_at`."""
    prices = []
    rise_step = (base * rise_pct / 100) / crash_at
    for i in range(crash_at):
        prices.append(base + rise_step * i)
    top = prices[-1]
    crash_step = (top * crash_pct / 100) / (candles - crash_at)
    for i in range(candles - crash_at):
        prices.append(top - crash_step * i)
    return prices

def _oscillate(base, candles=180, swing_pct=2.0, period=30):
    """Zigzag: rises swing_pct, falls swing_pct, repeats every `period` candles."""
    prices = []
    for i in range(candles):
        phase = (i % period) / period          # 0→1 over each period
        swing = math.sin(phase * 2 * math.pi)  # -1 to +1
        prices.append(base * (1 + swing * swing_pct / 100))
    return prices

def _flat_volumes(n, base=500_000.0):
    return [base] * n

def _synthetic_ohlc(prices):
    """Derive simple highs/lows/opens from close prices."""
    highs  = [p * 1.005 for p in prices]
    lows   = [p * 0.995 for p in prices]
    opens  = [prices[max(0, i-1)] for i in range(len(prices))]
    return highs, lows, opens

# ─────────────────────────────────────────────────────────────────────────────
#  Simulator core
# ─────────────────────────────────────────────────────────────────────────────
class Position:
    def __init__(self, sym, price, candle_idx):
        self.sym        = sym
        self.buy_price  = price
        self.peak_price = price
        self.qty        = TRADE_USD / price
        self.candle_idx = candle_idx
        self.buy_ts     = time.time() - (candle_idx * 60)  # each candle = 5min

def simulate_scenario(name, tokens_prices, btc_signal="bull", mkt_pulse="CALM",
                       daily_profit=0.0, seed_position=None):
    """
    tokens_prices: dict of {sym: [price list]}
    Ticks through all candles, prints decisions.
    Returns list of completed trades.
    """
    print(f"\n{'═'*65}")
    print(f"  SCENARIO: {name}")
    print(f"  BTC signal={btc_signal}  Market pulse={mkt_pulse}  Daily profit=${daily_profit:.2f}")
    print(f"{'═'*65}")

    positions = {}   # sym → Position
    trades    = []   # completed trades

    # Seed a position if requested (for crash scenario — bot already holds)
    if seed_position:
        sym, buy_price = seed_position
        positions[sym] = Position(sym, buy_price, 0)
        print(f"  [SEED] {sym} position @ ${buy_price:.4f}")

    # All price series must be same length; use shortest
    n_candles = min(len(v) for v in tokens_prices.values())

    with mock.patch("signals._us_hours_pts", return_value=0):
        for i in range(n_candles):
            for sym, prices_all in tokens_prices.items():
                # Build rolling window up to candle i (min 30 for RSI)
                window_start = max(0, i - 179)
                prices   = prices_all[window_start : i + 1]
                price    = prices[-1]
                volumes  = _flat_volumes(len(prices))
                highs, lows, opens = _synthetic_ohlc(prices)

                if len(prices) < 30:
                    continue   # not enough data yet — warming up

                # Update peak if holding
                if sym in positions:
                    if price > positions[sym].peak_price:
                        positions[sym].peak_price = price

                # ── SELL check ────────────────────────────────────────────────
                if sym in positions:
                    pos      = positions[sym]
                    gain_pct = (price - pos.buy_price) / pos.buy_price * 100

                    # crash stoploss: holding at loss + crash + daily buffer
                    crash_stoploss = (
                        btc_signal == "crash"
                        and gain_pct < 0
                        and daily_profit > 15.0 * 1.5
                        and (daily_profit + gain_pct / 100 * TRADE_USD) >= 10.0
                    )

                    # fee guard: must cover 0.2% round-trip
                    fee_break_even = gain_pct >= 0.2

                    # target hit
                    target_hit = gain_pct >= SELL_TARGET

                    # score-based urgency
                    sell_score = SIG.score_sell(
                        sym=sym, price=price, buy_price=pos.buy_price,
                        buy_timestamp=pos.buy_ts, hold_limit_h=HOLD_LIMIT_H,
                        prices=prices, volumes=volumes,
                        highs=highs, lows=lows, opens=opens,
                        btc_signal=btc_signal, fg_value=FG_VALUE,
                    )

                    should_sell = False
                    sell_reason = ""
                    if crash_stoploss:
                        should_sell = True
                        sell_reason = f"CRASH_STOPLOSS (gain={gain_pct:+.2f}%)"
                    elif fee_break_even and target_hit:
                        should_sell = True
                        sell_reason = f"TARGET_HIT ({gain_pct:+.2f}% >= {SELL_TARGET}%)"
                    elif fee_break_even and sell_score >= 65:
                        should_sell = True
                        sell_reason = f"SELL_SIGNAL (score={sell_score} gain={gain_pct:+.2f}%)"

                    if should_sell:
                        net_gain_pct = gain_pct - FEE_RT * 100
                        net_usd      = net_gain_pct / 100 * TRADE_USD
                        held         = i - pos.candle_idx
                        print(f"  [{i:>3}] {sym} SELL  @ ${price:.4f} | "
                              f"gain={gain_pct:+.2f}% net={net_gain_pct:+.2f}% "
                              f"(${net_usd:+.2f}) | held={held} candles | {sell_reason}")
                        trades.append({
                            "sym": sym, "action": "SELL",
                            "buy": pos.buy_price, "sell": price,
                            "gain_pct": round(gain_pct, 3),
                            "net_usd": round(net_usd, 4),
                            "held_candles": held,
                            "reason": sell_reason,
                        })
                        del positions[sym]
                        daily_profit += net_usd
                        continue

                    # Holding — print periodic status
                    hold_score = SIG.score_hold(
                        sym=sym, price=price, buy_price=pos.buy_price,
                        buy_timestamp=pos.buy_ts, hold_limit_h=HOLD_LIMIT_H,
                        prices=prices, volumes=volumes,
                        highs=highs, lows=lows, opens=opens,
                        btc_signal=btc_signal, fg_value=FG_VALUE,
                        peak_price=pos.peak_price,
                    )
                    if i % 20 == 0 or i == n_candles - 1:
                        print(f"  [{i:>3}] {sym} HOLD  @ ${price:.4f} | "
                              f"gain={gain_pct:+.2f}% | hold_score={hold_score} | sell_score={sell_score}")
                    continue

                # ── BUY check ─────────────────────────────────────────────────
                if mkt_pulse in ("CRASH", "DECLINE"):
                    continue  # market pulse blocks all buys

                buy_score = SIG.score_buy(
                    sym=sym, price=price,
                    prices=prices, volumes=volumes,
                    highs=highs, lows=lows, opens=opens,
                    btc_signal=btc_signal, fg_value=FG_VALUE,
                )

                decision = "SKIP "
                if buy_score >= BUY_FLOOR:
                    decision = "BUY  "
                    positions[sym] = Position(sym, price, i)

                if i % 10 == 0 or buy_score >= BUY_FLOOR:
                    print(f"  [{i:>3}] {sym} {decision}@ ${price:.4f} | "
                          f"buy_score={buy_score}"
                          + (f"  ← BUYING" if buy_score >= BUY_FLOOR else ""))

    # Summary
    print(f"\n  {'─'*55}")
    if not trades:
        print(f"  Result: 0 trades executed.")
    else:
        total_net = sum(t["net_usd"] for t in trades)
        print(f"  Result: {len(trades)} trade(s) | total net = ${total_net:+.2f}")
        for t in trades:
            print(f"    {t['sym']} buy=${t['buy']:.4f} sell={t['sell']:.4f} "
                  f"gain={t['gain_pct']:+.2f}% net=${t['net_usd']:+.4f} "
                  f"held={t['held_candles']} candles  [{t['reason']}]")
    print()


# ─────────────────────────────────────────────────────────────────────────────
#  Run all scenarios
# ─────────────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    BASE_LTC = 85.0
    BASE_XRP = 0.55

    print("\n" + "█"*65)
    print("  BOT BEHAVIOR SIMULATOR")
    print("  Each candle = 5 min  |  BUY floor=50  |  Sell target=2.5%")
    print("█"*65)

    # ── Scenario 1: Bull run — 1 token ───────────────────────────────────────
    simulate_scenario(
        name       = "1 — Bull Run (1 token: LTC, +20% over 180 candles)",
        tokens_prices = {"LTC": _bull_run(BASE_LTC, candles=180, gain_pct=20.0)},
        btc_signal = "bull",
        mkt_pulse  = "CALM",
    )

    # ── Scenario 2: Bull run — 2 tokens ──────────────────────────────────────
    simulate_scenario(
        name       = "2 — Bull Run (2 tokens: LTC + XRP, +20%)",
        tokens_prices = {
            "LTC": _bull_run(BASE_LTC, candles=180, gain_pct=20.0),
            "XRP": _bull_run(BASE_XRP, candles=180, gain_pct=20.0),
        },
        btc_signal = "bull",
        mkt_pulse  = "CALM",
    )

    # ── Scenario 3: Crash ─────────────────────────────────────────────────────
    # Bot holds LTC from candle 0 (seeded at base price), then crash hits at candle 60
    simulate_scenario(
        name          = "3 — Crash (LTC rises 5% then crashes 20% at candle 60)",
        tokens_prices = {"LTC": _crash(BASE_LTC, candles=180, rise_pct=5.0, crash_pct=20.0, crash_at=60)},
        btc_signal    = "crash",
        mkt_pulse     = "CRASH",
        daily_profit  = 35.0,   # buffer so crash_stoploss can fire
        seed_position = ("LTC", BASE_LTC),
    )

    # ── Scenario 4: 2% oscillation ────────────────────────────────────────────
    simulate_scenario(
        name       = "4 — 2% Oscillation (LTC zigzags ±2% every 30 candles)",
        tokens_prices = {"LTC": _oscillate(BASE_LTC, candles=180, swing_pct=2.0, period=30)},
        btc_signal = "neutral",
        mkt_pulse  = "CALM",
    )

    # ── Scenario 5: 5% oscillation ────────────────────────────────────────────
    simulate_scenario(
        name       = "5 — 5% Oscillation (LTC zigzags ±5% every 30 candles)",
        tokens_prices = {"LTC": _oscillate(BASE_LTC, candles=180, swing_pct=5.0, period=30)},
        btc_signal = "neutral",
        mkt_pulse  = "CALM",
    )
