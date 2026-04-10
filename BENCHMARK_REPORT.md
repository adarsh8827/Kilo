# CPU vs GPU Comparison Report

Generated: 2026-04-10 16:52:01 (scope: `repo_id=local`, `commit_hash=HEAD`)

## Test Matrix

- Queries tested: 9
- Modes tested per query: `cpu_first`, `gpu_first`, `vector_rag`, `hybrid`
- Total requests: 36

## Mode Summary

| Mode | Runs | Avg E2E ms | P50 ms | P90 ms | Avg KG hits | KG hit rate | Avg evidence files | Route mix (`kg_only`/`kg_plus_llm`) | Avg LLM ms |
|---|---:|---:|---:|---:|---:|---:|---:|---|---:|
| `cpu_first` | 9 | 43.6 | 44.0 | 64.0 | 3.22 | 0.33 | 0.56 | 9 / 0 | 0.0 |
| `gpu_first` | 9 | 11914.6 | 5007.9 | 44788.2 | 3.22 | 0.33 | 0.56 | 0 / 9 | 11880.2 |
| `vector_rag` | 9 | 8488.1 | 5020.0 | 28048.5 | 3.22 | 0.33 | 0.56 | 0 / 9 | 8447.3 |
| `hybrid` | 9 | 4527.8 | 3913.9 | 8439.7 | 3.22 | 0.33 | 0.56 | 0 / 9 | 4489.7 |

## Side-by-side Matrix (per query)

Value format: `latency_ms / kg_hits / route`

| Query type | Query | `cpu_first` | `gpu_first` | `vector_rag` | `hybrid` |
|---|---|---|---|---|---|
| structural | `where is router_node defined` | 34.7 / 3 / kg_only | 24176.6 / 3 / kg_plus_llm | 4585.3 / 3 / kg_plus_llm | 3913.9 / 3 / kg_plus_llm |
| structural | `where is llm_node defined` | 36.8 / 12 / kg_only | 9039.3 / 12 / kg_plus_llm | 28048.5 / 12 / kg_plus_llm | 2705.6 / 12 / kg_plus_llm |
| structural | `who calls extract_symbols` | 64.0 / 0 / kg_only | 3703.4 / 0 / kg_plus_llm | 3775.4 / 0 / kg_plus_llm | 3161.8 / 0 / kg_plus_llm |
| structural | `callees of router_node` | 44.0 / 14 / kg_only | 7365.0 / 14 / kg_plus_llm | 5337.2 / 14 / kg_plus_llm | 6867.0 / 14 / kg_plus_llm |
| semantic | `which module manages model calls` | 48.3 / 0 / kg_only | 4816.6 / 0 / kg_plus_llm | 5020.0 / 0 / kg_plus_llm | 1763.8 / 0 / kg_plus_llm |
| semantic | `explain how routing works in this project` | 35.8 / 0 / kg_only | 3901.8 / 0 / kg_plus_llm | 3111.8 / 0 / kg_plus_llm | 5834.3 / 0 / kg_plus_llm |
| semantic | `which module handles retries` | 46.8 / 0 / kg_only | 5007.9 / 0 / kg_plus_llm | 4623.2 / 0 / kg_plus_llm | 3758.6 / 0 / kg_plus_llm |
| mixed | `explain indexing flow and where graph is written` | 35.4 / 0 / kg_only | 44788.2 / 0 / kg_plus_llm | 12190.4 / 0 / kg_plus_llm | 8439.7 / 0 / kg_plus_llm |
| mixed | `show routing implementation files and summarize behavior` | 47.1 / 0 / kg_only | 4433.1 / 0 / kg_plus_llm | 9701.5 / 0 / kg_plus_llm | 4305.7 / 0 / kg_plus_llm |

## Query-type Averages

| Query type | `cpu_first` avg ms / avg kg_hits | `gpu_first` avg ms / avg kg_hits | `vector_rag` avg ms / avg kg_hits | `hybrid` avg ms / avg kg_hits |
|---|---|---|---|---|
| structural | 44.9 / 7.25 | 11071.0 / 7.25 | 10436.6 / 7.25 | 4162.1 / 7.25 |
| semantic | 43.6 / 0.00 | 4575.5 / 0.00 | 4251.7 / 0.00 | 3785.6 / 0.00 |
| mixed | 41.2 / 0.00 | 24610.6 / 0.00 | 10946.0 / 0.00 | 6372.7 / 0.00 |

## Recommendations

- Structural lookups should default to `cpu_first` (fastest and deterministic `kg_only` route).
- For explanatory prompts, `hybrid` is the best balance in this run (significantly lower latency than `gpu_first` and `vector_rag`).
- `gpu_first` has the highest tail latency and should be opt-in for deep-generation needs.
- Coverage gap remains for fuzzy/mixed prompts (`avg_kg_hits=0` there); improve symbol aliases/query rewriting to raise KG grounding rate.

## Artifacts

- Raw runs: `benchmark_report.json`
- Aggregates: `benchmark_summary.json`
