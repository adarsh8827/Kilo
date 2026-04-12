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
    out.update(extra)
    return out


def _extract_token(query: str) -> str:
    m = re.search(
        r"(?:where is|who calls|callees? of|definition of|what imports|who imports|imports of)\s+([A-Za-z_][\w\.]*)",
        query,
        re.I,
    )
    if m:
        return m.group(1)
    return query.strip() or ""


def kg_retriever_node(state: dict) -> dict:
    repo_id = state.get("repo_id", DEFAULT_REPO_ID)
    commit_hash = state.get("commit_hash", "HEAD")
    mode = (state.get("mode") or "cpu_first").strip()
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

    token = _extract_token(query)
    if not token:
        token = query
    lower = query.lower()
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
                    if intent == "callers" or "who calls" in lower or "callers of" in lower:
                        cur.execute(
                            """
                            SELECT s.id, s.type, s.name, s.fqn, s.file_path, s.start_line, s.end_line
                            FROM kg_edges e
                            JOIN kg_nodes s ON e.src_id = s.id
                            JOIN kg_nodes d ON e.dst_id = d.id
                            WHERE e.repo_id=%s AND e.commit_hash=%s
                              AND e.rel_type='CALLS'
                              AND (lower(d.name) LIKE lower(%s) OR lower(d.fqn) LIKE lower(%s))
                            ORDER BY s.file_path, s.start_line
                            LIMIT 50
                            """,
                            (repo_id, commit_hash, f"%{token}%", f"%{token}%"),
                        )
                        return finish(cur.fetchall())
                    if intent == "callees" or "callees of" in lower or "calls from" in lower:
                        cur.execute(
                            """
                            SELECT d.id, d.type, d.name, d.fqn, d.file_path, d.start_line, d.end_line
                            FROM kg_edges e
                            JOIN kg_nodes s ON e.src_id = s.id
                            JOIN kg_nodes d ON e.dst_id = d.id
                            WHERE e.repo_id=%s AND e.commit_hash=%s
                              AND e.rel_type='CALLS'
                              AND (lower(s.name) LIKE lower(%s) OR lower(s.fqn) LIKE lower(%s))
                            ORDER BY d.file_path, d.start_line
                            LIMIT 50
                            """,
                            (repo_id, commit_hash, f"%{token}%", f"%{token}%"),
                        )
                        return finish(cur.fetchall())
                    if intent == "imports":
                        cur.execute(
                            """
                            SELECT DISTINCT s.id, s.type, s.name, s.fqn, s.file_path, s.start_line, s.end_line
                            FROM kg_edges e
                            JOIN kg_nodes s ON e.src_id = s.id
                            JOIN kg_nodes d ON e.dst_id = d.id
                            WHERE e.repo_id=%s AND e.commit_hash=%s
                              AND e.rel_type='IMPORTS'
                              AND (lower(d.name) LIKE lower(%s) OR lower(d.fqn) LIKE lower(%s)
                                   OR lower(s.name) LIKE lower(%s) OR lower(s.fqn) LIKE lower(%s))
                            ORDER BY s.file_path, s.start_line
                            LIMIT 50
                            """,
                            (
                                repo_id,
                                commit_hash,
                                f"%{token}%",
                                f"%{token}%",
                                f"%{token}%",
                                f"%{token}%",
                            ),
                        )
                        return finish(cur.fetchall())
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
                              AND e.rel_type IN ('CALLS','IMPORTS','CONTAINS')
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
                if intent == "callers" or "who calls" in lower or "callers of" in lower:
                    cur.execute(
                        """
                        SELECT s.id, s.type, s.name, s.fqn, s.file_path, s.start_line, s.end_line
                        FROM kg_edges e
                        JOIN kg_nodes s ON e.src_id = s.id
                        JOIN kg_nodes d ON e.dst_id = d.id
                        WHERE e.repo_id=%s AND e.commit_hash=%s
                          AND e.rel_type='CALLS'
                          AND (lower(d.name) LIKE lower(%s) OR lower(d.fqn) LIKE lower(%s))
                        ORDER BY s.file_path, s.start_line
                        LIMIT 50
                        """,
                        (repo_id, commit_hash, f"%{token}%", f"%{token}%"),
                    )
                    return finish(cur.fetchall())
                if intent == "callees" or "callees of" in lower or "calls from" in lower:
                    cur.execute(
                        """
                        SELECT d.id, d.type, d.name, d.fqn, d.file_path, d.start_line, d.end_line
                        FROM kg_edges e
                        JOIN kg_nodes s ON e.src_id = s.id
                        JOIN kg_nodes d ON e.dst_id = d.id
                        WHERE e.repo_id=%s AND e.commit_hash=%s
                          AND e.rel_type='CALLS'
                          AND (lower(s.name) LIKE lower(%s) OR lower(s.fqn) LIKE lower(%s))
                        ORDER BY d.file_path, d.start_line
                        LIMIT 50
                        """,
                        (repo_id, commit_hash, f"%{token}%", f"%{token}%"),
                    )
                    return finish(cur.fetchall())
                if intent == "imports":
                    cur.execute(
                        """
                        SELECT DISTINCT s.id, s.type, s.name, s.fqn, s.file_path, s.start_line, s.end_line
                        FROM kg_edges e
                        JOIN kg_nodes s ON e.src_id = s.id
                        JOIN kg_nodes d ON e.dst_id = d.id
                        WHERE e.repo_id=%s AND e.commit_hash=%s
                          AND e.rel_type='IMPORTS'
                          AND (lower(d.name) LIKE lower(%s) OR lower(d.fqn) LIKE lower(%s)
                               OR lower(s.name) LIKE lower(%s) OR lower(s.fqn) LIKE lower(%s))
                        ORDER BY s.file_path, s.start_line
                        LIMIT 50
                        """,
                        (
                            repo_id,
                            commit_hash,
                            f"%{token}%",
                            f"%{token}%",
                            f"%{token}%",
                            f"%{token}%",
                        ),
                    )
                    return finish(cur.fetchall())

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
    finally:
        conn.close()
