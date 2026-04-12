"""Rich-powered interactive chat: metrics panel, multi-mode compare, /bench, session history."""
from __future__ import annotations

import time

from config import get_settings
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

try:
    from rich.console import Console
    from rich.panel import Panel
    from rich.table import Table

    HAVE_RICH = True
except Exception:  # noqa: BLE001
    HAVE_RICH = False
    Console = None  # type: ignore[misc, assignment]
    Panel = None  # type: ignore[misc, assignment]
    Table = None  # type: ignore[misc, assignment]

COMPARE_MODES = ("cpu_first", "auto", "gpu_first", "vector_rag", "hybrid")

ChatActionKind = Literal[
    "noop",
    "exit",
    "query",
    "compare",
    "bench",
    "history",
    "last",
    "replay",
    "handled",
    "metrics_toggle",
]


@dataclass
class ChatAction:
    kind: ChatActionKind
    payload: str = ""


@dataclass
class ChatHistory:
    _rows: list[dict[str, Any]] = field(default_factory=list)
    _next: int = 1

    def append(
        self,
        *,
        question: str,
        mode: str,
        route: str | None,
        e2e_ms: float,
        kg_hits: int,
    ) -> int:
        rid = self._next
        self._next += 1
        self._rows.append(
            {
                "id": rid,
                "question": question,
                "mode": mode,
                "route_taken": route,
                "latency_e2e_ms": e2e_ms,
                "kg_hits": kg_hits,
                "ts": time.time(),
            }
        )
        return rid

    def last(self) -> dict[str, Any] | None:
        return self._rows[-1] if self._rows else None

    def by_id(self, i: int) -> dict[str, Any] | None:
        for r in self._rows:
            if int(r["id"]) == int(i):
                return r
        return None

    def all(self) -> list[dict[str, Any]]:
        return list(self._rows)


def metrics_snapshot(out: dict[str, Any]) -> dict[str, Any]:
    from monitoring.perf_display import compare_row_from_out

    row = compare_row_from_out(out, requested_mode=str(out.get("mode") or ""))
    return {
        "mode": out.get("mode"),
        "route_taken": row.get("route_taken"),
        "query_type": out.get("query_type"),
        "kg_hits": row.get("kg_hits"),
        "evidence_files_count": row.get("evidence_files_count"),
        "latency_e2e_ms": row.get("latency_e2e_ms"),
        "latency_kg_ms": row.get("latency_kg_ms"),
        "latency_llm_ms": row.get("latency_llm_ms"),
        "cpu_process_time_ms": row.get("cpu_process_time_ms"),
        "gpu_util_pct_during": row.get("gpu_util_pct_during"),
        "gpu_mem_used_mb_during": row.get("gpu_mem_used_mb_during"),
        "used_llm": row.get("used_llm"),
    }


def format_benchmark_summary_table(by_mode: dict[str, dict[str, float]]) -> str:
    """Plain-text table for tests (no Rich required)."""
    keys = (
        "p50_e2e_ms",
        "p90_e2e_ms",
        "avg_kg_ms",
        "avg_llm_ms",
        "avg_kg_hits",
        "fraction_kg_only",
        "kg_plus_llm_count",
        "kg_only_count",
    )
    header = "mode\t" + "\t".join(keys)
    lines = [header]
    for mode, agg in sorted(by_mode.items()):
        row = [mode] + [str(round(float(agg.get(k, 0.0)), 4)) for k in keys]
        lines.append("\t".join(row))
    return "\n".join(lines)


def parse_chat_slash_command(line: str) -> ChatAction | None:
    """Parse extended slash commands; return None to defer to main._chat_handle_line."""
    raw = line.strip()
    low = raw.lower()
    if not low.startswith("/"):
        return None
    parts = raw.split(maxsplit=1)
    head = parts[0].lower()
    rest = parts[1].strip() if len(parts) > 1 else ""
    if head in ("/compare", "/matrix"):
        if not rest:
            return ChatAction("handled", "/compare needs a question after the command")
        return ChatAction("compare", rest)
    if head == "/bench":
        return ChatAction("bench", "")
    if head == "/history":
        return ChatAction("history", "")
    if head == "/last":
        return ChatAction("last", "")
    if head == "/replay":
        if not rest.isdigit():
            return ChatAction("handled", "/replay requires a numeric id (see /history)")
        return ChatAction("replay", rest)
    if head == "/metrics":
        return ChatAction("metrics_toggle", rest)
    return None


def run_compare_modes(
    question: str,
    *,
    repo_id: str,
    commit_hash: str,
    use_llm: bool,
    stream_llm: bool,
    run_query_fn: Callable[..., Any],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for m in COMPARE_MODES:
        out = run_query_fn(
            question,
            repo_id,
            commit_hash,
            mode=m,
            use_llm=use_llm,
            stream_llm=stream_llm,
        )
        snap = metrics_snapshot(out)
        snap["requested_mode"] = m
        rows.append(snap)
    return rows


def best_e2e_index(rows: list[dict[str, Any]]) -> int | None:
    vals: list[tuple[int, float]] = []
    for i, r in enumerate(rows):
        v = r.get("latency_e2e_ms")
        if v is not None:
            try:
                vals.append((i, float(v)))
            except (TypeError, ValueError):
                continue
    if not vals:
        return None
    return min(vals, key=lambda x: x[1])[0]


def run_chat_rich_loop(
    args: Any,
    *,
    run_query_fn: Callable[..., Any],
    chat_handle_line_fn: Callable[..., Any],
    print_help_fn: Callable[[], None],
    print_banner_fn: Callable[..., None],
) -> int:
    if not HAVE_RICH or Console is None or Panel is None or Table is None:
        raise RuntimeError("Rich is required for run_chat_rich_loop (install rich)")

    from evaluation.benchmark_runner import run_benchmark

    console = Console(highlight=False)
    mode = args.mode
    use_llm = args.use_llm
    stream_llm = args.stream
    show_metrics_panel = True
    history = ChatHistory()

    print_banner_fn(args.repo_id, args.commit_hash, mode, use_llm, stream_llm)
    console.print(
        Panel.fit(
            "[bold]CodeGraph[/] — Rich chat  [dim]/metrics on|off  /compare  /bench  "
            "/history  /replay id[/]",
            border_style="cyan",
        )
    )

    def status_line() -> str:
        return (
            f"[dim]repo[/]={args.repo_id!r} [dim]commit[/]={args.commit_hash!r} "
            f"[dim]mode[/]={mode} [dim]llm[/]={'on' if use_llm else 'off'} "
            f"[dim]stream[/]={'on' if stream_llm else 'off'} "
            f"[dim]metrics_panel[/]={'on' if show_metrics_panel else 'off'}"
        )

    while True:
        console.print(status_line())
        line = console.input("[bold green]you>[/] ").strip()
        ext = parse_chat_slash_command(line)
        if ext is not None:
            if ext.kind == "handled":
                console.print(f"[yellow]{ext.payload}[/]")
                continue
            if ext.kind == "metrics_toggle":
                t = ext.payload.strip().lower()
                if t in ("on", "true", "1", "yes"):
                    show_metrics_panel = True
                    console.print("[dim]metrics panel on[/]")
                elif t in ("off", "false", "0", "no"):
                    show_metrics_panel = False
                    console.print("[dim]metrics panel off[/]")
                else:
                    console.print("[yellow]Usage: /metrics on|off[/]")
                continue
            if ext.kind == "bench":
                with console.status("[bold blue]Running benchmark matrix…"):
                    rep = run_benchmark(args.repo_id, args.commit_hash)
                tbl = Table(title="Benchmark summary (global)")
                tbl.add_column("metric")
                tbl.add_column("value")
                for k, v in sorted((rep.get("summary") or {}).items()):
                    tbl.add_row(k, f"{v:.4f}" if isinstance(v, (float, int)) else str(v))
                console.print(tbl)
                bt = Table(title="By mode")
                cols = (
                    "mode",
                    "p50_e2e_ms",
                    "p90_e2e_ms",
                    "avg_kg_ms",
                    "avg_llm_ms",
                    "avg_kg_hits",
                    "fraction_kg_only",
                    "kg_plus_llm_count",
                    "kg_only_count",
                )
                for c in cols:
                    bt.add_column(c)
                for mname, agg in sorted((rep.get("by_mode") or {}).items()):
                    bt.add_row(
                        mname,
                        f"{agg.get('p50_e2e_ms', 0):.4f}",
                        f"{agg.get('p90_e2e_ms', 0):.4f}",
                        f"{agg.get('avg_kg_ms', 0):.4f}",
                        f"{agg.get('avg_llm_ms', 0):.4f}",
                        f"{agg.get('avg_kg_hits', 0):.4f}",
                        f"{agg.get('fraction_kg_only', 0):.4f}",
                        f"{agg.get('kg_plus_llm_count', 0):.0f}",
                        f"{agg.get('kg_only_count', 0):.0f}",
                    )
                console.print(bt)
                interp = rep.get("interpretation") or {}
                console.print(f"[dim]{interp}[/]")
                continue
            if ext.kind == "compare":
                rows_c = run_compare_modes(
                    ext.payload,
                    repo_id=args.repo_id,
                    commit_hash=args.commit_hash,
                    use_llm=use_llm,
                    stream_llm=stream_llm,
                    run_query_fn=run_query_fn,
                )
                bi = best_e2e_index(rows_c)
                ct = Table(title=f"Compare across modes — {ext.payload[:60]!r}")
                for col in (
                    "mode",
                    "route",
                    "kg_hits",
                    "evidence#",
                    "e2e_ms",
                    "kg_ms",
                    "llm_ms",
                    "cpu_ms",
                    "gpu%",
                    "gpu_mem",
                    "LLM?",
                ):
                    ct.add_column(col)
                for r in rows_c:
                    ct.add_row(
                        str(r.get("requested_mode")),
                        str(r.get("route_taken")),
                        str(r.get("kg_hits")),
                        str(r.get("evidence_files_count") or ""),
                        f"{float(r.get('latency_e2e_ms') or 0):.1f}",
                        f"{float(r.get('latency_kg_ms') or 0):.1f}",
                        f"{float(r.get('latency_llm_ms') or 0):.1f}",
                        f"{float(r.get('cpu_process_time_ms') or 0):.1f}",
                        "n/a" if r.get("gpu_util_pct_during") is None else str(r.get("gpu_util_pct_during")),
                        "n/a"
                        if r.get("gpu_mem_used_mb_during") is None
                        else str(r.get("gpu_mem_used_mb_during")),
                        "Y" if r.get("used_llm") else "N",
                    )
                console.print(ct)
                if bi is not None and rows_c:
                    bm = rows_c[bi].get("requested_mode")
                    be = rows_c[bi].get("latency_e2e_ms")
                    console.print(f"[green]Fastest e2e:[/] mode={bm}  latency_e2e_ms={be}")
                continue
            if ext.kind == "history":
                if not history.all():
                    console.print("[dim](no history yet)[/]")
                else:
                    ht = Table(title="Session history")
                    for col in ("id", "mode", "route", "e2e_ms", "kg_hits", "question"):
                        ht.add_column(col)
                    for r in history.all():
                        ht.add_row(
                            str(r["id"]),
                            str(r.get("mode")),
                            str(r.get("route_taken")),
                            f"{float(r.get('latency_e2e_ms') or 0):.1f}",
                            str(r.get("kg_hits")),
                            str(r.get("question", ""))[:80],
                        )
                    console.print(ht)
                continue
            if ext.kind == "last":
                lr = history.last()
                console.print(lr or "[dim](none)[/]")
                continue
            if ext.kind == "replay":
                rec = history.by_id(int(ext.payload))
                if not rec:
                    console.print("[red]Unknown id[/]")
                    continue
                line = str(rec.get("question", ""))

        mode, use_llm, stream_llm, qtext = chat_handle_line_fn(
            line, mode, use_llm, stream_llm, args.repo_id, args.commit_hash
        )
        if qtext == "__exit__":
            break
        if qtext is None:
            if not line.strip():
                print_help_fn()
            continue
        if isinstance(qtext, str) and qtext.startswith("__handled__"):
            continue

        if stream_llm:
            console.print("\n[bold]--- LLM (streaming) ---[/]\n")
        try:
            out = run_query_fn(
                qtext,
                args.repo_id,
                args.commit_hash,
                mode=mode,
                use_llm=use_llm,
                stream_llm=stream_llm,
            )
        except Exception as e:  # noqa: BLE001
            console.print(f"[red]Query failed:[/] {e}")
            continue
        if stream_llm:
            console.print("\n[bold]--- end stream ---[/]\n")

        if args.json_out:
            console.print_json(
                data={k: out.get(k) for k in ("final_answer", "route_taken", "metrics", "kg_hits")}
            )
        elif getattr(args, "answer_only", False):
            console.print(out.get("final_answer", ""))
        else:
            fa = (out.get("final_answer") or "").strip() or "(empty)"
            console.print(Panel(fa, title="Answer"))
            rt = out.get("route_taken")
            console.print(
                f"[cyan]route[/]={rt}  [cyan]intent[/]={out.get('router_intent')}  "
                f"[cyan]qtype[/]={out.get('query_type')}"
            )
            n_kg = int(out.get("kg_hits") or 0)
            if n_kg == 0:
                console.print("[yellow]Warning:[/] zero KG hits for this question.")
            if show_metrics_panel:
                from monitoring.perf_display import format_demo_five_block

                snap = metrics_snapshot(out)
                mt = Table(title="Query metrics")
                mt.add_column("field")
                mt.add_column("value")
                for k, v in snap.items():
                    mt.add_row(k, "n/a" if v is None else str(v))
                console.print(mt)
                settings = get_settings()
                console.print(
                    Panel(
                        format_demo_five_block(
                            out,
                            demo_monitoring_enabled=bool(settings.demo_monitoring_enabled),
                            llm_provider=str(settings.llm_provider or "none"),
                        ),
                        title="Performance (CPU/GPU)",
                        border_style="dim",
                    )
                )
        rid = history.append(
            question=qtext,
            mode=mode,
            route=str(out.get("route_taken")),
            e2e_ms=float((out.get("metrics") or {}).get("latency_e2e_ms") or 0.0),
            kg_hits=int(out.get("kg_hits") or 0),
        )
        console.print(f"[dim]history id={rid}[/]")
        console.print()
    return 0
