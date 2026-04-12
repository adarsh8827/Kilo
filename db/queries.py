from __future__ import annotations

from typing import Any

from db.connection import get_conn
from db.schema import schema_uses_pgvector

_SQL_UPSERT_VEC = """
INSERT INTO kg_nodes(
    repo_id, commit_hash, language, type, name, fqn, file_path,
    start_line, end_line, signature, doc, raw_text, summary, layer, embedding
) VALUES (%(repo_id)s, %(commit_hash)s, %(language)s, %(type)s, %(name)s, %(fqn)s, %(file_path)s,
          %(start_line)s, %(end_line)s, %(signature)s, %(doc)s, %(raw_text)s, %(summary)s, %(layer)s,
          CAST(%(embedding)s AS vector))
ON CONFLICT (repo_id, commit_hash, fqn)
DO UPDATE SET
  language=EXCLUDED.language,
  type=EXCLUDED.type,
  name=EXCLUDED.name,
  file_path=EXCLUDED.file_path,
  start_line=EXCLUDED.start_line,
  end_line=EXCLUDED.end_line,
  signature=EXCLUDED.signature,
  doc=EXCLUDED.doc,
  raw_text=EXCLUDED.raw_text,
  summary=EXCLUDED.summary,
  layer=EXCLUDED.layer,
  embedding=EXCLUDED.embedding,
  updated_at=now()
"""

_SQL_UPSERT_ARR = """
INSERT INTO kg_nodes(
    repo_id, commit_hash, language, type, name, fqn, file_path,
    start_line, end_line, signature, doc, raw_text, summary, layer, embedding
) VALUES (%(repo_id)s, %(commit_hash)s, %(language)s, %(type)s, %(name)s, %(fqn)s, %(file_path)s,
          %(start_line)s, %(end_line)s, %(signature)s, %(doc)s, %(raw_text)s, %(summary)s, %(layer)s, %(embedding)s)
ON CONFLICT (repo_id, commit_hash, fqn)
DO UPDATE SET
  language=EXCLUDED.language,
  type=EXCLUDED.type,
  name=EXCLUDED.name,
  file_path=EXCLUDED.file_path,
  start_line=EXCLUDED.start_line,
  end_line=EXCLUDED.end_line,
  signature=EXCLUDED.signature,
  doc=EXCLUDED.doc,
  raw_text=EXCLUDED.raw_text,
  summary=EXCLUDED.summary,
  layer=EXCLUDED.layer,
  embedding=EXCLUDED.embedding,
  updated_at=now()
"""


def _row_for_upsert(r: dict[str, Any]) -> dict[str, Any]:
    row = dict(r)
    emb = row.get("embedding")
    if emb is None:
        return row
    if isinstance(emb, list):
        if schema_uses_pgvector():
            row["embedding"] = "[" + ",".join(f"{float(v):.6f}" for v in emb) + "]"
        else:
            row["embedding"] = [float(v) for v in emb]
    return row


def upsert_nodes(rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    sql = _SQL_UPSERT_VEC if schema_uses_pgvector() else _SQL_UPSERT_ARR
    conn = get_conn()
    with conn:
        with conn.cursor() as cur:
            for r in rows:
                cur.execute(sql, _row_for_upsert(r))
    conn.close()


def resolve_node_ids(repo_id: str, commit_hash: str, fqns: list[str]) -> dict[str, int]:
    if not fqns:
        return {}
    conn = get_conn()
    out: dict[str, int] = {}
    with conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, fqn FROM kg_nodes WHERE repo_id=%s AND commit_hash=%s AND fqn = ANY(%s)",
                (repo_id, commit_hash, fqns),
            )
            for nid, fqn in cur.fetchall():
                out[str(fqn)] = int(nid)
    conn.close()
    return out


def replace_edges(repo_id: str, commit_hash: str, file_path: str, edges: list[dict[str, Any]]) -> None:
    conn = get_conn()
    with conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM kg_edges WHERE repo_id=%s AND commit_hash=%s AND file_path=%s",
                (repo_id, commit_hash, file_path),
            )
            for e in edges:
                cur.execute(
                    """
                    INSERT INTO kg_edges(repo_id, commit_hash, src_id, dst_id, rel_type, file_path, line_no, metadata_json)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (
                        repo_id,
                        commit_hash,
                        e.get("src_id"),
                        e.get("dst_id"),
                        e.get("rel_type"),
                        file_path,
                        e.get("line_no"),
                        e.get("metadata_json"),
                    ),
                )
    conn.close()


def log_ingest(row: dict[str, Any]) -> None:
    conn = get_conn()
    with conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO ingest_log(repo_id, commit_hash, file_path, language, status, skip_reason, checksum, duration_ms)
                VALUES (%(repo_id)s,%(commit_hash)s,%(file_path)s,%(language)s,%(status)s,%(skip_reason)s,%(checksum)s,%(duration_ms)s)
                ON CONFLICT (repo_id, commit_hash, file_path)
                DO UPDATE SET
                    language=EXCLUDED.language,
                    status=EXCLUDED.status,
                    skip_reason=EXCLUDED.skip_reason,
                    checksum=EXCLUDED.checksum,
                    parsed_at=now(),
                    duration_ms=EXCLUDED.duration_ms
                """,
                row,
            )
    conn.close()


def get_existing_checksums(repo_id: str, commit_hash: str) -> dict[str, str]:
    conn = get_conn()
    out: dict[str, str] = {}
    with conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT file_path, checksum
                FROM ingest_log
                WHERE repo_id=%s AND commit_hash=%s
                """,
                (repo_id, commit_hash),
            )
            for path, checksum in cur.fetchall():
                out[str(path)] = str(checksum or "")
    conn.close()
    return out


def purge_file_scope(repo_id: str, commit_hash: str, file_paths: list[str]) -> None:
    if not file_paths:
        return
    conn = get_conn()
    with conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                DELETE FROM kg_edges
                WHERE repo_id=%s AND commit_hash=%s AND file_path = ANY(%s)
                """,
                (repo_id, commit_hash, file_paths),
            )
            cur.execute(
                """
                DELETE FROM kg_nodes
                WHERE repo_id=%s AND commit_hash=%s AND file_path = ANY(%s)
                """,
                (repo_id, commit_hash, file_paths),
            )
    conn.close()
