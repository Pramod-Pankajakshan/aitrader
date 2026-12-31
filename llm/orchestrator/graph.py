"""
graph.py — LangGraph StateGraph: SimpleBot orchestrator
========================================================
Build and compile the full graph with:
  - Existing intents:  history / trade_lookup / buy_signal / portfolio
  - Buy-decision loop: init_coin_loop → pick_next_coin ↔ evaluate_coin (ReAct)
  - Inner tool loop:   evaluate_coin ↔ run_eval_tools (ToolNode)

GRAPH STRUCTURE:
  START
    └─ parse_intent
         └─ [_route_after_intent]
              ├─ history / trade_lookup ─→ run_rag_for_token         → feedback_check
              ├─ buy_signal             ─→ run_rag + run_signal      → feedback_check
              ├─ portfolio              ─→ run_portfolio              → feedback_check
              │      feedback_check → [_route_after_feedback]
              │           ├─ HIGH/MEDIUM → synthesize → END
              │           └─ LOW        → fan_out_retry → parse_intent (retry)
              │
              └─ buy_decision ──→ init_coin_loop
                                      └─ pick_next_coin
                                           └─ [_decide_next]  ← THE OUTER LOOP EDGE
                                                ├─ (coins remain) Send(coin_rag + coin_signal)
                                                │      └─ evaluate_coin       ← fan-in from both
                                                │              └─ [eval_tools_condition] ← INNER LOOP EDGE
                                                │                    ├─ tool_calls → run_eval_tools (ToolNode)
                                                │                    │                    └─ evaluate_coin  ↺ loop
                                                │                    └─ verdict   → pick_next_coin  ↺ outer loop
                                                └─ (queue empty) run_portfolio → feedback_check → synthesize → END
"""

from __future__ import annotations

from langgraph.graph import StateGraph, START, END
from langgraph.graph.message import add_messages
from langgraph.types import Send

# State
from llm.orchestrator.state import GraphState

# Existing nodes
from llm.orchestrator.intent_parser                    import parse_intent
from llm.orchestrator.tools.rag_tool                   import run_rag_for_token    as _rag_fn
from llm.orchestrator.tools.signal_tool                import run_signal_for_token as _signal_fn
from llm.orchestrator.tools.portfolio_tool             import run_portfolio
from llm.orchestrator.synthesizer                      import synthesize


# ══════════════════════════════════════════════════════════════════════════════
#  feedback_check + fan_out_retry — inline (no separate feedback.py module)
# ══════════════════════════════════════════════════════════════════════════════

def feedback_check(state: dict) -> dict:
    """Assess tool result quality, set confidence for routing."""
    tool_results = state.get("tool_results") or {}
    retry_count  = state.get("retry_count", 0)
    intent       = state.get("intent", "history")
    if intent in ("portfolio", "buy_decision"):
        return {"confidence": "HIGH", "retry_count": retry_count}
    total_chunks = sum(
        len(v.get("chunks", []) if isinstance(v, dict) else v)
        for v in tool_results.values()
    )
    if total_chunks >= 5:   confidence = "HIGH"
    elif total_chunks >= 2: confidence = "MEDIUM"
    elif total_chunks >= 1: confidence = "LOW"
    else:                   confidence = "INSUFFICIENT"
    print(f"[feedback_check] chunks={total_chunks} confidence={confidence} retry={retry_count}")
    return {"confidence": confidence, "retry_count": retry_count}


def fan_out_retry(state: dict) -> dict:
    """Widen date range by 7 days and increment retry counter."""
    from datetime import date, timedelta
    retry_count = state.get("retry_count", 0) + 1
    dr          = state.get("date_range") or {}
    try:
        from_dt  = date.fromisoformat(dr.get("from", date.today().isoformat()))
        new_from = (from_dt - timedelta(days=7)).isoformat()
    except Exception:
        new_from = (date.today() - timedelta(days=14)).isoformat()
    to_dt = dr.get("to", date.today().isoformat())
    print(f"[fan_out_retry] retry={retry_count} widening to {new_from} → {to_dt}")
    return {"retry_count": retry_count, "date_range": {"from": new_from, "to": to_dt}}


# Buy-decision coin loop nodes
from llm.orchestrator.tools.coin_evaluator import (
    evaluate_coin,
    run_eval_tools,        # ToolNode — executes tool_calls from evaluate_coin
    eval_tools_condition,  # conditional edge: run_eval_tools vs pick_next_coin
    EVAL_TOOLS,
)


# ══════════════════════════════════════════════════════════════════════════════
#  Wrapper nodes — thin adapters so rag/signal nodes work in two routing paths
# ══════════════════════════════════════════════════════════════════════════════

def _rag_wrapper(state: dict) -> dict:
    """Existing path wrapper — token injected via _token key."""
    tok = state.get("_token")
    result = _rag_fn({**state, "tokens": [tok] if tok else state.get("tokens", [])})
    key = f"rag_{tok}" if tok else "rag"
    tr = dict(state.get("tool_results") or {})
    tr[key] = result
    return {"tool_results": tr}


def _signal_wrapper(state: dict) -> dict:
    """Existing path wrapper — token injected via _token key."""
    tok = state.get("_token")
    result = _signal_fn({**state, "tokens": [tok] if tok else state.get("tokens", [])})
    key = f"signal_{tok}" if tok else "signal"
    tr = dict(state.get("tool_results") or {})
    tr[key] = result
    return {"tool_results": tr}


def _coin_rag_wrapper(state: dict) -> dict:
    """Coin loop wrapper — separate node name avoids routing conflict with existing path."""
    tok = state.get("_token") or state.get("current_coin")
    result = _rag_fn({**state, "tokens": [tok] if tok else []})
    key = f"coin_rag_{tok}" if tok else "coin_rag"
    tr = dict(state.get("tool_results") or {})
    tr[key] = result
    return {"tool_results": tr}


def _coin_signal_wrapper(state: dict) -> dict:
    """Coin loop wrapper — separate node name avoids routing conflict with existing path."""
    tok = state.get("_token") or state.get("current_coin")
    result = _signal_fn({**state, "tokens": [tok] if tok else []})
    key = f"coin_signal_{tok}" if tok else "coin_signal"
    tr = dict(state.get("tool_results") or {})
    tr[key] = result
    return {"tool_results": tr}


# ══════════════════════════════════════════════════════════════════════════════
#  Coin loop initialiser + picker
# ══════════════════════════════════════════════════════════════════════════════

def init_coin_loop(state: dict) -> dict:
    """
    Entry point for buy_decision intent.
    Copies tokens into coin_queue, resets per-run fields.
    """
    tokens = list(state.get("tokens") or [])
    print(f"[init_coin_loop] starting loop for {len(tokens)} coins: {tokens}")
    return {
        "coin_queue":    tokens,
        "current_coin":  None,
        "coin_decisions": {},
        "buy_candidates": [],
        "eval_messages":  [],   # clear any stale messages from prior run
    }


def pick_next_coin(state: dict) -> dict:
    """
    Pops the next coin from coin_queue.
    Sets current_coin=coin  → _decide_next will fan-out to rag+signal
    Sets current_coin=None  → _decide_next will exit to run_portfolio
    """
    queue = list(state.get("coin_queue") or [])
    if queue:
        coin = queue.pop(0)
        print(f"[pick_next_coin] ▶ evaluating {coin} ({len(queue)} remaining)")
        return {"coin_queue": queue, "current_coin": coin}
    else:
        print("[pick_next_coin] ✓ queue empty — exiting loop")
        return {"current_coin": None}


# ══════════════════════════════════════════════════════════════════════════════
#  Conditional edge functions
# ══════════════════════════════════════════════════════════════════════════════

def _route_after_intent(state: dict):
    """
    Routes parse_intent output to the right set of tool nodes.

    Returns:
      - str  : "run_portfolio" | "init_coin_loop"
      - list : Send() objects for parallel fan-out
    """
    intent = state.get("intent", "history")
    tokens = state.get("tokens") or []

    if intent == "portfolio":
        return "run_portfolio"

    if intent == "buy_decision":
        return "init_coin_loop"

    if intent in ("history", "trade_lookup"):
        return [Send("run_rag_for_token", {**state, "_token": tok})
                for tok in (tokens or [None])]

    if intent == "buy_signal":
        sends = []
        for tok in (tokens or [None]):
            sends.append(Send("run_rag_for_token",    {**state, "_token": tok}))
            sends.append(Send("run_signal_for_token", {**state, "_token": tok}))
        return sends

    # chitchat / unknown / help → go directly to Gemini, skip RAG and MCP
    return "chitchat"


def _decide_next(state: dict):
    """
    THE OUTER LOOP EDGE — registered on pick_next_coin.

    Equivalent to tools_condition in the textbook ReAct pattern, but for our
    per-coin iteration rather than tool calls:

      current_coin is set → parallel fan-out (rag + signal) → evaluate_coin  ↺ loop
      current_coin is None → "run_portfolio"                                   ↳ exit

    The loop-back is wired by:
      g.add_edge("evaluate_coin", "pick_next_coin")   (when verdict final)
    """
    coin = state.get("current_coin")
    if coin:
        return [
            Send("coin_rag_for_token",    {**state, "_token": coin}),
            Send("coin_signal_for_token", {**state, "_token": coin}),
        ]
    return "run_portfolio"


def _route_after_feedback(state: dict) -> str:
    """Synthesize when confidence is acceptable, retry with wider date range otherwise."""
    confidence  = state.get("confidence", "HIGH")
    retry_count = state.get("retry_count", 0)

    if confidence in ("HIGH", "MEDIUM") or retry_count >= 2:
        return "synthesize"
    return "fan_out_retry"


# ══════════════════════════════════════════════════════════════════════════════
#  Chitchat node — greetings / help / unknown → direct Gemini, no RAG/MCP
# ══════════════════════════════════════════════════════════════════════════════

def _chitchat(state: dict) -> dict:
    """
    Handles intents that don't need RAG or MCP:
      - greetings ("hi", "hello", "hey")
      - help questions ("what can you do?")
      - unknown / unrecognised questions
    Calls Gemini directly with a SimpleBot system prompt.
    Fast: no ChromaDB lookup, no MCP connection.
    """
    from langchain_google_genai import ChatGoogleGenerativeAI
    from langchain_core.messages import HumanMessage, SystemMessage
    from llm.llm_analyst import _load_cfg

    cfg = _load_cfg()
    llm = ChatGoogleGenerativeAI(
        model="gemini-3.8-flash",
        google_api_key=cfg.get("gemini_api_key", ""),
        temperature=0.7,
        max_output_tokens=512,
    )
    q = state.get("question", "")
    response = llm.invoke([
        SystemMessage(content=(
            "You are SimpleBot, a friendly crypto trading assistant. "
            "You run on Binance.US and help the user understand their bot's trades, "
            "signals, PnL, and market conditions. "
            "For greetings, respond warmly and briefly. "
            "For 'what can you do' questions, list: check portfolio, explain trades, "
            "analyse buy signals, compare tokens, review trade history. "
            "Keep answers concise and helpful."
        )),
        HumanMessage(content=q),
    ])
    answer = response.content
    if isinstance(answer, list):
        answer = " ".join(
            part.get("text", "") if isinstance(part, dict) else getattr(part, "text", str(part))
            for part in answer
        ).strip()
    return {"answer": answer, "intent": "chitchat", "sources": []}


# ══════════════════════════════════════════════════════════════════════════════
#  build_graph()
# ══════════════════════════════════════════════════════════════════════════════

def build_graph():
    """
    Compile and return the full SimpleBot LangGraph StateGraph.

    Node inventory:
      parse_intent          — intent + token extraction
      run_rag_for_token     — ChromaDB RAG (existing intents)
      run_signal_for_token  — live signal (existing intents)
      run_portfolio         — reads bot_state.json positions
      feedback_check        — confidence assessment
      fan_out_retry         — widen date range, re-route
      synthesize            — final answer assembly

      init_coin_loop        — buy_decision: setup
      pick_next_coin        — buy_decision: pop queue
      coin_rag_for_token    — buy_decision: RAG (separate node name)
      coin_signal_for_token — buy_decision: signal (separate node name)
      evaluate_coin         — buy_decision: LLM evaluator (chatbot in ReAct)
      run_eval_tools        — buy_decision: ToolNode (tools in ReAct)

    Edge inventory:
      Existing path:
        START → parse_intent
        parse_intent →[_route_after_intent]→ run_rag / run_signal / run_portfolio / init_coin_loop
        run_rag + run_signal + run_portfolio → feedback_check
        feedback_check →[_route_after_feedback]→ synthesize / fan_out_retry
        fan_out_retry →[_route_after_intent]→ (retry same tools with wider dates)
        synthesize → END

      Coin loop (outer):
        init_coin_loop → pick_next_coin
        pick_next_coin →[_decide_next]→ Send(coin_rag + coin_signal) OR run_portfolio
        coin_rag + coin_signal → evaluate_coin  (fan-in)
        evaluate_coin → pick_next_coin           ← OUTER LOOP BACK (when verdict final)

      Coin loop (inner ReAct tool loop):
        evaluate_coin →[eval_tools_condition]→ run_eval_tools (tool_calls present)
        run_eval_tools → evaluate_coin           ← INNER LOOP BACK
        evaluate_coin →[eval_tools_condition]→ pick_next_coin (no tool_calls = verdict done)
    """
    g = StateGraph(GraphState)

    # ── NODES ─────────────────────────────────────────────────────────────────

    # Existing nodes
    g.add_node("parse_intent",         parse_intent)
    g.add_node("run_rag_for_token",    _rag_wrapper)
    g.add_node("run_signal_for_token", _signal_wrapper)
    g.add_node("run_portfolio",        run_portfolio)
    g.add_node("feedback_check",       feedback_check)
    g.add_node("fan_out_retry",        fan_out_retry)
    g.add_node("synthesize",           synthesize)

    # Chitchat / unknown — direct Gemini answer, no RAG, no MCP
    g.add_node("chitchat", _chitchat)

    # Buy-decision coin loop
    g.add_node("init_coin_loop",        init_coin_loop)
    g.add_node("pick_next_coin",        pick_next_coin)
    g.add_node("coin_rag_for_token",    _coin_rag_wrapper)
    g.add_node("coin_signal_for_token", _coin_signal_wrapper)
    g.add_node("evaluate_coin",         evaluate_coin)
    g.add_node("run_eval_tools",        run_eval_tools)   # ← ToolNode (NEW)

    # ── EXISTING PATH EDGES ───────────────────────────────────────────────────
    g.add_edge(START, "parse_intent")

    g.add_conditional_edges(
        "parse_intent",
        _route_after_intent,
    )

    g.add_edge("run_rag_for_token",    "feedback_check")
    g.add_edge("run_signal_for_token", "feedback_check")
    g.add_edge("run_portfolio",        "feedback_check")

    g.add_conditional_edges("feedback_check", _route_after_feedback)
    g.add_conditional_edges("fan_out_retry",  _route_after_intent)

    g.add_edge("synthesize", END)
    g.add_edge("chitchat",   END)

    # ── OUTER COIN LOOP EDGES ─────────────────────────────────────────────────
    g.add_edge("init_coin_loop", "pick_next_coin")

    # THE OUTER LOOP EDGE — Send() fan-out per coin, or exit to run_portfolio
    g.add_conditional_edges(
        "pick_next_coin",
        _decide_next,
    )

    # Fan-in: both rag + signal complete → evaluate_coin
    g.add_edge("coin_rag_for_token",    "evaluate_coin")
    g.add_edge("coin_signal_for_token", "evaluate_coin")

    # ── INNER TOOL LOOP EDGES (ReAct pattern) ─────────────────────────────────
    #
    #   evaluate_coin
    #       │
    #       └── eval_tools_condition ──────────────────────────────────
    #                │                                                 │
    #         tool_calls present                               no tool_calls
    #                │                                                 │
    #          run_eval_tools (ToolNode)                      pick_next_coin
    #                │                                                 │
    #           evaluate_coin  ↺  (loop back)              (outer loop continues)
    #
    g.add_conditional_edges(
        "evaluate_coin",
        eval_tools_condition,
        {
            "run_eval_tools": "run_eval_tools",
            "pick_next_coin": "pick_next_coin",
        },
    )

    # Inner loop back: ToolNode result → evaluate_coin again
    g.add_edge("run_eval_tools", "evaluate_coin")

    # ── COMPILE ───────────────────────────────────────────────────────────────
    graph = g.compile()
    print("[build_graph] ✓ compiled — nodes:", list(g.nodes.keys()))
    return graph


# Module-level graph instance (import and use directly)
graph = build_graph()


if __name__ == "__main__":
    import argparse, json, sys

    parser = argparse.ArgumentParser(description="SimpleBot LangGraph CLI")
    parser.add_argument("--ask", type=str, help="Question to ask the bot")
    args = parser.parse_args()

    if not args.ask:
        parser.print_help()
        sys.exit(1)

    print(f"\n[CLI] Question: {args.ask}\n")
    result = graph.invoke({"question": args.ask})

    print("\n" + "="*60)
    print("ANSWER:")
    print("="*60)
    print(result.get("answer", "(no answer)"))
    print()
    sources = result.get("sources", [])
    if sources:
        print("Sources:", ", ".join(sources[:5]))
    print("Intent:", result.get("intent", "?"))
    coins = result.get("coin_decisions", {})
    if coins:
        print("\nCoin Decisions:")
        for coin, decision in coins.items():
            print(f"  {coin}: {decision}")
    candidates = result.get("buy_candidates", [])
    if candidates:
        print("Buy Candidates:", candidates)
