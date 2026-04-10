from __future__ import annotations

import logging
import re
import time

from config import get_settings

logger = logging.getLogger("codegraph.router")

STRUCTURAL_PATTERNS = [
    re.compile(r"\bwhere\b.*\bdefined\b", re.I),
    re.compile(r"\bwho\b.*\bcalls?\b", re.I),
    re.compile(r"\bcallees?\b|\bcall tree\b", re.I),
    re.compile(r"\binherits?\b|\bimplements?\b", re.I),
    re.compile(r"\bdepends?\b|\bimpact\b", re.I),
]


def classify_router_intent(query: str) -> str:
    """Retrieval intent: callers | callees | where_defined | imports | semantic."""
    q = (query or "").strip()
    low = q.lower()
    if "who calls" in low or "callers of" in low:
        return "callers"
    if "callees of" in low or "calls from" in low:
        return "callees"
    if re.search(r"\bwhere\b.*\bdefined\b", low) or "definition of" in low or re.match(
        r"^\s*where\s+is\s+", low
    ):
        return "where_defined"
    if any(
        p in low
        for p in (
            "who imports",
            "what imports",
            "imports of",
            "modules importing",
            "which file imports",
            "which module imports",
            "depends on",
            "dependencies of",
        )
    ):
        return "imports"
    if any(p.search(low) for p in STRUCTURAL_PATTERNS):
        return "where_defined"
    return "semantic"


def router_node(state: dict) -> dict:
    settings = get_settings()
    q = (state.get("query") or "").strip()
    mode = (state.get("mode") or "cpu_first").strip()
    use_llm = bool(state.get("use_llm", False))
    low = q.lower()
    is_structural = any(p.search(low) for p in STRUCTURAL_PATTERNS)
    mentions_explain = any(k in low for k in ("explain", "why", "summarize", "how"))
    confidence = 0.9 if is_structural else 0.5
    if mentions_explain:
        confidence = min(confidence, 0.6)

    router_intent = classify_router_intent(q)
    if router_intent == "semantic" and is_structural:
        router_intent = "where_defined"

    query_type = "structural" if is_structural else "semantic"
    rid = state.get("request_id", "")
    logger.info(
        "request_id=%s mode=%s query_type=%s router_intent=%s router_confidence=%s use_llm=%s",
        rid,
        mode,
        query_type,
        router_intent,
        confidence,
        use_llm,
    )

    return {
        "query_type": query_type,
        "router_confidence": confidence,
        "router_intent": router_intent,
        "mode": mode,
        "use_llm": use_llm,
        "t_after_router": time.perf_counter(),
    }
