"""
synthesizer.py — LangGraph node: synthesize
============================================
WHAT IT DOES (step by step):
  1. Collects all tool_results from state (rag_*, signal_*, portfolio)
  2. Merges all RAG chunks into a single list (de-duplicated by text)
  3. Determines intent-specific PromptBuilder config
  4. Builds structured prompt via PromptBuilder
  5. Appends portfolio data (balance, positions, affordability) as plain text
     block when portfolio data is present
  6. Calls Gemini 2.5 Flash for final synthesis (max_output_tokens=512)
  7. Returns state with answer + sources

The synthesizer never calls ChromaDB — it only combines what tools already fetched.
"""

from pathlib import Path
import sys

_HERE = Path(__file__).resolve().parent
_BOT  = _HERE.parent.parent
if str(_BOT) not in sys.path:
    sys.path.insert(0, str(_BOT))


# Intent → PromptBuilder config
_INTENT_CONFIGS = {
    "history": {
        "role":               "crypto trading historian for SimpleBot",
        "verdict_options":    ["ACTIVE", "QUIET", "UNKNOWN"],
        "max_sentences":      4,
        "require_confidence": False,
    },
    "trade_lookup": {
        "role":               "trade decision analyst for SimpleBot",
        "verdict_options":    ["BOUGHT", "SOLD", "SKIPPED", "HELD", "UNKNOWN"],
        "max_sentences":      4,
        "require_confidence": True,
    },
    "buy_signal": {
        "role":               "crypto buy signal analyst for SimpleBot",
        "verdict_options":    ["BUY", "WAIT", "AVOID", "UNKNOWN"],
        "max_sentences":      3,
        "require_confidence": True,
    },
    "portfolio": {
        "role":               "portfolio manager for SimpleBot",
        "verdict_options":    ["PROFITABLE", "AT_LOSS", "NEUTRAL", "UNKNOWN"],
        "max_sentences":      4,
        "require_confidence": False,
    },
}


def synthesize(state: dict) -> dict:
    """
    LangGraph node — synthesize.

    Input state keys used:  tool_results, intent, question, tokens, confidence
    Output state keys set:  answer, sources
    """
    from llm.llm_analyst import _load_cfg, _get_genai
    from llm.tuning.prompt_builder import PromptBuilder
    from google.genai import types as gtypes

    tool_results = state.get("tool_results") or {}
    intent       = state.get("intent", "history")
    question     = state.get("question", "")
    tokens       = state.get("tokens") or []
    confidence   = state.get("confidence", "LOW")

    # ── 1. Collect + deduplicate RAG chunks ───────────────────────────────────
    all_chunks   = []
    seen_texts   = set()
    sources      = []

    for key, val in tool_results.items():
        if not isinstance(val, dict):
            continue
        chunks = val.get("chunks", [])
        for c in chunks:
            txt = c.get("text", "")
            if txt and txt not in seen_texts:
                seen_texts.add(txt)
                all_chunks.append(c)
                src  = c.get("meta", {}).get("source", "?")
                dt   = c.get("meta", {}).get("date", "")
                tag  = f"{src}/{dt}" if dt else src
                if tag not in sources:
                    sources.append(tag)

    # Sort chunks by similarity desc
    all_chunks.sort(key=lambda c: c.get("similarity", 0), reverse=True)
    top_chunks = all_chunks[:12]   # cap at 12 for prompt length

    # ── 2. Build structured prompt ────────────────────────────────────────────
    action_filter = state.get("action_filter")
    # If user asked about a specific action, use trade_lookup config (BOUGHT/HELD/SKIPPED/UNKNOWN)
    effective_intent = "trade_lookup" if action_filter else intent
    cfg_kw  = _INTENT_CONFIGS.get(effective_intent, _INTENT_CONFIGS["history"])
    builder = PromptBuilder(**cfg_kw)
    # Inject action context so Gemini knows what it's looking for
    q = question
    if action_filter:
        q = (f"{question}  [Looking for: {action_filter} actions. "
             f"If only HOLD/SKIP decisions found, report HELD or SKIPPED.]")
    prompt  = builder.build(top_chunks, q)

    # ── 3. Append portfolio block if present ──────────────────────────────────
    if "portfolio" in tool_results:
        p    = tool_results["portfolio"]
        pf   = _format_portfolio(p)
        prompt += f"\n\nPORTFOLIO DATA (direct from bot_state.json):\n{pf}"

    # ── 4. Confidence warning ─────────────────────────────────────────────────
    if confidence in ("LOW", "INSUFFICIENT"):
        prompt += (
            f"\n\nNOTE: RAG confidence = {confidence}. "
            "Limited context found — answer may be incomplete. State this clearly."
        )

    # ── 5. Gemini call ────────────────────────────────────────────────────────
    try:
        cfg    = _load_cfg()
        client = _get_genai(cfg)
        response = client.models.generate_content(
            model="gemini-3.8-flash",
            contents=prompt,
            config=gtypes.GenerateContentConfig(
                temperature=0.2,
                max_output_tokens=512,
            ),
        )
        answer = (response.text or "").strip()
    except Exception as e:
        answer = f"[synthesizer error] {e}"

    print(f"[synthesizer] intent={intent} chunks={len(top_chunks)} confidence={confidence}")
    print(f"[synthesizer] answer[:120]={answer[:120]!r}")

    return {
        "answer":  answer,
        "sources": sources[:10],
    }


def _format_portfolio(p: dict) -> str:
    """Format portfolio data dict as readable text for prompt."""
    if "error" in p:
        return f"Error: {p['error']}"

    lines = [
        f"USD Balance: ${p.get('usd_balance', 0):.2f}",
        f"Total Account Value: ${p.get('total_value', 0):.2f}",
        f"Open Positions ({p.get('position_count', 0)}):",
    ]
    for pos in p.get("open_positions", []):
        lines.append(
            f"  {pos['sym']}: qty={pos['qty']} @ ${pos['price']:.4f} "
            f"(bought @ ${pos['buy_price']:.4f}, value=${pos['value']:.2f}, pnl={pos['pnl_pct']:+.2f}%)"
        )

    affordability = p.get("affordability", {})
    if affordability:
        lines.append("Affordability:")
        for sym, af in affordability.items():
            lines.append(
                f"  {sym}: price=${af['current_price']:.4f}, "
                f"can buy {af['affordable_qty']} units (~${af['affordable_usd']:.2f})"
            )

    return "\n".join(lines)
