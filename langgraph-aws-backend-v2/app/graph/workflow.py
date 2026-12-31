from typing import Literal
from langchain_core.messages import AIMessage
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph import END, START, StateGraph
from app.core.config import settings
from app.graph.nodes import (
    agent_reasoning_node,
    grounding_check_node,
    human_clarification_node,
    hybrid_retrieve_node,
    mcp_tool_execution_node,
    query_rewrite_node,
)
from app.graph.state import AgentState


def route_after_retrieval(state: AgentState) -> Literal["human_clarification", "agent_reasoning"]:
    if state.get("clarification_needed", False):
        return "human_clarification"
    return "agent_reasoning"


def route_after_reasoning(state: AgentState) -> Literal["mcp_tools", "grounding_check"]:
    last_msg = state["messages"][-1]
    if isinstance(last_msg, AIMessage) and getattr(last_msg, "tool_calls", None):
        return "mcp_tools"
    return "grounding_check"


def route_after_grounding(state: AgentState) -> Literal["agent_reasoning", "__end__"]:
    if not state.get("grounding_passed", True) and state.get("retry_count", 0) <= 1:
        return "agent_reasoning"
    return END


def build_graph_builder() -> StateGraph:
    builder = StateGraph(AgentState)

    builder.add_node("query_rewrite", query_rewrite_node)
    builder.add_node("hybrid_retrieve", hybrid_retrieve_node)
    builder.add_node("human_clarification", human_clarification_node)
    builder.add_node("agent_reasoning", agent_reasoning_node)
    builder.add_node("mcp_tools", mcp_tool_execution_node)
    builder.add_node("grounding_check", grounding_check_node)

    builder.add_edge(START, "query_rewrite")
    builder.add_edge("query_rewrite", "hybrid_retrieve")
    builder.add_conditional_edges(
        "hybrid_retrieve",
        route_after_retrieval,
        {
            "human_clarification": "human_clarification",
            "agent_reasoning": "agent_reasoning",
        },
    )
    builder.add_edge("human_clarification", "hybrid_retrieve")
    builder.add_conditional_edges(
        "agent_reasoning",
        route_after_reasoning,
        {
            "mcp_tools": "mcp_tools",
            "grounding_check": "grounding_check",
        },
    )
    builder.add_edge("mcp_tools", "agent_reasoning")
    builder.add_conditional_edges(
        "grounding_check",
        route_after_grounding,
        {
            "agent_reasoning": "agent_reasoning",
            END: END,
        },
    )
    return builder


async def compile_production_graph():
    checkpointer_cm = AsyncPostgresSaver.from_conn_string(settings.postgres_dsn)
    checkpointer = await checkpointer_cm.__aenter__()
    await checkpointer.setup()
    graph = build_graph_builder().compile(checkpointer=checkpointer)
    return graph, checkpointer_cm
