from __future__ import annotations

import logging
import time
from typing import Literal

logger = logging.getLogger("codegraph.post_kg_router")

Route = Literal["kg_only", "kg_plus_llm"]


def decide_route_after_kg(
    *,
    mode: str,
    use_llm: bool,
    query_type: str,
    kg_hits: int,
    router_suggest_llm: bool = False,
) -> Route:
    """Deterministic final route after KG retrieval (see ARCHITECTURE routing table)."""
    m = (mode or "cpu_first").strip()
    structural = query_type == "structural"

    if m == "auto":
        if use_llm or router_suggest_llm:
            return "kg_plus_llm"
        if kg_hits > 0:
            return "kg_only"
        if query_type == "semantic":
            return "kg_plus_llm" if use_llm else "kg_only"
        return "kg_only"

    if m == "gpu_first":
        # Avoid LLM on empty KG (would mislead or waste tokens); grounded "no evidence" via synthesiser.
        if kg_hits == 0:
            return "kg_only"
        return "kg_plus_llm"
    if m == "vector_rag":
        return "kg_plus_llm" if use_llm else "kg_only"
    if m == "hybrid":
        return "kg_plus_llm" if use_llm else "kg_only"
    if m == "cpu_first":
        if structural:
            if kg_hits == 0 and use_llm:
                return "kg_plus_llm"
            return "kg_only"
        return "kg_plus_llm" if use_llm else "kg_only"
    return "kg_plus_llm" if use_llm else "kg_only"


def post_kg_router_node(state: dict) -> dict:
    kg = state.get("kg_results") or []
    kg_hits = int(state.get("kg_hits") if state.get("kg_hits") is not None else len(kg))
    query_type = state.get("query_type") or "semantic"
    mode = (state.get("mode") or "cpu_first").strip()
    use_llm = bool(state.get("use_llm", False))

    route = decide_route_after_kg(
        mode=mode,
        use_llm=use_llm,
        query_type=query_type,
        kg_hits=kg_hits,
        router_suggest_llm=bool(state.get("router_suggest_llm")),
    )

    rid = state.get("request_id", "")
    conf = state.get("router_confidence")
    logger.info(
        "request_id=%s mode=%s query_type=%s router_confidence=%s kg_hits=%s route_taken=%s use_llm=%s",
        rid,
        mode,
        query_type,
        conf,
        kg_hits,
        route,
        use_llm,
    )
    return {"route_taken": route, "t_after_post_kg_router": time.perf_counter()}
