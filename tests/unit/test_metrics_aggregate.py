"""evaluation.metrics aggregate_runs extended fields."""
from __future__ import annotations

from evaluation.metrics import aggregate_runs


def test_aggregate_runs_cpu_and_hit_fraction() -> None:
    rows = [
        {
            "latency_e2e_ms": 100.0,
            "latency_kg_ms": 10.0,
            "latency_llm_ms": 0.0,
            "kg_hits": 2,
            "route_taken": "kg_only",
            "cpu_process_time_ms": 5.0,
        },
        {
            "latency_e2e_ms": 200.0,
            "latency_kg_ms": 20.0,
            "latency_llm_ms": 50.0,
            "kg_hits": 0,
            "route_taken": "kg_plus_llm",
            "cpu_process_time_ms": 8.0,
        },
    ]
    s = aggregate_runs(rows)
    assert s["fraction_kg_hits_positive"] == 0.5
    assert s["avg_cpu_process_time_ms"] > 0.0
    assert "p90_e2e_ms" in s
    assert "p90_cpu_process_time_ms" in s
