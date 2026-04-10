from __future__ import annotations

from typing import Any


def _gpu_util_from_monitored(sample: dict[str, Any]) -> float | None:
    """Max utilization % across ``gpus_monitored`` and legacy ``gpu``."""
    if not sample:
        return None
    vals: list[float] = []
    mon = sample.get("gpus_monitored")
    if isinstance(mon, list):
        for item in mon:
            if isinstance(item, dict) and item.get("util_pct") is not None:
                vals.append(float(item["util_pct"]))
    g = sample.get("gpu")
    if isinstance(g, dict) and g.get("util_pct") is not None:
        vals.append(float(g["util_pct"]))
    return max(vals) if vals else None


def _gpu_mem_from_monitored(sample: dict[str, Any]) -> float | None:
    """Max reported mem (MB) across monitored cards and legacy ``gpu``."""
    if not sample:
        return None
    vals: list[float] = []
    mon = sample.get("gpus_monitored")
    if isinstance(mon, list):
        for item in mon:
            if isinstance(item, dict) and item.get("mem_used_mb") is not None:
                vals.append(float(item["mem_used_mb"]))
    g = sample.get("gpu")
    if isinstance(g, dict) and g.get("mem_used_mb") is not None:
        vals.append(float(g["mem_used_mb"]))
    return max(vals) if vals else None


def _gpu_util(sample: dict[str, Any] | None) -> float | None:
    return _gpu_util_from_monitored(sample) if sample else None


def _gpu_mem_used(sample: dict[str, Any] | None) -> float | None:
    return _gpu_mem_from_monitored(sample) if sample else None


def _primary_gpu_dict(sample: dict[str, Any] | None) -> dict[str, Any] | None:
    if not sample:
        return None
    mon = sample.get("gpus_monitored")
    if isinstance(mon, list):
        for item in mon:
            if isinstance(item, dict) and item.get("name"):
                return item
        for item in mon:
            if isinstance(item, dict):
                return item
    g = sample.get("gpu")
    return g if isinstance(g, dict) else None


def _cpu_pct(sample: dict[str, Any] | None) -> float | None:
    if not sample:
        return None
    v = sample.get("api_process_cpu_pct")
    return float(v) if v is not None else None


def _mem_mb(sample: dict[str, Any] | None) -> float | None:
    if not sample:
        return None
    v = sample.get("api_process_mem_mb")
    return float(v) if v is not None else None


def _cpu_pct_max_over_trace(norm: list[dict[str, Any]]) -> float | None:
    vals: list[float] = []
    for row in norm:
        s = row.get("sample")
        if isinstance(s, dict):
            v = _cpu_pct(s)
            if v is not None:
                vals.append(v)
    return max(vals) if vals else None


def _api_pid_from_trace(norm: list[dict[str, Any]]) -> int | None:
    for row in norm:
        s = row.get("sample")
        if isinstance(s, dict) and s.get("api_process_pid") is not None:
            try:
                return int(s["api_process_pid"])
            except (TypeError, ValueError):
                continue
    return None


def _find_phase(trace: list[dict[str, Any]], prefix: str, post: bool) -> dict[str, Any] | None:
    key = f"{'post' if post else 'pre'}_{prefix}"
    for row in trace:
        if row.get("phase") == key:
            return row.get("sample") if isinstance(row.get("sample"), dict) else row
    return None


def fold_trace_to_demo_perf(
    trace: list[dict[str, Any]] | None,
    *,
    route_taken: str | None,
    mode: str | None,
    query: str,
    model_name: str | None,
    demo_gpu_ids: list[int],
    gpu_name_hint: str | None,
    kg_hits: int,
    evidence_files_count: int,
    latency: dict[str, float],
) -> dict[str, Any]:
    """
    Map pre/post node samples to before/during/after style fields for the UI.
    """
    primary_id = int(demo_gpu_ids[0]) if demo_gpu_ids else 0
    ids_label = ",".join(str(i) for i in demo_gpu_ids) if demo_gpu_ids else "0"
    disclaimer = (
        "Sampled metrics: API process CPU/memory are for this Python worker only "
        "(see api_process_pid). GPU utilization and memory are card-level (NVML/nvidia-smi) "
        "and may include other workloads on the same GPU, not solely this request."
    )
    lat_out = {
        k if str(k).startswith("latency_") else f"latency_{k}": v for k, v in latency.items()
    }
    if not trace:
        return {
            "disclaimer": disclaimer,
            "disclaimer_dedicated_gpu": (
                f"Monitored GPU indices [{ids_label}] — pin your LLM server to these cards when relevant."
            ),
            "gpu_status": "monitoring_disabled_or_empty_trace",
            "demo_gpu_id": primary_id,
            "demo_gpu_ids": list(demo_gpu_ids),
            "gpu_name": gpu_name_hint,
            "model_name": model_name,
            "mode": mode,
            "route_taken": route_taken,
            "query_preview": (query[:200] + "…") if len(query) > 200 else query,
            "kg_hits": kg_hits,
            "evidence_files_count": evidence_files_count,
            "api_process_pid": None,
            **lat_out,
        }

    # Normalize trace rows: expect {phase, sample} or legacy flat
    norm: list[dict[str, Any]] = []
    for row in trace:
        if not isinstance(row, dict):
            continue
        ph = row.get("phase")
        if not ph:
            continue
        samp = row.get("sample")
        if not isinstance(samp, dict):
            samp = {k: v for k, v in row.items() if k != "phase"}
        norm.append({"phase": ph, "sample": samp})

    before = _find_phase(norm, "router_node", post=False)
    after_kg = _find_phase(norm, "kg_retriever_node", post=True)
    pre_llm = _find_phase(norm, "llm_node", post=False)
    post_llm = _find_phase(norm, "llm_node", post=True)
    end = _find_phase(norm, "synthesiser_node", post=True)

    gpu_before = _gpu_util(before)
    gpu_during_candidates = [_gpu_util(pre_llm), _gpu_util(post_llm)]
    gpu_during_candidates = [x for x in gpu_during_candidates if x is not None]
    gpu_during = max(gpu_during_candidates) if gpu_during_candidates else _gpu_util(after_kg)

    poll_gpu = [
        _gpu_util(row.get("sample"))
        for row in norm
        if isinstance(row.get("phase"), str) and str(row["phase"]).startswith("poll_")
    ]
    poll_gpu = [x for x in poll_gpu if x is not None]
    poll_gpu_max = max(poll_gpu) if poll_gpu else None
    if poll_gpu_max is not None:
        gpu_during = max(gpu_during, poll_gpu_max) if gpu_during is not None else poll_gpu_max

    gpu_mem_before = _gpu_mem_used(before)
    mem_during_c = [_gpu_mem_used(pre_llm), _gpu_mem_used(post_llm)]
    mem_during_c = [x for x in mem_during_c if x is not None]
    gpu_mem_during = max(mem_during_c) if mem_during_c else _gpu_mem_used(after_kg)

    poll_mem = [
        _gpu_mem_used(row.get("sample"))
        for row in norm
        if isinstance(row.get("phase"), str) and str(row["phase"]).startswith("poll_")
    ]
    poll_mem = [x for x in poll_mem if x is not None]
    poll_mem_max = max(poll_mem) if poll_mem else None
    if poll_mem_max is not None:
        gpu_mem_during = (
            max(gpu_mem_during, poll_mem_max) if gpu_mem_during is not None else poll_mem_max
        )
    gpu_mem_after = _gpu_mem_used(end)

    gpu_status = "ok"
    g0 = _primary_gpu_dict(before)
    if isinstance(g0, dict) and g0.get("source") == "unavailable" and g0.get("error"):
        gpu_status = "unavailable"

    gn = gpu_name_hint
    if isinstance(g0, dict) and g0.get("name"):
        gn = str(g0["name"])

    api_pid = _api_pid_from_trace(norm)

    return {
        "disclaimer": disclaimer,
        "disclaimer_dedicated_gpu": (
            f"Monitored GPU indices [{ids_label}] — pin your LLM server to these cards when relevant."
        ),
        "gpu_status": gpu_status,
        "demo_gpu_id": primary_id,
        "demo_gpu_ids": list(demo_gpu_ids),
        "gpu_name": gn,
        "model_name": model_name,
        "mode": mode,
        "route_taken": route_taken,
        "query_preview": (query[:200] + "…") if len(query) > 200 else query,
        "kg_hits": kg_hits,
        "evidence_files_count": evidence_files_count,
        "api_process_pid": api_pid,
        "api_process_cpu_pct_start": _cpu_pct(before),
        "api_process_cpu_pct_end": _cpu_pct(end),
        "api_process_cpu_pct_peak": _cpu_pct_max_over_trace(norm),
        "api_process_mem_mb_start": _mem_mb(before),
        "api_process_mem_mb_end": _mem_mb(end),
        "gpu_util_pct_before": gpu_before,
        "gpu_util_pct_during": gpu_during,
        "gpu_util_pct_after": _gpu_util(end),
        "gpu_mem_used_mb_before": gpu_mem_before,
        "gpu_mem_used_mb_during": gpu_mem_during,
        "gpu_mem_used_mb_after": gpu_mem_after,
        **lat_out,
    }
