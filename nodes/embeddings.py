from __future__ import annotations

import hashlib
import json
import math
import threading
from typing import Any

import httpx

from config import get_settings


def embed_dim() -> int:
    """Vector width for ``kg_nodes.embedding`` (from ``EMBED_DIM`` / ``Settings.embed_dim``)."""
    return int(get_settings().embed_dim)


# Back-compat default for callers/tests that still read the constant (equals default config).
EMBED_DIM = 384

_st_model = None
_st_lock = threading.Lock()
_st_model_name: str | None = None


def _tokenize(text: str) -> list[str]:
    return [t for t in "".join(ch.lower() if ch.isalnum() else " " for ch in text).split() if t]


def _hash_embedding_vector(text: str, dim: int) -> list[float]:
    vec = [0.0] * dim
    tokens = _tokenize(text)
    if not tokens:
        return vec
    for tok in tokens:
        digest = hashlib.sha1(tok.encode("utf-8", errors="ignore")).digest()
        idx = int.from_bytes(digest[:4], "big") % dim
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0:
        vec = [v / norm for v in vec]
    return vec


def _embeddings_http_url(base: str) -> str:
    b = (base or "").strip().rstrip("/")
    if not b:
        return ""
    if b.endswith("/v1"):
        return f"{b}/embeddings"
    return f"{b}/v1/embeddings"


def _http_openai_shaped_embedding_vector(text: str, dim: int) -> list[float]:
    settings = get_settings()
    base = settings.embeddings_http_base_resolved()
    url = _embeddings_http_url(base)
    backend = (settings.embed_backend or "hash").strip().lower()
    if not url:
        raise RuntimeError(
            f"embed_backend={backend!r} requires a base URL: set EMBED_API_BASE_URL or "
            "OLLAMA_BASE_URL (ollama) / OPENAI_BASE_URL (openai) / OPENAI_BASE_URL or LOCAL_OSS_BASE_URL (openai_compatible)."
        )
    key = settings.embed_api_key_resolved()
    model = (settings.embed_model or "").strip()
    if not model:
        raise RuntimeError(
            f"embed_backend={backend!r} requires EMBED_MODEL (e.g. nomic-embed-text, text-embedding-3-small)"
        )
    max_c = int(settings.embed_http_max_input_chars)
    inp = text if len(text) <= max_c else text[:max_c]
    body: dict[str, Any] = {"model": model, "input": inp}
    # OpenAI text-embedding-3-* accepts ``dimensions``; match schema ``dim`` (see EMBED_DIM).
    mlow = model.lower()
    if "embedding-3" in mlow or "embedding_3" in mlow:
        body["dimensions"] = dim
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    timeout = max(5.0, float(settings.embed_http_timeout_ms) / 1000.0)
    verify = not settings.llm_force_insecure_ssl
    with httpx.Client(timeout=timeout, verify=verify) as client:
        r = client.post(url, headers=headers, content=json.dumps(body))
    try:
        r.raise_for_status()
    except httpx.HTTPStatusError as e:
        if e.response is not None and e.response.status_code == 400:
            tail = ""
            try:
                tail = (e.response.text or "")[:600]
            except Exception:  # noqa: BLE001
                pass
            raise RuntimeError(
                "Embeddings HTTP 400 — often the embedding server's max **tokens** is smaller than "
                f"this request (sent first {max_c} chars of a longer string). Lower **EMBED_HTTP_MAX_INPUT_CHARS** "
                "(e.g. 1500–2000 for 512-token vLLM pooling models), or use a model with a larger context. "
                f"Server response (truncated): {tail!r}"
            ) from e
        raise
    data = r.json()
    rows = data.get("data")
    if not isinstance(rows, list) or not rows:
        raise RuntimeError(f"embeddings response missing data: {data!r}"[:500])
    emb = rows[0].get("embedding")
    if not isinstance(emb, list) or not emb:
        raise RuntimeError("embeddings response missing embedding vector")
    out = [float(x) for x in emb]
    if len(out) > dim and settings.embed_allow_truncate:
        out = out[:dim]
    if len(out) != dim:
        raise RuntimeError(
            f"Embedding length {len(out)} != configured embed_dim={dim}. "
            "Use a model that outputs this width, set EMBED_DIM to match the model, "
            f"set EMBED_ALLOW_TRUNCATE=true to take the first {dim} dims (lossy), "
            "or keep EMBED_BACKEND=hash."
        )
    n = math.sqrt(sum(v * v for v in out))
    if n > 0:
        out = [v / n for v in out]
    return out


def _sentence_transformer_vector(text: str, dim: int) -> list[float]:
    global _st_model, _st_model_name
    settings = get_settings()
    model_name = (settings.embed_model or "all-MiniLM-L6-v2").strip()
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError as e:
        raise RuntimeError(
            'embed_backend=sentence_transformers requires sentence-transformers. '
            'Install with: pip install "codegraph[embed]" or pip install sentence-transformers'
        ) from e
    with _st_lock:
        if _st_model is None or _st_model_name != model_name:
            _st_model = SentenceTransformer(model_name)
            _st_model_name = model_name
    vec = _st_model.encode(text or "", normalize_embeddings=True)
    try:
        out = vec.tolist()  # type: ignore[union-attr]
    except Exception:
        out = list(vec)  # type: ignore[arg-type]
    outf = [float(x) for x in out]
    if len(outf) != dim:
        raise RuntimeError(
            f"SentenceTransformer {model_name!r} produced len={len(outf)}; "
            f"configured embed_dim is {dim}. Pick a matching model or set EMBED_DIM."
        )
    return outf


def embedding_vector(text: str, dim: int | None = None) -> list[float]:
    """
    Embedding for ingest + vector queries. Width must match ``Settings.embed_dim`` and
    ``kg_nodes.embedding`` (``EMBED_DIM`` in environment).

    Controlled by ``EMBED_BACKEND`` / ``EMBED_PROVIDER``:

    - ``hash`` — fast deterministic vector (default).
    - ``openai`` — HTTP ``POST .../v1/embeddings``; base = ``EMBED_API_BASE_URL`` or ``OPENAI_BASE_URL``.
    - ``openai_compatible`` — same HTTP shape; base = ``EMBED_API_BASE_URL`` or ``OPENAI_BASE_URL`` or ``LOCAL_OSS_BASE_URL``.
    - ``ollama`` — same HTTP shape (Ollama OpenAI compatibility); base = ``EMBED_API_BASE_URL`` or ``OLLAMA_BASE_URL``.
    - ``sentence_transformers`` — local ``SentenceTransformer(EMBED_MODEL)`` (optional dependency).
    """
    schema_dim = embed_dim()
    if dim is None:
        dim = schema_dim
    if dim != schema_dim:
        raise ValueError(f"dim must match configured embed_dim={schema_dim}, got {dim}")
    settings = get_settings()
    backend = (settings.embed_backend or "hash").strip().lower()
    if backend == "hash":
        return _hash_embedding_vector(text, dim)
    if backend in ("openai", "openai_compatible", "ollama"):
        return _http_openai_shaped_embedding_vector(text, dim)
    if backend == "sentence_transformers":
        return _sentence_transformer_vector(text, dim)
    raise ValueError(
        f"Unknown embed_backend={backend!r}. Use hash, openai, openai_compatible, ollama, or sentence_transformers."
    )


def embedding_literal(text: str, dim: int | None = None) -> str:
    vec = embedding_vector(text, dim=dim)
    return "[" + ",".join(f"{v:.6f}" for v in vec) + "]"
