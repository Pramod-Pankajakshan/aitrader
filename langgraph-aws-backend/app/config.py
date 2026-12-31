from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = "development"
    log_level: str = "INFO"
    recursion_limit: int = 25

    database_url: str = "postgresql://postgres:postgres@localhost:5432/agent_db"
    db_pool_min_size: int = 2
    db_pool_max_size: int = 20

    aws_region: str = "us-east-1"
    bedrock_chat_model_id: str = "anthropic.claude-3-7-sonnet-20250219-v1:0"
    bedrock_embed_model_id: str = "amazon.titan-embed-text-v2:0"

    jwt_secret: str = "change-me-in-production"
    jwt_algorithm: str = "HS256"

    retrieval_confidence_threshold: float = 0.55


@lru_cache
def get_settings() -> Settings:
    return Settings()
