"""Embeddings used for ingest + vector_rag / hybrid / gpu_first semantic path."""
from __future__ import annotations

import math

import pytest

from nodes.embeddings import EMBED_DIM, embedding_literal, embedding_vector


def test_embedding_dimension_is_384():
    assert EMBED_DIM == 384
    assert len(embedding_vector("")) == 384
    assert len(embedding_vector("hello code graph")) == 384


def test_embedding_literal_has_384_components():
    s = embedding_literal("test query")
    assert s.startswith("[") and s.endswith("]")
    parts = [float(x) for x in s.strip("[]").split(",")]
    assert len(parts) == 384


def test_non_empty_embedding_is_l2_normalized():
    vec = embedding_vector("some tokens here")
    n = math.sqrt(sum(v * v for v in vec))
    assert n == pytest.approx(1.0, abs=1e-5)


def test_deterministic_same_input():
    assert embedding_vector("alpha") == embedding_vector("alpha")
    assert embedding_literal("beta") == embedding_literal("beta")
