"""
Amazon Bedrock AgentCore Runtime Entrypoint.
Deploy this file when hosting on Bedrock AgentCore instead of self-hosted FastAPI/ECS.
AgentCore manages HTTP/2, session isolation, IAM/OAuth auth, and microVM scaling automatically.
"""

from typing import Any
from bedrock_agentcore.runtime import BedrockAgentCoreApp
from langchain_core.messages import HumanMessage
from langgraph.types import Command
from app.config import get_settings
from app.db.pool import PersistenceResources, init_persistence
from app.db.vector_store import HybridVectorRepository
from app.graph.builder import build_agent_graph

agentcore_app = BedrockAgentCoreApp()

_persistence: PersistenceResources | None = None
_graph = None


async def _get_graph():
    global _persistence, _graph
    if _graph is None:
        settings = get_settings()
        _persistence = await init_persistence(settings)
        vector_repo = HybridVectorRepository(_persistence.pool)
        _graph = build_agent_graph(
            vector_repo=vector_repo,
            checkpointer=_persistence.checkpointer,
            store=_persistence.store,
        )
    return _graph


@agentcore_app.entrypoint
async def invoke(payload: dict[str, Any], context: Any) -> dict[str, Any]:
    graph = await _get_graph()
    settings = get_settings()

    # AgentCore passes runtime session ID & caller identity via context/payload
    session_id = getattr(context, "session_id", None) or payload.get("session_id", "default-session")
    tenant_id = payload.get("tenant_id", "default-tenant")
    user_id = payload.get("user_id", "default-user")
    scoped_thread_id = f"{tenant_id}:{user_id}:{session_id}"

    config = {
        "configurable": {"thread_id": scoped_thread_id},
        "recursion_limit": settings.recursion_limit,
    }

    if "resume_payload" in payload and payload["resume_payload"] is not None:
        graph_input = Command(resume=payload["resume_payload"])
    else:
        graph_input = {
            "messages": [HumanMessage(content=payload.get("prompt", ""))],
            "tenant_id": tenant_id,
            "user_id": user_id,
        }

    result = await graph.ainvoke(graph_input, config=config)

    snapshot = await graph.aget_state(config)
    if snapshot.tasks and snapshot.tasks[0].interrupts:
        return {
            "status": "interrupted",
            "session_id": session_id,
            "interrupt_payload": snapshot.tasks[0].interrupts[0].value,
        }

    return {
        "status": "completed",
        "session_id": session_id,
        "answer": result.get("final_answer"),
        "sources": result.get("retrieved_docs", []),
    }


if __name__ == "__main__":
    agentcore_app.run()
