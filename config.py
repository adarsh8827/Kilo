from __future__ import annotations

from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    env: Literal["development", "production"] = "development"

    postgres_dsn: str = "postgresql://postgres:postgres@localhost:5432/codegraph"
    pgvector_enabled: bool = True

    llm_provider: str = "none"  # none|ollama|openai_compatible|local_oss
    llm_timeout_ms: int = 120000
    llm_force_insecure_ssl: bool = True

    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "llama3.2"

    openai_base_url: str = "http://127.0.0.1:8001/v1"
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"

    local_oss_base_url: str = "http://127.0.0.1:8080/v1"
    local_oss_api_key: str = ""
    local_oss_model: str = "qwen2.5-coder:7b"

    embed_provider: str = "local"  # local|openai
    embed_model: str = "all-MiniLM-L6-v2"

    confidence_threshold: float = 0.8
    semantic_similarity_threshold: float = 0.45

    telemetry_enabled: bool = True
    metrics_enabled: bool = True

    supported_extensions: str = ".py,.js,.ts,.tsx,.jsx,.go,.java,.rs,.c,.h,.cpp,.hpp,.cs,.rb,.php"


def get_settings() -> Settings:
    return Settings()
