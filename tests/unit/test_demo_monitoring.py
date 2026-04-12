from __future__ import annotations

import time
import uuid

from config import Settings, parse_demo_gpu_ids
from monitoring.fold import fold_trace_to_demo_perf
from monitoring.request_poll_sampler import RequestPollSampler
from monitoring.request_record import build_query_record
from monitoring.store import get_request_record, list_recent_requests, record_request_metrics


def test_parse_demo_gpu_ids_and_settings(monkeypatch):
    assert parse_demo_gpu_ids("3,4,5,6") == [3, 4, 5, 6]
    assert parse_demo_gpu_ids(" 1 ; 2  3 ") == [1, 2, 3]
    monkeypatch.delenv("DEMO_GPU_ID", raising=False)
    monkeypatch.delenv("DEMO_GPU_IDS", raising=False)
    s = Settings(_env_file=None, demo_gpu_ids="0,2")
    assert s.demo_gpu_indices() == [0, 2]
    assert s.demo_gpu_id == 0


def _sample(util: float, mem: float) -> dict:
    return {
        "gpu": {"util_pct": util, "mem_used_mb": mem, "name": "TestGPU", "source": "nvml"},
        "api_process_cpu_pct": 1.0,
        "api_process_mem_mb": 100.0,
    }


def test_fold_trace_maps_phases():
    trace = [
        {"phase": "pre_router_node", "sample": _sample(5.0, 1000.0)},
        {"phase": "post_router_node", "sample": _sample(6.0, 1001.0)},
        {"phase": "pre_kg_retriever_node", "sample": _sample(7.0, 1002.0)},
        {"phase": "post_kg_retriever_node", "sample": _sample(8.0, 1003.0)},
        {"phase": "pre_llm_node", "sample": _sample(10.0, 2000.0)},
        {"phase": "post_llm_node", "sample": _sample(90.0, 4000.0)},
        {"phase": "pre_synthesiser_node", "sample": _sample(20.0, 3500.0)},
        {"phase": "post_synthesiser_node", "sample": _sample(12.0, 3200.0)},
    ]
    lat = {"latency_e2e_ms": 100.0, "latency_llm_ms": 50.0}
    d = fold_trace_to_demo_perf(
        trace,
        route_taken="kg_plus_llm",
        mode="gpu_first",
        query="hello",
        model_name="m1",
        demo_gpu_ids=[2],
        gpu_name_hint=None,
        kg_hits=3,
        evidence_files_count=2,
        latency=lat,
    )
    assert d["demo_gpu_id"] == 2
    assert d["demo_gpu_ids"] == [2]
    assert d["model_name"] == "m1"
    assert d["gpu_util_pct_before"] == 5.0
    assert d["gpu_util_pct_during"] == 90.0
    assert d["gpu_util_pct_after"] == 12.0
    assert "disclaimer" in d
    assert d["latency_e2e_ms"] == 100.0
    assert isinstance(d.get("gpu_cards"), list) and len(d["gpu_cards"]) == 1
    assert d["gpu_cards"][0].get("gpu_id") == 2
    assert isinstance(d.get("performance_interpretation"), str)


def test_fold_trace_poll_samples_raise_gpu_during():
    trace = [
        {"phase": "pre_router_node", "sample": _sample(1.0, 100.0)},
        {"phase": "post_router_node", "sample": _sample(2.0, 101.0)},
        {"phase": "post_kg_retriever_node", "sample": _sample(3.0, 102.0)},
        {"phase": "poll_0", "sample": _sample(95.0, 8000.0)},
        {"phase": "poll_1", "sample": _sample(40.0, 2000.0)},
        {"phase": "pre_synthesiser_node", "sample": _sample(5.0, 103.0)},
        {"phase": "post_synthesiser_node", "sample": _sample(4.0, 104.0)},
    ]
    d = fold_trace_to_demo_perf(
        trace,
        route_taken="kg_only",
        mode="cpu_first",
        query="q",
        model_name=None,
        demo_gpu_ids=[0],
        gpu_name_hint=None,
        kg_hits=1,
        evidence_files_count=0,
        latency={"latency_e2e_ms": 10.0},
    )
    assert d["gpu_util_pct_during"] == 95.0
    assert d["gpu_mem_used_mb_during"] == 8000.0


def test_fold_max_util_across_gpus_monitored():
    low = {
        "api_process_pid": 999001,
        "gpus_monitored": [
            {"index": 3, "util_pct": 5.0, "mem_used_mb": 100.0, "name": "A", "source": "nvml"},
            {"index": 4, "util_pct": 12.0, "mem_used_mb": 200.0, "name": "B", "source": "nvml"},
        ],
        "api_process_cpu_pct": 2.0,
        "api_process_mem_mb": 50.0,
    }
    peak = {
        "api_process_pid": 999001,
        "gpus_monitored": [
            {"index": 3, "util_pct": 22.0, "mem_used_mb": 300.0, "name": "A", "source": "nvml"},
            {"index": 4, "util_pct": 71.0, "mem_used_mb": 5000.0, "name": "B", "source": "nvml"},
        ],
        "api_process_cpu_pct": 3.0,
        "api_process_mem_mb": 55.0,
    }
    trace = [
        {"phase": "pre_router_node", "sample": low},
        {"phase": "post_router_node", "sample": low},
        {"phase": "pre_kg_retriever_node", "sample": low},
        {"phase": "post_kg_retriever_node", "sample": low},
        {"phase": "pre_llm_node", "sample": low},
        {"phase": "post_llm_node", "sample": peak},
        {"phase": "pre_synthesiser_node", "sample": low},
        {"phase": "post_synthesiser_node", "sample": low},
    ]
    d = fold_trace_to_demo_perf(
        trace,
        route_taken="kg_plus_llm",
        mode="hybrid",
        query="q",
        model_name="m",
        demo_gpu_ids=[3, 4],
        gpu_name_hint=None,
        kg_hits=1,
        evidence_files_count=0,
        latency={"latency_e2e_ms": 1.0},
    )
    assert d["gpu_util_pct_before"] == 12.0
    assert d["gpu_util_pct_during"] == 71.0
    assert d["gpu_mem_used_mb_during"] == 5000.0
    assert d["api_process_pid"] == 999001
    assert d["demo_gpu_ids"] == [3, 4]
    assert len(d.get("gpu_cards") or []) == 2
    assert {c.get("gpu_id") for c in d["gpu_cards"]} == {3, 4}


def test_request_poll_sampler_collects_until_stop(monkeypatch):
    calls: list[int] = []

    def fake_take(gids: object):
        calls.append(1)
        return {"gpu": {"util_pct": 7.0, "mem_used_mb": 1.0, "name": "x", "source": "nvml"}}

    monkeypatch.setattr("monitoring.request_poll_sampler.take_snapshot", fake_take)
    p = RequestPollSampler([0], 0.03)
    p.start()
    time.sleep(0.09)
    rows = p.stop_and_collect()
    assert len(calls) >= 2
    assert len(rows) >= 2
    assert all(str(r.get("phase", "")).startswith("poll_") for r in rows)


def test_store_ring_and_get_by_id():
    id_a = str(uuid.uuid4())
    id_b = str(uuid.uuid4())
    r1 = {
        "request_id": id_a,
        "ts_iso": "t1",
        "mode": "cpu_first",
        "route_taken": "kg_only",
        "metrics": {},
        "demo_perf": {},
    }
    record_request_metrics(r1)
    record_request_metrics({**r1, "request_id": id_b, "ts_iso": "t2"})
    recent = list_recent_requests(limit=10)
    assert len(recent) >= 2
    assert get_request_record(id_a) is not None
    assert get_request_record(id_b)["request_id"] == id_b


def test_build_query_record():
    out = {
        "route_taken": "kg_only",
        "kg_hits": 5,
        "metrics": {
            "latency_e2e_ms": 42.0,
            "demo_perf": {"demo_gpu_id": 0, "gpu_util_pct_during": 3.0},
        },
    }
    rec = build_query_record("rid-1", "q?", "cpu_first", False, out)
    assert rec["request_id"] == "rid-1"
    assert rec["latency_e2e_ms"] == 42.0
    assert rec["gpu_util_pct_during"] == 3.0


def test_run_query_passes_request_id(monkeypatch):
    def fake_build_graph():
        class G:
            def invoke(self, state):
                return {
                    **state,
                    "final_answer": "ok",
                    "route_taken": "kg_only",
                    "router_confidence": 0.9,
                    "metrics": {"latency_e2e_ms": 1.0},
                    "kg_hits": 0,
                    "kg_results": [],
                    "evidence_files": [],
                    "semantic_results": [],
                }

        return G()

    monkeypatch.setattr("main.build_graph", fake_build_graph)
    from main import run_query

    out = run_query("x", "repo", request_id="fixed-req-id")
    assert out.get("request_id") == "fixed-req-id"
