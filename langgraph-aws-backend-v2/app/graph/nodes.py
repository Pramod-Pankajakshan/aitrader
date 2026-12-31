from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langgraph.prebuilt import ToolNode
from langgraph.types import interrupt
from app.core.config import settings
from app.core.logging import logger
from app.db.vector_store import hybrid_rbac_search
from app.graph.state import AgentState
from app.mcp.client import mcp_registry
from app.models.bedrock import get_fast_llm, get_reasoning_llm
from app.resilience.retry import with_transient_retry


@with_transient_retry
async def query_rewrite_node(state: AgentState) -> dict:
    """Stage 2: Fast query normalization & pronoun resolution using Amazon Nova Micro."""
    fast_llm = get_fast_llm()
    last_user_msg = next(
        (m.content for m in reversed(state["messages"]) if isinstance(m, HumanMessage)),
        "",
    )
    prompt = [
        SystemMessage(
            content=(
                "Rewrite the user request into a standalone, typo-corrected search query "
                "using prior conversation context. Output ONLY the rewritten query text."
            )
        ),
        *state["messages"][-4:],
    ]
    res = await fast_llm.ainvoke(prompt)
    rewritten = str(res.content).strip() or str(last_user_msg)
    logger.info("query_rewritten", tenant_id=state["tenant_id"], rewritten=rewritten)
    return {"rewritten_query": rewritten}


async def hybrid_retrieve_node(state: AgentState) -> dict:
    """Stage 2: Tenant + RBAC ACL filtered Dense + BM25 RRF + Cohere Rerank."""
    docs = await hybrid_rbac_search(
        query=state["rewritten_query"],
        tenant_id=state["tenant_id"],
        user_roles=state["user_roles"],
    )
    top_conf = max((d.get("rerank_score", 0.0) for d in docs), default=0.0)
    needs_clarification = len(docs) == 0 or top_conf < settings.min_confidence_threshold
    return {
        "retrieved_docs": docs,
        "top_confidence": top_conf,
        "clarification_needed": needs_clarification,
    }


@with_transient_retry
async def human_clarification_node(state: AgentState) -> dict:
    """Stage 3: Pauses graph via LangGraph interrupt() when retrieval confidence is low."""
    fast_llm = get_fast_llm()
    prompt = [
        SystemMessage(
            content=(
                "Generate one concise clarifying question asking the user for missing context "
                "(e.g., project name, document title, or time window) to locate their record."
            )
        ),
        HumanMessage(content=f"Ambiguous query: {state['rewritten_query']}"),
    ]
    q_resp = await fast_llm.ainvoke(prompt)
    question = str(q_resp.content).strip()

    user_reply = interrupt({"type": "clarification_request", "question": question})
    return {
        "messages": [AIMessage(content=question), HumanMessage(content=str(user_reply))],
        "rewritten_query": f"{state['rewritten_query']} ({user_reply})",
        "clarification_needed": False,
    }


@with_transient_retry
async def agent_reasoning_node(state: AgentState) -> dict:
    """Stage 3: Claude 3.5 Sonnet v2 synthesizes answer or invokes MCP tools."""
    reasoning_llm = get_reasoning_llm()
    tools = mcp_registry.get_tools()
    bound_llm = reasoning_llm.bind_tools(tools) if tools else reasoning_llm

    context_blocks = [
        f"[{i+1}] Title: {d['title']} (URI: {d['source_uri']}, Score: {d.get('rerank_score', 0):.2f})
{d['content']}"
        for i, d in enumerate(state.get("retrieved_docs", []))
    ]
    context_text = "

".join(context_blocks) if context_blocks else "No internal documents matched."

    system_msg = SystemMessage(
        content=(
            "You are an enterprise AI assistant. Answer strictly using the provided retrieved context "
            "and verified MCP tool outputs. Cite document titles inline. If a tool returns a 404 NOT_FOUND "
            "message, adjust parameters or inform the user clearly without inventing facts.

"
            f"RETRIEVED CONTEXT:
{context_text}"
        )
    )
    response = await bound_llm.ainvoke([system_msg, *state["messages"]])
    return {"messages": [response]}


async def mcp_tool_execution_node(state: AgentState) -> dict:
    """Stage 3: Executes MCP tools/call via LangGraph ToolNode."""
    tools = mcp_registry.get_tools()
    tool_node = ToolNode(tools)
    return await tool_node.ainvoke(state)


@with_transient_retry
async def grounding_check_node(state: AgentState) -> dict:
    """Stage 4: Fast faithfulness check using Amazon Nova Micro before returning response."""
    fast_llm = get_fast_llm()
    draft_answer = state["messages"][-1].content
    context_text = "
".join(d["content"] for d in state.get("retrieved_docs", []))

    prompt = [
        SystemMessage(
            content=(
                "Verify whether the DRAFT ANSWER is supported by the CONTEXT or tool outputs. "
                "Reply with 'PASS' if grounded, or 'FAIL: <reason>' if it hallucinates unsupported facts."
            )
        ),
        HumanMessage(content=f"CONTEXT:
{context_text}

DRAFT ANSWER:
{draft_answer}"),
    ]
    verdict = str((await fast_llm.ainvoke(prompt)).content).strip()
    passed = verdict.upper().startswith("PASS")
    retries = state.get("retry_count", 0) + (0 if passed else 1)

    updates: dict = {
        "grounding_passed": passed,
        "grounding_notes": verdict,
        "retry_count": retries,
    }
    if not passed and retries <= 1:
        updates["messages"] = [
            SystemMessage(content=f"Grounding check failed ({verdict}). Rewrite strictly from verified context.")
        ]
    return updates
