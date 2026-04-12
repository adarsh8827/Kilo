"""coalesce_query_repo_scope: API/CLI empty repo or commit must not become SQL ''."""
from __future__ import annotations

import pytest

from state import DEFAULT_COMMIT_HASH, DEFAULT_REPO_ID, coalesce_query_repo_scope


@pytest.mark.parametrize(
    ("repo_id", "commit_hash", "expect_r", "expect_c"),
    [
        (None, None, DEFAULT_REPO_ID, DEFAULT_COMMIT_HASH),
        ("", "", DEFAULT_REPO_ID, DEFAULT_COMMIT_HASH),
        ("  ", "  ", DEFAULT_REPO_ID, DEFAULT_COMMIT_HASH),
        ("myrepo", "", "myrepo", DEFAULT_COMMIT_HASH),
        ("", "abc123", DEFAULT_REPO_ID, "abc123"),
        ("  CodeGraphh  ", "  HEAD  ", "CodeGraphh", "HEAD"),
    ],
)
def test_coalesce_query_repo_scope(repo_id, commit_hash, expect_r, expect_c):
    r, c = coalesce_query_repo_scope(repo_id, commit_hash)
    assert r == expect_r
    assert c == expect_c
