"""Streamlit UI: all query modes + comparison matrix + agent search results."""

from __future__ import annotations

import os
import time
from typing import Any

import httpx
import streamlit as st

DEFAULT_API = os.environ.get("CODEGRAPH_UI_API_BASE", "http://127.0.0.1:8003")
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


MODE_ORDER = ["cpu_first", "gpu_first", "vector_rag", "hybrid"]
MODE_LABELS = {
    "cpu_first": "Phase 1 - CPU-first (graph only)",
    "gpu_first": "Phase 0 baseline - GPU-first (LLM only)",
    "vector_rag": "Phase 0 - Vector RAG",
    "hybrid": "Phase 2 - Hybrid GraphRAG",
}


def _render_mode_card(mode: str, data: dict[str, Any]) -> None:
    metrics = data.get("metrics", {}) or {}
    st.markdown(f"### {MODE_LABELS.get(mode, mode)}")
    st.caption(
        f"Route: {data.get('route_taken')} | "
        f"KG hits: {data.get('kg_hits', 0)} | "
        f"Evidence files: {len(data.get('evidence_files', []) or [])}"
    )
    m1, m2, m3 = st.columns(3)
    m1.metric("E2E ms", f"{float(metrics.get('latency_e2e_ms', 0.0) or 0.0):.1f}")
    m2.metric("KG ms", f"{float(metrics.get('latency_kg_ms', 0.0) or 0.0):.1f}")
    m3.metric("LLM ms", f"{float(metrics.get('latency_llm_ms', 0.0) or 0.0):.1f}")
    u1, u2 = st.columns(2)
    u1.metric("CPU process ms", f"{float(metrics.get('cpu_process_time_ms', 0.0) or 0.0):.1f}")
    u2.metric("GPU util hint", str(metrics.get("gpu_util_hint")))
    st.write(data.get("answer", ""))
    with st.expander("Evidence files"):
        st.json(data.get("evidence_files", []))
    with st.expander("Raw graph"):
        st.json(data.get("raw_graph", {}))


def main() -> None:
    st.set_page_config(page_title="CodeGraph POC", layout="wide")
    st.title("CodeGraph POC — all phases (CPU / GPU / Vector / Hybrid)")

    api_base = st.sidebar.text_input("API base URL", value=DEFAULT_API)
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

    q = st.text_area("Question", value="who calls com.example.Hello.run", height=100)

    run_single = st.button("Run single mode")
    run_compare = st.button("Run all 4 modes comparison")

    if run_single:
        t0 = time.perf_counter()
        try:
            data = _post_query(
                {
                    "question": q,
                    "mode": mode,
                    "repo_id": repo_id.strip(),
                    "commit_hash": commit_hash.strip(),
                    "use_llm": use_llm,
                },
                api_base,
            )
            st.session_state["last"] = data
            st.session_state["latency_ms"] = (time.perf_counter() - t0) * 1000.0
        except Exception as e:
            st.error(str(e))

    if run_compare:
        t0 = time.perf_counter()
        try:
            compare: dict[str, dict[str, Any]] = {}
            for m in MODE_ORDER:
                payload = {
                    "question": q,
                    "mode": m,
                    "repo_id": repo_id.strip(),
                    "commit_hash": commit_hash.strip(),
                    "use_llm": (m != "cpu_first"),
                }
                compare[m] = _post_query(payload, api_base)
            st.session_state["compare"] = compare
            st.session_state["latency_ms"] = (time.perf_counter() - t0) * 1000.0
        except Exception as e:
            st.error(str(e))

    mcol1, mcol2 = st.columns(2)
    with mcol1:
        st.metric("Client latency", f"{st.session_state.get('latency_ms', 0):.1f} ms")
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
        st.caption(
            f"Request scope -> api={api_base.rstrip('/')} | repo_id={repo_id.strip()} | commit_hash={commit_hash.strip()}"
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
        st.subheader("Agent search / retrieval (raw_graph)")
        st.json(last.get("raw_graph"))
        st.subheader("Evidence")
        st.json(last.get("evidence", []))
        st.subheader("Evidence files")
        st.json(last.get("evidence_files", []))

    compare = st.session_state.get("compare")
    if compare:
        st.subheader("4-mode side-by-side comparison")
        st.caption(
            f"Request scope -> api={api_base.rstrip('/')} | repo_id={repo_id.strip()} | commit_hash={commit_hash.strip()}"
        )
        row1 = st.columns(2)
        with row1[0]:
            _render_mode_card("cpu_first", compare.get("cpu_first", {}))
        with row1[1]:
            _render_mode_card("gpu_first", compare.get("gpu_first", {}))
        row2 = st.columns(2)
        with row2[0]:
            _render_mode_card("vector_rag", compare.get("vector_rag", {}))
        with row2[1]:
            _render_mode_card("hybrid", compare.get("hybrid", {}))


if __name__ == "__main__":
    main()
