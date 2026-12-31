#!/usr/bin/env python3
"""
price_opportunities.py  —  SimpleBot price opportunity scanner
Pulls last 5 hours of 1-minute candles from Binance.US (public, no auth needed).
Identifies every dip >1.5% from a rolling 20-bar peak and marks it as a buy window.
Outputs: console table + opportunity_report.html

Usage:
    python price_opportunities.py              # all bot tokens
    python price_opportunities.py SOL XRP ETH  # specific tokens
"""

import sys
import json
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone

# ── Config ──────────────────────────────────────────────────────────────────
BASE_URL   = "https://api.binance.us"
INTERVAL   = "1m"
LIMIT      = 300          # 300 × 1m = 5 hours
DIP_PCT    = 1.5          # % drop from rolling peak to flag as opportunity
PEAK_BARS  = 20           # rolling window to find local peak

# All bot tokens → Binance.US pair
ALL_TOKENS = {
    "XRP":    "XRPUSD",
    "SOL":    "SOLUSD",
    "ETH":    "ETHUSD",
    "XLM":    "XLMUSD",
    "ADA":    "ADAUSD",
    "DOGE":   "DOGEUSD",
    "ATOM":   "ATOMUSD",
    "NEAR":   "NEARUSD",
    "DOT":    "DOTUSD",
    "ALGO":   "ALGOUSD",
    "FET":    "FETUSD",
    "HBAR":   "HBARUSD",
    "UNI":    "UNIUSD",
    "ICP":    "ICPUSD",
    "LTC":    "LTCUSD",
    "THETA":  "THETAUSD",
    "RENDER": "RENDERUSD",
}

# ── Fetch ────────────────────────────────────────────────────────────────────

def fetch_klines(pair):
    url = f"{BASE_URL}/api/v3/klines?symbol={pair}&interval={INTERVAL}&limit={LIMIT}"
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            data = json.loads(r.read())
        # [open_time, open, high, low, close, volume, ...]
        return [(int(k[0]), float(k[4])) for k in data]   # (timestamp_ms, close)
    except Exception as e:
        print(f"  ⚠  {pair}: fetch failed — {e}")
        return []

# ── Analysis ─────────────────────────────────────────────────────────────────

def find_opportunities(klines, dip_pct=DIP_PCT, peak_bars=PEAK_BARS):
    """
    For each bar, compute rolling peak over last peak_bars bars.
    If (peak - close) / peak > dip_pct/100 → flag as BUY opportunity.
    Returns list of dicts.
    """
    opps = []
    prices = [c for _, c in klines]
    for i, (ts, close) in enumerate(klines):
        window = prices[max(0, i - peak_bars): i + 1]
        peak   = max(window)
        drop   = (peak - close) / peak * 100 if peak > 0 else 0
        opps.append({
            "ts":    ts,
            "dt":    datetime.fromtimestamp(ts / 1000, tz=timezone.utc).strftime("%H:%M"),
            "close": close,
            "peak":  peak,
            "drop":  round(drop, 2),
            "buy":   drop >= dip_pct,
        })
    return opps

# ── Console table ─────────────────────────────────────────────────────────────

def print_summary(sym, opps):
    buys = [o for o in opps if o["buy"]]
    if not buys:
        print(f"  {sym:8s}  no dips > {DIP_PCT}%")
        return
    best = max(buys, key=lambda o: o["drop"])
    print(f"  {sym:8s}  {len(buys):3d} opp(s)  "
          f"best dip={best['drop']:.1f}% at {best['dt']}  "
          f"price=${best['close']:.4f}  (peak=${best['peak']:.4f})")

# ── HTML report ───────────────────────────────────────────────────────────────

HTML_STYLE = """
<style>
* { box-sizing: border-box; margin: 0; padding: 0; }
body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
       background: #0f1117; color: #e2e8f0; padding: 20px; }
h1 { font-size: 1.3rem; color: #f7fafc; margin-bottom: 4px; }
.sub { color: #718096; font-size: 0.82rem; margin-bottom: 20px; }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(340px, 1fr)); gap: 14px; }
.card { background: #1a1f2e; border-radius: 10px; padding: 14px;
        border: 1px solid #2d3748; }
.card h2 { font-size: 0.82rem; color: #a0aec0; margin-bottom: 10px;
           display: flex; justify-content: space-between; }
.badge { font-size: 0.7rem; font-weight: 700; padding: 2px 7px;
         border-radius: 4px; }
.badge-green  { background: #1a4731; color: #68d391; }
.badge-red    { background: #2d1515; color: #fc8181; }
.badge-yellow { background: #2d2014; color: #f6ad55; }
.opp-list { list-style: none; max-height: 220px; overflow-y: auto; }
.opp-list li { display: flex; justify-content: space-between; align-items: center;
               padding: 4px 0; border-bottom: 1px solid #1e2535;
               font-size: 0.78rem; }
.opp-list li:last-child { border: none; }
.time  { color: #718096; min-width: 38px; }
.price { color: #e2e8f0; min-width: 80px; }
.drop  { font-weight: 600; min-width: 50px; text-align: right; }
.drop.hot  { color: #fc8181; }
.drop.warm { color: #f6ad55; }
.drop.mild { color: #68d391; }
.sparkline { margin: 6px 0 10px; }
svg.spark line { stroke: #2d3748; stroke-width: 0.5; }
.no-opp { color: #4a5568; font-size: 0.8rem; padding: 8px 0; }
.summary { background: #1a1f2e; border-radius: 10px; padding: 14px;
           border: 1px solid #2d3748; margin-bottom: 16px; }
.summary h2 { font-size: 0.82rem; color: #a0aec0; margin-bottom: 10px; }
table { width: 100%; border-collapse: collapse; font-size: 0.8rem; }
th { text-align: left; padding: 6px 8px; color: #718096; border-bottom: 1px solid #2d3748; }
td { padding: 5px 8px; border-bottom: 1px solid #1e2535; }
tr:hover { background: #1e2535; }
.rank { color: #718096; }
</style>
"""

def sparkline_svg(opps, width=300, height=50):
    prices = [o["close"] for o in opps]
    lo, hi = min(prices), max(prices)
    rng = hi - lo or 1
    pts = []
    for i, p in enumerate(prices):
        x = i / max(len(prices) - 1, 1) * width
        y = height - (p - lo) / rng * height
        pts.append(f"{x:.1f},{y:.1f}")
    polyline = " ".join(pts)

    # Mark buy opportunities in red
    circles = []
    for i, o in enumerate(opps):
        if o["buy"]:
            x = i / max(len(opps) - 1, 1) * width
            y = height - (o["close"] - lo) / rng * height
            circles.append(
                f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2.5" '
                f'fill="#fc8181" opacity="0.8"/>'
            )

    return (
        f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}">'
        f'<polyline points="{polyline}" fill="none" stroke="#4a90d9" stroke-width="1.2"/>'
        + "".join(circles)
        + "</svg>"
    )

def drop_class(drop):
    if drop >= 4: return "hot"
    if drop >= 2.5: return "warm"
    return "mild"

def build_html(results, generated_at):
    # Summary table
    summary_rows = []
    for sym, opps in sorted(results.items(), key=lambda x: -len([o for o in x[1] if o["buy"]])):
        buys = [o for o in opps if o["buy"]]
        if not buys:
            continue
        best  = max(buys, key=lambda o: o["drop"])
        first = buys[0]
        cur   = opps[-1]["close"] if opps else 0
        # potential gain: from best dip bottom to current
        gain  = (cur - best["close"]) / best["close"] * 100 if best["close"] > 0 else 0
        summary_rows.append((sym, len(buys), best["drop"], best["dt"],
                              best["close"], cur, gain))

    summary_html = "<table><thead><tr>" \
        "<th>Token</th><th>Dip Windows</th><th>Best Dip %</th>" \
        "<th>Best Time</th><th>Dip Price</th><th>Now</th><th>Missed Gain</th>" \
        "</tr></thead><tbody>"
    for sym, cnt, best_drop, best_dt, best_price, cur, gain in summary_rows:
        gain_col = f'<span style="color:{"#68d391" if gain > 0 else "#fc8181"}">' \
                   f'{gain:+.2f}%</span>'
        summary_html += (
            f"<tr><td><strong>{sym}</strong></td>"
            f"<td>{cnt}</td>"
            f"<td>{best_drop:.1f}%</td>"
            f"<td>{best_dt}</td>"
            f"<td>${best_price:.4f}</td>"
            f"<td>${cur:.4f}</td>"
            f"<td>{gain_col}</td></tr>"
        )
    summary_html += "</tbody></table>"

    # Per-token cards
    cards = []
    for sym, opps in sorted(results.items()):
        buys   = [o for o in opps if o["buy"]]
        n_buys = len(buys)
        cur    = opps[-1]["close"] if opps else 0
        badge  = (f'<span class="badge badge-red">{n_buys} opp</span>'
                  if n_buys else '<span class="badge badge-yellow">no dips</span>')

        spark = sparkline_svg(opps)
        if buys:
            rows = "".join(
                f'<li>'
                f'<span class="time">{o["dt"]}</span>'
                f'<span class="price">${o["close"]:.4f}</span>'
                f'<span class="drop {drop_class(o["drop"])}">-{o["drop"]:.1f}%</span>'
                f'</li>'
                for o in buys
            )
            opp_html = f'<ul class="opp-list">{rows}</ul>'
        else:
            opp_html = '<p class="no-opp">No dips &gt; 1.5% in this window</p>'

        cards.append(
            f'<div class="card">'
            f'<h2><span>{sym} &nbsp;<span style="color:#718096;font-weight:400">'
            f'${cur:.4f}</span></span>{badge}</h2>'
            f'<div class="sparkline">{spark}</div>'
            f'{opp_html}'
            f'</div>'
        )

    return f"""<!DOCTYPE html>
<html>
<head><meta charset="UTF-8"><title>Price Opportunities — Last 5 Hours</title>
{HTML_STYLE}
</head>
<body>
<h1>📉 Buy Opportunity Scanner — Last 5 Hours</h1>
<p class="sub">Binance.US · 1-min candles · Dip threshold: {DIP_PCT}% from 20-bar rolling peak
   · Generated {generated_at} UTC · Red dots = buy windows</p>

<div class="summary">
  <h2>Summary — Best Opportunities (sorted by most dip windows)</h2>
  {summary_html}
</div>

<div class="grid">
{"".join(cards)}
</div>
</body></html>"""

# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    tokens = ALL_TOKENS
    if len(sys.argv) > 1:
        chosen = [a.upper() for a in sys.argv[1:]]
        tokens = {k: v for k, v in ALL_TOKENS.items() if k in chosen}
        if not tokens:
            print(f"Unknown tokens: {sys.argv[1:]}. Valid: {list(ALL_TOKENS.keys())}")
            sys.exit(1)

    print(f"\n📡 Fetching {LIMIT} × {INTERVAL} candles for {len(tokens)} tokens from Binance.US...")
    print(f"   (5 hours · 1-min resolution · dip threshold >{DIP_PCT}%)\n")

    results = {}
    for sym, pair in tokens.items():
        klines = fetch_klines(pair)
        if not klines:
            continue
        opps = find_opportunities(klines)
        results[sym] = opps
        print_summary(sym, opps)
        time.sleep(0.08)   # gentle rate limiting

    if not results:
        print("\nNo data fetched. Check network/API access.")
        sys.exit(1)

    # Write HTML
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
    html = build_html(results, generated_at)
    out  = "opportunity_report.html"
    with open(out, "w") as f:
        f.write(html)

    total_opps = sum(len([o for o in v if o["buy"]]) for v in results.values())
    print(f"\n✅ Done — {total_opps} buy windows found across {len(results)} tokens")
    print(f"   Report saved to: {out}")
    print(f"   Open it in your browser to see sparklines and timing\n")


if __name__ == "__main__":
    main()
