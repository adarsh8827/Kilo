from __future__ import annotations

import logging
from typing import Any

import psycopg2

from config import get_settings
from db.connection import get_conn

logger = logging.getLogger(__name__)


def build_schema_sql_pgvector(vector_dim: int) -> str:
    """DDL for kg_* tables with ``embedding VECTOR(vector_dim)`` (must match ``Settings.embed_dim``)."""
    d = int(vector_dim)
    if d < 64 or d > 4096:
        raise ValueError(f"vector_dim out of range: {d}")
    return f"""
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS kg_nodes (
    id BIGSERIAL PRIMARY KEY,
    repo_id TEXT NOT NULL,
    commit_hash TEXT NOT NULL,
    language TEXT NOT NULL,
    type TEXT NOT NULL,
    name TEXT NOT NULL,
    fqn TEXT NOT NULL,
    file_path TEXT NOT NULL,
    start_line INT,
    end_line INT,
    signature TEXT,
    doc TEXT,
    raw_text TEXT,
    summary TEXT,
    layer TEXT,
    embedding VECTOR({d}),
    created_at TIMESTAMPTZ DEFAULT now(),
    updated_at TIMESTAMPTZ DEFAULT now(),
    UNIQUE (repo_id, commit_hash, fqn)
);

CREATE TABLE IF NOT EXISTS kg_edges (
    id BIGSERIAL PRIMARY KEY,
    repo_id TEXT NOT NULL,
    commit_hash TEXT NOT NULL,
    src_id BIGINT REFERENCES kg_nodes(id) ON DELETE CASCADE,
    dst_id BIGINT REFERENCES kg_nodes(id) ON DELETE CASCADE,
    rel_type TEXT NOT NULL,
    file_path TEXT,
    line_no INT,
    metadata_json JSONB,
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS ingest_log (
    id BIGSERIAL PRIMARY KEY,
    repo_id TEXT NOT NULL,
    commit_hash TEXT NOT NULL,
    file_path TEXT NOT NULL,
    language TEXT,
    status TEXT NOT NULL,
    skip_reason TEXT,
    checksum TEXT,
    parsed_at TIMESTAMPTZ DEFAULT now(),
    duration_ms INT,
    UNIQUE (repo_id, commit_hash, file_path)
);

CREATE INDEX IF NOT EXISTS idx_nodes_repo_commit_fqn ON kg_nodes(repo_id, commit_hash, fqn);
CREATE INDEX IF NOT EXISTS idx_nodes_repo_commit_file ON kg_nodes(repo_id, commit_hash, file_path);
CREATE INDEX IF NOT EXISTS idx_nodes_repo_commit_type_name ON kg_nodes(repo_id, commit_hash, type, name);
CREATE INDEX IF NOT EXISTS idx_edges_src ON kg_edges(src_id);
CREATE INDEX IF NOT EXISTS idx_edges_dst ON kg_edges(dst_id);
"""

# Same graph tables without pgvector (variable-length float8[] embeddings; no ANN index).
SCHEMA_SQL_NO_PGVECTOR = """
CREATE TABLE IF NOT EXISTS kg_nodes (
    id BIGSERIAL PRIMARY KEY,
    repo_id TEXT NOT NULL,
    commit_hash TEXT NOT NULL,
    language TEXT NOT NULL,
    type TEXT NOT NULL,
    name TEXT NOT NULL,
    fqn TEXT NOT NULL,
    file_path TEXT NOT NULL,
    start_line INT,
    end_line INT,
    signature TEXT,
    doc TEXT,
    raw_text TEXT,
    summary TEXT,
    layer TEXT,
    embedding DOUBLE PRECISION[],
    created_at TIMESTAMPTZ DEFAULT now(),
    updated_at TIMESTAMPTZ DEFAULT now(),
    UNIQUE (repo_id, commit_hash, fqn)
);

CREATE TABLE IF NOT EXISTS kg_edges (
    id BIGSERIAL PRIMARY KEY,
    repo_id TEXT NOT NULL,
    commit_hash TEXT NOT NULL,
    src_id BIGINT REFERENCES kg_nodes(id) ON DELETE CASCADE,
    dst_id BIGINT REFERENCES kg_nodes(id) ON DELETE CASCADE,
    rel_type TEXT NOT NULL,
    file_path TEXT,
    line_no INT,
    metadata_json JSONB,
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS ingest_log (
    id BIGSERIAL PRIMARY KEY,
    repo_id TEXT NOT NULL,
    commit_hash TEXT NOT NULL,
    file_path TEXT NOT NULL,
    language TEXT,
    status TEXT NOT NULL,
    skip_reason TEXT,
    checksum TEXT,
    parsed_at TIMESTAMPTZ DEFAULT now(),
    duration_ms INT,
    UNIQUE (repo_id, commit_hash, file_path)
);

CREATE INDEX IF NOT EXISTS idx_nodes_repo_commit_fqn ON kg_nodes(repo_id, commit_hash, fqn);
CREATE INDEX IF NOT EXISTS idx_nodes_repo_commit_file ON kg_nodes(repo_id, commit_hash, file_path);
CREATE INDEX IF NOT EXISTS idx_nodes_repo_commit_type_name ON kg_nodes(repo_id, commit_hash, type, name);
CREATE INDEX IF NOT EXISTS idx_edges_src ON kg_edges(src_id);
CREATE INDEX IF NOT EXISTS idx_edges_dst ON kg_edges(dst_id);
"""

_INDEX_SQL = """
DO $$
BEGIN
    BEGIN
        CREATE INDEX IF NOT EXISTS idx_nodes_embedding_ivfflat
        ON kg_nodes USING ivfflat (embedding vector_cosine_ops) WITH (lists = 100);
    EXCEPTION WHEN undefined_object THEN
        NULL;
    END;
END $$;
"""

_HNSW_SQL = """
DO $$
BEGIN
    BEGIN
        CREATE INDEX IF NOT EXISTS idx_nodes_embedding_hnsw
        ON kg_nodes USING hnsw (embedding vector_cosine_ops)
        WITH (m = 16, ef_construction = 64);
    EXCEPTION
        WHEN undefined_object THEN
            NULL;
        WHEN OTHERS THEN
            NULL;
    END;
END $$;
"""

# None = not yet probed; set after init_schema or first probe.
_schema_uses_pgvector: bool | None = None


def _probe_pgvector_column() -> bool:
    try:
        conn = get_conn()
        try:
            with conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT c.udt_name
                        FROM information_schema.columns c
                        WHERE c.table_schema = 'public'
                          AND c.table_name = 'kg_nodes'
                          AND c.column_name = 'embedding'
                        """
                    )
                    row = cur.fetchone()
        finally:
            conn.close()
        if not row:
            return True
        return str(row[0]).lower() == "vector"
    except Exception:  # noqa: BLE001
        return True


def schema_uses_pgvector() -> bool:
    global _schema_uses_pgvector  # noqa: PLW0603
    if _schema_uses_pgvector is None:
        _schema_uses_pgvector = _probe_pgvector_column()
    return _schema_uses_pgvector


def reset_schema_pgvector_cache() -> None:
    """Test hook: force re-probe on next schema_uses_pgvector()."""
    global _schema_uses_pgvector  # noqa: PLW0603
    _schema_uses_pgvector = None


def _apply_vector_indexes(cur: Any) -> None:
    cur.execute(_INDEX_SQL)
    cur.execute(_HNSW_SQL)


def _init_without_pgvector() -> None:
    global _schema_uses_pgvector  # noqa: PLW0603
    conn = get_conn()
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(SCHEMA_SQL_NO_PGVECTOR)
        logger.warning(
            "Initialized KG schema without pgvector (embedding = double precision[]). "
            "vector_rag/hybrid use LIKE fallback until you install pgvector and migrate."
        )
    finally:
        conn.close()
    _schema_uses_pgvector = False


def init_schema() -> None:
    """
    Create extensions, tables, and optional ANN indexes.
    If pgvector is unavailable or PGVECTOR_ENABLED=false, creates float8[] embeddings instead.

    With pgvector, ``kg_nodes.embedding`` is ``VECTOR(Settings.embed_dim)`` (env ``EMBED_DIM``,
    default 384). ``CREATE TABLE IF NOT EXISTS`` does not alter an existing column type; to
    change width on a populated DB, migrate (or new database + ``init_schema`` + re-ingest).
    """
    global _schema_uses_pgvector  # noqa: PLW0603
    settings = get_settings()
    conn = get_conn()
    if not settings.pgvector_enabled:
        conn.close()
        _init_without_pgvector()
        return

    dim = int(settings.embed_dim)
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(build_schema_sql_pgvector(dim))
                _apply_vector_indexes(cur)
        conn.close()
        _schema_uses_pgvector = True
        logger.info("KG schema ready (pgvector VECTOR(%s)).", dim)
    except psycopg2.Error as e:
        conn.close()
        logger.warning("pgvector schema failed (%s); falling back to schema without vector type.", e)
        _init_without_pgvector()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    init_schema()
