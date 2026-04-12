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
    assert out.get("router_suggest_llm") is True


def test_router_bare_symbol_is_structural_where_defined():
    out = router_node({"query": "run_query", "mode": "auto", "request_id": "t3"})
    assert out["query_type"] == "structural"
    assert out["router_intent"] == "where_defined"
    assert out.get("router_suggest_llm") is False


def test_router_bare_symbol_dotted():
    out = router_node({"query": "pkg.mod.MyClass", "mode": "cpu_first", "request_id": "t4"})
    assert out["query_type"] == "structural"
    assert out["router_intent"] == "where_defined"


def test_router_inherits_intent():
    out = router_node(
        {"query": "which classes inherit BaseException", "mode": "cpu_first", "request_id": "t5"}
    )
    assert out["query_type"] == "structural"
    assert out["router_intent"] == "inherits"


def test_router_list_symbols_intent():
    out = router_node({"query": "symbols in file main.py", "mode": "cpu_first", "request_id": "t6"})
    assert out["query_type"] == "structural"
    assert out["router_intent"] == "list_symbols"


def test_router_dependencies_intent():
    out = router_node(
        {"query": "what is the impact of changing run_query", "mode": "auto", "request_id": "t7"}
    )
    assert out["query_type"] == "structural"
    assert out["router_intent"] == "dependencies"
