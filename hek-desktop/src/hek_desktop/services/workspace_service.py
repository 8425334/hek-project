"""Local V2 workspace store.

V2 is intentionally incompatible with V1 data: it stores a small, plain list
of workspaces under ``~/.hek-desktop/v2/workspaces.json`` (override with
``HEK_DESKTOP_V2_DATA``).  The class is deliberately synchronous so it can
be called from worker threads via ``async_task.submit``; later it can be
replaced by a Core-backed implementation without touching the pages.
"""

from __future__ import annotations

import getpass
import json
import os
import re
import shutil
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from ..i18n import tr

NAME_MAX_LENGTH = 30
WORKSPACE_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")
AGENT_LANGUAGE_VALUES: tuple[str, ...] = ("", "auto", "en", "zh-CN")
_SCHEMA_VERSION = 3


class WorkspaceError(RuntimeError):
    """Base error for workspace operations."""


class WorkspaceNotFound(WorkspaceError):
    """The workspace does not exist (deleted, never created, or inaccessible)."""


class WorkspaceValidationError(WorkspaceError, ValueError):
    """Invalid workspace input (for example an empty or overly long name)."""


class WorkspaceExistsError(WorkspaceValidationError):
    """A workspace with the same name already exists."""


@dataclass(frozen=True)
class Workspace:
    workspace_id: str
    name: str
    path: str = ""
    owner: str = ""
    created_at: str = ""
    agent_language: str = ""


def default_store_path() -> Path:
    override = os.environ.get("HEK_DESKTOP_V2_DATA")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".hek-desktop" / "v2" / "workspaces.json"


def validate_workspace_name(name: str) -> str:
    normalized = (name or "").strip()
    if not normalized:
        raise WorkspaceValidationError(tr("create.error_empty"))
    if len(normalized) > NAME_MAX_LENGTH:
        raise WorkspaceValidationError(tr("error.name_too_long", max=NAME_MAX_LENGTH))
    return normalized


def default_owner() -> str:
    try:
        username = getpass.getuser().strip()
    except Exception:  # noqa: BLE001 - environment may not expose a username
        username = ""
    if username:
        return username
    return (os.environ.get("USERNAME") or os.environ.get("USER") or "").strip()


def validate_workspace_id(value: str) -> str:
    candidate = (value or "").strip()
    if not candidate:
        raise WorkspaceValidationError(tr("create.error_id_empty"))
    if not WORKSPACE_ID_PATTERN.fullmatch(candidate):
        raise WorkspaceValidationError(tr("error.id_invalid", id=candidate))
    return candidate


def new_workspace_id(existing_ids: set[str]) -> str:
    while True:
        candidate = f"ws-{uuid.uuid4().hex[:10]}"
        if WORKSPACE_ID_PATTERN.fullmatch(candidate) and candidate not in existing_ids:
            return candidate


def validate_workspace_path(path: str) -> str:
    raw = (path or "").strip()
    if not raw:
        raise WorkspaceValidationError(tr("create.error_path_empty"))
    try:
        candidate = Path(raw).expanduser()
        is_directory = candidate.is_dir()
    except (OSError, ValueError):
        is_directory = False
    if not is_directory:
        raise WorkspaceValidationError(tr("error.path_invalid", path=raw))
    return str(candidate.resolve())


def validate_agent_language(value: str | None) -> str:
    normalized = str(value or "").strip()
    if normalized not in AGENT_LANGUAGE_VALUES:
        raise WorkspaceValidationError(
            tr("error.agent_language_invalid", value=normalized)
        )
    return normalized


def normalize_agent_language(value: object) -> str:
    """Read-path normalization: unknown stored values fall back to inherit."""
    normalized = str(value or "").strip()
    return normalized if normalized in AGENT_LANGUAGE_VALUES else ""


class WorkspaceService:
    """Thread-safe JSON-backed workspace store."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path is not None else default_store_path()
        self._lock = threading.RLock()

    # ── reads ─────────────────────────────────────────────────────────────
    def list_workspaces(self) -> list[Workspace]:
        with self._lock:
            return self._load_unlocked()

    def get_workspace(self, workspace_id: str) -> Workspace:
        key = (workspace_id or "").strip()
        if not key:
            raise WorkspaceNotFound(tr("error.not_found"))
        with self._lock:
            for workspace in self._load_unlocked():
                if workspace.workspace_id == key:
                    return workspace
        raise WorkspaceNotFound(tr("error.not_found_id", id=key))

    def name_exists(self, name: str) -> bool:
        normalized = (name or "").strip().casefold()
        if not normalized:
            return False
        with self._lock:
            return any(item.name.casefold() == normalized for item in self._load_unlocked())

    # ── writes ────────────────────────────────────────────────────────────
    def create_workspace(
        self,
        name: str,
        path: str,
        *,
        workspace_id: str = "",
        owner: str = "",
    ) -> Workspace:
        normalized = validate_workspace_name(name)
        resolved_path = validate_workspace_path(path)
        normalized_owner = (owner or "").strip() or default_owner()
        requested_id = (workspace_id or "").strip()
        if requested_id:
            requested_id = validate_workspace_id(requested_id)
        with self._lock:
            items = self._load_unlocked()
            if any(item.name.casefold() == normalized.casefold() for item in items):
                raise WorkspaceExistsError(tr("error.name_exists", name=normalized))
            existing_ids = {item.workspace_id for item in items}
            if requested_id:
                if requested_id in existing_ids:
                    raise WorkspaceExistsError(tr("error.id_exists", id=requested_id))
                workspace_id_value = requested_id
            else:
                workspace_id_value = new_workspace_id(existing_ids)
            workspace = Workspace(
                workspace_id=workspace_id_value,
                name=normalized,
                path=resolved_path,
                owner=normalized_owner,
                created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            )
            items.append(workspace)
            self._save_unlocked(items)
            return workspace

    def update_workspace(
        self,
        workspace_id: str,
        *,
        name: str | None = None,
        owner: str | None = None,
        path: str | None = None,
        agent_language: str | None = None,
    ) -> Workspace:
        """Atomically update selected fields of an existing workspace record."""
        key = (workspace_id or "").strip()
        if not key:
            raise WorkspaceNotFound(tr("error.not_found"))
        new_name = validate_workspace_name(name) if name is not None else None
        new_owner: str | None = None
        if owner is not None:
            new_owner = str(owner).strip() or default_owner()
        new_path = validate_workspace_path(path) if path is not None else None
        new_agent_language = (
            validate_agent_language(agent_language) if agent_language is not None else None
        )
        with self._lock:
            items = self._load_unlocked()
            target_index = -1
            for index, item in enumerate(items):
                if item.workspace_id == key:
                    target_index = index
                    break
            if target_index < 0:
                raise WorkspaceNotFound(tr("error.not_found_id", id=key))
            if new_name is not None:
                for index, item in enumerate(items):
                    if index == target_index:
                        continue
                    if item.name.casefold() == new_name.casefold():
                        raise WorkspaceExistsError(
                            tr("error.name_exists", name=new_name)
                        )
            current = items[target_index]
            updated = Workspace(
                workspace_id=current.workspace_id,
                name=new_name if new_name is not None else current.name,
                path=new_path if new_path is not None else current.path,
                owner=new_owner if new_owner is not None else current.owner,
                created_at=current.created_at,
                agent_language=(
                    new_agent_language
                    if new_agent_language is not None
                    else current.agent_language
                ),
            )
            items[target_index] = updated
            self._save_unlocked(items)
            return updated

    def delete_workspace(self, workspace_id: str, *, delete_directory: bool = False) -> Workspace:
        key = (workspace_id or "").strip()
        if not key:
            raise WorkspaceNotFound(tr("error.not_found"))
        with self._lock:
            items = self._load_unlocked()
            for index, workspace in enumerate(items):
                if workspace.workspace_id != key:
                    continue
                if delete_directory:
                    self._remove_workspace_directory(workspace.path)
                items.pop(index)
                self._save_unlocked(items)
                return workspace
        raise WorkspaceNotFound(tr("error.not_found_id", id=key))

    def _remove_workspace_directory(self, path: str) -> None:
        """Delete the workspace folder on disk; refuses protected locations."""
        raw = (path or "").strip()
        if not raw:
            return
        candidate = Path(raw).expanduser()
        try:
            if candidate.is_symlink():
                candidate.unlink()
                return
            if not candidate.exists():
                return
            if not candidate.is_dir():
                raise WorkspaceValidationError(tr("error.path_invalid", path=raw))
            resolved = candidate.resolve()
            home = Path.home().resolve()
            store = self.path.resolve()
            protected = (
                resolved == Path(resolved.anchor)
                or resolved == home
                or home.is_relative_to(resolved)
                or store.is_relative_to(resolved)
            )
            if protected:
                raise WorkspaceValidationError(tr("error.path_delete_forbidden", path=raw))
            shutil.rmtree(candidate)
        except WorkspaceValidationError:
            raise
        except OSError as exc:
            raise WorkspaceError(tr("error.path_delete_failed", error=exc)) from exc

    # ── internals ─────────────────────────────────────────────────────────
    def _load_unlocked(self) -> list[Workspace]:
        if not self.path.is_file():
            return []
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise WorkspaceError(tr("error.store_read", error=exc)) from exc
        raw = payload.get("workspaces") if isinstance(payload, dict) else payload
        if not isinstance(raw, list):
            raise WorkspaceError(tr("error.store_invalid"))
        result: list[Workspace] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            workspace_id = item.get("workspace_id")
            name = item.get("name")
            if not isinstance(workspace_id, str) or not workspace_id:
                continue
            if not isinstance(name, str) or not name:
                continue
            result.append(
                Workspace(
                    workspace_id=workspace_id,
                    name=name,
                    path=str(item.get("path") or ""),
                    owner=str(item.get("owner") or item.get("approver") or ""),
                    created_at=str(item.get("created_at") or ""),
                    agent_language=normalize_agent_language(item.get("agent_language")),
                )
            )
        return result

    def _save_unlocked(self, items: list[Workspace]) -> None:
        payload = {
            "schema_version": _SCHEMA_VERSION,
            "workspaces": [
                {
                    "workspace_id": item.workspace_id,
                    "name": item.name,
                    "path": item.path,
                    "owner": item.owner,
                    "created_at": item.created_at,
                    "agent_language": item.agent_language,
                }
                for item in items
            ],
        }
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_suffix(self.path.suffix + ".tmp")
            temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(temp, self.path)
        except OSError as exc:
            raise WorkspaceError(tr("error.store_write", error=exc)) from exc
