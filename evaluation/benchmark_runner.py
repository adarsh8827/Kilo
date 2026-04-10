from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import yaml

from evaluation.metrics import aggregate_by_mode, aggregate_runs
from main import run_query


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
            }
        )
    return {
        "runs": rows,
        "summary": aggregate_runs(rows),
        "by_mode": aggregate_by_mode(rows),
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
    args = p.parse_args()
    if args.write_files:
        rep = write_report(args.repo_id, args.commit_hash)
    else:
        rep = run_benchmark(args.repo_id, args.commit_hash)
    print(json.dumps(rep, indent=2))
