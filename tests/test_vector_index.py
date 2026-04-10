from pathlib import Path

from codegraph.vector_index import build_java_chunk_index


def test_build_tfidf_index_smoke():
    root = Path(__file__).parent / "fixtures" / "sample_java"
    idx = build_java_chunk_index(root, "sample_test", chunk_size=500, chunk_overlap=50)
    assert len(idx.chunks) >= 1
    hits = idx.search("Hello class", top_k=3)
    assert isinstance(hits, list)
