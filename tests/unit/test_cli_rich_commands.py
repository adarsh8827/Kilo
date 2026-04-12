"""cli_rich: compare matrix, history, slash parsing, benchmark table formatting."""
from __future__ import annotations

from cli_rich import (
    ChatHistory,
    best_e2e_index,
    format_benchmark_summary_table,
    metrics_snapshot,
    parse_chat_slash_command,
    run_compare_modes,
)


def test_parse_compare_and_bench() -> None:
    a = parse_chat_slash_command("/compare who calls x")
    assert a is not None and a.kind == "compare" and a.payload == "who calls x"
    m = parse_chat_slash_command("/matrix foo bar")
    assert m is not None and m.kind == "compare" and m.payload == "foo bar"
    b = parse_chat_slash_command("/bench")
    assert b is not None and b.kind == "bench"
    assert parse_chat_slash_command("/replay 3") is not None
    assert parse_chat_slash_command("/replay abc").kind == "handled"


def test_parse_metrics_toggle() -> None:
    mt = parse_chat_slash_command("/metrics off")
    assert mt is not None and mt.kind == "metrics_toggle" and mt.payload == "off"


def test_history_append_and_replay_lookup() -> None:
    h = ChatHistory()
    i1 = h.append(question="q1", mode="cpu_first", route="kg_only", e2e_ms=12.0, kg_hits=3)
    i2 = h.append(question="q2", mode="auto", route="kg_only", e2e_ms=20.0, kg_hits=0)
    assert i1 == 1 and i2 == 2
    assert h.by_id(1)["question"] == "q1"
    assert h.last()["question"] == "q2"


def test_best_e2e_index() -> None:
    rows = [
        {"latency_e2e_ms": 100.0},
        {"latency_e2e_ms": 5.0},
        {"latency_e2e_ms": 50.0},
    ]
    assert best_e2e_index(rows) == 1


def test_run_compare_modes_mocked() -> None:
    calls: list[str] = []

    def fake_run(q: str, repo: str, commit: str, *, mode: str, use_llm: bool, stream_llm: bool) -> dict:
        calls.append(mode)
        return {
            "mode": mode,
            "route_taken": "kg_only",
            "query_type": "structural",
            "kg_hits": 1,
            "metrics": {
                "latency_e2e_ms": 10.0,
                "latency_kg_ms": 2.0,
                "latency_llm_ms": 0.0,
                "cpu_process_time_ms": 1.0,
                "evidence_files_count": 1.0,
            },
        }

    rows = run_compare_modes(
        "who calls x",
        repo_id="r",
        commit_hash="HEAD",
        use_llm=False,
        stream_llm=False,
        run_query_fn=fake_run,
    )
    assert len(rows) == 5
    assert {r["requested_mode"] for r in rows} == {"cpu_first", "auto", "gpu_first", "vector_rag", "hybrid"}
    assert all(r.get("used_llm") is False for r in rows)


def test_metrics_snapshot_demo_perf_optional() -> None:
    out = {
        "mode": "cpu_first",
        "route_taken": "kg_only",
        "query_type": "structural",
        "kg_hits": 2,
        "metrics": {"latency_e2e_ms": 1.0, "demo_perf": {"gpu_util_pct_during": 3.5}},
    }
    s = metrics_snapshot(out)
    assert s["gpu_util_pct_during"] == 3.5
    out2 = {"mode": "auto", "metrics": {"latency_e2e_ms": 1.0}}
    assert metrics_snapshot(out2).get("gpu_util_pct_during") is None


def test_format_benchmark_summary_table() -> None:
    by = {
        "cpu_first": {
            "p50_e2e_ms": 10.0,
            "p90_e2e_ms": 20.0,
            "avg_kg_ms": 5.0,
            "avg_llm_ms": 0.0,
            "avg_kg_hits": 3.0,
            "fraction_kg_only": 1.0,
            "kg_plus_llm_count": 0.0,
            "kg_only_count": 2.0,
        }
    }
    txt = format_benchmark_summary_table(by)
    assert "cpu_first" in txt
    assert "p50_e2e_ms" in txt.split("\n")[0]
