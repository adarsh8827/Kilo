from __future__ import annotations

from pathlib import Path
from typing import Any

from nodes.embeddings import embedding_vector
from nodes.extractors import get_extractor, language_for_path, parse_with_registry
from state import DEFAULT_REPO_ID


def ast_builder_node(state: dict[str, Any]) -> dict[str, Any]:
    repo_id = state.get("repo_id", DEFAULT_REPO_ID)
    commit_hash = state.get("commit_hash", "HEAD")
    file_map: dict[str, str] = state.get("file_map", {})
    extracted_nodes: list[dict[str, Any]] = []
    extracted_edges: list[dict[str, Any]] = []
    ingest_records: list[dict[str, Any]] = []

    for rel_path, source in file_map.items():
        lang = language_for_path(rel_path)
        if not lang:
            ingest_records.append(
                {
                    "repo_id": repo_id,
                    "commit_hash": commit_hash,
                    "file_path": rel_path,
                    "language": "",
                    "status": "skipped",
                    "skip_reason": "unsupported_extension",
                }
            )
            continue

        tree = parse_with_registry(source, lang)
        embedded = rel_path.endswith(".tsx") or rel_path.endswith(".jsx")
        extractor = get_extractor(lang)
        if extractor is None:
            ingest_records.append(
                {
                    "repo_id": repo_id,
                    "commit_hash": commit_hash,
                    "file_path": rel_path,
                    "language": lang,
                    "status": "skipped",
                    "skip_reason": "missing_extractor",
                }
            )
            continue

        result = extractor(tree, source, rel_path, repo_id, commit_hash)
        for node in result.nodes:
            if node.get("embedding") is None:
                text = " ".join(
                    str(node.get(k) or "")
                    for k in ("signature", "raw_text", "summary", "name", "fqn")
                ).strip()
                node["embedding"] = embedding_vector(text)
        extracted_nodes.extend(result.nodes)
        extracted_edges.extend(result.edges)
        ingest_records.append(
            {
                "repo_id": repo_id,
                "commit_hash": commit_hash,
                "file_path": rel_path,
                "language": lang,
                "status": "parsed",
                "skip_reason": "",
                "embedded_mode": "tsx_jsx" if embedded else "",
            }
        )

    return {
        "extracted_nodes": extracted_nodes,
        "extracted_edges": extracted_edges,
        "ingest_records": ingest_records,
    }
