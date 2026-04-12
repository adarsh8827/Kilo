# CodeGraph Agent (POC)

A **code intelligence agent** that indexes repositories into a **PostgreSQL knowledge graph** (symbols + edges + optional **pgvector** embeddings), then answers questions through a **LangGraph** pipeline: classify intent → retrieve evidence → decide whether to call an LLM → synthesize an answer with latency metrics.

**Single entrypoint for “the agent”:** `main.run_query()` in `main.py`. The FastAPI app (`ui/api.py`) and CLI both call it so behavior stays consistent.

For day-to-day commands, benchmarks, and API curl examples, see **[Commands and CLI reference](#commands-and-cli-reference)** (copy-paste PowerShell) and the **End-to-end cheat sheet** in [Complete reference](#complete-reference-modes-embeddings-monitoring-and-commands). For ingest internals, indexes, and verification checklists, see **[ARCHITECTURE_AND_RUNBOOK.md](ARCHITECTURE_AND_RUNBOOK.md)**.

---

## Table of contents

1. [High-level design (HLD)](#high-level-design-hld)  
2. [Low-level design (LLD)](#low-level-design-lld)  
3. [Metrics and monitoring reference](#metrics-and-monitoring-reference)  
4. [Project structure](#project-structure)  
5. [Code flow (end-to-end)](#code-flow-end-to-end)  
6. [How the code is organized (for learning)](#how-the-code-is-organized-for-learning)  
7. [Sample queries](#sample-queries)  
8. [Quick start](#quick-start)  
9. [Common questions (FAQ)](#common-questions-faq)  
10. [Complete reference (modes, embeddings, monitoring, commands)](#complete-reference-modes-embeddings-monitoring-and-commands)  
11. [Commands and CLI reference](#commands-and-cli-reference)  
12. [Tests & build](#tests--build)

---

## High-level design (HLD)

### What the system does

| Phase | Role |
|--------|------|
| **Ingest** | Walk files → parse (Tree-sitter) → extract nodes/edges → embed nodes → upsert into `kg_nodes` / `kg_edges`. |
| **Query** | Classify question → run retrieval (SQL graph and/or vectors) → **after** seeing hits, pick `kg_only` vs `kg_plus_llm` → optional LLM → synthesize answer + metrics. |

### Logical components

```text
  CLI or HTTP API
        |
        v
   run_query()  --->  LangGraph (graph.py): router -> retriever -> post-router -> LLM? -> synthesiser
        |
        +--> PostgreSQL (kg_nodes, kg_edges, pgvector)
        +--> Optional LLM (Ollama / OpenAI-compatible)
        +--> Telemetry (latencies, CPU time, evidence counts)
```


### Query pipeline (conceptual)

```mermaid
flowchart LR
  A[User question] --> B[Pre-router: intent + query_type]
  B --> C[KG retriever]
  C --> D[Post-router: route_taken]
  D -->|kg_only| E[Synthesiser]
  D -->|kg_plus_llm| F[LLM]
  F --> E
  E --> G[Answer + metrics]
```

**Why two routers?** The **pre-router** only estimates *what kind* of question it is (`structural` vs `semantic`, `callers`, `imports`, etc.). The **post-KG router** chooses the *final* route using **mode**, **`use_llm`**, **`query_type`**, and **`kg_hits`**, so `cpu_first` can stay **KG-only** when the graph already has evidence.

### Runtime modes (product knobs)

| Mode | Retrieval bias | Typical use |
|------|----------------|-------------|
| `auto` | Picks **`cpu_first`**-style SQL for structural intents; **`vector_rag`** (if pgvector) for semantic; **`post_kg_router`** chooses **`kg_only`** vs **`kg_plus_llm`** from hits + explain/`use_llm` | Default “let the graph decide” (same **`metrics`** / **`demo_perf.mode`** as other modes when monitoring is on) |
| `cpu_first` | Structural SQL on the graph; **no** vector in this mode | Fast, deterministic symbol/call questions |
| `gpu_first` | KG first, then **always** LLM | Narration / explanation with evidence |
| `vector_rag` | pgvector similarity + optional LIKE fallback | “Concept” questions |
| `hybrid` | Vector seeds + bounded graph expansion | Richer context than vector-only |

### Multi-project data in one database

All projects share the same tables. Rows are scoped by **`repo_id`** + **`commit_hash`**. Use the **same** pair on ingest and on every query, or you will see empty or wrong results.

**CLI / API default:** `main.py`, `POST /query`, and node fallbacks use **`repo_id=local`** (`state.DEFAULT_REPO_ID`) when you omit it—aligned with Streamlit’s `CODEGRAPH_REPO_ID`. If you ingest with a different id, pass that same **`repo_id`** (and **`commit_hash`**) on every query, or run `python -m tools.verify_kg --repo-id <yours>` to confirm counts.

---

## Low-level design (LLD)

### LangGraph nodes and state

| Node | File | Responsibility |
|------|------|----------------|
| `router_node` | `nodes/router.py` | `query_type`, `router_intent`, `router_confidence`, `t_after_router` — **no** final `route_taken`. |
| `kg_retriever_node` | `nodes/kg_retriever.py` | SQL + optional vector/hybrid expansion → `kg_results`, `semantic_results`, `kg_hits`, `evidence_files`, `t_after_kg`. |
| `post_kg_router_node` | `nodes/post_kg_router.py` | Deterministic **`route_taken`**: `kg_only` or `kg_plus_llm`. |
| `llm_node` | `nodes/llm_node.py` | Optional streaming; builds prompt from question + top KG rows. |
| `synthesiser_node` | `nodes/synthesiser.py` | Final text + `metrics` (e2e / router / kg / llm / synth / `cpu_process_time_ms`). |

**State contract:** `state.py` (`AgentState` TypedDict) — ids, query, mode, retrieval results, timings, optional `stream_llm` / `llm_stream_sink` for streaming.

**Wiring:** `graph.py` — `router → kg_retriever → post_kg_router → (llm | synthesiser) → synthesiser`.

### Ingest path

| Step | File | Notes |
|------|------|--------|
| Scan + checksums | `nodes/ingest.py` | Incremental skip/rewrite |
| Parse + extract | `nodes/ast_builder.py`, `nodes/extractors/*` | Per-language Tree-sitter |
| Persist | `nodes/kg_writer.py`, `db/queries.py` | Upsert nodes, resolve edges, `ingest_log` |

### Storage (PostgreSQL + pgvector)

| Table | Purpose |
|-------|---------|
| `kg_nodes` | Symbols/files: `fqn`, `file_path`, lines, `embedding` (`VECTOR(EMBED_DIM)`, default 384), scoped by `repo_id`, `commit_hash` |
| `kg_edges` | `CALLS`, `IMPORTS`, `CONTAINS`, … — `src_id` / `dst_id` |
| `ingest_log` | Per-file checksum / status for incremental ingest |

Schema and ANN indexes: `db/schema.py` (IVFFlat by default; optional HNSW attempt when pgvector supports it).

### API surface

| Endpoint | Purpose |
|----------|---------|
| `GET /health` | Liveness |
| `POST /query` | JSON in → full JSON out (same graph as CLI) |
| `POST /query/stream` | SSE: chunks + final payload (LLM streaming when routed to LLM) |
| `GET /metrics` | Simple counters from in-process events |

### Evaluation

- `evaluation/benchmark_queries.yaml` — explicit **mode × query × `use_llm`** matrix.  
- `evaluation/benchmark_runner.py` — runs `run_query` per row; can write `benchmark_report.json`.  
- `evaluation/metrics.py` — aggregate latency + **per-mode** stats.

### Operator tools

- `python -m tools.verify_kg` — counts and optional vector probe (`POSTGRES_DSN`).

---

## Metrics and monitoring reference

Every successful query returns a **`metrics`** object on the agent state (see `nodes/synthesiser.py`). When **`DEMO_MONITORING_ENABLED=true`**, **`metrics.demo_perf`** is also filled by folding **`monitor_trace`** (`monitoring/fold.py`). The same data appears in **Streamlit**, the **HTTP** metrics endpoints, and the **CLI** (see below).

### Timestamps used for latency (wall-clock stages)

`main.run_query()` sets **`t_start`** and **`t_cpu_start`** before the graph runs (`main.py`). Nodes stamp **`t_after_*`** with `time.perf_counter()`:

| State field | Set in | Meaning |
|-------------|--------|---------|
| `t_start` | `run_query` | Wall-clock start of the request (perf counter). |
| `t_after_router` | `router_node` | After pre-router classification. |
| `t_after_kg` | `kg_retriever_node` | After graph/vector retrieval. |
| `t_after_llm` | `llm_node` (or skipped) | After LLM completes, or same as KG end if LLM not run. |

The **synthesiser** computes stage durations in milliseconds (`nodes/synthesiser.py`):

| Metric | Formula | What it measures |
|--------|---------|------------------|
| **`latency_e2e_ms`** | `(t_end - t_start) × 1000` | Total wall time for the whole graph through synthesiser. |
| **`latency_router_ms`** | `(t_after_router - t_start) × 1000` | Pre-router only. |
| **`latency_kg_ms`** | `(t_after_kg - t_after_router) × 1000` | KG retriever (SQL / vector / hybrid work). |
| **`latency_llm_ms`** | `(t_after_llm - t_after_kg) × 1000` if `t_after_llm ≥ t_after_kg`, else `0` | Time inside the LLM node (often dominated by waiting on the LLM server). |
| **`latency_synth_ms`** | `(t_end - max(t_after_kg, t_after_llm)) × 1000` | Final answer assembly in synthesiser. |

**Example (illustrative numbers):** Suppose `t_start = 0`, `t_after_router = 10 ms`, `t_after_kg = 250 ms`, `t_after_llm = 14,250 ms`, `t_end = 14,300 ms` (GPU-heavy LLM):

- `latency_router_ms ≈ 10`
- `latency_kg_ms ≈ 240`
- `latency_llm_ms ≈ 14,000`
- `latency_synth_ms ≈ 50`
- `latency_e2e_ms ≈ 14,300`

If the route is **`kg_only`**, `t_after_llm` stays aligned with `t_after_kg`, so **`latency_llm_ms = 0`** and **`latency_synth_ms`** is essentially “KG through end of synthesiser.”

### CPU time vs CPU percent

| Metric | Source | How it is calculated | How to read it |
|--------|--------|----------------------|----------------|
| **`cpu_process_time_ms`** | `time.process_time()` | `(process_time at synthesiser end - t_cpu_start) × 1000`, where **`t_cpu_start`** is set in `run_query` with `time.process_time()`. | **CPU seconds actually charged to this Python process** for the request (user + system on Windows/Linux). Reliable for “how much work the API worker did,” independent of wall-clock wait. |
| **`api_process_cpu_pct_start` / `_end` / `_peak`** (inside **`demo_perf`**) | **psutil** `Process.cpu_percent(interval=None)` on snapshots in **`monitor_trace`** | **Start:** sample taken **pre** `router_node`. **End:** sample **post** `synthesiser_node`. **Peak:** max of `api_process_cpu_pct` over **all** trace rows (including **`poll_*`** rows). Each value is “% of one CPU used **since the previous** `cpu_percent` call on this process,” non-blocking. | Often **0** on I/O-heavy requests: the worker waits on Postgres or the LLM HTTP client, so between snapshots it accrues little CPU time. **Do not** equate 0% with “no cost”; use **`cpu_process_time_ms`** for process CPU. |

Process sampling is implemented in `monitoring/process_metrics.py` (includes **`api_process_mem_mb`**, **`system_cpu_pct`**, etc., on each snapshot).

### Other fields on `metrics`

| Field | Meaning |
|-------|---------|
| **`evidence_files_count`** | Number of distinct `file_path` values in evidence (float in JSON for historical reasons). |
| **`gpu_util_hint`** | Lightweight hint from earlier pipeline steps (not a full NVML window); prefer **`demo_perf`** GPU fields when monitoring is on. |

### `demo_perf`: folded demo monitoring

When **`DEMO_MONITORING_ENABLED=true`**, `graph.py` wraps nodes with **`_with_demo_monitor`**: before and after each node it calls **`take_snapshot()`** (`monitoring/sampler.py`), which merges **`sample_process_metrics()`** with per-GPU samples for every index in **`DEMO_GPU_IDS`**. Optional **`RequestPollSampler`** (`monitoring/request_poll_sampler.py`) appends extra **`poll_<n>`** phases during long requests; **`fold_trace_to_demo_perf`** folds the trace after the run (and again after polls are merged in `main.run_query`).

**Disclaimers (strings in `demo_perf`):** GPU utilization is **card-level** (NVML or `nvidia-smi`); other jobs on the same GPU can inflate readings. API CPU/memory refer to **this Python worker** only (`api_process_pid`).

**GPU utilization / memory (fold logic, `monitoring/fold.py`):**

| Field | Meaning / calculation |
|-------|-------------------------|
| **`gpu_util_pct_before`** | GPU util % from the snapshot **pre** `router_node` (max across monitored cards in that sample). |
| **`gpu_util_pct_during`** | Max of: util at **pre**/**post** `llm_node` if present, else util **post** `kg_retriever_node`; then max with any **`poll_*`** samples. Captures load while the LLM (or heavy KG) window is open. |
| **`gpu_util_pct_after`** | Util **post** `synthesiser_node`. |
| **`gpu_mem_used_mb_*`** | Same pattern for reported GPU memory (MB), **max** across monitored GPUs per snapshot where applicable. |

**API memory from snapshots:**

| Field | Meaning |
|-------|---------|
| **`api_process_mem_mb_start` / `_end`** | Process RSS (MB) at start / end snapshots. |

**Context copied into `demo_perf` for the UI / logs:**

`mode`, `route_taken`, `model_name` (when LLM route), `kg_hits`, `evidence_files_count`, `query_preview`, `demo_gpu_id` / `demo_gpu_ids`, `gpu_name`, `gpu_status`, plus the same **`latency_*_ms`** keys as in **`metrics`** for convenience.

### Streamlit and API history columns

Rough mapping (see `ui/streamlit_app.py`, `monitoring/request_record.py`):

| UI / record label | Typical source |
|-------------------|----------------|
| **E2E / KG / LLM ms** | `latency_e2e_ms`, `latency_kg_ms`, `latency_llm_ms` |
| **API CPU time ms** | `cpu_process_time_ms` |
| **API CPU peak % / end %** | `demo_perf.api_process_cpu_pct_peak` / `api_process_cpu_pct_end` |
| **GPU during %** | `demo_perf.gpu_util_pct_during` |
| **cpu_time_ms** (recent table) | Same as **`cpu_process_time_ms`** |
| **latency_ms** (recent table) | **`latency_e2e_ms`** |

**Client “Last run client latency”** in Streamlit is measured in the browser (`perf_counter` around the HTTP call); it includes network and JSON handling, so it can differ from **`latency_e2e_ms`**.

### CLI (`main.py query` / `chat`)

Human-readable output is built by **`_format_agent_response()`** in **`main.py`**.

| Invocation | What you see for metrics |
|------------|--------------------------|
| **`python main.py query "…"`** (no flags) | **Answer text only** — no metrics (stable for scripts that capture stdout). |
| **`python main.py query … -v`** / **`--verbose`** | **--- Metrics ---**: `latency_*_ms`, **`cpu_process_time_ms`**, **`evidence_files_count`**, **`gpu_util_hint`**. If **`demo_perf`** is present ( **`DEMO_MONITORING_ENABLED=true`** in `.env` ), an extra **--- demo_perf ---** block lists GPU util **before / during / after**, GPU mem MB snapshots, API CPU % **start / peak / end** (psutil), API RSS MB, **`api_process_pid`**, **`demo_gpu_ids`**, **`gpu_name`**, **`model_name`**, plus other non-duplicate `demo_perf` keys. |
| **`python main.py chat`** (default, not `--answer-only`) | With **`rich`**: status line, metrics table, **`/compare`**, **`/bench`**, history (**`/history`**, **`/replay id`**). Otherwise same formatted panels as **`query -v`**. Typo-tolerant builtins and **`/mode`** (see [CLI: **chat**](#cli-chat-interactive)). Use **`--plain`** to skip Rich. |
| **`--json`** (`query` or `chat`) | Pretty-printed JSON including **`metrics`** and nested **`metrics.demo_perf`** when monitoring is on. |

Set **`DEMO_GPU_IDS`** (comma-separated) so GPU rows in `demo_perf` match the cards you care about (same as Streamlit / API). For field meanings, see the tables above under **`demo_perf`** and **CPU time vs CPU percent**.

**HTTP helpers (FastAPI, `ui/api.py`):**

| Endpoint | Purpose |
|----------|---------|
| **`GET /metrics`** | Lightweight in-process counters. |
| **`GET /metrics/live`** | One **`take_snapshot()`** for the API process + configured GPUs (sidebar “live” panel). |
| **`GET /metrics/requests`** | Recent query records (flattened fields + embedded **`demo_perf`**). |
| **`GET /metrics/requests/{request_id}`** | Single record by id. |

### Benchmark aggregates (`evaluation/metrics.py`)

The benchmark runner stores per-row **`latency_*`** and **`kg_hits`**. **`aggregate_runs`** computes, among others:

- **`p50_e2e_ms`**, **`p90_e2e_ms`** — percentiles over **`latency_e2e_ms`**
- **`avg_kg_ms`**, **`avg_llm_ms`**, **`avg_kg_hits`**
- **`fraction_kg_only`**, **`kg_plus_llm_count`**, **`kg_only_count`** — routing mix

**`aggregate_by_mode`** groups rows by **`mode`** then runs **`aggregate_runs`** per group.

### Configuration quick reference

| Env / setting | Role |
|---------------|------|
| **`DEMO_MONITORING_ENABLED`** | Enables trace sampling and **`demo_perf`**. |
| **`DEMO_GPU_IDS`** | Comma-separated GPU indices for snapshots and fold (e.g. `0` or `3,4`). |
| **`DEMO_MONITOR_POLL_INTERVAL_SEC`** | If greater than `0`, background polls append **`poll_*`** samples for longer requests. |

For smoke-testing **`demo_perf`** from a shell, see **`tools/demo_perf_smoke.py`**.

---

## Project structure

Top-level layout (ignore `build/` and `.venv` for day-to-day reading; `build/` is packaging output):

```text
CodeGraphh/
├── main.py                 # CLI: ingest | query | chat; run_query()
├── graph.py                # LangGraph compile: nodes + edges; demo monitor wrappers
├── state.py                # AgentState TypedDict + DEFAULT_REPO_ID
├── config.py               # pydantic-settings / .env
├── pyproject.toml
├── .env.example            # Documented env vars (copy to .env)
├── README.md               # This file
├── ARCHITECTURE_AND_RUNBOOK.md   # Deep runbook & checklists
│
├── db/
│   ├── connection.py       # psycopg2 from DSN
│   ├── schema.py           # DDL + vector indexes; init_schema()
│   └── queries.py          # Upsert / incremental helpers for KG
│
├── nodes/
│   ├── ingest.py           # File walk, checksums, incremental set
│   ├── ast_builder.py      # Tree-sitter parse → symbol rows in state
│   ├── kg_writer.py        # Upsert nodes/edges + ingest_log
│   ├── router.py           # Pre-KG: query_type, intent, timings
│   ├── post_kg_router.py   # Post-KG: route_taken (kg_only | kg_plus_llm)
│   ├── kg_retriever.py     # SQL + pgvector + hybrid expansion
│   ├── llm_node.py         # Optional LLM call + streaming hooks
│   ├── synthesiser.py      # final_answer, metrics, demo_perf refold
│   ├── embeddings.py       # EMBED_BACKEND → vectors for ingest / retrieval
│   └── extractors/         # Per-language Tree-sitter extractors
│
├── monitoring/
│   ├── sampler.py          # take_snapshot() (process + GPU)
│   ├── process_metrics.py  # psutil RSS, CPU %, etc.
│   ├── gpu_metrics.py      # NVML / nvidia-smi fallback
│   ├── fold.py             # monitor_trace → demo_perf
│   ├── request_poll_sampler.py
│   ├── request_record.py   # Ring buffer for /metrics/requests
│   └── store.py            # In-memory recent-request store
│
├── evaluation/
│   ├── benchmark_runner.py # Invokes run_query per YAML row
│   ├── benchmark_queries.yaml
│   └── metrics.py          # p50/p90, aggregates by mode
│
├── tools/
│   ├── verify_kg.py
│   ├── demo_perf_smoke.py
│   └── wsl_serve.sh
│
├── ui/
│   ├── api.py              # FastAPI: /query, /metrics/*, health
│   └── streamlit_app.py    # Browser UI + live metrics panels
│
└── tests/
    ├── unit/
    └── integration/
```

| Area | Responsibility |
|------|----------------|
| **`main.py`** | Single **`run_query()`** contract; CLI subcommands; interactive **`chat`** loop with fuzzy command/mode matching (`difflib`); optional **`RequestPollSampler`** after graph invoke when demo monitoring + poll interval are on. |
| **`graph.py`** | **`build_graph()`** → compiled **`StateGraph`**: ordered nodes + **`_route_after_post_kg`**; wraps each node with **`_with_demo_monitor`** when **`DEMO_MONITORING_ENABLED`**. |
| **`db/`** | Connection, schema/migrations-style DDL, SQL helpers used by ingest and **`kg_retriever`**. |
| **`nodes/`** | Ingest pipeline nodes, LangGraph agent nodes, embedding backends. |
| **`monitoring/`** | Snapshots, folding to **`demo_perf`**, request history for HTTP/Streamlit. |
| **`ui/`** | HTTP and Streamlit surfaces; both call **`run_query`** (or equivalent JSON) — no duplicate graph wiring. |
| **`evaluation/`** | Repeatable **`run_query`** runs and reported latency stats. |

---

## Code flow (end-to-end)

### Entry points

| Surface | Where execution starts | Agent / ingest |
|---------|------------------------|------------------|
| **CLI query** | `main.py` → `argparse` **`query`** → **`run_query()`** | LangGraph via **`build_graph().invoke()`** |
| **CLI chat** | `main.py` → **`chat`** loop → **`run_query()`** per line | Same graph |
| **CLI ingest** | `main.py` → **`ingest`** | **Linear** `ingest_node` → `ast_builder_node` → `kg_writer_node` (no LangGraph) |
| **FastAPI** | `uvicorn ui.api:app` → route handlers | **`main.run_query`** for **`POST /query`** and **`/query/stream`** |
| **Streamlit** | `streamlit run ui/streamlit_app.py` | **`httpx`** to FastAPI (`/query`, `/metrics/*`) — same server contract as external clients |
| **Benchmarks** | `python -m evaluation.benchmark_runner` | **`run_query`** per matrix row |

### Query path (LangGraph)

1. Caller builds initial **`AgentState`** (at minimum **`repo_id`**, **`commit_hash`**, **`query`**, **`mode`**, **`use_llm`**, **`t_start`**, **`t_cpu_start`**, optional **`stream_llm`** / **`request_id`**).
2. **`main.run_query()`** calls **`build_graph()`** from **`graph.py`**, then **`app.invoke(state)`**.
3. **`router_node`** (`nodes/router.py`) sets pre-KG fields and **`t_after_router`**.
4. **`kg_retriever_node`** (`nodes/kg_retriever.py`) hits Postgres (and pgvector when mode allows); sets **`kg_results`**, **`semantic_results`**, **`kg_hits`**, **`t_after_kg`**, etc.
5. **`post_kg_router_node`** (`nodes/post_kg_router.py`) sets **`route_taken`**.
6. **Conditional edge** (`graph._route_after_post_kg`): **`kg_plus_llm`** → **`llm_node`** → **`synthesiser_node`**; **`kg_only`** → **`synthesiser_node`** directly.
7. **`synthesiser_node`** (`nodes/synthesiser.py`) produces **`final_answer`** and **`metrics`**; if monitoring ran, **`metrics.demo_perf`** reflects folded trace.
8. **`run_query`** `finally`: merge **`RequestPollSampler`** rows into trace and **`refold_demo_perf`** when applicable; strip **`monitor_trace`** from returned state for a smaller payload.

```mermaid
flowchart TB
  subgraph entry["Entry"]
    CLI[main.py CLI query/chat]
    API[ui/api.py POST /query]
    BM[evaluation/benchmark_runner]
  end
  RQ[main.run_query]
  BG[graph.build_graph]
  INV[compiled_graph.invoke]
  entry --> RQ
  RQ --> BG --> INV
  subgraph graph["LangGraph nodes"]
    RN[router_node]
    KG[kg_retriever_node]
    PK[post_kg_router_node]
    LLM[llm_node]
    SYN[synthesiser_node]
  end
  INV --> RN --> KG --> PK
  PK -->|kg_plus_llm| LLM --> SYN
  PK -->|kg_only| SYN
  SYN --> END([END])
```

**Same compiled graph** is used for CLI, API, and benchmarks; only the initial state and I/O formatting differ.

### Ingest path (no LangGraph)

1. **`main.py`** `ingest` subcommand: **`init_schema()`** from **`db/schema.py`** (ensures tables/indexes).
2. **`ingest_node`** (`nodes/ingest.py`): discover files, incremental skip/delete bookkeeping.
3. **`ast_builder_node`** (`nodes/ast_builder.py` + **`nodes/extractors/`**): parse and attach symbol payloads to state.
4. **`kg_writer_node`** (`nodes/kg_writer.py` + **`db/queries.py`**): upsert **`kg_nodes`** / **`kg_edges`**, refresh **`ingest_log`**; embeddings run inside this pipeline via **`nodes/embeddings.py`** according to **`config`**.

```mermaid
flowchart LR
  M[main.py ingest]
  S[db.schema.init_schema]
  I[nodes.ingest_node]
  A[nodes.ast_builder_node]
  W[nodes.kg_writer_node]
  DB[(PostgreSQL)]
  M --> S --> I --> A --> W --> DB
```

### Where configuration is read

**`config.get_settings()`** (pydantic-settings) loads **`.env`** and environment variables once modules import **`config`**. Nodes and **`graph.py`** read settings for LLM URLs, **`EMBED_BACKEND`**, **`DEMO_MONITORING_ENABLED`**, GPU ids, etc.

---

## How the code is organized (for learning)

1. **Separation of “workflow” vs “business logic”** — `graph.py` only connects nodes; each node file stays testable (e.g. `decide_route_after_kg` in `post_kg_router.py`).  
2. **Graph-first, then LLM** — Evidence is fetched **before** committing to an LLM call; routing after retrieval avoids promising `kg_only` when there are no hits (unless policy says otherwise).  
3. **Modes are explicit** — Retrieval behavior differs by `mode` in `kg_retriever.py` so benchmarks can show real differences (`cpu_first` vs `vector_rag` vs `hybrid`). Use **`auto`** when you want retrieval + **`kg_only`/`kg_plus_llm`** chosen from the question and KG hits without hard-coding `cpu_first` vs vector modes.  
4. **One agent entrypoint** — Avoid duplicating orchestration in `ui/api.py`; call `run_query` so CLI and HTTP stay aligned.  
5. **Typed state** — `AgentState` documents what flows through the graph and helps when extending nodes.

**Suggested reading order (query path):** `state.py` → `graph.py` → `nodes/router.py` → `nodes/kg_retriever.py` → `nodes/post_kg_router.py` → `nodes/llm_node.py` → `nodes/synthesiser.py` → `main.py` → `ui/api.py`.

**Suggested reading order (ingest path):** `main.py` (ingest branch) → `nodes/ingest.py` → `nodes/ast_builder.py` → `nodes/kg_writer.py` → `db/queries.py` + `nodes/embeddings.py`.

---

## Sample queries

Use after ingesting the **same** codebase with matching `repo_id` / `commit_hash` (examples below assume this repo was ingested as `myrepo` + `HEAD`).

### Structural (good with `cpu_first`, `use_llm=false`)

| Question |
|----------|
| Where is `router_node` defined? |
| Who calls `run_query`? |
| Callees of `router_node` |
| What imports `kg_writer`? |
| Where is `post_kg_router_node` defined? |

### Auto mode (`--mode auto`, `use_llm=false` unless you want the LLM path)

Same questions as above work: structural queries use graph SQL internally; open semantic questions use vector retrieval when pgvector is enabled. **`metrics.demo_perf.mode`** is the requested mode (**`auto`**), so Streamlit / **`GET /metrics/requests`** still show the knob you chose.

| Question | Expected behavior (typical) |
|----------|-----------------------------|
| `router_node` | Bare symbol → definition-style SQL → **`kg_only`** with code snippets when `raw_text` exists |
| `where is router_node defined` | Structural → SQL → **`kg_only`** if hits |
| `who calls run_query` | Callers SQL → **`kg_only`** listing caller nodes (+ snippets) |
| `who calls this method run_query` | Resolves symbol **`run_query`** after “this method …” |
| `postgres database connection settings` | Semantic → vector (if enabled) → **`kg_only`** if hits; else may route to LLM if policy sends **`kg_plus_llm`** |
| `explain retry orchestration` | **`router_suggest_llm`** → **`kg_plus_llm`** (needs configured LLM) |

### Semantic / vector (good with `vector_rag` or `hybrid`)

| Question |
|----------|
| Postgres database connection settings |
| LLM provider configuration |
| Embedding vector similarity retrieval |
| How does hybrid mode expand from vector seeds? |

### Explanation (good with `gpu_first` or `hybrid` + `use_llm=true`)

| Question |
|----------|
| How does the LangGraph pipeline wire router and retriever? |

### Negative test (expect no KG hits unless symbol exists)

| Question |
|----------|
| Who calls `nonexistent_symbol_xyz123`? |

**CLI examples:**

```bash
python main.py query --repo-id myrepo --commit-hash HEAD --mode cpu_first "who calls run_query"
python main.py query --repo-id myrepo --commit-hash HEAD --mode cpu_first -v "who calls run_query"
python main.py query --repo-id myrepo --commit-hash HEAD --mode auto "router_node"
python main.py query --repo-id myrepo --commit-hash HEAD --mode auto -v "where is router_node defined"
python main.py query --repo-id myrepo --mode vector_rag "postgres database connection settings"
python main.py chat --repo-id myrepo --mode hybrid
```

Use **`-v`** / **`--verbose`** (or default **`chat`** panels) to print **latency**, **`cpu_process_time_ms`**, and **`demo_perf`** GPU/API CPU lines when **`DEMO_MONITORING_ENABLED=true`**.

---

## Quick start

1. Copy `.env.example` → `.env` (set `POSTGRES_DSN`, optional LLM vars).  
2. `pip install -e ".[dev]"`  
3. `python db/schema.py`  
4. Ingest:  
   `python main.py ingest --project-root "e:/path/to/repo" --repo-id myrepo --commit-hash HEAD`  
5. Query / chat / API as above—use the **same `repo_id` / `commit_hash` as step 4**.

**Useful flags:** `--mode`, `--use-llm`, `-v` / **`--verbose`** (metrics + **`demo_perf`** when demo monitoring is on), **`--json`** (full **`metrics`** tree), **`--stream`** (LLM token streaming when the LLM path runs). In **`chat`**: same slash words as above; **`--plain`** disables Rich. Rich adds **`/compare`**, **`/bench`**, **`/metrics`**, history — see [CLI: **chat**](#cli-chat-interactive).

**Servers:**

```bash
python -m uvicorn ui.api:app --host 127.0.0.1 --port 8004
streamlit run ui/streamlit_app.py --server.port 8502 --server.headless true
```

**Benchmarks:** `python -m evaluation.benchmark_runner --repo-id myrepo --commit-hash HEAD`  
**Verify KG:** `python -m tools.verify_kg --repo-id myrepo --commit-hash HEAD`

---

## Common questions (FAQ)

**What are `repo_id` and `commit_hash`?**  
Labels that scope all KG rows in Postgres. Think: *which project* and *which snapshot*. Ingest and query must use the same values.

**Is the “graph” stored in Postgres?**  
Yes — **nodes and edges** live in `kg_nodes` / `kg_edges`. **LangGraph** is only the *orchestration* graph in Python, not stored in the DB.

**If I index multiple projects, does one search hit all of them?**  
No. Each query is filtered by the `repo_id` and `commit_hash` you pass in.

**Why is my structural query returning zero hits?**  
Most often: **`repo_id` / `commit_hash` mismatch** vs ingest (defaults are **`local`** + **`HEAD`**). Also confirm files were ingested and the symbol exists. Run `python -m tools.verify_kg --repo-id YOUR_ID --commit-hash HEAD` for scoped counts.

**When does the LLM run?**  
Only when `post_kg_router` sets `route_taken` to `kg_plus_llm` (depends on **mode**, **`use_llm`**, **structural vs semantic**, and **`kg_hits`**). See `nodes/post_kg_router.py` and the routing table in `ARCHITECTURE_AND_RUNBOOK.md`.

**What is streaming?**  
When the LLM path runs, `llm_node` can stream tokens (CLI `--stream`, chat `/stream on`, or `POST /query/stream`). Non-LLM paths have nothing to stream.

**Where is the “source of truth” for behavior?**  
Code paths in `nodes/*.py` and `graph.py`; narrative + ops detail in `ARCHITECTURE_AND_RUNBOOK.md`.

---

## Complete reference (modes, embeddings, monitoring, and commands)

This section duplicates **no** code; it gathers definitions that are otherwise spread across [HLD](#high-level-design-hld), [LLD](#low-level-design-lld), [Metrics and monitoring](#metrics-and-monitoring-reference), [Sample queries](#sample-queries), and **`.env.example`**.

### HLD in one paragraph

The **ingest** path parses a repo, writes symbols and edges into **PostgreSQL** (`kg_nodes`, `kg_edges`), and optionally stores **`EMBED_DIM`**-wide embeddings per node (default **384**; e.g. **512** in production when the model matches). The **query** path runs **`main.run_query()`** → LangGraph: **classify** → **retrieve** (SQL and/or vectors depending on **mode**) → **post-router** chooses **`kg_only`** or **`kg_plus_llm`** → optional **LLM** → **synthesiser** returns the answer and **`metrics`** (and **`demo_perf`** when demo monitoring is on). Same graph for **CLI**, **FastAPI**, and benchmarks.

### Runtime modes (definitions)

| Mode | Definition (retrieval) | Vector / SQL | LLM tendency |
|------|------------------------|--------------|----------------|
| **`auto`** | Resolves to **`cpu_first`** retrieval for structural / graph intents, else **`vector_rag`** when pgvector is on (else **`cpu_first`** LIKE fallback). **`decide_route_after_kg`** may return **`kg_only`** (evidence + code in synthesiser) or **`kg_plus_llm`** (`use_llm`, explain-style phrasing, or semantic with **0** hits). | Mixed (chosen per intent) | **Policy-driven** (not “always LLM”) |
| **`cpu_first`** | Structural graph SQL only (callers, callees, imports, “where is …”, LIKE on symbols). **No** pgvector query in this mode. | SQL only | **`gpu_first` is not this mode** — LLM only if **`post_kg_router`** returns **`kg_plus_llm`** (e.g. semantic question + `use_llm`, or structural with **0** KG hits + `use_llm`). |
| **`gpu_first`** | Retrieval: **structural** SQL when intent matches (callers / callees / imports); otherwise **vector** (if pgvector enabled) then **LIKE** fallback (`kg_retriever.py` “gpu_first or unknown” branch). | Mixed SQL + optional vector | **Always** **`kg_plus_llm`** after KG (needs a configured LLM provider). Name is a product knob, not “GPU inside Postgres”. |
| **`vector_rag`** | pgvector similarity over `kg_nodes.embedding`, with SQL/LIKE fallback when needed. | Primary: **vector** | **`kg_plus_llm`** if **`--use-llm`**, else **`kg_only`**. |
| **`hybrid`** | Vector **seed** top-K, then bounded **graph expansion** along edges (see constants `HYBRID_*` in `kg_retriever.py`). | **Vector + graph** | Same as **`vector_rag`**: LLM only when **`use_llm`** is on. |

**`use_llm`**: CLI **`--use-llm`**, API field, or Streamlit toggle. It **permits** the LLM path; the **final** decision is **`route_taken`** from **`nodes/post_kg_router.py`** (`decide_route_after_kg`).

### Routes (definitions)

| `route_taken` | Meaning |
|---------------|---------|
| **`kg_only`** | Format KG (and/or vector rows) into an answer in the **synthesiser** without calling the LLM node. |
| **`kg_plus_llm`** | **`llm_node`** runs (HTTP to Ollama / OpenAI-compatible / `local_oss`), then synthesiser uses **`llm_response`**. |

Full truth table: **`ARCHITECTURE_AND_RUNBOOK.md`** (routing) + code **`decide_route_after_kg`**.

### Embeddings (ingest + vector modes)

Vector width is **`EMBED_DIM`** (default **384**), matching **`VECTOR(EMBED_DIM)`** in **`db/schema.py`**. Production at **`nodes/embeddings.py`** via **`EMBED_BACKEND`** (alias **`EMBED_PROVIDER`**: `local` → `hash`). Changing **`EMBED_DIM`** requires a DB column that matches (new database / migration + **re-ingest**).

| Backend | What it does | Install / config |
|---------|----------------|------------------|
| **`hash`** (default) | Deterministic pseudo-embedding from token hashing — **no** HTTP, good for structural-only dev. | Default in **`.env.example`**. |
| **`openai`** | `POST` to **`…/v1/embeddings`**. Base URL: **`EMBED_API_BASE_URL`** or **`OPENAI_BASE_URL`**. Key: **`EMBED_API_KEY`** or **`OPENAI_API_KEY`**. | For **`text-embedding-3-*`**, the request **`dimensions`** field follows **`EMBED_DIM`**. **`LLM_FORCE_INSECURE_SSL`** controls TLS **verify**. |
| **`openai_compatible`** | Same JSON/API shape as **`openai`**. Base URL: **`EMBED_API_BASE_URL`**, else **`OPENAI_BASE_URL`**, else **`LOCAL_OSS_BASE_URL`** (for vLLM / LM Studio / second gateway). Key: **`EMBED_API_KEY`**, else **`OPENAI_API_KEY`**, else **`LOCAL_OSS_API_KEY`**. | Same HTTP client as **`openai`**. |
| **`ollama`** | Same **`/v1/embeddings`** JSON as OpenAI, served by **Ollama**’s OpenAI-compatible HTTP API. Base URL: **`EMBED_API_BASE_URL`** or **`OLLAMA_BASE_URL`** (e.g. `http://127.0.0.1:11434`). Key usually empty. | Set **`EMBED_MODEL`** and **`EMBED_DIM`** so the returned vector length matches the DB (use **`EMBED_ALLOW_TRUNCATE=true`** only if the model is longer than **`EMBED_DIM`**). |
| **`sentence_transformers`** | Local **`SentenceTransformer(EMBED_MODEL)`** (default model name in config). | **`pip install -e ".[embed]"`** |

**After changing backend or model, re-run ingest** for the same **`repo_id` / `commit_hash`** so stored vectors match query-time embeddings.

**Example `.env` snippets** (see **`.env.example`** for full list):

```bash
# Dev / CI structural path (no remote embed server)
EMBED_BACKEND=hash

# OpenAI or first-party OpenAI-compatible URL
EMBED_BACKEND=openai
EMBED_DIM=384
EMBED_MODEL=text-embedding-3-small

# Same /v1/embeddings wire format; falls back to LOCAL_OSS_BASE_URL if OPENAI_BASE_URL unset
EMBED_BACKEND=openai_compatible

# Ollama (OpenAI-compatible embeddings on OLLAMA_BASE_URL)
EMBED_BACKEND=ollama
EMBED_MODEL=nomic-embed-text
# EMBED_API_BASE_URL=http://127.0.0.1:11434   # optional override of OLLAMA_BASE_URL
```

### Demo monitoring (environment definitions)

| Variable | Definition |
|----------|------------|
| **`DEMO_MONITORING_ENABLED`** | When **`true`**, wraps LangGraph nodes to append **pre/post** snapshots to **`monitor_trace`**, then folds into **`metrics.demo_perf`**. |
| **`DEMO_GPU_IDS`** | Comma- or semicolon-separated GPU indices sampled on every snapshot (NVML or `nvidia-smi`). **`DEMO_GPU_ID`** = single-index alias. |
| **`DEMO_MONITOR_POLL_INTERVAL_SEC`** | If **> 0**, a background sampler appends **`poll_*`** rows during long requests so GPU spikes are less likely to be missed. **`0`** = node-boundary snapshots only. |
| **`DEMO_MODEL_DISPLAY_NAME`** | Optional string shown in **`demo_perf`** / UI when the LLM route runs. |
| **`LLM_FORCE_INSECURE_SSL`** | When **`true`**, httpx **`verify=False`** for LLM and **openai** embedding clients (dev gateways with bad certs). |

Field-by-field metric definitions: [Metrics and monitoring reference](#metrics-and-monitoring-reference). Optional GPU Python bindings: **`pip install -e ".[demo]"`**.

### Sample questions (by mode)

| Goal | Suggested `mode` | Example question |
|------|------------------|-------------------|
| Let the stack pick SQL vs vector + KG vs LLM | **`auto`** | `router_node` / `who calls run_query` / `postgres database connection settings` |
| Symbol / call graph | `cpu_first` | `Who calls run_query?` |
| Natural-language “concepts” in code | `vector_rag` or `hybrid` | `Postgres database connection settings` |
| Narrated answer with LLM | `gpu_first` (+ configured LLM) | `How does the LangGraph pipeline wire router and retriever?` |

More examples: [Sample queries](#sample-queries).

### Commands cheat sheet

From repo root **`CodeGraphh/`** (Windows **PowerShell**: use **`;`** instead of **`&&`** where needed).

| Task | Command |
|------|---------|
| Install (dev) | `pip install -e ".[dev]"` |
| Optional: GPU demo deps | `pip install -e ".[demo]"` |
| Optional: local transformer embed | `pip install -e ".[embed]"` |
| Create / migrate DB schema | `python db/schema.py` |
| Ingest a project | `python main.py ingest --project-root "e:/path/to/repo" --repo-id myrepo --commit-hash HEAD` |
| Query (answer only) | `python main.py query --repo-id myrepo --commit-hash HEAD --mode cpu_first "who calls run_query"` |
| Query (**auto** + verbose / demo_perf) | `python main.py query --repo-id myrepo --commit-hash HEAD --mode auto -v "where is router_node defined"` (set **`DEMO_MONITORING_ENABLED=true`** for GPU/API rows) |
| Query + metrics / `demo_perf` | add **`-v`**; set **`DEMO_MONITORING_ENABLED=true`** in `.env` for GPU/API CPU block |
| Query JSON | `python main.py query --repo-id myrepo --json "…"` |
| Interactive CLI | `python main.py chat --repo-id myrepo --mode hybrid` (typo-friendly **`help`** / **`/mode`** / mode names; see [CLI: **chat**](#cli-chat-interactive)) |
| Entry point alias | `codegraph-langgraph query --help` |
| Verify KG counts | `python -m tools.verify_kg --repo-id myrepo --commit-hash HEAD` |
| API server | `python -m uvicorn ui.api:app --host 127.0.0.1 --port 8004` (set **`PYTHONPATH`** to repo root if imports fail) |
| Streamlit UI | `streamlit run ui/streamlit_app.py --server.address 127.0.0.1 --server.port 8501` |
| WSL helper script | `wsl bash tools/wsl_serve.sh` (see script header; venv + bind **0.0.0.0**) |
| Demo monitoring smoke | `python -m tools.demo_perf_smoke` (runs **`cpu_first`**, **`auto`**, **`gpu_first`** when DB + optional LLM are up) |
| Unit tests | `$env:PYTHONPATH="e:/path/to/CodeGraphh"; pytest -q tests/unit` (includes **`tests/unit/test_chat_cli.py`** for chat fuzzy matching) |
| Wheel build | `python -m build --wheel` |
| Benchmarks | `python -m evaluation.benchmark_runner --repo-id myrepo --commit-hash HEAD` |

---

## Commands and CLI reference

Use a **fixed project root** and set **`PYTHONPATH`** to that root so `main`, `ui`, `nodes`, and `db` import correctly. On Windows, **`py -3`** is used below; you can use **`python`** if that is your default.

### Environment (every terminal)

```powershell
Set-Location "e:\AnyhtonLLM\CodeGraphh"
$env:PYTHONPATH="e:\AnyhtonLLM\CodeGraphh"
```

Copy **`.env.example`** → **`.env`** and set at least **`POSTGRES_DSN`**, **`EMBED_*`**, and (if you use LLM) **`LLM_PROVIDER`** / Ollama or OpenAI-compatible vars.

### Embeddings live in **ingest** (no separate “embed” daemon)

Embeddings are computed **while ingesting**: `ast_builder` fills vectors via **`nodes/embeddings.py`**. There is **no** `main.py embed` subcommand.

```powershell
# One-time (or after new DB): create tables + pgvector column width from EMBED_DIM
py -3 db/schema.py

# Full index: scan → parse → embed each node → upsert kg_nodes / kg_edges
py -3 main.py ingest --project-root "e:\AnyhtonLLM\CodeGraphh" --repo-id local --commit-hash HEAD
```

Optional: if Postgres is up but database **`codegraph`** does not exist yet:

```powershell
py -3 tools/ensure_codegraph_db.py
```

Confirm rows and non-null embeddings:

```powershell
py -3 -m tools.verify_kg --repo-id local --commit-hash HEAD
```

### CLI: **query** (one-shot)

Always pass the **same** **`--repo-id`** / **`--commit-hash`** you used for **ingest**.

| Flag | Purpose |
|------|---------|
| `--mode` | `auto` \| `cpu_first` \| `gpu_first` \| `vector_rag` \| `hybrid` |
| `--use-llm` | Allow LLM route when policy permits |
| `-v` / `--verbose` | Answer + routing + KG + metrics (+ **`demo_perf`** if **`DEMO_MONITORING_ENABLED=true`**) |
| `--json` | Pretty-printed JSON (`metrics`, `kg_results`, …) |
| `--stream` | Stream LLM tokens to stdout when route is **`kg_plus_llm`** |

```powershell
# Structural (symbol / graph)
py -3 main.py query --repo-id local --commit-hash HEAD --mode cpu_first "where is router_node defined"
py -3 main.py query --repo-id local --commit-hash HEAD --mode cpu_first -v "who calls run_query"

# Auto (structural → graph SQL; semantic → vector if pgvector; metrics.demo_perf.mode stays "auto")
py -3 main.py query --repo-id local --commit-hash HEAD --mode auto -v "router_node"
py -3 main.py query --repo-id local --commit-hash HEAD --mode auto --json "who calls run_query"

# Semantic / vectors (needs indexed embeddings + pgvector as configured)
py -3 main.py query --repo-id local --commit-hash HEAD --mode vector_rag "postgres embedding vector similarity"
py -3 main.py query --repo-id local --commit-hash HEAD --mode hybrid "how does hybrid retrieval work"

# LLM narration (configure LLM in .env; e.g. LLM_PROVIDER=ollama)
py -3 main.py query --repo-id local --commit-hash HEAD --mode gpu_first --use-llm -v "in two sentences what does kg_retriever_node do"

# Machine-readable
py -3 main.py query --repo-id local --commit-hash HEAD --mode cpu_first --json "who calls embedding_vector"
```

Installed console script (same as `main.py`):

```powershell
codegraph-langgraph query --help
```

### CLI: **chat** (interactive)

```powershell
py -3 main.py chat --repo-id local --commit-hash HEAD --mode cpu_first
```

**Rich console (default):** when the **`rich`** package is installed and you do **not** pass **`--plain`**, chat uses a **Rich** loop (`cli_rich.py`): status line (repo, commit, mode, LLM, stream, metrics toggle), **Answer** panel, per-turn **Query metrics** table (route, intent, `kg_hits`, latencies, `cpu_process_time_ms`, **`gpu_util_pct_during`** from **`demo_perf`** when demo monitoring is on, else **n/a**), and **session history** ids. Use **`--plain`** for the legacy **`input()` / print** chat (same **`run_query`** backend).

**Operator commands (Rich chat, also documented in `help`):**

| Command | Behavior |
|---------|----------|
| **`/compare`** *question* / **`/matrix`** *question* | Runs the same question through **`run_query`** for **`cpu_first`**, **`auto`**, **`gpu_first`**, **`vector_rag`**, **`hybrid`** (uses current **`use_llm`** / **`--stream`** for every run). Prints a comparison table and marks the fastest **`latency_e2e_ms`**. |
| **`/bench`** | Runs **`evaluation.benchmark_runner.run_benchmark`** (loads **`evaluation/benchmark_queries.yaml`**) and prints global + **per-mode** aggregates (**`p50_e2e_ms`**, **`p90_e2e_ms`**, **`avg_kg_ms`**, **`avg_llm_ms`**, **`avg_kg_hits`**, **`fraction_kg_only`**, route counts) plus a short **`interpretation`** block. |
| **`/metrics on`** / **`off`** | Toggles the post-query metrics table. |
| **`/history`** | Table of session rows: id, mode, route, e2e ms, kg hits, question. |
| **`/last`** | Prints the most recent history row. |
| **`/replay`** *id* | Re-runs the stored question with **current** mode / LLM / stream settings. |

**Natural language:** type a question **without** a leading **`/`** (anything that is not a built-in word or slash command is sent to **`run_query`**).

**Built-in words** (single token, short lines): **`help`**, **`?`**, **`settings`**, **`menu`**, **`exit`** / **`quit`** / **`bye`**. Common misspellings are mapped (e.g. **`hlp`** → help, **`exsit`** → exit) with a one-line **(read … as …)** hint when the match was fuzzy.

**Slash commands:** **`/mode`**, **`/llm`**, **`/stream`**, **`/help`**, **`/settings`**, **`/menu`**. The first token is fuzzy-matched (e.g. **`/modem`** → **`/mode`**). **`/mode`** accepts **`auto`**, **`cpu_first`**, **`gpu_first`**, **`vector_rag`**, **`hybrid`** with fuzzy correction on the mode name. **`/llm`** and **`/stream`** take **`on`** / **`off`** (with light fuzzy matching). Unknown **`/…`** commands print **Did you mean …?** or a short list of valid slash verbs.

**`menu`** opens a numbered picker: **`1`–`5`** set **`cpu_first`** … **`hybrid`** and **`auto`**; **`6`** toggles LLM for subsequent turns; **`0`** / **`back`** / **`q`** (and close typos like **`bac`**) leave the menu. Type **`help`** in chat for the in-app summary.

**Graph edge `INHERITS`:** ingest emits subclass → base edges for class bases (Tree-sitter + regex fallback). **Re-ingest** after upgrading so inheritance questions (**`which classes inherit X`**) hit **`INHERITS`** SQL in the retriever.

### Backend (FastAPI)

```powershell
Set-Location "e:\AnyhtonLLM\CodeGraphh"
$env:PYTHONPATH="e:\AnyhtonLLM\CodeGraphh"
py -3 -m uvicorn ui.api:app --host 127.0.0.1 --port 8004
```

Health: `http://127.0.0.1:8004/health`  
Query (example body):

```powershell
curl.exe -s -X POST http://127.0.0.1:8004/query -H "Content-Type: application/json" -d "{\"question\":\"where is router_node defined\",\"repo_id\":\"local\",\"commit_hash\":\"HEAD\",\"mode\":\"cpu_first\",\"use_llm\":false}"
curl.exe -s -X POST http://127.0.0.1:8004/query -H "Content-Type: application/json" -d "{\"question\":\"router_node\",\"repo_id\":\"local\",\"commit_hash\":\"HEAD\",\"mode\":\"auto\",\"use_llm\":false}"
```

In **Windows PowerShell**, `curl.exe -d "{...}"` often breaks JSON quoting; use **`Invoke-RestMethod`** instead:

```powershell
Invoke-RestMethod -Uri "http://127.0.0.1:8004/query" -Method Post -ContentType "application/json" `
  -Body '{"question":"router_node","repo_id":"local","commit_hash":"HEAD","mode":"auto","use_llm":false}'
```

Response JSON includes **`metrics`** (latency fields) and, when **`DEMO_MONITORING_ENABLED=true`**, **`metrics.demo_perf`** with **`mode`** set to the requested mode (including **`auto`**).

Other routes: **`GET /metrics`**, **`GET /metrics/live`**, **`GET /metrics/requests`**, **`POST /query/stream`** (see `ui/api.py`).

### Frontend (Streamlit)

Point the UI at the API (defaults match **`.env.example`**):

```powershell
Set-Location "e:\AnyhtonLLM\CodeGraphh"
$env:PYTHONPATH="e:\AnyhtonLLM\CodeGraphh"
$env:CODEGRAPH_UI_API_BASE="http://127.0.0.1:8004"
$env:CODEGRAPH_REPO_ID="local"
$env:CODEGRAPH_COMMIT_HASH="HEAD"
py -3 -m streamlit run ui/streamlit_app.py --server.port 8502 --server.headless true
```

Open **`http://localhost:8502`**. Start **uvicorn** first so the UI can call **`/query`**.

### Benchmarks and tests

```powershell
py -3 -m evaluation.benchmark_runner --repo-id local --commit-hash HEAD
py -3 -m pytest tests/unit tests/test_api_health.py -q
```

Full integration suite (needs DB + optional services):

```powershell
py -3 -m pytest tests/ -q
```

### PowerShell noise in Cursor

If you see **`Add-Content` / “Stream was not readable”** after commands, that is usually the **IDE terminal wrapper**, not your app. Use **Windows Terminal** outside Cursor, or switch the default terminal profile to **Command Prompt**, to get clean logs.

---

## Tests & build

```bash
pytest -q tests/unit tests/integration
```

(Full `pytest -q` may fail on legacy `codegraph.*` tests if that layout is not installed.)

```bash
python -m build --wheel --sdist
```

Artifacts under `dist/`.
