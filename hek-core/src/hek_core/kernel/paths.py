"""Path safety helpers: containment, normalization and link detection."""

from __future__ import annotations

import os
import stat
from pathlib import Path


class PathSafetyError(ValueError):
    """Raised when a target escapes the allowed root or is an unsafe link."""


def is_path_link(path: Path) -> bool:
    try:
        info = path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_reparse_tag", 0))


def normalize_posix(value: str) -> str:
    text = value.strip().replace("\\", "/")
    if not text or text.startswith("/") or re_drive(text) or ".." in [p for p in text.split("/") if p]:
        raise PathSafetyError(f"path must be relative and normalized: {value!r}")
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if not parts:
        raise PathSafetyError(f"path is empty: {value!r}")
    return "/".join(parts)


def re_drive(text: str) -> bool:
    return len(text) >= 2 and text[1] == ":" and text[0].isalpha()


def ensure_within(root: Path, target: Path) -> Path:
    resolved_root = Path(os.path.abspath(root))
    resolved_target = Path(os.path.abspath(target))
    try:
        resolved_target.relative_to(resolved_root)
    except ValueError as exc:
        raise PathSafetyError(f"target escapes root: {target}") from exc
    return resolved_target


def ensure_safe_target(root: Path, target: Path) -> Path:
    """Reject escaping targets and symlinks/reparse points in any component."""
    root_abs = Path(os.path.abspath(root))
    target_abs = ensure_within(root_abs, target)
    current = root_abs
    for part in target_abs.relative_to(root_abs).parts:
        current = current / part
        if is_path_link(current):
            raise PathSafetyError(f"refusing to follow symlinked path: {current}")
    return target_abs


def resolve_input_path(root: Path, value: str) -> Path:
    """Resolve a user-supplied path against root and require containment."""
    candidate = Path(value)
    if not candidate.is_absolute():
        candidate = root / candidate
    try:
        resolved = candidate.resolve()
    except OSError as exc:
        raise PathSafetyError(f"cannot resolve path: {value}") from exc
    root_resolved = root.resolve()
    try:
        resolved.relative_to(root_resolved)
    except ValueError as exc:
        raise PathSafetyError(f"target escapes project root: {value}") from exc
    return resolved
