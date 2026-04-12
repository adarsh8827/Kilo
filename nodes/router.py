from __future__ import annotations

import logging
import re
import time

from config import get_settings

logger = logging.getLogger("codegraph.router")

# Structural heuristics for query_type (not all map to where_defined — see classify_router_intent).
STRUCTURAL_PATTERNS = [
    re.compile(r"\bwhere\b.*\bdefined\b", re.I),
    re.compile(r"\bwho\b.*\bcalls?\b", re.I),
    re.compile(r"\bcallees?\b|\bcall tree\b", re.I),
    re.compile(r"\binherits?\b|\bimplements?\b", re.I),
]


def classify_router_intent(query: str) -> str:
    """Retrieval intent: callers | callees | where_defined | imports | inherits | list_symbols | dependencies | semantic."""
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
    if re.search(
        r"\b(classes|subclasses)\s+that\s+inherit\b|\bwhich\s+classes\s+inherit\b|\binherits?\s+from\b|\bextends\s+\w+",
        low,
    ) or ("inherit" in low and ("class" in low or "subclass" in low)):
        return "inherits"
    if re.search(
        r"\b(symbols|functions|classes|defs)\s+in\s+(file\s+)?",
        low,
    ) or re.search(r"\bwhat\s+is\s+in\s+file\b", low):
        return "list_symbols"
    # Impact / reverse-dependency (before generic "depends on" → imports heuristic).
    if re.search(
        r"\bimpact\b|\bimpact\s+of\b|\bdependents?\b|\breverse\s+depend|\bwho\s+depends\s+on\b|"
        r"\bwhat\s+depends\s+on\b|\bdependencies\s+of\b",
        low,
    ):
        return "dependencies"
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

    # Bare identifier → treat as "where is X defined" style lookup (structural).
    q_one = q.strip()
    if len(q_one) >= 2 and re.fullmatch(r"[A-Za-z_][\w.]*", q_one):
        is_structural = True
        confidence = max(confidence, 0.88)

    router_intent = classify_router_intent(q)
    if router_intent in ("inherits", "list_symbols", "dependencies"):
        is_structural = True
    if router_intent == "semantic" and is_structural:
        if not re.search(r"\binherits?\b|\bimplements?\b|\bextends\b", low):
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

    router_suggest_llm = bool(mentions_explain or use_llm)

    return {
        "query_type": query_type,
        "router_confidence": confidence,
        "router_intent": router_intent,
        "router_suggest_llm": router_suggest_llm,
        "mode": mode,
        "use_llm": use_llm,
        "t_after_router": time.perf_counter(),
    }
