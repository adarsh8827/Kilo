"""Streamlit UI: all query modes + comparison matrix + agent search results."""

from __future__ import annotations

import os
import time
from typing import Any

import httpx
import streamlit as st

from state import coalesce_query_repo_scope

DEFAULT_API = os.environ.get("CODEGRAPH_UI_API_BASE", "http://127.0.0.1:8004")
DEFAULT_REPO_ID = os.environ.get("CODEGRAPH_REPO_ID", "local")
DEFAULT_COMMIT_HASH = os.environ.get("CODEGRAPH_COMMIT_HASH", "HEAD")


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


MODE_ORDER = ["cpu_first", "gpu_first", "vector_rag", "hybrid"]
MODE_LABELS = {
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


def _render_recent_requests_block(api_base: str) -> None:
    st.subheader("Recent requests (demo monitoring)")
    st.caption(
        "Newest **on top**. **cpu_time_ms** = process CPU time for the whole request. "
        "**cpu_pct_peak** / **cpu_pct_end** = psutil instant % between snapshots. GPU % is card-level."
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
                        "question": (r.get("question") or "")[:200],
                        "mode": r.get("mode"),
                        "route": r.get("route_taken"),
                        "model": r.get("model_name"),
                        "gpus": (
                            ",".join(str(x) for x in r.get("demo_gpu_ids") or [])
                            if isinstance(r.get("demo_gpu_ids"), list)
                            else str(r.get("demo_gpu_id", ""))
                        ),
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
    cols = st.columns(4)
    for i, mode in enumerate(MODE_ORDER):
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
    """One quadrant: answer, top KG/vector hits, and latency — for Run all 4 modes."""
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


def _render_four_mode_comparison(compare: dict[str, dict[str, Any]], api_base: str) -> None:
    """Summary table + 2×2 grid of rich per-mode result boxes."""
    st.markdown("---")
    st.subheader("4-mode comparison")
    st.caption(
        f"API: `{api_base.rstrip('/')}` · Same question & repo for all four runs. "
        "Each box shows the **answer**, **top graph hits**, and **vector rows** (when returned). "
        "Demo **GPU** / **CPU** captions appear when `DEMO_MONITORING_ENABLED=true` on the API. "
        "**API CPU time ms** = reliable request CPU (`time.process_time()`); **API CPU %** = instant psutil between polls (often 0 when I/O-bound)."
    )

    rows = []
    for m in MODE_ORDER:
        d = compare.get(m) or {}
        r = _demo_metrics_row(d)
        rows.append(
            {
                "Mode": MODE_LABELS.get(m, m),
                "E2E ms": round(r["e2e"], 1),
                "KG ms": round(r["kg"], 1),
                "LLM ms": round(r["llm"], 1),
                "Route": r["route"],
                "KG hits": r["kg_hits"],
                "GPU during %": r["gpu_during"],
                "API CPU time ms": round(r["cpu_time_ms"], 1) if r["cpu_time_ms"] is not None else None,
                "API CPU peak %": r["cpu_peak"],
                "API CPU end %": r["cpu_end"],
            }
        )
    st.dataframe(rows, width="stretch", hide_index=True)

    st.markdown("##### Per-mode results")
    top_left, top_right = st.columns(2)
    with top_left:
        with st.container(border=True):
            _render_comparison_result_box(MODE_ORDER[0], compare.get(MODE_ORDER[0], {}))
    with top_right:
        with st.container(border=True):
            _render_comparison_result_box(MODE_ORDER[1], compare.get(MODE_ORDER[1], {}))

    bot_left, bot_right = st.columns(2)
    with bot_left:
        with st.container(border=True):
            _render_comparison_result_box(MODE_ORDER[2], compare.get(MODE_ORDER[2], {}))
    with bot_right:
        with st.container(border=True):
            _render_comparison_result_box(MODE_ORDER[3], compare.get(MODE_ORDER[3], {}))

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
    run_compare = st.button("Run all 4 modes comparison")

    st.markdown("---")
    _render_recent_requests_block(api_base)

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
            for m in MODE_ORDER:
                payload = {
                    "question": q,
                    "mode": m,
                    "repo_id": eff_repo,
                    "commit_hash": eff_commit,
                    "use_llm": (m != "cpu_first"),
                }
                compare[m] = _post_query(payload, api_base)
            st.session_state["compare"] = compare
            st.session_state["latency_ms"] = (time.perf_counter() - t0) * 1000.0
            _refresh_live_snapshot(api_base)
        except Exception as e:
            st.error(str(e))

    # Show 4-mode comparison first when present (was easy to miss at bottom of page)
    compare = st.session_state.get("compare")
    if compare and isinstance(compare, dict) and len(compare) >= 1:
        _render_four_mode_comparison(compare, api_base)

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

    last = st.session_state.get("last")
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
                "**cpu_first** only returns rows already in Postgres for this **repo_id** + **commit_hash**. "
                "If the sidebar values do not match your ingest, you will see zero hits. "
                "Ingest example: `python main.py ingest --project-root <path> --repo-id local --commit-hash HEAD` "
                "(use the same `--repo-id` and `--commit-hash` here)."
            )
        st.subheader("Last single-mode answer")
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
        demo = (last.get("metrics") or {}).get("demo_perf")
        if isinstance(demo, dict) and demo:
            with st.expander("Demo performance (sampled) — last single request"):
                st.caption(demo.get("disclaimer", ""))
                st.caption(demo.get("disclaimer_dedicated_gpu", ""))
                c1, c2, c3, c4, c5 = st.columns(5)
                c1.metric("Mode", str(demo.get("mode", "—")))
                c2.metric("Route", str(demo.get("route_taken", "—")))
                c3.metric("Model", str(demo.get("model_name") or "—"))
                dg = demo.get("demo_gpu_ids")
                c4.metric(
                    "Monitored GPUs",
                    ",".join(str(x) for x in dg) if isinstance(dg, list) and dg else str(demo.get("demo_gpu_id", "—")),
                )
                c5.metric("API PID", str(demo.get("api_process_pid") or "—"))
                st.write(
                    f"**GPU (primary name):** {demo.get('gpu_name') or '—'}  |  **KG hits:** {demo.get('kg_hits')}  |  "
                    f"**Evidence files:** {demo.get('evidence_files_count')}"
                )
                g1, g2, g3 = st.columns(3)
                g1.metric("GPU util before %", f"{demo.get('gpu_util_pct_before')}")
                g2.metric("GPU util during %", f"{demo.get('gpu_util_pct_during')}")
                g3.metric("GPU util after %", f"{demo.get('gpu_util_pct_after')}")
                p1, p2 = st.columns(2)
                p1.metric("API CPU % start", f"{demo.get('api_process_cpu_pct_start')}")
                p2.metric("API CPU % end", f"{demo.get('api_process_cpu_pct_end')}")
                m1, m2 = st.columns(2)
                m1.metric("API mem MB start", f"{demo.get('api_process_mem_mb_start')}")
                m2.metric("API mem MB end", f"{demo.get('api_process_mem_mb_end')}")
                if demo.get("gpu_status") == "unavailable":
                    st.warning("GPU sampler unavailable (install nvidia-ml-py / demo extra or nvidia-smi).")
                st.json({k: v for k, v in demo.items() if k not in ("disclaimer", "disclaimer_dedicated_gpu")})
        st.subheader("Agent search / retrieval (raw_graph)")
        st.json(last.get("raw_graph"))
        st.subheader("Evidence")
        st.json(last.get("evidence", []))
        st.subheader("Evidence files")
        st.json(last.get("evidence_files", []))


if __name__ == "__main__":
    main()
