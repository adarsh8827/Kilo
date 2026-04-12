"""CLI compare table + winner (perf_display)."""
from __future__ import annotations

from monitoring.perf_display import compare_winner_summary, format_cli_compare_table


def test_format_cli_compare_table_shape() -> None:
    rows = [
        {
            "mode": "cpu_first",
            "route_taken": "kg_only",
            "kg_hits": 8,
            "latency_e2e_ms": 312.0,
            "latency_kg_ms": 241.0,
            "latency_llm_ms": 0.0,
            "cpu_process_time_ms": 128.0,
            "gpu_cards": [
                {"util_during_pct": 2.0, "mem_mb_during": 0.0},
                {"util_during_pct": 68.0, "mem_mb_during": 5900.0},
            ],
        },
        {
            "mode": "gpu_first",
            "route_taken": "kg_plus_llm",
            "kg_hits": 8,
            "latency_e2e_ms": 14000.0,
            "latency_kg_ms": 233.0,
            "latency_llm_ms": 13500.0,
            "cpu_process_time_ms": 188.0,
            "gpu_util_pct_during": 74.0,
            "gpu_mem_used_mb_during": 6144.0,
        },
    ]
    txt = format_cli_compare_table("who calls run_query?", rows)
    assert "who calls run_query?" in txt
    assert "cpu_first" in txt
    assert "gpu_first" in txt
    assert "2%/68%" in txt


def test_compare_winner_picks_lowest_e2e() -> None:
    rows = [
        {"mode": "gpu_first", "latency_e2e_ms": 500.0, "route_taken": "kg_plus_llm"},
        {"mode": "cpu_first", "latency_e2e_ms": 10.0, "route_taken": "kg_only"},
    ]
    w = compare_winner_summary(rows)
    assert "cpu_first" in w
    assert "10" in w or "10.0" in w
