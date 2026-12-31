"""
signal_tool.py — LangGraph tool node: run_signal_for_token
===========================================================
WHAT IT DOES (step by step):
  1. Receives state + the specific token this fan-out instance handles
  2. Queries ChromaDB for source=market_signals chunks for that TOKEN
  3. Applies last 2-hour recency filter (market signals are very time-sensitive)
  4. Returns structured signal summary: {bullish, bearish, latest_score, chunks}
  5. Stores under tool_results["signal_{TOKEN}"] in state

Used for buy_signal intent alongside rag_tool — gives real-time signal context.
Signal chunks contain: rsi, momentum, btc_drop_1h, fear_greed, skip_reason, etc.
"""

from pathlib import Path
import sys

_HERE = Path(__file__).resolve().parent
_BOT  = _HERE.parent.parent.parent
if str(_BOT) not in sys.path:
    sys.path.insert(0, str(_BOT))


def run_signal_for_token(state: dict, token: str | None = None) -> dict:
    """
    LangGraph tool node — run_signal_for_token.

    Input state keys used:  question, tool_results
    Output state keys set:  tool_results (merges signal key)
    """
    from llm.llm_analyst import _load_cfg, _get_collection, _embed_query

    question = state.get("question", "")
    search_q = f"market signal buy now {token}" if token else f"market signal {question}"

    # ── 1. Embed ──────────────────────────────────────────────────────────────
    try:
        query_vec = _embed_query(search_q)
    except Exception as e:
        print(f"[signal_tool/{token}] embed error: {e}")
        return _store(state, token, [])

    # ── 2. ChromaDB query — source=market_signals + token filter ──────────────
    try:
        cfg        = _load_cfg()
        collection = _get_collection(cfg)
        n_stored   = collection.count()
        if n_stored == 0:
            return _store(state, token, [])

        # Filter by source=market_signals and optionally token
        where_conditions = [{"source": {"$eq": "market_signals"}}]
        if token:
            where_conditions.append({"token": {"$eq": token}})

        where = {"$and": where_conditions} if len(where_conditions) > 1 else where_conditions[0]

        hits = collection.query(
            query_embeddings=[query_vec],
            n_results=min(8, n_stored),
            include=["documents", "metadatas", "distances"],
            where=where,
        )
    except Exception as e:
        print(f"[signal_tool/{token}] chromadb error: {e}")
        return _store(state, token, [])

    # ── 3. Build chunks + apply 2h recency filter ─────────────────────────────
    from llm.tuning.metadata_filter import MetadataFilter
    chunks = []
    for doc, meta, dist in zip(
        hits["documents"][0],
        hits["metadatas"][0],
        hits["distances"][0],
    ):
        chunks.append({
            "text":       doc,
            "meta":       meta,
            "similarity": round(1.0 - float(dist), 4),
        })

    # Market signals are valuable only if fresh (last 2h)
    mf     = MetadataFilter(max_age_hours=2)
    fresh  = mf.filter(chunks)
    # Fall back to last 24h if nothing in last 2h
    if not fresh:
        mf2   = MetadataFilter(max_age_hours=24)
        fresh = mf2.filter(chunks)
        print(f"[signal_tool/{token}] no 2h signals — falling back to 24h ({len(fresh)} chunks)")

    print(f"[signal_tool/{token}] {len(fresh)} signal chunks")
    return _store(state, token, fresh)


def _store(state: dict, token: str | None, chunks: list) -> dict:
    key          = f"signal_{token}" if token else "signal"
    tool_results = dict(state.get("tool_results") or {})
    tool_results[key] = {"chunks": chunks, "confidence": "HIGH" if chunks else "INSUFFICIENT"}
    return {"tool_results": tool_results}
