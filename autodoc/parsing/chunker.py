"""Code chunking for RAG ingestion."""

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Optional

from autodoc.config import settings
from autodoc.parsing.parser import ClassInfo, CodeParser, FunctionInfo, ParsedFile, _encode


@dataclass
class Chunk:
    """A chunk of code for embedding and retrieval."""
    id: str
    content: str
    file_path: Path
    language: str
    chunk_type: str  # "function", "class", "module", "import"
    name: str
    signature: Optional[str]
    docstring: Optional[str]
    start_line: int
    end_line: int
    metadata: dict


class CodeChunker:
    """Chunk parsed code into RAG-ready pieces."""

    def __init__(
        self,
        chunk_size: Optional[int] = None,
        chunk_overlap: Optional[int] = None,
        parser: Optional[CodeParser] = None,
    ):
        self.chunk_size = chunk_size or settings.rag_chunk_size
        self.chunk_overlap = chunk_overlap or settings.rag_chunk_overlap
        self.parser = parser or CodeParser()

    def chunk_file(self, parsed: ParsedFile) -> list[Chunk]:
        """Chunk a parsed file."""
        chunks = []

        # Module-level chunk (imports + module docstring)
        module_chunk = self._create_module_chunk(parsed)
        if module_chunk:
            chunks.append(module_chunk)

        # Function chunks
        for func in parsed.functions:
            chunks.append(self._create_function_chunk(parsed, func))

        # Class chunks
        for cls in parsed.classes:
            chunks.append(self._create_class_chunk(parsed, cls))
            # Also chunk methods individually for granular retrieval
            for method in cls.methods:
                chunks.append(self._create_method_chunk(parsed, cls, method))

        return [part for chunk in chunks for part in self._split_large(chunk)]

    def _split_large(self, chunk: Chunk) -> list[Chunk]:
        """Split a chunk that exceeds RAG_CHUNK_SIZE into overlapping line windows.

        Sizes are in tokens; ~4 characters per token is used as an estimate.
        """
        max_chars = self.chunk_size * 4
        if len(chunk.content) <= max_chars:
            return [chunk]
        overlap_chars = self.chunk_overlap * 4
        lines = chunk.content.split("\n")
        windows: list[tuple[int, int]] = []  # [start, end) line indexes
        start = 0
        while start < len(lines):
            end, size = start, 0
            while end < len(lines) and (end == start or size + len(lines[end]) + 1 <= max_chars):
                size += len(lines[end]) + 1
                end += 1
            windows.append((start, end))
            if end >= len(lines):
                break
            # step back to create overlap, but always make progress
            back, size = end, 0
            while back - 1 > start and size + len(lines[back - 1]) + 1 <= overlap_chars:
                back -= 1
                size += len(lines[back]) + 1
            start = back
        total = len(windows)
        return [
            replace(
                chunk,
                id=f"{chunk.id}:part{i}",
                content="\n".join(lines[a:b]),
                start_line=chunk.start_line + a,
                end_line=chunk.start_line + b - 1,
                metadata={**chunk.metadata, "part": i, "parts": total},
            )
            for i, (a, b) in enumerate(windows, 1)
        ]

    def chunk_directory(self, directory: Path) -> list[Chunk]:
        """Chunk all files in a directory."""
        all_chunks = []
        parsed_files = self.parser.parse_directory(directory)
        for parsed in parsed_files:
            all_chunks.extend(self.chunk_file(parsed))
        return all_chunks

    def _create_module_chunk(self, parsed: ParsedFile) -> Optional[Chunk]:
        """Create a module-level chunk."""
        imports = "\n".join(parsed.imports) if parsed.imports else ""
        if not imports:
            return None

        content = f"# Module: {parsed.path.name}\n\n{imports}"
        return Chunk(
            id=f"{parsed.path}:module",
            content=content,
            file_path=parsed.path,
            language=parsed.language,
            chunk_type="module",
            name=parsed.path.stem,
            signature=None,
            docstring=None,
            start_line=1,
            end_line=len(parsed.imports),
            metadata={"type": "module", "imports": parsed.imports},
        )

    def _create_function_chunk(self, parsed: ParsedFile, func: FunctionInfo) -> Chunk:
        """Create a chunk for a standalone function."""
        content = self._get_node_content(parsed.content, func.node)
        return Chunk(
            id=f"{parsed.path}:func:{func.name}:{func.start_line}",
            content=content,
            file_path=parsed.path,
            language=parsed.language,
            chunk_type="function",
            name=func.name,
            signature=func.signature,
            docstring=func.docstring,
            start_line=func.start_line,
            end_line=func.end_line,
            metadata={
                "type": "function",
                "module": parsed.path.stem,
            },
        )

    def _create_class_chunk(self, parsed: ParsedFile, cls: ClassInfo) -> Chunk:
        """Create a chunk for a class (method bodies collapsed; methods get their own chunks)."""
        lines = parsed.content.split("\n")
        skip: set[int] = set()
        placeholders: dict[int, str] = {}
        for m in cls.methods:
            sig_line = m.start_line  # 1-based line holding the signature
            if m.end_line > sig_line:
                skip.update(range(sig_line + 1, m.end_line + 1))
                indent = len(lines[sig_line - 1]) - len(lines[sig_line - 1].lstrip())
                placeholders[sig_line] = " " * (indent + 4) + "..."
        out = []
        for n in range(cls.start_line, cls.end_line + 1):
            if n in skip:
                continue
            out.append(lines[n - 1])
            if n in placeholders:
                out.append(placeholders[n])
        content = "\n".join(out)
        return Chunk(
            id=f"{parsed.path}:class:{cls.name}:{cls.start_line}",
            content=content,
            file_path=parsed.path,
            language=parsed.language,
            chunk_type="class",
            name=cls.name,
            signature=None,
            docstring=cls.docstring,
            start_line=cls.start_line,
            end_line=cls.end_line,
            metadata={
                "type": "class",
                "module": parsed.path.stem,
                "methods": [m.name for m in cls.methods],
            },
        )

    def _create_method_chunk(self, parsed: ParsedFile, cls: ClassInfo, method: FunctionInfo) -> Chunk:
        """Create a chunk for a class method."""
        content = self._get_node_content(parsed.content, method.node)
        return Chunk(
            id=f"{parsed.path}:class:{cls.name}:{cls.start_line}:method:{method.name}:{method.start_line}",
            content=content,
            file_path=parsed.path,
            language=parsed.language,
            chunk_type="method",
            name=f"{cls.name}.{method.name}",
            signature=method.signature,
            docstring=method.docstring,
            start_line=method.start_line,
            end_line=method.end_line,
            metadata={
                "type": "method",
                "class": cls.name,
                "module": parsed.path.stem,
            },
        )

    def _get_node_content(self, source: str, node) -> str:
        """Extract source code for a node."""
        return _encode(source)[node.start_byte:node.end_byte].decode("utf-8", errors="ignore")