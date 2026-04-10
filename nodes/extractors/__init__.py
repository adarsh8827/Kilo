from __future__ import annotations

from pathlib import Path
from typing import Callable

from nodes.extractors.base import ExtractResult
from nodes.extractors.c import extract_symbols as c_extract
from nodes.extractors.cpp import extract_symbols as cpp_extract
from nodes.extractors.csharp import extract_symbols as csharp_extract
from nodes.extractors.go import extract_symbols as go_extract
from nodes.extractors.java import extract_symbols as java_extract
from nodes.extractors.javascript import extract_symbols as javascript_extract
from nodes.extractors.php import extract_symbols as php_extract
from nodes.extractors.python import extract_symbols as python_extract
from nodes.extractors.ruby import extract_symbols as ruby_extract
from nodes.extractors.rust import extract_symbols as rust_extract
from nodes.extractors.typescript import extract_symbols as typescript_extract

try:
    from tree_sitter_languages import get_parser
except Exception:  # noqa: BLE001
    get_parser = None

Extractor = Callable[[object, str, str, str, str], ExtractResult]

LANG_BY_EXT = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".go": "go",
    ".java": "java",
    ".rs": "rust",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".hpp": "cpp",
    ".cs": "csharp",
    ".rb": "ruby",
    ".php": "php",
}

EXTRACTORS: dict[str, Extractor] = {
    "python": python_extract,
    "javascript": javascript_extract,
    "typescript": typescript_extract,
    "go": go_extract,
    "java": java_extract,
    "rust": rust_extract,
    "c": c_extract,
    "cpp": cpp_extract,
    "csharp": csharp_extract,
    "ruby": ruby_extract,
    "php": php_extract,
}


def language_for_path(path: str) -> str | None:
    return LANG_BY_EXT.get(Path(path).suffix.lower())


def parse_with_registry(source: str, language: str):
    if get_parser is None:
        return None
    try:
        parser = get_parser(language)
        return parser.parse(source.encode("utf-8", errors="ignore"))
    except Exception:  # noqa: BLE001
        return None


def get_extractor(language: str) -> Extractor | None:
    return EXTRACTORS.get(language)
