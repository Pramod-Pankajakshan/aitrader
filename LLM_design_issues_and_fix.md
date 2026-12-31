# LLM Design Issues and Fixes
**Date:** 2026-10-03  
**Scope:** llm/orchestrator/ — LangGraph buy_decision agentic loop

---

## intent_parser.py

### What we had
- Model name `gemini-3.8-flash` — **does not exist**. Every LLM call was silently failing and falling back to regex
- No few-shot examples in the prompt. Gemini had nothing to anchor classification on
- `buy_decision` was never in the prompt enum — Gemini could not return it even if it wanted to
- `buy_decision` was not in `valid_intents` — even if Gemini somehow returned it, the sanitiser would reset it to `history`
- No disambiguation between `buy_signal` (1 coin) and `buy_decision` (multiple coins) — both were the same to the parser
- Coin names like "Ethereum", "Cardano", "Solana" not normalised — only worked if user typed the exact symbol
- Date range not validated — Gemini could return `"from": "last week"` and downstream code would crash on `date.fromisoformat()`
- One giant monolithic function — impossible to unit test the LLM call and the sanitisation separately
- No retry on rate-limit or timeout — one transient Gemini error = total failure

### What we have now
- Model: `gemini-2.0-flash` (correct)
- 9 few-shot examples covering every intent: history, trade_lookup, buy_signal, portfolio, buy_decision, unknown
- `buy_decision` added to both the Gemini prompt enum and the `valid_intents` set
- New `unknown` intent — off-topic questions get a clean response instead of routing through RAG
- Auto-disambiguation: if LLM returns `buy_signal` but 2+ tokens extracted → upgrade to `buy_decision`. If `buy_decision` but only 1 token → downgrade to `buy_signal`
- Full coin name map: "Ethereum"→ETH, "Cardano"→ADA, "Solana"→SOL, "Bitcoin"→BTC, "Hedera"→HBAR, etc.
- ISO date regex check — any non-`YYYY-MM-DD` string is rejected and replaced with safe default
- Split into `_call_llm()` + `_sanitize()` — each independently unit-testable
- Tenacity retry: 3 attempts with exponential backoff on `ServiceUnavailable`, `DeadlineExceeded`, `ResourceExhausted`
- Question truncated to 500 chars before sending (prompt injection / length safety)
- Raw LLM response logged (first 300 chars) every time for debugging

### Why it mattered
The intent parser is the entry point of the entire graph. If it returns the wrong intent, every downstream node runs on wrong data. With `buy_decision` unreachable, users asking "should I buy NEAR or ADA?" always got a history lookup instead of a coin comparison.

---

## state.py

### What we had
```python
tool_results: dict
```
Plain dict field. No reducer.

### What we have now
```python
def _merge_dicts(a: dict, b: dict) -> dict:
    return {**(a or {}), **(b or {})}

tool_results: Annotated[dict, _merge_dicts]
eval_messages: Annotated[list[BaseMessage], add_messages]
```

### Why it mattered
In the `buy_decision` path, `coin_rag_for_token` and `coin_signal_for_token` both run in parallel via `Send()` and both write to `tool_results` in the same graph step. LangGraph requires a reducer for any field written by more than one node in a single step. Without it:

```
InvalidUpdateError: At key 'tool_results': Can receive only one value per step.
```

`eval_messages` uses `add_messages` because the inner ReAct loop has `evaluate_coin` appending an `AIMessage` and `ToolNode` (run_eval_tools) appending `ToolMessage` results. Without `add_messages`, each write would overwrite the previous message — the LLM would lose context of what tools it already called.

---

## graph.py

### What we had

**Problem 1 — Dead import:**
```python
from llm.orchestrator.feedback import feedback_check, fan_out_retry
```
`feedback.py` was never created. Graph crashed on import with `ModuleNotFoundError` before a single node ran.

**Problem 2 — No `buy_decision` routing:**
`_route_after_intent` had no branch for `buy_decision`. Even after fixing intent_parser.py, the graph had nowhere to send buy_decision queries.

**Problem 3 — No CLI handler:**
```python
# __main__ block did not exist
```
Running `python3 -m llm.orchestrator.graph --ask "..."` silently imported the module and exited. Zero output. The graph was never invoked.

**Problem 4 — No parallel-write-safe wrappers:**
`coin_rag_for_token` and `coin_signal_for_token` were using the same node names as the existing path (`run_rag_for_token`, `run_signal_for_token`). This caused routing conflicts — LangGraph could not distinguish which edge to take.

### What we have now

**Fix 1 — Inlined feedback functions:**
```python
# feedback.py deleted from plan. Both functions live directly in graph.py
def feedback_check(state: dict) -> dict: ...
def fan_out_retry(state: dict) -> dict: ...
```

**Fix 2 — Full buy_decision branch wired:**
```
init_coin_loop → pick_next_coin → [_decide_next]
    ├─ coin in queue → Send(coin_rag_for_token + coin_signal_for_token) → evaluate_coin
    │                       ↕ ReAct inner loop (evaluate_coin ↔ run_eval_tools)
    │                  → pick_next_coin ↺ (outer loop)
    └─ queue empty   → run_portfolio → feedback_check → synthesize → END
```

**Fix 3 — Working CLI:**
```python
if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--ask", type=str)
    args = parser.parse_args()
    result = graph.invoke({"question": args.ask})
    print(result.get("answer", "(no answer)"))
```

**Fix 4 — Separate node names for coin loop:**
`coin_rag_for_token` and `coin_signal_for_token` as distinct nodes so LangGraph routing is unambiguous.

### Why it mattered
The graph compiled cleanly (`[build_graph] ✓ compiled`) but was completely non-functional end-to-end. The import crash meant it never ran at all. Even after fixing the import, `buy_decision` queries fell through to a no-op. Even after that, the CLI produced no output because `graph.invoke()` was never called.

---

## Summary table

| File | Issue | Severity | Fixed |
|------|-------|----------|-------|
| intent_parser.py | Invalid model name `gemini-3.8-flash` | 🔴 Critical | `gemini-2.0-flash` |
| intent_parser.py | `buy_decision` not in prompt or valid_intents | 🔴 Critical | Added to both |
| intent_parser.py | No few-shot examples | 🔴 High | 9 examples added |
| intent_parser.py | No coin name normalisation | 🟠 High | Full name→symbol map |
| intent_parser.py | Date not ISO-validated | 🟠 High | Regex check + safe default |
| intent_parser.py | No disambiguation buy_signal vs buy_decision | 🟠 High | Auto rule on token count |
| intent_parser.py | No retry on transient errors | 🟡 Medium | Tenacity 3-attempt retry |
| state.py | `tool_results` not reducer-safe | 🔴 Critical | `Annotated[dict, _merge_dicts]` |
| state.py | `eval_messages` not reducer-safe | 🔴 Critical | `Annotated[list, add_messages]` |
| graph.py | Import of non-existent feedback.py | 🔴 Critical | Inlined both functions |
| graph.py | No `buy_decision` routing branch | 🔴 Critical | Full coin loop wired |
| graph.py | No `__main__` CLI handler | 🔴 Critical | argparse handler added |
| graph.py | Node name conflicts in coin loop | 🟠 High | Separate node names |

---

## Pending
- [ ] SCP intent_parser.py to Mint
- [ ] Run full test suite: `python3 tests/run_tests.py`
- [ ] Smoke test: `python3 -m llm.orchestrator.graph --ask "should I buy NEAR or ADA"`
- [ ] Add `unknown` intent branch to `_route_after_intent` in graph.py
- [ ] Update CHANGELOG.md
