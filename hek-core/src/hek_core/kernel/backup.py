"""Pre-apply backups stored outside the repository in the user data directory.

Layout::

    <HEK_BACKUP_ROOT or ~/.hek-desktop/backups>/<repo-key>/<backup-id>/
        manifest.json
        files/<n>

Each backup is isolated per repository, created with 0600 permissions where the
platform supports it, and the most recent ``keep`` backups are retained.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .paths import PathSafetyError, ensure_safe_target, is_path_link
from .versioning import utc_now


def backup_root() -> Path:
    override = os.environ.get("HEK_BACKUP_ROOT")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".hek-desktop" / "backups"


def repo_key(root: Path) -> str:
    return hashlib.sha256(os.path.normcase(str(Path(root).resolve())).encode("utf-8")).hexdigest()[:16]


def repo_backup_dir(root: Path) -> Path:
    return backup_root() / repo_key(root)


def _make_id(operation: str) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    safe = "".join(char if char.isalnum() or char in "-" else "-" for char in operation)[:32] or "operation"
    return f"{stamp}-{safe}"


def _copy_tree(source: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    for path in sorted(source.rglob("*")):
        relative = path.relative_to(source)
        target = destination / relative
        if is_path_link(path):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(f"SYMLINK:{os.readlink(path)}", encoding="utf-8")
        elif path.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)


def create_backup(
    root: Path,
    targets: list[str],
    *,
    operation: str,
    plan_id: str | None = None,
    keep: int = 5,
) -> dict[str, Any]:
    """Back up the current state of ``targets`` (relative paths) before apply."""
    root = Path(root)
    directory = repo_backup_dir(root)
    directory.mkdir(parents=True, exist_ok=True)
    backup_id = _make_id(operation)
    backup_dir = directory / backup_id
    files_dir = backup_dir / "files"
    backup_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(backup_dir, 0o700)
    except OSError:
        pass
    entries: list[dict[str, Any]] = []
    for index, relative in enumerate(sorted(set(targets))):
        target = ensure_safe_target(root, root / relative)
        entry: dict[str, Any] = {"target": relative, "existed": False}
        if target.exists() or is_path_link(target):
            entry["existed"] = True
            stored = files_dir / f"{index:04d}"
            if target.is_dir() and not is_path_link(target):
                entry["kind"] = "directory"
                _copy_tree(target, stored)
            elif is_path_link(target):
                entry["kind"] = "symlink"
                stored.parent.mkdir(parents=True, exist_ok=True)
                stored.write_text(json.dumps({"link": os.readlink(target)}), encoding="utf-8")
                try:
                    os.chmod(stored, 0o600)
                except OSError:
                    pass
            else:
                entry["kind"] = "file"
                stored.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, stored)
                entry["sha256"] = hashlib.sha256(stored.read_bytes()).hexdigest()
                try:
                    os.chmod(stored, 0o600)
                except OSError:
                    pass
            entry["stored"] = stored.relative_to(backup_dir).as_posix()
        entries.append(entry)
    manifest = {
        "schema_version": 1,
        "id": backup_id,
        "operation": operation,
        "root": str(root.resolve()),
        "plan_id": plan_id,
        "created_at": utc_now(),
        "entries": entries,
    }
    (backup_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    _prune(directory, keep=keep)
    manifest["path"] = str(backup_dir)
    return manifest


def _prune(directory: Path, *, keep: int) -> None:
    if keep <= 0:
        return
    backups = sorted((item for item in directory.iterdir() if item.is_dir()), key=lambda item: item.name)
    for stale in backups[:-keep]:
        shutil.rmtree(stale, ignore_errors=True)


def list_backups(root: Path) -> list[dict[str, Any]]:
    directory = repo_backup_dir(root)
    if not directory.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for entry in sorted(directory.iterdir(), key=lambda item: item.name, reverse=True):
        manifest_path = entry / "manifest.json"
        if not manifest_path.is_file():
            continue
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(manifest, dict):
            manifest["path"] = str(entry)
            items.append(manifest)
    return items


def read_backup(root: Path, backup_id: str) -> dict[str, Any]:
    if "/" in backup_id or "\\" in backup_id or ".." in backup_id:
        raise PathSafetyError(f"invalid backup id: {backup_id}")
    path = repo_backup_dir(root) / backup_id / "manifest.json"
    if not path.is_file():
        raise FileNotFoundError(f"backup not found: {backup_id}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("backup manifest must be an object")
    data["path"] = str(path.parent)
    return data


def _cleanup_after_restore(
    root: Path, backup_id: str, removed_targets: list[str], operation: str | None = None
) -> None:
    """Remove the apply receipt and empty directories left by a rolled-back apply."""
    if operation == "onboarding.apply":
        agent_state = root / ".hek" / "state" / "agent-onboarding.json"
        try:
            agent_state.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass
    receipts_dir = root / ".hek" / "state" / "receipts"
    if receipts_dir.is_dir():
        for path in receipts_dir.glob("*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(data, dict) and data.get("backup_id") == backup_id:
                try:
                    path.unlink()
                except OSError:
                    pass
    candidates: set[Path] = set()
    for relative in removed_targets:
        parent = Path(relative).parent
        while str(parent) not in ("", "."):
            candidates.add(parent)
            parent = parent.parent
    hek_dir = root / ".hek"
    if hek_dir.is_dir():
        for directory in hek_dir.rglob("*"):
            if directory.is_dir():
                candidates.add(directory.relative_to(root))
        candidates.add(Path(".hek"))
    for relative in sorted(candidates, key=lambda item: len(item.parts), reverse=True):
        directory = root / relative
        try:
            if directory.is_dir() and not any(directory.iterdir()):
                directory.rmdir()
        except OSError:
            pass


def restore_backup(root: Path, backup_id: str) -> dict[str, Any]:
    """Restore targets recorded in a backup; returns per-target results."""
    root = Path(root)
    manifest = read_backup(root, backup_id)
    backup_dir = Path(manifest["path"])
    results: list[dict[str, Any]] = []
    removed_targets: list[str] = []
    for entry in manifest.get("entries", []):
        relative = entry["target"]
        target = ensure_safe_target(root, root / relative)
        stored = backup_dir / entry["stored"] if entry.get("stored") else None
        if not entry.get("existed"):
            if target.is_dir() and not is_path_link(target):
                shutil.rmtree(target, ignore_errors=True)
            elif target.exists() or is_path_link(target):
                target.unlink()
            results.append({"target": relative, "action": "removed", "status": "ok"})
            removed_targets.append(relative)
            continue
        if stored is None or not stored.exists():
            results.append({"target": relative, "action": "restore", "status": "error", "message": "backup content missing"})
            continue
        if target.is_dir() and not is_path_link(target):
            shutil.rmtree(target, ignore_errors=True)
        elif target.exists() or is_path_link(target):
            target.unlink()
        kind = entry.get("kind", "file")
        if kind == "directory":
            _copy_tree(stored, target)
        elif kind == "symlink":
            payload = json.loads(stored.read_text(encoding="utf-8"))
            os.symlink(payload.get("link", ""), target)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(stored, target)
        results.append({"target": relative, "action": "restore", "status": "ok"})
    _cleanup_after_restore(root, backup_id, removed_targets, manifest.get("operation"))
    return {"backup_id": backup_id, "operation": manifest.get("operation"), "results": results}
