"""Optional integration: set CODEGRAPH_INTEGRATION_POSTGRES=1 and valid POSTGRES_DSN / scope."""
from __future__ import annotations

import os

import pytest

pytestmark = pytest.mark.skipif(
    os.environ.get("CODEGRAPH_INTEGRATION_POSTGRES", "").lower() not in ("1", "true", "yes"),
    reason="Set CODEGRAPH_INTEGRATION_POSTGRES=1 and POSTGRES_DSN to run",
)


def test_run_query_hits_db_smoke() -> None:
    from main import run_query

    repo = os.environ.get("CODEGRAPH_TEST_REPO_ID", "local")
    commit = os.environ.get("CODEGRAPH_TEST_COMMIT_HASH", "HEAD")
    out = run_query("where is router_node defined", repo, commit, mode="cpu_first", use_llm=False)
    assert out.get("route_taken") in ("kg_only", "kg_plus_llm")
    assert "metrics" in out
