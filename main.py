from __future__ import annotations

import argparse
import difflib
import json
import sys
import textwrap
import time
import uuid
from collections.abc import Callable
from typing import Any

from config import get_settings
from monitoring.perf_display import compare_winner_summary, format_cli_compare_table, format_demo_five_block
from db.schema import init_schema
from graph import build_graph
from monitoring.request_poll_sampler import RequestPollSampler
from nodes.ast_builder import ast_builder_node
from nodes.ingest import ingest_node
from nodes.kg_writer import kg_writer_node
from nodes.synthesiser import refold_demo_perf
from state import DEFAULT_REPO_ID, AgentState, coalesce_query_repo_scope

_CLI_MODES = ("auto", "cpu_first", "gpu_first", "vector_rag", "hybrid")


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
    settings = get_settings()
    lines.append(
        format_demo_five_block(
            out,
            demo_monitoring_enabled=bool(settings.demo_monitoring_enabled),
            llm_provider=str(settings.llm_provider or "none"),
        )
    )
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
    lines.append("--- Metrics (raw) ---")
    if not m:
        lines.append("(none)")
    else:
        for k, v in sorted(m.items()):
            if k == "demo_perf":
                lines.append("  demo_perf: <see --- GPU CARDS --- / SUMMARY above>")
                continue
            if v is not None:
                lines.append(f"  {k}: {v}")
    return "\n".join(lines)


def _print_chat_banner(repo_id: str, commit_hash: str, mode: str, use_llm: bool, stream_llm: bool) -> None:
    print()
    print("CodeGraph — ask anything about the repo, or type help")
    print(f"  repo_id={repo_id!r}  commit_hash={commit_hash!r}")
    print(f"  mode={mode}  use_llm={'on' if use_llm else 'off'}  stream_llm={'on' if stream_llm else 'off'}")
    print("  (Small typos on help / exit / mode names are OK.)")
    print()


def _print_chat_help() -> None:
    print(
        textwrap.dedent(
            """
            Ask a question in plain English (no slash), e.g. where is router_node defined

            Words (typos OK for short ones: hlp, exsit, setings):
              help  ?        — this text
              settings       — repo / mode / LLM snapshot
              menu           — numbered mode picker
              exit  quit     — leave

            Slash (fix typos like /moed → /mode):
              /mode auto | cpu_first | gpu_first | vector_rag | hybrid
              /llm on | off
              /stream on | off   — stream LLM tokens when that path runs
              /metrics on | off  — Rich chat only: toggle per-query metrics table
              /compare <q>  /matrix <q>  — same question across all modes (Rich chat)
              Shell:  python main.py compare "your question"  (same 5-mode matrix)
              /bench  — run benchmark_queries.yaml and print aggregates (Rich chat)
              /history  /last  /replay <id>  — session history (Rich chat)
            """
        ).strip()
    )
    print()


_SLASH_VERBS = ("/mode", "/llm", "/stream", "/help", "/settings", "/menu")

_BUILTIN_ALIASES: dict[str, tuple[str, ...]] = {
    "help": ("help", "?", "hlp", "halp", "hel", "helpp", "hepl", "hlep", "hekp", "elp"),
    "exit": ("exit", "quit", "bye", "qut", "exti", "qiut", "ext", "quitt", "qxit"),
    "settings": ("settings", "setings", "settigns", "setting", "sttings"),
    "menu": ("menu", "meny", "menue", "meni"),
}


def _fuzzy_menu_choice(c: str) -> tuple[str | None, str | None]:
    """Map menu input to a canonical digit 0–6, or None. Fuzzy only for obvious 'go back' typos."""
    t = c.strip().lower()
    if not t:
        return "0", None
    if t in ("0", "q", "back"):
        return "0", None
    if t in ("1", "2", "3", "4", "5", "6"):
        return t, None
    hits = difflib.get_close_matches(t, ["back", "quit", "exit", "q", "done", "cancel"], n=1, cutoff=0.66)
    if hits:
        return "0", f"(read {t!r} as leave menu)"
    return None, None


def _fuzzy_builtin_word(raw: str) -> tuple[str | None, str | None]:
    """If `raw` looks like a mistyped built-in word, return (canonical, hint). Else (None, None)."""
    if raw.startswith("/"):
        return None, None
    parts = raw.split()
    if len(parts) != 1 or len(raw) > 22:
        return None, None
    low = raw.strip().lower()
    for canon, variants in _BUILTIN_ALIASES.items():
        if low in variants:
            return canon, None
        cm = difflib.get_close_matches(low, list(variants), n=1, cutoff=0.72)
        if cm:
            return canon, f"(read {raw!r} as {canon!r})"
    return None, None


def _slash_verb_and_rest(raw: str) -> tuple[str | None, str, str | None]:
    """
    Parse a slash line: return (canonical_verb, rest_after_verb, hint_if_typo_corrected).
    rest is text after the first token (may be empty).
    """
    parts = raw.split(maxsplit=1)
    t0 = parts[0]
    t0_low = t0.lower()
    rest = parts[1].strip() if len(parts) > 1 else ""
    if t0_low in _SLASH_VERBS:
        return t0_low, rest, None
    guess = difflib.get_close_matches(t0_low, list(_SLASH_VERBS), n=1, cutoff=0.58)
    if guess:
        return guess[0], rest, f"(read {t0!r} as {guess[0]!r})"
    return None, rest, None


def _resolve_cli_mode(name: str) -> tuple[str | None, str | None]:
    """Exact or fuzzy match against _CLI_MODES; returns (mode, hint) or (None, None)."""
    s = name.strip()
    if not s:
        return None, None
    if s in _CLI_MODES:
        return s, None
    low = s.lower()
    hits = difflib.get_close_matches(low, list(_CLI_MODES), n=1, cutoff=0.62)
    if hits:
        m = hits[0]
        return m, f"(closest mode to {s!r} → {m!r})"
    return None, None


def _fuzzy_on_off(s: str) -> tuple[str | None, str | None]:
    t = s.strip().lower()
    on_set = ("on", "true", "1", "yes")
    off_set = ("off", "false", "0", "no")
    if t in on_set:
        return "on", None
    if t in off_set:
        return "off", None
    cm = difflib.get_close_matches(t, ["on", "off"], n=1, cutoff=0.74)
    if cm:
        return cm[0], f"(read {s.strip()!r} as {cm[0]!r})"
    return None, None


def _interactive_mode_menu(mode: str, use_llm: bool) -> tuple[str, bool]:
    while True:
        print("  --- Mode menu ---")
        print("  1  cpu_first   — graph SQL only (no vector in this mode)")
        print("  2  gpu_first   — KG then always LLM")
        print("  3  vector_rag  — embeddings + LIKE fallback")
        print("  4  hybrid      — vector seeds + graph neighbors")
        print("  5  auto        — pick SQL vs vector + KG vs LLM from the question")
        print("  6  toggle LLM  — flip use_llm for next questions")
        print("  0  back")
        print(f"  Current: mode={mode}  LLM={'on' if use_llm else 'off'}")
        c = input("  choice> ").strip().lower()
        key, hint = _fuzzy_menu_choice(c)
        if hint:
            print(f"  {hint}\n")
        if key is None:
            print("  Pick 0–6, or 0 / back to leave the menu.\n")
            continue
        if key == "0":
            return mode, use_llm
        if key == "6":
            use_llm = not use_llm
            print(f"  LLM is now {'on' if use_llm else 'off'}.\n")
            continue
        pick = {"1": "cpu_first", "2": "gpu_first", "3": "vector_rag", "4": "hybrid", "5": "auto"}
        if key in pick:
            mode = pick[key]
            print(f"  mode set to {mode}\n")
            return mode, use_llm
        print("  Pick 0–6 (typo? try again or 0 to go back).\n")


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

    builtin, bh = _fuzzy_builtin_word(raw)
    if builtin == "exit":
        if bh:
            print(f"  {bh}\n")
        return mode, use_llm, stream_llm, "__exit__"
    if builtin == "help":
        if bh:
            print(f"  {bh}\n")
        _print_chat_help()
        return mode, use_llm, stream_llm, None
    if builtin == "settings":
        if bh:
            print(f"  {bh}\n")
        print(f"  repo_id={repo_id!r}  commit_hash={commit_hash!r}")
        print(
            f"  mode={mode}  use_llm={'on' if use_llm else 'off'}  "
            f"stream_llm={'on' if stream_llm else 'off'}\n"
        )
        return mode, use_llm, stream_llm, None
    if builtin == "menu":
        if bh:
            print(f"  {bh}\n")
        mode, use_llm = _interactive_mode_menu(mode, use_llm)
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

    if raw.startswith("/"):
        verb, rest, sh = _slash_verb_and_rest(raw)
        if sh:
            print(f"  {sh}\n")
        if verb is None:
            t0 = raw.split(maxsplit=1)[0]
            g = difflib.get_close_matches(t0.lower(), list(_SLASH_VERBS), n=1, cutoff=0.4)
            if g:
                print(f"  Did you mean `{g[0]}`? (Example: `{g[0]} auto` for modes.)\n")
            else:
                print(
                    "  Unknown slash command. Try `/mode`, `/llm`, `/stream`, `/help`, "
                    "`/settings`, `/menu`, `/compare`, `/bench`, `/metrics` — or type a "
                    "question without `/`.\n"
                )
            return mode, use_llm, stream_llm, None
        if verb == "/help":
            _print_chat_help()
            return mode, use_llm, stream_llm, None
        if verb == "/settings":
            print(f"  repo_id={repo_id!r}  commit_hash={commit_hash!r}")
            print(
                f"  mode={mode}  use_llm={'on' if use_llm else 'off'}  "
                f"stream_llm={'on' if stream_llm else 'off'}\n"
            )
            return mode, use_llm, stream_llm, None
        if verb == "/menu":
            mode, use_llm = _interactive_mode_menu(mode, use_llm)
            return mode, use_llm, stream_llm, None
        if verb == "/mode":
            if not rest:
                print(f"  Usage: /mode <name> — one of: {', '.join(_CLI_MODES)}\n")
                return mode, use_llm, stream_llm, None
            m_token = rest.split(maxsplit=1)[0]
            resolved, mh = _resolve_cli_mode(m_token)
            if resolved:
                if mh:
                    print(f"  {mh}\n")
                print(f"  mode set to {resolved}\n")
                return resolved, use_llm, stream_llm, None
            alt = difflib.get_close_matches(m_token.lower(), list(_CLI_MODES), n=1, cutoff=0.45)
            if alt:
                print(f"  Unknown mode {m_token!r}. Did you mean `{alt[0]}`?\n")
            else:
                print(f"  Unknown mode {m_token!r}. Choose one of: {', '.join(_CLI_MODES)}.\n")
            return mode, use_llm, stream_llm, None
        if verb == "/llm":
            if not rest:
                print("  Usage: /llm on|off\n")
                return mode, use_llm, stream_llm, None
            onoff, oh = _fuzzy_on_off(rest.split(maxsplit=1)[0])
            if oh:
                print(f"  {oh}\n")
            if onoff == "on":
                print("  LLM enabled for routes that allow it.\n")
                return mode, True, stream_llm, None
            if onoff == "off":
                print(
                    "  LLM disabled where policy respects use_llm "
                    "(gpu_first still uses the LLM path only when KG has hits).\n"
                )
                return mode, False, stream_llm, None
            print("  Use: /llm on or /llm off\n")
            return mode, use_llm, stream_llm, None
        if verb == "/stream":
            if not rest:
                print("  Usage: /stream on|off\n")
                return mode, use_llm, stream_llm, None
            onoff, oh = _fuzzy_on_off(rest.split(maxsplit=1)[0])
            if oh:
                print(f"  {oh}\n")
            if onoff == "on":
                print("  LLM streaming enabled (tokens print when the LLM path runs).\n")
                return mode, use_llm, True, None
            if onoff == "off":
                print("  LLM streaming disabled.\n")
                return mode, use_llm, False, None
            print("  Use: /stream on or /stream off\n")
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
    q.add_argument(
        "--mode",
        default="cpu_first",
        help="auto | cpu_first | gpu_first | vector_rag | hybrid (auto picks graph vs vector + KG vs LLM)",
    )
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
    q.add_argument(
        "--perf",
        action="store_true",
        help="After the answer, print the compact performance summary (CPU/GPU/latencies; respects demo monitoring)",
    )
    q.add_argument(
        "--matrix",
        action="store_true",
        help="Run the same question across cpu_first, auto, gpu_first, vector_rag, hybrid and print a TSV matrix",
    )
    q.add_argument("question")

    cmp = sub.add_parser(
        "compare",
        help="Run the same natural-language question across cpu_first, auto, gpu_first, vector_rag, hybrid (table + winner)",
    )
    cmp.add_argument("--repo-id", default=DEFAULT_REPO_ID)
    cmp.add_argument("--commit-hash", default="HEAD")
    cmp.add_argument("--use-llm", action="store_true", help="Pass use_llm=true for every mode run")
    cmp.add_argument(
        "--stream",
        action="store_true",
        help="Stream LLM tokens for modes that hit kg_plus_llm (requires provider)",
    )
    cmp.add_argument("question")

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
    chat.add_argument(
        "--plain",
        action="store_true",
        help="Disable Rich console (plain input/print chat even if rich is installed)",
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

    if args.cmd == "compare":
        from evaluation.benchmark_runner import run_question_mode_matrix

        rows = run_question_mode_matrix(
            args.question,
            args.repo_id,
            args.commit_hash,
            use_llm=args.use_llm,
            stream_llm=args.stream,
        )
        print(format_cli_compare_table(args.question, rows))
        print()
        print(compare_winner_summary(rows))
        return 0

    if args.cmd == "query":
        if getattr(args, "matrix", False):
            from evaluation.benchmark_runner import format_mode_matrix_tsv, run_question_mode_matrix

            mat = run_question_mode_matrix(
                args.question,
                args.repo_id,
                args.commit_hash,
                use_llm=args.use_llm,
                stream_llm=args.stream,
            )
            print(format_mode_matrix_tsv(mat))
            return 0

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
            if getattr(args, "perf", False):
                s = get_settings()
                print()
                print(
                    format_demo_five_block(
                        out,
                        demo_monitoring_enabled=bool(s.demo_monitoring_enabled),
                        llm_provider=str(s.llm_provider or "none"),
                    )
                )
        return 0

    mode = args.mode
    use_llm = args.use_llm
    stream_llm = args.stream
    if not args.plain:
        try:
            from cli_rich import HAVE_RICH, run_chat_rich_loop
        except ImportError:
            HAVE_RICH = False
        else:
            if HAVE_RICH:
                return run_chat_rich_loop(
                    args,
                    run_query_fn=run_query,
                    chat_handle_line_fn=_chat_handle_line,
                    print_help_fn=_print_chat_help,
                    print_banner_fn=_print_chat_banner,
                )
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
