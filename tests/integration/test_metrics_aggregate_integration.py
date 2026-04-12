from evaluation.metrics import aggregate_by_mode, aggregate_runs


def test_aggregate_runs():
    rows = [
        {
            "route_taken": "kg_only",
            "mode": "cpu_first",
            "latency_e2e_ms": 20,
            "latency_kg_ms": 8,
            "latency_llm_ms": 0,
            "kg_hits": 2,
        },
        {
            "route_taken": "kg_plus_llm",
            "mode": "gpu_first",
            "latency_e2e_ms": 120,
            "latency_kg_ms": 15,
            "latency_llm_ms": 80,
            "kg_hits": 1,
        },
    ]
    out = aggregate_runs(rows)
    assert out["count"] == 2.0
    assert out["gpu_route_count"] == 1.0
    assert out["fraction_kg_only"] == 0.5
    assert out["avg_kg_hits"] == 1.5

    by = aggregate_by_mode(rows)
    assert set(by.keys()) == {"cpu_first", "gpu_first"}
    assert by["cpu_first"]["count"] == 1.0
