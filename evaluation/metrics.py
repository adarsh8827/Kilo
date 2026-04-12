from __future__ import annotations

import statistics
from typing import Any


def _p90_sorted(xs: list[float]) -> float:
    if not xs:
        return 0.0
    s = sorted(xs)
    if len(s) == 1:
        return s[0]
    idx = int(max(0, min(len(s) - 1, round(0.9 * (len(s) - 1)))))
    return s[idx]


def aggregate_runs(rows: list[dict[str, Any]]) -> dict[str, float]:
    if not rows:
        return {}
    e2e = [float(r.get("latency_e2e_ms", 0.0)) for r in rows]
    kg = [float(r.get("latency_kg_ms", 0.0)) for r in rows]
    llm = [float(r.get("latency_llm_ms", 0.0)) for r in rows]
    kg_hits_list = [float(r.get("kg_hits", 0) or 0) for r in rows]
    cpus = [float(r.get("cpu_process_time_ms", 0.0) or 0.0) for r in rows]
    kg_plus = sum(1 for r in rows if r.get("route_taken") == "kg_plus_llm")
    kg_only_n = sum(1 for r in rows if r.get("route_taken") == "kg_only")
    hits_pos = sum(1 for r in rows if float(r.get("kg_hits", 0) or 0) > 0)
    n = len(rows)
    return {
        "count": float(n),
        "p50_e2e_ms": statistics.median(e2e),
        "p90_e2e_ms": _p90_sorted(e2e),
        "avg_kg_ms": statistics.mean(kg),
        "avg_llm_ms": statistics.mean(llm),
        "p50_cpu_process_time_ms": statistics.median(cpus) if cpus else 0.0,
        "avg_cpu_process_time_ms": statistics.mean(cpus) if cpus else 0.0,
        "p90_cpu_process_time_ms": _p90_sorted(cpus),
        "gpu_route_count": float(kg_plus),
        "kg_plus_llm_count": float(kg_plus),
        "kg_only_count": float(kg_only_n),
        "fraction_kg_only": float(kg_only_n) / float(n) if n else 0.0,
        "fraction_kg_hits_positive": float(hits_pos) / float(n) if n else 0.0,
        "avg_kg_hits": statistics.mean(kg_hits_list) if kg_hits_list else 0.0,
    }


def aggregate_by_mode(rows: list[dict[str, Any]]) -> dict[str, dict[str, float]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        m = str(r.get("mode", "unknown"))
        groups.setdefault(m, []).append(r)
    return {mode: aggregate_runs(sub) for mode, sub in sorted(groups.items())}
