#!/usr/bin/env python3
"""
SimpleBot RAG Indexer — v1.1
Reads bot data sources → chunks → Gemini embeddings → ChromaDB

Run:
  python3 rag_indexer.py          # incremental (only new data since last run)
  python3 rag_indexer.py --full   # wipe and re-index everything

Data sources indexed:
  1. ml_training_data.jsonl  — ML decisions with full indicator snapshot (richest)
  2. hold_samples.jsonl      — HOLD decisions
  3. trade_journal.jsonl     — trade events (BUY/SELL outcomes)
  4. trades.log              — raw log tail (skip reasons, system events)
  5. ml_decisions.db         — SQLite (Mint only, skipped gracefully on Mac)
  6. market_signals.jsonl    — 30-min market snapshots written by bot_server.py (NEW v5.3.0)
"""

import json
import os
import re
import sys
import time
import argparse
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

# ─── optional: pretty progress ────────────────────────────────────────────────
try:
    from tqdm import tqdm
    HAS_TQDM = True
except ImportError:
    HAS_TQDM = False

# ─── config ───────────────────────────────────────────────────────────────────
CONFIG_PATH = Path(__file__).parent / "rag_config.json"

def load_config():
    with open(CONFIG_PATH) as f:
        return json.load(f)

# ─── Gemini embeddings ────────────────────────────────────────────────────────
def get_gemini_client(api_key: str):
    # Ollama local embeddings — no API key needed
    return None

def embed_batch(client, texts: list[str]) -> list[list[float]]:
    """Embed a batch of texts using Ollama nomic-embed-text (768-dim)."""
    import urllib.request, json as _json
    payload = _json.dumps({"model": "nomic-embed-text", "input": texts}).encode()
    req = urllib.request.Request(
        "http://localhost:11434/api/embed",
        data=payload,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = _json.loads(resp.read())
    return data["embeddings"]

# ─── ChromaDB ─────────────────────────────────────────────────────────────────
def get_chroma_collection(chroma_dir: str):
    import chromadb
    client = chromadb.PersistentClient(path=chroma_dir)
    collection = client.get_or_create_collection(
        name="simplebot_rag",
        metadata={"hnsw:space": "cosine"},
    )
    return collection

# ─── state file (incremental indexing) ────────────────────────────────────────
def load_state(state_file: str) -> dict:
    try:
        with open(state_file) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {"last_run": None, "counts": {}}

def save_state(state_file: str, state: dict):
    Path(state_file).parent.mkdir(parents=True, exist_ok=True)
    with open(state_file, "w") as f:
        json.dump(state, f, indent=2, default=str)

# ═══════════════════════════════════════════════════════════════════════════════
#  CHUNKERS — one per data source
#  Each returns: list of (id, text, metadata) tuples
# ═══════════════════════════════════════════════════════════════════════════════

def chunk_ml_training(bot_dir: str, days_back: int, since_dt: datetime | None) -> list[tuple]:
    """
    ml_training_data.jsonl → richest source.
    Each row becomes a natural-language sentence capturing the full decision context.

    Example chunk:
      "ATOM SKIP 2026-09-15 23:42: score_gate. score=34 rsi=67.2 macd_hist=-0.021
       btc_drop=-2.1% fg=35(Fear) floor=52 ema_cross=bearish bb_pct=0.82"
    """
    path = Path(bot_dir) / "datastore" / "training" / "ml_training_data.jsonl"
    if not path.exists():
        print(f"  [skip] {path} not found")
        return []

    cutoff = datetime.now() - timedelta(days=days_back)
    chunks = []
    seen = set()

    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue

            ts_str = row.get("ts", "")
            try:
                ts = datetime.fromisoformat(ts_str)
            except (ValueError, TypeError):
                continue

            if ts < cutoff:
                continue
            if since_dt and ts <= since_dt:
                continue

            sym    = row.get("symbol", "?")
            dec    = row.get("decision", "?").upper()
            reason = row.get("reason", "")
            score  = row.get("score", "")
            rsi    = row.get("rsi", "")
            macd_h = row.get("macd_hist", "")
            btc_d  = row.get("btc_drop_pct", "")
            fg_val = row.get("fg_value", "")
            fg_lbl = row.get("fg_label", "")
            ema_x  = row.get("ema_cross", "")
            bb_pct = row.get("bb_pct", "")
            stoch  = row.get("stoch_rsi", "")
            vwap   = row.get("vwap_pct", "")
            outcome= row.get("outcome_label", "")
            market = row.get("market", "")

            # build natural-language text
            parts = [f"{sym} {dec} {ts_str[:16]}: {reason}."]
            if score != "":   parts.append(f"score={score}")
            if rsi != "":     parts.append(f"rsi={round(float(rsi),1) if rsi else ''}")
            if macd_h != "":  parts.append(f"macd_hist={round(float(macd_h),4) if macd_h else ''}")
            if btc_d != "":   parts.append(f"btc_drop={btc_d}%")
            if fg_val != "":  parts.append(f"fg={fg_val}({fg_lbl})")
            if ema_x:         parts.append(f"ema={ema_x}")
            if bb_pct != "":  parts.append(f"bb_pct={round(float(bb_pct),2) if bb_pct else ''}")
            if stoch != "":   parts.append(f"stoch_rsi={round(float(stoch),2) if stoch else ''}")
            if vwap != "":    parts.append(f"vwap={round(float(vwap),3) if vwap else ''}")
            if market:        parts.append(f"market={market}")
            if outcome:       parts.append(f"outcome={outcome}")

            text = " ".join(str(p) for p in parts)
            ts_unix = int(ts.timestamp())
            chunk_id = f"ml_{sym.lower()}_{ts_unix}"

            if chunk_id in seen:
                continue
            seen.add(chunk_id)

            meta = {
                "sym":    sym,
                "token":  sym,
                "date":   ts_str[:10],
                "type":   dec,
                "source": "ml_training",
                "reason": reason,
            }
            chunks.append((chunk_id, text, meta))

    print(f"  ml_training:   {len(chunks):,} chunks")
    return chunks


def chunk_hold_samples(bot_dir: str, days_back: int, since_dt: datetime | None) -> list[tuple]:
    """
    hold_samples.jsonl — same structure as ml_training but decision=HOLD only.
    """
    path = Path(bot_dir) / "datastore" / "training" / "hold_samples.jsonl"
    if not path.exists():
        print(f"  [skip] {path} not found")
        return []

    cutoff = datetime.now() - timedelta(days=days_back)
    chunks = []
    seen = set()

    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue

            ts_str = row.get("ts", "")
            try:
                ts = datetime.fromisoformat(ts_str)
            except (ValueError, TypeError):
                continue

            if ts < cutoff:
                continue
            if since_dt and ts <= since_dt:
                continue

            sym    = row.get("symbol", "?")
            reason = row.get("reason", "")
            score  = row.get("score", "")
            rsi    = row.get("rsi", "")
            btc_d  = row.get("btc_drop_pct", "")

            parts = [f"{sym} HOLD {ts_str[:16]}: {reason}."]
            if score != "": parts.append(f"score={score}")
            if rsi != "":   parts.append(f"rsi={round(float(rsi),1) if rsi else ''}")
            if btc_d != "": parts.append(f"btc_drop={btc_d}%")

            text = " ".join(str(p) for p in parts)
            ts_unix = int(ts.timestamp())
            chunk_id = f"hold_{sym.lower()}_{ts_unix}"

            if chunk_id in seen:
                continue
            seen.add(chunk_id)

            meta = {
                "sym":    sym,
                "token":  sym,
                "date":   ts_str[:10],
                "type":   "HOLD",
                "source": "hold_samples",
                "reason": reason,
            }
            chunks.append((chunk_id, text, meta))

    print(f"  hold_samples:  {len(chunks):,} chunks")
    return chunks


def chunk_trade_journal(bot_dir: str, since_dt: datetime | None) -> list[tuple]:
    """
    trade_journal.jsonl — trade events (BUY/SELL/MANUAL_SELL etc).

    Example chunk:
      "THETA MANUAL_SELL 2026-08-30 12:36: price=2.50 qty=50 proceeds=125.00 profit=+25.00"
    """
    path = Path(bot_dir) / "datastore" / "trades" / "trade_journal.jsonl"
    if not path.exists():
        print(f"  [skip] {path} not found")
        return []

    chunks = []
    seen = set()

    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue

            ts_str = row.get("ts", "")
            try:
                ts = datetime.fromisoformat(ts_str)
            except (ValueError, TypeError):
                continue

            if since_dt and ts <= since_dt:
                continue

            sym     = row.get("sym", "?")
            ev_type = row.get("type", "?").upper()
            price   = row.get("price", "")
            qty     = row.get("qty", "")
            proceeds= row.get("proceeds", "")
            profit  = row.get("profit", "")
            reason  = row.get("reason", "")

            profit_str = ""
            if profit != "" and profit is not None:
                pf = float(profit)
                profit_str = f"profit={'+' if pf >= 0 else ''}{pf:.2f}"

            parts = [f"{sym} {ev_type} {ts_str[:16]}:"]
            if price != "":    parts.append(f"price={float(price):.4f}")
            if qty != "":      parts.append(f"qty={qty}")
            if proceeds != "": parts.append(f"proceeds={float(proceeds):.2f}")
            if profit_str:     parts.append(profit_str)
            if reason:         parts.append(f"reason={reason}")

            text = " ".join(str(p) for p in parts)
            ts_unix = int(ts.timestamp())
            chunk_id = f"journal_{sym.lower()}_{ev_type.lower()}_{ts_unix}"

            if chunk_id in seen:
                continue
            seen.add(chunk_id)

            meta = {
                "sym":    sym,
                "token":  sym,
                "date":   ts_str[:10],
                "type":   ev_type,
                "source": "trade_journal",
                "reason": reason or ev_type,
            }
            chunks.append((chunk_id, text, meta))

    print(f"  trade_journal: {len(chunks):,} chunks")
    return chunks


def chunk_trades_log(bot_dir: str, tail_lines: int, since_dt: datetime | None) -> list[tuple]:
    """
    trades.log — raw log file.  We read the last `tail_lines` lines and extract
    lines that contain decision keywords.  Each becomes a chunk.

    Example chunk:
      "LOG 2026-09-15 23:42:15 ATOM: SKIP score_gate (score=34 < floor=52)"
    """
    path = Path(bot_dir) / "datastore" / "trades" / "trades.log"
    if not path.exists():
        print(f"  [skip] {path} not found")
        return []

    KEYWORDS = {"SKIP", "BUY", "SELL", "HOLD", "ERROR", "CRASH", "WARNING",
                "stoploss", "score_gate", "fee_guard", "cooldown", "btc_drop"}
    # Words that look like tokens but are log metadata — exclude from sym detection
    LOG_META_WORDS = {"INFO", "DEBUG", "WARN", "CRITICAL", "LOG", "SYSTEM",
                      "TRUE", "FALSE", "NONE", "NULL"}

    # read tail efficiently
    with open(path, "rb") as f:
        # seek to roughly the last N lines
        f.seek(0, 2)
        file_size = f.tell()
        # estimate ~120 bytes/line
        seek_pos = max(0, file_size - tail_lines * 120)
        f.seek(seek_pos)
        raw = f.read().decode("utf-8", errors="replace")

    lines = raw.splitlines()
    # drop first (likely partial) line if we sought mid-file
    if seek_pos > 0:
        lines = lines[1:]

    chunks = []
    seen = set()

    for line in lines:
        line = line.strip()
        if not any(kw in line for kw in KEYWORDS):
            continue

        # try to parse a timestamp — handles both:
        #   "2026-09-15 23:42:15 ..."        (bare)
        #   "[2026-09-15 23:42:15] ..."      (bracketed, common log format)
        ts = None
        ts_str = ""
        _ts_match = re.search(r'\[?(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\]?', line)
        if _ts_match:
            try:
                ts = datetime.strptime(_ts_match.group(1), "%Y-%m-%d %H:%M:%S")
                ts_str = _ts_match.group(1)
            except ValueError:
                pass

        if since_dt and ts and ts <= since_dt:
            continue

        text = f"LOG {line}"
        # make a deterministic id from content hash
        import hashlib
        chunk_id = "log_" + hashlib.md5(line.encode()).hexdigest()[:16]

        if chunk_id in seen:
            continue
        seen.add(chunk_id)

        # extract symbol/token from line — must be purely alpha, no brackets/punctuation
        sym = "SYSTEM"
        for word in line.split():
            clean = word.strip("[](){}?!.,:")
            if (clean.isalpha() and clean.isupper()
                    and 2 < len(clean) <= 8
                    and clean not in KEYWORDS
                    and clean not in LOG_META_WORDS):
                sym = clean
                break

        meta = {
            "sym":    sym,
            "token":  sym,
            "date":   ts_str[:10] if ts_str else "unknown",
            "type":   "LOG",
            "source": "trades_log",
            "reason": "raw_log",
        }

        chunks.append((chunk_id, text, meta))

    print(f"  trades_log:    {len(chunks):,} chunks (from last {tail_lines:,} lines)")
    return chunks


def chunk_ml_decisions_db(bot_dir: str, since_dt: datetime | None) -> list[tuple]:
    """
    ml_decisions.db — SQLite, Mint only.  Skipped gracefully on Mac.
    Tables: skip_decisions, buy_decisions, sell_decisions, hold_decisions
    """
    path = Path(bot_dir) / "datastore" / "ml_decisions.db"
    if not path.exists():
        print(f"  [skip] ml_decisions.db not found (Mac? run on Mint for this source)")
        return []

    chunks = []
    seen = set()

    try:
        conn = sqlite3.connect(str(path))
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()

        tables = {
            "skip_decisions": "SKIP",
            "buy_decisions":  "BUY",
            "sell_decisions": "SELL",
            "hold_decisions": "HOLD",
        }

        for table, dec in tables.items():
            try:
                cur.execute(f"SELECT * FROM {table} ORDER BY ts DESC LIMIT 50000")
            except sqlite3.OperationalError:
                continue

            for row in cur.fetchall():
                row = dict(row)
                ts_str = row.get("ts", "")
                try:
                    ts = datetime.fromisoformat(ts_str)
                except (ValueError, TypeError):
                    continue

                if since_dt and ts <= since_dt:
                    continue

                sym    = row.get("symbol", row.get("sym", "?"))
                reason = row.get("reason", "")
                score  = row.get("score", "")
                rsi    = row.get("rsi", "")

                parts = [f"{sym} {dec} {ts_str[:16]}: {reason}."]
                if score != "": parts.append(f"score={score}")
                if rsi != "":   parts.append(f"rsi={rsi}")

                text = " ".join(str(p) for p in parts)
                ts_unix = int(ts.timestamp())
                chunk_id = f"mldb_{table[:4]}_{sym.lower()}_{ts_unix}"

                if chunk_id in seen:
                    continue
                seen.add(chunk_id)

                meta = {
                    "sym":    sym,
                    "token":  sym,
                    "date":   ts_str[:10],
                    "type":   dec,
                    "source": "ml_decisions_db",
                    "reason": reason,
                }
                chunks.append((chunk_id, text, meta))

        conn.close()
        print(f"  ml_decisions.db: {len(chunks):,} chunks")

    except Exception as e:
        print(f"  [error] ml_decisions.db: {e}")

    return chunks


def chunk_market_signals(bot_dir: str, since_dt: datetime | None) -> list[tuple]:
    """
    datastore/signals/market_signals.jsonl — 30-min market snapshots.
    Written by bot_server.py write_market_snapshot() every 30 min.

    Example chunk:
      "Market 2026-09-21 03:30: btc_rsi=52.3 fg=38(Fear) momentum=neutral
       btc_drop_1h=-0.4% skip_rate=60.0% top_skip=score_gate positions=2 cash=$184.50"
    """
    path = Path(bot_dir) / "datastore" / "signals" / "market_signals.jsonl"
    if not path.exists():
        print(f"  [skip] {path} not found (bot_server.py hasn't run yet?)")
        return []

    chunks = []
    seen   = set()

    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue

            ts_str = row.get("ts", "")
            try:
                ts = datetime.fromisoformat(ts_str)
            except (ValueError, TypeError):
                continue

            if since_dt and ts <= since_dt:
                continue

            ts_unix = int(ts.timestamp())
            chunk_id = f"sig_{ts_unix}"
            if chunk_id in seen:
                continue
            seen.add(chunk_id)

            # Build natural-language text the LLM can reason over
            btc_rsi  = row.get("btc_rsi", "?")
            fg_val   = row.get("fg_value", "?")
            fg_zone  = row.get("fg_zone", "?")
            momentum = row.get("momentum", "?")
            drop_1h  = row.get("btc_drop_1h", "?")
            skip_r   = row.get("skip_rate_today", "?")
            top_skip = row.get("top_skip_reason", "?")
            n_pos    = row.get("n_positions", "?")
            cash     = row.get("usd_balance", "?")

            date_label = ts_str[:10]
            time_label = ts_str[11:16] if len(ts_str) >= 16 else ""

            text = (
                f"Market {date_label} {time_label}: "
                f"btc_rsi={btc_rsi} "
                f"fg={fg_val}({fg_zone}) "
                f"momentum={momentum} "
                f"btc_drop_1h={drop_1h}% "
                f"skip_rate={skip_r}% "
                f"top_skip={top_skip} "
                f"positions={n_pos} "
                f"cash=${cash}"
            )

            meta = {
                "sym":    "MARKET",
                "token":  "MARKET",
                "date":   date_label,
                "type":   "SIGNAL",
                "source": "market_signals",
                "reason": f"fg={fg_zone} rsi={btc_rsi}",
            }
            chunks.append((chunk_id, text, meta))

    print(f"  market_signals: {len(chunks):,} chunks")
    return chunks


# ═══════════════════════════════════════════════════════════════════════════════
#  UPSERT
# ═══════════════════════════════════════════════════════════════════════════════

def upsert_chunks(collection, genai, chunks: list[tuple], batch_size: int):
    """Embed chunks in batches and upsert into ChromaDB."""
    total = len(chunks)
    if total == 0:
        return 0

    upserted = 0
    iterator = range(0, total, batch_size)
    if HAS_TQDM:
        iterator = tqdm(iterator, desc="  embedding", unit="batch",
                        total=(total + batch_size - 1) // batch_size)

    for i in iterator:
        batch = chunks[i : i + batch_size]
        ids   = [c[0] for c in batch]
        texts = [c[1] for c in batch]
        metas = [c[2] for c in batch]

        # embed with retry
        for attempt in range(3):
            try:
                embeddings = embed_batch(genai, texts)
                break
            except Exception as e:
                if attempt == 2:
                    print(f"\n  [error] embed failed after 3 attempts: {e}")
                    continue
                print(f"\n  [retry] embed attempt {attempt+1} failed: {e}")
                time.sleep(2 ** attempt)

        try:
            collection.upsert(
                ids=ids,
                embeddings=embeddings,
                documents=texts,
                metadatas=metas,
            )
            upserted += len(batch)
        except Exception as e:
            print(f"\n  [error] chroma upsert: {e}")

        # stay within Gemini free tier: 1500 req/day ≈ no burst needed
        time.sleep(0.1)

    return upserted


# ═══════════════════════════════════════════════════════════════════════════════
#  MAIN
# ═══════════════════════════════════════════════════════════════════════════════

def main():
    parser = argparse.ArgumentParser(description="SimpleBot RAG Indexer")
    parser.add_argument("--full",   action="store_true", help="wipe ChromaDB and re-index everything")
    parser.add_argument("--dry-run",action="store_true", help="count chunks without embedding or writing")
    args = parser.parse_args()

    cfg = load_config()

    api_key    = cfg["gemini_api_key"]
    bot_dir    = cfg["bot_dir"]
    chroma_dir = cfg["chroma_dir"]
    state_file = cfg["index"]["state_file"]
    tail_lines = cfg["index"]["trades_log_tail_lines"]
    days_back  = cfg["index"]["ml_training_days_back"]
    batch_size = cfg["index"]["embedding_batch_size"]

    if api_key == "PASTE_YOUR_GEMINI_KEY_HERE":
        print("ERROR: Set gemini_api_key in rag_config.json first.")
        sys.exit(1)

    # ── state ──────────────────────────────────────────────────────────────────
    state = load_state(state_file)
    since_dt = None

    if args.full:
        print("─── FULL RE-INDEX: wiping ChromaDB ─────────────────────────────")
        import chromadb
        client = chromadb.PersistentClient(path=chroma_dir)
        try:
            client.delete_collection("simplebot_rag")
        except Exception:
            pass
        state = {"last_run": None, "counts": {}}
    else:
        if state["last_run"]:
            since_dt = datetime.fromisoformat(state["last_run"])
            print(f"─── INCREMENTAL (since {state['last_run'][:19]}) ─────────────────────")
        else:
            print("─── FIRST RUN (no prior state, indexing everything) ─────────────")

    run_start = datetime.now()

    # ── gather chunks ──────────────────────────────────────────────────────────
    print("\nGathering chunks from data sources:")
    all_chunks: list[tuple] = []
    all_chunks += chunk_ml_training(bot_dir, days_back, since_dt)
    all_chunks += chunk_hold_samples(bot_dir, days_back, since_dt)
    all_chunks += chunk_trade_journal(bot_dir, since_dt)
    all_chunks += chunk_trades_log(bot_dir, tail_lines, since_dt)
    all_chunks += chunk_ml_decisions_db(bot_dir, since_dt)
    all_chunks += chunk_market_signals(bot_dir, since_dt)

    print(f"\nTotal chunks to index: {len(all_chunks):,}")

    if args.dry_run:
        print("\n[dry-run] Skipping embed + upsert.")
        print("\nSample chunks:")
        for chunk in all_chunks[:5]:
            print(f"  id:   {chunk[0]}")
            print(f"  text: {chunk[1][:120]}")
            print(f"  meta: {chunk[2]}")
            print()
        return

    if len(all_chunks) == 0:
        print("Nothing new to index.")
        return

    # ── connect ────────────────────────────────────────────────────────────────
    print("\nConnecting to Gemini + ChromaDB…")
    genai = get_gemini_client(api_key)
    Path(chroma_dir).mkdir(parents=True, exist_ok=True)
    collection = get_chroma_collection(chroma_dir)
    print(f"ChromaDB: {collection.count():,} chunks already stored")

    # ── embed + upsert ─────────────────────────────────────────────────────────
    print(f"\nEmbedding + upserting {len(all_chunks):,} chunks (batch={batch_size})…")
    n = upsert_chunks(collection, genai, all_chunks, batch_size)

    # ── final state ────────────────────────────────────────────────────────────
    state["last_run"] = run_start.isoformat()
    state["counts"] = state.get("counts", {})
    state["counts"]["total_in_db"] = collection.count()
    state["counts"]["last_indexed"] = n
    save_state(state_file, state)

    elapsed = (datetime.now() - run_start).total_seconds()
    print(f"\n✓ Done in {elapsed:.1f}s — {n:,} upserted, {collection.count():,} total in ChromaDB")


if __name__ == "__main__":
    main()
