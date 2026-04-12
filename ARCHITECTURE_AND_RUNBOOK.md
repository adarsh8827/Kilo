# CodeGraph POC: HLD, LLD, and Runbook

This document describes the current implementation of the CodeGraph POC, including:

- High-Level Design (HLD)
- Low-Level Design (LLD)
- Project structure
- Techniques used
- End-to-end ingest/query flows
- Commands to run, test, and benchmark

---

## 1) High-Level Design (HLD)

### 1.1 Objective

Build a code intelligence agent that:

- indexes source repositories into a structural Knowledge Graph (KG),
- supports structural and semantic retrieval,
- optionally grounds LLM answers with KG evidence,
- provides measurable CPU/GPU/latency telemetry and mode comparisons.

### 1.2 Core stack (current)

- **Orchestration**: LangGraph
- **Parsing/Extraction**: Tree-sitter (+ fallback extractor)
- **Storage**: PostgreSQL + pgvector
- **API/UI**: FastAPI + Streamlit
- **Modes**: `auto`, `cpu_first`, `gpu_first`, `vector_rag`, `hybrid`

### 1.3 System context

```mermaid
flowchart LR
  user[User]
  ui[Streamlit UI]
  api[FastAPI Query API]
  graph[LangGraph Pipeline]
  db[(PostgreSQL + pgvector)]
  llm[LLM Provider]

  user --> ui
  ui --> api
  api --> graph
  graph --> db
  graph --> llm
  graph --> api
  api --> ui
```

---

## 2) Runtime modes and intent

- **cpu_first**
  - KG-first, deterministic structural retrieval, no LLM by default.
- **gpu_first**
  - forces KG + LLM path (LLM-heavy behavior).
- **vector_rag**
  - semantic vector retrieval branch + optional LLM synthesis.
- **hybrid**
  - vector retrieval branch + LLM synthesis (graph evidence retained).

### 2.1 All 4 modes with one test each

| Mode | Primary behavior | Suggested test query | Expected outcome |
|---|---|---|---|
| `cpu_first` | Structural KG retrieval first, prefers `kg_only` | `where is router_node defined` | non-zero `kg_hits`, route usually `kg_only`, evidence points to graph/router files |
| `gpu_first` | Forces LLM path after KG retrieval | `explain payment orchestration flow` | route `kg_plus_llm`, LLM answer with any available KG evidence |
| `vector_rag` | Semantic vector retrieval on `kg_nodes.embedding` | `postgres database connection settings` | non-zero `kg_hits` from similarity when embeddings exist; `route_taken` is `kg_only` if `use_llm=false`, else `kg_plus_llm` |
| `hybrid` | Vector seed nodes + bounded edge expansion (`CALLS`/`IMPORTS`/`CONTAINS`/`INHERITS`) merged into `kg_results`; optional LLM | `how does hybrid mode expand from vector seeds` | richer `kg_results` than vector-only; `route_taken` follows `use_llm` like `vector_rag` |

**KG edges (ingest):** `CONTAINS` (file → symbol), `CALLS`, `IMPORTS`, **`INHERITS`** (subclass → base from class bases). Router intents **`inherits`** and **`list_symbols`** map to dedicated SQL in **`kg_retriever`** under structural / `auto`→`cpu_first` resolution.

Quick command pattern for each mode:

```bash
curl -X POST http://127.0.0.1:8004/query \
  -H "Content-Type: application/json" \
  -d "{\"question\":\"<replace_query>\",\"repo_id\":\"local\",\"commit_hash\":\"HEAD\",\"mode\":\"<cpu_first|gpu_first|vector_rag|hybrid>\",\"use_llm\":<true_or_false>}"
```

**`repo_id` / `commit_hash`:** CLI, `POST /query`, and Streamlit defaults use **`repo_id=local`** (`state.DEFAULT_REPO_ID`) and **`HEAD`** unless you override. If those differ from how you ingested, you get **zero KG hits**—align scope on every call or run `python -m tools.verify_kg --repo-id … --commit-hash …`.

---

## 3) Low-Level Design (LLD)

### 3.1 Query orchestration (LangGraph)

Main graph is defined in `graph.py` with nodes:

1. `router_node` (pre-KG: `query_type`, `router_intent`, `router_confidence` only—no final `route_taken`)
2. `kg_retriever_node`
3. `post_kg_router_node` (sets final `route_taken` from mode, `use_llm`, `query_type`, `kg_hits`)
4. conditional:
   - `synthesiser_node` (`kg_only`)
   - `llm_node` then `synthesiser_node` (`kg_plus_llm`)

```mermaid
flowchart TD
  start[Start Query]
  router[router_node]
  kg[kg_retriever_node]
  post[post_kg_router_node]
  llm[llm_node]
  synth[synthesiser_node]
  endNode[End]

  start --> router --> kg --> post
  post -->|kg_only| synth --> endNode
  post -->|kg_plus_llm| llm --> synth --> endNode
```

#### Post-KG routing policy (deterministic)

| Mode | Condition | `route_taken` |
|------|-----------|---------------|
| `cpu_first` | `query_type=structural`, `kg_hits>0` | `kg_only` |
| `cpu_first` | `query_type=structural`, `kg_hits=0`, `use_llm=false` | `kg_only` |
| `cpu_first` | `query_type=structural`, `kg_hits=0`, `use_llm=true` | `kg_plus_llm` |
| `cpu_first` | `query_type=semantic`, `use_llm=false` | `kg_only` |
| `cpu_first` | `query_type=semantic`, `use_llm=true` | `kg_plus_llm` |
| `gpu_first` | (always) | `kg_plus_llm` |
| `vector_rag` | `use_llm=false` | `kg_only` |
| `vector_rag` | `use_llm=true` | `kg_plus_llm` |
| `hybrid` | `use_llm=false` | `kg_only` |
| `hybrid` | `use_llm=true` | `kg_plus_llm` |

Implementation: `nodes/post_kg_router.py` (`decide_route_after_kg`).

### 3.2 Request state contract

Shared state (`state.py`) carries:

- routing: `mode`, `use_llm`, `query_type`, `router_intent`, `route_taken` (after post-KG router), `router_confidence`
- retrieval: `kg_results`, `kg_hits`, `evidence_files`
- telemetry: router/KG/LLM/e2e timing and CPU/GPU hint metrics
- ingest fields: `file_map`, `extracted_nodes`, `extracted_edges`, etc.

### 3.3 Router logic (pre-KG)

`nodes/router.py` classifies the query and sets `query_type` (`structural` | `semantic`), `router_intent` (`callers` | `callees` | `where_defined` | `imports` | `semantic`), and `router_confidence`. It logs `request_id`, mode, and intent. Final `route_taken` is **not** set here; see `post_kg_router_node`.

### 3.4 Retriever logic

`nodes/kg_retriever.py`:

- **`cpu_first`**: structural SQL only (no vector)—callers, callees, `IMPORTS` edges, and definition-style `LIKE` on `fqn`/`name`/`file_path`.
- **`vector_rag`**: pgvector top-k on `kg_nodes.embedding`; raw vector hits also stored in `semantic_results` (with distance); `LIKE` fallback if the vector path returns nothing.
- **`hybrid`**: vector top-k seeds (`HYBRID_SEED_K`), then bounded BFS over `kg_edges` for `rel_type IN ('CALLS','IMPORTS','CONTAINS')` (both directions), capped by `HYBRID_MAX_TOTAL_NODES` / `HYBRID_EDGE_LIMIT`; merged rows may include `source: vector_seed | neighbor`. If the merge is empty, falls back to the same `LIKE` path as `cpu_first`.
- **`gpu_first`**: structural intents use the same SQL branches as `cpu_first`; otherwise vector + `LIKE` similar to `vector_rag`.

Every exit path sets `t_after_kg` (including empty query).

Results are mapped into `kg_results`, `kg_hits`, `evidence_files`, and when applicable `semantic_results`.

### 3.5 Ingest pipeline internals

Ingest sequence in `main.py`:

1. `init_schema()`
2. `ingest_node`
3. `ast_builder_node`
4. `kg_writer_node`

Detailed behavior:

- **ingest_node** (`nodes/ingest.py`)
  - walks repo, filters by configured extensions,
  - reads text, computes checksum map.
- **ast_builder_node** (`nodes/ast_builder.py`)
  - language detection by extension,
  - parse via extractor registry,
  - produce normalized nodes/edges,
  - compute embeddings for nodes (deterministic local embedding).
- **kg_writer_node** (`nodes/kg_writer.py`)
  - incremental logic:
    - purge stale/deleted/changed file scope,
    - upsert nodes,
    - resolve FQNs to IDs,
    - write edges by file,
    - log ingest metadata.

---

## 4) Data model and storage design

Schema (`db/schema.py`):

- **kg_nodes**
  - identity/scoping: `repo_id`, `commit_hash`, `fqn`
  - symbol fields: `type`, `name`, `file_path`, line range, text fields
  - vector field: `embedding VECTOR(EMBED_DIM)` (default 384; set `EMBED_DIM` + migrate DB for 512, etc.)
- **kg_edges**
  - relation edges: `src_id`, `dst_id`, `rel_type`, `line_no`
- **ingest_log**
  - per-file ingest status/checksum/duration for incremental indexing

Indexes:

- repo/commit/fqn/name/file indexes for symbol lookup
- source/destination indexes for edge traversals
- ANN vector indexes (see below): IVFFlat is created by default; optional HNSW index `idx_nodes_embedding_hnsw` is attempted in `init_schema()` when pgvector supports it. **Use one primary ANN index per column in production** (drop IVFFlat if relying on HNSW). Query-time recall/latency for HNSW can be tuned with `SET hnsw.ef_search = <int>` on the session when supported.

---

## 5) Techniques currently used

1. **GraphRAG-style structural retrieval**
   - caller/callee/definition queries over explicit graph edges/nodes.
2. **Vector similarity retrieval (pgvector)**
   - cosine distance ranking using stored node embeddings.
3. **Hybrid response generation**
   - retrieve evidence first, then LLM synthesis.
4. **Incremental ingest**
   - checksum-based changed/deleted file handling.
5. **Mode-aware routing**
   - route policy with confidence + intent + mode.
6. **Observability**
   - latency breakdown, CPU process-time metric, GPU utilization hint.

---

## 6) Project structure (current)

Top-level relevant paths:

- `main.py` - CLI entrypoint (`ingest`, `query`, `chat`)
- `graph.py` - LangGraph pipeline wiring
- `state.py` - agent state contract
- `config.py` - env-based settings
- `db/`
  - `connection.py` - DB connection
  - `schema.py` - schema/pgvector/index setup
  - `queries.py` - persistence and incremental helpers
- `nodes/`
  - `ingest.py`, `ast_builder.py`, `kg_writer.py`
  - `router.py`, `kg_retriever.py`, `llm_node.py`, `synthesiser.py`
  - `embeddings.py` - deterministic local embedding generator
  - `extractors/` - Tree-sitter based language extraction
- `ui/`
  - `api.py` - FastAPI query/metrics endpoints
  - `streamlit_app.py` - interactive UI + 4-mode comparison view
- `evaluation/`
  - `benchmark_runner.py`, `benchmark_queries.yaml`, `metrics.py`

---

## 7) Runbook (commands)

## 7.1 Prerequisites

- Python 3.10+
- PostgreSQL running
- `codegraph` database created
- `vector` extension enabled in that database

Example SQL:

```sql
CREATE DATABASE codegraph;
\c codegraph
CREATE EXTENSION IF NOT EXISTS vector;
```

### 7.2 Install

```bash
pip install -e ".[dev]"
```

### 7.3 Ingest repository

```bash
python main.py ingest --project-root "e:/AnyhtonLLM/CodeGraphh" --repo-id local --commit-hash HEAD
```

Expected output shape:

```text
{'nodes': <count>, 'edges': <count>, 'changed_files': <count>, 'deleted_files': <count>}
```

### 7.4 Start backend API

```bash
uvicorn ui.api:app --host 127.0.0.1 --port 8004
```

Health:

```bash
curl http://127.0.0.1:8004/health
```

### 7.5 Start Streamlit UI

```bash
streamlit run ui/streamlit_app.py --server.port 8502 --server.headless true
```

### 7.6 Query via API

```bash
curl -X POST http://127.0.0.1:8004/query \
  -H "Content-Type: application/json" \
  -d "{\"question\":\"where is router_node defined\",\"repo_id\":\"local\",\"commit_hash\":\"HEAD\",\"mode\":\"cpu_first\",\"use_llm\":false}"
```

**Streaming LLM (`text/event-stream`):** `POST /query/stream` with the same JSON body. Server-Sent Events: `event: meta` (request id), `event: chunk` with `data: {"text":"..."}` per token delta from the provider, then `event: final` with the same fields as `/query` (answer, evidence, metrics, `semantic_results`, `llm_streamed`). Implementation: `nodes/llm_node.py` uses provider-native streaming (Ollama NDJSON, OpenAI-style SSE for `local_oss` / `openai_compatible` default path).

### 7.7 Benchmark

The benchmark is a **mode × query matrix**: `evaluation/benchmark_queries.yaml` lists explicit `query`, `mode`, and `use_llm` per row so routes and latencies are comparable across modes. The runner records `route_taken`, `query_type`, `kg_hits`, `evidence_files`, and timing fields; `evaluation/metrics.py` aggregates overall and **per-mode** (`by_mode`).

```bash
python -m evaluation.benchmark_runner --repo-id local --commit-hash HEAD
python -m evaluation.benchmark_runner --repo-id local --commit-hash HEAD --write-files
```

Interpretation: `cpu_first` with `use_llm=false` should show `kg_only` on structural queries when the KG is scoped correctly; `gpu_first` always uses `kg_plus_llm`. If `kg_hits=0` on structural queries, verify ingest `repo_id`/`commit_hash` match the query scope (`tools/verify_kg.py`).

### 7.7.1 KG verification checklist

With `POSTGRES_DSN` set (see `db/connection.py`):

```bash
python -m tools.verify_kg
python -m tools.verify_kg --repo-id local --commit-hash HEAD
python -m tools.verify_kg --repo-id local --vector-probe-k 5
```

Expect non-zero `kg_nodes`, `kg_edges`, and `embedding IS NOT NULL` counts after ingest.

### 7.7.2 Vector verification checklist

1. Run `python -m tools.verify_kg --vector-probe-k 5` after ingest.
2. Run a `vector_rag` query with `use_llm=false` via API or `python main.py query --mode vector_rag --repo-id local "postgres connection"` and confirm non-zero `kg_hits` when embeddings exist.

### 7.8 Mode-wise smoke tests (one test per mode)

Run these 4 calls to verify each mode path quickly:

```bash
curl -X POST http://127.0.0.1:8004/query -H "Content-Type: application/json" -d "{\"question\":\"where is router_node defined\",\"repo_id\":\"local\",\"commit_hash\":\"HEAD\",\"mode\":\"cpu_first\",\"use_llm\":false}"
curl -X POST http://127.0.0.1:8004/query -H "Content-Type: application/json" -d "{\"question\":\"explain payment orchestration flow\",\"repo_id\":\"local\",\"commit_hash\":\"HEAD\",\"mode\":\"gpu_first\",\"use_llm\":true}"
curl -X POST http://127.0.0.1:8004/query -H "Content-Type: application/json" -d "{\"question\":\"which file handles llm provider selection\",\"repo_id\":\"local\",\"commit_hash\":\"HEAD\",\"mode\":\"vector_rag\",\"use_llm\":true}"
curl -X POST http://127.0.0.1:8004/query -H "Content-Type: application/json" -d "{\"question\":\"how does query routing decide kg_only vs kg_plus_llm\",\"repo_id\":\"local\",\"commit_hash\":\"HEAD\",\"mode\":\"hybrid\",\"use_llm\":true}"
```

---

## 8) How ingest works (step-by-step)

```mermaid
flowchart TD
  root[project_root]
  scan[ingest_node scan files + checksums]
  parse[ast_builder parse + extract symbols/edges]
  embed[build node embeddings]
  write[kg_writer upsert nodes + edges]
  log[ingest_log update]

  root --> scan --> parse --> embed --> write --> log
```

Incremental details:

- unchanged files are skipped by checksum comparison,
- changed files are purged and rewritten,
- deleted files are removed from nodes/edges.

---

## 9) How query retrieval works (step-by-step)

```mermaid
flowchart TD
  q[User query]
  r[router_node]
  k[kg_retriever_node]
  p[post_kg_router_node]
  l[llm_node]
  s[synthesiser_node]
  o[API response]

  q --> r --> k --> p
  p -->|kg_only| s
  p -->|kg_plus_llm| l --> s
  s --> o
```

Retriever branches:

- Structural (`cpu_first`, and structural intents under `gpu_first`): SQL over `kg_nodes` / `kg_edges` (including `IMPORTS`).
- `vector_rag`: pgvector similarity; `semantic_results` holds raw vector hits.
- `hybrid`: vector seeds plus bounded graph expansion, then optional `LIKE` fallback if empty.

---

## 10) Current limitations and notes

- Local embeddings are deterministic lightweight vectors (fast, no extra model dependency).  
  They are good for proving the vector path but can be replaced with transformer embeddings for better semantic quality.
- `gpu_util_hint` depends on provider support (e.g. Ollama `/api/ps` behavior).
- Per-request `cpu_process_time_ms` in metrics uses `time.process_time()` from graph entry (`t_cpu_start` in state) through synthesiser—**not** cumulative process CPU from unrelated work.

---

## 11) Suggested team demo sequence

1. Ingest repo (`local/HEAD`)
2. Run structural query in `cpu_first`:
   - show deterministic `kg_only` evidence
3. Run semantic query in `vector_rag`:
   - show similarity-based evidence and LLM synthesis
4. Open Streamlit 4-mode comparison:
   - show latency, route, kg_hits, evidence side-by-side
5. Share benchmark report artifacts:
   - `benchmark_report.json`
   - `benchmark_summary.json`
   - `BENCHMARK_REPORT.md`

---

## 12) Demo performance monitoring (POC)

**Purpose:** Same-server demos comparing `cpu_first` (mostly KG / CPU) vs LLM routes (GPU load on a chosen card). This is **not** production APM—no Prometheus/Grafana.

### How it works

- **`monitoring/`** uses **psutil** for API process + system CPU/memory samples.
- **GPU:** prefers **NVML** (`nvidia-ml-py`, install with `pip install -e ".[demo]"`); falls back to **`nvidia-smi`** CSV parsing if NVML is missing or fails.
- **`graph.py`** wraps each LangGraph node to append **pre/post** snapshots to `state["monitor_trace"]`.
- **`nodes/synthesiser.py`** folds traces into **`metrics.demo_perf`** (disclaimers, GPU before/during/after, CPU/mem start/end, latencies) and clears `monitor_trace` on the way out.
- **FastAPI** (`ui/api.py`): optional body field **`request_id`** (server generates one if omitted); aligns with `run_query(..., request_id=...)`. When **`DEMO_MONITORING_ENABLED=true`**, each successful query is stored in an in-memory ring buffer (max 200).
- **Endpoints:**
  - `GET /metrics/live` — current snapshot + optional `gpus_all` (NVML).
  - `GET /metrics/requests?limit=50` — recent rows for tables.
  - `GET /metrics/requests/{request_id}` — one record (404 if evicted/unknown).
- **Streamlit:** sidebar “Live server monitoring”, “Recent requests” table, expander on last response and per-mode cards when `demo_perf` is present.

### Configuration

| Env / Setting | Meaning |
|---------------|---------|
| `DEMO_MONITORING_ENABLED` | Turn on trace + `demo_perf` + request recording. |
| `DEMO_GPU_ID` | NVIDIA index to highlight (match the card running your demo LLM). |
| `DEMO_MODEL_DISPLAY_NAME` | Optional UI label for model when `kg_plus_llm`. |

Pin the LLM server to that GPU (e.g. `CUDA_VISIBLE_DEVICES=2` for a process) and set `DEMO_GPU_ID` to the **same index in `nvidia-smi`**. Verify with `nvidia-smi` while running a `gpu_first` query.

### Validation scenarios (manual)

1. **`cpu_first`** structural query → `route_taken` `kg_only`, low GPU util on demo card vs idle (card-level).
2. **`gpu_first`** with LLM configured → `kg_plus_llm`, higher `latency_llm_ms`, GPU util/mem movement on `DEMO_GPU_ID`.
3. Several queries → Streamlit recent table and `GET /metrics/requests` update; detail URL returns JSON.

### Known limitations

- **GPU metrics are per-card**, not attributable to a single HTTP request; other jobs on the same GPU are included.
- **This API process** usually has **no GPU memory**; the LLM runs in another process—correlation is by **time + card index**, not PID.
- Samples are **sparse** (pre/post per node); “during” LLM is derived from `pre_llm` / `post_llm` (or KG phase if LLM skipped).
- First **`cpu_percent`** sample can read low until a short interval is used (sampler uses ~50ms once per snapshot).

