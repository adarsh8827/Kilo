"""post_kg_router edge cases for demo trust."""
from __future__ import annotations

import pytest

from nodes.post_kg_router import decide_route_after_kg, post_kg_router_node


def test_gpu_first_zero_kg_is_kg_only() -> None:
    assert (
        decide_route_after_kg(
            mode="gpu_first",
            use_llm=True,
            query_type="semantic",
            kg_hits=0,
            router_suggest_llm=False,
        )
        == "kg_only"
    )


def test_gpu_first_positive_kg_is_kg_plus_llm() -> None:
    assert (
        decide_route_after_kg(
            mode="gpu_first",
            use_llm=True,
            query_type="semantic",
            kg_hits=3,
            router_suggest_llm=False,
        )
        == "kg_plus_llm"
    )


def test_post_kg_router_node_gpu_first_zero() -> None:
    out = post_kg_router_node(
        {
            "request_id": "r",
            "query_type": "semantic",
            "mode": "gpu_first",
            "use_llm": True,
            "kg_results": [],
            "kg_hits": 0,
        }
    )
    assert out["route_taken"] == "kg_only"
