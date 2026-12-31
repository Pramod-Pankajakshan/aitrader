#!/usr/bin/env python3
"""
label_trades.py — Backfill outcome labels into ml_training_data.jsonl
═══════════════════════════════════════════════════════════════════════
Pairs BUY→SELL events from trade_journal.jsonl and uses the real profit
to label the corresponding decision rows in ml_training_data.jsonl.

Labeling logic (per completed trade):
  outcome_pct   = actual % gain on the trade (e.g. 0.43)
  outcome_label = 1  if outcome_pct >= WIN_THRESHOLD   (good trade — hold was right)
                = 0  if outcome_pct <  WIN_THRESHOLD   (bad/tiny trade — exit was right)

WIN_THRESHOLD default = 0.30% (covers fees, meaningful gain).
Adjust with --win-threshold=0.5

Usage:
    python3 label_trades.py                 # dry-run: show what would be labeled
    python3 label_trades.py --apply         # actually write the labels
    python3 label_trades.py --apply --win-threshold=0.5

Paths (relative to this script's directory):
    binance/trade_journal.jsonl    ← source of truth (actual trades)
    binance/ml_training_data.jsonl ← gets outcome_pct + outcome_label filled in

Run this once, then run:  python3 hold_model.py --train
"""

import os
import json
import sys
from datetime import datetime, timezone

# ── Config ─────────────────────────────────────────────────────────────────────
_BOT_DIR    = os.path.dirname(os.path.abspath(__file__))

def _find_file(*candidates):
    """Return first existing path from candidates list."""
    for p in candidates:
        if os.path.exists(p):
            return p
    return candidates[-1]   # return last as default even if missing

# Auto-detect: prefer newer root-level files if present, fall back to binance/ subfolder
JOURNAL   = _find_file(
    os.path.join(_BOT_DIR, "trade_journal (3).jsonl"),
    os.path.join(_BOT_DIR, "trade_journal.jsonl"),
    os.path.join(_BOT_DIR, "binance", "trade_journal.jsonl"),
)
ML_DATA   = _find_file(
    os.path.join(_BOT_DIR, "ml_training_data (3).jsonl"),
    os.path.join(_BOT_DIR, "ml_training_data.jsonl"),
    os.path.join(_BOT_DIR, "binance", "ml_training_data.jsonl"),
)
HOLD_DATA = os.path.join(_BOT_DIR, "data", "hold_samples.jsonl")

WIN_THRESHOLD_DEFAULT = 0.30   # % — minimum gain to count as a WIN

# Match tolerance: decision timestamp must be within this many seconds of
# a trade event to be considered "same trade"
TS_MATCH_WINDOW = 300  # 5 minutes


# ── Helpers ────────────────────────────────────────────────────────────────────
def parse_ts(s):
    """Parse ISO timestamp → seconds since epoch (float). Returns None on failure."""
    if not s:
        return None
    try:
        # Handle both "2026-08-04T00:03:14.761914" and "2026-08-04 00:03:14"
        s = s.replace(" ", "T").split(".")[0]
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return None


def load_jsonl(path):
    rows = []
    if not os.path.exists(path):
        return rows
    with open(path) as f:
        for i, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as e:
                print(f"  ⚠  {os.path.basename(path)} line {i}: {e}")
    return rows


# ── Step 1: Pair BUY→SELL from trade_journal ──────────────────────────────────
def pair_trades(journal_rows):
    """
    Match BUY→SELL pairs per symbol (FIFO).
    Returns list of completed trade dicts:
        {sym, buy_price, sell_price, outcome_pct, profit_usd,
         buy_ts, sell_ts, held_secs}
    """
    pending = {}   # sym → list of BUY events (FIFO queue)
    trades  = []

    for row in sorted(journal_rows, key=lambda r: r.get("ts", "")):
        t   = row.get("type", "").upper()
        sym = row.get("sym", "")
        ts  = row.get("ts", "")

        if t == "BUY":
            pending.setdefault(sym, []).append(row)

        elif t == "SELL" and sym in pending and pending[sym]:
            buy = pending[sym].pop(0)   # FIFO

            buy_price  = float(buy.get("price",  0))
            sell_price = float(row.get("price",  0))

            # Prefer profit already logged (accurate, includes fees)
            profit_usd = row.get("profit")
            if profit_usd is not None:
                profit_usd = float(profit_usd)
                # Derive outcome_pct from profit_usd and buy spend
                spent = float(buy.get("spent", buy_price))  # USD spent
                outcome_pct = (profit_usd / spent * 100) if spent > 0 else 0.0
            else:
                # Fallback: raw price change %
                outcome_pct = (sell_price - buy_price) / buy_price * 100 if buy_price > 0 else 0.0
                profit_usd  = None

            buy_ts_epoch  = parse_ts(buy.get("ts", "")) or 0
            sell_ts_epoch = parse_ts(ts) or 0

            trades.append({
                "sym":         sym,
                "buy_price":   buy_price,
                "sell_price":  sell_price,
                "outcome_pct": round(outcome_pct, 4),
                "profit_usd":  profit_usd,
                "buy_ts":      buy.get("ts", ""),
                "sell_ts":     ts,
                "buy_ts_epoch":  buy_ts_epoch,
                "sell_ts_epoch": sell_ts_epoch,
                "held_secs":   row.get("held_secs",
                               max(0, sell_ts_epoch - buy_ts_epoch)),
                "sell_reason": row.get("reason", ""),
            })

    # Warn about unpaired BUYs (open positions)
    for sym, queue in pending.items():
        if queue:
            print(f"  ℹ  {sym}: {len(queue)} open position(s) — no SELL yet, skipped")

    return trades


# ── Step 2: Match ml_training_data rows to completed trades ───────────────────
def label_ml_rows(ml_rows, trades, win_threshold):
    """
    Labels ml_training_data rows using three matching strategies:

    BUY decisions   → timestamp within TS_MATCH_WINDOW of trade's buy_ts
    SELL decisions  → timestamp within TS_MATCH_WINDOW of trade's sell_ts
    HOLD decisions  → timestamp falls INSIDE the trade's buy→sell window
                      (this covers the 936 HOLD rows logged during active trades)

    Label meaning (hold model perspective):
        1 = HOLD was correct  (trade was profitable — staying in was right)
        0 = EXIT was correct  (trade was poor — should have exited sooner)

    Returns (updated_rows, n_labeled, n_already).
    """
    labeled = 0
    already = 0

    # Pre-compute timestamps once
    for row in ml_rows:
        row["_ts_epoch"] = parse_ts(row.get("ts", "")) or 0

    for trade in trades:
        sym           = trade["sym"]
        buy_ts_epoch  = trade["buy_ts_epoch"]
        sell_ts_epoch = trade["sell_ts_epoch"]
        outcome_pct   = trade["outcome_pct"]
        label         = 1 if outcome_pct >= win_threshold else 0
        trade_id      = f"{sym}_{trade['buy_ts'][:19]}"

        for row in ml_rows:
            if row.get("symbol") != sym:
                continue

            # Already labeled — count but don't overwrite
            if row.get("outcome_label") is not None:
                already += 1
                continue

            row_ts   = row["_ts_epoch"]
            decision = row.get("decision", "")

            matched = False

            if decision == "BUY":
                # BUY decision: close in time to when the trade opened
                if abs(row_ts - buy_ts_epoch) <= TS_MATCH_WINDOW:
                    matched = True

            elif decision == "SELL":
                # SELL decision: close in time to when the trade closed
                if sell_ts_epoch > 0 and abs(row_ts - sell_ts_epoch) <= TS_MATCH_WINDOW:
                    matched = True

            elif decision == "HOLD":
                # HOLD decision: logged during an active trade window
                # Use a small buffer (60s) either side to account for clock skew
                if (buy_ts_epoch - 60) <= row_ts <= (sell_ts_epoch + 60):
                    matched = True

            if matched:
                row["outcome_pct"]   = outcome_pct
                row["outcome_label"] = label
                row["trade_id"]      = trade_id
                labeled += 1

    return ml_rows, labeled, already


# ── Step 3 (optional): Also label hold_samples.jsonl ──────────────────────────
def label_hold_samples(hold_rows, trades, win_threshold):
    """
    hold_samples.jsonl has rows with ts (float epoch) and gain_pct.
    Assign label based on the trade that was open at that timestamp.
    """
    labeled = 0
    for trade in trades:
        buy_ts  = trade["buy_ts_epoch"]
        sell_ts = trade["sell_ts_epoch"]
        sym     = trade["sym"]

        for row in hold_rows:
            if row.get("label") is not None:
                continue
            row_ts = float(row.get("ts", 0))
            # If this sample was taken during an open position for this sym
            if buy_ts <= row_ts <= sell_ts:
                # Exit at sell_price was correct (label=0) or not (label=1)
                outcome_pct = trade["outcome_pct"]
                row["label"]   = 1 if outcome_pct >= win_threshold else 0
                row["trade_id"] = f"{sym}_{trade['buy_ts'][:19]}"
                labeled += 1

    return hold_rows, labeled


# ── Main ───────────────────────────────────────────────────────────────────────
def main():
    apply         = "--apply" in sys.argv
    win_threshold = WIN_THRESHOLD_DEFAULT
    for arg in sys.argv:
        if arg.startswith("--win-threshold="):
            try:
                win_threshold = float(arg.split("=", 1)[1])
            except ValueError:
                pass

    print(f"\n{'═'*60}")
    print(f"  label_trades.py")
    print(f"  WIN threshold : {win_threshold}%")
    print(f"  Mode          : {'✅ APPLY (will write files)' if apply else '🔍 DRY-RUN (no writes)'}")
    print(f"{'═'*60}\n")

    # ── Load files ─────────────────────────────────────────────
    if not os.path.exists(JOURNAL):
        print(f"❌ trade_journal not found: {JOURNAL}")
        sys.exit(1)
    if not os.path.exists(ML_DATA):
        print(f"❌ ml_training_data not found: {ML_DATA}")
        sys.exit(1)

    journal_rows = load_jsonl(JOURNAL)
    ml_rows      = load_jsonl(ML_DATA)
    hold_rows    = load_jsonl(HOLD_DATA) if os.path.exists(HOLD_DATA) else []

    print(f"  Loaded {len(journal_rows)} journal events, "
          f"{len(ml_rows)} ML rows, "
          f"{len(hold_rows)} hold samples\n")

    # ── Pair trades ────────────────────────────────────────────
    print("── Step 1: Pair BUY→SELL events ─────────────────────────")
    trades = pair_trades(journal_rows)
    print(f"  {len(trades)} completed trade(s) found\n")

    if not trades:
        print("  ⚠  No completed trades to label. Exiting.")
        sys.exit(0)

    # Show trade summary
    wins  = sum(1 for t in trades if t["outcome_pct"] >= win_threshold)
    loses = len(trades) - wins
    print(f"  {'SYM':<6}  {'BUY TS':<22}  {'SELL TS':<22}  {'GAIN%':>6}  LABEL")
    print(f"  {'─'*6}  {'─'*22}  {'─'*22}  {'─'*6}  {'─'*5}")
    for t in trades:
        lbl = "WIN ✅" if t["outcome_pct"] >= win_threshold else "LOSS ❌"
        print(f"  {t['sym']:<6}  {t['buy_ts'][:22]:<22}  {t['sell_ts'][:22]:<22}  "
              f"{t['outcome_pct']:>6.2f}  {lbl}")
    print(f"\n  Total: {wins} WIN, {loses} LOSS (threshold={win_threshold}%)\n")

    # ── Label ML rows ──────────────────────────────────────────
    print("── Step 2: Label ml_training_data.jsonl ─────────────────")
    ml_rows, n_labeled, n_already = label_ml_rows(ml_rows, trades, win_threshold)
    unlabeled_still = sum(1 for r in ml_rows if r.get("outcome_label") is None)
    print(f"  Newly labeled  : {n_labeled}")
    print(f"  Already had label: {n_already}")
    print(f"  Still unlabeled  : {unlabeled_still} "
          f"(open positions or no match within {TS_MATCH_WINDOW}s)")

    # ── Label hold samples ─────────────────────────────────────
    hold_labeled = 0
    if hold_rows:
        print(f"\n── Step 3: Label hold_samples.jsonl ─────────────────────")
        hold_rows, hold_labeled, _ = label_hold_samples(hold_rows, trades, win_threshold)
        print(f"  Newly labeled  : {hold_labeled}")

    # ── Write ──────────────────────────────────────────────────
    if apply:
        # Strip internal _ts_epoch before writing
        for row in ml_rows:
            row.pop("_ts_epoch", None)

        print(f"\n── Writing files ─────────────────────────────────────────")
        with open(ML_DATA, "w") as f:
            for row in ml_rows:
                f.write(json.dumps(row) + "\n")
        print(f"  ✅ ml_training_data.jsonl  ({len(ml_rows)} rows, {n_labeled} newly labeled)")

        if hold_rows and hold_labeled > 0:
            with open(HOLD_DATA, "w") as f:
                for row in hold_rows:
                    f.write(json.dumps(row) + "\n")
            print(f"  ✅ hold_samples.jsonl  ({len(hold_rows)} rows, {hold_labeled} newly labeled)")

        print(f"\n  Next step:  python3 hold_model.py --train")
    else:
        # Clean up before showing dry-run output
        for row in ml_rows:
            row.pop("_ts_epoch", None)
        print(f"\n  👆 Dry-run complete. Add --apply to write the labels.")
        print(f"     Then run: python3 hold_model.py --train")

    print(f"\n{'═'*60}\n")


if __name__ == "__main__":
    main()
