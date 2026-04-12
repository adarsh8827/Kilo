from __future__ import annotations

from typing import Any

from db import queries
from state import DEFAULT_REPO_ID


def kg_writer_node(state: dict[str, Any]) -> dict[str, Any]:
    nodes = state.get("extracted_nodes", [])
    edges = state.get("extracted_edges", [])
    ingest_records = state.get("ingest_records", [])
    checksums = state.get("checksums", {})
    repo_id = state.get("repo_id", DEFAULT_REPO_ID)
    commit_hash = state.get("commit_hash", "HEAD")

    existing = queries.get_existing_checksums(repo_id, commit_hash)
    current = set(checksums.keys())
    stale = [p for p in existing.keys() if p not in current]
    if stale:
        queries.purge_file_scope(repo_id, commit_hash, stale)

    changed_files = [p for p, checksum in checksums.items() if existing.get(p) != checksum]
    if changed_files:
        queries.purge_file_scope(repo_id, commit_hash, changed_files)

    queries.upsert_nodes(nodes)
    node_ids = queries.resolve_node_ids(repo_id, commit_hash, [n["fqn"] for n in nodes if n.get("fqn")])

    edges_by_file: dict[str, list[dict[str, Any]]] = {}
    # POC: skip edges when src/dst FQNs are missing from node_ids (unresolved this ingest).
    # Improving resolution requires extractor/heuristic work and re-ingest — not a DB schema change.
    for edge in edges:
        src_fqn = edge.get("src_fqn")
        dst_fqn = edge.get("dst_fqn")
        if src_fqn not in node_ids or dst_fqn not in node_ids:
            continue
        rec = {
            "src_id": node_ids[src_fqn],
            "dst_id": node_ids[dst_fqn],
            "rel_type": edge.get("rel_type", "REFERENCES"),
            "line_no": edge.get("line_no"),
            "metadata_json": edge.get("metadata_json"),
        }
        edges_by_file.setdefault(edge.get("file_path", ""), []).append(rec)

    for file_path, batch in edges_by_file.items():
        queries.replace_edges(repo_id, commit_hash, file_path, batch)

    for rec in ingest_records:
        rec["checksum"] = checksums.get(rec.get("file_path", ""), "")
        rec["duration_ms"] = rec.get("duration_ms", 0)
        queries.log_ingest(rec)

    return {
        "kg_write_count": len(nodes),
        "kg_edge_count": sum(len(v) for v in edges_by_file.values()),
        "incremental_changed_files": len(changed_files),
        "incremental_deleted_files": len(stale),
    }
