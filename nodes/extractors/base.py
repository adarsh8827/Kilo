from __future__ import annotations

from dataclasses import dataclass
from typing import Any
import re


@dataclass
class ExtractResult:
    nodes: list[dict[str, Any]]
    edges: list[dict[str, Any]]


def default_extract_symbols(
    *,
    language: str,
    source: str,
    rel_path: str,
    repo_id: str,
    commit_hash: str,
) -> ExtractResult:
    lines = source.splitlines()
    node = {
        "repo_id": repo_id,
        "commit_hash": commit_hash,
        "language": language,
        "type": "file",
        "name": rel_path.split("/")[-1],
        "fqn": rel_path,
        "file_path": rel_path,
        "start_line": 1,
        "end_line": max(1, len(lines)),
        "signature": "",
        "doc": "",
        "raw_text": source[:8000],
        "summary": "",
        "layer": "unknown",
        "embedding": None,
    }
    return ExtractResult(nodes=[node], edges=[])


def _extract_class_base_names(class_node, text_fn, ident_fn) -> list[str]:
    """Parse superclass names from a class_definition / class_declaration AST node."""
    bases: list[str] = []
    for ch in getattr(class_node, "children", []) or []:
        ct = getattr(ch, "type", "")
        if ct == "argument_list":
            for arg in getattr(ch, "children", []) or []:
                at = getattr(arg, "type", "")
                if at in ("identifier", "type_identifier", "attribute", "scoped_type_identifier"):
                    name = ident_fn(arg).strip()
                    if name and name not in bases:
                        bases.append(name)
                elif at == ",":
                    continue
        elif ct in ("type_parameter", "class_heritage", "superclasses"):
            for sub in getattr(ch, "children", []) or []:
                st = getattr(sub, "type", "")
                if st in ("identifier", "type_identifier", "attribute", "scoped_type_identifier"):
                    name = ident_fn(sub).strip()
                    if name and name not in bases:
                        bases.append(name)
    return bases


def generic_tree_sitter_extract(
    *,
    language: str,
    tree,
    source: str,
    rel_path: str,
    repo_id: str,
    commit_hash: str,
) -> ExtractResult:
    """Extract file/function/class nodes and simple CALLS/IMPORTS edges."""
    source_b = source.encode("utf-8", errors="ignore")
    lines = source.splitlines()
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []

    file_fqn = rel_path
    file_node = {
        "repo_id": repo_id,
        "commit_hash": commit_hash,
        "language": language,
        "type": "file",
        "name": rel_path.split("/")[-1],
        "fqn": file_fqn,
        "file_path": rel_path,
        "start_line": 1,
        "end_line": max(1, len(lines)),
        "signature": "",
        "doc": "",
        "raw_text": source[:8000],
        "summary": "",
        "layer": "file",
        "embedding": None,
    }
    nodes.append(file_node)

    if tree is None:
        return _fallback_regex_extract(
            language=language,
            source=source,
            rel_path=rel_path,
            repo_id=repo_id,
            commit_hash=commit_hash,
            base_nodes=nodes,
            base_edges=edges,
        )

    symbol_nodes: dict[str, dict[str, Any]] = {}
    known_node_types = {
        "function_definition",
        "function_declaration",
        "method_definition",
        "method_declaration",
        "class_definition",
        "class_declaration",
        "class_specifier",
    }
    call_node_types = {"call_expression", "method_invocation"}
    import_node_types = {"import_statement", "import_declaration"}

    def _text(node) -> str:
        try:
            return source_b[node.start_byte : node.end_byte].decode("utf-8", errors="ignore")
        except Exception:  # noqa: BLE001
            return ""

    def _identifier(node) -> str:
        # Pick first identifier child if available, else compact node text
        for c in getattr(node, "children", []) or []:
            if c.type in {"identifier", "type_identifier", "property_identifier", "name"}:
                t = _text(c).strip()
                if t:
                    return t
        t = _text(node).strip().split("\n", 1)[0]
        return t[:120] if t else f"anon_{node.start_point[0]+1}_{node.start_point[1]+1}"

    def _walk(node, current_scope: str | None = None):
        ntype = getattr(node, "type", "")
        if ntype in known_node_types:
            name = _identifier(node)
            kind = "class" if "class" in ntype else "function"
            fqn = f"{file_fqn}::{name}"
            if fqn not in symbol_nodes:
                symbol_nodes[fqn] = {
                    "repo_id": repo_id,
                    "commit_hash": commit_hash,
                    "language": language,
                    "type": kind,
                    "name": name,
                    "fqn": fqn,
                    "file_path": rel_path,
                    "start_line": node.start_point[0] + 1,
                    "end_line": node.end_point[0] + 1,
                    "signature": _text(node)[:400],
                    "doc": "",
                    "raw_text": _text(node)[:4000],
                    "summary": "",
                    "layer": "symbol",
                    "embedding": None,
                }
                # file CONTAINS symbol
                edges.append({"file_path": rel_path, "src_fqn": file_fqn, "dst_fqn": fqn, "rel_type": "CONTAINS", "line_no": node.start_point[0] + 1})
                if kind == "class":
                    for base in _extract_class_base_names(node, _text, _identifier):
                        bn = base.strip()
                        if not bn or bn in {"object", "ABC", "Protocol", "Generic", "TypedDict", "Enum"}:
                            continue
                        base_fqn = f"{file_fqn}::{bn}"
                        if base_fqn not in symbol_nodes:
                            symbol_nodes[base_fqn] = {
                                "repo_id": repo_id,
                                "commit_hash": commit_hash,
                                "language": language,
                                "type": "symbol_ref",
                                "name": bn,
                                "fqn": base_fqn,
                                "file_path": rel_path,
                                "start_line": node.start_point[0] + 1,
                                "end_line": node.end_point[0] + 1,
                                "signature": bn,
                                "doc": "",
                                "raw_text": "",
                                "summary": "",
                                "layer": "symbol_ref",
                                "embedding": None,
                            }
                        edges.append(
                            {
                                "file_path": rel_path,
                                "src_fqn": fqn,
                                "dst_fqn": base_fqn,
                                "rel_type": "INHERITS",
                                "line_no": node.start_point[0] + 1,
                            }
                        )
            current_scope = fqn
        elif ntype in call_node_types and current_scope:
            callee = _identifier(node)
            callee_fqn = f"{file_fqn}::{callee}"
            if callee_fqn not in symbol_nodes:
                symbol_nodes[callee_fqn] = {
                    "repo_id": repo_id,
                    "commit_hash": commit_hash,
                    "language": language,
                    "type": "symbol_ref",
                    "name": callee,
                    "fqn": callee_fqn,
                    "file_path": rel_path,
                    "start_line": node.start_point[0] + 1,
                    "end_line": node.end_point[0] + 1,
                    "signature": callee,
                    "doc": "",
                    "raw_text": "",
                    "summary": "",
                    "layer": "symbol_ref",
                    "embedding": None,
                }
            edges.append({"file_path": rel_path, "src_fqn": current_scope, "dst_fqn": callee_fqn, "rel_type": "CALLS", "line_no": node.start_point[0] + 1})
        elif ntype in import_node_types:
            target = _text(node).strip().replace("\n", " ")[:200]
            imp_fqn = f"import::{language}::{target}"
            if imp_fqn not in symbol_nodes:
                symbol_nodes[imp_fqn] = {
                    "repo_id": repo_id,
                    "commit_hash": commit_hash,
                    "language": language,
                    "type": "module",
                    "name": target,
                    "fqn": imp_fqn,
                    "file_path": rel_path,
                    "start_line": node.start_point[0] + 1,
                    "end_line": node.end_point[0] + 1,
                    "signature": target,
                    "doc": "",
                    "raw_text": "",
                    "summary": "",
                    "layer": "import",
                    "embedding": None,
                }
            edges.append({"file_path": rel_path, "src_fqn": file_fqn, "dst_fqn": imp_fqn, "rel_type": "IMPORTS", "line_no": node.start_point[0] + 1})

        for child in getattr(node, "children", []) or []:
            _walk(child, current_scope)

    _walk(tree.root_node, None)
    nodes.extend(symbol_nodes.values())
    return ExtractResult(nodes=nodes, edges=edges)


def _fallback_regex_extract(
    *,
    language: str,
    source: str,
    rel_path: str,
    repo_id: str,
    commit_hash: str,
    base_nodes: list[dict[str, Any]],
    base_edges: list[dict[str, Any]],
) -> ExtractResult:
    """Best-effort extraction when Tree-sitter parser is unavailable."""
    nodes = list(base_nodes)
    edges = list(base_edges)
    file_fqn = rel_path
    lines = source.splitlines()

    symbols: dict[str, dict[str, Any]] = {}
    scopes: list[tuple[int, int, str]] = []  # start_line, end_line, scope_fqn

    def add_symbol(kind: str, name: str, start: int, end: int, signature: str = "") -> str:
        fqn = f"{file_fqn}::{name}"
        if fqn not in symbols:
            symbols[fqn] = {
                "repo_id": repo_id,
                "commit_hash": commit_hash,
                "language": language,
                "type": kind,
                "name": name,
                "fqn": fqn,
                "file_path": rel_path,
                "start_line": start,
                "end_line": end,
                "signature": signature[:400],
                "doc": "",
                "raw_text": "",
                "summary": "",
                "layer": "symbol" if kind in {"function", "class"} else "symbol_ref",
                "embedding": None,
            }
            edges.append({"file_path": rel_path, "src_fqn": file_fqn, "dst_fqn": fqn, "rel_type": "CONTAINS", "line_no": start})
        return fqn

    # definitions
    for i, line in enumerate(lines, start=1):
        s = line.strip()
        if not s:
            continue
        m_py_fn = re.match(r"def\s+([A-Za-z_]\w*)\s*\(", s)
        m_js_fn = re.match(r"(?:export\s+)?function\s+([A-Za-z_$]\w*)\s*\(", s)
        m_java_fn = re.match(r"(?:public|private|protected|static|final|synchronized|native|abstract|\s)+[\w<>\[\], ?]+\s+([A-Za-z_]\w*)\s*\([^;]*\)\s*\{?", s)
        m_class = re.match(r"(?:export\s+)?class\s+([A-Za-z_]\w*)", s) or re.match(r"(?:public|private|protected|abstract|final|\s)*class\s+([A-Za-z_]\w*)", s)
        m_arrow = re.match(r"(?:const|let|var)\s+([A-Za-z_$]\w*)\s*=\s*(?:async\s*)?\([^)]*\)\s*=>", s)

        if m_class:
            name = m_class.group(1)
            fqn = add_symbol("class", name, i, i, s)
            scopes.append((i, min(len(lines), i + 200), fqn))
            m_bases = re.search(r"\(([^)]*)\)", s)
            if m_bases and m_bases.group(1).strip():
                for part in m_bases.group(1).split(","):
                    bn = part.strip().split(".")[-1].strip()
                    if not bn or bn in {"object", "ABC"}:
                        continue
                    base_fqn = f"{file_fqn}::{bn}"
                    if base_fqn not in symbols:
                        symbols[base_fqn] = {
                            "repo_id": repo_id,
                            "commit_hash": commit_hash,
                            "language": language,
                            "type": "symbol_ref",
                            "name": bn,
                            "fqn": base_fqn,
                            "file_path": rel_path,
                            "start_line": i,
                            "end_line": i,
                            "signature": bn,
                            "doc": "",
                            "raw_text": "",
                            "summary": "",
                            "layer": "symbol_ref",
                            "embedding": None,
                        }
                    edges.append(
                        {"file_path": rel_path, "src_fqn": fqn, "dst_fqn": base_fqn, "rel_type": "INHERITS", "line_no": i}
                    )
            continue
        fn_name = None
        for m in (m_py_fn, m_js_fn, m_java_fn, m_arrow):
            if m:
                fn_name = m.group(1)
                break
        if fn_name:
            fqn = add_symbol("function", fn_name, i, i, s)
            scopes.append((i, min(len(lines), i + 120), fqn))

        # imports
        if s.startswith("import ") or s.startswith("from ") or s.startswith("#include "):
            imp = f"import::{language}::{s[:200]}"
            if imp not in symbols:
                symbols[imp] = {
                    "repo_id": repo_id,
                    "commit_hash": commit_hash,
                    "language": language,
                    "type": "module",
                    "name": s[:200],
                    "fqn": imp,
                    "file_path": rel_path,
                    "start_line": i,
                    "end_line": i,
                    "signature": s[:200],
                    "doc": "",
                    "raw_text": "",
                    "summary": "",
                    "layer": "import",
                    "embedding": None,
                }
            edges.append({"file_path": rel_path, "src_fqn": file_fqn, "dst_fqn": imp, "rel_type": "IMPORTS", "line_no": i})

    # calls (heuristic)
    call_pat = re.compile(r"\b([A-Za-z_]\w*)\s*\(")
    for i, line in enumerate(lines, start=1):
        s = line.strip()
        if not s or s.startswith(("def ", "class ", "function ", "if ", "for ", "while ", "switch ", "return ")):
            continue
        caller_scope = None
        for st, en, fqn in scopes:
            if st <= i <= en:
                caller_scope = fqn
        if not caller_scope:
            continue
        for m in call_pat.finditer(s):
            callee = m.group(1)
            if callee in {"if", "for", "while", "switch", "return", "catch", "new"}:
                continue
            callee_fqn = f"{file_fqn}::{callee}"
            if callee_fqn not in symbols:
                symbols[callee_fqn] = {
                    "repo_id": repo_id,
                    "commit_hash": commit_hash,
                    "language": language,
                    "type": "symbol_ref",
                    "name": callee,
                    "fqn": callee_fqn,
                    "file_path": rel_path,
                    "start_line": i,
                    "end_line": i,
                    "signature": callee,
                    "doc": "",
                    "raw_text": "",
                    "summary": "",
                    "layer": "symbol_ref",
                    "embedding": None,
                }
            edges.append({"file_path": rel_path, "src_fqn": caller_scope, "dst_fqn": callee_fqn, "rel_type": "CALLS", "line_no": i})

    nodes.extend(symbols.values())
    return ExtractResult(nodes=nodes, edges=edges)
