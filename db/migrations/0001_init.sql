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
