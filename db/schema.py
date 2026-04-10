from __future__ import annotations

from db.connection import get_conn

SCHEMA_SQL = """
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
    embedding VECTOR(384),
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


def init_schema() -> None:
    conn = get_conn()
    with conn:
        with conn.cursor() as cur:
            cur.execute(SCHEMA_SQL)
            cur.execute(
                """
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
            )
            # Optional HNSW (pgvector 0.5+): use one primary ANN index in production—drop IVFFlat if HNSW is used.
            cur.execute(
                """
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
            )
    conn.close()


if __name__ == "__main__":
    init_schema()
