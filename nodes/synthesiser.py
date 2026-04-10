from __future__ import annotations

import time


def synthesiser_node(state: dict) -> dict:
    kg = state.get("kg_results", [])
    llm = state.get("llm_response", "")
    if llm:
        answer = llm
    elif kg:
        lines = [f"- {r.get('type')}: {r.get('fqn')} ({r.get('file_path')}:{r.get('start_line')})" for r in kg[:20]]
        answer = "KG results:\n" + "\n".join(lines)
    else:
        answer = "No strong evidence found in KG."

    end = time.perf_counter()
    cpu_end = time.process_time()
    t0 = state.get("t_start", end)
    tr = state.get("t_after_router", t0)
    tk = state.get("t_after_kg", tr)
    tl = state.get("t_after_llm", tk)
    t_cpu0 = state.get("t_cpu_start", cpu_end)
    evidence_files = state.get("evidence_files") or sorted({r.get("file_path") for r in kg if r.get("file_path")})
    metrics = {
        "latency_e2e_ms": (end - t0) * 1000.0,
        "latency_router_ms": (tr - t0) * 1000.0,
        "latency_kg_ms": (tk - tr) * 1000.0,
        "latency_llm_ms": (tl - tk) * 1000.0 if tl >= tk else 0.0,
        "latency_synth_ms": (end - max(tk, tl)) * 1000.0,
        "cpu_process_time_ms": (cpu_end - t_cpu0) * 1000.0,
        "gpu_util_hint": state.get("gpu_util_hint"),
        "evidence_files_count": float(len(evidence_files)),
    }
    return {
        "final_answer": answer,
        "metrics": metrics,
        "kg_hits": len(kg),
        "evidence_files": evidence_files,
        "t_end": end,
    }
