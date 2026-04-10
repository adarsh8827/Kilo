from nodes.extractors import language_for_path


def test_language_mapping_wave1():
    assert language_for_path("a.py") == "python"
    assert language_for_path("a.tsx") == "typescript"
    assert language_for_path("a.java") == "java"
    assert language_for_path("a.unknown") is None
