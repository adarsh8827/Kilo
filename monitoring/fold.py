from __future__ import annotations

"""Fold ``monitor_trace`` snapshots into ``demo_perf``. When GPUs are unavailable,
per-sample ``gpu_status`` / missing util fields are expected; UI labels
``gpu_util_pct_*`` refer to monitored cards only (see disclaimers in payload)."""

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


def _gpu_util_one(gpu_item: dict[str, Any] | None) -> float | None:
    if not isinstance(gpu_item, dict):
        return None
    v = gpu_item.get("util_pct")
    return float(v) if v is not None else None


def _gpu_mem_one(gpu_item: dict[str, Any] | None) -> float | None:
    if not isinstance(gpu_item, dict):
        return None
    v = gpu_item.get("mem_used_mb")
    return float(v) if v is not None else None


def _find_gpu_item_for_id(
    sample: dict[str, Any] | None, gpu_id: int, demo_gpu_ids: list[int]
) -> dict[str, Any] | None:
    if not isinstance(sample, dict):
        return None
    mon = sample.get("gpus_monitored")
    if isinstance(mon, list) and mon:
        for item in mon:
            if isinstance(item, dict):
                idx = item.get("index")
                if idx is not None and int(idx) == int(gpu_id):
                    return item
        try:
            pos = [int(x) for x in demo_gpu_ids].index(int(gpu_id))
        except ValueError:
            pos = -1
        if 0 <= pos < len(mon) and isinstance(mon[pos], dict):
            return mon[pos]
    g = sample.get("gpu")
    if isinstance(g, dict):
        idx = g.get("index")
        if idx is not None and int(idx) == int(gpu_id):
            return g
        if demo_gpu_ids and int(gpu_id) == int(demo_gpu_ids[0]) and (not mon or mon == []):
            return g
    return None


def _during_samples(norm: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in norm:
        ph = row.get("phase")
        if not isinstance(ph, str):
            continue
        if ph in ("pre_llm_node", "post_llm_node", "post_kg_retriever_node") or ph.startswith("poll_"):
            s = row.get("sample")
            if isinstance(s, dict):
                out.append(s)
    return out


def _build_gpu_cards(
    norm: list[dict[str, Any]],
    demo_gpu_ids: list[int],
    *,
    before: dict[str, Any] | None,
    end: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    during_list = _during_samples(norm)
    cards: list[dict[str, Any]] = []
    for gid in demo_gpu_ids:
        b = _find_gpu_item_for_id(before, int(gid), demo_gpu_ids)
        e = _find_gpu_item_for_id(end, int(gid), demo_gpu_ids)
        ub, mb = (_gpu_util_one(b), _gpu_mem_one(b)) if b else (None, None)
        ua, ma = (_gpu_util_one(e), _gpu_mem_one(e)) if e else (None, None)
        util_candidates: list[float] = []
        mem_candidates: list[float] = []
        for s in during_list:
            gi = _find_gpu_item_for_id(s, int(gid), demo_gpu_ids)
            vu = _gpu_util_one(gi)
            vm = _gpu_mem_one(gi)
            if vu is not None:
                util_candidates.append(vu)
            if vm is not None:
                mem_candidates.append(vm)
        ud = max(util_candidates) if util_candidates else None
        md = max(mem_candidates) if mem_candidates else None
        peak = ud
        name = None
        if isinstance(b, dict) and b.get("name"):
            name = str(b["name"])
        elif isinstance(e, dict) and e.get("name"):
            name = str(e["name"])
        st = "ok"
        if isinstance(b, dict) and b.get("source") == "unavailable":
            st = "unavailable"
        elif ud is None and ub is None and ua is None:
            st = "no_sample"
        elif (ud if ud is not None else 0.0) < 1.0 and (ub if ub is not None else 0.0) < 1.0 and (ua if ua is not None else 0.0) < 1.0:
            st = "idle"
        cards.append(
            {
                "gpu_id": int(gid),
                "gpu_name": name,
                "util_before_pct": ub,
                "util_during_pct": ud,
                "util_after_pct": ua,
                "mem_mb_before": mb,
                "mem_mb_during": md,
                "mem_mb_after": ma,
                "peak_util_pct": peak,
                "card_status": st,
            }
        )
    return cards


def _build_performance_interpretation(
    *,
    gpu_cards: list[dict[str, Any]],
    route_taken: str | None,
    latency_llm_ms: float | None,
    gpu_util_pct_during: float | None,
) -> str:
    parts: list[str] = []
    best_id: int | None = None
    best_u = -1.0
    for c in gpu_cards:
        u = c.get("util_during_pct")
        if u is not None and float(u) > best_u:
            best_u = float(u)
            gid = c.get("gpu_id")
            best_id = int(gid) if gid is not None else None
    if best_id is not None and best_u >= 1.0:
        parts.append(f"Peak monitored GPU load during work: card {best_id} (~{best_u:.0f}% util).")
    gmax = float(gpu_util_pct_during) if gpu_util_pct_during is not None else -1.0
    if route_taken == "kg_only" and gmax >= 0 and gmax < 5.0:
        parts.append("KG-only route; monitored GPUs stayed near idle (typical for SQL-only retrieval).")
    llm_ms = float(latency_llm_ms or 0.0)
    if llm_ms > 25.0 and gmax >= 10.0:
        parts.append(
            "Non-trivial LLM wall time coincided with higher GPU % — often remote LLM or shared GPU contention "
            "(card-level NVML, not attributed to this PID alone)."
        )
    elif llm_ms > 25.0 and gmax < 5.0:
        parts.append("LLM ran but monitored GPUs stayed low — inference may be remote or CPU-only for this setup.")
    if not parts:
        return (
            "POC: sampled between pipeline nodes; use per-card rows to spot skew. "
            "Numbers are indicative, not a full GPU profiler."
        )
    return " ".join(parts)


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
    llm_ms_for_hint = float(lat_out.get("latency_llm_ms") or 0.0)
    if not trace:
        placeholder_cards = [
            {
                "gpu_id": int(g),
                "gpu_name": None,
                "util_before_pct": None,
                "util_during_pct": None,
                "util_after_pct": None,
                "mem_mb_before": None,
                "mem_mb_during": None,
                "mem_mb_after": None,
                "peak_util_pct": None,
                "card_status": "no_trace",
            }
            for g in demo_gpu_ids
        ]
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
            "gpu_cards": placeholder_cards,
            "performance_interpretation": (
                "No monitor trace for this request — set DEMO_MONITORING_ENABLED=true to record per-node samples."
            ),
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
    gpu_cards = _build_gpu_cards(norm, list(demo_gpu_ids), before=before, end=end)
    perf_interp = _build_performance_interpretation(
        gpu_cards=gpu_cards,
        route_taken=route_taken,
        latency_llm_ms=llm_ms_for_hint,
        gpu_util_pct_during=gpu_during,
    )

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
        "gpu_cards": gpu_cards,
        "performance_interpretation": perf_interp,
        **lat_out,
    }
