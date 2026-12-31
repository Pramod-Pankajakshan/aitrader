#!/usr/bin/env python3
"""
simulate_xrp_bull.py — Synthetic XRP bull run simulation
Generates fake 1-min candles with a realistic bull run pattern,
then runs them through SimpleBot's rule engine + signals.py scorer.

Scenario:
  Phase 1: Quiet drift (30 min)     — base price, low volatility
  Phase 2: Sharp dip (15 min)       — bot's buy trigger zone
  Phase 3: Recovery + ramp (45 min) — bull run begins
  Phase 4: Parabolic spike (30 min) — peak of bull run
  Phase 5: Cool-down (60 min)       — leveling off

Usage:
    python3 simulate_xrp_bull.py
    python3 simulate_xrp_bull.py --fg 60   # greed market
    python3 simulate_xrp_bull.py --btc bull
    python3 simulate_xrp_bull.py --spike 20  # 20% bull spike (default 12%)
"""

import sys
import math
import random

random.seed(42)  # reproducible

try:
    import signals as SIG
    _SIG_OK = True
except ImportError:
    print("⚠  signals.py not found in current folder — SIG column will be N/A")
    _SIG_OK = False

# ── Config ────────────────────────────────────────────────────────────────────
SYM        = "XRP"
BASE_PRICE = 1.04       # starting price
BUY_DIP    = 1.5        # % dip from 20-bar peak to trigger buy
SELL_PCT   = 2.5        # % gain to trigger sell
TRADE_USD  = 25.0
PEAK_BARS  = 20

def score_floor(fg):
    if fg <= 24: return 33
    if fg <= 35: return 35
    if fg <= 59: return 45
    if fg <= 79: return 52
    return 58

def rule_score(dip_pct, threshold):
    if threshold == 0: return 0
    return min(95, int(45 * dip_pct / threshold))

# ── Synthetic candle generator ─────────────────────────────────────────────────
def make_candles(spike_pct=12.0):
    """
    Returns list of dicts: {bar, close, open, high, low, volume, phase}
    """
    candles = []
    price   = BASE_PRICE
    bar     = 0

    def add(phase, target, n_bars, noise=0.0005, vol_base=50000):
        nonlocal price, bar
        for i in range(n_bars):
            step  = (target - price) / max(1, n_bars - i)
            noise_val = random.uniform(-noise, noise) * price
            close = round(price + step + noise_val, 6)
            open_ = round(price + random.uniform(-noise/2, noise/2) * price, 6)
            high  = round(max(open_, close) + abs(noise_val) * 0.5, 6)
            low   = round(min(open_, close) - abs(noise_val) * 0.5, 6)
            vol   = vol_base * random.uniform(0.7, 1.4)
            candles.append({
                "bar":    bar,
                "open":   open_,
                "high":   high,
                "low":    low,
                "close":  close,
                "volume": round(vol, 2),
                "phase":  phase,
            })
            price = close
            bar  += 1

    peak_price = BASE_PRICE * 1.005   # tiny upward drift before dip

    # Phase 1: Quiet drift (30 bars)
    add("quiet",      peak_price,                         30, noise=0.0003, vol_base=40000)

    # Phase 2: Dip (15 bars) — trigger zone, drop ~2%
    dip_target = peak_price * (1 - 0.022)
    add("dip",        dip_target,                         15, noise=0.0004, vol_base=80000)

    # Phase 3: Recovery (20 bars)
    add("recovery",   peak_price * 1.01,                  20, noise=0.0004, vol_base=90000)

    # Phase 4: Bull ramp (40 bars) — gradual climb to spike
    ramp_top = BASE_PRICE * (1 + spike_pct / 100 * 0.7)
    add("bull_ramp",  ramp_top,                           40, noise=0.0006, vol_base=150000)

    # Phase 5: Parabolic spike (20 bars)
    spike_top = BASE_PRICE * (1 + spike_pct / 100)
    add("spike",      spike_top,                          20, noise=0.0008, vol_base=300000)

    # Phase 6: Cool-down / plateau (55 bars)
    plateau = spike_top * 0.97
    add("plateau",    plateau,                            55, noise=0.0005, vol_base=120000)

    return candles


# ── Simulate ──────────────────────────────────────────────────────────────────
def simulate(candles, fg_val, btc_signal, use_sig):
    floor    = score_floor(fg_val)
    trades   = []
    position = None
    sig_blocks = 0

    closes  = [c["close"]  for c in candles]
    volumes = [c["volume"] for c in candles]
    highs_l = [c["high"]   for c in candles]

    for i, c in enumerate(candles):
        close = c["close"]

        # ── SELL ──────────────────────────────────────────────────────────────
        if position:
            target = position["buy_price"] * (1 + SELL_PCT / 100)
            if close >= target:
                profit_pct = (close - position["buy_price"]) / position["buy_price"] * 100
                profit_usd = profit_pct / 100 * TRADE_USD
                trades.append({
                    "action":     "SELL",
                    "bar":        i,
                    "phase":      c["phase"],
                    "buy_bar":    position["buy_bar"],
                    "buy_phase":  position["buy_phase"],
                    "buy_price":  position["buy_price"],
                    "sell_price": close,
                    "profit_pct": round(profit_pct, 3),
                    "profit_usd": round(profit_usd, 4),
                    "bars_held":  i - position["buy_bar"],
                    "sig_score":  position.get("sig_score"),
                })
                position = None
            continue

        # ── BUY ───────────────────────────────────────────────────────────────
        window = highs_l[max(0, i - PEAK_BARS): i + 1]
        peak   = max(window)
        dip    = (peak - close) / peak * 100 if peak > 0 else 0
        rscore = rule_score(dip, BUY_DIP)

        if dip >= BUY_DIP and rscore >= floor:
            sig_score = None
            blocked   = False

            if use_sig and _SIG_OK and i >= 30:
                pw = closes[max(0, i - 60): i + 1]
                vw = volumes[max(0, i - 60): i + 1]
                try:
                    sig_score = SIG.score_buy(
                        sym=SYM, price=close,
                        prices=pw, volumes=vw,
                        highs=pw, lows=pw, opens=pw,
                        btc_signal=btc_signal, fg_value=fg_val,
                    )
                    if sig_score < 50:
                        blocked = True
                        sig_blocks += 1
                        trades.append({
                            "action":    "BLOCKED",
                            "bar":       i,
                            "phase":     c["phase"],
                            "price":     close,
                            "dip_pct":   round(dip, 2),
                            "rule_score":rscore,
                            "sig_score": sig_score,
                        })
                except Exception:
                    sig_score = -1

            if not blocked:
                position = {
                    "buy_price": close,
                    "buy_bar":   i,
                    "buy_phase": c["phase"],
                    "sig_score": sig_score,
                }
                trades.append({
                    "action":     "BUY",
                    "bar":        i,
                    "phase":      c["phase"],
                    "price":      close,
                    "dip_pct":   round(dip, 2),
                    "rule_score": rscore,
                    "sig_score":  sig_score,
                })

    # Open at end
    if position:
        cur = candles[-1]["close"]
        unreal_pct = (cur - position["buy_price"]) / position["buy_price"] * 100
        unreal_usd = unreal_pct / 100 * TRADE_USD
        trades.append({
            "action":        "OPEN",
            "bar":           len(candles) - 1,
            "phase":         candles[-1]["phase"],
            "buy_bar":       position["buy_bar"],
            "buy_phase":     position["buy_phase"],
            "buy_price":     position["buy_price"],
            "current_price": cur,
            "unreal_pct":    round(unreal_pct, 3),
            "unreal_usd":    round(unreal_usd, 4),
            "bars_held":     len(candles) - 1 - position["buy_bar"],
            "sig_score":     position.get("sig_score"),
        })

    return trades, sig_blocks


# ── Print ──────────────────────────────────────────────────────────────────────
def print_results(label, trades, sig_enabled):
    buys     = [t for t in trades if t["action"] == "BUY"]
    sells    = [t for t in trades if t["action"] == "SELL"]
    opens    = [t for t in trades if t["action"] == "OPEN"]
    blocked  = [t for t in trades if t["action"] == "BLOCKED"]

    profit   = sum(t["profit_usd"] for t in sells)
    unreal   = sum(t["unreal_usd"] for t in opens)
    total    = profit + unreal

    print(f"\n{'='*62}")
    print(f"  {label}")
    print(f"{'='*62}")
    print(f"  Buys triggered  : {len(buys)}")
    if sig_enabled:
        print(f"  Buys blocked    : {len(blocked)}")
    print(f"  Sells completed : {len(sells)}")
    print(f"  Open positions  : {len(opens)}")
    print(f"  Realised profit : ${profit:.4f}")
    if opens:
        sign = "+" if unreal >= 0 else ""
        print(f"  Unrealised P&L  : {sign}${unreal:.4f}")
    print(f"  Total P&L       : ${total:.4f}")

    if buys:
        print(f"\n  {'─'*58}")
        print(f"  BUY events")
        print(f"  {'─'*58}")
        for t in buys:
            sig = f"  SIG={t['sig_score']}" if t.get("sig_score") is not None else ""
            print(f"  bar={t['bar']:3d}  [{t['phase']:10s}]  "
                  f"${t['price']:.5f}  dip={t['dip_pct']:.2f}%  rule={t['rule_score']}{sig}")

    if blocked:
        print(f"\n  {'─'*58}")
        print(f"  BLOCKED by SIG (rule passed, SIG said no)")
        print(f"  {'─'*58}")
        for t in blocked:
            print(f"  bar={t['bar']:3d}  [{t['phase']:10s}]  "
                  f"${t['price']:.5f}  dip={t['dip_pct']:.2f}%  rule={t['rule_score']}  SIG={t['sig_score']}")

    if sells:
        print(f"\n  {'─'*58}")
        print(f"  COMPLETED TRADES")
        print(f"  {'─'*58}")
        for t in sells:
            sig = f"  SIG={t['sig_score']}" if t.get("sig_score") is not None else ""
            print(f"  buy bar={t['buy_bar']:3d} [{t['buy_phase']:10s}]  "
                  f"→ sell bar={t['bar']:3d} [{t['phase']:10s}]  "
                  f"${t['buy_price']:.5f}→${t['sell_price']:.5f}  "
                  f"{t['profit_pct']:+.2f}%  ${t['profit_usd']:.4f}  {t['bars_held']}bars{sig}")

    if opens:
        print(f"\n  {'─'*58}")
        print(f"  OPEN AT END OF WINDOW")
        print(f"  {'─'*58}")
        for t in opens:
            sign = "+" if t["unreal_pct"] >= 0 else ""
            print(f"  bought bar={t['buy_bar']:3d} [{t['buy_phase']:10s}]  "
                  f"${t['buy_price']:.5f} → now ${t['current_price']:.5f}  "
                  f"{sign}{t['unreal_pct']:.2f}%  ${t['unreal_usd']:.4f}")


# ── Price chart (ASCII) ────────────────────────────────────────────────────────
def print_chart(candles, trades):
    closes = [c["close"] for c in candles]
    lo, hi = min(closes), max(closes)
    height = 12
    width  = min(len(closes), 120)
    step   = max(1, len(closes) // width)

    buy_bars  = {t["bar"] for t in trades if t["action"] == "BUY"}
    sell_bars = {t["bar"] for t in trades if t["action"] == "SELL"}
    block_bars= {t["bar"] for t in trades if t["action"] == "BLOCKED"}

    sampled = closes[::step][:width]
    bars    = list(range(0, len(closes), step))[:width]

    print(f"\n  XRP Price Chart (synthetic bull run)   lo=${lo:.4f}  hi=${hi:.4f}")
    print(f"  B=buy  S=sell  X=SIG-blocked\n")

    for row in range(height, -1, -1):
        threshold = lo + (hi - lo) * row / height
        line = "  "
        for j, (b, price) in enumerate(zip(bars, sampled)):
            if buy_bars  & set(range(b, b + step)):
                line += "B"
            elif sell_bars & set(range(b, b + step)):
                line += "S"
            elif block_bars & set(range(b, b + step)):
                line += "X"
            elif price >= threshold:
                line += "█"
            else:
                line += " "
        if row % 3 == 0:
            line += f"  ${threshold:.4f}"
        print(line)

    # Phase labels
    phases = [c["phase"] for c in candles]
    phase_line = "  "
    prev = None
    for i, c in enumerate(candles[::step][:width]):
        ph = c["phase"]
        if ph != prev:
            phase_line += ph[0].upper()
            prev = ph
        else:
            phase_line += "·"
    print(phase_line)
    print("  Q=quiet  D=dip  R=recovery  B=bull_ramp  S=spike  P=plateau\n")


# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    fg_val     = 27
    btc_signal = "neutral"
    spike_pct  = 12.0

    if "--fg"    in sys.argv: fg_val     = int(sys.argv[sys.argv.index("--fg")    + 1])
    if "--btc"   in sys.argv: btc_signal =     sys.argv[sys.argv.index("--btc")   + 1]
    if "--spike" in sys.argv: spike_pct  = float(sys.argv[sys.argv.index("--spike") + 1])

    floor    = score_floor(fg_val)
    fg_label = ("Extreme Fear" if fg_val<=24 else "Fear" if fg_val<=35 else
                "Neutral" if fg_val<=59 else "Greed" if fg_val<=79 else "Extreme Greed")

    candles = make_candles(spike_pct)
    total_bars = len(candles)

    print(f"\n{'='*62}")
    print(f"  XRP Bull Run Simulation — SimpleBot v4.3")
    print(f"{'='*62}")
    print(f"  Base price : ${BASE_PRICE}")
    print(f"  Bull spike : +{spike_pct:.0f}%  (peak ${BASE_PRICE*(1+spike_pct/100):.4f})")
    print(f"  Bars       : {total_bars} (≈{total_bars} minutes)")
    print(f"  F&G        : {fg_val} ({fg_label})  |  rule floor={floor}")
    print(f"  BTC signal : {btc_signal}")
    print(f"  Bot config : buy_dip={BUY_DIP}%  sell_tgt={SELL_PCT}%  size=${TRADE_USD}")
    print(f"  SIG engine : {'✅ loaded' if _SIG_OK else '❌ not found'}")

    # Phase summary
    from itertools import groupby
    print(f"\n  Phase timeline:")
    for ph, grp in groupby(enumerate(candles), key=lambda x: x[1]["phase"]):
        bars = list(grp)
        start, end = bars[0][0], bars[-1][0]
        p0 = candles[start]["close"]
        p1 = candles[end]["close"]
        chg = (p1 - p0) / p0 * 100
        print(f"    bars {start:3d}–{end:3d}  [{ph:10s}]  ${p0:.5f}→${p1:.5f}  {chg:+.2f}%")

    # ── Mode A: rule only ──────────────────────────────────────────────────────
    rule_trades, _ = simulate(candles, fg_val, btc_signal, use_sig=False)
    print_results("MODE A — Rule-only", rule_trades, sig_enabled=False)
    print_chart(candles, rule_trades)

    # ── Mode B: rule + SIG ─────────────────────────────────────────────────────
    if _SIG_OK:
        sig_trades, sig_blocks = simulate(candles, fg_val, btc_signal, use_sig=True)
        print_results(f"MODE B — Rule + SIG filter", sig_trades, sig_enabled=True)

        # Delta
        r_profit = sum(t["profit_usd"] for t in rule_trades if t["action"]=="SELL")
        r_open   = sum(t["unreal_usd"] for t in rule_trades if t["action"]=="OPEN")
        s_profit = sum(t["profit_usd"] for t in sig_trades  if t["action"]=="SELL")
        s_open   = sum(t["unreal_usd"] for t in sig_trades  if t["action"]=="OPEN")
        delta    = (s_profit + s_open) - (r_profit + r_open)
        sign     = "+" if delta >= 0 else ""

        print(f"\n{'='*62}")
        print(f"  VERDICT")
        print(f"{'='*62}")
        print(f"  SIG blocks    : {sig_blocks}")
        print(f"  P&L delta     : {sign}${delta:.4f}")
        if delta > 0.01:
            print(f"  ✅  SIG filter improved results — fewer bad entries")
        elif delta < -0.01:
            print(f"  ⚠   SIG filter cost money — review score_buy threshold")
        else:
            print(f"  ➡   SIG filter neutral — market conditions dominated")
        print(f"{'='*62}\n")


if __name__ == "__main__":
    main()
