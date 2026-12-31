from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = "dev"
    aws_region: str = "us-east-1"

    # Pinned Bedrock Model IDs (Stage 2 & Stage 3)
    bedrock_fast_model_id: str = "amazon.nova-micro-v1:0"
    bedrock_reasoning_model_id: str = "anthropic.claude-3-5-sonnet-20241022-v2:0"
    bedrock_embed_model_id: str = "cohere.embed-english-v3"
    bedrock_rerank_model_id: str = "cohere.rerank-v3-5:0"

    # Database & Retrieval
    postgres_dsn: str = "postgresql://postgres:postgres@localhost:5432/agent_rag"
    vector_top_k: int = 12
    rerank_top_n: int = 5
    min_confidence_threshold: float = 0.55

    # MCP Server Registry (JSON string)
    mcp_servers_json: str = "{}"

    # Resilience & Retry Policies
    max_retry_attempts: int = 4
    boto_max_attempts: int = 5
    boto_read_timeout: int = 30
    boto_connect_timeout: int = 5


settings = Settings()
