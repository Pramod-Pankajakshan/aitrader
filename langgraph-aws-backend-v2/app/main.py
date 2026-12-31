from contextlib import asynccontextmanager
from fastapi import FastAPI
from app.api.routes import router
from app.core.logging import configure_logging, logger
from app.db.vector_store import close_db_pool, init_db_pool
from app.graph.workflow import compile_production_graph
from app.mcp.client import mcp_registry


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    await init_db_pool()
    await mcp_registry.refresh_tools()
    graph, checkpointer_cm = await compile_production_graph()
    app.state.graph = graph
    logger.info("startup_complete")
    try:
        yield
    finally:
        await checkpointer_cm.__aexit__(None, None, None)
        await close_db_pool()
        logger.info("shutdown_complete")


app = FastAPI(
    title="Enterprise LangGraph AWS Bedrock Backend v2",
    version="2.0.0",
    lifespan=lifespan,
)
app.include_router(router)


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}
