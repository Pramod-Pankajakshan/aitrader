import json
from functools import lru_cache
import boto3
from botocore.config import Config
from langchain_aws import ChatBedrockConverse
from app.core.config import settings
from app.resilience.retry import with_transient_retry


@lru_cache(maxsize=1)
def get_boto_config() -> Config:
    return Config(
        region_name=settings.aws_region,
        connect_timeout=settings.boto_connect_timeout,
        read_timeout=settings.boto_read_timeout,
        retries={
            "max_attempts": settings.boto_max_attempts,
            "mode": "adaptive",
        },
    )


@lru_cache(maxsize=1)
def get_bedrock_runtime_client():
    return boto3.client("bedrock-runtime", config=get_boto_config())


@lru_cache(maxsize=1)
def get_bedrock_agent_runtime_client():
    return boto3.client("bedrock-agent-runtime", config=get_boto_config())


@lru_cache(maxsize=1)
def get_fast_llm() -> ChatBedrockConverse:
    """Amazon Nova Micro (amazon.nova-micro-v1:0) for ultra-low-latency query rewrite & grounding checks."""
    return ChatBedrockConverse(
        model=settings.bedrock_fast_model_id,
        client=get_bedrock_runtime_client(),
        temperature=0.0,
        max_tokens=512,
    )


@lru_cache(maxsize=1)
def get_reasoning_llm() -> ChatBedrockConverse:
    """Claude 3.5 Sonnet v2 for multi-step reasoning, MCP tool orchestration, and grounded synthesis."""
    return ChatBedrockConverse(
        model=settings.bedrock_reasoning_model_id,
        client=get_bedrock_runtime_client(),
        temperature=0.1,
        max_tokens=2048,
    )


@with_transient_retry
async def embed_texts(texts: list[str], input_type: str = "search_query") -> list[list[float]]:
    """Generates 1024-d embeddings with Cohere Embed v3 on Amazon Bedrock."""
    client = get_bedrock_runtime_client()
    payload = {
        "texts": texts,
        "input_type": input_type,
        "truncate": "END",
    }
    response = client.invoke_model(
        modelId=settings.bedrock_embed_model_id,
        body=json.dumps(payload),
        contentType="application/json",
        accept="application/json",
    )
    body = json.loads(response["body"].read())
    return body["embeddings"]


@with_transient_retry
async def rerank_documents(query: str, documents: list[str], top_n: int | None = None) -> list[dict]:
    """Reranks candidate chunks using Cohere Rerank 3.5 via Amazon Bedrock Agent Runtime."""
    if not documents:
        return []
    client = get_bedrock_agent_runtime_client()
    rerank_model_arn = f"arn:aws:bedrock:{settings.aws_region}::foundation-model/{settings.bedrock_rerank_model_id}"
    response = client.rerank(
        queries=[{"type": "TEXT", "textQuery": {"text": query}}],
        sources=[
            {
                "type": "INLINE",
                "inlineDocumentSource": {
                    "type": "TEXT",
                    "textDocument": {"text": doc},
                },
            }
            for doc in documents
        ],
        rerankingConfiguration={
            "type": "BEDROCK_RERANKING_MODEL",
            "bedrockRerankingConfiguration": {
                "modelConfiguration": {"modelArn": rerank_model_arn},
                "numberOfResults": min(top_n or settings.rerank_top_n, len(documents)),
            },
        },
    )
    return response.get("results", [])
