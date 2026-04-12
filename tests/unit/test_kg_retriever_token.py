"""Token extraction for caller/callee queries and bare symbols."""
from __future__ import annotations

import pytest

from nodes.kg_retriever import _extract_token


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("who calls run_query", "run_query"),
        ("where is router_node defined", "router_node"),
        ("router_node", "router_node"),
        ("who calls this method FooBar", "FooBar"),
        ("who calls this", ""),
    ],
)
def test_extract_token(query: str, expected: str) -> None:
    assert _extract_token(query) == expected
