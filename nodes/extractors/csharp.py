from __future__ import annotations

from nodes.extractors.base import ExtractResult, default_extract_symbols


def extract_symbols(tree, source: str, rel_path: str, repo_id: str, commit_hash: str) -> ExtractResult:
    return default_extract_symbols(
        language="csharp",
        source=source,
        rel_path=rel_path,
        repo_id=repo_id,
        commit_hash=commit_hash,
    )
