import hashlib
from typing import Any
from psycopg_pool import AsyncConnectionPool
from app.core.config import settings
from app.models.bedrock import embed_texts, rerank_documents
from app.resilience.retry import with_transient_retry

_pool: AsyncConnectionPool | None = None


async def init_db_pool() -> AsyncConnectionPool:
    global _pool
    if _pool is None:
        _pool = AsyncConnectionPool(
            conninfo=settings.postgres_dsn,
            min_size=2,
            max_size=15,
            open=False,
        )
        await _pool.open()
    return _pool


async def close_db_pool() -> None:
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None


def get_db_pool() -> AsyncConnectionPool:
    if _pool is None:
        raise RuntimeError("Database connection pool not initialized.")
    return _pool


@with_transient_retry
async def upsert_document_chunks(
    tenant_id: str,
    source_uri: str,
    title: str,
    allowed_roles: list[str],
    chunks: list[str],
) -> dict[str, Any]:
    """Idempotently replaces stale chunks when document content changes."""
    full_text = "
".join(chunks)
    content_hash = hashlib.sha256(full_text.encode("utf-8")).hexdigest()
    pool = get_db_pool()

    async with pool.connection() as conn:
        async with conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT doc_id, content_hash
                    FROM documents
                    WHERE tenant_id = %s AND source_uri = %s
                    """,
                    (tenant_id, source_uri),
                )
                existing = await cur.fetchone()
                if existing and existing[1] == content_hash:
                    return {"status": "unchanged", "doc_id": str(existing[0]), "chunks": len(chunks)}

                await cur.execute(
                    """
                    INSERT INTO documents (tenant_id, source_uri, title, allowed_roles, content_hash, updated_at)
                    VALUES (%s, %s, %s, %s, %s, NOW())
                    ON CONFLICT (tenant_id, source_uri)
                    DO UPDATE SET
                        title = EXCLUDED.title,
                        allowed_roles = EXCLUDED.allowed_roles,
                        content_hash = EXCLUDED.content_hash,
                        updated_at = NOW()
                    RETURNING doc_id
                    """,
                    (tenant_id, source_uri, title, allowed_roles, content_hash),
                )
                doc_id = (await cur.fetchone())[0]

                # Remove stale vectors before inserting updated chunks
                await cur.execute("DELETE FROM document_chunks WHERE doc_id = %s", (doc_id,))

                embeddings = await embed_texts(chunks, input_type="search_document")
                for idx, (chunk_text, emb) in enumerate(zip(chunks, embeddings)):
                    emb_literal = "[" + ",".join(f"{x:.6f}" for x in emb) + "]"
                    await cur.execute(
                        """
                        INSERT INTO document_chunks (doc_id, tenant_id, chunk_index, content, allowed_roles, embedding)
                        VALUES (%s, %s, %s, %s, %s, %s::vector)
                        """,
                        (doc_id, tenant_id, idx, chunk_text, allowed_roles, emb_literal),
                    )

    return {"status": "upserted", "doc_id": str(doc_id), "chunks": len(chunks)}


@with_transient_retry
async def hybrid_rbac_search(
    query: str,
    tenant_id: str,
    user_roles: list[str],
    top_k: int | None = None,
) -> list[dict[str, Any]]:
    """Executes tenant + RBAC ACL filtered Dense + Lexical RRF search followed by Cohere Rerank."""
    k = top_k or settings.vector_top_k
    query_vec = (await embed_texts([query], input_type="search_query"))[0]
    vec_literal = "[" + ",".join(f"{x:.6f}" for x in query_vec) + "]"

    pool = get_db_pool()
    sql = """
    WITH dense AS (
        SELECT
            c.chunk_id,
            c.doc_id,
            d.title,
            d.source_uri,
            c.content,
            ROW_NUMBER() OVER (ORDER BY c.embedding <=> %s::vector) AS rnk
        FROM document_chunks c
        JOIN documents d ON d.doc_id = c.doc_id
        WHERE c.tenant_id = %s
          AND c.allowed_roles && %s::text[]
        ORDER BY c.embedding <=> %s::vector
        LIMIT %s
    ),
    lexical AS (
        SELECT
            c.chunk_id,
            c.doc_id,
            d.title,
            d.source_uri,
            c.content,
            ROW_NUMBER() OVER (ORDER BY ts_rank_cd(c.fts_tsv, plainto_tsquery('english', %s)) DESC) AS rnk
        FROM document_chunks c
        JOIN documents d ON d.doc_id = c.doc_id
        WHERE c.tenant_id = %s
          AND c.allowed_roles && %s::text[]
          AND c.fts_tsv @@ plainto_tsquery('english', %s)
        LIMIT %s
    ),
    rrf AS (
        SELECT
            COALESCE(dense.chunk_id, lexical.chunk_id) AS chunk_id,
            COALESCE(dense.doc_id, lexical.doc_id) AS doc_id,
            COALESCE(dense.title, lexical.title) AS title,
            COALESCE(dense.source_uri, lexical.source_uri) AS source_uri,
            COALESCE(dense.content, lexical.content) AS content,
            COALESCE(1.0 / (60 + dense.rnk), 0.0) + COALESCE(1.0 / (60 + lexical.rnk), 0.0) AS rrf_score
        FROM dense
        FULL OUTER JOIN lexical ON dense.chunk_id = lexical.chunk_id
    )
    SELECT chunk_id, doc_id, title, source_uri, content, rrf_score
    FROM rrf
    ORDER BY rrf_score DESC
    LIMIT %s;
    """

    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                sql,
                (
                    vec_literal,
                    tenant_id,
                    user_roles,
                    vec_literal,
                    k,
                    query,
                    tenant_id,
                    user_roles,
                    query,
                    k,
                    k,
                ),
            )
            rows = await cur.fetchall()

    candidates = [
        {
            "chunk_id": str(r[0]),
            "doc_id": str(r[1]),
            "title": r[2],
            "source_uri": r[3],
            "content": r[4],
            "rrf_score": float(r[5]),
        }
        for r in rows
    ]

    if not candidates:
        return []

    reranked = await rerank_documents(
        query=query,
        documents=[c["content"] for c in candidates],
        top_n=settings.rerank_top_n,
    )

    final_docs: list[dict[str, Any]] = []
    for item in reranked:
        idx = item["index"]
        doc = dict(candidates[idx])
        doc["rerank_score"] = float(item.get("relevanceScore", 0.0))
        final_docs.append(doc)

    return final_docs
