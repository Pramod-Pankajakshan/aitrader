#!/usr/bin/env python3
"""
dump_ml_data.py — Dump ml_decisions.db for analysis

Default: CSV text file (all columns, all tables) → ml_data_dump.txt  — upload to Claude to analyze
Option:  --html  → self-contained browser page   → ml_data_analysis.html

Usage (from the bot folder):
    python3 dump_ml_data.py                          # text dump (default) — upload to Claude
    python3 dump_ml_data.py --rows 500               # limit rows per table (default 2000)
    python3 dump_ml_data.py --html                   # HTML browser page
    python3 dump_ml_data.py --db /path/to/ml_decisions.db
    python3 dump_ml_data.py --out /path/to/output
"""

import os
import sys
import csv
import io
import json
import sqlite3
import argparse
from datetime import datetime

# ── Paths ─────────────────────────────────────────────────────────────────────
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_DEFAULT_DB  = os.path.join(_SCRIPT_DIR, "datastore", "BINANCE.US", "training", "ml_decisions.db")
_DEFAULT_OUT = os.path.join(_SCRIPT_DIR, "ml_data_analysis.html")
_DEFAULT_TXT = os.path.join(_SCRIPT_DIR, "ml_data_dump.txt")

# ── Tables to dump ────────────────────────────────────────────────────────────
TABLES = ["buy_decisions", "skip_decisions", "sell_decisions", "hold_decisions"]

# txt mode uses all columns (SELECT *) — no filtering
TXT_COLS = {}  # empty = all columns

# ── Quality color map (for the HTML template) ─────────────────────────────────
QUALITY_COLORS = {
    "great":    "#3fb950",
    "good":     "#58a6ff",
    "neutral":  "#8b949e",
    "bad":      "#d29922",
    "terrible": "#f85149",
}


def query_table(conn, table, cols=None, limit=5000):
    """Return (columns, rows) for a table, or ([], []) if table doesn't exist.
    If cols is a list, only fetch those columns (skipping any that don't exist).
    """
    try:
        if cols:
            # Only select columns that actually exist in the table
            existing = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
            sel = [c for c in cols if c in existing]
            col_str = ", ".join(sel) if sel else "*"
        else:
            col_str = "*"
        cur = conn.execute(f"SELECT {col_str} FROM {table} ORDER BY ts DESC LIMIT {limit}")
        out_cols = [d[0] for d in cur.description]
        rows = [list(r) for r in cur.fetchall()]
        return out_cols, rows
    except sqlite3.OperationalError:
        return [], []


def table_stats(cols, rows, table_name):
    """Compute summary statistics for a table."""
    if not rows:
        return {"count": 0}

    stats = {"count": len(rows)}

    # Find common numeric columns
    def col_vals(name):
        if name not in cols:
            return []
        idx = cols.index(name)
        return [r[idx] for r in rows if r[idx] is not None]

    if table_name == "buy_decisions":
        net_vals = col_vals("actual_net_usd")
        if net_vals:
            stats["total_net_usd"]   = round(sum(net_vals), 4)
            stats["avg_net_usd"]     = round(sum(net_vals) / len(net_vals), 4)
            stats["wins"]            = sum(1 for v in net_vals if v > 0)
            stats["losses"]          = sum(1 for v in net_vals if v <= 0)
            stats["win_rate"]        = round(stats["wins"] / len(net_vals) * 100, 1) if net_vals else 0
        qual_vals = col_vals("actual_quality")
        if qual_vals:
            from collections import Counter
            stats["quality_dist"] = dict(Counter(qual_vals))
        hold_vals = col_vals("actual_hold_hours")
        if hold_vals:
            stats["avg_hold_hours"] = round(sum(hold_vals) / len(hold_vals), 2)

    elif table_name == "sell_decisions":
        net_vals = col_vals("net_usd")
        if net_vals:
            stats["total_net_usd"] = round(sum(net_vals), 4)
            stats["avg_net_usd"]   = round(sum(net_vals) / len(net_vals), 4)
            stats["wins"]          = sum(1 for v in net_vals if v > 0)
            stats["losses"]        = sum(1 for v in net_vals if v <= 0)
            stats["win_rate"]      = round(stats["wins"] / len(net_vals) * 100, 1) if net_vals else 0
        qual_vals = col_vals("sell_quality")
        if qual_vals:
            from collections import Counter
            stats["quality_dist"] = dict(Counter(qual_vals))

    elif table_name == "skip_decisions":
        qual_vals = col_vals("market_verdict")
        if qual_vals:
            from collections import Counter
            stats["verdict_dist"] = dict(Counter(qual_vals))
        caught_vals = col_vals("bot_caught_it")
        if caught_vals:
            stats["caught_pct"] = round(sum(1 for v in caught_vals if v) / len(caught_vals) * 100, 1)

    elif table_name == "hold_decisions":
        qual_vals = col_vals("hold_quality")
        if qual_vals:
            from collections import Counter
            stats["quality_dist"] = dict(Counter(qual_vals))

    # Common: RSI distribution
    rsi_vals = col_vals("rsi")
    if rsi_vals:
        stats["avg_rsi"] = round(sum(rsi_vals) / len(rsi_vals), 1)

    # Common: symbol distribution
    sym_vals = col_vals("symbol")
    if sym_vals:
        from collections import Counter
        top = Counter(sym_vals).most_common(5)
        stats["top_symbols"] = top

    return stats


def build_html(db_path, all_data, generated_at):
    """Build the complete self-contained HTML string."""

    data_json = json.dumps(all_data, default=str)
    quality_colors_json = json.dumps(QUALITY_COLORS)
    db_name = os.path.basename(db_path)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ML Decision Data</title>
<style>
  /* ── Tokens ─────────────────────────────────────────────────── */
  :root {{
    --bg:        #0d1117;
    --surface:   #161b22;
    --card:      #21262d;
    --border:    #30363d;
    --muted:     #8b949e;
    --text:      #c9d1d9;
    --heading:   #f0f6fc;
    --accent:    #58a6ff;
    --green:     #3fb950;
    --amber:     #d29922;
    --red:       #f85149;
    --purple:    #a5d6ff;
    --mono:      'JetBrains Mono', 'Fira Code', 'Cascadia Code', 'Consolas', monospace;
    --sans:      -apple-system, BlinkMacSystemFont, 'Segoe UI', system-ui, sans-serif;
  }}

  *, *::before, *::after {{ box-sizing: border-box; margin: 0; padding: 0; }}

  html {{ font-size: 14px; }}

  body {{
    background: var(--bg);
    color: var(--text);
    font-family: var(--sans);
    min-height: 100vh;
  }}

  /* ── Layout ─────────────────────────────────────────────────── */
  .app {{
    display: grid;
    grid-template-rows: auto 1fr;
    height: 100vh;
    overflow: hidden;
  }}

  header {{
    background: var(--surface);
    border-bottom: 1px solid var(--border);
    padding: 12px 20px;
    display: flex;
    align-items: center;
    gap: 16px;
    flex-wrap: wrap;
  }}

  .header-title {{
    font-family: var(--mono);
    font-size: 0.9rem;
    color: var(--heading);
    font-weight: 600;
  }}

  .header-meta {{
    font-family: var(--mono);
    font-size: 0.75rem;
    color: var(--muted);
  }}

  .header-meta span {{ color: var(--accent); }}

  .main {{
    display: grid;
    grid-template-columns: 200px 1fr;
    overflow: hidden;
  }}

  /* ── Sidebar ─────────────────────────────────────────────────── */
  .sidebar {{
    background: var(--surface);
    border-right: 1px solid var(--border);
    display: flex;
    flex-direction: column;
    overflow-y: auto;
  }}

  .sidebar-section {{
    padding: 16px 12px 8px;
    font-size: 0.65rem;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: var(--muted);
    font-weight: 600;
  }}

  .tab-btn {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    width: 100%;
    padding: 8px 12px;
    background: none;
    border: none;
    color: var(--text);
    cursor: pointer;
    font-family: var(--sans);
    font-size: 0.85rem;
    text-align: left;
    border-left: 2px solid transparent;
    gap: 8px;
    transition: background 0.1s, border-color 0.1s, color 0.1s;
  }}

  .tab-btn:hover {{ background: var(--card); color: var(--heading); }}

  .tab-btn.active {{
    border-left-color: var(--accent);
    background: var(--card);
    color: var(--accent);
  }}

  .tab-count {{
    font-family: var(--mono);
    font-size: 0.7rem;
    color: var(--muted);
    background: var(--border);
    padding: 1px 6px;
    border-radius: 10px;
  }}

  .tab-btn.active .tab-count {{ color: var(--accent); background: rgba(88,166,255,0.12); }}

  /* ── Content ─────────────────────────────────────────────────── */
  .content {{
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }}

  .pane {{ display: none; flex-direction: column; height: 100%; overflow: hidden; }}
  .pane.active {{ display: flex; }}

  /* ── Stats bar ───────────────────────────────────────────────── */
  .stats-bar {{
    padding: 12px 16px;
    display: flex;
    gap: 12px;
    flex-wrap: wrap;
    border-bottom: 1px solid var(--border);
    background: var(--surface);
    flex-shrink: 0;
  }}

  .stat-card {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 8px 14px;
    min-width: 110px;
  }}

  .stat-label {{
    font-size: 0.65rem;
    letter-spacing: 0.06em;
    text-transform: uppercase;
    color: var(--muted);
    margin-bottom: 4px;
  }}

  .stat-value {{
    font-family: var(--mono);
    font-size: 1.1rem;
    font-weight: 700;
    color: var(--heading);
    font-variant-numeric: tabular-nums;
  }}

  .stat-value.green {{ color: var(--green); }}
  .stat-value.red   {{ color: var(--red); }}
  .stat-value.amber {{ color: var(--amber); }}
  .stat-value.blue  {{ color: var(--accent); }}

  /* ── Toolbar ─────────────────────────────────────────────────── */
  .toolbar {{
    padding: 8px 16px;
    display: flex;
    align-items: center;
    gap: 10px;
    border-bottom: 1px solid var(--border);
    flex-shrink: 0;
    flex-wrap: wrap;
  }}

  .search-input {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 5px;
    color: var(--text);
    font-family: var(--mono);
    font-size: 0.8rem;
    padding: 5px 10px;
    width: 220px;
    outline: none;
  }}

  .search-input:focus {{ border-color: var(--accent); }}
  .search-input::placeholder {{ color: var(--muted); }}

  select.col-filter {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 5px;
    color: var(--text);
    font-family: var(--sans);
    font-size: 0.8rem;
    padding: 5px 8px;
    outline: none;
    cursor: pointer;
  }}

  .btn {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 5px;
    color: var(--text);
    font-size: 0.8rem;
    padding: 5px 12px;
    cursor: pointer;
    font-family: var(--sans);
    transition: background 0.1s, color 0.1s;
  }}

  .btn:hover {{ background: var(--border); color: var(--heading); }}
  .btn.accent {{ border-color: var(--accent); color: var(--accent); }}
  .btn.accent:hover {{ background: rgba(88,166,255,0.12); }}

  .row-count {{
    margin-left: auto;
    font-family: var(--mono);
    font-size: 0.75rem;
    color: var(--muted);
  }}

  /* ── Table ───────────────────────────────────────────────────── */
  .table-wrap {{
    overflow: auto;
    flex: 1;
  }}

  table {{
    border-collapse: collapse;
    font-family: var(--mono);
    font-size: 0.75rem;
    white-space: nowrap;
    width: max-content;
    min-width: 100%;
  }}

  thead th {{
    position: sticky;
    top: 0;
    background: var(--card);
    color: var(--muted);
    font-weight: 600;
    font-size: 0.65rem;
    letter-spacing: 0.05em;
    text-transform: uppercase;
    padding: 8px 12px;
    border-bottom: 1px solid var(--border);
    cursor: pointer;
    user-select: none;
    text-align: left;
  }}

  thead th:hover {{ color: var(--heading); }}
  thead th.sort-asc::after  {{ content: ' ↑'; color: var(--accent); }}
  thead th.sort-desc::after {{ content: ' ↓'; color: var(--accent); }}

  tbody tr {{ border-bottom: 1px solid var(--border); transition: background 0.08s; }}
  tbody tr:hover {{ background: var(--card); }}

  td {{
    padding: 6px 12px;
    color: var(--text);
    vertical-align: top;
    max-width: 300px;
    overflow: hidden;
    text-overflow: ellipsis;
  }}

  /* Quality pills */
  .pill {{
    display: inline-block;
    padding: 1px 7px;
    border-radius: 10px;
    font-size: 0.65rem;
    font-weight: 600;
    letter-spacing: 0.04em;
    text-transform: uppercase;
  }}

  .pill-great   {{ background: rgba(63,185,80,0.15);  color: #3fb950; }}
  .pill-good    {{ background: rgba(88,166,255,0.15); color: #58a6ff; }}
  .pill-neutral {{ background: rgba(139,148,158,0.2); color: #8b949e; }}
  .pill-bad     {{ background: rgba(210,153,34,0.15); color: #d29922; }}
  .pill-terrible {{ background: rgba(248,81,73,0.15); color: #f85149; }}
  .pill-buy     {{ background: rgba(63,185,80,0.15);  color: #3fb950; }}
  .pill-skip    {{ background: rgba(139,148,158,0.2); color: #8b949e; }}
  .pill-sell    {{ background: rgba(248,81,73,0.15);  color: #f85149; }}
  .pill-hold    {{ background: rgba(210,153,34,0.15); color: #d29922; }}

  .pos {{ color: var(--green); }}
  .neg {{ color: var(--red); }}
  .null-val {{ color: var(--border); }}

  /* ── Empty state ─────────────────────────────────────────────── */
  .empty {{
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 12px;
    height: 100%;
    color: var(--muted);
    font-family: var(--mono);
    font-size: 0.85rem;
  }}

  .empty-icon {{ font-size: 2rem; opacity: 0.4; }}
</style>
</head>
<body>
<div class="app">

  <header>
    <div class="header-title">SimpleBot — ML Decision Explorer</div>
    <div class="header-meta">db: <span>{db_name}</span></div>
    <div class="header-meta">generated: <span>{generated_at}</span></div>
  </header>

  <div class="main">
    <nav class="sidebar" id="sidebar"></nav>
    <div class="content" id="content"></div>
  </div>

</div>

<script>
(function() {{

const DATA = {data_json};
const QUALITY_COLORS = {quality_colors_json};

const TABLES = [
  {{ key: "buy_decisions",  label: "Buy",  icon: "▲" }},
  {{ key: "skip_decisions", label: "Skip", icon: "—" }},
  {{ key: "sell_decisions", label: "Sell", icon: "▼" }},
  {{ key: "hold_decisions", label: "Hold", icon: "◆" }},
];

// Quality columns per table (for pill rendering)
const QUALITY_COLS = {{
  buy_decisions:  ["buy_quality", "actual_quality"],
  skip_decisions: ["market_verdict"],
  sell_decisions: ["sell_quality"],
  hold_decisions: ["hold_quality"],
}};

const DECISION_COLS = ["decision"];

// Numeric columns that get +/- coloring
const MONEY_COLS = ["net_usd", "actual_net_usd", "buy_price", "sell_price", "hold_price", "price"];

let activeTable = null;
let sortCol = null;
let sortDir = 1;  // 1 = asc, -1 = desc
let filterQuery = "";
let filteredRows = [];

// ── Build sidebar ──────────────────────────────────────────────
function buildSidebar() {{
  const nav = document.getElementById("sidebar");
  nav.innerHTML = '<div class="sidebar-section">Tables</div>';

  TABLES.forEach(t => {{
    const td = DATA[t.key];
    const count = td ? td.rows.length : 0;
    const btn = document.createElement("button");
    btn.className = "tab-btn";
    btn.dataset.table = t.key;
    btn.innerHTML = `<span>${{t.icon}} ${{t.label}}</span><span class="tab-count">${{count.toLocaleString()}}</span>`;
    btn.onclick = () => showTable(t.key);
    nav.appendChild(btn);
  }});
}}

// ── Build pane shells ─────────────────────────────────────────
function buildPanes() {{
  const content = document.getElementById("content");
  content.innerHTML = "";
  TABLES.forEach(t => {{
    const div = document.createElement("div");
    div.className = "pane";
    div.id = "pane-" + t.key;
    content.appendChild(div);
  }});
}}

// ── Show table ────────────────────────────────────────────────
function showTable(tableKey) {{
  activeTable = tableKey;
  sortCol = null;
  sortDir = 1;
  filterQuery = "";

  // Update sidebar
  document.querySelectorAll(".tab-btn").forEach(b => {{
    b.classList.toggle("active", b.dataset.table === tableKey);
  }});

  // Update panes
  document.querySelectorAll(".pane").forEach(p => {{
    p.classList.toggle("active", p.id === "pane-" + tableKey);
  }});

  renderPane(tableKey);
}}

// ── Render pane ───────────────────────────────────────────────
function renderPane(tableKey) {{
  const pane = document.getElementById("pane-" + tableKey);
  const td = DATA[tableKey];

  if (!td || !td.cols.length) {{
    pane.innerHTML = `<div class="empty"><div class="empty-icon">∅</div>No data in ${{tableKey}}</div>`;
    return;
  }}

  pane.innerHTML = "";

  // Stats bar
  const statsBar = document.createElement("div");
  statsBar.className = "stats-bar";
  statsBar.innerHTML = buildStats(tableKey, td.stats);
  pane.appendChild(statsBar);

  // Toolbar
  const toolbar = document.createElement("div");
  toolbar.className = "toolbar";

  const searchInput = document.createElement("input");
  searchInput.type = "text";
  searchInput.className = "search-input";
  searchInput.placeholder = "Filter rows…";
  searchInput.value = filterQuery;
  searchInput.oninput = e => {{
    filterQuery = e.target.value.toLowerCase();
    updateTable(tableKey);
  }};
  toolbar.appendChild(searchInput);

  const csvBtn = document.createElement("button");
  csvBtn.className = "btn accent";
  csvBtn.textContent = "Export CSV";
  csvBtn.onclick = () => exportCSV(tableKey);
  toolbar.appendChild(csvBtn);

  const rowCountEl = document.createElement("div");
  rowCountEl.className = "row-count";
  rowCountEl.id = "row-count-" + tableKey;
  toolbar.appendChild(rowCountEl);

  pane.appendChild(toolbar);

  // Table wrap
  const wrap = document.createElement("div");
  wrap.className = "table-wrap";
  wrap.id = "table-wrap-" + tableKey;
  pane.appendChild(wrap);

  updateTable(tableKey);
}}

// ── Update table (filter + sort + render) ────────────────────
function updateTable(tableKey) {{
  const td = DATA[tableKey];
  if (!td) return;

  // Filter
  if (filterQuery) {{
    filteredRows = td.rows.filter(row =>
      row.some(v => v !== null && String(v).toLowerCase().includes(filterQuery))
    );
  }} else {{
    filteredRows = td.rows;
  }}

  // Sort
  if (sortCol !== null) {{
    const idx = sortCol;
    filteredRows = [...filteredRows].sort((a, b) => {{
      const av = a[idx], bv = b[idx];
      if (av === null && bv === null) return 0;
      if (av === null) return 1;
      if (bv === null) return -1;
      if (typeof av === "number" && typeof bv === "number") return (av - bv) * sortDir;
      return String(av).localeCompare(String(bv)) * sortDir;
    }});
  }}

  // Update row count
  const countEl = document.getElementById("row-count-" + tableKey);
  if (countEl) countEl.textContent = `${{filteredRows.length.toLocaleString()}} / ${{td.rows.length.toLocaleString()}} rows`;

  // Render table
  const wrap = document.getElementById("table-wrap-" + tableKey);
  if (!wrap) return;

  const qualCols = QUALITY_COLS[tableKey] || [];

  const colSet = new Set(td.cols);

  let html = "<table><thead><tr>";
  td.cols.forEach((col, i) => {{
    let cls = "";
    if (sortCol === i) cls = sortDir === 1 ? "sort-asc" : "sort-desc";
    html += `<th class="${{cls}}" data-idx="${{i}}" onclick="handleSort('${{tableKey}}', ${{i}})">${{col}}</th>`;
  }});
  html += "</tr></thead><tbody>";

  const limit = Math.min(filteredRows.length, 2000);
  for (let ri = 0; ri < limit; ri++) {{
    const row = filteredRows[ri];
    html += "<tr>";
    row.forEach((val, ci) => {{
      const col = td.cols[ci];
      html += "<td>" + renderCell(col, val, qualCols) + "</td>";
    }});
    html += "</tr>";
  }}

  if (filteredRows.length > 2000) {{
    html += `<tr><td colspan="${{td.cols.length}}" style="text-align:center;padding:12px;color:var(--muted)">… showing 2000 of ${{filteredRows.length}} rows — export CSV for full data</td></tr>`;
  }}

  html += "</tbody></table>";
  wrap.innerHTML = html;
}}

window.handleSort = function(tableKey, colIdx) {{
  if (sortCol === colIdx) {{
    sortDir = -sortDir;
  }} else {{
    sortCol = colIdx;
    sortDir = -1; // default desc
  }}
  // Re-render headers
  document.querySelectorAll(`#pane-${{tableKey}} thead th`).forEach((th, i) => {{
    th.className = sortCol === i ? (sortDir === 1 ? "sort-asc" : "sort-desc") : "";
    th.onclick = () => handleSort(tableKey, i);
  }});
  updateTable(tableKey);
}};

// ── Cell renderer ─────────────────────────────────────────────
function renderCell(col, val, qualCols) {{
  if (val === null || val === undefined) return '<span class="null-val">—</span>';

  // Quality pills
  if (qualCols.includes(col) && val) {{
    const q = String(val).toLowerCase();
    const cls = ["great","good","neutral","bad","terrible"].includes(q) ? `pill-${{q}}` :
                ["buy","skip","sell","hold"].includes(q) ? `pill-${{q}}` : "";
    return cls ? `<span class="pill ${{cls}}">${{val}}</span>` : escHtml(String(val));
  }}

  // Decision col
  if (col === "decision" && val) {{
    const q = String(val).toLowerCase();
    const cls = ["buy","skip","sell","hold"].includes(q) ? `pill-${{q}}` : "";
    return cls ? `<span class="pill ${{cls}}">${{val}}</span>` : escHtml(String(val));
  }}

  // Money columns
  if (MONEY_COLS.includes(col) && typeof val === "number") {{
    const fmt = val.toFixed(4);
    return val > 0 ? `<span class="pos">+${{fmt}}</span>` :
           val < 0 ? `<span class="neg">${{fmt}}</span>` : fmt;
  }}

  // Timestamps: truncate to seconds
  if ((col === "ts" || col.endsWith("_ts") || col.endsWith("_at")) && typeof val === "string" && val.length > 19) {{
    return escHtml(val.substring(0, 19));
  }}

  // Booleans stored as 0/1
  if ((col.startsWith("is_") || col.startsWith("ml_trusted") || col.startsWith("bot_caught")) && (val === 0 || val === 1)) {{
    return val === 1 ? '<span class="pos">✓</span>' : '<span class="null-val">✗</span>';
  }}

  // Floats: limit decimals
  if (typeof val === "number" && !Number.isInteger(val)) {{
    return val.toFixed(4);
  }}

  return escHtml(String(val));
}}

function escHtml(s) {{
  return s.replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");
}}

// ── Stats builder ─────────────────────────────────────────────
function buildStats(tableKey, stats) {{
  if (!stats || stats.count === 0) return `<div class="stat-card"><div class="stat-label">Rows</div><div class="stat-value">0</div></div>`;

  let cards = `<div class="stat-card"><div class="stat-label">Rows</div><div class="stat-value">${{stats.count.toLocaleString()}}</div></div>`;

  if (stats.total_net_usd !== undefined) {{
    const cls = stats.total_net_usd >= 0 ? "green" : "red";
    const sign = stats.total_net_usd >= 0 ? "+" : "";
    cards += `<div class="stat-card"><div class="stat-label">Total P&L</div><div class="stat-value ${{cls}}">${{sign}}$${{stats.total_net_usd.toFixed(2)}}</div></div>`;
  }}

  if (stats.avg_net_usd !== undefined) {{
    const cls = stats.avg_net_usd >= 0 ? "green" : "red";
    const sign = stats.avg_net_usd >= 0 ? "+" : "";
    cards += `<div class="stat-card"><div class="stat-label">Avg P&L</div><div class="stat-value ${{cls}}">${{sign}}$${{stats.avg_net_usd.toFixed(4)}}</div></div>`;
  }}

  if (stats.win_rate !== undefined) {{
    const cls = stats.win_rate >= 50 ? "green" : "amber";
    cards += `<div class="stat-card"><div class="stat-label">Win Rate</div><div class="stat-value ${{cls}}">${{stats.win_rate}}%</div></div>`;
  }}

  if (stats.wins !== undefined) {{
    cards += `<div class="stat-card"><div class="stat-label">Wins / Losses</div><div class="stat-value"><span class="pos">${{stats.wins}}</span> / <span class="neg">${{stats.losses}}</span></div></div>`;
  }}

  if (stats.avg_hold_hours !== undefined) {{
    cards += `<div class="stat-card"><div class="stat-label">Avg Hold</div><div class="stat-value blue">${{stats.avg_hold_hours}}h</div></div>`;
  }}

  if (stats.avg_rsi !== undefined) {{
    cards += `<div class="stat-card"><div class="stat-label">Avg RSI</div><div class="stat-value">${{stats.avg_rsi}}</div></div>`;
  }}

  if (stats.caught_pct !== undefined) {{
    const cls = stats.caught_pct >= 50 ? "green" : "amber";
    cards += `<div class="stat-card"><div class="stat-label">Bot Caught It</div><div class="stat-value ${{cls}}">${{stats.caught_pct}}%</div></div>`;
  }}

  if (stats.quality_dist) {{
    const entries = Object.entries(stats.quality_dist).sort((a,b) => b[1]-a[1]);
    const pills = entries.map(([q,n]) => `<span class="pill pill-${{q.toLowerCase()}}">${{q}} ${{n}}</span>`).join(" ");
    cards += `<div class="stat-card" style="min-width:200px"><div class="stat-label">Quality</div><div class="stat-value" style="font-size:0.8rem;display:flex;gap:4px;flex-wrap:wrap;margin-top:2px">${{pills}}</div></div>`;
  }}

  if (stats.verdict_dist) {{
    const entries = Object.entries(stats.verdict_dist).sort((a,b) => b[1]-a[1]);
    const pills = entries.slice(0,5).map(([q,n]) => `<span class="pill pill-neutral">${{q}} ${{n}}</span>`).join(" ");
    cards += `<div class="stat-card" style="min-width:200px"><div class="stat-label">Market Verdict</div><div class="stat-value" style="font-size:0.8rem;display:flex;gap:4px;flex-wrap:wrap;margin-top:2px">${{pills}}</div></div>`;
  }}

  if (stats.top_symbols) {{
    const syms = stats.top_symbols.map(([s,n]) => `<span style="color:var(--accent)">${{s}}</span>:${{n}}`).join("  ");
    cards += `<div class="stat-card" style="min-width:200px"><div class="stat-label">Top Symbols</div><div class="stat-value" style="font-size:0.7rem">${{syms}}</div></div>`;
  }}

  return cards;
}}

// ── CSV export ────────────────────────────────────────────────
function exportCSV(tableKey) {{
  const td = DATA[tableKey];
  if (!td) return;

  const rows = filteredRows.length ? filteredRows : td.rows;
  const csvRows = [td.cols.join(",")];
  rows.forEach(row => {{
    csvRows.push(row.map(v => {{
      if (v === null) return "";
      const s = String(v);
      return s.includes(",") || s.includes('"') || s.includes("\\n") ? `"${{s.replace(/"/g, '""')}}"` : s;
    }}).join(","));
  }});

  const blob = new Blob([csvRows.join("\\n")], {{ type: "text/csv" }});
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `${{tableKey}}_${{new Date().toISOString().slice(0,10)}}.csv`;
  a.click();
  URL.revokeObjectURL(url);
}}

// ── Init ──────────────────────────────────────────────────────
buildSidebar();
buildPanes();

// Show first table that has data
const firstWithData = TABLES.find(t => DATA[t.key] && DATA[t.key].rows.length > 0);
if (firstWithData) showTable(firstWithData.key);
else showTable(TABLES[0].key);

}})();
</script>
</body>
</html>"""


def dump_txt(db_path, out_path, rows_per_table=2000):
    """Write a compact text file with key outcome columns for Claude to analyze."""
    conn = sqlite3.connect(db_path)
    lines = []
    lines.append(f"SimpleBot ML Decision Dump")
    lines.append(f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append(f"Database:  {db_path}")
    lines.append("")

    total_rows = 0
    for table in TABLES:
        out_cols, rows = query_table(conn, table, limit=rows_per_table)

        lines.append("=" * 70)
        lines.append(f"TABLE: {table}  ({len(rows)} rows, most recent first)")
        lines.append("=" * 70)

        if not rows:
            lines.append("(empty)")
            lines.append("")
            continue

        # Write as CSV
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(out_cols)
        for row in rows:
            writer.writerow(["" if v is None else v for v in row])
        lines.append(buf.getvalue().rstrip())
        lines.append("")
        total_rows += len(rows)

    conn.close()

    content = "\n".join(lines)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(content)

    size_kb = os.path.getsize(out_path) / 1024
    print(f"\nWrote: {out_path}")
    print(f"Size:  {size_kb:.0f} KB")
    print(f"Rows:  {total_rows:,} total")
    print(f"\nUpload ml_data_dump.txt to Claude for analysis.")


def main():
    parser = argparse.ArgumentParser(description="Dump ml_decisions.db for analysis")
    parser.add_argument("--db",   default=_DEFAULT_DB,  help="Path to ml_decisions.db")
    parser.add_argument("--out",  default=None,         help="Output file path (auto-chosen by mode)")
    parser.add_argument("--html", action="store_true",  help="HTML browser page instead of text dump")
    parser.add_argument("--rows", type=int, default=2000, help="Max rows per table (default 2000)")
    args = parser.parse_args()

    db_path = args.db
    if not os.path.exists(db_path):
        print(f"ERROR: Database not found: {db_path}")
        print(f"       Run the bot first so it creates ml_decisions.db, then re-run this script.")
        sys.exit(1)

    if args.html:
        # ── HTML mode: full browser page ────────────────────────────────────
        out_path = args.out or _DEFAULT_OUT
        print(f"Reading: {db_path}  [html mode]")
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row

        all_data = {}
        total_rows = 0

        for table in TABLES:
            cols, rows = query_table(conn, table)
            stats = table_stats(cols, rows, table)
            all_data[table] = {"cols": cols, "rows": rows, "stats": stats}
            print(f"  {table:25s}: {len(rows):6,} rows, {len(cols)} cols")
            total_rows += len(rows)

        conn.close()

        generated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        html = build_html(db_path, all_data, generated_at)

        with open(out_path, "w", encoding="utf-8") as f:
            f.write(html)

        size_kb = os.path.getsize(out_path) / 1024
        print(f"\nWrote: {out_path}")
        print(f"Size:  {size_kb:.0f} KB")
        print(f"Rows:  {total_rows:,} total across {len(TABLES)} tables")
        print(f"\nOpen ml_data_analysis.html in your browser.")
    else:
        # ── Text mode (default): CSV dump for Claude ────────────────────────
        out_path = args.out or _DEFAULT_TXT
        print(f"Reading: {db_path}  [text mode, {args.rows} rows/table]")
        dump_txt(db_path, out_path, rows_per_table=args.rows)


if __name__ == "__main__":
    main()
