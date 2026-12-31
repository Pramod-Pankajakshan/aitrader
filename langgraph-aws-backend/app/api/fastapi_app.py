from contextlib import asynccontextmanager
import json
from typing import AsyncGenerator
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from langchain_core.messages import HumanMessage
from langgraph.types import Command
from app.api.auth import build_scoped_thread_id, get_current_user
from app.config import get_settings
from app.db.pool import close_persistence, init_persistence
from app.db.vector_store import HybridVectorRepository
from app.graph.builder import build_agent_graph
from app.schemas import ChatRequest, ChatResponse, UserContext


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    persistence = await init_persistence(settings)
    vector_repo = HybridVectorRepository(persistence.pool)
    graph = build_agent_graph(
        vector_repo=vector_repo,
        checkpointer=persistence.checkpointer,
        store=persistence.store,
    )
    app.state.settings = settings
    app.state.persistence = persistence
    app.state.graph = graph
    try:
        yield
    finally:
        await close_persistence(persistence)


app = FastAPI(title="LangGraph Multi-User AWS Backend", lifespan=lifespan)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/v1/chat", response_model=ChatResponse)
async def chat(
    body: ChatRequest,
    request: Request,
    user: UserContext = Depends(get_current_user),
) -> ChatResponse:
    graph = request.app.state.graph
    settings = request.app.state.settings
    scoped_thread_id = build_scoped_thread_id(user, body.thread_id)

    config = {
        "configurable": {"thread_id": scoped_thread_id},
        "recursion_limit": settings.recursion_limit,
    }

    if body.resume_payload is not None:
        graph_input = Command(resume=body.resume_payload)
    elif body.message:
        graph_input = {
            "messages": [HumanMessage(content=body.message)],
            "tenant_id": user.tenant_id,
            "user_id": user.user_id,
        }
    else:
        raise HTTPException(status_code=400, detail="Either 'message' or 'resume_payload' is required.")

    result = await graph.ainvoke(graph_input, config=config)

    # Check if graph suspended on interrupt()
    snapshot = await graph.aget_state(config)
    if snapshot.tasks and snapshot.tasks[0].interrupts:
        interrupt_val = snapshot.tasks[0].interrupts[0].value
        return ChatResponse(
            status="interrupted",
            thread_id=body.thread_id,
            interrupt_payload=interrupt_val,
        )

    if result.get("blocked_reason"):
        return ChatResponse(
            status="blocked",
            thread_id=body.thread_id,
            answer=result.get("final_answer"),
        )

    return ChatResponse(
        status="completed",
        thread_id=body.thread_id,
        answer=result.get("final_answer"),
        sources=result.get("retrieved_docs", []),
    )


@app.post("/v1/chat/stream")
async def chat_stream(
    body: ChatRequest,
    request: Request,
    user: UserContext = Depends(get_current_user),
) -> StreamingResponse:
    graph = request.app.state.graph
    settings = request.app.state.settings
    scoped_thread_id = build_scoped_thread_id(user, body.thread_id)

    config = {
        "configurable": {"thread_id": scoped_thread_id},
        "recursion_limit": settings.recursion_limit,
    }

    if body.resume_payload is not None:
        graph_input = Command(resume=body.resume_payload)
    elif body.message:
        graph_input = {
            "messages": [HumanMessage(content=body.message)],
            "tenant_id": user.tenant_id,
            "user_id": user.user_id,
        }
    else:
        raise HTTPException(status_code=400, detail="Either 'message' or 'resume_payload' is required.")

    async def event_generator() -> AsyncGenerator[str, None]:
        async for event in graph.astream_events(graph_input, config=config, version="v2"):
            kind = event["event"]
            if kind == "on_chat_model_stream":
                chunk = event["data"]["chunk"].content
                if chunk:
                    yield f"data: {json.dumps({'type': 'token', 'content': chunk})}\n\n"

        snapshot = await graph.aget_state(config)
        if snapshot.tasks and snapshot.tasks[0].interrupts:
            interrupt_val = snapshot.tasks[0].interrupts[0].value
            yield f"data: {json.dumps({'type': 'interrupt', 'payload': interrupt_val})}\n\n"
        else:
            yield f"data: {json.dumps({'type': 'done'})}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")
