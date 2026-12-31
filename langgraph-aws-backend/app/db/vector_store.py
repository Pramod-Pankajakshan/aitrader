from typing import Any
from langchain_aws import BedrockEmbeddings
from psycopg_pool import AsyncConnectionPool
from app.config import get_settings


class HybridVectorRepository:
    """
    Performs tenant-isolated hybrid retrieval (pgvector cosine similarity + PostgreSQL tsvector BM25-style ranking)
    combined via Reciprocal Rank Fusion (RRF).
    """

    def __init__(self, pool: AsyncConnectionPool) -> None:
        self.pool = pool
        settings = get_settings()
        self.embeddings = BedrockEmbeddings(
            model_id=settings.bedrock_embed_model_id,
            region_name=settings.aws_region,
        )

    async def hybrid_search(
        self,
        tenant_id: str,
        query: str,
        top_k: int = 5,
        rrf_k: int = 60,
    ) -> list[dict[str, Any]]:
        query_embedding = await self.embeddings.aembed_query(query)
        embedding_literal = "[" + ",".join(f"{x:.8f}" for x in query_embedding) + "]"

        sql = """
        WITH semantic AS (
            SELECT
                id,
                title,
                content,
                metadata,
                ROW_NUMBER() OVER (ORDER BY embedding <=> %(embedding)s::vector) AS rank
            FROM knowledge_chunks
            WHERE tenant_id = %(tenant_id)s
            ORDER BY embedding <=> %(embedding)s::vector
            LIMIT 20
        ),
        lexical AS (
            SELECT
                id,
                title,
                content,
                metadata,
                ROW_NUMBER() OVER (
                    ORDER BY ts_rank_cd(search_tsv, plainto_tsquery('english', %(query)s)) DESC
                ) AS rank
            FROM knowledge_chunks
            WHERE tenant_id = %(tenant_id)s
              AND search_tsv @@ plainto_tsquery('english', %(query)s)
            LIMIT 20
        ),
        fused AS (
            SELECT
                COALESCE(s.id, l.id) AS id,
                COALESCE(s.title, l.title) AS title,
                COALESCE(s.content, l.content) AS content,
                COALESCE(s.metadata, l.metadata) AS metadata,
                COALESCE(1.0 / (%(rrf_k)s + s.rank), 0.0) +
                COALESCE(1.0 / (%(rrf_k)s + l.rank), 0.0) AS rrf_score
            FROM semantic s
            FULL OUTER JOIN lexical l ON s.id = l.id
        )
        SELECT id, title, content, metadata, rrf_score
        FROM fused
        ORDER BY rrf_score DESC
        LIMIT %(top_k)s;
        """

        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    sql,
                    {
                        "tenant_id": tenant_id,
                        "embedding": embedding_literal,
                        "query": query,
                        "rrf_k": rrf_k,
                        "top_k": top_k,
                    },
                )
                rows = await cur.fetchall()

        # Normalize RRF score against theoretical max (2 / (rrf_k + 1)) for confidence gating
        max_possible = 2.0 / (rrf_k + 1)
        results: list[dict[str, Any]] = []
        for row in rows:
            doc_id, title, content, metadata, rrf_score = row
            results.append(
                {
                    "id": str(doc_id),
                    "title": title,
                    "content": content,
                    "metadata": metadata or {},
                    "score": round(float(rrf_score) / max_possible, 4),
                }
            )
        return results
