from __future__ import annotations

import time

from config import get_settings
from monitoring.fold import fold_trace_to_demo_perf


def refold_demo_perf(state: dict, trace: list | None) -> dict:
    """Rebuild ``metrics.demo_perf`` from an extended monitor trace (e.g. merged poll samples)."""
    settings = get_settings()
    if not settings.demo_monitoring_enabled:
        return {}
    kg = state.get("kg_results", [])
    evidence_files = state.get("evidence_files") or sorted(
        {r.get("file_path") for r in kg if r.get("file_path")}
    )
    route_taken = state.get("route_taken")
    m = state.get("metrics") or {}
    latency_subset = {
        "latency_e2e_ms": float(m.get("latency_e2e_ms", 0.0)),
        "latency_router_ms": float(m.get("latency_router_ms", 0.0)),
        "latency_kg_ms": float(m.get("latency_kg_ms", 0.0)),
        "latency_llm_ms": float(m.get("latency_llm_ms", 0.0)),
        "latency_synth_ms": float(m.get("latency_synth_ms", 0.0)),
    }
    return fold_trace_to_demo_perf(
        trace if isinstance(trace, list) else None,
        route_taken=str(route_taken) if route_taken is not None else None,
        mode=str(state.get("mode") or ""),
        query=str(state.get("query") or ""),
        model_name=_demo_model_name(settings, str(route_taken) if route_taken else None),
        demo_gpu_ids=settings.demo_gpu_indices(),
        gpu_name_hint=None,
        kg_hits=len(kg),
        evidence_files_count=len(evidence_files),
        latency=latency_subset,
    )


def _demo_model_name(settings, route_taken: str | None) -> str | None:
    if route_taken != "kg_plus_llm":
        return None
    override = (settings.demo_model_display_name or "").strip()
    if override:
        return override
    p = (settings.llm_provider or "").strip().lower()
    if p == "ollama":
        return settings.ollama_model
    if p == "local_oss":
        return settings.local_oss_model
    if p in ("openai_compatible", "openai"):
        return settings.openai_model
    return None


def synthesiser_node(state: dict) -> dict:
    kg = state.get("kg_results", [])
    llm_raw = state.get("llm_response", "") or ""
    llm_st = llm_raw.strip() if isinstance(llm_raw, str) else (str(llm_raw).strip() if llm_raw else "")
    if llm_st:
        answer = llm_st
    elif kg:
        intent = (state.get("router_intent") or "").strip()
        rel_hint = {
            "callers": "Callers (CALLS → this symbol)",
            "callees": "Callees (this symbol → CALLS)",
            "imports": "Importing modules / edges (IMPORTS)",
            "inherits": "Subclasses (INHERITS this base)",
            "list_symbols": "Symbols in matching file(s)",
            "where_defined": "Matching definitions / symbols",
            "dependencies": "Impact / reverse-dependency (callers into this symbol; CALLS)",
        }.get(intent, "Knowledge graph rows")
        parts: list[str] = [f"{rel_hint}:", ""]
        for r in kg[:20]:
            src = r.get("source")
            src_s = f" [{src}]" if src else ""
            head = f"- {r.get('type')}: {r.get('fqn')}{src_s} ({r.get('file_path')}:{r.get('start_line')})"
            parts.append(head)
            sig = (r.get("signature") or "").strip()
            if sig:
                parts.append(f"  signature: {sig[:500]}")
            raw = (r.get("raw_text") or "").strip()
            if raw:
                snippet = raw[:2000] + ("…" if len(raw) > 2000 else "")
                parts.append(f"  code:\n{snippet}")
        answer = "KG results:\n" + "\n".join(parts)
    else:
        mode_s = (state.get("mode") or "").strip()
        rt = state.get("route_taken")
        if mode_s == "gpu_first" and rt == "kg_only":
            answer = (
                "No matching code found in KG for this query. "
                "(gpu_first: LLM was skipped because there were no KG rows — no evidence to ground an answer.)"
            )
        else:
            answer = "No matching code found in KG for this query."

    end = time.perf_counter()
    cpu_end = time.process_time()
    t0 = state.get("t_start", end)
    tr = state.get("t_after_router", t0)
    tk = state.get("t_after_kg", tr)
    tl = state.get("t_after_llm", tk)
    t_cpu0 = state.get("t_cpu_start", cpu_end)
    evidence_files = state.get("evidence_files") or sorted({r.get("file_path") for r in kg if r.get("file_path")})
    route_taken = state.get("route_taken")
    metrics: dict = {
        "latency_e2e_ms": (end - t0) * 1000.0,
        "latency_router_ms": (tr - t0) * 1000.0,
        "latency_kg_ms": (tk - tr) * 1000.0,
        "latency_llm_ms": (tl - tk) * 1000.0 if tl >= tk else 0.0,
        "latency_synth_ms": (end - max(tk, tl)) * 1000.0,
        "cpu_process_time_ms": (cpu_end - t_cpu0) * 1000.0,
        "gpu_util_hint": state.get("gpu_util_hint"),
        "evidence_files_count": float(len(evidence_files)),
    }
    settings = get_settings()
    trace_out: list = []
    if settings.demo_monitoring_enabled:
        trace = state.get("monitor_trace")
        if isinstance(trace, list):
            trace_out = list(trace)
        latency_subset = {
            "latency_e2e_ms": metrics["latency_e2e_ms"],
            "latency_router_ms": metrics["latency_router_ms"],
            "latency_kg_ms": metrics["latency_kg_ms"],
            "latency_llm_ms": metrics["latency_llm_ms"],
            "latency_synth_ms": metrics["latency_synth_ms"],
        }
        demo_perf = fold_trace_to_demo_perf(
            trace if isinstance(trace, list) else None,
            route_taken=str(route_taken) if route_taken is not None else None,
            mode=str(state.get("mode") or ""),
            query=str(state.get("query") or ""),
            model_name=_demo_model_name(settings, str(route_taken) if route_taken else None),
            demo_gpu_ids=settings.demo_gpu_indices(),
            gpu_name_hint=None,
            kg_hits=len(kg),
            evidence_files_count=len(evidence_files),
            latency=latency_subset,
        )
        metrics["demo_perf"] = demo_perf

    return {
        "final_answer": answer,
        "metrics": metrics,
        "kg_hits": len(kg),
        "evidence_files": evidence_files,
        "t_end": end,
        # Preserved for run_query to merge background poll samples; stripped after refold.
        "monitor_trace": trace_out,
    }
