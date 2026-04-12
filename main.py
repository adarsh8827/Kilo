from __future__ import annotations

import argparse
import json
import sys
import textwrap
import time
import uuid
from collections.abc import Callable
from typing import Any

from config import get_settings
from db.schema import init_schema
from graph import build_graph
from monitoring.request_poll_sampler import RequestPollSampler
from nodes.ast_builder import ast_builder_node
from nodes.ingest import ingest_node
from nodes.kg_writer import kg_writer_node
from nodes.synthesiser import refold_demo_perf
from state import DEFAULT_REPO_ID, AgentState, coalesce_query_repo_scope

_CLI_MODES = ("cpu_first", "gpu_first", "vector_rag", "hybrid")


def _format_agent_response(
    out: dict[str, Any],
    *,
    max_kg: int = 15,
    max_sem: int = 15,
) -> str:
    """Human-readable breakdown: answer, routing, KG rows, vector rows, files, metrics."""
    lines: list[str] = []
    lines.append("--- Answer ---")
    if out.get("llm_streamed"):
        lines.append("(LLM tokens were printed live during generation.)")
    lines.append((out.get("final_answer") or "").strip() or "(empty)")
    lines.append("")
    lines.append("--- Routing ---")
    lines.append(
        f"route_taken: {out.get('route_taken')} |  query_type: {out.get('query_type')} "
        f"|  intent: {out.get('router_intent')}  |  mode: {out.get('mode')}  "
        f"|  use_llm: {out.get('use_llm')}"
    )
    if out.get("request_id"):
        lines.append(f"request_id: {out.get('request_id')}")
    lines.append("")

    kg = out.get("kg_results") or []
    n_kg = int(out.get("kg_hits") if out.get("kg_hits") is not None else len(kg))
    lines.append(f"--- Knowledge graph ({n_kg} hits) ---")
    if not kg:
        lines.append("(no rows)")
    else:
        for i, r in enumerate(kg[:max_kg], 1):
            src = r.get("source")
            src_s = f" [{src}]" if src else ""
            lines.append(
                f"  [{i}] {r.get('type')}: {r.get('fqn')}{src_s}  "
                f"({r.get('file_path')}:{r.get('start_line')})"
            )
        if len(kg) > max_kg:
            lines.append(f"  … {len(kg) - max_kg} more")
    lines.append("")

    sem = out.get("semantic_results") or []
    lines.append(f"--- Vector / semantic ({len(sem)} hits) ---")
    if not sem:
        lines.append("(none — use vector_rag or hybrid for similarity rows, or no embeddings)")
    else:
        for i, r in enumerate(sem[:max_sem], 1):
            d = r.get("distance")
            try:
                ds = f"  dist={float(d):.4f}" if d is not None else ""
            except (TypeError, ValueError):
                ds = ""
            lines.append(
                f"  [{i}] {r.get('type')}: {r.get('fqn')}{ds}  "
                f"({r.get('file_path')}:{r.get('start_line')})"
            )
        if len(sem) > max_sem:
            lines.append(f"  … {len(sem) - max_sem} more")
    lines.append("")

    ev = out.get("evidence_files") or []
    lines.append("--- Evidence files ---")
    if not ev:
        lines.append("(none)")
    else:
        for p in ev[:40]:
            lines.append(f"  - {p}")
        if len(ev) > 40:
            lines.append(f"  … {len(ev) - 40} more")
    lines.append("")

    m = out.get("metrics") or {}
    lines.append("--- Metrics ---")
    if not m:
        lines.append("(none)")
    else:
        keys = (
            "latency_e2e_ms",
            "latency_router_ms",
            "latency_kg_ms",
            "latency_llm_ms",
            "latency_synth_ms",
            "cpu_process_time_ms",
            "evidence_files_count",
            "gpu_util_hint",
        )
        for k in keys:
            if k in m and m[k] is not None:
                lines.append(f"  {k}: {m[k]}")
        demo = m.get("demo_perf")
        if isinstance(demo, dict) and demo:
            lines.append("")
            lines.append(
                "  --- demo_perf (GPU + API CPU % from psutil/NVML; "
                "set DEMO_MONITORING_ENABLED=true) ---"
            )
            demo_order = (
                "api_process_pid",
                "demo_gpu_ids",
                "gpu_name",
                "gpu_status",
                "gpu_util_pct_before",
                "gpu_util_pct_during",
                "gpu_util_pct_after",
                "gpu_mem_used_mb_before",
                "gpu_mem_used_mb_during",
                "gpu_mem_used_mb_after",
                "api_process_cpu_pct_start",
                "api_process_cpu_pct_peak",
                "api_process_cpu_pct_end",
                "api_process_mem_mb_start",
                "api_process_mem_mb_end",
                "model_name",
            )
            skip = {
                "disclaimer",
                "disclaimer_dedicated_gpu",
                "query_preview",
                "mode",
                "route_taken",
                "kg_hits",
                "evidence_files_count",
            }
            printed: set[str] = set()
            for key in demo_order:
                if key in demo and demo[key] is not None:
                    lines.append(f"    {key}: {demo[key]}")
                    printed.add(key)
            for key in sorted(demo.keys()):
                if key in printed or key in skip:
                    continue
                if str(key).startswith("latency_"):
                    continue
                val = demo[key]
                if val is None:
                    continue
                lines.append(f"    {key}: {val}")
    return "\n".join(lines)


def _print_chat_banner(repo_id: str, commit_hash: str, mode: str, use_llm: bool, stream_llm: bool) -> None:
    print()
    print("CodeGraph agent — ask in natural language, or type help")
    print(f"  repo_id={repo_id!r}  commit_hash={commit_hash!r}")
    print(f"  mode={mode}  use_llm={'on' if use_llm else 'off'}  stream_llm={'on' if stream_llm else 'off'}")
    print()


def _print_chat_help() -> None:
    print(
        textwrap.dedent(
            """
            Natural language: type any question, e.g. "where is router_node defined".

            Commands:
              help, ? — this text
              settings          — show repo / mode / LLM
              menu              — pick mode or toggle LLM (numbered)
              exit, quit        — leave

            Slash shortcuts:
              /mode cpu_first | gpu_first | vector_rag | hybrid
              /llm on | /llm off
              /stream on | /stream off  — token streaming when the LLM runs
            """
        ).strip()
    )
    print()


def _interactive_mode_menu(mode: str, use_llm: bool) -> tuple[str, bool]:
    while True:
        print("  --- Mode menu ---")
        print("  1  cpu_first   — structural SQL on the graph (no vector in this mode)")
        print("  2  gpu_first   — KG first, then always LLM")
        print("  3  vector_rag  — semantic similarity on embeddings (+ LIKE fallback)")
        print("  4  hybrid     — vector seeds + graph neighbors merged into results")
        print("  5  toggle LLM  — flip use_llm for next questions")
        print("  0  back")
        print(f"  Current: mode={mode}  LLM={'on' if use_llm else 'off'}")
        c = input("  choice> ").strip().lower()
        if c in ("0", "", "q", "back"):
            return mode, use_llm
        if c == "5":
            use_llm = not use_llm
            print(f"  LLM is now {'on' if use_llm else 'off'}.\n")
            continue
        pick = {"1": "cpu_first", "2": "gpu_first", "3": "vector_rag", "4": "hybrid"}
        if c in pick:
            mode = pick[c]
            print(f"  mode set to {mode}\n")
            return mode, use_llm
        print("  Unknown choice; try 0–5.\n")


def _chat_handle_line(
    line: str,
    mode: str,
    use_llm: bool,
    stream_llm: bool,
    repo_id: str,
    commit_hash: str,
) -> tuple[str, bool, bool, str | None]:
    """Returns (mode, use_llm, stream_llm, None) if no query; last str is query or __exit__."""
    raw = line.strip()
    low = raw.lower()
    if not low:
        return mode, use_llm, stream_llm, None
    if low in {"exit", "quit", "bye"}:
        return mode, use_llm, stream_llm, "__exit__"
    if low in {"help", "?", "/help"}:
        _print_chat_help()
        return mode, use_llm, stream_llm, None
    if low in {"settings", "/settings"}:
        print(f"  repo_id={repo_id!r}  commit_hash={commit_hash!r}")
        print(
            f"  mode={mode}  use_llm={'on' if use_llm else 'off'}  "
            f"stream_llm={'on' if stream_llm else 'off'}\n"
        )
        return mode, use_llm, stream_llm, None
    if low in {"menu", "/menu"}:
        mode, use_llm = _interactive_mode_menu(mode, use_llm)
        return mode, use_llm, stream_llm, None
    if low.startswith("/mode"):
        parts = raw.split(maxsplit=1)
        if len(parts) < 2:
            print("  Usage: /mode cpu_first|gpu_first|vector_rag|hybrid\n")
            return mode, use_llm, stream_llm, None
        m = parts[1].strip()
        if m not in _CLI_MODES:
            print(f"  Unknown mode {m!r}; choose one of {_CLI_MODES}.\n")
            return mode, use_llm, stream_llm, None
        print(f"  mode set to {m}\n")
        return m, use_llm, stream_llm, None
    if low.startswith("/llm"):
        parts = raw.split(maxsplit=1)
        if len(parts) < 2:
            print("  Usage: /llm on|off\n")
            return mode, use_llm, stream_llm, None
        onoff = parts[1].strip().lower()
        if onoff in ("on", "true", "1", "yes"):
            print("  LLM enabled for routes that allow it.\n")
            return mode, True, stream_llm, None
        if onoff in ("off", "false", "0", "no"):
            print("  LLM disabled unless mode forces it (e.g. gpu_first still requests LLM path).\n")
            return mode, False, stream_llm, None
        print("  Use: /llm on or  /llm off\n")
        return mode, use_llm, stream_llm, None
    if low.startswith("/stream"):
        parts = raw.split(maxsplit=1)
        if len(parts) < 2:
            print("  Usage: /stream on|off\n")
            return mode, use_llm, stream_llm, None
        onoff = parts[1].strip().lower()
        if onoff in ("on", "true", "1", "yes"):
            print("  LLM streaming enabled (tokens print when the LLM path runs).\n")
            return mode, use_llm, True, None
        if onoff in ("off", "false", "0", "no"):
            print("  LLM streaming disabled.\n")
            return mode, use_llm, False, None
        print("  Use: /stream on or  /stream off\n")
        return mode, use_llm, stream_llm, None
    return mode, use_llm, stream_llm, raw


def run_query(
    query: str,
    repo_id: str,
    commit_hash: str = "HEAD",
    mode: str = "cpu_first",
    use_llm: bool = False,
    *,
    stream_llm: bool = False,
    llm_stream_sink: Callable[[str], None] | None = None,
    request_id: str | None = None,
) -> AgentState:
    app = build_graph()
    sink = llm_stream_sink
    if stream_llm and sink is None:

        def _sink(chunk: str) -> None:
            sys.stdout.write(chunk)
            sys.stdout.flush()

        sink = _sink
    rid = request_id if request_id else str(uuid.uuid4())
    repo_id, commit_hash = coalesce_query_repo_scope(repo_id, commit_hash)
    state: AgentState = {
        "request_id": rid,
        "repo_id": repo_id,
        "commit_hash": commit_hash,
        "query": query,
        "mode": mode,
        "use_llm": use_llm,
        "t_start": time.perf_counter(),
        "t_cpu_start": time.process_time(),
        "monitor_trace": [],
    }
    if stream_llm and sink is not None:
        state["stream_llm"] = True
        state["llm_stream_sink"] = sink

    settings = get_settings()
    poller: RequestPollSampler | None = None
    poll_iv = float(settings.demo_monitor_poll_interval_sec)
    if settings.demo_monitoring_enabled and poll_iv > 0:
        poller = RequestPollSampler(settings.demo_gpu_indices(), poll_iv)
        poller.start()
    out: AgentState | None = None
    try:
        out = app.invoke(state)
    finally:
        poll_rows = poller.stop_and_collect() if poller is not None else []

    if out is not None and settings.demo_monitoring_enabled and poll_rows:
        base = list(out.get("monitor_trace") or [])
        merged = base + poll_rows
        new_demo = refold_demo_perf(out, merged)
        m = dict(out.get("metrics") or {})
        m["demo_perf"] = new_demo
        out["metrics"] = m

    if out is not None and "monitor_trace" in out:
        out["monitor_trace"] = []

    if out is None:
        raise RuntimeError("run_query: graph invoke returned no state")
    return out


def main() -> int:
    parser = argparse.ArgumentParser(prog="codegraph-langgraph")
    sub = parser.add_subparsers(dest="cmd", required=True)

    ingest_cmd = sub.add_parser("ingest", help="Ingest repository into PostgreSQL KG")
    ingest_cmd.add_argument("--repo-id", default=DEFAULT_REPO_ID)
    ingest_cmd.add_argument("--commit-hash", default="HEAD")
    ingest_cmd.add_argument("--project-root", required=True)

    q = sub.add_parser("query", help="Run one query through LangGraph (same graph as HTTP /query)")
    q.add_argument("--repo-id", default=DEFAULT_REPO_ID)
    q.add_argument("--commit-hash", default="HEAD")
    q.add_argument("--mode", default="cpu_first", help="cpu_first | gpu_first | vector_rag | hybrid")
    q.add_argument("--use-llm", action="store_true", help="Allow KG+LLM path when policy allows")
    q.add_argument(
        "--json",
        dest="json_out",
        action="store_true",
        help="Print JSON subset: answer, route, metrics, kg_hits, evidence_files, semantic_results",
    )
    q.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="Print answer plus routing, KG hits, vector hits, evidence files, metrics",
    )
    q.add_argument(
        "--stream",
        action="store_true",
        help="Stream LLM tokens to stdout when route uses kg_plus_llm (requires configured LLM provider)",
    )
    q.add_argument("question")

    chat = sub.add_parser(
        "chat",
        help="Interactive loop: natural-language questions, menu for mode/LLM, full KG+vector display",
    )
    chat.add_argument("--repo-id", default=DEFAULT_REPO_ID)
    chat.add_argument("--commit-hash", default="HEAD")
    chat.add_argument("--mode", default="cpu_first")
    chat.add_argument("--use-llm", action="store_true")
    chat.add_argument("--json", dest="json_out", action="store_true", help="Print JSON per turn (no formatted panels)")
    chat.add_argument(
        "--answer-only",
        action="store_true",
        help="Print only the final answer each turn (old minimal behavior)",
    )
    chat.add_argument(
        "--stream",
        action="store_true",
        help="Stream LLM tokens to stdout when the LLM path runs (/stream on|off in session)",
    )

    args = parser.parse_args()
    if args.cmd == "ingest":
        init_schema()
        ing_repo, ing_commit = coalesce_query_repo_scope(args.repo_id, args.commit_hash)
        state: AgentState = {
            "repo_id": ing_repo,
            "commit_hash": ing_commit,
            "project_root": args.project_root,
        }
        state.update(ingest_node(state))
        state.update(ast_builder_node(state))
        state.update(kg_writer_node(state))
        print(
            {
                "nodes": state.get("kg_write_count", 0),
                "edges": state.get("kg_edge_count", 0),
                "changed_files": state.get("incremental_changed_files", 0),
                "deleted_files": state.get("incremental_deleted_files", 0),
            }
        )
        return 0

    if args.cmd == "query":
        out = run_query(
            args.question,
            args.repo_id,
            args.commit_hash,
            mode=args.mode,
            use_llm=args.use_llm,
            stream_llm=args.stream,
        )
        if args.json_out:
            payload = {
                "final_answer": out.get("final_answer"),
                "route_taken": out.get("route_taken"),
                "query_type": out.get("query_type"),
                "router_intent": out.get("router_intent"),
                "kg_hits": out.get("kg_hits"),
                "kg_results": out.get("kg_results"),
                "semantic_results": out.get("semantic_results"),
                "evidence_files": out.get("evidence_files"),
                "metrics": out.get("metrics"),
                "request_id": out.get("request_id"),
                "mode": out.get("mode"),
                "use_llm": out.get("use_llm"),
            }
            print(json.dumps(payload, indent=2))
        elif args.verbose:
            print(_format_agent_response(out))
        else:
            print(out.get("final_answer", ""))
        return 0

    mode = args.mode
    use_llm = args.use_llm
    stream_llm = args.stream
    _print_chat_banner(args.repo_id, args.commit_hash, mode, use_llm, stream_llm)
    print("Type help for commands. Empty line shows help.\n")
    while True:
        line = input("you> ")
        mode, use_llm, stream_llm, qtext = _chat_handle_line(
            line, mode, use_llm, stream_llm, args.repo_id, args.commit_hash
        )
        if qtext == "__exit__":
            break
        if qtext is None:
            if not line.strip():
                _print_chat_help()
            continue
        if stream_llm:
            print("\n--- LLM (streaming) ---\n", end="")
        out = run_query(
            qtext,
            args.repo_id,
            args.commit_hash,
            mode=mode,
            use_llm=use_llm,
            stream_llm=stream_llm,
        )
        if stream_llm:
            print("\n--- end stream ---\n")
        if args.json_out:
            print(
                json.dumps(
                    {
                        "final_answer": out.get("final_answer"),
                        "route_taken": out.get("route_taken"),
                        "query_type": out.get("query_type"),
                        "router_intent": out.get("router_intent"),
                        "kg_hits": out.get("kg_hits"),
                        "kg_results": out.get("kg_results"),
                        "semantic_results": out.get("semantic_results"),
                        "evidence_files": out.get("evidence_files"),
                        "metrics": out.get("metrics"),
                    },
                    indent=2,
                )
            )
        elif args.answer_only:
            print(out.get("final_answer", ""))
            print()
        else:
            print(_format_agent_response(out))
            print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
