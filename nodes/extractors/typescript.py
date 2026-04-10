from __future__ import annotations

from nodes.extractors.base import ExtractResult, generic_tree_sitter_extract


def extract_symbols(tree, source: str, rel_path: str, repo_id: str, commit_hash: str) -> ExtractResult:
    return generic_tree_sitter_extract(
        language="typescript",
        tree=tree,
        source=source,
        rel_path=rel_path,
        repo_id=repo_id,
        commit_hash=commit_hash,
    )
