#!/usr/bin/env python3
"""
llm_analyst.py — SimpleBot LLM Analyst (RAG-backed)
====================================================
Two tools, both backed by ChromaDB vector search + Gemini 2.5 Flash:

  market_sentiment() → {verdict: GOOD|OK|PANIC, reasoning, sources, cached_at, cache_ttl_sec}
  model_health()     → {verdict: HEALTHY|DEGRADED|BROKEN, reasoning, sources, cached_at, cache_ttl_sec}

Cached results: market_sentiment = 10 min, model_health = 30 min.

Tuning modules wired in:
  - ThresholdFilter: drops low-similarity chunks, assigns confidence
  - MetadataFilter:  drops stale chunks (>48h old for sentiment, >72h for health)
  - PromptBuilder:   structured prompt with verdict/confidence format

Requires:
  - GEMINI_API_KEY env var set
  - ChromaDB populated by: python3 llm/rag/rag_indexer.py --full

v5.4.1
"""

import json
import time
from pathlib import Path

# ── Config ────────────────────────────────────────────────────────────────────
_HERE       = Path(__file__).parent          # bot/llm/
_BOT_DIR    = _HERE.parent                   # bot/
_RAG_CONFIG = _HERE / "rag" / "rag_config.json"   # bot/llm/rag/rag_config.json

def _load_cfg() -> dict:
    import os
    with open(_RAG_CONFIG) as f:
        cfg = json.load(f)
    # env var overrides config file key
    env_key = os.environ.get("GEMINI_API_KEY", "")
    if env_key:
        cfg["gemini_api_key"] = env_key
    return cfg

# ── Module-level singletons (lazy-initialised) ────────────────────────────────
_collection = None
_genai      = None

# ── Cache ─────────────────────────────────────────────────────────────────────
_sentiment_cache: dict = {}   # {"result": ..., "expires_at": float}
_health_cache:    dict = {}

SENTIMENT_TTL = 600    # 10 min
HEALTH_TTL    = 1800   # 30 min


def _get_collection(cfg: dict):
    """Lazy-initialise ChromaDB persistent client + collection."""
    global _collection
    if _collection is None:
        import chromadb
        client = chromadb.PersistentClient(path=cfg["chroma_dir"])
        _collection = client.get_or_create_collection(
            name="simplebot_rag",
            metadata={"hnsw:space": "cosine"},
        )
    return _collection


def _get_genai(cfg: dict):
    """Lazy-initialise Gemini client for LLM generation (embeddings via Ollama)."""
    global _genai
    if _genai is None:
        from google import genai
        _genai = genai.Client(api_key=cfg["gemini_api_key"])
    return _genai

def _embed_query(question: str) -> list[float]:
    """Embed query using Ollama nomic-embed-text (local, no quota)."""
    import urllib.request, json as _json
    payload = _json.dumps({"model": "nomic-embed-text", "input": [question]}).encode()
    req = urllib.request.Request(
        "http://localhost:11434/api/embed",
        data=payload,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = _json.loads(resp.read())
    return data["embeddings"][0]


# ══════════════════════════════════════════════════════════════════════════════
#  Core RAG helpers
# ══════════════════════════════════════════════════════════════════════════════

def _query_rag(question: str, top_k: int = 8) -> list[dict]:
    """
    Embed question with nomic-embed-text, then cosine-search ChromaDB.
    Returns list of {text, meta, similarity} dicts.
    """
    cfg        = _load_cfg()
    collection = _get_collection(cfg)

    n_stored = collection.count()
    if n_stored == 0:
        return []

    query_vec = _embed_query(question)

    hits = collection.query(
        query_embeddings=[query_vec],
        n_results=min(top_k, n_stored),
        include=["documents", "metadatas", "distances"],
    )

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
    return chunks


def _parse_verdict(text: str, allowed: list[str]) -> tuple[str, str]:
    """
    Parse 'VERDICT: reasoning' from model output.
    Returns (verdict, reasoning).
    Falls back to (allowed[0], full_text) if no match found.
    """
    text = (text or "").strip()
    upper = text.upper()
    for v in allowed:
        if upper.startswith(v):
            reasoning = text[len(v):].lstrip(":– ").strip()
            return v, reasoning
    # soft match: any word in response matching a verdict
    for word in upper.split():
        for v in allowed:
            if word.startswith(v):
                return v, text
    return allowed[0], text


# ══════════════════════════════════════════════════════════════════════════════
#  Public tools
# ══════════════════════════════════════════════════════════════════════════════

def market_sentiment() -> dict:
    """
    RAG-backed market sentiment analysis.

    Uses ThresholdFilter + MetadataFilter (48h window) + PromptBuilder.
    Verdicts: GOOD | OK | PANIC
    Cache: 10 minutes (SENTIMENT_TTL)
    """
    from llm.tuning.threshold_filter import ThresholdFilter
    from llm.tuning.metadata_filter import MetadataFilter
    from llm.tuning.prompt_builder import PromptBuilder

    global _sentiment_cache
    now = time.time()
    if _sentiment_cache and _sentiment_cache.get("expires_at", 0) > now:
        r = dict(_sentiment_cache["result"])
        r["from_cache"] = True
        return r

    question = (
        "Based on recent market signals, BTC RSI, Fear & Greed index, "
        "momentum, btc_drop_1h, and skip patterns, what is the current market "
        "sentiment? Is it a good time to enter new positions? "
        "Allowed verdicts: GOOD, OK, PANIC."
    )

    raw_chunks = _query_rag(question, top_k=8)

    # MetadataFilter: keep only last 48h, market_signals source preferred
    mf     = MetadataFilter(max_age_hours=48)
    chunks = mf.filter(raw_chunks)
    if not chunks:
        chunks = raw_chunks   # fall back if filter too aggressive

    # ThresholdFilter: drop low-similarity, get confidence
    tf                           = ThresholdFilter(min_similarity=0.70)
    filtered, confidence, avg_sim = tf.filter(chunks)
    if not filtered:
        filtered = chunks[:4]  # always pass something to LLM

    # PromptBuilder: structured prompt
    builder = PromptBuilder(
        role="crypto market analyst",
        verdict_options=["GOOD", "OK", "PANIC"],
        max_sentences=2,
        require_confidence=True,
        recency_warning_hours=2,
        min_chunks_for_verdict=3,
    )
    prompt = builder.build(filtered, question)

    cfg    = _load_cfg()
    client = _get_genai(cfg)
    from google.genai import types as gtypes
    response = client.models.generate_content(
        model="gemini-3.8-flash",
        contents=prompt,
        config=gtypes.GenerateContentConfig(temperature=0.2, max_output_tokens=512),
    )
    raw = response.text or ""

    verdict, reasoning = _parse_verdict(raw, ["GOOD", "OK", "PANIC"])
    source_tags = [
        f"{c['meta'].get('source','?')}/{c['meta'].get('date','')}"
        for c in filtered
    ]

    result = {
        "verdict":       verdict,
        "reasoning":     reasoning,
        "confidence":    confidence,
        "avg_similarity":avg_sim,
        "sources":       source_tags,
        "cached_at":     int(now),
        "cache_ttl_sec": SENTIMENT_TTL,
        "from_cache":    False,
    }
    _sentiment_cache = {"result": result, "expires_at": now + SENTIMENT_TTL}
    return result


def model_health() -> dict:
    """
    RAG-backed ML model health analysis.

    Uses ThresholdFilter + MetadataFilter (72h window) + PromptBuilder.
    Verdicts: HEALTHY | DEGRADED | BROKEN
    Cache: 30 minutes (HEALTH_TTL)
    """
    from llm.tuning.threshold_filter import ThresholdFilter
    from llm.tuning.metadata_filter import MetadataFilter
    from llm.tuning.prompt_builder import PromptBuilder

    global _health_cache
    now = time.time()
    if _health_cache and _health_cache.get("expires_at", 0) > now:
        r = dict(_health_cache["result"])
        r["from_cache"] = True
        return r

    question = (
        "Based on recent trade outcomes, buy quality labels (great/good/slow/late/loss), "
        "ML vote patterns (pr_vote, exp_vote, rule_vote), and skip rates, "
        "how healthy are the ML models? Are they making accurate predictions? "
        "Allowed verdicts: HEALTHY, DEGRADED, BROKEN."
    )

    raw_chunks = _query_rag(question, top_k=8)

    # MetadataFilter: 72h window for model health (needs more history)
    mf     = MetadataFilter(max_age_hours=72)
    chunks = mf.filter(raw_chunks)
    if not chunks:
        chunks = raw_chunks

    # ThresholdFilter
    tf                           = ThresholdFilter(min_similarity=0.70)
    filtered, confidence, avg_sim = tf.filter(chunks)
    if not filtered:
        filtered = chunks[:4]

    # PromptBuilder
    builder = PromptBuilder(
        role="ML model health analyst",
        verdict_options=["HEALTHY", "DEGRADED", "BROKEN"],
        max_sentences=2,
        require_confidence=True,
        recency_warning_hours=6,
        min_chunks_for_verdict=3,
    )
    prompt = builder.build(filtered, question)

    cfg    = _load_cfg()
    client = _get_genai(cfg)
    from google.genai import types as gtypes
    response = client.models.generate_content(
        model="gemini-3.8-flash",
        contents=prompt,
        config=gtypes.GenerateContentConfig(temperature=0.2, max_output_tokens=512),
    )
    raw = response.text or ""

    verdict, reasoning = _parse_verdict(raw, ["HEALTHY", "DEGRADED", "BROKEN"])
    source_tags = [
        f"{c['meta'].get('source','?')}/{c['meta'].get('date','')}"
        for c in filtered
    ]

    result = {
        "verdict":       verdict,
        "reasoning":     reasoning,
        "confidence":    confidence,
        "avg_similarity":avg_sim,
        "sources":       source_tags,
        "cached_at":     int(now),
        "cache_ttl_sec": HEALTH_TTL,
        "from_cache":    False,
    }
    _health_cache = {"result": result, "expires_at": now + HEALTH_TTL}
    return result


# ── Quick smoke test ──────────────────────────────────────────────────────────
if __name__ == "__main__":
    import sys
    print("SimpleBot LLM Analyst — smoke test")
    print("=" * 50)

    try:
        cfg = _load_cfg()
        if cfg.get("gemini_api_key", "").startswith("PASTE_") or not cfg.get("gemini_api_key"):
            print("ERROR: Set GEMINI_API_KEY env var or gemini_api_key in rag_config.json.")
            sys.exit(1)
    except FileNotFoundError:
        print(f"ERROR: {_RAG_CONFIG} not found.")
        sys.exit(1)

    print("\n[market_sentiment]")
    try:
        s = market_sentiment()
        print(f"  verdict:    {s['verdict']}")
        print(f"  confidence: {s.get('confidence', '?')}")
        print(f"  reasoning:  {s['reasoning']}")
        print(f"  sources:    {s['sources'][:3]}")
    except Exception as e:
        print(f"  ERROR: {e}")

    print("\n[model_health]")
    try:
        h = model_health()
        print(f"  verdict:    {h['verdict']}")
        print(f"  confidence: {h.get('confidence', '?')}")
        print(f"  reasoning:  {h['reasoning']}")
        print(f"  sources:    {h['sources'][:3]}")
    except Exception as e:
        print(f"  ERROR: {e}")
