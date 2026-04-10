from pathlib import Path

from codegraph.indexer.java_indexer import _iter_method_invocations
import javalang


def test_method_invocations_extracted():
    src = Path(__file__).parent / "fixtures" / "sample_java" / "src" / "main" / "java" / "com" / "example" / "Hello.java"
    text = src.read_text(encoding="utf-8")
    tree = javalang.parse.parse(text)
    m = tree.types[0].methods[0]
    invs = _iter_method_invocations(m)
    names = {n.member for n in invs if n.member}
    assert "greet" in names
    assert "println" in names
