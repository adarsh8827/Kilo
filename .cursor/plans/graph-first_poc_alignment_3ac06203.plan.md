---
name: Graph-first POC alignment
overview: Align LangGraph routing, KG/vector retrieval, hybrid graph expansion, benchmarks, telemetry, and documentation so structural queries use the graph when evidence exists, vector mode is verifiable, modes are measurably different, and docs state only what the code does plus explicit gaps. Preserve a single run_query entrypoint so the same agent can be driven from HTTP and terminal; follow-up extends CLI with mode/JSON flags. Optional follow-up adds pgvector HNSW index for similarity search at scale (alongside or replacing IVFFlat).
todos:
  - id: post-kg-router
    content: Add post_kg_router_node; rewire graph.py; refactor router_node to pre-intent only; deterministic route table
    status: completed
  - id: retriever-hybrid
    content: "Extend kg_retriever: imports SQL path, hybrid vector seed + edge BFS merge, semantic_results, always t_after_kg"
    status: completed
  - id: telemetry
    content: Router/request logging with request_id; synthesiser cpu_process_time via process_time delta
    status: completed
  - id: benchmark-matrix
    content: benchmark_runner mode×query matrix; repo-native YAML; per-mode metrics aggregation
    status: completed
  - id: verify-tool-docs
    content: tools/verify_kg.py + ARCHITECTURE checklists + README benchmark note
    status: completed
  - id: tests
    content: Unit tests post_kg_router + update router tests; optional DB smoke
    status: completed
  - id: cli-terminal-future
    content: "After alignment: extend main.py query/chat with --mode, --use-llm, --json; document single entrypoint run_query for terminal/API parity"
    status: completed
  - id: pgvector-hnsw
    content: "Optional: add HNSW index on kg_nodes.embedding in db/schema.py (or migration); drop or keep IVFFlat per pgvector version; document ef_search/m and when to prefer HNSW vs IVFFlat"
    status: completed
isProject: false
---

# CodeGraph POC: graph-first alignment plan

## Current truth (baseline)

- **Runtime**: [`main.py`](e:\AnyhtonLLM\CodeGraphh\main.py) `run_query` → [`graph.py`](e:\AnyhtonLLM\CodeGraphh\graph.py) → `router_node` → `kg_retriever_node` → optional `llm_node` → `synthesiser_node`. API: [`ui/api.py`](e:\AnyhtonLLM\CodeGraphh\ui\api.py).
- **Ingest → DB**: [`nodes/kg_writer.py`](e:\AnyhtonLLM\CodeGraphh\nodes\kg_writer.py) + [`db/queries.py`](e:\AnyhtonLLM\CodeGraphh\db\queries.py) writes `kg_nodes` (with `embedding`) and `kg_edges`. Extractors emit `CALLS`, `IMPORTS`, `CONTAINS` ([`nodes/extractors/base.py`](e:\AnyhtonLLM\CodeGraphh\nodes\extractors\base.py)).
- **Gap vs goals**: `route_taken` is chosen **before** retrieval ([`nodes/router.py`](e:\AnyhtonLLM\CodeGraphh\nodes\router.py)), so **`cpu_first` cannot prefer `kg_only` only when `kg_hits > 0`**. [`hybrid`](e:\AnyhtonLLM\CodeGraphh\nodes\kg_retriever.py) is vector-or-fallback, not **vector seed + graph expansion**. [`evaluation/benchmark_runner.py`](e:\AnyhtonLLM\CodeGraphh\evaluation\benchmark_runner.py) never passes `mode`/`use_llm`, so benchmarks do not compare modes. [`nodes/synthesiser.py`](e:\AnyhtonLLM\CodeGraphh\nodes\synthesiser.py) `cpu_process_time_ms` uses cumulative `os.times().user`, not per-request CPU.

```mermaid
flowchart TD
  subgraph today [Current]
    R[router_node]
    K[kg_retriever_node]
    L[llm_node]
    S[synthesiser_node]
    R --> K
    K -->|route_taken| L
    K --> S
    L --> S
  end
```

```mermaid
flowchart TD
  subgraph target [Target]
    R2[router_pre_node]
    K2[kg_retriever_node]
    P[post_kg_router_node]
    L2[llm_node]
    S2[synthesiser_node]
    R2 --> K2
    K2 --> P
    P -->|kg_plus_llm| L2
    P -->|kg_only| S2
    L2 --> S2
  end
```

## Implementation strategy (incremental)

### 1) Split routing: pre-KG intent + post-KG final route

- **Rename/refactor** [`nodes/router.py`](e:\AnyhtonLLM\CodeGraphh\nodes\router.py):
  - **Pre-router** output: `query_type` (`structural` | `semantic`), `router_confidence`, `router_intent` (e.g. `where_defined`, `callers`, `callees`, `imports`, `semantic`), `t_after_router`, optional `router_debug` dict. Do **not** set final `route_taken` here (or set a provisional `route_hint` only used by post-router).
- **New** `post_kg_router_node` in e.g. [`nodes/post_kg_router.py`](e:\AnyhtonLLM\CodeGraphh\nodes\post_kg_router.py) (small, testable):
  - Inputs: `mode`, `use_llm`, `query_type`, `router_confidence`, `kg_hits`, `kg_results`.
  - Policy (deterministic table in code + doc table in ARCHITECTURE):
    - **`cpu_first`**: if structural and `kg_hits > 0` → `kg_only`; if structural and `kg_hits == 0` → `kg_only` (honest empty answer) unless `use_llm` → `kg_plus_llm`; if semantic → `kg_plus_llm` only if `use_llm`, else `kg_only` with empty/minimal message.
    - **`gpu_first`**: always `kg_plus_llm` (KG still retrieved first for evidence).
    - **`vector_rag`**: `kg_plus_llm` iff `use_llm`, else `kg_only` (vector hits still in `kg_results`).
    - **`hybrid`**: default `kg_plus_llm` if `use_llm`, else `kg_only`; always assume retrieval has merged vector+graph evidence in `kg_results`.
- **Wire graph** in [`graph.py`](e:\AnyhtonLLM\CodeGraphh\graph.py): `router_node` → `kg_retriever_node` → `post_kg_router_node` → conditional → `llm_node` / `synthesiser_node`. Remove `_route_after_kg` branching on stale `route_taken` from pre-router.

### 2) KG retrieval: structural coverage + import intent + hybrid expansion

File: [`nodes/kg_retriever.py`](e:\AnyhtonLLM\CodeGraphh\nodes\kg_retriever.py)

- **Always set `t_after_kg`** even on empty query / zero rows (use `time.perf_counter()` on every exit path).
- **Intent detection** (reuse pre-router `router_intent` if passed through state, or duplicate minimal regex in retriever—prefer single source from pre-router).
- **New SQL path**: `imports` / `depends` / `who imports` style → query `kg_edges` with `rel_type IN ('IMPORTS')` joining `kg_nodes` for src/dst, filtered by token (same scoping `repo_id`, `commit_hash`).
- **`vector_rag`**: keep primary path = pgvector top-k on `kg_nodes.embedding`; store raw vector hits in `state["semantic_results"]` (field already in [`state.py`](e:\AnyhtonLLM\CodeGraphh\state.py)).
- **`hybrid`**:
  1. Run vector top-k (e.g. `vector_top_k=12`) → seed node ids.
  2. **Graph expansion**: BFS/limited join from `kg_edges` starting at seed ids (both directions or forward-only for `CALLS`/`IMPORTS`—pick one documented policy), cap `max_nodes` / `max_edges`, dedupe by `id`.
  3. Merge into `kg_results` (mark optional `source: vector_seed | neighbor` in dict for debug).
- **`cpu_first` structural**: use SQL structural paths first (callers/callees/imports/like-def); do **not** run vector unless explicit future flag (keep modes separated).

### 3) Telemetry and inspectability

- [`nodes/router.py`](e:\AnyhtonLLM\CodeGraphh\nodes\router.py) / post-router: log via standard `logging` with **`request_id`**, `mode`, `query_type`, `router_confidence`, final `route_taken`, `kg_hits` (post-KG).
- [`nodes/synthesiser.py`](e:\AnyhtonLLM\CodeGraphh\nodes\synthesiser.py): replace `os.times().user` with **`time.process_time()`** sampled at `t_start` and at end (store `t_cpu_start` in state at graph entry in `run_query` or first node) → `cpu_process_time_ms = (cpu_end - cpu_start) * 1000`.
- Ensure metrics include existing breakdown plus **explicit `evidence_files_count`** in API if desired (derive from `len(evidence_files)` in synthesiser—already partially exposed).

### 4) Benchmark correctness

- [`evaluation/benchmark_runner.py`](e:\AnyhtonLLM\CodeGraphh\evaluation\benchmark_runner.py): run **query × mode** matrix with explicit `use_llm` policy per cell (e.g. `cpu_first`/`vector_rag` with `use_llm=false` for KG-only comparison; `gpu_first`/`hybrid` with `use_llm=true` when LLM expected). Record: `mode`, `use_llm`, `route_taken`, `query_type`, `kg_hits`, `evidence_files`, all `metrics` keys.
- [`evaluation/benchmark_queries.yaml`](e:\AnyhtonLLM\CodeGraphh\evaluation\benchmark_queries.yaml): replace with **repo-native** prompts (symbols/files that exist in this codebase): structural (`where is router_node defined`, `who calls run_query`, `callees of router_node`, `what imports kg_writer`), semantic (`llm provider configuration`, `postgres connection`), mixed.
- [`evaluation/metrics.py`](e:\AnyhtonLLM\CodeGraphh\evaluation\metrics.py): aggregate **per mode** (p50/p90 e2e, avg kg/llm ms, fraction `kg_only`, avg `kg_hits`).
- Regenerate or add a small script to write `benchmark_report.json` / summary markdown (optional: update [`BENCHMARK_REPORT.md`](e:\AnyhtonLLM\CodeGraphh\BENCHMARK_REPORT.md) from runner output—only if you want checked-in artifacts).

### 5) Verification helpers (operator checklist)

- Add [`tools/verify_kg.py`](e:\AnyhtonLLM\CodeGraphh\tools\verify_kg.py) (or `python -m tools.verify_kg`) using `POSTGRES_DSN` / [`db/connection.py`](e:\AnyhtonLLM\CodeGraphh\db\connection.py):
  - counts: nodes, edges, `embedding IS NOT NULL`
  - scoped counts for `--repo-id` / `--commit-hash`
  - optional: run one embedding similarity query and print top-k rows
- Document commands in [`ARCHITECTURE_AND_RUNBOOK.md`](e:\AnyhtonLLM\CodeGraphh\ARCHITECTURE_AND_RUNBOOK.md) under **KG verification checklist** and **Vector verification checklist**.

### 6) Tests

- **Unit**: `post_kg_router` policy matrix (table-driven) for each `mode` × structural/semantic × `kg_hits` × `use_llm`.
- **Unit**: small tests for retriever intent → SQL branch selection (mock cursor or extract pure “query planner” function if needed to avoid DB).
- **Update** [`tests/unit/test_langgraph_router.py`](e:\AnyhtonLLM\CodeGraphh\tests\unit\test_langgraph_router.py) to match pre-router outputs (no final `route_taken` if moved).
- **Integration** (if CI has Postgres): optional skip if no DSN; else smoke ingest fixture path.

### 7) Documentation alignment

Update [`ARCHITECTURE_AND_RUNBOOK.md`](e:\AnyhtonLLM\CodeGraphh\ARCHITECTURE_AND_RUNBOOK.md) and lightly [`README.md`](e:\AnyhtonLLM\CodeGraphh\README.md):

- **Implemented behavior** (with the new graph flow diagram).
- **Target / gaps** (anything not yet done after each batch—e.g. if transformer embeddings not used, say so).
- **Routing policy table** (mode × conditions → `route_taken`).
- **Benchmark interpretation** (matrix, `use_llm` effect, why old reports showed `kg_hits=0` when scope wrong).
- Remove or qualify any statement that implied hybrid had full expansion before this work.

### 8) Repo hygiene

- [`.gitignore`](e:\AnyhtonLLM\CodeGraphh\.gitignore) already ignores `build/`; avoid committing regenerated `build/lib` (document “clean build” in README).

### 9) Optional: pgvector HNSW index (todo `pgvector-hnsw`)

**Not required** for alignment correctness; **add when** vector similarity latency or recall at large `kg_nodes` counts becomes a bottleneck.

- Today [`db/schema.py`](e:\AnyhtonLLM\CodeGraphh\db\schema.py) creates **IVFFlat** on `embedding` (cosine ops) with guarded `CREATE INDEX`.
- **HNSW** (when supported by installed pgvector): `CREATE INDEX ... ON kg_nodes USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64);` (tune `m` / `ef_construction`; set `ef_search` per session if needed for benchmarks).
- **Policy**: only one primary ANN index per column—either migrate IVFFlat → HNSW or document “choose one” for production; reindex after bulk ingest.
- **Docs**: add a short subsection in [`ARCHITECTURE_AND_RUNBOOK.md`](e:\AnyhtonLLM\CodeGraphh\ARCHITECTURE_AND_RUNBOOK.md)—IVFFlat vs HNSW tradeoffs, version prerequisites, optional `SET hnsw.ef_search` for query-time recall/latency.

### 10) Future: terminal / CLI agent (design constraint + follow-ups)

**Constraint for all batches above:** keep the **authoritative agent path** in [`main.py`](e:\AnyhtonLLM\CodeGraphh\main.py) `run_query()` + LangGraph nodes under [`nodes/`](e:\AnyhtonLLM\CodeGraphh\nodes). Do not move orchestration into [`ui/api.py`](e:\AnyhtonLLM\CodeGraphh\ui\api.py) only—API and any future terminal UI must call the same `run_query` (or a thin wrapper that only formats I/O). That way the agent works from terminal today (`ingest`, `query`, `chat`) and stays extensible.

**Follow-up (todo `cli-terminal-future`, after graph-first alignment is done):**

- Extend [`main.py`](e:\AnyhtonLLM\CodeGraphh\main.py) `query` subcommand with `--mode`, `--use-llm`, optional `--json` to print full `AgentState` subset (answer, route, kg_hits, evidence_files, metrics) for scripting and CI.
- Optionally add `agent` / `run` subcommand that mirrors API payload shape for parity tests.
- Document in [`README.md`](e:\AnyhtonLLM\CodeGraphh\README.md) and [`ARCHITECTURE_AND_RUNBOOK.md`](e:\AnyhtonLLM\CodeGraphh\ARCHITECTURE_AND_RUNBOOK.md): **Terminal** = same graph as **HTTP**; list example commands.
- Longer-term (explicit gap): optional Rich/Textual REPL—out of scope for alignment batches unless you promote it later.

## Definition of done (verification)

1. Ingest scoped `repo_id`/`commit_hash`; `tools/verify_kg.py` shows non-zero nodes/edges/embeddings.
2. `cpu_first` structural query: non-zero `kg_hits`, `kg_only` when evidence exists and `use_llm=false`.
3. `vector_rag` semantic query: non-zero hits from similarity, `use_llm=false` → `kg_only`.
4. `hybrid`: `kg_results` strictly larger or richer than vector-only seeds (neighbors present) with logged cap policy.
5. Benchmark output differs by mode on route distribution and latency breakdown; includes `kg_hits` and evidence paths.
6. Docs match code; gaps explicitly listed.

## Execution order (batches)

1. Post-KG router + graph rewire + fix `t_after_kg` always set.
2. Retriever: imports intent + hybrid expansion + `semantic_results`.
3. Telemetry: router logging + CPU delta in synthesiser.
4. Benchmark matrix + YAML + metrics + regenerate report artifacts.
5. `tools/verify_kg.py` + doc checklists.
6. Tests + doc pass.
7. (Future batch) CLI flags + JSON output + doc parity for terminal users (`cli-terminal-future` todo).
8. (Optional) HNSW index + docs (`pgvector-hnsw` todo)—after baseline benchmarks, if vector path needs scale-up.
