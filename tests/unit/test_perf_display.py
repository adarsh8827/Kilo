from __future__ import annotations

from monitoring.perf_display import (
    api_payload_to_compare_row,
    compare_row_from_out,
    format_demo_five_block,
    llm_was_used,
)


def test_llm_was_used_respects_skip_flag() -> None:
    out = {
        "route_taken": "kg_plus_llm",
        "llm_response": "",
        "llm_skipped_no_provider": True,
        "metrics": {"latency_llm_ms": 0.01},
    }
    assert llm_was_used(out) is False


def test_compare_row_from_out_shape() -> None:
    out = {
        "mode": "cpu_first",
        "route_taken": "kg_only",
        "kg_hits": 2,
        "metrics": {
            "latency_e2e_ms": 10.0,
            "latency_kg_ms": 3.0,
            "latency_llm_ms": 0.0,
            "cpu_process_time_ms": 2.0,
            "evidence_files_count": 1.0,
            "demo_perf": {
                "gpu_util_pct_during": 4.0,
                "gpu_mem_used_mb_during": 100.0,
                "gpu_cards": [{"gpu_id": 0}],
            },
        },
    }
    row = compare_row_from_out(out, requested_mode="cpu_first")
    assert row["requested_mode"] == "cpu_first"
    assert row["gpu_util_pct_during"] == 4.0
    assert row["used_llm"] is False


def test_api_payload_to_compare_row() -> None:
    data = {
        "route_taken": "kg_plus_llm",
        "kg_hits": 0,
        "metrics": {"latency_llm_ms": 40.0, "demo_perf": {"gpu_util_pct_during": 12.0}},
    }
    row = api_payload_to_compare_row(data, requested_mode="gpu_first")
    assert row["used_llm"] is True


def test_format_demo_five_block_monitoring_off() -> None:
    out = {
        "mode": "cpu_first",
        "route_taken": "kg_only",
        "kg_hits": 0,
        "kg_results": [],
        "metrics": {"latency_e2e_ms": 1.0, "latency_router_ms": 0.1, "latency_kg_ms": 0.5},
    }
    txt = format_demo_five_block(out, demo_monitoring_enabled=False, llm_provider="none")
    assert "--- ROUTE ---" in txt
    assert "--- LATENCY ---" in txt
    assert "--- CPU ---" in txt
    assert "--- GPU CARDS ---" in txt
    assert "--- SUMMARY ---" in txt
    assert "Monitoring OFF" in txt
