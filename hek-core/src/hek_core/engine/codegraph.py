"""Lightweight deterministic code graph (files, symbols, imports).

Python files are parsed with :mod:`ast` (classes, functions, methods,
imports). JavaScript/TypeScript files use a small regex index for classes,
functions, arrow assignments and imports. Other supported source suffixes are
indexed by path only. The index is bounded (file count, file size, symbols per
file) and rebuilt on demand without writing cache files into the project.

``code_map`` lets agents locate candidate files/symbols before reading whole
files, mirroring the "查得到、范围小" goal of a cheap repository map.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

MAX_FILES = 5000
MAX_FILE_BYTES = 512 * 1024
MAX_SYMBOLS_PER_FILE = 400
MAX_QUERY_LIMIT = 50
DEFAULT_QUERY_LIMIT = 20

SKIP_DIRS = {
    ".git", ".hek", ".claude", ".agents", ".idea", ".vscode", ".vs",
    "node_modules", "dist", "build", "target", "out", "bin", "obj",
    "coverage", ".venv", "venv", "__pycache__", ".mypy_cache", ".pytest_cache",
    ".next", ".nuxt", ".gradle", ".mvn", ".tox", ".ruff_cache", ".cache",
}
_PY_SUFFIXES = {".py", ".pyi"}
_JS_SUFFIXES = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts", ".vue", ".svelte"}
_PATH_ONLY_SUFFIXES = {
    ".go", ".rs", ".java", ".kt", ".kts", ".cs", ".rb", ".php", ".c", ".h",
    ".cc", ".cpp", ".cxx", ".hpp", ".swift", ".scala", ".sh", ".ps1", ".sql",
}
_INDEX_SUFFIXES = _PY_SUFFIXES | _JS_SUFFIXES | _PATH_ONLY_SUFFIXES
_JS_CLASS_RE = re.compile(r"\bclass\s+([A-Za-z_$][\w$]*)")
_JS_FUNCTION_RE = re.compile(r"\b(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(")
_JS_ASSIGN_RE = re.compile(r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>")
_JS_IMPORT_RE = re.compile(
    r"""(?:import\s+(?:[^'"]*?\s+from\s+)?|require\s*\(\s*|import\s*\(\s*)['"]([^'"]+)['"]"""
)


def _language(suffix: str) -> str:
    if suffix in _PY_SUFFIXES:
        return "python"
    if suffix in _JS_SUFFIXES:
        return "javascript" if suffix in {".js", ".jsx", ".mjs", ".cjs"} else "typescript"
    if suffix in _PATH_ONLY_SUFFIXES:
        return suffix.lstrip(".") or "other"
    return "other"


def _skip_relative(relative: Path) -> bool:
    return any(part in SKIP_DIRS for part in relative.parts[:-1])


def _python_index(text: str) -> tuple[list[dict[str, Any]], list[str]]:
    symbols: list[dict[str, Any]] = []
    imports: list[str] = []
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return symbols, imports
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                name = alias.name.split(".")[0]
                if name and name not in imports:
                    imports.append(name)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                name = node.module.split(".")[0]
                if name and name not in imports:
                    imports.append(name)
    class_names: dict[int, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            class_names[id(node)] = node.name
    for node in ast.walk(tree):
        if len(symbols) >= MAX_SYMBOLS_PER_FILE:
            break
        if isinstance(node, ast.ClassDef):
            symbols.append(
                {"name": node.name, "kind": "class", "line": int(getattr(node, "lineno", 1))}
            )
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if len(symbols) >= MAX_SYMBOLS_PER_FILE:
                        break
                    symbols.append(
                        {"name": child.name, "kind": "method", "line": int(getattr(child, "lineno", 1))}
                    )
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if any(
                isinstance(parent, ast.ClassDef) and node in parent.body
                for parent in ast.walk(tree)
                if isinstance(parent, ast.ClassDef)
            ):
                continue
            symbols.append(
                {"name": node.name, "kind": "function", "line": int(getattr(node, "lineno", 1))}
            )
    symbols.sort(key=lambda item: (item["line"], item["name"]))
    return symbols, imports


def _js_index(text: str) -> tuple[list[dict[str, Any]], list[str]]:
    symbols: list[dict[str, Any]] = []
    imports: list[str] = []
    for specifier in _JS_IMPORT_RE.findall(text):
        if specifier not in imports:
            imports.append(specifier)
    seen: set[tuple[str, int]] = set()
    for index, line in enumerate(text.splitlines(), start=1):
        if len(symbols) >= MAX_SYMBOLS_PER_FILE:
            break
        for kind, pattern in (
            ("class", _JS_CLASS_RE),
            ("function", _JS_FUNCTION_RE),
            ("function", _JS_ASSIGN_RE),
        ):
            match = pattern.search(line)
            if match:
                name = match.group(1)
                key = (name, index)
                if key not in seen:
                    seen.add(key)
                    symbols.append({"name": name, "kind": kind, "line": index})
    return symbols, imports[:100]


def build_index(
    root: Path | str,
    *,
    max_files: int = MAX_FILES,
    max_file_kb: int = MAX_FILE_BYTES // 1024,
) -> dict[str, Any]:
    """Build a bounded code index for a project root (read-only)."""
    base = Path(root).resolve()
    max_files = max(1, min(int(max_files or MAX_FILES), MAX_FILES))
    max_bytes = max(1, min(int(max_file_kb or (MAX_FILE_BYTES // 1024)), MAX_FILE_BYTES // 1024)) * 1024
    files: list[dict[str, Any]] = []
    truncated = False
    skipped_large = 0
    for path in sorted(base.rglob("*")):
        if not path.is_file():
            continue
        try:
            relative = path.relative_to(base)
        except ValueError:
            continue
        if _skip_relative(relative) or path.is_symlink():
            continue
        suffix = path.suffix.lower()
        if suffix not in _INDEX_SUFFIXES:
            continue
        if len(files) >= max_files:
            truncated = True
            break
        try:
            size = path.stat().st_size
        except OSError:
            continue
        symbols: list[dict[str, Any]] = []
        imports: list[str] = []
        if size <= max_bytes:
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                text = ""
            if suffix in _PY_SUFFIXES:
                symbols, imports = _python_index(text)
            elif suffix in _JS_SUFFIXES:
                symbols, imports = _js_index(text)
        else:
            skipped_large += 1
        files.append(
            {
                "path": relative.as_posix(),
                "language": _language(suffix),
                "size": int(size),
                "symbols": symbols,
                "imports": imports,
            }
        )
    return {
        "root": str(base),
        "files": files,
        "stats": {
            "files": len(files),
            "symbols": sum(len(item["symbols"]) for item in files),
            "truncated": truncated,
            "skipped_large": skipped_large,
            "max_files": max_files,
            "max_file_kb": max_bytes // 1024,
        },
    }


def code_map(
    root: Path | str,
    *,
    query: str = "",
    kind: str = "auto",
    limit: int = DEFAULT_QUERY_LIMIT,
    max_files: int = MAX_FILES,
    max_file_kb: int = MAX_FILE_BYTES // 1024,
) -> dict[str, Any]:
    """Query the lightweight code map for symbols or file paths."""
    base = Path(root)
    if not base.is_dir():
        return {
            "status": "blocked",
            "error_code": "code.root-missing",
            "errors": [f"project root is not a directory: {base}"],
            "ok": False,
        }
    query_text = str(query or "").strip()
    kind_value = str(kind or "auto").strip().lower()
    if kind_value not in ("auto", "symbol", "file"):
        kind_value = "auto"
    limit_value = max(1, min(int(limit or DEFAULT_QUERY_LIMIT), MAX_QUERY_LIMIT))
    index = build_index(base, max_files=max_files, max_file_kb=max_file_kb)
    files = index["files"]
    stats = index["stats"]
    directories: list[dict[str, Any]] = []
    top_level: dict[str, dict[str, int]] = {}
    for item in files:
        first = item["path"].split("/", 1)[0]
        bucket = top_level.setdefault(first, {"files": 0, "symbols": 0})
        bucket["files"] += 1
        bucket["symbols"] += len(item["symbols"])
    for name in sorted(top_level):
        directories.append({"path": name, **top_level[name]})
    if not query_text:
        return {
            "status": "ok",
            "ok": True,
            "root": index["root"],
            "query": "",
            "kind": kind_value,
            "hits": [],
            "directories": directories,
            "stats": stats,
            "hint": "Empty query returns a top-level directory overview. Use query to locate symbols or files before reading.",
        }
    lowered = query_text.lower()
    hits: list[dict[str, Any]] = []
    if kind_value in ("auto", "symbol"):
        for item in files:
            for symbol in item["symbols"]:
                name = str(symbol.get("name") or "")
                if lowered in name.lower():
                    hits.append(
                        {
                            "path": item["path"],
                            "line": int(symbol.get("line") or 1),
                            "symbol": name,
                            "symbol_kind": str(symbol.get("kind") or ""),
                            "language": item["language"],
                            "match": "symbol",
                        }
                    )
    if kind_value in ("auto", "file"):
        for item in files:
            if lowered in item["path"].lower():
                hits.append(
                    {
                        "path": item["path"],
                        "line": 1,
                        "symbol": "",
                        "symbol_kind": "file",
                        "language": item["language"],
                        "match": "file",
                        "symbols": len(item["symbols"]),
                    }
                )

    def _rank(hit: dict[str, Any]) -> tuple[int, int, str, int]:
        name = str(hit.get("symbol") or hit.get("path") or "")
        exact = 0 if name.lower() == lowered else (1 if name.lower().startswith(lowered) else 2)
        match_rank = 0 if hit.get("match") == "symbol" else 1
        return (exact, match_rank, str(hit.get("path") or ""), int(hit.get("line") or 0))

    hits.sort(key=_rank)
    return {
        "status": "ok",
        "ok": True,
        "root": index["root"],
        "query": query_text,
        "kind": kind_value,
        "hits": hits[:limit_value],
        "total_hits": len(hits),
        "directories": directories,
        "stats": stats,
        "hint": "Read only the listed files; do not expand the whole repository.",
    }


__all__ = [
    "MAX_FILES",
    "MAX_FILE_BYTES",
    "MAX_QUERY_LIMIT",
    "MAX_SYMBOLS_PER_FILE",
    "build_index",
    "code_map",
]
