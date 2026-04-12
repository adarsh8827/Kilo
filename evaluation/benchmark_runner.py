from __future__ import annotations

import csv
import json
import time
from pathlib import Path
from typing import Any

import yaml

from evaluation.metrics import aggregate_by_mode, aggregate_runs
from main import run_query

MODE_MATRIX_ORDER = ("cpu_first", "auto", "gpu_first", "vector_rag", "hybrid")


def run_question_mode_matrix(
    question: str,
    repo_id: str,
    commit_hash: str = "HEAD",
    *,
    use_llm: bool = False,
    stream_llm: bool = False,
) -> list[dict[str, Any]]:
    """Same NL question across all runtime modes (for demos / regression tables)."""
    rows: list[dict[str, Any]] = []
    for mode in MODE_MATRIX_ORDER:
        out = run_query(
            question,
            repo_id=repo_id,
            commit_hash=commit_hash,
            mode=mode,
            use_llm=use_llm,
            stream_llm=stream_llm,
        )
        m = out.get("metrics") or {}
        demo = m.get("demo_perf") if isinstance(m.get("demo_perf"), dict) else {}
        rows.append(
            {
                "mode": mode,
                "route_taken": out.get("route_taken"),
                "query_type": out.get("query_type"),
                "router_intent": out.get("router_intent"),
                "kg_hits": out.get("kg_hits", 0),
                "latency_e2e_ms": m.get("latency_e2e_ms"),
                "latency_kg_ms": m.get("latency_kg_ms"),
                "latency_llm_ms": m.get("latency_llm_ms"),
                "latency_synth_ms": m.get("latency_synth_ms"),
                "cpu_process_time_ms": m.get("cpu_process_time_ms"),
                "gpu_util_pct_during": demo.get("gpu_util_pct_during"),
                "gpu_mem_used_mb_during": demo.get("gpu_mem_used_mb_during"),
                "gpu_cards": demo.get("gpu_cards"),
                "performance_interpretation": demo.get("performance_interpretation"),
            }
        )
    return rows


def format_mode_matrix_tsv(rows: list[dict[str, Any]]) -> str:
    header = (
        "mode\troute_taken\tkg_hits\tlatency_e2e_ms\tlatency_kg_ms\tlatency_llm_ms\t"
        "cpu_process_time_ms\tgpu_util_pct_during\tgpu_mem_used_mb_during"
    )
    lines = [header]
    for r in rows:
        lines.append(
            "\t".join(
                [
                    str(r.get("mode", "")),
                    str(r.get("route_taken", "")),
                    str(r.get("kg_hits", "")),
                    str(r.get("latency_e2e_ms", "")),
                    str(r.get("latency_kg_ms", "")),
                    str(r.get("latency_llm_ms", "")),
                    str(r.get("cpu_process_time_ms", "")),
                    str(r.get("gpu_util_pct_during", "")),
                    str(r.get("gpu_mem_used_mb_during", "")),
                ]
            )
        )
    return "\n".join(lines)


def write_mode_matrix_reports(
    rows: list[dict[str, Any]], *, stem: str = "mode_matrix"
) -> dict[str, str]:
    """Write JSON + Markdown tables next to this module (POC artifacts)."""
    base = Path(__file__).resolve().parent / stem
    json_path = base.with_suffix(".json")
    md_path = base.with_suffix(".md")
    json_path.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    md_lines = [
        "# Mode matrix",
        "",
        "| mode | route | kg_hits | e2e ms | kg ms | llm ms | cpu ms | GPU % | GPU mem MB |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        md_lines.append(
            "| {mode} | {route} | {hits} | {e2e} | {kg} | {llm} | {cpu} | {gpu} | {gmem} |".format(
                mode=r.get("mode", ""),
                route=r.get("route_taken", ""),
                hits=r.get("kg_hits", ""),
                e2e=r.get("latency_e2e_ms", ""),
                kg=r.get("latency_kg_ms", ""),
                llm=r.get("latency_llm_ms", ""),
                cpu=r.get("cpu_process_time_ms", ""),
                gpu=r.get("gpu_util_pct_during", ""),
                gmem=r.get("gpu_mem_used_mb_during", ""),
            )
        )
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    csv_path = base.with_suffix(".csv")
    csv_written = ""
    if rows:
        keys = list(rows[0].keys())
        with csv_path.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=keys, extrasaction="ignore")
            w.writeheader()
            for r in rows:
                flat = {k: json.dumps(v) if isinstance(v, (list, dict)) else v for k, v in r.items()}
                w.writerow(flat)
        csv_written = str(csv_path)
    return {"json": str(json_path), "markdown": str(md_path), "csv": csv_written}


def run_same_question_export(
    question: str,
    repo_id: str,
    commit_hash: str = "HEAD",
    *,
    use_llm: bool = False,
    stem: str = "same_question_matrix",
) -> dict[str, Any]:
    """Mode matrix + JSON + Markdown + CSV next to this module (POC one-shot)."""
    rows = run_question_mode_matrix(
        question, repo_id, commit_hash, use_llm=use_llm, stream_llm=False
    )
    paths = write_mode_matrix_reports(rows, stem=stem)
    return {"rows": rows, "paths": paths, "tsv": format_mode_matrix_tsv(rows)}


def run_benchmark(repo_id: str, commit_hash: str = "HEAD") -> dict[str, Any]:
    path = Path(__file__).with_name("benchmark_queries.yaml")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    runs_spec = data.get("runs", [])
    rows: list[dict[str, Any]] = []
    for item in runs_spec:
        q = item["query"]
        mode = str(item.get("mode", "cpu_first"))
        use_llm = bool(item.get("use_llm", False))
        label = str(item.get("label", q[:48]))
        t0 = time.perf_counter()
        out = run_query(q, repo_id=repo_id, commit_hash=commit_hash, mode=mode, use_llm=use_llm)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        m = out.get("metrics") or {}
        demo = m.get("demo_perf") if isinstance(m.get("demo_perf"), dict) else {}
        evidence = out.get("evidence_files") or []
        rows.append(
            {
                "label": label,
                "query": q,
                "mode": mode,
                "use_llm": use_llm,
                "route_taken": out.get("route_taken"),
                "query_type": out.get("query_type"),
                "router_intent": out.get("router_intent"),
                "kg_hits": out.get("kg_hits", 0),
                "evidence_files": evidence,
                "evidence_files_count": len(evidence) if isinstance(evidence, list) else 0,
                "latency_e2e_ms": m.get("latency_e2e_ms", elapsed_ms),
                "latency_kg_ms": m.get("latency_kg_ms", 0.0),
                "latency_llm_ms": m.get("latency_llm_ms", 0.0),
                "cpu_process_time_ms": m.get("cpu_process_time_ms", 0.0),
                "gpu_util_pct_during": demo.get("gpu_util_pct_during"),
                "gpu_mem_used_mb_during": demo.get("gpu_mem_used_mb_during"),
            }
        )
    modes_seen = sorted({str(r.get("mode", "")) for r in rows if r.get("mode")})
    interpretation = {
        "modes_exercised": modes_seen,
        "total_runs": len(rows),
        "routes_kg_only": sum(1 for r in rows if r.get("route_taken") == "kg_only"),
        "routes_kg_plus_llm": sum(1 for r in rows if r.get("route_taken") == "kg_plus_llm"),
    }
    return {
        "runs": rows,
        "summary": aggregate_runs(rows),
        "by_mode": aggregate_by_mode(rows),
        "interpretation": interpretation,
    }


def write_report(repo_id: str, commit_hash: str = "HEAD", out_dir: Path | None = None) -> dict[str, Any]:
    out_dir = out_dir or Path(__file__).resolve().parent.parent
    report = run_benchmark(repo_id, commit_hash)
    (out_dir / "benchmark_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    summary_only = {"summary": report["summary"], "by_mode": report["by_mode"]}
    (out_dir / "benchmark_summary.json").write_text(json.dumps(summary_only, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser(description="Run mode×query benchmark matrix")
    p.add_argument("--repo-id", default="local")
    p.add_argument("--commit-hash", default="HEAD")
    p.add_argument("--write-files", action="store_true", help="Write benchmark_report.json and benchmark_summary.json at repo root")
    p.add_argument(
        "--matrix",
        metavar="QUESTION",
        help="Run the same question across all modes; prints TSV. Use --matrix-export to also write JSON/MD/CSV.",
    )
    p.add_argument(
        "--same-question",
        metavar="QUESTION",
        dest="same_question",
        help="Alias of --matrix; with --export (default on) writes JSON/MD/CSV under evaluation/.",
    )
    p.add_argument(
        "--matrix-export",
        action="store_true",
        help="With --matrix, write mode_matrix.{json,md,csv}",
    )
    p.add_argument("--no-export", action="store_true", help="With --same-question, print TSV only (no files)")
    p.add_argument("--use-llm", action="store_true", help="Pass use_llm=true to run_query for matrix/benchmark rows")
    args = p.parse_args()
    sq = getattr(args, "same_question", None)
    if sq:
        rep = run_same_question_export(
            sq,
            args.repo_id,
            args.commit_hash,
            use_llm=args.use_llm,
            stem="same_question_matrix",
        )
        print(rep["tsv"])
        if not args.no_export:
            print(json.dumps({"written": rep["paths"]}, indent=2))
    elif args.matrix:
        rows = run_question_mode_matrix(
            args.matrix,
            args.repo_id,
            args.commit_hash,
            use_llm=args.use_llm,
            stream_llm=False,
        )
        print(format_mode_matrix_tsv(rows))
        if args.matrix_export:
            paths = write_mode_matrix_reports(rows)
            print(json.dumps({"written": paths}, indent=2))
    elif args.write_files:
        rep = write_report(args.repo_id, args.commit_hash)
        print(json.dumps(rep, indent=2))
    else:
        rep = run_benchmark(args.repo_id, args.commit_hash)
        print(json.dumps(rep, indent=2))
