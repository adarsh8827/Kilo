"""post_kg_router: auto mode picks kg_only vs kg_plus_llm from hits and flags."""
from __future__ import annotations

import pytest

from nodes.post_kg_router import decide_route_after_kg


@pytest.mark.parametrize(
    ("mode", "use_llm", "query_type", "kg_hits", "router_suggest_llm", "expected"),
    [
        ("auto", False, "structural", 3, False, "kg_only"),
        ("auto", False, "structural", 0, False, "kg_only"),
        ("auto", False, "semantic", 2, False, "kg_only"),
        ("auto", False, "semantic", 0, False, "kg_only"),
        ("auto", True, "structural", 2, False, "kg_plus_llm"),
        ("auto", False, "structural", 2, True, "kg_plus_llm"),
    ],
)
def test_decide_route_auto(
    mode: str,
    use_llm: bool,
    query_type: str,
    kg_hits: int,
    router_suggest_llm: bool,
    expected: str,
) -> None:
    assert (
        decide_route_after_kg(
            mode=mode,
            use_llm=use_llm,
            query_type=query_type,
            kg_hits=kg_hits,
            router_suggest_llm=router_suggest_llm,
        )
        == expected
    )
