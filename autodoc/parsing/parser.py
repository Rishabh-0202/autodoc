"""Tree-sitter based code parser for multiple languages."""

import os
from collections.abc import Iterator
from functools import lru_cache
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from loguru import logger
from tree_sitter import Language, Node, Parser

from autodoc.config import settings

try:  # maintained grammar bundle; supports current Python versions
    from tree_sitter_language_pack import get_language, get_parser
except ImportError:  # legacy fallback (Python <= 3.12 only)
    from tree_sitter_languages import get_language, get_parser

# Directories that never contain source worth indexing.
IGNORED_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", "env",
    ".tox", ".mypy_cache", ".pytest_cache", ".ruff_cache", "dist", "build", "target",
    ".idea", ".vscode", "site-packages",
}

# Per-language node types.
FUNC_TYPES = {
    "python": {"function_definition"},
    "javascript": {"function_declaration", "generator_function_declaration"},
    "typescript": {"function_declaration", "generator_function_declaration"},
    "tsx": {"function_declaration", "generator_function_declaration"},
    "rust": {"function_item"},
    "go": {"function_declaration", "method_declaration"},
}
# Container types (chunked as "class"; their methods are chunked separately).
CLASS_TYPES = {
    "python": {"class_definition"},
    "javascript": {"class_declaration"},
    "typescript": {"class_declaration"},
    "tsx": {"class_declaration"},
    "rust": {"struct_item", "enum_item", "trait_item", "impl_item"},
    "go": {"type_spec"},
}
METHOD_TYPES = {
    "python": {"function_definition"},
    "javascript": {"method_definition"},
    "typescript": {"method_definition"},
    "tsx": {"method_definition"},
    "rust": {"function_item"},
    "go": set(),
}
IMPORT_TYPES = {
    "python": {"import_statement", "import_from_statement"},
    "javascript": {"import_statement"},
    "typescript": {"import_statement"},
    "tsx": {"import_statement"},
    "rust": {"use_declaration"},
    "go": {"import_declaration"},
}


@lru_cache(maxsize=8)
def _encode(content: str) -> bytes:
    return content.encode("utf-8")


@dataclass
class ParsedFile:
    """Result of parsing a single file."""
    path: Path
    language: str
    content: str
    root_node: Node
    imports: list[str]
    functions: list["FunctionInfo"]
    classes: list["ClassInfo"]


@dataclass
class FunctionInfo:
    """Information about a parsed function."""
    name: str
    signature: str
    docstring: Optional[str]
    start_line: int
    end_line: int
    node: Node


@dataclass
class ClassInfo:
    """Information about a parsed class."""
    name: str
    docstring: Optional[str]
    start_line: int
    end_line: int
    methods: list[FunctionInfo]
    node: Node


class CodeParser:
    """Parse code files using tree-sitter AST."""

    SUPPORTED_LANGUAGES = {
        "python": ".py",
        "javascript": ".js",
        "typescript": ".ts",
        "tsx": ".tsx",
        "rust": ".rs",
        "go": ".go",
    }

    def __init__(self, languages: Optional[list[str]] = None):
        self.languages = languages or list(self.SUPPORTED_LANGUAGES.keys())
        self._parsers: dict[str, Parser] = {}
        self._languages: dict[str, Language] = {}
        self._init_parsers()

    def _init_parsers(self) -> None:
        """Initialize tree-sitter parsers for each language."""
        for lang in self.languages:
            try:
                self._languages[lang] = get_language(lang)
                self._parsers[lang] = get_parser(lang)
            except Exception as e:
                logger.warning(f"Failed to load parser for {lang}: {e}")

    def get_language_for_file(self, path: Path) -> Optional[str]:
        """Detect language from file extension."""
        suffix = path.suffix.lower()
        for lang, ext in self.SUPPORTED_LANGUAGES.items():
            if suffix == ext:
                return lang
        return None

    def parse(self, path: Path) -> Optional[ParsedFile]:
        """Parse a single file."""
        lang = self.get_language_for_file(path)
        if not lang or lang not in self._parsers:
            return None

        content = path.read_text(encoding="utf-8", errors="ignore")
        parser = self._parsers[lang]
        tree = parser.parse(bytes(content, "utf-8"))

        return ParsedFile(
            path=path,
            language=lang,
            content=content,
            root_node=tree.root_node,
            imports=self._extract_imports(tree.root_node, content, lang),
            functions=self._extract_functions(tree.root_node, content, lang),
            classes=self._extract_classes(tree.root_node, content, lang),
        )

    def parse_directory(self, directory: Path) -> list[ParsedFile]:
        """Parse all supported files in a directory."""
        results = []
        for root, dirs, files in os.walk(directory):
            dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS)
            for name in sorted(files):
                path = Path(root) / name
                if not self.get_language_for_file(path):
                    continue
                try:
                    if path.stat().st_size > settings.parser_max_file_bytes:
                        logger.info(f"Skipping large file {path}")
                        continue
                except OSError:
                    continue
                try:
                    parsed = self.parse(path)
                except Exception as e:  # one bad file must not abort indexing
                    logger.warning(f"Skipping {path}: {e}")
                    continue
                if parsed:
                    results.append(parsed)
        return results

    def _extract_imports(self, node: Node, content: str, lang: str) -> list[str]:
        """Extract import statements."""
        types = IMPORT_TYPES.get(lang, set())
        return [
            self._text(child, content).strip()
            for child in self._collect(node, types, stop=set())
        ]

    def _extract_functions(self, node: Node, content: str, lang: str) -> list[FunctionInfo]:
        """Extract top-level functions (not class methods, not nested functions)."""
        stop = CLASS_TYPES.get(lang, set())
        return self._build_functions(
            self._collect(node, FUNC_TYPES.get(lang, set()), stop=stop), content, lang
        )

    def _extract_classes(self, node: Node, content: str, lang: str) -> list[ClassInfo]:
        """Extract classes/structs/impls together with their methods."""
        class_types = CLASS_TYPES.get(lang, set())
        classes = []
        for child in self._collect(node, class_types, stop=set()):
            name = self._class_name(child, content, lang)
            if not name:
                continue
            method_nodes = self._collect(child, METHOD_TYPES.get(lang, set()), stop=class_types)
            classes.append(ClassInfo(
                name=name,
                docstring=self._get_docstring(child, content, lang),
                start_line=child.start_point[0] + 1,
                end_line=child.end_point[0] + 1,
                methods=self._build_functions(method_nodes, content, lang),
                node=child,
            ))
        return classes

    def _build_functions(self, nodes: list[Node], content: str, lang: str) -> list[FunctionInfo]:
        functions = []
        for child in nodes:
            name_node = child.child_by_field_name("name")
            if not name_node:
                continue
            functions.append(FunctionInfo(
                name=self._text(name_node, content),
                signature=self._text(child, content).split("\n")[0].strip(),
                docstring=self._get_docstring(child, content, lang),
                start_line=child.start_point[0] + 1,
                end_line=child.end_point[0] + 1,
                node=child,
            ))
        return functions

    def _class_name(self, node: Node, content: str, lang: str) -> Optional[str]:
        if node.type == "impl_item":  # Rust: `impl Foo` / `impl Trait for Foo`
            type_node = node.child_by_field_name("type")
            return f"impl {self._text(type_node, content)}" if type_node else None
        name_node = node.child_by_field_name("name")
        return self._text(name_node, content) if name_node else None

    def _get_docstring(self, node: Node, content: str, lang: str) -> Optional[str]:
        """Extract docstring/comment for a node."""
        if lang == "python":
            # Python docstring is the first string literal in the body
            body = node.child_by_field_name("body")
            if body and body.children:
                first = body.children[0]
                if first.type == "docstring":  # newer python grammars
                    return self._text(first, content).strip("\"'").strip()
                if first.type == "expression_statement" and first.children:
                    expr = first.children[0]
                    if expr.type == "string":
                        return self._text(expr, content).strip("\"'").strip()
        elif lang in ("javascript", "typescript", "tsx", "go"):
            # JSDoc / Go comment directly before the declaration
            prev = node.prev_sibling
            if prev and prev.type == "comment":
                return self._text(prev, content).strip()
        elif lang == "rust":
            # Consecutive doc comments (///) before the item
            lines = []
            prev = node.prev_sibling
            while prev and prev.type == "line_comment":
                lines.append(self._text(prev, content).strip())
                prev = prev.prev_sibling
            if lines:
                return "\n".join(reversed(lines))
        return None

    @staticmethod
    def _text(node: Node, content: str) -> str:
        """Source text of a node. Tree-sitter offsets are bytes, so slice the encoded source."""
        return _encode(content)[node.start_byte:node.end_byte].decode("utf-8", errors="ignore")

    def _collect(self, node: Node, types: set[str], stop: set[str]) -> list[Node]:
        """Depth-first collect descendants of `node` whose type is in `types`.

        Matching nodes are not descended into (so nested functions are skipped), and
        subtrees rooted at a `stop` type are not entered.
        """
        found: list[Node] = []
        stack = list(reversed(node.children))
        while stack:
            child = stack.pop()
            if child.type in types:
                found.append(child)
            elif child.type not in stop:
                stack.extend(reversed(child.children))
        return found

    def _walk(self, node: Node) -> Iterator[Node]:
        """Walk all nodes in tree."""
        stack = [node]
        while stack:
            current = stack.pop()
            yield current
            stack.extend(reversed(current.children))
