from unittest.mock import AsyncMock, MagicMock
import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.store.memory import InMemoryStore
from langgraph.types import Command
from app.graph.builder import build_agent_graph


@pytest.mark.asyncio
async def test_interrupt_and_resume_flow():
    mock_repo = MagicMock()
    # First retrieval returns low confidence -> triggers interrupt()
    # Second retrieval after clarification returns high confidence -> proceeds to synthesize
    mock_repo.hybrid_search = AsyncMock(
        side_effect=[
            [{"id": "1", "title": "Policy A", "content": "Draft v1", "score": 0.30}],
            [{"id": "2", "title": "Policy B", "content": "Approved 2026 Policy", "score": 0.88}],
        ]
    )

    graph = build_agent_graph(
        vector_repo=mock_repo,
        checkpointer=MemorySaver(),
        store=InMemoryStore(),
    )

    # Mock Bedrock LLM calls
    graph_nodes_llm = AsyncMock()
    graph_nodes_llm.ainvoke = AsyncMock(
        side_effect=[
            AIMessage(content="leave policy"),
            AIMessage(content="According to Policy B [1], employees get 20 days PTO."),
        ]
    )
    # Patch LLM on bound node functions
    for node_spec in graph.nodes.values():
        if hasattr(node_spec.runnable, "func") and hasattr(node_spec.runnable.func, "__self__"):
            node_spec.runnable.func.__self__.llm = graph_nodes_llm

    config = {"configurable": {"thread_id": "tenant1:user1:session1"}}

    # Step 1: Initial invoke should interrupt due to low confidence (0.30 < 0.55)
    await graph.ainvoke(
        {
            "messages": [HumanMessage(content="What is the policy?")],
            "tenant_id": "tenant1",
            "user_id": "user1",
        },
        config=config,
    )

    state_mid = await graph.aget_state(config)
    assert state_mid.tasks
    assert state_mid.tasks[0].interrupts[0].value["type"] == "clarification_needed"

    # Step 2: Resume with user clarification
    final_state = await graph.ainvoke(Command(resume="2026 PTO Policy"), config=config)
    assert "20 days PTO" in final_state["final_answer"]
