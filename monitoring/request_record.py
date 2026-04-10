from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def build_query_record(
    request_id: str,
    question: str,
    requested_mode: str,
    use_llm: bool,
    out: dict[str, Any],
) -> dict[str, Any]:
    """Flatten fields for ring buffer + UI table."""
    m = out.get("metrics") or {}
    demo = m.get("demo_perf") if isinstance(m.get("demo_perf"), dict) else {}
    q = (question or "")[:500]
    return {
        "request_id": request_id,
        "ts_iso": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "question": q,
        "mode": requested_mode,
        "route_taken": out.get("route_taken"),
        "use_llm": use_llm,
        "kg_hits": out.get("kg_hits", 0),
        "latency_e2e_ms": m.get("latency_e2e_ms"),
        "cpu_process_time_ms": m.get("cpu_process_time_ms"),
        "api_process_cpu_pct_end": demo.get("api_process_cpu_pct_end"),
        "api_process_cpu_pct_peak": demo.get("api_process_cpu_pct_peak"),
        "gpu_util_pct_during": demo.get("gpu_util_pct_during"),
        "gpu_util_pct_after": demo.get("gpu_util_pct_after"),
        "model_name": demo.get("model_name"),
        "demo_gpu_id": demo.get("demo_gpu_id"),
        "demo_gpu_ids": demo.get("demo_gpu_ids"),
        "api_process_pid": demo.get("api_process_pid"),
        "demo_perf": demo,
        "metrics": m,
    }
