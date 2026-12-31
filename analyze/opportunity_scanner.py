#!/usr/bin/env python3
"""
opportunity_scanner.py
======================
Pull Aug 3–5 OHLCV data from Binance.US and find every profitable
swing — no bot logic, just raw price action.

Usage:
    python3 opportunity_scanner.py
    python3 opportunity_scanner.py --start 2026-08-03 --end 2026-08-05
    python3 opportunity_scanner.py --interval 15m   # 1m, 5m, 15m, 1h
    python3 opportunity_scanner.py --capital 100    # your starting USD

Output:
    • Console table of every swing opportunity
    • opportunity_report.html  — visual chart + full breakdown
"""

import argparse
import json
import time
import urllib.request
from datetime import datetime, timezone
from typing import Optional

# ── Config ────────────────────────────────────────────────────────────────────

SYMBOLS = ["ETHUSD", "XRPUSD", "DOGEUSD", "SOLUSD", "ADAUSD", "HBARUSD", "XLMUSD"]
BASE_URL = "https://api.binance.us/api/v3"

# Swing detection thresholds (tweak these)
MIN_SWING_PCT  = 0.30   # minimum % move to count as an opportunity
MIN_HOLD_BARS  = 2      # minimum bars before selling
TRADE_SIZE_USD = 40     # position size per trade (approx)


# ── Binance.US fetcher ────────────────────────────────────────────────────────

def fetch_klines(symbol: str, interval: str, start_ms: int, end_ms: int) -> list:
    """Fetch OHLCV candles from Binance.US public API (no key needed)."""
    url = (f"{BASE_URL}/klines?symbol={symbol}&interval={interval}"
           f"&startTime={start_ms}&endTime={end_ms}&limit=1000")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=15) as r:
        raw = json.loads(r.read())
    # [open_time, open, high, low, close, volume, ...]
    return [
        {
            "ts":     int(c[0]),
            "dt":     datetime.fromtimestamp(int(c[0]) / 1000, tz=timezone.utc),
            "open":   float(c[1]),
            "high":   float(c[2]),
            "low":    float(c[3]),
            "close":  float(c[4]),
            "volume": float(c[5]),
        }
        for c in raw
    ]


def dt_to_ms(dt_str: str) -> int:
    dt = datetime.strptime(dt_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


# ── Swing finder — no indicators, just price structure ───────────────────────

def find_local_lows(candles: list, lookback: int = 3) -> list:
    """Find bars where low < all surrounding `lookback` bars on each side."""
    lows = []
    for i in range(lookback, len(candles) - lookback):
        c = candles[i]
        window = candles[i - lookback: i] + candles[i + 1: i + lookback + 1]
        if all(c["low"] <= w["low"] for w in window):
            lows.append(i)
    return lows


def find_local_highs(candles: list, lookback: int = 3) -> list:
    highs = []
    for i in range(lookback, len(candles) - lookback):
        c = candles[i]
        window = candles[i - lookback: i] + candles[i + 1: i + lookback + 1]
        if all(c["high"] >= w["high"] for w in window):
            highs.append(i)
    return highs


def find_swings(candles: list, min_pct: float, min_bars: int) -> list:
    """
    For every local low, find the next local high above it.
    Return a list of swing opportunities with buy/sell prices, timing, profit.
    """
    low_idxs  = find_local_lows(candles,  lookback=3)
    high_idxs = set(find_local_highs(candles, lookback=3))

    opportunities = []
    for li in low_idxs:
        buy_candle = candles[li]
        buy_price  = buy_candle["low"]   # optimistic: assume you catch the low
        buy_dt     = buy_candle["dt"]

        # Find the next local high after this low
        for hi in sorted(high_idxs):
            if hi <= li + min_bars:
                continue
            sell_candle = candles[hi]
            sell_price  = sell_candle["high"]
            sell_dt     = sell_candle["dt"]

            gain_pct = (sell_price - buy_price) / buy_price * 100
            if gain_pct < min_pct:
                continue

            hold_bars = hi - li
            hold_mins = hold_bars * _interval_minutes(candles)
            profit_usd = TRADE_SIZE_USD * gain_pct / 100

            opportunities.append({
                "buy_idx":    li,
                "sell_idx":   hi,
                "buy_dt":     buy_dt,
                "sell_dt":    sell_dt,
                "buy_price":  buy_price,
                "sell_price": sell_price,
                "gain_pct":   gain_pct,
                "hold_bars":  hold_bars,
                "hold_mins":  hold_mins,
                "profit_usd": profit_usd,
            })
            break  # only take the FIRST qualifying exit for each entry

    return opportunities


def _interval_minutes(candles: list) -> int:
    if len(candles) < 2:
        return 60
    delta = (candles[1]["ts"] - candles[0]["ts"]) / 1000 / 60
    return int(delta)


# ── What the bot actually did (from your log) ────────────────────────────────

BOT_TRADES = [
    # (sym, buy_dt_str, buy_price, sell_dt_str, sell_price, gain_pct)
    ("XRP",  "2026-08-03 20:36", 1.0704, "2026-08-03 21:38", 1.0750, 0.43),
    ("ETH",  "2026-08-04 00:03", 1862.79,"2026-08-04 00:40", 1868.57, 0.31),
    ("XRP",  "2026-08-04 02:40", 1.0721, "2026-08-04 07:05", 1.0747,  0.24),
    ("ETH",  "2026-08-04 09:30", 1870.71,"2026-08-04 09:32", 1871.00, 0.02),
    ("ETH",  "2026-08-04 09:53", 1862.92,"2026-08-04 09:56", 1864.10, 0.06),
    ("ETH",  "2026-08-04 10:00", 1857.60,"2026-08-04 10:02", 1858.88, 0.07),
    ("ETH",  "2026-08-04 10:03", 1860.95,"2026-08-04 10:04", 1861.70, 0.04),
    ("ETH",  "2026-08-04 10:10", 1859.70,"2026-08-04 11:05", 1871.13, 0.61),
    ("ETH",  "2026-08-04 11:05", 1870.02,"2026-08-04 11:07", 1870.96, 0.05),
    ("ETH",  "2026-08-04 11:11", 1867.10,"2026-08-04 11:15", 1868.15, 0.06),
    ("ETH",  "2026-08-04 11:15", 1866.74,"2026-08-04 11:45", 1870.55, 0.20),
    ("ETH",  "2026-08-04 12:02", 1870.67,"2026-08-04 12:36", 1871.00, 0.02),
    ("SOL",  "2026-08-04 12:03", 73.88,  "2026-08-04 15:10", 74.19,   0.42),
]


# ── HTML report builder ───────────────────────────────────────────────────────

def build_html(all_results: dict, start: str, end: str, interval: str) -> str:
    # Aggregate stats
    total_opps   = sum(len(v["opportunities"]) for v in all_results.values())
    total_avail  = sum(o["profit_usd"] for v in all_results.values() for o in v["opportunities"])
    bot_profit   = sum(t[5] / 100 * TRADE_SIZE_USD for t in BOT_TRADES)
    capture_rate = bot_profit / total_avail * 100 if total_avail > 0 else 0

    rows = []
    for sym, res in all_results.items():
        for o in res["opportunities"]:
            rows.append((sym, o))
    rows.sort(key=lambda x: x[1]["gain_pct"], reverse=True)

    opp_rows_html = ""
    for sym, o in rows:
        gain_cls = "good" if o["gain_pct"] >= 0.5 else "warn" if o["gain_pct"] >= 0.3 else ""
        fmt_price = lambda p: f"${p:.4f}" if p < 100 else f"${p:.2f}"
        h = int(o["hold_mins"] // 60)
        m = int(o["hold_mins"] % 60)
        hold_str = f"{h}h {m}m" if h else f"{m}m"
        opp_rows_html += f"""
        <tr>
          <td class="sym">{sym}</td>
          <td>{o['buy_dt'].strftime('%Aug%d %H:%M').replace('Aug','Aug')}</td>
          <td>{o['sell_dt'].strftime('%b%d %H:%M')}</td>
          <td>{fmt_price(o['buy_price'])}</td>
          <td>{fmt_price(o['sell_price'])}</td>
          <td class="{gain_cls}">{o['gain_pct']:.2f}%</td>
          <td class="{gain_cls}">${o['profit_usd']:.3f}</td>
          <td>{hold_str}</td>
        </tr>"""

    bot_rows_html = ""
    for sym, bdt, bp, sdt, sp, pct in BOT_TRADES:
        cls = "good" if pct >= 0.3 else "bad" if pct < 0.1 else ""
        fmt = lambda p: f"${p:.4f}" if p < 100 else f"${p:.2f}"
        profit = pct / 100 * TRADE_SIZE_USD
        bot_rows_html += f"""
        <tr>
          <td class="sym">{sym}</td>
          <td>{bdt[5:]}</td>
          <td>{sdt[5:]}</td>
          <td>{fmt(bp)}</td>
          <td>{fmt(sp)}</td>
          <td class="{cls}">{pct:.2f}%</td>
          <td class="{cls}">${profit:.3f}</td>
        </tr>"""

    # Per-symbol summary for the bar chart
    bar_html = ""
    for sym, res in all_results.items():
        avail = sum(o["profit_usd"] for o in res["opportunities"])
        n     = len(res["opportunities"])
        lo    = res.get("price_low", 0)
        hi    = res.get("price_high", 0)
        rng   = (hi - lo) / lo * 100 if lo > 0 else 0
        fmt   = lambda p: f"${p:.4f}" if p < 100 else f"${p:.2f}"
        bar_html += f"""
        <div class="sym-card">
          <div class="sym-name">{sym}</div>
          <div class="sym-stats">
            <span>{n} swings</span>
            <span class="avail">${avail:.2f} avail</span>
            <span>{fmt(lo)} – {fmt(hi)} ({rng:.1f}% range)</span>
          </div>
        </div>"""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>Opportunity Scanner — {start} to {end}</title>
<style>
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
       background: #0f1117; color: #e2e8f0; padding: 24px; }}
h1 {{ font-size: 22px; font-weight: 700; margin-bottom: 4px; }}
.sub {{ color: #64748b; font-size: 13px; margin-bottom: 28px; }}
h2 {{ font-size: 13px; font-weight: 600; color: #94a3b8; text-transform: uppercase;
      letter-spacing: 0.05em; margin-bottom: 12px; }}
.grid {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; margin-bottom: 28px; }}
.card {{ background: #1e2433; border-radius: 10px; padding: 16px 20px; border: 1px solid #2d3448; }}
.card .label {{ font-size: 11px; color: #64748b; text-transform: uppercase; letter-spacing: 0.05em; margin-bottom: 5px; }}
.card .val {{ font-size: 26px; font-weight: 700; }}
.green {{ color: #22c55e; }} .orange {{ color: #f59e0b; }}
.red {{ color: #ef4444; }} .blue {{ color: #60a5fa; }}
section {{ margin-bottom: 32px; }}
table {{ width: 100%; border-collapse: collapse; background: #1e2433;
         border-radius: 10px; overflow: hidden; border: 1px solid #2d3448; }}
th {{ padding: 10px 14px; text-align: left; font-size: 11px; color: #64748b;
      text-transform: uppercase; letter-spacing: 0.05em; border-bottom: 1px solid #2d3448; }}
td {{ padding: 9px 14px; font-size: 13px; border-bottom: 1px solid #1a1f2e;
      font-family: 'SF Mono', 'Fira Code', monospace; }}
tr:last-child td {{ border-bottom: none; }}
tr:hover td {{ background: #252d3f; }}
.sym {{ font-weight: 700; color: #60a5fa; }}
.good {{ color: #22c55e; }} .warn {{ color: #f59e0b; }} .bad {{ color: #ef4444; }}
.sym-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(220px,1fr));
             gap: 12px; margin-bottom: 28px; }}
.sym-card {{ background: #1e2433; border-radius: 8px; padding: 14px 16px;
             border: 1px solid #2d3448; }}
.sym-name {{ font-size: 15px; font-weight: 700; color: #60a5fa; margin-bottom: 6px; }}
.sym-stats {{ display: flex; flex-direction: column; gap: 3px; font-size: 12px; color: #94a3b8; }}
.avail {{ color: #22c55e; font-weight: 600; }}
.note-box {{ background: #1e2433; border-left: 3px solid #f59e0b; border-radius: 8px;
             padding: 16px 20px; margin-bottom: 20px; font-size: 13px; color: #cbd5e1; line-height: 1.6; }}
.note-box b {{ color: #f59e0b; }}
</style>
</head>
<body>
<h1>Opportunity Scanner — {start} → {end}</h1>
<p class="sub">Interval: {interval} · Position size: ${TRADE_SIZE_USD} · Min swing: {MIN_SWING_PCT}% · Pure price action, no indicators</p>

<div class="grid">
  <div class="card"><div class="label">Total Available Profit</div>
    <div class="val orange">${total_avail:.2f}</div></div>
  <div class="card"><div class="label">Bot Actually Made</div>
    <div class="val green">${bot_profit:.2f}</div></div>
  <div class="card"><div class="label">Capture Rate</div>
    <div class="val {'green' if capture_rate > 50 else 'red'}">{capture_rate:.0f}%</div></div>
  <div class="card"><div class="label">Swing Opportunities</div>
    <div class="val blue">{total_opps}</div></div>
</div>

<div class="note-box">
<b>How to read this:</b> Each row is a local price low → next local high, found purely by looking at the candle chart.
No RSI, no MACD, no scoring. If the price went down then up by ≥{MIN_SWING_PCT}%, it's counted.
This is the theoretical maximum a perfect trader could have extracted on {interval} candles with ${TRADE_SIZE_USD} per position.
</div>

<section>
<h2>Per-Token Summary</h2>
<div class="sym-grid">{bar_html}</div>
</section>

<section>
<h2>All Swing Opportunities (sorted by gain)</h2>
<table>
<thead><tr>
  <th>Token</th><th>Buy Time</th><th>Sell Time</th>
  <th>Buy Price</th><th>Sell Price</th><th>Gain %</th><th>Profit</th><th>Hold</th>
</tr></thead>
<tbody>{opp_rows_html}</tbody>
</table>
</section>

<section>
<h2>What the Bot Actually Did (closed trades)</h2>
<table>
<thead><tr>
  <th>Token</th><th>Buy Time</th><th>Sell Time</th>
  <th>Buy Price</th><th>Sell Price</th><th>Gain %</th><th>Profit</th>
</tr></thead>
<tbody>{bot_rows_html}</tbody>
</table>
</section>

<p style="color:#475569;font-size:12px;margin-top:20px">
Generated {datetime.now().strftime('%Y-%m-%d %H:%M')} · data from Binance.US public API
</p>
</body>
</html>"""


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    global TRADE_SIZE_USD, MIN_SWING_PCT  # must be first — before any use of these names

    parser = argparse.ArgumentParser(description="Binance.US opportunity scanner")
    parser.add_argument("--start",    default="2026-08-03", help="Start date YYYY-MM-DD")
    parser.add_argument("--end",      default="2026-08-06", help="End date YYYY-MM-DD (exclusive)")
    parser.add_argument("--interval", default="15m",
                        choices=["1m","3m","5m","15m","30m","1h"],
                        help="Candle interval")
    parser.add_argument("--min-swing", type=float, default=MIN_SWING_PCT,
                        help=f"Min %% move to count (default {MIN_SWING_PCT})")
    parser.add_argument("--capital",  type=float, default=TRADE_SIZE_USD,
                        help=f"Position size USD (default {TRADE_SIZE_USD})")
    parser.add_argument("--output",   default="opportunity_report.html")
    args = parser.parse_args()

    TRADE_SIZE_USD = args.capital
    MIN_SWING_PCT  = args.min_swing

    start_ms = dt_to_ms(args.start)
    end_ms   = dt_to_ms(args.end)

    print(f"\n📡 Fetching {args.interval} candles from Binance.US")
    print(f"   {args.start} → {args.end}\n")

    all_results = {}

    for sym in SYMBOLS:
        try:
            candles = fetch_klines(sym, args.interval, start_ms, end_ms)
            if not candles:
                print(f"  {sym}: no data")
                continue

            lows  = [c["low"]  for c in candles]
            highs = [c["high"] for c in candles]
            opps  = find_swings(candles, MIN_SWING_PCT, MIN_HOLD_BARS)

            all_results[sym] = {
                "candles":      candles,
                "opportunities": opps,
                "price_low":    min(lows),
                "price_high":   max(highs),
            }

            total_avail = sum(o["profit_usd"] for o in opps)
            fmt = lambda p: f"${p:.4f}" if p < 100 else f"${p:.2f}"
            print(f"  {sym:8s}  {len(candles):3d} candles  "
                  f"range {fmt(min(lows))}–{fmt(max(highs))}  "
                  f"{len(opps)} swings  ${total_avail:.3f} available")

            time.sleep(0.15)  # be polite to the API

        except Exception as e:
            print(f"  {sym}: ERROR — {e}")

    if not all_results:
        print("\n❌ No data fetched. Check your network/API access.")
        return

    # Console summary
    print("\n" + "=" * 65)
    print(f"{'Token':<8} {'Entry':>10} {'Exit':>10} {'Gain%':>7} {'Hold':>7} {'Profit$':>8}")
    print("-" * 65)

    all_opps = [(sym, o) for sym, res in all_results.items() for o in res["opportunities"]]
    all_opps.sort(key=lambda x: x[1]["gain_pct"], reverse=True)

    grand_total = 0
    for sym, o in all_opps:
        h  = int(o["hold_mins"] // 60)
        m  = int(o["hold_mins"] % 60)
        hs = f"{h}h{m:02d}m" if h else f"{m}m"
        fmt = lambda p: f"{p:.4f}" if p < 100 else f"{p:.2f}"
        print(f"{sym:<8} ${fmt(o['buy_price']):>9} ${fmt(o['sell_price']):>9}"
              f"  {o['gain_pct']:>5.2f}%  {hs:>7}  ${o['profit_usd']:>6.3f}")
        grand_total += o["profit_usd"]

    bot_total = sum(t[5] / 100 * TRADE_SIZE_USD for t in BOT_TRADES)
    print("=" * 65)
    print(f"  Total available:  ${grand_total:.3f}")
    print(f"  Bot captured:     ${bot_total:.3f}")
    print(f"  Capture rate:     {bot_total/grand_total*100:.1f}%" if grand_total else "")

    # Write HTML
    html = build_html(all_results, args.start, args.end, args.interval)
    with open(args.output, "w") as f:
        f.write(html)
    print(f"\n✅ Report saved → {args.output}")
    print(f"   Open in browser: open {args.output}\n")


if __name__ == "__main__":
    main()