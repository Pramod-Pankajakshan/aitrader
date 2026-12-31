#!/usr/bin/env python3
"""
ml_daily_report.py  —  Daily ML database summary report
Reads ml_decisions.db and writes ml_daily_report.html

Usage:
    python3 ml_daily_report.py              # today's report
    python3 ml_daily_report.py 2026-09-11   # specific date
    python3 ml_daily_report.py --all        # all dates (last 30 days)

Output: ml_daily_report.html  (open in any browser)
"""

import sys, os, sqlite3, json, argparse
from datetime import datetime, date, timedelta
from collections import defaultdict

# ── Resolve DB path ────────────────────────────────────────────────────────────
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH     = os.path.join(_SCRIPT_DIR, "datastore", "BINANCE.US", "training", "ml_decisions.db")


def _q(conn, sql, params=()):
    cur = conn.cursor()
    cur.execute(sql, params)
    cols = [d[0] for d in cur.description] if cur.description else []
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def gather(conn, day: str):
    """Pull all stats for a given date string YYYY-MM-DD."""
    nxt = (datetime.strptime(day, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")

    def day_q(table, extra=""):
        return f"WHERE ts >= '{day}' AND ts < '{nxt}' {extra}"

    # ── KPIs ────────────────────────────────────────────────────────────────────
    buys  = _q(conn, f"SELECT COUNT(*) n FROM buy_decisions  {day_q('buy_decisions')}")
    skips = _q(conn, f"SELECT COUNT(*) n FROM skip_decisions {day_q('skip_decisions')}")
    sells = _q(conn, f"SELECT COUNT(*) n FROM sell_decisions {day_q('sell_decisions')}")

    n_buy  = buys[0]["n"]
    n_skip = skips[0]["n"]
    n_sell = sells[0]["n"]
    total  = n_buy + n_skip
    buy_rate = round(n_buy / total * 100, 1) if total else 0

    # ── Per-symbol breakdown ────────────────────────────────────────────────────
    sym_buy = _q(conn, f"""
        SELECT symbol,
               COUNT(*) n_buys,
               ROUND(AVG(sig_score),1) avg_sig,
               ROUND(AVG(rsi),1)       avg_rsi,
               ROUND(AVG(ml_accuracy)*100,1) avg_acc_pct,
               ROUND(AVG(price),4)     avg_price
        FROM buy_decisions
        WHERE ts >= '{day}' AND ts < '{nxt}'
        GROUP BY symbol ORDER BY n_buys DESC
    """)
    sym_skip = _q(conn, f"""
        SELECT symbol, COUNT(*) n_skips,
               ROUND(AVG(sig_score),1) avg_sig
        FROM skip_decisions
        WHERE ts >= '{day}' AND ts < '{nxt}'
        GROUP BY symbol ORDER BY n_skips DESC
    """)
    sym_sell = _q(conn, f"""
        SELECT symbol, COUNT(*) n_sells,
               ROUND(SUM(net_usd),2) total_pnl,
               ROUND(AVG(net_usd),2) avg_pnl,
               ROUND(AVG(hold_hours),1) avg_hold_h
        FROM sell_decisions
        WHERE ts >= '{day}' AND ts < '{nxt}'
        GROUP BY symbol ORDER BY total_pnl DESC
    """)

    # ── ML vote distribution (buys) ────────────────────────────────────────────
    votes = _q(conn, f"""
        SELECT ml_vote, COUNT(*) n
        FROM buy_decisions
        WHERE ts >= '{day}' AND ts < '{nxt}' AND ml_vote IS NOT NULL
        GROUP BY ml_vote
    """)

    # ── Skip reasons ────────────────────────────────────────────────────────────
    skip_reasons = _q(conn, f"""
        SELECT reason, COUNT(*) n
        FROM skip_decisions
        WHERE ts >= '{day}' AND ts < '{nxt}'
        GROUP BY reason ORDER BY n DESC LIMIT 12
    """)

    # ── Buy quality outcomes ────────────────────────────────────────────────────
    quality = _q(conn, f"""
        SELECT buy_quality, COUNT(*) n
        FROM buy_decisions
        WHERE ts >= '{day}' AND ts < '{nxt}' AND buy_quality IS NOT NULL
        GROUP BY buy_quality
    """)

    # ── Hourly activity ─────────────────────────────────────────────────────────
    hourly_buy = _q(conn, f"""
        SELECT CAST(SUBSTR(ts,12,2) AS INTEGER) h, COUNT(*) n
        FROM buy_decisions WHERE ts >= '{day}' AND ts < '{nxt}'
        GROUP BY h ORDER BY h
    """)
    hourly_skip = _q(conn, f"""
        SELECT CAST(SUBSTR(ts,12,2) AS INTEGER) h, COUNT(*) n
        FROM skip_decisions WHERE ts >= '{day}' AND ts < '{nxt}'
        GROUP BY h ORDER BY h
    """)

    # ── Market context ─────────────────────────────────────────────────────────
    ctx = _q(conn, f"""
        SELECT ROUND(AVG(btc_price),0) avg_btc,
               ROUND(AVG(btc_rsi),1) avg_btc_rsi,
               ROUND(AVG(fg_value),0) avg_fg,
               MIN(fg_label) fg_label
        FROM buy_decisions WHERE ts >= '{day}' AND ts < '{nxt}'
    """)

    # ── Sell P&L summary ─────────────────────────────────────────────────────────
    sell_pnl = _q(conn, f"""
        SELECT ROUND(SUM(net_usd),2) total_pnl,
               SUM(CASE WHEN net_usd > 0 THEN 1 ELSE 0 END) wins,
               SUM(CASE WHEN net_usd <= 0 THEN 1 ELSE 0 END) losses,
               ROUND(AVG(hold_hours),1) avg_hold_h,
               exit_reason, COUNT(*) n
        FROM sell_decisions WHERE ts >= '{day}' AND ts < '{nxt}'
    """)

    exit_reasons = _q(conn, f"""
        SELECT exit_reason, COUNT(*) n,
               ROUND(SUM(net_usd),2) pnl
        FROM sell_decisions WHERE ts >= '{day}' AND ts < '{nxt}'
        GROUP BY exit_reason ORDER BY n DESC
    """)

    # ── Recent buys (last 10) ──────────────────────────────────────────────────
    recent_buys = _q(conn, f"""
        SELECT ts, symbol, ROUND(price,4) price,
               reason, ROUND(sig_score,1) sig,
               ml_vote, ROUND(ml_accuracy*100,1) acc_pct,
               buy_quality
        FROM buy_decisions WHERE ts >= '{day}' AND ts < '{nxt}'
        ORDER BY ts DESC LIMIT 15
    """)

    return dict(
        day=day, n_buy=n_buy, n_skip=n_skip, n_sell=n_sell,
        buy_rate=buy_rate,
        sym_buy=sym_buy, sym_skip=sym_skip, sym_sell=sym_sell,
        votes=votes, skip_reasons=skip_reasons, quality=quality,
        hourly_buy=hourly_buy, hourly_skip=hourly_skip,
        ctx=ctx[0] if ctx else {}, sell_pnl=sell_pnl[0] if sell_pnl else {},
        exit_reasons=exit_reasons, recent_buys=recent_buys,
    )


# ── HTML template ──────────────────────────────────────────────────────────────
HTML_TMPL = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ML Daily Report — {day}</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;500;600&family=Inter:wght@400;500;600;700&display=swap">
<style>
:root {{
  --bg:      #0D1117;
  --surface: #161B22;
  --border:  #30363D;
  --muted:   #8B949E;
  --text:    #E6EDF3;
  --blue:    #58A6FF;
  --green:   #3FB950;
  --red:     #F85149;
  --yellow:  #D29922;
  --purple:  #BC8CFF;
  --mono:    'JetBrains Mono', monospace;
  --sans:    'Inter', system-ui, sans-serif;
}}
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
body {{
  background: var(--bg); color: var(--text);
  font-family: var(--sans); font-size: 14px; line-height: 1.5;
  padding: 0 0 60px;
}}

/* ── Header ── */
.header {{
  background: var(--surface);
  border-bottom: 1px solid var(--border);
  padding: 20px 24px;
  display: flex; align-items: center; justify-content: space-between;
  flex-wrap: wrap; gap: 12px;
}}
.header h1 {{
  font-size: 18px; font-weight: 700; letter-spacing: -.3px;
  display: flex; align-items: center; gap: 10px;
}}
.header h1 span {{ color: var(--muted); font-weight: 400; font-size: 14px; }}
.date-nav {{ display: flex; gap: 8px; align-items: center; }}
.date-nav a {{
  background: var(--bg); border: 1px solid var(--border);
  color: var(--text); padding: 5px 12px; border-radius: 6px;
  text-decoration: none; font-size: 13px;
}}
.date-nav a:hover {{ border-color: var(--blue); color: var(--blue); }}
.date-nav strong {{ color: var(--blue); font-family: var(--mono); }}

/* ── Layout ── */
.container {{ padding: 24px; max-width: 1400px; margin: 0 auto; }}
.section-title {{
  font-size: 11px; font-weight: 600; letter-spacing: .08em;
  text-transform: uppercase; color: var(--muted);
  margin: 28px 0 12px; padding-bottom: 8px;
  border-bottom: 1px solid var(--border);
}}

/* ── KPI tiles ── */
.kpi-row {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(140px,1fr)); gap: 12px; }}
.kpi {{
  background: var(--surface); border: 1px solid var(--border);
  border-radius: 8px; padding: 16px 18px;
}}
.kpi-label {{ font-size: 11px; color: var(--muted); text-transform: uppercase;
  letter-spacing: .06em; margin-bottom: 6px; }}
.kpi-value {{ font-family: var(--mono); font-size: 28px; font-weight: 600; line-height: 1; }}
.kpi-sub {{ font-size: 11px; color: var(--muted); margin-top: 4px; }}
.kpi.green .kpi-value {{ color: var(--green); }}
.kpi.red   .kpi-value {{ color: var(--red); }}
.kpi.blue  .kpi-value {{ color: var(--blue); }}
.kpi.yellow .kpi-value {{ color: var(--yellow); }}

/* ── Two-col grid ── */
.grid-2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }}
.grid-3 {{ display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 16px; }}
@media (max-width: 900px) {{
  .grid-2, .grid-3 {{ grid-template-columns: 1fr; }}
}}

/* ── Card ── */
.card {{
  background: var(--surface); border: 1px solid var(--border);
  border-radius: 8px; overflow: hidden;
}}
.card-head {{
  padding: 12px 16px; border-bottom: 1px solid var(--border);
  font-size: 12px; font-weight: 600; color: var(--muted);
  text-transform: uppercase; letter-spacing: .06em;
}}

/* ── Table ── */
table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
th {{
  text-align: left; padding: 8px 12px;
  color: var(--muted); font-size: 11px; font-weight: 600;
  text-transform: uppercase; letter-spacing: .05em;
  border-bottom: 1px solid var(--border);
}}
td {{ padding: 8px 12px; border-bottom: 1px solid #21262d; }}
tr:last-child td {{ border-bottom: none; }}
tr:hover td {{ background: rgba(255,255,255,.025); }}
.mono {{ font-family: var(--mono); }}
.sym {{ font-family: var(--mono); font-weight: 600; color: var(--blue); font-size: 12px; }}
.pos {{ color: var(--green); }}
.neg {{ color: var(--red); }}
.dim {{ color: var(--muted); }}

/* ── Bar rows ── */
.bar-row {{ padding: 9px 14px; display: flex; align-items: center; gap: 10px; border-bottom: 1px solid #21262d; }}
.bar-row:last-child {{ border-bottom: none; }}
.bar-label {{ min-width: 140px; font-size: 12px; color: var(--muted);
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
.bar-track {{ flex: 1; background: #21262d; border-radius: 3px; height: 6px; }}
.bar-fill {{ height: 6px; border-radius: 3px; background: var(--blue); }}
.bar-fill.green {{ background: var(--green); }}
.bar-fill.red   {{ background: var(--red); }}
.bar-fill.yellow {{ background: var(--yellow); }}
.bar-n {{ min-width: 36px; text-align: right; font-family: var(--mono); font-size: 12px; font-weight: 500; }}

/* ── Hourly chart ── */
.hourly-chart {{ padding: 14px 14px 10px; }}
.hour-bars {{ display: flex; align-items: flex-end; gap: 3px; height: 60px; }}
.hour-col {{ flex: 1; display: flex; flex-direction: column; align-items: center; gap: 2px; }}
.hour-bar {{ width: 100%; border-radius: 2px 2px 0 0; min-height: 2px; }}
.hour-bar.buy  {{ background: var(--green); }}
.hour-bar.skip {{ background: #30363D; }}
.hour-tick {{ font-family: var(--mono); font-size: 9px; color: var(--muted); }}

/* ── Quality badges ── */
.badge {{
  display: inline-block; padding: 2px 7px; border-radius: 10px;
  font-size: 11px; font-weight: 600; font-family: var(--mono);
}}
.badge.GREAT  {{ background: #1c3a26; color: #3fb950; }}
.badge.GOOD   {{ background: #1f2d1a; color: #7ee787; }}
.badge.NEUTRAL {{ background: #292319; color: #d29922; }}
.badge.BAD    {{ background: #2d1b1b; color: #f85149; }}
.badge.BUY    {{ background: #112233; color: #58a6ff; }}
.badge.SELL   {{ background: #2d1b1b; color: #f85149; }}
.badge.HOLD   {{ background: #221f2d; color: #bc8cff; }}
.badge.none   {{ background: #21262d; color: #8b949e; }}

/* ── Context bar ── */
.ctx-bar {{
  display: flex; gap: 20px; flex-wrap: wrap;
  padding: 12px 16px; background: var(--surface);
  border: 1px solid var(--border); border-radius: 8px;
}}
.ctx-item {{ display: flex; flex-direction: column; gap: 2px; }}
.ctx-k {{ font-size: 10px; color: var(--muted); text-transform: uppercase; letter-spacing: .06em; }}
.ctx-v {{ font-family: var(--mono); font-size: 14px; font-weight: 600; }}
</style>
</head>
<body>

<div class="header">
  <h1>⚙ ML Decisions <span>daily report</span></h1>
  <div class="date-nav">
    <a href="#">◀ prev</a>
    <strong>{day}</strong>
    <a href="#">next ▶</a>
  </div>
</div>

<div class="container">

<!-- ── Market context ── -->
{ctx_bar}

<!-- ── KPIs ── -->
<div class="section-title">Decision volume</div>
<div class="kpi-row">
  {kpi_tiles}
</div>

<!-- ── Per-symbol breakdown ── -->
<div class="section-title">Per-symbol buys</div>
<div class="card">
  <table>
    <thead><tr>
      <th>Symbol</th><th>Buys</th><th>Avg Price</th>
      <th>Avg Sig Score</th><th>Avg RSI</th><th>Avg ML Acc</th>
    </tr></thead>
    <tbody>{sym_buy_rows}</tbody>
  </table>
</div>

<div class="grid-2" style="margin-top:16px">
  <div class="card">
    <div class="card-head">Skips by symbol</div>
    {sym_skip_rows}
  </div>
  <div class="card">
    <div class="card-head">Sells by symbol</div>
    {sym_sell_rows}
  </div>
</div>

<!-- ── Skip reasons + ML votes ── -->
<div class="section-title">Signal breakdown</div>
<div class="grid-2">
  <div class="card">
    <div class="card-head">Top skip reasons</div>
    {skip_reason_bars}
  </div>
  <div class="card">
    <div class="card-head">ML vote distribution (buys)</div>
    {vote_bars}
  </div>
</div>

<!-- ── Buy quality + exit reasons ── -->
<div class="section-title">Outcomes</div>
<div class="grid-2">
  <div class="card">
    <div class="card-head">Buy quality (6h label)</div>
    {quality_bars}
  </div>
  <div class="card">
    <div class="card-head">Sell exit reasons</div>
    {exit_reason_bars}
  </div>
</div>

<!-- ── Hourly activity ── -->
<div class="section-title">Hourly activity</div>
<div class="card">
  <div class="card-head">Buys (green) vs Skips (grey) — UTC hour</div>
  <div class="hourly-chart">
    {hourly_chart}
  </div>
</div>

<!-- ── Recent buys ── -->
<div class="section-title">Recent buys</div>
<div class="card">
  <table>
    <thead><tr>
      <th>Time (UTC)</th><th>Symbol</th><th>Price</th>
      <th>Sig</th><th>ML Vote</th><th>ML Acc</th><th>Reason</th><th>Quality</th>
    </tr></thead>
    <tbody>{recent_buy_rows}</tbody>
  </table>
</div>

</div><!-- /container -->
</body>
</html>"""


def _badge(val, cls=None):
    if val is None or val == "":
        return '<span class="badge none">—</span>'
    c = cls or str(val)
    return f'<span class="badge {c}">{val}</span>'


def _bar_rows(items, label_key, n_key, max_n=None, color="blue"):
    if not items:
        return '<div class="bar-row"><span class="dim" style="padding:8px">No data</span></div>'
    if max_n is None:
        max_n = max(r[n_key] for r in items) or 1
    out = []
    for r in items:
        lbl = str(r[label_key] or "—")[:32]
        n   = r[n_key] or 0
        pct = round(n / max_n * 100)
        out.append(f'''<div class="bar-row">
  <span class="bar-label" title="{lbl}">{lbl}</span>
  <div class="bar-track"><div class="bar-fill {color}" style="width:{pct}%"></div></div>
  <span class="bar-n">{n}</span>
</div>''')
    return "\n".join(out)


def _hourly_chart(hourly_buy, hourly_skip):
    buy_map  = {r["h"]: r["n"] for r in hourly_buy}
    skip_map = {r["h"]: r["n"] for r in hourly_skip}
    max_n    = max(
        (max(buy_map.values()) if buy_map else 0),
        (max(skip_map.values()) if skip_map else 0),
        1
    )
    cols = []
    for h in range(24):
        nb = buy_map.get(h, 0)
        ns = skip_map.get(h, 0)
        bh = max(2, round(nb / max_n * 56))
        sh = max(2, round(ns / max_n * 56)) if ns else 0
        tick = str(h) if h % 4 == 0 else ""
        cols.append(f'''<div class="hour-col">
  <div class="hour-bar buy"  style="height:{bh}px" title="Buy {nb}"></div>
  {"<div class='hour-bar skip' style='height:"+str(sh)+"px' title='Skip "+str(ns)+"'></div>" if sh else ""}
  <span class="hour-tick">{tick}</span>
</div>''')
    return f'<div class="hour-bars">{"".join(cols)}</div>'


def render(data: dict) -> str:
    d   = data
    day = d["day"]

    # Context bar
    ctx = d.get("ctx") or {}
    btc  = f"${ctx.get('avg_btc','—'):,}" if ctx.get("avg_btc") else "—"
    fg   = f"{ctx.get('avg_fg','—')} {ctx.get('fg_label','')}"
    btc_rsi = f"{ctx.get('avg_btc_rsi','—')}"
    ctx_bar = f"""<div class="ctx-bar" style="margin-top:20px">
  <div class="ctx-item"><span class="ctx-k">BTC Price (avg)</span><span class="ctx-v">{btc}</span></div>
  <div class="ctx-item"><span class="ctx-k">BTC RSI (avg)</span><span class="ctx-v">{btc_rsi}</span></div>
  <div class="ctx-item"><span class="ctx-k">Fear &amp; Greed</span><span class="ctx-v">{fg}</span></div>
  <div class="ctx-item"><span class="ctx-k">Buys</span><span class="ctx-v" style="color:var(--green)">{d['n_buy']}</span></div>
  <div class="ctx-item"><span class="ctx-k">Skips</span><span class="ctx-v">{d['n_skip']}</span></div>
  <div class="ctx-item"><span class="ctx-k">Sells</span><span class="ctx-v" style="color:var(--blue)">{d['n_sell']}</span></div>
</div>"""

    # KPIs
    sp = d.get("sell_pnl") or {}
    total_pnl = sp.get("total_pnl") or 0
    pnl_color = "green" if total_pnl >= 0 else "red"
    pnl_str   = f"+${total_pnl:.2f}" if total_pnl >= 0 else f"-${abs(total_pnl):.2f}"
    wins  = sp.get("wins") or 0
    total_sells = d["n_sell"]
    wr    = f"{round(wins/total_sells*100)}% win" if total_sells else "—"
    kpis = f"""
<div class="kpi green"><div class="kpi-label">Buys</div>
  <div class="kpi-value">{d['n_buy']}</div>
  <div class="kpi-sub">buy rate {d['buy_rate']}%</div></div>
<div class="kpi"><div class="kpi-label">Skips</div>
  <div class="kpi-value">{d['n_skip']}</div>
  <div class="kpi-sub">decisions evaluated</div></div>
<div class="kpi blue"><div class="kpi-label">Sells</div>
  <div class="kpi-value">{d['n_sell']}</div>
  <div class="kpi-sub">{wr}</div></div>
<div class="kpi {pnl_color}"><div class="kpi-label">P&amp;L (sells)</div>
  <div class="kpi-value">{pnl_str}</div>
  <div class="kpi-sub">{wins}W / {total_sells-wins}L</div></div>
<div class="kpi yellow"><div class="kpi-label">Avg Hold</div>
  <div class="kpi-value">{sp.get('avg_hold_h','—')}</div>
  <div class="kpi-sub">hours per trade</div></div>
"""

    # Symbol buy table
    sym_rows = ""
    for r in d["sym_buy"]:
        acc = f"{r['avg_acc_pct']}%" if r.get("avg_acc_pct") else "—"
        sym_rows += f"""<tr>
  <td class="sym">{r['symbol']}</td>
  <td class="mono pos">{r['n_buys']}</td>
  <td class="mono">{r.get('avg_price','—')}</td>
  <td class="mono">{r.get('avg_sig','—')}</td>
  <td class="mono">{r.get('avg_rsi','—')}</td>
  <td class="mono">{acc}</td>
</tr>"""
    if not sym_rows:
        sym_rows = '<tr><td colspan="6" class="dim" style="padding:16px">No buys today</td></tr>'

    # Symbol skip bars
    sym_skip_html = _bar_rows(d["sym_skip"], "symbol", "n_skips")

    # Symbol sell table
    sell_rows = ""
    for r in d["sym_sell"]:
        pnl    = r.get("total_pnl") or 0
        cls    = "pos" if pnl >= 0 else "neg"
        pnl_d  = f"+{pnl:.2f}" if pnl >= 0 else f"{pnl:.2f}"
        sell_rows += f"""<div class="bar-row">
  <span class="bar-label"><b style="color:var(--blue)">{r['symbol']}</b></span>
  <span class="mono {cls}" style="margin-left:auto">{pnl_d}</span>
  <span class="dim" style="font-size:11px;margin-left:8px">{r['n_sells']} sells · {r.get('avg_hold_h','—')}h</span>
</div>"""
    if not sell_rows:
        sell_rows = '<div class="bar-row"><span class="dim">No sells today</span></div>'

    # Vote bars
    vote_color = {"BUY": "green", "SELL": "red", "HOLD": "yellow"}
    vote_max = max((r["n"] for r in d["votes"]), default=1)
    vote_html = ""
    for r in d["votes"]:
        vc = vote_color.get(r["ml_vote"], "blue")
        pct = round(r["n"] / vote_max * 100)
        vote_html += f'''<div class="bar-row">
  <span class="bar-label">{_badge(r["ml_vote"])}</span>
  <div class="bar-track"><div class="bar-fill {vc}" style="width:{pct}%"></div></div>
  <span class="bar-n">{r["n"]}</span>
</div>'''
    if not vote_html:
        vote_html = '<div class="bar-row"><span class="dim">No vote data</span></div>'

    # Quality bars
    quality_color = {"GREAT": "green", "GOOD": "green", "NEUTRAL": "yellow", "BAD": "red"}
    quality_max = max((r["n"] for r in d["quality"]), default=1)
    quality_html = ""
    for r in d["quality"]:
        qc = quality_color.get(str(r["buy_quality"]).upper(), "blue")
        pct = round(r["n"] / quality_max * 100)
        quality_html += f'''<div class="bar-row">
  <span class="bar-label">{_badge(r["buy_quality"])}</span>
  <div class="bar-track"><div class="bar-fill {qc}" style="width:{pct}%"></div></div>
  <span class="bar-n">{r["n"]}</span>
</div>'''
    if not quality_html:
        quality_html = '<div class="bar-row"><span class="dim">No outcome labels yet (6h window)</span></div>'

    # Exit reason bars
    exit_html = ""
    exit_max = max((r["n"] for r in d["exit_reasons"]), default=1)
    for r in d["exit_reasons"]:
        pnl   = r.get("pnl") or 0
        cls   = "pos" if pnl >= 0 else "neg"
        pnl_s = f"+{pnl:.2f}" if pnl >= 0 else f"{pnl:.2f}"
        pct   = round(r["n"] / exit_max * 100)
        vc    = "green" if pnl >= 0 else "red"
        exit_html += f'''<div class="bar-row">
  <span class="bar-label">{r.get("exit_reason","—")}</span>
  <div class="bar-track"><div class="bar-fill {vc}" style="width:{pct}%"></div></div>
  <span class="bar-n">{r["n"]}</span>
  <span class="mono {cls}" style="min-width:56px;text-align:right;font-size:11px">{pnl_s}</span>
</div>'''
    if not exit_html:
        exit_html = '<div class="bar-row"><span class="dim">No sells today</span></div>'

    # Recent buys
    rec_rows = ""
    for r in d["recent_buys"]:
        ts_short = str(r.get("ts",""))[-8:][:5] if r.get("ts") else "—"
        acc = f"{r['acc_pct']}%" if r.get("acc_pct") else "—"
        reason_short = str(r.get("reason","—"))[:30]
        rec_rows += f"""<tr>
  <td class="mono dim">{ts_short}</td>
  <td class="sym">{r['symbol']}</td>
  <td class="mono">{r.get('price','—')}</td>
  <td class="mono">{r.get('sig','—')}</td>
  <td>{_badge(r.get('ml_vote'))}</td>
  <td class="mono dim">{acc}</td>
  <td class="dim" style="font-size:12px">{reason_short}</td>
  <td>{_badge(r.get('buy_quality'))}</td>
</tr>"""
    if not rec_rows:
        rec_rows = '<tr><td colspan="8" class="dim" style="padding:16px">No buys today</td></tr>'

    return HTML_TMPL.format(
        day=day,
        ctx_bar=ctx_bar,
        kpi_tiles=kpis,
        sym_buy_rows=sym_rows,
        sym_skip_rows=f'<div>{sym_skip_html}</div>',
        sym_sell_rows=f'<div>{sell_rows}</div>',
        skip_reason_bars=_bar_rows(d["skip_reasons"], "reason", "n"),
        vote_bars=vote_html,
        quality_bars=quality_html,
        exit_reason_bars=exit_html,
        hourly_chart=_hourly_chart(d["hourly_buy"], d["hourly_skip"]),
        recent_buy_rows=rec_rows,
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("date", nargs="?", default=date.today().isoformat(),
                   help="Date YYYY-MM-DD (default: today)")
    p.add_argument("--db", default=DB_PATH, help="Path to ml_decisions.db")
    p.add_argument("--out", default=None, help="Output HTML file")
    args = p.parse_args()

    if not os.path.exists(args.db):
        print(f"[ERROR] DB not found: {args.db}")
        sys.exit(1)

    out_path = args.out or os.path.join(os.path.dirname(args.db),
                                         f"ml_daily_{args.date}.html")

    conn = sqlite3.connect(args.db)
    try:
        data = gather(conn, args.date)
    finally:
        conn.close()

    html = render(data)
    with open(out_path, "w") as f:
        f.write(html)

    print(f"[OK] Report written → {out_path}")
    print(f"     Buys: {data['n_buy']}  Skips: {data['n_skip']}  Sells: {data['n_sell']}  Buy rate: {data['buy_rate']}%")


if __name__ == "__main__":
    main()
