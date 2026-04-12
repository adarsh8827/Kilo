"""Streamlit UI: all query modes + comparison matrix + agent search results."""

from __future__ import annotations

import os
import time
from typing import Any

import httpx
import streamlit as st

from config import get_settings
from monitoring.perf_display import compare_winner_summary, format_cli_compare_table, format_demo_five_block
from state import coalesce_query_repo_scope

DEFAULT_API = os.environ.get("CODEGRAPH_UI_API_BASE", "http://127.0.0.1:8004")
DEFAULT_REPO_ID = os.environ.get("CODEGRAPH_REPO_ID", "local")
DEFAULT_COMMIT_HASH = os.environ.get("CODEGRAPH_COMMIT_HASH", "HEAD")


def _api_payload_to_out_dict(data: dict[str, Any], *, fallback_mode: str) -> dict[str, Any]:
    """Shape API /query JSON like ``run_query`` output for ``format_demo_five_block``."""
    dbg = data.get("debug") if isinstance(data.get("debug"), dict) else {}
    rg = data.get("raw_graph") if isinstance(data.get("raw_graph"), dict) else {}
    kg = rg.get("kg_results") if isinstance(rg.get("kg_results"), list) else []
    return {
        "final_answer": data.get("answer"),
        "route_taken": data.get("route_taken"),
        "mode": str(dbg.get("requested_mode") or fallback_mode),
        "use_llm": dbg.get("use_llm"),
        "kg_hits": data.get("kg_hits"),
        "kg_results": kg,
        "evidence_files": data.get("evidence_files"),
        "semantic_results": data.get("semantic_results") or [],
        "metrics": data.get("metrics") or {},
    }


def _compare_session_to_matrix_rows(compare: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for m in COMPARE_MODE_ORDER:
        d = compare.get(m) or {}
        met = d.get("metrics") or {}
        demo = met.get("demo_perf") if isinstance(met.get("demo_perf"), dict) else {}
        rows.append(
            {
                "mode": m,
                "route_taken": d.get("route_taken"),
                "query_type": None,
                "router_intent": None,
                "kg_hits": d.get("kg_hits", 0),
                "latency_e2e_ms": met.get("latency_e2e_ms"),
                "latency_kg_ms": met.get("latency_kg_ms"),
                "latency_llm_ms": met.get("latency_llm_ms"),
                "latency_synth_ms": met.get("latency_synth_ms"),
                "cpu_process_time_ms": met.get("cpu_process_time_ms"),
                "gpu_util_pct_during": demo.get("gpu_util_pct_during"),
                "gpu_mem_used_mb_during": demo.get("gpu_mem_used_mb_during"),
                "gpu_cards": demo.get("gpu_cards"),
                "performance_interpretation": demo.get("performance_interpretation"),
            }
        )
    return rows


def _post_json(path: str, payload: dict[str, Any], base: str) -> dict[str, Any]:
    url = base.rstrip("/") + path
    with httpx.Client(timeout=180.0) as client:
        r = client.post(url, json=payload)
        r.raise_for_status()
        return r.json()


def _get_json(path: str, base: str) -> dict[str, Any]:
    url = base.rstrip("/") + path
    with httpx.Client(timeout=30.0) as client:
        r = client.get(url)
        r.raise_for_status()
        return r.json()


def _post_query(payload: dict[str, Any], base: str) -> dict[str, Any]:
    """Post query to current API."""
    return _post_json("/query", payload, base)


def _get_metrics(base: str) -> dict[str, Any]:
    """Fetch metrics from current API."""
    return _get_json("/metrics", base)


def _get_metrics_live(base: str) -> dict[str, Any]:
    return _get_json("/metrics/live", base)


def _get_metrics_requests(base: str, limit: int = 30) -> dict[str, Any]:
    return _get_json(f"/metrics/requests?limit={limit}", base)


def _refresh_live_snapshot(api_base: str) -> None:
    """Fetch GET /metrics/live and store in session (CPU/GPU % for API process + demo GPU)."""
    try:
        st.session_state["live_snapshot_payload"] = _get_metrics_live(api_base)
        st.session_state["live_snapshot_ts"] = time.time()
        st.session_state.pop("live_snapshot_error", None)
    except Exception as e:  # noqa: BLE001
        st.session_state["live_snapshot_error"] = str(e)


MODE_ORDER = ["auto", "cpu_first", "gpu_first", "vector_rag", "hybrid"]
# Same-question comparison runs all five modes (matches CLI / benchmark matrix).
COMPARE_MODE_ORDER = ["cpu_first", "auto", "gpu_first", "vector_rag", "hybrid"]
MODE_LABELS = {
    "auto": "Auto (KG code vs LLM)",
    "cpu_first": "CPU-first (graph)",
    "gpu_first": "GPU-first (+ LLM)",
    "vector_rag": "Vector RAG",
    "hybrid": "Hybrid GraphRAG",
}

_KG_TABLE_LIMIT = 50


def _kg_results_list(data: dict[str, Any]) -> list[dict[str, Any]]:
    """KG rows from API payload (raw_graph.kg_results or evidence)."""
    rg = data.get("raw_graph")
    if isinstance(rg, dict):
        kgr = rg.get("kg_results")
        if isinstance(kgr, list):
            return [x for x in kgr if isinstance(x, dict)]
    ev = data.get("evidence")
    if isinstance(ev, list):
        return [x for x in ev if isinstance(x, dict)]
    return []


def _semantic_results_list(data: dict[str, Any]) -> list[dict[str, Any]]:
    sem = data.get("semantic_results")
    if isinstance(sem, list):
        return [x for x in sem if isinstance(x, dict)]
    return []


def _kg_rows_for_table(kg: list[dict[str, Any]], *, limit: int = _KG_TABLE_LIMIT) -> tuple[list[dict[str, Any]], int]:
    """Return table rows and total count (for truncation caption)."""
    total = len(kg)
    out: list[dict[str, Any]] = []
    for it in kg[:limit]:
        out.append(
            {
                "type": it.get("type"),
                "name": it.get("name"),
                "fqn": it.get("fqn"),
                "file": it.get("file_path"),
                "start": it.get("start_line"),
                "end": it.get("end_line"),
            }
        )
    return out, total


def _gpu_cards_summary(demo_perf: object) -> str:
    if not isinstance(demo_perf, dict):
        return ""
    cards = demo_perf.get("gpu_cards")
    if not isinstance(cards, list) or not cards:
        return ""
    parts: list[str] = []
    for c in cards[:8]:
        if not isinstance(c, dict):
            continue
        parts.append(
            "GPU{id}:{util}% mem{dmem}MB".format(
                id=c.get("gpu_id", "?"),
                util=c.get("util_during_pct") if c.get("util_during_pct") is not None else "—",
                dmem=c.get("mem_mb_during") if c.get("mem_mb_during") is not None else "—",
            )
        )
    return " | ".join(parts)


def _render_recent_requests_block(api_base: str) -> None:
    st.subheader("Recent requests (demo monitoring)")
    st.caption(
        "Newest **on top**. **cpu_time_ms** = process CPU time for the whole request. "
        "**cpu_pct_peak** / **cpu_pct_end** = psutil instant % between snapshots. "
        "**per-GPU** column summarizes `metrics.demo_perf.gpu_cards` when present."
    )
    try:
        hist = _get_metrics_requests(api_base, limit=40)
        rows_raw = list(hist.get("requests") or [])
        rows_raw.sort(key=lambda r: str(r.get("ts_iso") or ""), reverse=True)
        if rows_raw:
            st.dataframe(
                [
                    {
                        "time": r.get("ts_iso"),
                        "question": (r.get("question") or "")[:160],
                        "mode": r.get("mode"),
                        "route": r.get("route_taken"),
                        "kg_hits": r.get("kg_hits"),
                        "model": r.get("model_name"),
                        "gpus": (
                            ",".join(str(x) for x in r.get("demo_gpu_ids") or [])
                            if isinstance(r.get("demo_gpu_ids"), list)
                            else str(r.get("demo_gpu_id", ""))
                        ),
                        "per_gpu": _gpu_cards_summary(r.get("demo_perf")),
                        "api_pid": r.get("api_process_pid"),
                        "cpu_pct_peak": r.get("api_process_cpu_pct_peak"),
                        "cpu_pct_end": r.get("api_process_cpu_pct_end"),
                        "cpu_time_ms": r.get("cpu_process_time_ms"),
                        "gpu_pct_during": r.get("gpu_util_pct_during"),
                        "latency_ms": r.get("latency_e2e_ms"),
                    }
                    for r in rows_raw
                ],
                width="stretch",
            )
        else:
            st.info("No recorded requests yet (enable demo monitoring and run queries).")
    except Exception as e:
        st.warning(f"Request history unavailable: {e}")


def _render_kg_comparison_columns(compare: dict[str, dict[str, Any]]) -> None:
    st.subheader("KG retrieval by mode")
    st.caption(
        "Structured **kg_results** returned for each mode (same question). "
        "Vector-backed modes also list **semantic_results** count when non-empty."
    )
    cols = st.columns(len(COMPARE_MODE_ORDER))
    for i, mode in enumerate(COMPARE_MODE_ORDER):
        with cols[i]:
            d = compare.get(mode) or {}
            st.markdown(f"**{MODE_LABELS.get(mode, mode)}**")
            n_sem = len(_semantic_results_list(d))
            if n_sem:
                st.caption(f"Vector rows: **{n_sem}**")
            kg = _kg_results_list(d)
            if not kg:
                st.info("No KG rows for this mode.")
                continue
            table, total = _kg_rows_for_table(kg)
            st.dataframe(table, width="stretch")
            if total > len(table):
                st.caption(f"Showing **{len(table)}** of **{total}** KG rows.")


def _demo_metrics_row(data: dict[str, Any]) -> dict[str, Any]:
    m = data.get("metrics") or {}
    demo = m.get("demo_perf") if isinstance(m.get("demo_perf"), dict) else {}
    ctp = m.get("cpu_process_time_ms")
    cpu_time_ms = float(ctp) if ctp is not None else None
    return {
        "e2e": float(m.get("latency_e2e_ms") or 0.0),
        "kg": float(m.get("latency_kg_ms") or 0.0),
        "llm": float(m.get("latency_llm_ms") or 0.0),
        "route": data.get("route_taken"),
        "kg_hits": int(data.get("kg_hits") or 0),
        "gpu_during": demo.get("gpu_util_pct_during"),
        "cpu_time_ms": cpu_time_ms,
        "cpu_peak": demo.get("api_process_cpu_pct_peak"),
        "cpu_end": demo.get("api_process_cpu_pct_end"),
    }


def _render_comparison_result_box(mode: str, data: dict[str, Any]) -> None:
    """One tab: answer, top KG/vector hits, latency, and optional per-GPU rows."""
    title = MODE_LABELS.get(mode, mode)
    metrics = data.get("metrics", {}) or {}
    row = _demo_metrics_row(data)
    route = data.get("route_taken", "—")
    debug = data.get("debug") if isinstance(data.get("debug"), dict) else {}
    errs = debug.get("errors") or []
    warns = debug.get("warnings") or []
    n_sem = len(_semantic_results_list(data))

    st.markdown(f"##### {title}")
    st.caption(
        f"Route `{route}` · **{int(data.get('kg_hits') or 0)}** KG rows · "
        f"**{len(data.get('evidence_files') or [])}** files"
        + (f" · **{n_sem}** vector rows" if n_sem else "")
    )

    if errs:
        st.error(" · ".join(str(e) for e in errs[:4]))
    if warns:
        st.warning(" · ".join(str(w) for w in warns[:4]))

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("E2E ms", f"{row['e2e']:.0f}")
    m2.metric("KG ms", f"{row['kg']:.0f}")
    m3.metric("LLM ms", f"{row['llm']:.0f}")
    m4.metric("Router conf.", f"{float(data.get('router_confidence') or 0):.2f}")

    demo_raw = metrics.get("demo_perf")
    demo_d: dict[str, Any] = demo_raw if isinstance(demo_raw, dict) else {}
    has_demo = bool(demo_d)
    ctp = metrics.get("cpu_process_time_ms")
    if has_demo or ctp is not None:
        g1, g2, g3 = st.columns(3)
        if has_demo:
            g1.caption(f"GPU during (max monitored): **{demo_d.get('gpu_util_pct_during', '—')}** %")
        else:
            g1.caption("GPU during: **—** (`DEMO_MONITORING_ENABLED` off or no samples)")
        g2.caption(
            "API CPU time: **"
            + (f"{float(ctp):.0f}" if ctp is not None else "—")
            + "** ms (`process_time`, whole request)"
        )
        if has_demo:
            g3.caption(
                "API CPU % (psutil): **"
                + str(demo_d.get("api_process_cpu_pct_peak", demo_d.get("api_process_cpu_pct_end", "—")))
                + "** peak / end (sparse between polls)"
            )
        else:
            g3.caption("API CPU % (psutil): **—** (needs demo monitoring + polls)")

    gc = demo_d.get("gpu_cards") if isinstance(demo_d, dict) else None
    if isinstance(gc, list) and gc:
        st.markdown("**Per-GPU (monitored indices)**")
        st.dataframe(gc, width="stretch", hide_index=True)
    pi = demo_d.get("performance_interpretation") if isinstance(demo_d, dict) else None
    if isinstance(pi, str) and pi.strip():
        st.caption(pi.strip())

    ans = (data.get("answer") or "").strip()
    if ans:
        st.markdown("**Answer**")
        preview = ans if len(ans) <= 12000 else ans[:12000] + "\n… (truncated)"
        st.text_area(
            " ",
            value=preview,
            height=220,
            disabled=True,
            label_visibility="collapsed",
            key=f"cmp_ans_{mode}",
        )
    else:
        st.markdown("**Answer**")
        st.caption("No answer text (empty response or query error).")

    kg = _kg_results_list(data)
    st.markdown("**Graph retrieval (top hits)**")
    if kg:
        lines: list[str] = []
        for i, it in enumerate(kg[:10], 1):
            fp = it.get("file_path") or ""
            sl = it.get("start_line")
            fqn = it.get("fqn") or it.get("name") or "?"
            typ = it.get("type") or "?"
            lines.append(f"{i}. `{typ}` **{fqn}** — `{fp}:{sl}`")
        st.markdown("\n".join(lines))
        if len(kg) > 10:
            st.caption(f"Showing 10 of **{len(kg)}** rows — open *Full retrieval tables* below for the complete set.")
    else:
        st.caption("No KG rows for this mode.")

    sem = _semantic_results_list(data)
    if sem:
        st.markdown("**Vector / semantic (top)**")
        st.dataframe(
            [
                {
                    "type": r.get("type"),
                    "fqn": (str(r.get("fqn") or "")[:72]),
                    "file": (str(r.get("file_path") or "")[:40]),
                    "line": r.get("start_line"),
                    "dist": r.get("distance"),
                }
                for r in sem[:10]
            ],
            width="stretch",
            hide_index=True,
        )
        if len(sem) > 10:
            st.caption(f"Showing 10 of **{len(sem)}** vector rows.")


def _render_five_mode_comparison(compare: dict[str, dict[str, Any]], api_base: str) -> None:
    """Summary table + bar charts + tabbed per-mode detail (same NL question)."""
    st.markdown("---")
    st.subheader("5-mode comparison (same question)")
    st.caption(
        f"API: `{api_base.rstrip('/')}` · Same **use_llm** flag for every mode (sidebar). "
        "Charts use server-reported `metrics` (+ `demo_perf` when monitoring is on). "
        "GPU % is **card-level** (NVML / nvidia-smi), not isolated to the API PID."
    )

    rows = []
    chart_lat = {"mode": [], "KG ms": [], "LLM ms": [], "Synth ms": []}
    for m in COMPARE_MODE_ORDER:
        d = compare.get(m) or {}
        r = _demo_metrics_row(d)
        met = d.get("metrics") or {}
        rows.append(
            {
                "Mode": MODE_LABELS.get(m, m),
                "E2E ms": round(r["e2e"], 1),
                "KG ms": round(r["kg"], 1),
                "LLM ms": round(r["llm"], 1),
                "Route": r["route"],
                "KG hits": r["kg_hits"],
                "GPU during %": r["gpu_during"],
                "GPU mem MB": met.get("demo_perf", {}).get("gpu_mem_used_mb_during")
                if isinstance(met.get("demo_perf"), dict)
                else None,
                "API CPU time ms": round(r["cpu_time_ms"], 1) if r["cpu_time_ms"] is not None else None,
                "API CPU peak %": r["cpu_peak"],
                "API CPU end %": r["cpu_end"],
            }
        )
        chart_lat["mode"].append(m)
        chart_lat["KG ms"].append(round(r["kg"], 2))
        chart_lat["LLM ms"].append(round(r["llm"], 2))
        synth = float(met.get("latency_synth_ms") or 0.0)
        chart_lat["Synth ms"].append(round(synth, 2))
    st.dataframe(rows, width="stretch", hide_index=True)

    try:
        import pandas as pd

        df_e2e = pd.DataFrame(
            {
                "mode": [x["Mode"] for x in rows],
                "e2e_ms": [float(x["E2E ms"]) for x in rows],
            }
        ).set_index("mode")
        df_cpu = pd.DataFrame(
            {
                "mode": [x["Mode"] for x in rows],
                "cpu_process_ms": [float(x["API CPU time ms"] or 0) for x in rows],
            }
        ).set_index("mode")
        df_gpu = pd.DataFrame(
            {
                "mode": [x["Mode"] for x in rows],
                "gpu_util_pct": [float(x["GPU during %"] or 0) if x["GPU during %"] is not None else 0.0 for x in rows],
            }
        ).set_index("mode")
        df_gmem = pd.DataFrame(
            {
                "mode": [x["Mode"] for x in rows],
                "gpu_mem_mb": [float(x["GPU mem MB"] or 0) for x in rows],
            }
        ).set_index("mode")
        df_stack = pd.DataFrame(chart_lat).set_index("mode")
        c1, c2 = st.columns(2)
        with c1:
            st.markdown("**E2E latency (ms)**")
            st.bar_chart(df_e2e)
            st.markdown("**CPU process time (ms)**")
            st.bar_chart(df_cpu)
        with c2:
            st.markdown("**GPU util during (%, max monitored)**")
            st.bar_chart(df_gpu)
            st.markdown("**GPU mem during (MB)**")
            st.bar_chart(df_gmem)
        st.markdown("**Stacked stage latency (ms)** — KG / LLM / synthesiser")
        st.bar_chart(df_stack)
    except Exception as e:  # noqa: BLE001
        st.caption(f"Charts skipped ({e}).")

    st.markdown("##### Per-mode detail")
    tabs = st.tabs([MODE_LABELS.get(m, m) for m in COMPARE_MODE_ORDER])
    for i, mode in enumerate(COMPARE_MODE_ORDER):
        with tabs[i]:
            _render_comparison_result_box(mode, compare.get(mode, {}))

    with st.expander("Full retrieval tables (KG + vector, all modes)", expanded=False):
        _render_kg_comparison_columns(compare)


def _render_live_sidebar_block(api_base: str) -> None:
    """Live CPU/GPU snapshot from GET /metrics/live (point-in-time, not per-request)."""
    st.markdown("##### Live server snapshot")
    st.caption(
        "Updates after each **Run** or **Refresh**. Shows this **API worker** (PID) plus every GPU index listed in "
        "**DEMO_GPU_IDS** (comma-separated, e.g. `3,4,5,6`). Per-request metrics use the same set plus polling when enabled."
    )
    if st.button("Refresh live snapshot", key="btn_refresh_live"):
        _refresh_live_snapshot(api_base)

    err = st.session_state.get("live_snapshot_error")
    if err:
        st.caption(f"Last error: {err}")

    live = st.session_state.get("live_snapshot_payload")
    if not live:
        st.info("Run a query or click Refresh to load CPU/GPU snapshot.")
        return

    ts = st.session_state.get("live_snapshot_ts")
    if ts:
        st.caption(f"Snapshot: {time.strftime('%H:%M:%S', time.localtime(ts))}")

    st.caption(live.get("disclaimer_card_level", ""))
    st.success(live.get("badge_dedicated_demo_gpu", ""))
    if not live.get("demo_monitoring_enabled"):
        st.warning("Set DEMO_MONITORING_ENABLED=true on the API for per-request demo_perf + history table.")
    snap = live.get("snapshot") or {}
    st.metric("API worker PID", f"{live.get('api_process_pid') or snap.get('api_process_pid', '—')}")
    st.metric("API process CPU %", f"{snap.get('api_process_cpu_pct', '—')}")
    st.metric("API RSS MB", f"{snap.get('api_process_mem_mb', '—')}")
    st.metric("System CPU %", f"{snap.get('system_cpu_pct', '—')}")
    mon = live.get("gpus_monitored") or snap.get("gpus_monitored") or []
    if mon:
        st.markdown("**Monitored GPUs (from env)**")
        st.dataframe(
            [
                {
                    "idx": g.get("index"),
                    "name": g.get("name"),
                    "util_pct": g.get("util_pct"),
                    "mem_used_mb": g.get("mem_used_mb"),
                    "mem_total_mb": g.get("mem_total_mb"),
                    "source": g.get("source"),
                }
                for g in mon
            ],
            width="stretch",
        )
    else:
        dg = snap.get("gpu") or {}
        st.metric("Primary GPU util %", f"{dg.get('util_pct', '—')}")
        st.metric("Primary GPU mem MB", f"{dg.get('mem_used_mb', '—')}")


def main() -> None:
    st.set_page_config(page_title="CodeGraph POC", layout="wide")
    st.title("CodeGraph POC — all phases (CPU / GPU / Vector / Hybrid)")

    api_base = st.sidebar.text_input("API base URL", value=DEFAULT_API)
    if "streamlit_live_seeded" not in st.session_state:
        st.session_state["streamlit_live_seeded"] = True
        try:
            _refresh_live_snapshot(api_base)
        except Exception:
            pass

    repo_id = st.sidebar.text_input("Repo ID", value=DEFAULT_REPO_ID)
    commit_hash = st.sidebar.text_input("Commit hash", value=DEFAULT_COMMIT_HASH)
    mode = st.sidebar.selectbox(
        "Query mode",
        options=MODE_ORDER,
        format_func=lambda x: MODE_LABELS[x],
    )
    use_llm = st.sidebar.checkbox(
        "Use LLM with context (vector_rag / hybrid / explain on cpu_first)",
        value=False,
    )
    st.sidebar.caption(
        "LLM is configured on the **API** process (`LLM_PROVIDER`). "
        "If unset there, the API answers KG-only when routing allows."
    )
    st.sidebar.caption(
        "GPU/CPU per-request charts need **DEMO_MONITORING_ENABLED=true** and **DEMO_GPU_IDS** on the API host."
    )

    st.sidebar.markdown("### Design comparison matrix")
    st.sidebar.markdown(
        "| Dimension | CPU / Graph | Vector RAG | Hybrid |\n"
        "|---|---|---|---|\n"
        "| Retrieval | SQL graph lookup | pgvector similarity | pgvector + graph evidence |\n"
        "| Structural | Exact callers/callees/defs | best-effort semantic | semantic + structural grounding |\n"
    )

    with st.sidebar.expander("Live server monitoring", expanded=True):
        _render_live_sidebar_block(api_base)

    q = st.text_area("Question", value="where is router_node defined", height=100)

    run_single = st.button("Run single mode")
    run_compare = st.button("Run all 5 modes comparison")

    if run_single:
        t0 = time.perf_counter()
        eff_repo, eff_commit = coalesce_query_repo_scope(repo_id, commit_hash)
        try:
            data = _post_query(
                {
                    "question": q,
                    "mode": mode,
                    "repo_id": eff_repo,
                    "commit_hash": eff_commit,
                    "use_llm": use_llm,
                },
                api_base,
            )
            st.session_state["last"] = data
            st.session_state["latency_ms"] = (time.perf_counter() - t0) * 1000.0
            _refresh_live_snapshot(api_base)
        except Exception as e:
            st.error(str(e))

    if run_compare:
        t0 = time.perf_counter()
        eff_repo, eff_commit = coalesce_query_repo_scope(repo_id, commit_hash)
        try:
            compare: dict[str, dict[str, Any]] = {}
            for m in COMPARE_MODE_ORDER:
                payload = {
                    "question": q,
                    "mode": m,
                    "repo_id": eff_repo,
                    "commit_hash": eff_commit,
                    "use_llm": use_llm,
                }
                compare[m] = _post_query(payload, api_base)
            st.session_state["compare"] = compare
            st.session_state["latency_ms"] = (time.perf_counter() - t0) * 1000.0
            _refresh_live_snapshot(api_base)
        except Exception as e:
            st.error(str(e))

    compare = st.session_state.get("compare")
    last = st.session_state.get("last")

    screen1, screen2, screen3 = st.tabs(
        ["Screen 1: Single query", "Screen 2: Compare modes", "Screen 3: Recent requests"]
    )

    with screen3:
        _render_recent_requests_block(api_base)

    with screen2:
        if compare and isinstance(compare, dict) and len(compare) >= 1:
            rows_m = _compare_session_to_matrix_rows(compare)
            st.markdown("#### Comparison table (matches CLI `compare`)")
            st.code(format_cli_compare_table(q, rows_m), language=None)
            st.success(compare_winner_summary(rows_m))
            _render_five_mode_comparison(compare, api_base)
        else:
            st.info("Run **Run all 5 modes comparison** above, then open this tab again.")

    with screen1:
        mcol1, mcol2 = st.columns(2)
        with mcol1:
            st.metric("Last run client latency", f"{st.session_state.get('latency_ms', 0):.1f} ms")
        with mcol2:
            try:
                agg = _get_metrics(api_base)
                st.metric("Queries logged (server)", agg.get("total_queries", 0))
            except Exception:
                st.metric("Queries logged (server)", "—")

        st.subheader("Live telemetry matrix")
        try:
            agg = _get_metrics(api_base)
            st.dataframe(
                {
                    "Metric": [
                        "Total queries",
                        "KG-only queries",
                        "KG+LLM queries",
                    ],
                    "Value": [
                        agg.get("total_queries"),
                        agg.get("kg_only"),
                        agg.get("kg_plus_llm"),
                    ],
                },
                width="stretch",
            )
        except Exception as e:
            st.warning(f"Metrics unavailable: {e}")

        if last:
            st.markdown("---")
            dbg_scope = last.get("debug") if isinstance(last.get("debug"), dict) else {}
            eff_r = dbg_scope.get("effective_repo_id") or coalesce_query_repo_scope(repo_id, commit_hash)[0]
            eff_c = dbg_scope.get("effective_commit_hash") or coalesce_query_repo_scope(repo_id, commit_hash)[1]
            st.caption(
                f"Single-mode scope → api={api_base.rstrip('/')} | repo_id={eff_r!r} | commit_hash={eff_c!r}"
            )
            hits = int(last.get("kg_hits") or 0)
            st.metric("KG hits (last run)", hits)
            if hits == 0:
                st.info(
                    "No matching code in KG for this **repo_id** + **commit_hash**. "
                    "Align with ingest: `python main.py ingest --project-root <path> --repo-id <id> --commit-hash HEAD`."
                )
            st.subheader("Answer")
            st.write(last.get("answer", ""))
            st.caption(
                f"Route: {last.get('route_taken')} | "
                f"Confidence: {last.get('router_confidence')} | "
                f"Server latency: {last.get('metrics', {}).get('latency_e2e_ms')} ms"
            )
            debug = last.get("debug", {})
            if debug.get("warnings"):
                st.warning(" ; ".join(debug["warnings"]))
            if debug.get("errors"):
                st.error(" ; ".join(debug["errors"]))

            settings_ui = get_settings()
            out_like = _api_payload_to_out_dict(last, fallback_mode=mode)
            st.caption(
                "Five-block text uses this machine’s `get_settings()` for monitoring/LLM flags; "
                "numeric metrics come from the API response."
            )
            st.subheader("Five-block performance (CLI parity)")
            st.code(
                format_demo_five_block(
                    out_like,
                    demo_monitoring_enabled=bool(settings_ui.demo_monitoring_enabled),
                    llm_provider=str(settings_ui.llm_provider or "none"),
                ),
                language=None,
            )

            demo = (last.get("metrics") or {}).get("demo_perf")
            if isinstance(demo, dict) and demo:
                with st.expander("Demo performance (raw JSON)"):
                    st.json({k: v for k, v in demo.items() if k not in ("disclaimer", "disclaimer_dedicated_gpu")})
            st.subheader("Agent search / retrieval (raw_graph)")
            st.json(last.get("raw_graph"))
            with st.expander("Evidence JSON"):
                st.json(last.get("evidence", []))
                st.json(last.get("evidence_files", []))
        else:
            st.info("Run **Run single mode** above to populate this screen.")


if __name__ == "__main__":
    main()
