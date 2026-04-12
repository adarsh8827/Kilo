from __future__ import annotations

from evaluation.benchmark_runner import format_mode_matrix_tsv, run_question_mode_matrix


def test_format_mode_matrix_tsv_roundtrip() -> None:
    rows = [
        {
            "mode": "cpu_first",
            "route_taken": "kg_only",
            "kg_hits": 1,
            "latency_e2e_ms": 10.0,
            "latency_kg_ms": 2.0,
            "latency_llm_ms": 0.0,
            "cpu_process_time_ms": 1.0,
            "gpu_util_pct_during": None,
            "gpu_mem_used_mb_during": None,
        }
    ]
    tsv = format_mode_matrix_tsv(rows)
    assert "mode\troute_taken" in tsv
    assert "cpu_first" in tsv


def test_run_question_mode_matrix_mocked(monkeypatch) -> None:
    modes: list[str] = []

    def fake_run(q: str, repo_id: str, commit_hash: str, *, mode: str, use_llm: bool, **kw):  # type: ignore[no-untyped-def]
        modes.append(mode)
        return {
            "route_taken": "kg_only",
            "query_type": "structural",
            "router_intent": "where_defined",
            "kg_hits": 0,
            "metrics": {
                "latency_e2e_ms": 1.0,
                "latency_kg_ms": 0.5,
                "latency_llm_ms": 0.0,
                "latency_synth_ms": 0.1,
                "cpu_process_time_ms": 0.2,
                "demo_perf": {"gpu_util_pct_during": None, "gpu_mem_used_mb_during": None},
            },
        }

    monkeypatch.setattr("evaluation.benchmark_runner.run_query", fake_run)
    rows = run_question_mode_matrix("q", "r", "HEAD", use_llm=False)
    assert len(rows) == 5
    assert modes[0] == "cpu_first" and modes[-1] == "hybrid"
