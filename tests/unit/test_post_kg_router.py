import pytest

from nodes.post_kg_router import decide_route_after_kg


@pytest.mark.parametrize(
    ("mode", "use_llm", "query_type", "kg_hits", "router_suggest_llm", "expected"),
    [
        ("cpu_first", False, "structural", 3, False, "kg_only"),
        ("cpu_first", False, "structural", 0, False, "kg_only"),
        ("cpu_first", True, "structural", 0, False, "kg_plus_llm"),
        ("cpu_first", True, "structural", 2, False, "kg_only"),
        ("cpu_first", False, "semantic", 0, False, "kg_only"),
        ("cpu_first", True, "semantic", 0, False, "kg_plus_llm"),
        ("gpu_first", False, "structural", 0, False, "kg_only"),
        ("gpu_first", True, "semantic", 0, False, "kg_only"),
        ("gpu_first", True, "semantic", 2, False, "kg_plus_llm"),
        ("vector_rag", False, "semantic", 5, False, "kg_only"),
        ("vector_rag", True, "semantic", 5, False, "kg_plus_llm"),
        ("hybrid", False, "semantic", 10, False, "kg_only"),
        ("hybrid", True, "semantic", 10, False, "kg_plus_llm"),
    ],
)
def test_decide_route_after_kg_matrix(mode, use_llm, query_type, kg_hits, router_suggest_llm, expected):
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


def test_post_kg_router_node_sets_route():
    from nodes.post_kg_router import post_kg_router_node

    out = post_kg_router_node(
        {
            "request_id": "r1",
            "query_type": "structural",
            "mode": "cpu_first",
            "use_llm": False,
            "kg_results": [{"id": 1}],
            "kg_hits": 1,
            "router_confidence": 0.9,
        }
    )
    assert out["route_taken"] == "kg_only"
    assert "t_after_post_kg_router" in out
