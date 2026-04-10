from nodes.router import router_node


def test_router_structural_sets_query_type_and_intent():
    out = router_node({"query": "who calls run_query", "request_id": "t1", "mode": "cpu_first"})
    assert out["query_type"] == "structural"
    assert out["router_intent"] == "callers"
    assert out["router_confidence"] >= 0.8
    assert "route_taken" not in out


def test_router_where_defined_intent():
    out = router_node({"query": "where is router_node defined", "mode": "cpu_first"})
    assert out["query_type"] == "structural"
    assert out["router_intent"] == "where_defined"


def test_router_semantic_no_final_route():
    out = router_node(
        {
            "query": "explain how retry orchestration works",
            "mode": "gpu_first",
            "use_llm": True,
            "request_id": "t2",
        }
    )
    assert out["query_type"] == "semantic"
    assert "route_taken" not in out
