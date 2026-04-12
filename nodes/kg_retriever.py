from __future__ import annotations

import re
import time
from typing import Any

from db.connection import get_conn
from db.schema import schema_uses_pgvector
from state import DEFAULT_REPO_ID

from nodes.embeddings import embedding_literal

VECTOR_TOP_K = 50
HYBRID_SEED_K = 12
HYBRID_MAX_TOTAL_NODES = 80
HYBRID_EDGE_LIMIT = 500

_TOKEN_STOP = frozenset(
    {
        "this",
        "that",
        "it",
        "there",
        "here",
        "who",
        "calls",
        "callers",
        "the",
        "a",
        "an",
        "of",
        "method",
        "function",
        "class",
    }
)

_TOKEN_PREFIX = re.compile(
    r"(?:where\s+is|who\s+calls|callees?\s+of|definition\s+of|what\s+imports|who\s+imports|imports\s+of|"
    r"(?:classes|subclasses)\s+that\s+inherit|which\s+classes\s+inherit|inherits?\s+from|subclasses?\s+of)\s+"
    r"([A-Za-z_][\w.]*)",
    re.I,
)

_FILE_LIST_PREFIX = re.compile(
    r"(?:symbols|functions|classes|defs)\s+in(?:\s+file)?\s+(\S+)|what\s+is\s+in\s+file\s+(\S+)",
    re.I,
)


def _effective_retrieval_mode(state: dict) -> str:
    """Map ``auto`` → cpu_first for graph/SQL intents, else vector (if pgvector) or cpu_first."""
    raw = (state.get("mode") or "cpu_first").strip()
    if raw != "auto":
        return raw
    intent_e = (state.get("router_intent") or "semantic").strip()
    qtype_e = (state.get("query_type") or "semantic").strip()
    if qtype_e == "structural" or intent_e in (
        "callers",
        "callees",
        "where_defined",
        "imports",
        "inherits",
        "list_symbols",
        "dependencies",
    ):
        return "cpu_first"
    return "vector_rag" if schema_uses_pgvector() else "cpu_first"


def _row_to_node(r: tuple[Any, ...], **extra: Any) -> dict[str, Any]:
    out = {
        "id": r[0],
        "type": r[1],
        "name": r[2],
        "fqn": r[3],
        "file_path": r[4],
        "start_line": r[5],
        "end_line": r[6],
    }
    if len(r) >= 9:
        out["signature"] = r[7] or ""
        out["raw_text"] = r[8] or ""
    elif len(r) >= 8:
        out["signature"] = r[7] or ""
    out.update(extra)
    return out


def _extract_token(query: str, intent: str = "") -> str:
    q = (query or "").strip()
    if not q:
        return ""
    if intent == "list_symbols":
        mf = _FILE_LIST_PREFIX.search(q)
        if mf:
            return (mf.group(1) or mf.group(2) or "").strip()
    m = _TOKEN_PREFIX.search(q)
    if m:
        tok = m.group(1)
        if tok.lower() in {"this", "that", "it", "there", "here"}:
            for cand in reversed(re.findall(r"\b([A-Za-z_][\w.]*)\b", q)):
                if cand.lower() not in _TOKEN_STOP:
                    return cand
            return ""
        return tok
    return q.strip()


def kg_retriever_node(state: dict) -> dict:
    repo_id = state.get("repo_id", DEFAULT_REPO_ID)
    commit_hash = state.get("commit_hash", "HEAD")
    mode = _effective_retrieval_mode(state)
    query = (state.get("query") or "").strip()
    intent = (state.get("router_intent") or "semantic").strip()
    tk = time.perf_counter()

    if not query:
        return {
            "kg_results": [],
            "kg_hits": 0,
            "evidence_files": [],
            "semantic_results": [],
            "t_after_kg": tk,
        }

    lower = query.lower()
    token = _extract_token(query, intent)
    callerish = (
        intent in ("callers", "dependencies") or "who calls" in lower or "callers of" in lower
    )
    calleeish = intent == "callees" or "callees of" in lower or "calls from" in lower
    if callerish or calleeish:
        if not token.strip() or token.lower() in {"this", "that", "it", "there", "here"}:
            return {
                "kg_results": [],
                "kg_hits": 0,
                "evidence_files": [],
                "semantic_results": [],
                "t_after_kg": time.perf_counter(),
            }
    if not token:
        token = query.strip() or ""
    conn = get_conn()

    def finish(
        rows: list[tuple[Any, ...]],
        semantic_results: list[dict[str, Any]] | None = None,
        **extra: Any,
    ) -> dict[str, Any]:
        sem = semantic_results if semantic_results is not None else []
        out = [_row_to_node(r) for r in rows]
        files = sorted({x["file_path"] for x in out if x.get("file_path")})
        t2 = time.perf_counter()
        result = {
            "kg_results": out,
            "kg_hits": len(out),
            "evidence_files": files,
            "semantic_results": sem,
            "t_after_kg": t2,
        }
        result.update(extra)
        return result

    try:
        with conn:
            with conn.cursor() as cur:
                # --- cpu_first: structural SQL only (no vector) ---
                if mode == "cpu_first":
                    like = f"%{token}%"
                    if intent in ("callers", "dependencies") or "who calls" in lower or "callers of" in lower:
                        cur.execute(
                            """
                            SELECT s.id, s.type, s.name, s.fqn, s.file_path, s.start_line, s.end_line,
                                   COALESCE(s.signature, ''), COALESCE(s.raw_text, '')
                            FROM kg_edges e
                            JOIN kg_nodes s ON e.src_id = s.id
                            JOIN kg_nodes d ON e.dst_id = d.id
                            WHERE e.repo_id=%s AND e.commit_hash=%s
                              AND e.rel_type='CALLS'
                              AND (lower(d.name) = lower(%s) OR lower(d.fqn) = lower(%s)
                                   OR lower(d.fqn) LIKE lower(%s) OR lower(d.name) LIKE lower(%s))
                            ORDER BY
                              CASE
                                WHEN lower(d.name) = lower(%s) THEN 0
                                WHEN lower(d.fqn) = lower(%s) THEN 1
                                WHEN lower(d.fqn) LIKE lower(%s) THEN 2
                                ELSE 3
                              END,
                              s.file_path, s.start_line
                            LIMIT 50
                            """,
                            (
                                repo_id,
                                commit_hash,
                                token,
                                token,
                                like,
                                like,
                                token,
                                token,
                                f"{token}%",
                            ),
                        )
                        return finish(cur.fetchall())
                    if intent == "callees" or "callees of" in lower or "calls from" in lower:
                        cur.execute(
                            """
                            SELECT d.id, d.type, d.name, d.fqn, d.file_path, d.start_line, d.end_line,
                                   COALESCE(d.signature, ''), COALESCE(d.raw_text, '')
                            FROM kg_edges e
                            JOIN kg_nodes s ON e.src_id = s.id
                            JOIN kg_nodes d ON e.dst_id = d.id
                            WHERE e.repo_id=%s AND e.commit_hash=%s
                              AND e.rel_type='CALLS'
                              AND (lower(s.name) = lower(%s) OR lower(s.fqn) = lower(%s)
                                   OR lower(s.fqn) LIKE lower(%s) OR lower(s.name) LIKE lower(%s))
                            ORDER BY
                              CASE
                                WHEN lower(s.name) = lower(%s) THEN 0
                                WHEN lower(s.fqn) = lower(%s) THEN 1
                                WHEN lower(s.fqn) LIKE lower(%s) THEN 2
                                ELSE 3
                              END,
                              d.file_path, d.start_line
                            LIMIT 50
                            """,
                            (
                                repo_id,
                                commit_hash,
                                token,
                                token,
                                like,
                                like,
                                token,
                                token,
                                f"{token}%",
                            ),
                        )
                        return finish(cur.fetchall())
                    if intent == "imports":
                        cur.execute(
                            """
                            SELECT DISTINCT s.id, s.type, s.name, s.fqn, s.file_path, s.start_line, s.end_line,
                                   COALESCE(s.signature, ''), COALESCE(s.raw_text, '')
                            FROM kg_edges e
                            JOIN kg_nodes s ON e.src_id = s.id
                            JOIN kg_nodes d ON e.dst_id = d.id
                            WHERE e.repo_id=%s AND e.commit_hash=%s
                              AND e.rel_type='IMPORTS'
                              AND (lower(d.name) = lower(%s) OR lower(d.fqn) = lower(%s)
                                   OR lower(s.name) = lower(%s) OR lower(s.fqn) = lower(%s)
                                   OR lower(d.name) LIKE lower(%s) OR lower(d.fqn) LIKE lower(%s)
                                   OR lower(s.name) LIKE lower(%s) OR lower(s.fqn) LIKE lower(%s))
                            ORDER BY
                              CASE
                                WHEN lower(d.name) = lower(%s) OR lower(d.fqn) = lower(%s) THEN 0
                                ELSE 1
                              END,
                              s.file_path, s.start_line
                            LIMIT 50
                            """,
                            (
                                repo_id,
                                commit_hash,
                                token,
                                token,
                                token,
                                token,
                                like,
                                like,
                                like,
                                like,
                                token,
                                token,
                            ),
                        )
                        return finish(cur.fetchall())
                    if intent == "inherits":
                        cur.execute(
                            """
                            SELECT child.id, child.type, child.name, child.fqn, child.file_path,
                                   child.start_line, child.end_line,
                                   COALESCE(child.signature, ''), COALESCE(child.raw_text, '')
                            FROM kg_edges e
                            JOIN kg_nodes parent ON e.dst_id = parent.id
                            JOIN kg_nodes child ON e.src_id = child.id
                            WHERE e.repo_id=%s AND e.commit_hash=%s AND e.rel_type='INHERITS'
                              AND (lower(parent.name) = lower(%s) OR lower(parent.fqn) = lower(%s)
                                   OR lower(parent.fqn) LIKE lower(%s) OR lower(parent.name) LIKE lower(%s))
                            ORDER BY
                              CASE
                                WHEN lower(parent.name) = lower(%s) THEN 0
                                WHEN lower(parent.fqn) = lower(%s) THEN 1
                                ELSE 2
                              END,
                              child.file_path, child.start_line
                            LIMIT 50
                            """,
                            (
                                repo_id,
                                commit_hash,
                                token,
                                token,
                                like,
                                like,
                                token,
                                token,
                            ),
                        )
                        return finish(cur.fetchall())
                    if intent == "list_symbols" and token.strip():
                        needle = token.strip().replace("\\", "/")
                        nlike = f"%{needle}%"
                        cur.execute(
                            """
                            SELECT id, type, name, fqn, file_path, start_line, end_line,
                                   COALESCE(signature, ''), COALESCE(raw_text, '')
                            FROM kg_nodes
                            WHERE repo_id=%s AND commit_hash=%s
                              AND type <> 'file'
                              AND (lower(file_path) LIKE lower(%s) OR lower(fqn) LIKE lower(%s))
                            ORDER BY file_path, type, name
                            LIMIT 100
                            """,
                            (repo_id, commit_hash, nlike, nlike),
                        )
                        return finish(cur.fetchall())
                    cur.execute(
                        """
                        SELECT id, type, name, fqn, file_path, start_line, end_line,
                               COALESCE(signature, ''), COALESCE(raw_text, '')
                        FROM kg_nodes
                        WHERE repo_id=%s AND commit_hash=%s
                          AND (lower(fqn) = lower(%s) OR lower(name) = lower(%s)
                               OR lower(fqn) LIKE lower(%s) OR lower(name) LIKE lower(%s)
                               OR lower(file_path) LIKE lower(%s))
                        ORDER BY
                          CASE
                            WHEN lower(name) = lower(%s) THEN 0
                            WHEN lower(fqn) = lower(%s) THEN 1
                            WHEN lower(fqn) LIKE lower(%s) THEN 2
                            ELSE 3
                          END,
                          type, name
                        LIMIT 50
                        """,
                        (
                            repo_id,
                            commit_hash,
                            token,
                            token,
                            like,
                            like,
                            like,
                            token,
                            token,
                            f"{token}%",
                        ),
                    )
                    return finish(cur.fetchall())

                # --- vector_rag: vector primary ---
                if mode == "vector_rag":
                    if not schema_uses_pgvector():
                        cur.execute(
                            """
                            SELECT id, type, name, fqn, file_path, start_line, end_line
                            FROM kg_nodes
                            WHERE repo_id=%s AND commit_hash=%s
                              AND (lower(fqn) LIKE lower(%s) OR lower(name) LIKE lower(%s) OR lower(file_path) LIKE lower(%s))
                            ORDER BY type, name
                            LIMIT 50
                            """,
                            (repo_id, commit_hash, f"%{token}%", f"%{token}%", f"%{token}%"),
                        )
                        return finish(cur.fetchall())
                    qvec = embedding_literal(query)
                    cur.execute(
                        """
                        SELECT id, type, name, fqn, file_path, start_line, end_line,
                               embedding <=> %s::vector AS dist
                        FROM kg_nodes
                        WHERE repo_id=%s AND commit_hash=%s AND embedding IS NOT NULL
                        ORDER BY embedding <=> %s::vector
                        LIMIT %s
                        """,
                        (qvec, repo_id, commit_hash, qvec, VECTOR_TOP_K),
                    )
                    raw = cur.fetchall()
                    if raw:
                        sem = []
                        rows = []
                        for r in raw:
                            rows.append(r[:7])
                            sem.append(
                                {
                                    "id": r[0],
                                    "type": r[1],
                                    "name": r[2],
                                    "fqn": r[3],
                                    "file_path": r[4],
                                    "start_line": r[5],
                                    "end_line": r[6],
                                    "distance": float(r[7]) if r[7] is not None else None,
                                    "source": "vector",
                                }
                            )
                        return finish(rows, semantic_results=sem)
                    cur.execute(
                        """
                        SELECT id, type, name, fqn, file_path, start_line, end_line
                        FROM kg_nodes
                        WHERE repo_id=%s AND commit_hash=%s
                          AND (lower(fqn) LIKE lower(%s) OR lower(name) LIKE lower(%s) OR lower(file_path) LIKE lower(%s))
                        ORDER BY type, name
                        LIMIT 50
                        """,
                        (repo_id, commit_hash, f"%{token}%", f"%{token}%", f"%{token}%"),
                    )
                    return finish(cur.fetchall())

                # --- hybrid: vector seeds + graph expansion ---
                if mode == "hybrid":
                    if not schema_uses_pgvector():
                        cur.execute(
                            """
                            SELECT id, type, name, fqn, file_path, start_line, end_line
                            FROM kg_nodes
                            WHERE repo_id=%s AND commit_hash=%s
                              AND (lower(fqn) LIKE lower(%s) OR lower(name) LIKE lower(%s) OR lower(file_path) LIKE lower(%s))
                            ORDER BY type, name
                            LIMIT 50
                            """,
                            (repo_id, commit_hash, f"%{token}%", f"%{token}%", f"%{token}%"),
                        )
                        return finish(cur.fetchall())
                    qvec = embedding_literal(query)
                    cur.execute(
                        """
                        SELECT id, type, name, fqn, file_path, start_line, end_line,
                               embedding <=> %s::vector AS dist
                        FROM kg_nodes
                        WHERE repo_id=%s AND commit_hash=%s AND embedding IS NOT NULL
                        ORDER BY embedding <=> %s::vector
                        LIMIT %s
                        """,
                        (qvec, repo_id, commit_hash, qvec, HYBRID_SEED_K),
                    )
                    raw = cur.fetchall()
                    sem = []
                    seed_ids: list[int] = []
                    seed_rows: list[tuple[Any, ...]] = []
                    seen: set[int] = set()
                    merged: list[dict[str, Any]] = []
                    for r in raw:
                        seed_ids.append(int(r[0]))
                        seed_rows.append(r[:7])
                        seen.add(int(r[0]))
                        sem.append(
                            {
                                "id": r[0],
                                "type": r[1],
                                "name": r[2],
                                "fqn": r[3],
                                "file_path": r[4],
                                "start_line": r[5],
                                "end_line": r[6],
                                "distance": float(r[7]) if r[7] is not None else None,
                                "source": "vector_seed",
                            }
                        )
                    for r in seed_rows:
                        merged.append(_row_to_node(r, source="vector_seed"))

                    neighbor_ids: set[int] = set()
                    if seed_ids:
                        cur.execute(
                            """
                            SELECT e.src_id, e.dst_id
                            FROM kg_edges e
                            WHERE e.repo_id=%s AND e.commit_hash=%s
                              AND (e.src_id = ANY(%s) OR e.dst_id = ANY(%s))
                              AND e.rel_type IN ('CALLS','IMPORTS','CONTAINS','INHERITS')
                            LIMIT %s
                            """,
                            (
                                repo_id,
                                commit_hash,
                                seed_ids,
                                seed_ids,
                                HYBRID_EDGE_LIMIT,
                            ),
                        )
                        for a, b in cur.fetchall():
                            neighbor_ids.add(int(a))
                            neighbor_ids.add(int(b))
                    neighbor_ids -= seen
                    cap = max(0, HYBRID_MAX_TOTAL_NODES - len(merged))
                    nid_list = list(neighbor_ids)[:cap]
                    if nid_list:
                        cur.execute(
                            """
                            SELECT id, type, name, fqn, file_path, start_line, end_line
                            FROM kg_nodes
                            WHERE repo_id=%s AND commit_hash=%s AND id = ANY(%s)
                            """,
                            (repo_id, commit_hash, nid_list),
                        )
                        for r in cur.fetchall():
                            merged.append(_row_to_node(r, source="neighbor"))

                    if not merged:
                        cur.execute(
                            """
                            SELECT id, type, name, fqn, file_path, start_line, end_line
                            FROM kg_nodes
                            WHERE repo_id=%s AND commit_hash=%s
                              AND (lower(fqn) LIKE lower(%s) OR lower(name) LIKE lower(%s) OR lower(file_path) LIKE lower(%s))
                            ORDER BY type, name
                            LIMIT 50
                            """,
                            (repo_id, commit_hash, f"%{token}%", f"%{token}%", f"%{token}%"),
                        )
                        return finish(cur.fetchall(), semantic_results=sem)

                    files = sorted({x["file_path"] for x in merged if x.get("file_path")})
                    t2 = time.perf_counter()
                    return {
                        "kg_results": merged,
                        "kg_hits": len(merged),
                        "evidence_files": files,
                        "semantic_results": sem,
                        "t_after_kg": t2,
                    }

                # --- gpu_first or unknown: structural paths when intent matches, else vector then LIKE ---
                like_g = f"%{token}%"
                if intent in ("callers", "dependencies") or "who calls" in lower or "callers of" in lower:
                    cur.execute(
                        """
                        SELECT s.id, s.type, s.name, s.fqn, s.file_path, s.start_line, s.end_line,
                               COALESCE(s.signature, ''), COALESCE(s.raw_text, '')
                        FROM kg_edges e
                        JOIN kg_nodes s ON e.src_id = s.id
                        JOIN kg_nodes d ON e.dst_id = d.id
                        WHERE e.repo_id=%s AND e.commit_hash=%s
                          AND e.rel_type='CALLS'
                          AND (lower(d.name) = lower(%s) OR lower(d.fqn) = lower(%s)
                               OR lower(d.fqn) LIKE lower(%s) OR lower(d.name) LIKE lower(%s))
                        ORDER BY
                          CASE
                            WHEN lower(d.name) = lower(%s) THEN 0
                            WHEN lower(d.fqn) = lower(%s) THEN 1
                            WHEN lower(d.fqn) LIKE lower(%s) THEN 2
                            ELSE 3
                          END,
                          s.file_path, s.start_line
                        LIMIT 50
                        """,
                        (
                            repo_id,
                            commit_hash,
                            token,
                            token,
                            like_g,
                            like_g,
                            token,
                            token,
                            f"{token}%",
                        ),
                    )
                    return finish(cur.fetchall())
                if intent == "callees" or "callees of" in lower or "calls from" in lower:
                    cur.execute(
                        """
                        SELECT d.id, d.type, d.name, d.fqn, d.file_path, d.start_line, d.end_line,
                               COALESCE(d.signature, ''), COALESCE(d.raw_text, '')
                        FROM kg_edges e
                        JOIN kg_nodes s ON e.src_id = s.id
                        JOIN kg_nodes d ON e.dst_id = d.id
                        WHERE e.repo_id=%s AND e.commit_hash=%s
                          AND e.rel_type='CALLS'
                          AND (lower(s.name) = lower(%s) OR lower(s.fqn) = lower(%s)
                               OR lower(s.fqn) LIKE lower(%s) OR lower(s.name) LIKE lower(%s))
                        ORDER BY
                          CASE
                            WHEN lower(s.name) = lower(%s) THEN 0
                            WHEN lower(s.fqn) = lower(%s) THEN 1
                            WHEN lower(s.fqn) LIKE lower(%s) THEN 2
                            ELSE 3
                          END,
                          d.file_path, d.start_line
                        LIMIT 50
                        """,
                        (
                            repo_id,
                            commit_hash,
                            token,
                            token,
                            like_g,
                            like_g,
                            token,
                            token,
                            f"{token}%",
                        ),
                    )
                    return finish(cur.fetchall())
                if intent == "imports":
                    cur.execute(
                        """
                        SELECT DISTINCT s.id, s.type, s.name, s.fqn, s.file_path, s.start_line, s.end_line,
                               COALESCE(s.signature, ''), COALESCE(s.raw_text, '')
                        FROM kg_edges e
                        JOIN kg_nodes s ON e.src_id = s.id
                        JOIN kg_nodes d ON e.dst_id = d.id
                        WHERE e.repo_id=%s AND e.commit_hash=%s
                          AND e.rel_type='IMPORTS'
                          AND (lower(d.name) = lower(%s) OR lower(d.fqn) = lower(%s)
                               OR lower(s.name) = lower(%s) OR lower(s.fqn) = lower(%s)
                               OR lower(d.name) LIKE lower(%s) OR lower(d.fqn) LIKE lower(%s)
                               OR lower(s.name) LIKE lower(%s) OR lower(s.fqn) LIKE lower(%s))
                        ORDER BY
                          CASE
                            WHEN lower(d.name) = lower(%s) OR lower(d.fqn) = lower(%s) THEN 0
                            ELSE 1
                          END,
                          s.file_path, s.start_line
                        LIMIT 50
                        """,
                        (
                            repo_id,
                            commit_hash,
                            token,
                            token,
                            token,
                            token,
                            like_g,
                            like_g,
                            like_g,
                            like_g,
                            token,
                            token,
                        ),
                    )
                    return finish(cur.fetchall())
                if intent == "inherits":
                    cur.execute(
                        """
                        SELECT child.id, child.type, child.name, child.fqn, child.file_path,
                               child.start_line, child.end_line,
                               COALESCE(child.signature, ''), COALESCE(child.raw_text, '')
                        FROM kg_edges e
                        JOIN kg_nodes parent ON e.dst_id = parent.id
                        JOIN kg_nodes child ON e.src_id = child.id
                        WHERE e.repo_id=%s AND e.commit_hash=%s AND e.rel_type='INHERITS'
                          AND (lower(parent.name) = lower(%s) OR lower(parent.fqn) = lower(%s)
                               OR lower(parent.fqn) LIKE lower(%s) OR lower(parent.name) LIKE lower(%s))
                        ORDER BY
                          CASE
                            WHEN lower(parent.name) = lower(%s) THEN 0
                            WHEN lower(parent.fqn) = lower(%s) THEN 1
                            ELSE 2
                          END,
                          child.file_path, child.start_line
                        LIMIT 50
                        """,
                        (
                            repo_id,
                            commit_hash,
                            token,
                            token,
                            like_g,
                            like_g,
                            token,
                            token,
                        ),
                    )
                    return finish(cur.fetchall())
                if intent == "list_symbols" and token.strip():
                    needle_g = token.strip().replace("\\", "/")
                    nlike_g = f"%{needle_g}%"
                    cur.execute(
                        """
                        SELECT id, type, name, fqn, file_path, start_line, end_line,
                               COALESCE(signature, ''), COALESCE(raw_text, '')
                        FROM kg_nodes
                        WHERE repo_id=%s AND commit_hash=%s
                          AND type <> 'file'
                          AND (lower(file_path) LIKE lower(%s) OR lower(fqn) LIKE lower(%s))
                        ORDER BY file_path, type, name
                        LIMIT 100
                        """,
                        (repo_id, commit_hash, nlike_g, nlike_g),
                    )
                    return finish(cur.fetchall())

                if not schema_uses_pgvector():
                    cur.execute(
                        """
                        SELECT id, type, name, fqn, file_path, start_line, end_line,
                               COALESCE(signature, ''), COALESCE(raw_text, '')
                        FROM kg_nodes
                        WHERE repo_id=%s AND commit_hash=%s
                          AND (lower(fqn) = lower(%s) OR lower(name) = lower(%s)
                               OR lower(fqn) LIKE lower(%s) OR lower(name) LIKE lower(%s)
                               OR lower(file_path) LIKE lower(%s))
                        ORDER BY
                          CASE
                            WHEN lower(name) = lower(%s) THEN 0
                            WHEN lower(fqn) = lower(%s) THEN 1
                            WHEN lower(fqn) LIKE lower(%s) THEN 2
                            ELSE 3
                          END,
                          type, name
                        LIMIT 50
                        """,
                        (
                            repo_id,
                            commit_hash,
                            token,
                            token,
                            like_g,
                            like_g,
                            like_g,
                            token,
                            token,
                            f"{token}%",
                        ),
                    )
                    return finish(cur.fetchall())

                qvec = embedding_literal(query)
                cur.execute(
                    """
                    SELECT id, type, name, fqn, file_path, start_line, end_line,
                           embedding <=> %s::vector AS dist
                    FROM kg_nodes
                    WHERE repo_id=%s AND commit_hash=%s AND embedding IS NOT NULL
                    ORDER BY embedding <=> %s::vector
                    LIMIT %s
                    """,
                    (qvec, repo_id, commit_hash, qvec, VECTOR_TOP_K),
                )
                raw = cur.fetchall()
                if raw:
                    sem = []
                    rows = []
                    for r in raw:
                        rows.append(r[:7])
                        sem.append(
                            {
                                "id": r[0],
                                "type": r[1],
                                "name": r[2],
                                "fqn": r[3],
                                "file_path": r[4],
                                "start_line": r[5],
                                "end_line": r[6],
                                "distance": float(r[7]) if r[7] is not None else None,
                                "source": "vector",
                            }
                        )
                    return finish(rows, semantic_results=sem)
                cur.execute(
                    """
                    SELECT id, type, name, fqn, file_path, start_line, end_line
                    FROM kg_nodes
                    WHERE repo_id=%s AND commit_hash=%s
                      AND (lower(fqn) LIKE lower(%s) OR lower(name) LIKE lower(%s) OR lower(file_path) LIKE lower(%s))
                    ORDER BY type, name
                    LIMIT 50
                    """,
                    (repo_id, commit_hash, f"%{token}%", f"%{token}%", f"%{token}%"),
                )
                return finish(cur.fetchall())
    finally:
        conn.close()
