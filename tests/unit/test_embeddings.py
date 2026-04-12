"""Embeddings used for ingest + vector_rag / hybrid / gpu_first semantic path."""
from __future__ import annotations

import json
import math
from unittest.mock import MagicMock, patch

import pytest

from nodes.embeddings import embed_dim, embedding_literal, embedding_vector


@pytest.fixture(autouse=True)
def _embed_backend_hash(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EMBED_BACKEND", "hash")
    monkeypatch.setenv("EMBED_DIM", "384")


def test_embedding_dimension_default_384():
    assert embed_dim() == 384
    assert len(embedding_vector("")) == 384
    assert len(embedding_vector("hello code graph")) == 384


def test_embedding_literal_component_count_matches_embed_dim():
    s = embedding_literal("test query")
    assert s.startswith("[") and s.endswith("]")
    parts = [float(x) for x in s.strip("[]").split(",")]
    assert len(parts) == 384


def test_embedding_dim_512_hash_backend(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("EMBED_BACKEND", "hash")
    monkeypatch.setenv("EMBED_DIM", "512")
    assert embed_dim() == 512
    assert len(embedding_vector("prod width")) == 512
    assert len(embedding_literal("x").strip("[]").split(",")) == 512


def test_non_empty_embedding_is_l2_normalized():
    vec = embedding_vector("some tokens here")
    n = math.sqrt(sum(v * v for v in vec))
    assert n == pytest.approx(1.0, abs=1e-5)


def test_deterministic_same_input():
    assert embedding_vector("alpha") == embedding_vector("alpha")
    assert embedding_literal("beta") == embedding_literal("beta")


def test_embedding_vector_rejects_non_schema_dim():
    with pytest.raises(ValueError, match="embed_dim"):
        embedding_vector("x", dim=128)


def test_openai_backend_returns_384(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("EMBED_PROVIDER", raising=False)
    monkeypatch.setenv("EMBED_BACKEND", "openai")
    monkeypatch.setenv("EMBED_MODEL", "text-embedding-3-small")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    vec384 = [0.1] * 384
    mock_resp = MagicMock()
    mock_resp.raise_for_status = MagicMock()
    mock_resp.json = MagicMock(return_value={"data": [{"embedding": vec384}]})
    mock_client = MagicMock()
    mock_client.__enter__ = MagicMock(return_value=mock_client)
    mock_client.__exit__ = MagicMock(return_value=False)
    mock_client.post = MagicMock(return_value=mock_resp)
    with patch("nodes.embeddings.httpx.Client", return_value=mock_client):
        out = embedding_vector("hello")
    assert len(out) == 384
    n = math.sqrt(sum(v * v for v in out))
    assert n == pytest.approx(1.0, abs=1e-5)
    mock_client.post.assert_called_once()
    call_kw = mock_client.post.call_args
    body = json.loads(call_kw[1]["content"])
    assert body["model"] == "text-embedding-3-small"
    assert body["dimensions"] == 384  # matches EMBED_DIM


def test_openai_embedding_3_requests_dim_from_embed_dim(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("EMBED_BACKEND", "openai")
    monkeypatch.setenv("EMBED_DIM", "512")
    monkeypatch.setenv("EMBED_MODEL", "text-embedding-3-small")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    vec512 = [0.05] * 512
    mock_resp = MagicMock()
    mock_resp.raise_for_status = MagicMock()
    mock_resp.json = MagicMock(return_value={"data": [{"embedding": vec512}]})
    mock_client = MagicMock()
    mock_client.__enter__ = MagicMock(return_value=mock_client)
    mock_client.__exit__ = MagicMock(return_value=False)
    mock_client.post = MagicMock(return_value=mock_resp)
    with patch("nodes.embeddings.httpx.Client", return_value=mock_client):
        out = embedding_vector("hello")
    assert len(out) == 512
    body = json.loads(mock_client.post.call_args[1]["content"])
    assert body["dimensions"] == 512


def test_openai_backend_truncates_input_to_embed_http_max_input_chars(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("EMBED_BACKEND", "openai")
    monkeypatch.setenv("EMBED_HTTP_MAX_INPUT_CHARS", "300")
    monkeypatch.setenv("EMBED_MODEL", "text-embedding-3-small")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    vec384 = [0.1] * 384
    mock_resp = MagicMock()
    mock_resp.raise_for_status = MagicMock()
    mock_resp.json = MagicMock(return_value={"data": [{"embedding": vec384}]})
    mock_client = MagicMock()
    mock_client.__enter__ = MagicMock(return_value=mock_client)
    mock_client.__exit__ = MagicMock(return_value=False)
    mock_client.post = MagicMock(return_value=mock_resp)
    long = "x" * 500
    with patch("nodes.embeddings.httpx.Client", return_value=mock_client):
        embedding_vector(long)
    body = json.loads(mock_client.post.call_args[1]["content"])
    assert len(body["input"]) == 300


def test_config_embed_backend_aliases(monkeypatch: pytest.MonkeyPatch):
    from config import Settings

    monkeypatch.delenv("EMBED_BACKEND", raising=False)
    monkeypatch.setenv("EMBED_PROVIDER", "local")
    s = Settings(_env_file=None)
    assert s.embed_backend == "hash"


def test_embeddings_http_base_ollama(monkeypatch: pytest.MonkeyPatch):
    from config import Settings

    monkeypatch.setenv("EMBED_BACKEND", "ollama")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://ollama.test:11434")
    monkeypatch.delenv("EMBED_API_BASE_URL", raising=False)
    s = Settings(_env_file=None)
    assert s.embeddings_http_base_resolved() == "http://ollama.test:11434"


def test_embeddings_http_base_openai_compatible_prefers_openai_url(monkeypatch: pytest.MonkeyPatch):
    from config import Settings

    monkeypatch.setenv("EMBED_BACKEND", "openai_compatible")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://openai.gateway/v1")
    monkeypatch.setenv("LOCAL_OSS_BASE_URL", "http://local.oss/v1")
    monkeypatch.delenv("EMBED_API_BASE_URL", raising=False)
    s = Settings(_env_file=None)
    assert s.embeddings_http_base_resolved() == "http://openai.gateway/v1"


def test_embeddings_http_base_openai_compatible_falls_back_local_oss(monkeypatch: pytest.MonkeyPatch):
    from config import Settings

    monkeypatch.setenv("EMBED_BACKEND", "openai_compatible")
    monkeypatch.setenv("OPENAI_BASE_URL", "")
    monkeypatch.setenv("LOCAL_OSS_BASE_URL", "http://127.0.0.1:8080/v1")
    monkeypatch.delenv("EMBED_API_BASE_URL", raising=False)
    s = Settings(_env_file=None)
    assert s.embeddings_http_base_resolved() == "http://127.0.0.1:8080/v1"


def test_embed_api_key_openai_compatible_local_oss_key(monkeypatch: pytest.MonkeyPatch):
    from config import Settings

    monkeypatch.setenv("EMBED_BACKEND", "openai_compatible")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setenv("LOCAL_OSS_API_KEY", "oss-secret")
    monkeypatch.delenv("EMBED_API_KEY", raising=False)
    s = Settings(_env_file=None)
    assert s.embed_api_key_resolved() == "oss-secret"
