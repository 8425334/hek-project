"""Deterministic inputs digest bound to gate-report v1 evidence.

Gate reports record ``effective_config_digest`` so configuration drift
invalidates them. This module adds a second, optional digest covering the
change artifacts and governed source changes the gates reviewed, so editing
design/specs or source files after a review/sync gate run marks the report
stale until gates are rerun.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from ..governance import changed_source_files


def _file_digest(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return "missing"


def change_inputs_digest(root: Path | str, change_id: str) -> str:
    """Return a sha256 digest of change artifacts plus governed source files."""
    root = Path(root)
    change_dir = root / "openspec" / "changes" / change_id
    entries: list[tuple[str, str]] = []
    for name in ("proposal.md", "design.md"):
        target = change_dir / name
        if target.is_file():
            entries.append((f"change/{name}", _file_digest(target)))
    specs_dir = change_dir / "specs"
    if specs_dir.is_dir():
        for path in sorted(specs_dir.rglob("*.md")):
            if path.is_file():
                relative = path.relative_to(change_dir).as_posix()
                entries.append((f"change/{relative}", _file_digest(path)))
    try:
        changed, _source = changed_source_files(root)
    except Exception:  # noqa: BLE001 - digest must stay deterministic
        changed = []
    for relative in changed:
        entries.append((f"source/{relative}", _file_digest(root / relative)))
    entries.sort()
    payload = "".join(f"{name}\0{digest}\n" for name, digest in entries).encode("utf-8")
    return "sha256:" + hashlib.sha256(payload).hexdigest()


__all__ = ["change_inputs_digest"]
