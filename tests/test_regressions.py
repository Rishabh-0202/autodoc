"""Regression tests for chunk IDs, metadata handling, filters and idempotent indexing."""

import numpy as np

from autodoc.parsing.chunker import CodeChunker
from autodoc.parsing.parser import CodeParser
from autodoc.vectorstore.store import VectorStore

SOURCE = '''import os

def dup(): return 1
def dup(): return 2

def outer():
    def inner(): pass

class C:
    def m(self):
        return 1
'''


def _chunks(tmp_path):
    f = tmp_path / "a.py"
    f.write_text(SOURCE, encoding="utf-8")
    parser = CodeParser(languages=["python"])
    return CodeChunker(parser=parser).chunk_file(parser.parse(f))


def test_chunk_ids_are_unique_and_methods_not_duplicated(tmp_path):
    chunks = _chunks(tmp_path)
    ids = [c.id for c in chunks]
    assert len(ids) == len(set(ids))
    funcs = [c.name for c in chunks if c.chunk_type == "function"]
    assert sorted(funcs) == ["dup", "dup", "outer"]  # no `inner`, no method `m`


def test_store_handles_list_metadata_reindex_and_multi_filter(tmp_path):
    chunks = _chunks(tmp_path)
    store = VectorStore(persist_dir=str(tmp_path / "chroma"), collection_name="test_col")
    emb = np.random.default_rng(0).random((len(chunks), 8)).astype("float32")

    store.add_chunks(chunks, emb)
    store.add_chunks(chunks, emb)  # re-index must not fail or duplicate
    assert store.count() == len(chunks)

    hits = store.query(emb[0], top_k=10, filter_dict={"language": "python", "chunk_type": "function"})
    assert hits and all(h["metadata"]["chunk_type"] == "function" for h in hits)


def test_where_builder():
    build = VectorStore._build_where
    assert build(None) is None and build({}) is None
    assert build({"a": 1}) == {"a": 1}
    assert build({"a": 1, "b": 2}) == {"$and": [{"a": 1}, {"b": 2}]}


def test_reindex_replaces_stale_chunks(tmp_path, monkeypatch):
    import importlib.util
    import sys
    import types

    # The pipeline imports the embedding/LLM libraries; stub them if not installed.
    for name, attrs in {
        "sentence_transformers": ["SentenceTransformer"],
        "onnxruntime_genai": ["Model", "Tokenizer", "GeneratorParams", "Generator"],
    }.items():
        if importlib.util.find_spec(name) is None:
            mod = types.ModuleType(name)
            for attr in attrs:
                setattr(mod, attr, object)
            monkeypatch.setitem(sys.modules, name, mod)

    from autodoc.rag.pipeline import RAGPipeline

    class FakeEmbedder:
        def embed_chunks(self, chunks):
            return np.ones((len(chunks), 8), dtype="float32")

    src = tmp_path / "src"
    src.mkdir()
    f = src / "a.py"
    f.write_text("def a(): pass\ndef b(): pass\n", encoding="utf-8")
    store = VectorStore(persist_dir=str(tmp_path / "chroma"), collection_name="stale_test")
    pipe = RAGPipeline(model=object(), embedder=FakeEmbedder(), vector_store=store,
                       parser=CodeParser(languages=["python"]))
    assert pipe.index_codebase(src) == 2

    f.write_text("\n\n# moved\ndef a(): pass\n", encoding="utf-8")  # b deleted, a moved
    pipe.index_codebase(src)
    names = sorted(m["name"] for m in store.collection.get()["metadatas"])
    assert names == ["a"]

    pipe.index_codebase(src)  # same dir again
    assert store.count() == 1


def test_large_chunks_are_split_with_overlap(tmp_path):
    body = "\n".join(f"    x{i} = {i}  # some padding text here" for i in range(200))
    f = tmp_path / "big.py"
    f.write_text(f"def big():\n{body}\n", encoding="utf-8")
    parser = CodeParser(languages=["python"])
    chunker = CodeChunker(chunk_size=128, chunk_overlap=16, parser=parser)
    parts = chunker.chunk_file(parser.parse(f))
    assert len(parts) > 1
    assert all(len(p.content) <= 128 * 4 for p in parts)
    assert len({p.id for p in parts}) == len(parts)
    # consecutive parts overlap
    assert parts[1].start_line <= parts[0].end_line
