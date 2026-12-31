from fastapi import APIRouter, HTTPException, Request
from langchain_core.messages import HumanMessage
from langgraph.types import Command
from app.api.schemas import ChatRequest, ChatResponse, IngestDocumentRequest, ResumeRequest
from app.db.vector_store import upsert_document_chunks
from app.mcp.client import mcp_registry

router = APIRouter(prefix="/v1", tags=["agent"])


def _build_thread_config(tenant_id: str, user_id: str, thread_id: str) -> dict:
    # Tenant + User scoped composite thread_id prevents cross-user state collisions
    scoped_thread = f"{tenant_id}:{user_id}:{thread_id}"
    return {"configurable": {"thread_id": scoped_thread}}


def _format_graph_output(thread_id: str, result: dict) -> ChatResponse:
    if "__interrupt__" in result and result["__interrupt__"]:
        intr = result["__interrupt__"][0]
        return ChatResponse(
            status="interrupted",
            thread_id=thread_id,
            interrupt_payload=intr.value if hasattr(intr, "value") else {"detail": str(intr)},
        )

    final_msg = result["messages"][-1].content if result.get("messages") else ""
    citations = [
        {
            "title": d["title"],
            "source_uri": d["source_uri"],
            "rerank_score": d.get("rerank_score", 0.0),
        }
        for d in result.get("retrieved_docs", [])
    ]
    return ChatResponse(
        status="completed",
        thread_id=thread_id,
        answer=str(final_msg),
        citations=citations,
        grounding_passed=result.get("grounding_passed", True),
    )


@router.post("/chat", response_model=ChatResponse)
async def chat_endpoint(payload: ChatRequest, request: Request) -> ChatResponse:
    graph = request.app.state.graph
    config = _build_thread_config(payload.tenant_id, payload.user_id, payload.thread_id)
    initial_state = {
        "messages": [HumanMessage(content=payload.message)],
        "tenant_id": payload.tenant_id,
        "user_id": payload.user_id,
        "user_roles": payload.user_roles,
        "retry_count": 0,
    }
    try:
        result = await graph.ainvoke(initial_state, config=config)
        return _format_graph_output(payload.thread_id, result)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Agent execution error: {exc}") from exc


@router.post("/chat/resume", response_model=ChatResponse)
async def resume_chat_endpoint(payload: ResumeRequest, request: Request) -> ChatResponse:
    graph = request.app.state.graph
    config = _build_thread_config(payload.tenant_id, payload.user_id, payload.thread_id)
    try:
        result = await graph.ainvoke(Command(resume=payload.resume_value), config=config)
        return _format_graph_output(payload.thread_id, result)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Resume execution error: {exc}") from exc


@router.post("/documents/ingest")
async def ingest_document_endpoint(payload: IngestDocumentRequest) -> dict:
    return await upsert_document_chunks(
        tenant_id=payload.tenant_id,
        source_uri=payload.source_uri,
        title=payload.title,
        allowed_roles=payload.allowed_roles,
        chunks=payload.chunks,
    )


@router.post("/mcp/refresh")
async def refresh_mcp_tools() -> dict:
    tools = await mcp_registry.refresh_tools()
    return {"discovered_count": len(tools), "tools": [t.name for t in tools]}
