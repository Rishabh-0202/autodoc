"""Tests for embeddings."""

from pathlib import Path

import numpy as np
import pytest

from autodoc.embeddings.embedder import CodeEmbedder
from autodoc.parsing.chunker import Chunk
from autodoc.config import settings


@pytest.fixture
def embedder():
    # Use a small model for testing
    return CodeEmbedder(model_name="sentence-transformers/all-MiniLM-L6-v2", device="cpu")


@pytest.fixture
def sample_chunks():
    return [
        Chunk(
            id="test:func:foo",
            content="def foo():\n    return 42",
            file_path=Path("test.py"),
            language="python",
            chunk_type="function",
            name="foo",
            signature="def foo() -> int",
            docstring="Return the answer.",
            start_line=1,
            end_line=2,
            metadata={},
        ),
        Chunk(
            id="test:class:Bar",
            content="class Bar:\n    def method(self): pass",
            file_path=Path("test.py"),
            language="python",
            chunk_type="class",
            name="Bar",
            signature=None,
            docstring="A test class.",
            start_line=4,
            end_line=6,
            metadata={},
        ),
    ]


def test_embed_chunks(embedder, sample_chunks):
    embeddings = embedder.embed_chunks(sample_chunks)
    assert embeddings.shape == (2, embedder.get_dimension())
    # Check normalized
    norms = np.linalg.norm(embeddings, axis=1)
    assert np.allclose(norms, 1.0, atol=1e-5)


def test_embed_query(embedder):
    query_emb = embedder.embed_query("How to add numbers?")
    assert query_emb.shape == (embedder.get_dimension(),)
    assert np.isclose(np.linalg.norm(query_emb), 1.0, atol=1e-5)


def test_chunk_to_text(embedder, sample_chunks):
    text = embedder._chunk_to_text(sample_chunks[0])
    assert "Return the answer" in text
    assert "def foo()" in text
    assert "function 'foo'" in text