from dataclasses import dataclass
from psycopg_pool import AsyncConnectionPool
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.store.postgres.aio import AsyncPostgresStore
from app.config import Settings


@dataclass
class PersistenceResources:
    pool: AsyncConnectionPool
    checkpointer: AsyncPostgresSaver
    store: AsyncPostgresStore


async def init_persistence(settings: Settings) -> PersistenceResources:
    pool = AsyncConnectionPool(
        conninfo=settings.database_url,
        min_size=settings.db_pool_min_size,
        max_size=settings.db_pool_max_size,
        kwargs={"autocommit": True, "prepare_threshold": 0},
        open=False,
    )
    await pool.open()

    checkpointer = AsyncPostgresSaver(pool)
    store = AsyncPostgresStore(pool)

    # Creates LangGraph checkpoint & store tables if they do not exist
    await checkpointer.setup()
    await store.setup()

    return PersistenceResources(pool=pool, checkpointer=checkpointer, store=store)


async def close_persistence(resources: PersistenceResources) -> None:
    await resources.pool.close()
