from __future__ import annotations

import hashlib
import math


EMBED_DIM = 384


def _tokenize(text: str) -> list[str]:
    return [t for t in "".join(ch.lower() if ch.isalnum() else " " for ch in text).split() if t]


def embedding_vector(text: str, dim: int = EMBED_DIM) -> list[float]:
    """Deterministic lightweight embedding for local retrieval."""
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


def embedding_literal(text: str, dim: int = EMBED_DIM) -> str:
    vec = embedding_vector(text, dim=dim)
    return "[" + ",".join(f"{v:.6f}" for v in vec) + "]"

