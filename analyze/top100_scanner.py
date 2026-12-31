#!/usr/bin/env python3
"""
top100_scanner.py
=================
Scan the top N coins by 24h USD volume on Binance.US over the last 6 months
(or a custom date range) and rank them by swing-trade opportunity.

Each run generates a NEW timestamped HTML report — nothing is overwritten.

Usage:
    python3 top100_scanner.py
    python3 top100_scanner.py --top 50
    python3 top100_scanner.py --top 100 --months 6
    python3 top100_scanner.py --start 2026-02-01 --end 2026-08-05
    python3 top100_scanner.py --interval 1h --min-swing 0.5 --capital 40
    python3 top100_scanner.py --workers 10   # parallel fetch threads

Output:
    opportunity_report_YYYYMMDD_HHMMSS.html   (never overwritten)
    Summary table printed to terminal
"""

import argparse
import json
import math
import os
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from typing import Optional

# ── Defaults ──────────────────────────────────────────────────────────────────
BASE_URL       = "https://api.binance.us/api/v3"
TOP_N          = 100
MONTHS_BACK    = 6
INTERVAL       = "1h"
MIN_SWING_PCT  = 0.50   # % move to count as a swing
TRADE_SIZE_USD = 40     # position size per trade
LOOKBACK_BARS  = 3      # local-low / local-high window
MAX_WORKERS    = 8      # parallel coin fetches


# ── Binance.US helpers ────────────────────────────────────────────────────────

def fetch_json(url: str) -> object:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


def get_top_usd_symbols(n: int) -> list[dict]:
    """Return top-N USD-quoted symbols ranked by 24h quote volume."""
    print(f"[1/4] Fetching 24h ticker data from Binance.US …")
    tickers = fetch_json(f"{BASE_URL}/ticker/24hr")
    usd = [
        t for t in tickers
        if t["symbol"].endswith("USD")
        and not t["symbol"].endswith("BUSD")   # skip BUSD pairs
        and float(t.get("quoteVolume", 0)) > 0
    ]
    usd.sort(key=lambda t: float(t["quoteVolume"]), reverse=True)
    top = usd[:n]
    print(f"    Found {len(usd)} USD pairs; taking top {len(top)} by volume.")
    return top


def fetch_klines_range(symbol: str, interval: str, start_ms: int, end_ms: int) -> list:
    """Paginate Binance klines (max 1000 per call) across the full date range."""
    all_candles = []
    cursor = start_ms
    limit = 1000
    while cursor < end_ms:
        url = (f"{BASE_URL}/klines?symbol={symbol}&interval={interval}"
               f"&startTime={cursor}&endTime={end_ms}&limit={limit}")
        try:
            raw = fetch_json(url)
        except Exception as e:
            print(f"    [WARN] {symbol}: fetch error — {e}")
            break
        if not raw:
            break
        for c in raw:
            all_candles.append({
                "ts":     int(c[0]),
                "dt":     datetime.fromtimestamp(int(c[0]) / 1000, tz=timezone.utc),
                "open":   float(c[1]),
                "high":   float(c[2]),
                "low":    float(c[3]),
                "close":  float(c[4]),
                "volume": float(c[5]),
            })
        cursor = int(raw[-1][0]) + 1   # advance past last candle
        if len(raw) < limit:
            break
        time.sleep(0.05)               # gentle rate limit
    return all_candles


def dt_to_ms(dt_str: str) -> int:
    dt = datetime.strptime(dt_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


# ── Swing detection ───────────────────────────────────────────────────────────

def find_local_lows(candles: list, lookback: int = 3) -> list:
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


def find_swings(candles: list, min_pct: float, lookback: int = 3) -> list:
    """Find every low→next-high pair where the gain ≥ min_pct."""
    lows  = find_local_lows(candles, lookback)
    highs = find_local_highs(candles, lookback)
    swings = []
    for li in lows:
        buy_price = candles[li]["low"]
        buy_dt    = candles[li]["dt"]
        # find the first local high AFTER this low
        next_highs = [h for h in highs if h > li]
        if not next_highs:
            continue
        hi = next_highs[0]
        sell_price = candles[hi]["high"]
        sell_dt    = candles[hi]["dt"]
        gain_pct   = (sell_price - buy_price) / buy_price * 100
        if gain_pct < min_pct:
            continue
        hold_h = (sell_dt - buy_dt).total_seconds() / 3600
        profit = TRADE_SIZE_USD * gain_pct / 100
        swings.append({
            "buy_dt":    buy_dt,
            "sell_dt":   sell_dt,
            "buy_price": buy_price,
            "sell_price": sell_price,
            "gain_pct":  gain_pct,
            "profit":    profit,
            "hold_h":    hold_h,
        })
    return swings


# ── Per-coin analysis ─────────────────────────────────────────────────────────

def analyze_coin(symbol: str, interval: str, start_ms: int, end_ms: int,
                 min_pct: float) -> Optional[dict]:
    candles = fetch_klines_range(symbol, interval, start_ms, end_ms)
    if len(candles) < 10:
        return None
    swings = find_swings(candles, min_pct, LOOKBACK_BARS)
    if not swings:
        return None

    prices = [c["close"] for c in candles]
    price_min = min(c["low"]  for c in candles)
    price_max = max(c["high"] for c in candles)
    total_range_pct = (price_max - price_min) / price_min * 100 if price_min else 0
    total_profit = sum(s["profit"] for s in swings)
    avg_gain     = sum(s["gain_pct"] for s in swings) / len(swings)
    avg_hold     = sum(s["hold_h"]   for s in swings) / len(swings)
    best_swing   = max(swings, key=lambda s: s["gain_pct"])
    # how many 5%+ and 10%+ moves?
    big5  = sum(1 for s in swings if s["gain_pct"] >= 5.0)
    big10 = sum(1 for s in swings if s["gain_pct"] >= 10.0)

    return {
        "symbol":          symbol,
        "n_candles":       len(candles),
        "n_swings":        len(swings),
        "total_profit":    total_profit,
        "avg_gain_pct":    avg_gain,
        "avg_hold_h":      avg_hold,
        "best_gain_pct":   best_swing["gain_pct"],
        "best_profit":     best_swing["profit"],
        "best_buy_dt":     best_swing["buy_dt"],
        "best_sell_dt":    best_swing["sell_dt"],
        "big5_moves":      big5,
        "big10_moves":     big10,
        "price_min":       price_min,
        "price_max":       price_max,
        "total_range_pct": total_range_pct,
        "swings":          swings,
    }


# ── Score / ranking ───────────────────────────────────────────────────────────

def score_coin(r: dict) -> float:
    """
    Composite score:
      60% total profit available
      20% best single move (10%+ is gold)
      20% frequency (swings per month)
    """
    months = max(1, r["n_candles"] / (30 * 24))   # approx, works for 1h
    freq_score = r["n_swings"] / months
    return (0.6 * r["total_profit"]
          + 0.2 * r["best_gain_pct"] * TRADE_SIZE_USD / 100
          + 0.2 * freq_score)


def classify_coin(r: dict) -> str:
    """Suggest a trading mode based on the data."""
    if r["best_gain_pct"] >= 8 or r["big10_moves"] >= 1:
        return "SWING"      # hold 8-24h, target 5-15%
    if r["avg_hold_h"] <= 4 and r["n_swings"] >= 20:
        return "SCALP"      # in/out quickly, many small wins
    if r["avg_gain_pct"] >= 2:
        return "MEDIUM"     # moderate hold, 2-5% targets
    return "WEAK"           # low opportunity, deprioritise


# ── HTML report ───────────────────────────────────────────────────────────────

def fmt_price(p: float) -> str:
    if p >= 100:   return f"${p:,.2f}"
    if p >= 1:     return f"${p:.4f}"
    return f"${p:.6f}"


def color_class(gain: float) -> str:
    if gain >= 5:  return "good"
    if gain >= 2:  return "warn"
    return "ok"


def mode_badge(mode: str) -> str:
    colors = {"SWING": "#22c55e", "SCALP": "#60a5fa", "MEDIUM": "#f59e0b", "WEAK": "#ef4444"}
    c = colors.get(mode, "#94a3b8")
    return f'<span style="color:{c};font-weight:700">{mode}</span>'


def build_html(results: list[dict], params: dict) -> str:
    ts_str    = params["generated"]
    start_str = params["start"]
    end_str   = params["end"]
    interval  = params["interval"]
    total_avail = sum(r["total_profit"] for r in results)
    n_swing = sum(1 for r in results if r["mode"] == "SWING")
    n_scalp = sum(1 for r in results if r["mode"] == "SCALP")
    n_weak  = sum(1 for r in results if r["mode"] == "WEAK")

    rows = ""
    for i, r in enumerate(results, 1):
        rows += f"""
        <tr>
          <td style="color:#64748b">{i}</td>
          <td class="sym">{r["symbol"]}</td>
          <td>{mode_badge(r["mode"])}</td>
          <td class="{color_class(r['total_profit'] / max(1, TRADE_SIZE_USD) * 100)}">${r['total_profit']:.2f}</td>
          <td>{r['n_swings']}</td>
          <td class="{color_class(r['avg_gain_pct'])}">{r['avg_gain_pct']:.2f}%</td>
          <td class="{color_class(r['best_gain_pct'])}">{r['best_gain_pct']:.2f}%</td>
          <td>{r['avg_hold_h']:.1f}h</td>
          <td style="color:#f59e0b">{r['big5_moves']}</td>
          <td style="color:#ef4444">{r['big10_moves']}</td>
          <td style="color:#94a3b8">{r['total_range_pct']:.1f}%</td>
          <td style="color:#64748b">{fmt_price(r['price_min'])} – {fmt_price(r['price_max'])}</td>
        </tr>"""

    # Top 10 best single swings across all coins
    all_swings = []
    for r in results:
        for s in r["swings"]:
            all_swings.append({"symbol": r["symbol"], **s})
    all_swings.sort(key=lambda s: s["gain_pct"], reverse=True)
    best_rows = ""
    for s in all_swings[:30]:
        hold_str = f"{int(s['hold_h'])}h {int((s['hold_h'] % 1)*60)}m"
        best_rows += f"""
        <tr>
          <td class="sym">{s['symbol']}</td>
          <td>{s['buy_dt'].strftime('%b%d %H:%M')}</td>
          <td>{s['sell_dt'].strftime('%b%d %H:%M')}</td>
          <td>{fmt_price(s['buy_price'])}</td>
          <td>{fmt_price(s['sell_price'])}</td>
          <td class="good">{s['gain_pct']:.2f}%</td>
          <td class="good">${s['profit']:.3f}</td>
          <td>{hold_str}</td>
        </tr>"""

    swing_coins = [r["symbol"] for r in results if r["mode"] == "SWING"]
    scalp_coins = [r["symbol"] for r in results if r["mode"] == "SCALP"]
    weak_coins  = [r["symbol"] for r in results if r["mode"] == "WEAK"]

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>Top-{len(results)} Opportunity Scanner — {start_str} to {end_str}</title>
<style>
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
       background: #0f1117; color: #e2e8f0; padding: 24px; }}
h1 {{ font-size: 22px; font-weight: 700; margin-bottom: 4px; }}
.sub {{ color: #64748b; font-size: 13px; margin-bottom: 28px; }}
h2 {{ font-size: 13px; font-weight: 600; color: #94a3b8; text-transform: uppercase;
      letter-spacing: 0.05em; margin-bottom: 12px; margin-top: 28px; }}
.grid {{ display: grid; grid-template-columns: repeat(5, 1fr); gap: 14px; margin-bottom: 28px; }}
.card {{ background: #1e2433; border-radius: 10px; padding: 16px 20px; border: 1px solid #2d3448; }}
.card .label {{ font-size: 11px; color: #64748b; text-transform: uppercase; letter-spacing: 0.05em; margin-bottom: 5px; }}
.card .val {{ font-size: 26px; font-weight: 700; }}
.green {{ color: #22c55e; }} .orange {{ color: #f59e0b; }}
.red {{ color: #ef4444; }} .blue {{ color: #60a5fa; }}
table {{ width: 100%; border-collapse: collapse; background: #1e2433;
         border-radius: 10px; overflow: hidden; border: 1px solid #2d3448; margin-bottom: 28px; }}
th {{ padding: 10px 14px; text-align: left; font-size: 11px; color: #64748b;
      text-transform: uppercase; letter-spacing: 0.05em; border-bottom: 1px solid #2d3448; }}
td {{ padding: 9px 14px; font-size: 12px; border-bottom: 1px solid #1a1f2e;
      font-family: 'SF Mono', 'Fira Code', monospace; }}
tr:last-child td {{ border-bottom: none; }}
tr:hover td {{ background: #252d3f; }}
.sym {{ font-weight: 700; color: #60a5fa; }}
.good {{ color: #22c55e; }} .warn {{ color: #f59e0b; }} .ok {{ color: #94a3b8; }}
.note-box {{ background: #1e2433; border-left: 3px solid #f59e0b; border-radius: 8px;
             padding: 16px 20px; margin-bottom: 20px; font-size: 13px; color: #cbd5e1; line-height: 1.7; }}
.note-box b {{ color: #f59e0b; }}
.tag-list {{ display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 20px; }}
.tag {{ padding: 4px 12px; border-radius: 20px; font-size: 12px; font-family: monospace; }}
.tag-swing {{ background: #14532d; color: #22c55e; }}
.tag-scalp  {{ background: #1e3a5f; color: #60a5fa; }}
.tag-weak   {{ background: #2d1515; color: #ef4444; }}
</style>
</head>
<body>
<h1>Top-{len(results)} Opportunity Scanner</h1>
<p class="sub">Period: {start_str} → {end_str} &nbsp;·&nbsp; Interval: {interval}
   &nbsp;·&nbsp; Min swing: {params['min_swing']}% &nbsp;·&nbsp; Position: ${TRADE_SIZE_USD}
   &nbsp;·&nbsp; Generated: {ts_str}</p>

<div class="grid">
  <div class="card"><div class="label">Total Available Profit</div>
    <div class="val orange">${total_avail:,.2f}</div></div>
  <div class="card"><div class="label">Coins Analysed</div>
    <div class="val blue">{len(results)}</div></div>
  <div class="card"><div class="label">Swing Mode Coins</div>
    <div class="val green">{n_swing}</div></div>
  <div class="card"><div class="label">Scalp Mode Coins</div>
    <div class="val" style="color:#60a5fa">{n_scalp}</div></div>
  <div class="card"><div class="label">Weak / Skip</div>
    <div class="val red">{n_weak}</div></div>
</div>

<div class="note-box">
<b>Mode legend:</b>
<b style="color:#22c55e">SWING</b> — best gain ≥8% or ≥1 ten-percent move; hold 8-24h, target 5-15%.
<b style="color:#60a5fa">SCALP</b> — avg hold ≤4h and ≥20 swings; quick in/out, many small wins.
<b style="color:#f59e0b">MEDIUM</b> — avg gain ≥2%; moderate hold 2-8h.
<b style="color:#ef4444">WEAK</b> — low opportunity; deprioritise or skip.
Profit figures assume one ${{TRADE_SIZE_USD}} trade per swing — theoretical maximum for a perfect trader.
</div>

<h2>Recommended Coin Groups</h2>
<p style="font-size:13px;color:#94a3b8;margin-bottom:10px"><b style="color:#22c55e">SWING</b> (hold 8-24h, min-profit 3-5%)</p>
<div class="tag-list">{"".join(f'<span class="tag tag-swing">{s}</span>' for s in swing_coins) or "<i>none</i>"}</div>
<p style="font-size:13px;color:#94a3b8;margin-bottom:10px"><b style="color:#60a5fa">SCALP</b> (hold 1-4h, min-profit 0.8-1.5%)</p>
<div class="tag-list">{"".join(f'<span class="tag tag-scalp">{s}</span>' for s in scalp_coins) or "<i>none</i>"}</div>
<p style="font-size:13px;color:#94a3b8;margin-bottom:10px"><b style="color:#ef4444">WEAK / SKIP</b></p>
<div class="tag-list">{"".join(f'<span class="tag tag-weak">{s}</span>' for s in weak_coins) or "<i>none</i>"}</div>

<h2>Full Rankings (sorted by score)</h2>
<table>
<thead><tr>
  <th>#</th><th>Symbol</th><th>Mode</th><th>Total Avail</th>
  <th>Swings</th><th>Avg Gain</th><th>Best Move</th>
  <th>Avg Hold</th><th>5%+ Moves</th><th>10%+ Moves</th>
  <th>Price Range</th><th>Price (min→max)</th>
</tr></thead>
<tbody>{rows}</tbody>
</table>

<h2>Top 30 Individual Swing Opportunities</h2>
<table>
<thead><tr>
  <th>Token</th><th>Buy Time</th><th>Sell Time</th>
  <th>Buy Price</th><th>Sell Price</th><th>Gain %</th><th>Profit</th><th>Hold</th>
</tr></thead>
<tbody>{best_rows}</tbody>
</table>

</body>
</html>"""
    return html


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    global TRADE_SIZE_USD, MIN_SWING_PCT, TOP_N, INTERVAL, MAX_WORKERS

    parser = argparse.ArgumentParser(description="Top-N Binance.US Opportunity Scanner")
    parser.add_argument("--top",       type=int,   default=TOP_N,
                        help=f"Number of coins to scan (default {TOP_N})")
    parser.add_argument("--months",    type=int,   default=MONTHS_BACK,
                        help=f"Months back to scan (default {MONTHS_BACK})")
    parser.add_argument("--start",     type=str,   default=None,
                        help="Override start date YYYY-MM-DD")
    parser.add_argument("--end",       type=str,   default=None,
                        help="Override end date YYYY-MM-DD (default: today)")
    parser.add_argument("--interval",  type=str,   default=INTERVAL,
                        choices=["1m","5m","15m","30m","1h","4h","1d"],
                        help=f"Candle interval (default {INTERVAL})")
    parser.add_argument("--min-swing", type=float, default=MIN_SWING_PCT,
                        help=f"Min %% swing to count (default {MIN_SWING_PCT})")
    parser.add_argument("--capital",   type=float, default=TRADE_SIZE_USD,
                        help=f"Position size USD (default {TRADE_SIZE_USD})")
    parser.add_argument("--workers",   type=int,   default=MAX_WORKERS,
                        help=f"Parallel fetch threads (default {MAX_WORKERS})")
    parser.add_argument("--out-dir",   type=str,   default=".",
                        help="Directory for output HTML (default: current dir)")
    args = parser.parse_args()

    TRADE_SIZE_USD = args.capital
    MIN_SWING_PCT  = args.min_swing
    TOP_N          = args.top
    INTERVAL       = args.interval
    MAX_WORKERS    = args.workers

    now    = datetime.now(tz=timezone.utc)
    end_dt = datetime.strptime(args.end, "%Y-%m-%d").replace(tzinfo=timezone.utc) if args.end \
             else now
    start_dt = datetime.strptime(args.start, "%Y-%m-%d").replace(tzinfo=timezone.utc) if args.start \
               else end_dt - timedelta(days=30 * args.months)

    start_ms = int(start_dt.timestamp() * 1000)
    end_ms   = int(end_dt.timestamp()   * 1000)

    start_str = start_dt.strftime("%Y-%m-%d")
    end_str   = end_dt.strftime("%Y-%m-%d")
    ts_str    = now.strftime("%Y-%m-%d %H:%M UTC")

    print(f"\n{'='*60}")
    print(f"  Top-{args.top} Binance.US Opportunity Scanner")
    print(f"  Period  : {start_str} → {end_str}")
    print(f"  Interval: {args.interval}   Min swing: {args.min_swing}%")
    print(f"  Capital : ${TRADE_SIZE_USD} per trade   Workers: {args.workers}")
    print(f"{'='*60}\n")

    # Step 1: get top coins by volume
    try:
        top_tickers = get_top_usd_symbols(args.top)
    except Exception as e:
        print(f"ERROR fetching ticker list: {e}")
        sys.exit(1)

    symbols = [t["symbol"] for t in top_tickers]

    # Step 2: fetch + analyze in parallel
    print(f"[2/4] Fetching {len(symbols)} coins with {args.workers} workers …")
    results = []
    failed  = []

    def _analyze(sym):
        try:
            r = analyze_coin(sym, args.interval, start_ms, end_ms, args.min_swing)
            return sym, r
        except Exception as e:
            return sym, None

    done = 0
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futures = {ex.submit(_analyze, sym): sym for sym in symbols}
        for fut in as_completed(futures):
            sym, r = fut.result()
            done += 1
            if r:
                results.append(r)
                print(f"  [{done:3d}/{len(symbols)}] {sym:12s}  {r['n_swings']:3d} swings  "
                      f"${r['total_profit']:6.2f} avail  best {r['best_gain_pct']:.1f}%")
            else:
                failed.append(sym)
                print(f"  [{done:3d}/{len(symbols)}] {sym:12s}  — no data / no swings")

    if not results:
        print("No results — check your internet connection or date range.")
        sys.exit(1)

    # Step 3: score, classify, sort
    print(f"\n[3/4] Scoring and ranking {len(results)} coins …")
    for r in results:
        r["score"] = score_coin(r)
        r["mode"]  = classify_coin(r)
    results.sort(key=lambda r: r["score"], reverse=True)

    # Step 4: print summary
    print(f"\n{'─'*80}")
    print(f"{'#':>3}  {'Symbol':<14} {'Mode':<8} {'Avail':>8}  {'Swings':>6}  "
          f"{'AvgGain':>8}  {'BestMove':>9}  {'10%+':>5}")
    print(f"{'─'*80}")
    for i, r in enumerate(results[:50], 1):
        print(f"{i:>3}  {r['symbol']:<14} {r['mode']:<8} "
              f"${r['total_profit']:>7.2f}  {r['n_swings']:>6}  "
              f"{r['avg_gain_pct']:>7.2f}%  {r['best_gain_pct']:>8.2f}%  "
              f"{r['big10_moves']:>5}")

    print(f"{'─'*80}")
    print(f"\nTotal available profit across top {len(results)} coins: "
          f"${sum(r['total_profit'] for r in results):,.2f}")

    if failed:
        print(f"Skipped {len(failed)} coins (no data): {', '.join(failed[:10])}"
              + (" …" if len(failed) > 10 else ""))

    # Step 5: write HTML
    print(f"\n[4/4] Writing HTML report …")
    ts_file = now.strftime("%Y%m%d_%H%M%S")
    fname   = f"opportunity_report_{ts_file}.html"
    outpath = os.path.join(args.out_dir, fname)

    params = {
        "generated": ts_str,
        "start":     start_str,
        "end":       end_str,
        "interval":  args.interval,
        "min_swing": args.min_swing,
    }
    html = build_html(results, params)
    with open(outpath, "w", encoding="utf-8") as f:
        f.write(html)

    print(f"\n✅  Report saved → {outpath}")
    print(f"    Open in browser: file://{os.path.abspath(outpath)}\n")


if __name__ == "__main__":
    main()
