import pytest

from codegraph.config import Settings, LlmProvider
from codegraph.router import route_query


class DummyGraph:
    def find_dead_code(self, repo_id: str, limit: int = 50):
        return [{"fqn": "a.B.m", "name": "m", "id": "1"}]

    def find_symbol(self, repo_id: str, needle: str, limit: int = 25):
        return [{"kind": "Method", "fqn": "x.Y.z", "name": "z", "path": None, "id": "2"}]

    def get_callers(self, repo_id: str, method_fqn: str, limit: int = 100):
        return [{"fqn": "p.Q.r", "name": "r", "id": "3"}]

    def get_callees(self, repo_id: str, method_fqn: str, limit: int = 200):
        return [{"fqn": "a.b.c", "name": "c", "id": "4"}]

    def get_dependents(self, repo_id: str, method_fqn: str, depth: int = 4):
        return [{"fqn": "d.e.f", "name": "f", "min_hops": 1}]

    def get_call_tree(self, repo_id: str, method_fqn: str, depth: int = 3):
        return [{"root": method_fqn, "callee": "x", "hops": 1}]


@pytest.mark.asyncio
async def test_cpu_first_callers():
    settings = Settings(llm_provider=LlmProvider.NONE)
    resp, ev = await route_query(
        settings,
        DummyGraph(),  # type: ignore[arg-type]
        question="who calls com.foo.Bar.baz",
        mode="cpu_first",
        repo_id="r1",
        symbol_hint="com.foo.Bar.baz",
        file_hint=None,
        use_llm=False,
    )
    assert "Callers" in resp.answer
    assert ev.mode == "cpu_first"
    assert ev.gpu_used is False


@pytest.mark.asyncio
async def test_gpu_first_without_llm():
    settings = Settings(llm_provider=LlmProvider.NONE)
    resp, ev = await route_query(
        settings,
        DummyGraph(),  # type: ignore[arg-type]
        question="explain this bug",
        mode="gpu_first",
        repo_id="r1",
        symbol_hint=None,
        file_hint=None,
        use_llm=False,
    )
    assert "no llm provider" in resp.answer.lower()
    assert ev.mode == "gpu_first"
