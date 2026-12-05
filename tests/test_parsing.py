"""Tests for code parsing and chunking."""

import tempfile
from pathlib import Path

import pytest

from autodoc.parsing.parser import CodeParser
from autodoc.parsing.chunker import CodeChunker


SAMPLE_PYTHON = '''
"""Module docstring."""

import os
from typing import List

def hello_world(name: str) -> str:
    """Say hello."""
    return f"Hello, {name}!"

class Calculator:
    """A simple calculator."""

    def add(self, a: int, b: int) -> int:
        """Add two numbers."""
        return a + b

    def multiply(self, a: int, b: int) -> int:
        """Multiply two numbers."""
        return a * b
'''


@pytest.fixture
def sample_file(tmp_path):
    path = tmp_path / "sample.py"
    path.write_text(SAMPLE_PYTHON, encoding="utf-8")
    return path


def test_parse_python(sample_file):
    parser = CodeParser(languages=["python"])
    parsed = parser.parse(sample_file)

    assert parsed is not None
    assert parsed.language == "python"
    assert len(parsed.imports) == 2
    assert len(parsed.functions) == 1
    assert len(parsed.classes) == 1

    func = parsed.functions[0]
    assert func.name == "hello_world"
    assert "Say hello" in func.docstring

    cls = parsed.classes[0]
    assert cls.name == "Calculator"
    assert len(cls.methods) == 2


def test_chunk_python(sample_file):
    parser = CodeParser(languages=["python"])
    chunker = CodeChunker(parser=parser)

    parsed = parser.parse(sample_file)
    chunks = chunker.chunk_file(parsed)

    # Module + 1 function + 1 class + 2 methods = 5 chunks
    assert len(chunks) == 5

    chunk_types = [c.chunk_type for c in chunks]
    assert "module" in chunk_types
    assert "function" in chunk_types
    assert "class" in chunk_types
    assert chunk_types.count("method") == 2

    # Check function chunk
    func_chunk = next(c for c in chunks if c.chunk_type == "function")
    assert func_chunk.name == "hello_world"
    assert "Say hello" in func_chunk.docstring

    # Check class chunk
    class_chunk = next(c for c in chunks if c.chunk_type == "class")
    assert class_chunk.name == "Calculator"
    assert "add" in class_chunk.metadata["methods"]
    assert "multiply" in class_chunk.metadata["methods"]


def test_parse_directory():
    with tempfile.TemporaryDirectory() as tmpdir:
        tmpdir = Path(tmpdir)
        (tmpdir / "a.py").write_text("def foo(): pass")
        (tmpdir / "b.py").write_text("def bar(): pass")
        (tmpdir / "not_code.txt").write_text("not code")

        parser = CodeParser(languages=["python"])
        parsed_files = parser.parse_directory(tmpdir)

        assert len(parsed_files) == 2
        names = {p.path.name for p in parsed_files}
        assert names == {"a.py", "b.py"}