"""synthesiser: KG fallback when LLM empty / gpu_first no evidence."""
from __future__ import annotations

from unittest.mock import patch

from nodes.synthesiser import synthesiser_node


def test_synthesiser_uses_kg_when_llm_empty_string() -> None:
    state = {
        "kg_results": [{"type": "fn", "fqn": "foo", "file_path": "a.py", "start_line": 1}],
        "llm_response": "   ",
        "router_intent": "where_defined",
        "route_taken": "kg_only",
        "t_start": 0.0,
        "t_cpu_start": 0.0,
        "t_after_router": 0.01,
        "t_after_kg": 0.02,
        "t_after_llm": 0.02,
        "monitor_trace": [],
    }
    with patch("nodes.synthesiser.get_settings") as gs:
        gs.return_value.demo_monitoring_enabled = False
        out = synthesiser_node(state)
    assert "KG results" in (out.get("final_answer") or "")
    assert "foo" in out.get("final_answer", "")


def test_synthesiser_gpu_first_no_kg_message() -> None:
    state = {
        "kg_results": [],
        "llm_response": "",
        "mode": "gpu_first",
        "route_taken": "kg_only",
        "router_intent": "where_defined",
        "t_start": 0.0,
        "t_cpu_start": 0.0,
        "t_after_router": 0.01,
        "t_after_kg": 0.02,
        "t_after_llm": 0.02,
        "monitor_trace": [],
    }
    with patch("nodes.synthesiser.get_settings") as gs:
        gs.return_value.demo_monitoring_enabled = False
        out = synthesiser_node(state)
    fa = out.get("final_answer") or ""
    assert "No matching code found in KG" in fa
    assert "gpu_first" in fa.lower()
