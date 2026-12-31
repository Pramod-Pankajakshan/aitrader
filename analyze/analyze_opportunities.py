#!/usr/bin/env python3
"""
analyze_opportunities.py
------------------------
Given minutely price data, find every local low→high opportunity
for a $20 investment over 20 days.

Produces:
  data/opportunities_summary.txt   — top opportunities + stats per token
  data/opportunities_all.csv       — every buy/sell pair found
"""
import csv, os, sys
from datetime import datetime

INVEST   = 20.0    # USD
MIN_GAIN = 0.20    # fee breakeven (0.2%)
DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
RAW_CSV  = os.path.join(DATA_DIR, "minutely_prices_20d.csv")

if not os.path.exists(RAW_CSV):
    sys.exit(f"❌  {RAW_CSV} not found — run fetch_token_minutely.py first")

# ── Load prices ───────────────────────────────────────────────────────────────
print("Loading prices…", end=" ", flush=True)
tokens, rows = [], []
with open(RAW_CSV) as f:
    reader = csv.reader(f)
    header = next(reader)
    tokens = [h.replace("_price","") for h in header[1:]]
    for row in reader:
        ts = row[0]
        prices = []
        for v in row[1:]:
            prices.append(float(v) if v else None)
        rows.append((ts, prices))
print(f"{len(rows):,} rows, {len(tokens)} tokens")

# ── For each token: find every local low → subsequent high ───────────────────
def find_opportunities(prices_ts, token_idx, min_gain_pct=MIN_GAIN):
    """
    For each local minimum, scan forward for the best achievable high.
    Returns list of dicts with buy/sell info.
    """
    ops = []
    n   = len(prices_ts)
    i   = 0
    while i < n:
        ts_buy, pvec = prices_ts[i]
        buy_p = pvec[token_idx]
        if buy_p is None:
            i += 1
            continue

        # Find the best sell price after this point
        best_sell_p  = buy_p
        best_sell_ts = ts_buy
        best_sell_i  = i

        for j in range(i+1, n):
            ts_j, pvec_j = prices_ts[j]
            p_j = pvec_j[token_idx]
            if p_j is None:
                continue
            if p_j > best_sell_p:
                best_sell_p  = p_j
                best_sell_ts = ts_j
                best_sell_i  = j

        gain_pct = (best_sell_p - buy_p) / buy_p * 100
        if gain_pct >= min_gain_pct:
            profit   = INVEST * gain_pct / 100
            hold_min = best_sell_i - i
            ops.append({
                "buy_ts":    ts_buy,
                "sell_ts":   best_sell_ts,
                "buy_price": buy_p,
                "sell_price":best_sell_p,
                "gain_pct":  gain_pct,
                "profit_usd":profit,
                "hold_mins": hold_min,
            })
            # Jump to after the sell to avoid overlapping trades
            i = best_sell_i + 1
        else:
            i += 1
    return ops

# ── Run analysis per token ───────────────────────────────────────────────────
all_ops = {}
for idx, sym in enumerate(tokens):
    print(f"  Scanning {sym}…", end=" ", flush=True)
    ops = find_opportunities(rows, idx)
    all_ops[sym] = ops
    total_profit = sum(o["profit_usd"] for o in ops)
    print(f"{len(ops)} trades  total=${total_profit:.2f}")

# ── Write all opportunities CSV ───────────────────────────────────────────────
all_csv = os.path.join(DATA_DIR, "opportunities_all.csv")
with open(all_csv, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["token","buy_ts","sell_ts","buy_price","sell_price",
                "gain_pct","profit_usd_on_$20","hold_mins"])
    for sym, ops in all_ops.items():
        for o in sorted(ops, key=lambda x: -x["gain_pct"]):
            w.writerow([sym, o["buy_ts"], o["sell_ts"],
                        f"{o['buy_price']:.6f}", f"{o['sell_price']:.6f}",
                        f"{o['gain_pct']:.3f}", f"{o['profit_usd']:.4f}",
                        o["hold_mins"]])

# ── Summary report ───────────────────────────────────────────────────────────
lines = [
    "=" * 72,
    f"  $20 BUY-LOW / SELL-HIGH OPPORTUNITY ANALYSIS  —  20-day minutely",
    "=" * 72,
    f"  Assumption: invest ${INVEST} at every local low, sell at best reachable high",
    f"  Min gain filter: {MIN_GAIN}% (0.2% fee breakeven)",
    "",
]

grand_total = 0.0
for sym in tokens:
    ops = all_ops[sym]
    if not ops:
        lines.append(f"  {sym}: no opportunities found above {MIN_GAIN}%")
        continue

    profits  = [o["profit_usd"]  for o in ops]
    gains    = [o["gain_pct"]    for o in ops]
    holds    = [o["hold_mins"]   for o in ops]
    total_p  = sum(profits)
    grand_total += total_p

    # Top 5 trades
    top5 = sorted(ops, key=lambda x: -x["gain_pct"])[:5]

    lines.append(f"  {'─'*68}")
    lines.append(f"  {sym}")
    lines.append(f"  {'─'*68}")
    lines.append(f"    Trades found      : {len(ops):,}")
    lines.append(f"    Total profit      : ${total_p:,.2f}  (on ${INVEST} each)")
    lines.append(f"    Avg gain/trade    : {sum(gains)/len(gains):.2f}%")
    lines.append(f"    Best single trade : {max(gains):.2f}%  = ${max(profits):.2f}")
    lines.append(f"    Worst (smallest)  : {min(gains):.2f}%  = ${min(profits):.2f}")
    lines.append(f"    Avg hold time     : {sum(holds)/len(holds):.0f} min  "
                 f"({sum(holds)/len(holds)/60:.1f} hrs)")
    lines.append(f"    Max hold time     : {max(holds):,} min ({max(holds)/60:.1f} hrs)")
    lines.append(f"")
    lines.append(f"    Top 5 trades:")
    for o in top5:
        lines.append(f"      buy {o['buy_ts']}  @ ${o['buy_price']:.5f}")
        lines.append(f"      sel {o['sell_ts']} @ ${o['sell_price']:.5f}  "
                     f"→ +{o['gain_pct']:.2f}% = ${o['profit_usd']:.2f}  "
                     f"({o['hold_mins']} min)")
        lines.append("")

lines.append(f"  {'─'*68}")
lines.append(f"  GRAND TOTAL across all tokens: ${grand_total:,.2f}")
lines.append(f"  (if you had perfect hindsight on every dip+peak in 20 days)")
lines.append("=" * 72)

report = "\n".join(lines)
print()
print(report)

stat_path = os.path.join(DATA_DIR, "opportunities_summary.txt")
with open(stat_path, "w") as f:
    f.write(report + "\n")

print(f"\n✅  Saved:")
print(f"    {all_csv}")
print(f"    {stat_path}")
