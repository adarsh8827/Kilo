"""Local smoke: demo monitoring + cpu_first vs gpu_first (requires Postgres + optional Ollama)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config import get_settings  # noqa: E402
from main import run_query  # noqa: E402
from state import DEFAULT_REPO_ID  # noqa: E402


def main() -> int:
    s = get_settings()
    print("Settings:")
    print(
        f"  DEMO_MONITORING_ENABLED={s.demo_monitoring_enabled}  "
        f"DEMO_GPU_IDS={s.demo_gpu_ids!r} -> {s.demo_gpu_indices()}"
    )
    print(f"  LLM_PROVIDER={s.llm_provider}  OLLAMA_MODEL={s.ollama_model}")
    print(f"  OLLAMA_BASE_URL={s.ollama_base_url}")

    try:
        from db.connection import get_conn

        c = get_conn()
        c.close()
        print("\nPostgreSQL: OK (TCP connection)")
    except Exception as e:  # noqa: BLE001
        print(f"\nPostgreSQL: FAILED ({e})")
        print("Start Postgres and ensure POSTGRES_DSN in .env matches.")
        return 1

    try:
        from db.schema import init_schema

        init_schema()
        print("Schema: init_schema() OK (tables ready; pgvector or float8[] embeddings)")
    except Exception as e:  # noqa: BLE001
        print(f"\nSchema: init_schema() FAILED - {e}")
        print(
            "Fix pgvector in Postgres (matching server + extension version), then:\n"
            "  python -c \"from db.schema import init_schema; init_schema()\"\n"
            "  python -m main ingest --project-root . --repo-id default --commit-hash HEAD"
        )
        return 1

    def dump_demo(label: str, out: dict) -> None:
        m = out.get("metrics") or {}
        dp = m.get("demo_perf") or {}
        print(f"\n--- {label} ---")
        print(f"  route_taken={out.get('route_taken')}  kg_hits={out.get('kg_hits')}")
        print(f"  latency_e2e_ms={m.get('latency_e2e_ms'):.1f}" if m.get("latency_e2e_ms") else "  latency_e2e_ms=?")
        print(f"  latency_kg_ms={m.get('latency_kg_ms'):.1f}  latency_llm_ms={m.get('latency_llm_ms'):.1f}")
        if not dp:
            print("  demo_perf: (missing — is DEMO_MONITORING_ENABLED=true?)")
            return
        print(
            f"  GPU util %  before={dp.get('gpu_util_pct_before')}  "
            f"during={dp.get('gpu_util_pct_during')}  after={dp.get('gpu_util_pct_after')}"
        )
        print(
            f"  API CPU %   start={dp.get('api_process_cpu_pct_start')}  end={dp.get('api_process_cpu_pct_end')}"
        )
        print(f"  model_name={dp.get('model_name')}  gpu_name={dp.get('gpu_name')}")

    print("\nQuery 1: cpu_first (KG-focused, typically kg_only if graph has hits)...")
    try:
        out1 = run_query(
            "where is router_node defined",
            DEFAULT_REPO_ID,
            "HEAD",
            mode="cpu_first",
            use_llm=False,
        )
    except Exception as e:  # noqa: BLE001
        print(f"  Query failed: {e}")
        print(f"  Ingest data: python -m main ingest --project-root . --repo-id {DEFAULT_REPO_ID}")
        return 3

    dump_demo("cpu_first", out1)

    print("\nQuery 1b: auto (structural → cpu_first internally; demo_perf.mode should be 'auto')...")
    try:
        out_auto = run_query(
            "where is router_node defined",
            DEFAULT_REPO_ID,
            "HEAD",
            mode="auto",
            use_llm=False,
        )
        dump_demo("auto", out_auto)
        dp = (out_auto.get("metrics") or {}).get("demo_perf") or {}
        if dp.get("mode") != "auto":
            print(f"  note: demo_perf.mode={dp.get('mode')!r} (expected 'auto' when monitoring folds request mode)")
    except Exception as e:  # noqa: BLE001
        print(f"  auto query failed: {e}")

    print("\nQuery 2: gpu_first (forces LLM — Ollama on GPU should show activity)...")
    try:
        out2 = run_query(
            "In one short sentence, what is a code knowledge graph?",
            DEFAULT_REPO_ID,
            "HEAD",
            mode="gpu_first",
            use_llm=True,
        )
        dump_demo("gpu_first", out2)
    except Exception as e:  # noqa: BLE001
        print(f"  FAILED: {e}")
        print("  Is Ollama running?  ollama serve  +  ollama pull <model>")
        return 2

    print("\nSample demo_perf JSON (gpu_first):")
    print(json.dumps((out2.get("metrics") or {}).get("demo_perf"), indent=2, default=str)[:2000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
