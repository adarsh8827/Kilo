from __future__ import annotations

import re
from typing import Literal

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def parse_demo_gpu_ids(raw: str) -> list[int]:
    """Parse ``DEMO_GPU_IDS`` / ``DEMO_GPU_ID`` like ``0`` or ``3,4,5,6`` (commas or semicolons)."""
    if not raw or not str(raw).strip():
        return [0]
    out: list[int] = []
    seen: set[int] = set()
    for part in re.split(r"[,;\s]+", str(raw).strip()):
        p = part.strip()
        if not p:
            continue
        try:
            i = int(p)
        except ValueError:
            continue
        if i not in seen:
            seen.add(i)
            out.append(i)
    return out if out else [0]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    env: Literal["development", "production"] = "development"

    postgres_dsn: str = "postgresql://postgres:postgres@localhost:5432/codegraph"

    @field_validator("postgres_dsn")
    @classmethod
    def _postgres_dsn_non_empty(cls, v: str) -> str:
        if not (v or "").strip():
            raise ValueError("postgres_dsn must be non-empty (set POSTGRES_DSN in .env)")
        return v.strip()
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

    # Embeddings: vector length for kg_nodes.embedding (pgvector) and all embedding_* paths.
    # Must match the model output (after truncate if used). Common: 384 (MiniLM, many defaults), 512 (e.g. MRL / prod models).
    embed_dim: int = Field(default=384, ge=64, le=4096)
    # hash = deterministic; openai|openai_compatible|ollama = POST .../v1/embeddings (OpenAI-shaped);
    # sentence_transformers = local MiniLM-class.
    embed_backend: str = Field(
        default="hash",
        validation_alias=AliasChoices("EMBED_BACKEND", "EMBED_PROVIDER"),
    )
    embed_model: str = "all-MiniLM-L6-v2"
    # Empty → reuse OpenAI-compatible chat settings for the embeddings HTTP call.
    embed_api_base_url: str = ""
    embed_api_key: str = ""
    embed_http_timeout_ms: int = Field(default=120_000, ge=5_000)
    # Max characters sent as ``input`` to POST .../v1/embeddings (full string is built in ingest from
    # signature + raw_text + …). Lower this for servers with a strict token cap (e.g. vLLM pooling
    # models with max 512 tokens → try 1500–2000). Default 32000 matches prior hard cap.
    embed_http_max_input_chars: int = Field(default=32_000, ge=256, le=100_000)
    # Reserved / future use; text-embedding-3-* requests use ``embed_dim`` for the API ``dimensions`` field.
    embed_openai_dimensions: int = Field(default=384, ge=64, le=4096)
    # When True, HTTP embeddings longer than embed_dim are truncated to the first embed_dim floats and
    # re-normalized (lossy; e.g. Ollama embeddinggemma emits 768-dim vectors while embed_dim is 384 or 512).
    embed_allow_truncate: bool = False

    @field_validator("embed_backend", mode="before")
    @classmethod
    def _normalize_embed_backend(cls, v: object) -> str:
        s = str(v or "hash").strip().lower()
        if s in ("local", "hash", "deterministic", ""):
            return "hash"
        if s in ("openai", "api"):
            return "openai"
        if s in ("openai_compatible", "openai-compatible", "compatible", "vllm", "lmstudio"):
            return "openai_compatible"
        if s in ("ollama",):
            return "ollama"
        if s in ("sentence_transformers", "sentence-transformers", "st"):
            return "sentence_transformers"
        return s

    def embed_api_base_resolved(self) -> str:
        """Legacy: OpenAI-shaped URL for embeddings when not using explicit per-backend resolution."""
        return (self.embed_api_base_url or "").strip() or self.openai_base_url

    def embeddings_http_base_resolved(self) -> str:
        """Base URL for ``POST .../v1/embeddings`` (no trailing slash)."""
        explicit = (self.embed_api_base_url or "").strip()
        if explicit:
            return explicit.rstrip("/")
        b = (self.embed_backend or "hash").strip().lower()
        if b == "ollama":
            return (self.ollama_base_url or "").strip().rstrip("/")
        if b == "openai_compatible":
            o = (self.openai_base_url or "").strip()
            if o:
                return o.rstrip("/")
            return (self.local_oss_base_url or "").strip().rstrip("/")
        return (self.openai_base_url or "").strip().rstrip("/")

    def embed_api_key_resolved(self) -> str:
        explicit = (self.embed_api_key or "").strip()
        if explicit:
            return explicit
        b = (self.embed_backend or "hash").strip().lower()
        if b == "ollama":
            return ""
        if b == "openai_compatible":
            o = (self.openai_api_key or "").strip()
            if o:
                return o
            return (self.local_oss_api_key or "").strip()
        return (self.openai_api_key or "").strip()

    confidence_threshold: float = 0.8
    semantic_similarity_threshold: float = 0.45

    telemetry_enabled: bool = True
    metrics_enabled: bool = True

    # Demo POC: sampled CPU/GPU metrics (see monitoring/ and ARCHITECTURE_AND_RUNBOOK.md)
    demo_monitoring_enabled: bool = False
    # Background snapshots for the whole run_query window (0 = node pre/post only).
    demo_monitor_poll_interval_sec: float = Field(default=0.15, ge=0.0)
    # Comma-separated GPU indices to sample every tick (e.g. 3,4,5,6). Env: DEMO_GPU_IDS or DEMO_GPU_ID.
    demo_gpu_ids: str = Field(default="0", validation_alias=AliasChoices("DEMO_GPU_IDS", "DEMO_GPU_ID"))
    demo_model_display_name: str = ""  # empty = derive from active LLM provider model

    @field_validator("demo_gpu_ids", mode="before")
    @classmethod
    def _coerce_demo_gpu_ids(cls, v: object) -> str:
        if v is None:
            return "0"
        return str(v).strip() or "0"

    def demo_gpu_indices(self) -> list[int]:
        return parse_demo_gpu_ids(self.demo_gpu_ids)

    @property
    def demo_gpu_id(self) -> int:
        """First index in ``demo_gpu_indices`` (legacy single-GPU field)."""
        xs = self.demo_gpu_indices()
        return xs[0] if xs else 0

    supported_extensions: str = ".py,.js,.ts,.tsx,.jsx,.go,.java,.rs,.c,.h,.cpp,.hpp,.cs,.rb,.php"


def get_settings() -> Settings:
    return Settings()
