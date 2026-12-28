"""Deterministic asset manifest (path -> SHA-256) for shipped resources."""

from __future__ import annotations

import hashlib
from pathlib import Path

from ...config import assets_root

EXCLUDED = frozenset({"__pycache__", ".pytest_cache", ".mypy_cache", "node_modules", ".git"})


def asset_manifest(root: Path | None = None) -> dict[str, str]:
    base = (root or assets_root()).resolve()
    manifest: dict[str, str] = {}
    if not base.is_dir():
        return manifest
    for path in sorted(base.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        if any(part in EXCLUDED for part in path.relative_to(base).parts):
            continue
        manifest[path.relative_to(base).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return manifest
