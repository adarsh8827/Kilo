"""CLI / Streamlit helpers: human-readable performance blocks from ``metrics`` + ``demo_perf``."""

from __future__ import annotations

from typing import Any


def _na(val: object, *, fmt: str | None = None) -> str:
    if val is None:
        return "N/A"
    if fmt:
        try:
            return fmt.format(float(val))
        except (TypeError, ValueError):
            return str(val)
    return str(val)


def llm_was_used(out: dict[str, Any]) -> bool:
    if out.get("llm_skipped_no_provider"):
        return False
    m = out.get("metrics") or {}
    if float(m.get("latency_llm_ms") or 0.0) > 0.5:
        return True
    if out.get("route_taken") == "kg_plus_llm":
        txt = (out.get("llm_response") or "").strip()
        if txt:
            return True
    return False


def format_gpu_cards_lines(demo_perf: dict[str, Any] | None) -> list[str]:
    if not isinstance(demo_perf, dict):
        return ["  (no demo_perf)"]
    cards = demo_perf.get("gpu_cards")
    if not isinstance(cards, list) or not cards:
        return ["  (no per-GPU breakdown — enable demo monitoring and configure DEMO_GPU_IDS)"]
    lines = [
        "  gpu_id | name | util% before | during | after | peak | mem MB before | during | after | status",
        "  " + "-" * 88,
    ]
    for c in cards:
        if not isinstance(c, dict):
            continue
        lines.append(
            "  {gid:>6} | {name:16} | {ub:>5} | {ud:>5} | {ua:>5} | {pk:>5} | {mb:>8} | {md:>8} | {ma:>8} | {st}".format(
                gid=_na(c.get("gpu_id")),
                name=str(c.get("gpu_name") or "—")[:16],
                ub=_na(c.get("util_before_pct"), fmt="{:.1f}"),
                ud=_na(c.get("util_during_pct"), fmt="{:.1f}"),
                ua=_na(c.get("util_after_pct"), fmt="{:.1f}"),
                pk=_na(c.get("peak_util_pct"), fmt="{:.1f}"),
                mb=_na(c.get("mem_mb_before"), fmt="{:.1f}"),
                md=_na(c.get("mem_mb_during"), fmt="{:.1f}"),
                ma=_na(c.get("mem_mb_after"), fmt="{:.1f}"),
                st=str(c.get("card_status") or "—"),
            )
        )
    interp = demo_perf.get("performance_interpretation")
    if isinstance(interp, str) and interp.strip():
        lines.append(f"  → {interp.strip()}")
    return lines


def _fmt_ms(v: object) -> str:
    if v is None:
        return "N/A"
    try:
        return f"{float(v):.0f}ms"
    except (TypeError, ValueError):
        return str(v)


def _fmt_pct(v: object) -> str:
    if v is None:
        return "N/A"
    try:
        return f"{float(v):.1f}%"
    except (TypeError, ValueError):
        return str(v)


def format_demo_five_block(
    out: dict[str, Any],
    *,
    demo_monitoring_enabled: bool,
    llm_provider: str,
) -> str:
    """Exact 5-section demo layout for ``query -v`` / chat (screenshot-friendly)."""
    m = out.get("metrics") or {}
    demo = m.get("demo_perf") if isinstance(m.get("demo_perf"), dict) else {}
    mode = out.get("mode")
    route = out.get("route_taken")
    kg_hits = int(out.get("kg_hits") if out.get("kg_hits") is not None else len(out.get("kg_results") or []))
    evc = m.get("evidence_files_count")
    try:
        n_files = int(float(evc)) if evc is not None else len(out.get("evidence_files") or [])
    except (TypeError, ValueError):
        n_files = len(out.get("evidence_files") or [])
    llm_yes = "yes" if llm_was_used(out) else "no"
    prov = (llm_provider or "none").strip().lower()

    lines: list[str] = []
    lines.append("--- ROUTE ---")
    lines.append(f"mode={mode} | route={route} | kg_hits={kg_hits} | files={n_files} | llm={llm_yes}")
    if prov == "none":
        lines.append("LLM not configured — using KG-only answers when routing skips the LLM node.")
    if kg_hits == 0:
        lines.append("No matching code found in KG for this scope (check repo_id / commit_hash / ingest).")

    lines.append("")
    lines.append("--- LATENCY ---")
    lines.append(
        f"e2e={_fmt_ms(m.get('latency_e2e_ms'))} | router={_fmt_ms(m.get('latency_router_ms'))} | "
        f"kg={_fmt_ms(m.get('latency_kg_ms'))} | llm={_fmt_ms(m.get('latency_llm_ms'))} | "
        f"synth={_fmt_ms(m.get('latency_synth_ms'))}"
    )

    lines.append("")
    lines.append("--- CPU ---")
    lines.append(
        f"process_time={_fmt_ms(m.get('cpu_process_time_ms'))} | "
        f"api_cpu_peak={_fmt_pct(demo.get('api_process_cpu_pct_peak'))} | "
        f"api_cpu_end={_fmt_pct(demo.get('api_process_cpu_pct_end'))}"
    )
    if not demo_monitoring_enabled:
        lines.append("Enable DEMO_MONITORING_ENABLED=true for sampled API CPU % between graph nodes.")

    lines.append("")
    lines.append("--- GPU CARDS ---")
    gids = demo.get("demo_gpu_ids") if isinstance(demo.get("demo_gpu_ids"), list) else []
    if not demo_monitoring_enabled:
        lines.append("Monitoring OFF — no per-request GPU trace (set DEMO_MONITORING_ENABLED=true on this process).")
    elif not gids:
        lines.append("No GPU monitoring configured (set DEMO_GPU_IDS, e.g. DEMO_GPU_IDS=0 or 4,5,6,7).")
    else:
        lines.append(f"GPU BREAKDOWN (DEMO_GPU_IDS={','.join(str(x) for x in gids)}):")
        lines.append(
            f"{'ID':<4} {'Name':<18} {'Util(before→during→after)':<28} "
            f"{'MemMB(before→during→after)':<36} {'Peak':<8} Status"
        )
        lines.append("-" * 110)
        cards = demo.get("gpu_cards")
        if isinstance(cards, list) and cards:
            for c in cards:
                if not isinstance(c, dict):
                    continue
                gid = c.get("gpu_id", "—")
                name = str(c.get("gpu_name") or "—")[:18]
                ub, ud, ua = c.get("util_before_pct"), c.get("util_during_pct"), c.get("util_after_pct")
                util_parts: list[str] = []
                for x in (ub, ud, ua):
                    if x is None:
                        util_parts.append("—")
                    else:
                        try:
                            util_parts.append(f"{float(x):.0f}%")
                        except (TypeError, ValueError):
                            util_parts.append("—")
                util_s = "→".join(util_parts)
                mb, md, ma = c.get("mem_mb_before"), c.get("mem_mb_during"), c.get("mem_mb_after")
                mem_parts = []
                for x in (mb, md, ma):
                    if x is None:
                        mem_parts.append("—")
                    else:
                        try:
                            mem_parts.append(f"{float(x):.0f}")
                        except (TypeError, ValueError):
                            mem_parts.append("—")
                mem_s = "→".join(mem_parts)
                pk = c.get("peak_util_pct")
                pk_s = f"{float(pk):.0f}%" if pk is not None else "—"
                st = str(c.get("card_status") or "—")
                lines.append(f"{str(gid):<4} {name:<18} {util_s:<28} {mem_s:<36} {pk_s:<8} {st}")
        else:
            lines.append("(no per-card rows in demo_perf — trace may be empty)")

    lines.append("")
    lines.append("--- SUMMARY ---")
    interp = demo.get("performance_interpretation") if isinstance(demo, dict) else None
    if isinstance(interp, str) and interp.strip():
        lines.append(interp.strip())
    else:
        if route == "kg_only" and llm_yes == "no":
            lines.append("CPU-first style path: KG-only synthesis; LLM wall time should be ~0 unless rerouted.")
        elif route == "kg_plus_llm":
            lines.append("KG+LLM path: check LLM ms and GPU during columns for inference cost (POC sampled).")
        else:
            lines.append("POC: numbers are sampled between LangGraph nodes, not continuous GPU profiling.")

    return "\n".join(lines)


def _gpu_slash_from_cards(row: dict[str, Any], key: str) -> str:
    cards = row.get("gpu_cards")
    if not isinstance(cards, list) or not cards:
        v = row.get("gpu_util_pct_during" if key == "util" else "gpu_mem_used_mb_during")
        if v is None:
            return "N/A"
        try:
            return f"{float(v):.0f}%" if key == "util" else f"{float(v):.0f}"
        except (TypeError, ValueError):
            return str(v)
    parts: list[str] = []
    for c in cards:
        if not isinstance(c, dict):
            continue
        if key == "util":
            u = c.get("util_during_pct")
            parts.append(f"{float(u):.0f}%" if u is not None else "—")
        else:
            mem = c.get("mem_mb_during")
            parts.append(f"{float(mem):.0f}" if mem is not None else "—")
    return "/".join(parts) if parts else "N/A"


def format_cli_compare_table(question: str, rows: list[dict[str, Any]]) -> str:
    """Fixed-width-ish compare table for ``main.py compare``."""
    header = (
        f'Question: "{question}"\n\n'
        f"{'MODE':<12} {'ROUTE':<14} {'E2E':<8} {'KG':<8} {'LLM':<8} {'CPU':<8} "
        f"{'GPU%Dur':<12} {'GPUmem':<12} {'HITS':<6}"
    )
    lines = [header, "-" * len(header)]
    for r in rows:
        mode = str(r.get("mode", ""))[:12]
        route = str(r.get("route_taken", ""))[:14]
        try:
            e2e = f"{float(r.get('latency_e2e_ms') or 0):.0f}ms"
        except (TypeError, ValueError):
            e2e = "N/A"
        try:
            kg = f"{float(r.get('latency_kg_ms') or 0):.0f}ms"
        except (TypeError, ValueError):
            kg = "N/A"
        try:
            llm = f"{float(r.get('latency_llm_ms') or 0):.0f}ms"
        except (TypeError, ValueError):
            llm = "N/A"
        try:
            cpu = f"{float(r.get('cpu_process_time_ms') or 0):.0f}ms"
        except (TypeError, ValueError):
            cpu = "N/A"
        gu = _gpu_slash_from_cards(r, "util")
        gm = _gpu_slash_from_cards(r, "mem")
        hits = str(r.get("kg_hits", ""))
        lines.append(f"{mode:<12} {route:<14} {e2e:<8} {kg:<8} {llm:<8} {cpu:<8} {gu:<12} {gm:<12} {hits:<6}")
    return "\n".join(lines)


def compare_winner_summary(rows: list[dict[str, Any]]) -> str:
    """Pick lowest e2e; tie-break prefers ``kg_only`` then lower GPU util during (aggregate)."""
    best: dict[str, Any] | None = None
    best_key: tuple[float, int, float] | None = None
    for r in rows:
        try:
            e2e = float(r.get("latency_e2e_ms") or 1e18)
        except (TypeError, ValueError):
            e2e = 1e18
        route = str(r.get("route_taken") or "")
        kg_only_bonus = 0 if route == "kg_only" else 1
        try:
            gpu = float(r.get("gpu_util_pct_during") or 1e18)
        except (TypeError, ValueError):
            gpu = 1e18
        key = (e2e, kg_only_bonus, gpu)
        if best_key is None or key < best_key:
            best_key = key
            best = r
    if not best:
        return "WINNER: (no rows)"
    m = best.get("mode")
    e2e = best.get("latency_e2e_ms")
    rt = best.get("route_taken")
    return (
        f"WINNER: {m} = fastest e2e (~{float(e2e or 0):.0f}ms) with route={rt}. "
        f"For structural queries, cpu_first/auto often avoid LLM cost; gpu_first is for LLM-heavy demos."
    )


def format_performance_summary_block(
    out: dict[str, Any],
    *,
    demo_monitoring_enabled: bool,
    llm_provider: str,
) -> str:
    """Compact block for CLI / Rich (does not include full KG dump)."""
    m = out.get("metrics") or {}
    demo = m.get("demo_perf") if isinstance(m.get("demo_perf"), dict) else {}
    lines: list[str] = ["=== Performance (POC sampled) ==="]

    if not demo_monitoring_enabled:
        lines.append(
            "Monitoring: off (set DEMO_MONITORING_ENABLED=true for API/CPU/GPU sampling between pipeline nodes)."
        )
    elif demo.get("gpu_status") == "monitoring_disabled_or_empty_trace":
        lines.append("Monitoring: enabled but no trace rows were captured for this response.")

    route = out.get("route_taken")
    mode = out.get("mode")
    kg_hits = int(out.get("kg_hits") if out.get("kg_hits") is not None else len(out.get("kg_results") or []))
    evc = m.get("evidence_files_count")
    try:
        evc_i = int(float(evc)) if evc is not None else len(out.get("evidence_files") or [])
    except (TypeError, ValueError):
        evc_i = len(out.get("evidence_files") or [])

    prov = (llm_provider or "none").strip().lower()
    llm_on = llm_was_used(out)
    lines.append(
        f"Mode: {mode}  |  Route: {route}  |  LLM configured: {'yes' if prov != 'none' else 'no'}  "
        f"|  LLM used (wall): {'yes' if llm_on else 'no'}"
    )
    lines.append(f"KG hits: {kg_hits}  |  Evidence files: {evc_i}")
    lines.append(
        "Latencies ms — "
        f"e2e={_na(m.get('latency_e2e_ms'), fmt='{:.1f}')}  "
        f"router={_na(m.get('latency_router_ms'), fmt='{:.1f}')}  "
        f"kg={_na(m.get('latency_kg_ms'), fmt='{:.1f}')}  "
        f"llm={_na(m.get('latency_llm_ms'), fmt='{:.1f}')}  "
        f"synth={_na(m.get('latency_synth_ms'), fmt='{:.1f}')}  "
        f"cpu_process={_na(m.get('cpu_process_time_ms'), fmt='{:.1f}')}"
    )

    if demo_monitoring_enabled and demo:
        lines.append(
            "API CPU % (psutil, sampled) — "
            f"peak={_na(demo.get('api_process_cpu_pct_peak'), fmt='{:.1f}')}  "
            f"end={_na(demo.get('api_process_cpu_pct_end'), fmt='{:.1f}')}"
        )
        lines.append(
            "GPU aggregate (max across monitored cards) — "
            f"before={_na(demo.get('gpu_util_pct_before'), fmt='{:.1f}')}  "
            f"during={_na(demo.get('gpu_util_pct_during'), fmt='{:.1f}')}  "
            f"after={_na(demo.get('gpu_util_pct_after'), fmt='{:.1f}')}  "
            f"| mem MB during={_na(demo.get('gpu_mem_used_mb_during'), fmt='{:.1f}')}"
        )
        lines.append("Per-GPU cards (DEMO_GPU_IDS order):")
        lines.extend(format_gpu_cards_lines(demo))
    elif demo_monitoring_enabled:
        lines.append("Demo perf: N/A (no folded payload).")

    return "\n".join(lines)


def compare_row_from_out(out: dict[str, Any], *, requested_mode: str) -> dict[str, Any]:
    """Normalize one ``run_query`` result for Streamlit / benchmark matrix rows."""
    m = out.get("metrics") or {}
    demo = m.get("demo_perf") if isinstance(m.get("demo_perf"), dict) else {}
    return {
        "requested_mode": requested_mode,
        "route_taken": out.get("route_taken"),
        "kg_hits": out.get("kg_hits"),
        "evidence_files_count": m.get("evidence_files_count"),
        "latency_e2e_ms": m.get("latency_e2e_ms"),
        "latency_router_ms": m.get("latency_router_ms"),
        "latency_kg_ms": m.get("latency_kg_ms"),
        "latency_llm_ms": m.get("latency_llm_ms"),
        "latency_synth_ms": m.get("latency_synth_ms"),
        "cpu_process_time_ms": m.get("cpu_process_time_ms"),
        "gpu_util_pct_during": demo.get("gpu_util_pct_during"),
        "gpu_mem_used_mb_during": demo.get("gpu_mem_used_mb_during"),
        "used_llm": llm_was_used(out),
        "gpu_cards": demo.get("gpu_cards"),
        "performance_interpretation": demo.get("performance_interpretation"),
    }


def api_payload_to_compare_row(data: dict[str, Any], *, requested_mode: str) -> dict[str, Any]:
    """Map FastAPI /query JSON into the same shape as ``compare_row_from_out``."""
    m = data.get("metrics") or {}
    demo = m.get("demo_perf") if isinstance(m.get("demo_perf"), dict) else {}
    llm_ms = float(m.get("latency_llm_ms") or 0.0)
    used = llm_ms > 0.5 or data.get("route_taken") == "kg_plus_llm"
    return {
        "requested_mode": requested_mode,
        "route_taken": data.get("route_taken"),
        "kg_hits": data.get("kg_hits"),
        "evidence_files_count": m.get("evidence_files_count"),
        "latency_e2e_ms": m.get("latency_e2e_ms"),
        "latency_router_ms": m.get("latency_router_ms"),
        "latency_kg_ms": m.get("latency_kg_ms"),
        "latency_llm_ms": m.get("latency_llm_ms"),
        "latency_synth_ms": m.get("latency_synth_ms"),
        "cpu_process_time_ms": m.get("cpu_process_time_ms"),
        "gpu_util_pct_during": demo.get("gpu_util_pct_during"),
        "gpu_mem_used_mb_during": demo.get("gpu_mem_used_mb_during"),
        "used_llm": used,
        "gpu_cards": demo.get("gpu_cards"),
        "performance_interpretation": demo.get("performance_interpretation"),
    }
