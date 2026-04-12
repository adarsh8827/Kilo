from __future__ import annotations

from typing import Any, Callable, Literal, TypedDict


class AgentState(TypedDict, total=False):
    request_id: str
    repo_id: str
    commit_hash: str
    query: str
    mode: str
    use_llm: bool
    query_type: str
    router_intent: str
    router_suggest_llm: bool
    router_confidence: float
    route_taken: Literal["kg_only", "kg_plus_llm"]
    symbol_candidates: list[dict[str, Any]]
    kg_results: list[dict[str, Any]]
    semantic_results: list[dict[str, Any]]
    evidence_files: list[str]
    kg_hits: int
    llm_prompt: str
    llm_response: str
    llm_streamed: bool
    stream_llm: bool
    llm_stream_sink: Callable[[str], None]
    final_answer: str
    citations: list[dict[str, Any]]
    metrics: dict[str, float]
    errors: list[str]
    t_start: float
    t_cpu_start: float
    t_after_router: float
    t_after_kg: float
    t_after_post_kg_router: float
    t_after_llm: float
    t_end: float

    monitor_trace: list[dict[str, Any]]

    project_root: str
    file_map: dict[str, str]
    extracted_nodes: list[dict[str, Any]]
    extracted_edges: list[dict[str, Any]]


# When ingest/query/API omit repo_id, use this (matches Streamlit CODEGRAPH_REPO_ID default).
DEFAULT_REPO_ID = "local"
DEFAULT_COMMIT_HASH = "HEAD"


def coalesce_query_repo_scope(repo_id: object, commit_hash: object) -> tuple[str, str]:
    """Normalize API/UI scope: empty or whitespace-only values become defaults (avoids SQL with '')."""
    r = str(repo_id).strip() if repo_id is not None else ""
    c = str(commit_hash).strip() if commit_hash is not None else ""
    return (DEFAULT_REPO_ID if not r else r, DEFAULT_COMMIT_HASH if not c else c)
