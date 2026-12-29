"""Read-only Markdown document discovery and loading for the workbench.

All paths are resolved against the selected project root and must stay inside
it.  The service is Qt-free so it can be unit-tested without a GUI.
"""

from __future__ import annotations

import os
import posixpath
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

_MARKDOWN_SUFFIXES = {".md", ".markdown"}
_MAX_FILES = 200
_MAX_DEPTH = 6
_MAX_BYTES = 512 * 1024
_SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".idea",
    ".vscode",
    ".venv",
    "venv",
    "env",
    "node_modules",
    "__pycache__",
    "dist",
    "build",
    "target",
    "out",
    "coverage",
    "htmlcov",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".hek",
    ".workbuddy",
}


class MarkdownFileError(Exception):
    """Raised when a Markdown file cannot be listed or read safely."""

    def __init__(self, message: str, *, code: str = "markdown.invalid") -> None:
        super().__init__(message)
        self.code = code


def _is_markdown_name(name: str) -> bool:
    return Path(name).suffix.lower() in _MARKDOWN_SUFFIXES


def _sort_key(relative_path: str) -> tuple[int, str]:
    lowered = relative_path.lower()
    if "/" not in lowered:
        priority = 0
    elif lowered.startswith("docs/"):
        priority = 1
    elif lowered.startswith("openspec/"):
        priority = 2
    else:
        priority = 3
    return priority, lowered


def list_markdown_files(
    root: str | Path,
    *,
    max_files: int = _MAX_FILES,
    max_depth: int = _MAX_DEPTH,
) -> list[dict[str, Any]]:
    """List Markdown files under ``root`` in a stable, bounded order."""
    root_path = Path(root).expanduser()
    try:
        root_path = root_path.resolve()
    except OSError:
        return []
    if not root_path.is_dir():
        return []
    limit = max(1, int(max_files))
    collect_limit = max(limit * 20, 200)
    depth_limit = max(0, int(max_depth))
    found: list[dict[str, Any]] = []

    def walk(directory: Path, depth: int) -> None:
        if len(found) >= collect_limit or depth > depth_limit:
            return
        try:
            entries = sorted(
                os.scandir(directory),
                key=lambda entry: entry.name.lower(),
            )
        except OSError:
            return
        for entry in entries:
            if len(found) >= collect_limit:
                return
            name = entry.name
            if name.startswith("."):
                continue
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
                is_file = entry.is_file(follow_symlinks=False)
            except OSError:
                continue
            if is_dir:
                if name.lower() in _SKIP_DIRS:
                    continue
                walk(Path(entry.path), depth + 1)
                continue
            if not is_file or not _is_markdown_name(name):
                continue
            try:
                relative = Path(entry.path).resolve().relative_to(root_path).as_posix()
            except (OSError, ValueError):
                continue
            found.append(
                {
                    "path": relative,
                    "name": name,
                    "title": Path(name).stem,
                }
            )

    walk(root_path, 0)
    found.sort(key=lambda item: _sort_key(str(item["path"])))
    return found[:limit]


def _resolve_inside(root_path: Path, relative_path: str) -> Path:
    candidate = str(relative_path or "").strip().replace("\\", "/")
    if not candidate or candidate.startswith("/") or ":" in candidate:
        raise MarkdownFileError("invalid markdown path", code="markdown.path-invalid")
    try:
        target = (root_path / candidate).resolve()
    except OSError as exc:
        raise MarkdownFileError(str(exc), code="markdown.path-invalid") from exc
    if not target.is_relative_to(root_path):
        raise MarkdownFileError("path escapes project root", code="markdown.path-invalid")
    if not _is_markdown_name(target.name):
        raise MarkdownFileError("not a markdown file", code="markdown.unsupported")
    return target


def _extract_title(content: str, fallback: str) -> str:
    for line in content.splitlines():
        stripped = line.strip()
        if stripped.startswith("# "):
            title = stripped[2:].strip()
            if title:
                return title[:120]
    return fallback


def read_markdown_file(
    root: str | Path,
    relative_path: str,
    *,
    max_bytes: int = _MAX_BYTES,
) -> dict[str, Any]:
    """Read one Markdown file inside ``root`` with a bounded size."""
    try:
        root_path = Path(root).expanduser().resolve()
    except OSError as exc:
        raise MarkdownFileError(str(exc), code="markdown.root-invalid") from exc
    if not root_path.is_dir():
        raise MarkdownFileError("project root is not a directory", code="markdown.root-invalid")
    target = _resolve_inside(root_path, relative_path)
    if not target.is_file():
        raise MarkdownFileError("markdown file not found", code="markdown.not-found")
    try:
        stat = target.stat()
    except OSError as exc:
        raise MarkdownFileError(str(exc), code="markdown.read-failed") from exc
    limit = max(1, int(max_bytes))
    try:
        with target.open("rb") as handle:
            raw = handle.read(limit + 1)
    except OSError as exc:
        raise MarkdownFileError(str(exc), code="markdown.read-failed") from exc
    truncated = len(raw) > limit
    content = raw[:limit].decode("utf-8", errors="replace")
    relative = target.relative_to(root_path).as_posix()
    modified = datetime.fromtimestamp(stat.st_mtime, timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    return {
        "path": relative,
        "name": target.name,
        "title": _extract_title(content, target.stem),
        "content": content,
        "truncated": truncated,
        "size": stat.st_size,
        "modified": modified,
        "base_dir": str(target.parent),
        "root": str(root_path),
    }


def resolve_markdown_link(
    root: str | Path,
    current_relative: str,
    href: str,
) -> str:
    """Resolve a relative Markdown link to another file inside ``root``.

    External URLs, anchors and non-Markdown targets return an empty string.
    """
    raw = str(href or "").strip()
    if not raw or raw.startswith("#"):
        return ""
    parsed = urlparse(raw)
    if parsed.scheme or parsed.netloc:
        return ""
    target = unquote(parsed.path or "").replace("\\", "/")
    if not target or target.startswith("/"):
        return ""
    base_dir = posixpath.dirname(str(current_relative or "").replace("\\", "/"))
    joined = posixpath.normpath(posixpath.join(base_dir, target))
    if joined.startswith("../") or joined == ".." or joined.startswith("/"):
        return ""
    if not _is_markdown_name(joined):
        return ""
    try:
        root_path = Path(root).expanduser().resolve()
        resolved = (root_path / joined).resolve()
        if not resolved.is_relative_to(root_path) or not resolved.is_file():
            return ""
        return resolved.relative_to(root_path).as_posix()
    except OSError:
        return ""


__all__ = [
    "MarkdownFileError",
    "list_markdown_files",
    "read_markdown_file",
    "resolve_markdown_link",
]
