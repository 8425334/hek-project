"""Desktop-local workbench conversation history store.

All conversations live in one global store under the user's Desktop state
directory (``<global HEK dir>/v2/conversations/workbench.json``), each carrying
its ``project_path`` / ``project_name`` / ``workspace_id`` so the workbench can
group history by project. Legacy per-workspace ``<key>.json`` (v1) files are
read and migrated on first load. Files have restrictive permissions and bounded
event/title history, and live outside project repositories.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

_VERSION = 1
_WORKBENCH_VERSION = 2
WORKBENCH_KEY = "workbench"
_MAX_CONVERSATIONS = 100
_MAX_EVENTS = 240
_MAX_EVENT_TEXT = 20000
_MAX_LIST_ITEMS = 200
_KEY_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_ALLOWED_EVENT_KEYS = {
    "type",
    "text",
    "detail",
    "icon",
    "agent",
    "title",
    "id",
    "time",
    "options",
    "actions",
    "live",
    "collapsed",
    "status",
    "ok",
    "action_id",
    "action_label",
    "action_icon",
    "operation",
    "kind",
    "resolved",
    "cancelled",
    "selected",
    "expanded",
    "tools",
}


def _now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def default_conversation_root() -> Path:
    base = os.environ.get("HEK_GLOBAL_DIR")
    root = Path(base) if base else Path.home() / ".hek-desktop"
    return root / "v2" / "conversations"


def conversation_key(workspace_id: str, root: str | Path = "") -> str:
    """Stable per-workspace file key (workspace id when safe, else root hash)."""
    candidate = str(workspace_id or "").strip()
    if candidate and _KEY_RE.match(candidate):
        return candidate
    normalized = os.path.normcase(str(Path(root).resolve())) if root else ""
    if normalized:
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]
    return "workspace"


def _bound_value(value: Any, *, depth: int = 0) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value[:_MAX_EVENT_TEXT]
    if depth >= 3:
        return None
    if isinstance(value, list):
        items = [_bound_value(item, depth=depth + 1) for item in value[:_MAX_LIST_ITEMS]]
        return [item for item in items if item is not None]
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                continue
            cleaned = _bound_value(item, depth=depth + 1)
            if cleaned is not None:
                result[key] = cleaned
        return result
    return None


def _clean_event(event: dict[str, Any]) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for key in _ALLOWED_EVENT_KEYS:
        if key in event:
            value = _bound_value(event[key])
            if value is not None:
                cleaned[key] = value
    return cleaned


def _normalize_permission_mode(value: Any) -> str:
    text = str(value or "").strip().lower().replace("_", "-")
    if text.startswith("--"):
        text = text[2:]
    if text in ("approve-all", "approve-reads", "deny-all"):
        return text
    return "approve-all"


def _normalize_conversation(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    conversation_id = str(raw.get("id") or "").strip()
    if not conversation_id:
        return None
    events: list[dict[str, Any]] = []
    raw_events = raw.get("events")
    if isinstance(raw_events, list):
        for item in raw_events:
            if isinstance(item, dict):
                event = _clean_event(item)
                if event:
                    events.append(event)
    events = events[-_MAX_EVENTS:]
    return {
        "id": conversation_id,
        "title": str(raw.get("title") or "")[:200],
        "created_at": str(raw.get("created_at") or _now()),
        "updated_at": str(raw.get("updated_at") or _now()),
        "project_path": str(raw.get("project_path") or "")[:1024],
        "project_name": str(raw.get("project_name") or "")[:200],
        "workspace_id": str(raw.get("workspace_id") or "")[:128],
        "permission_mode": _normalize_permission_mode(raw.get("permission_mode")),
        "events": events,
    }


def empty_state(workspace_id: str = "", *, version: int = _VERSION) -> dict[str, Any]:
    return {
        "version": version,
        "workspace_id": str(workspace_id or ""),
        "active_id": "",
        "conversations": [],
    }


def _is_workbench_key(key: str) -> bool:
    return str(key or "").strip() == WORKBENCH_KEY


class ConversationStore:
    """JSON-backed per-workspace conversation store."""

    def __init__(self, base_dir: str | Path | None = None) -> None:
        self._base = (
            Path(base_dir) if base_dir is not None else default_conversation_root()
        )

    @property
    def base_dir(self) -> Path:
        return self._base

    def path_for(self, key: str) -> Path:
        safe = (
            key
            if _KEY_RE.match(str(key or ""))
            else hashlib.sha256(str(key or "").encode("utf-8")).hexdigest()[:16]
        )
        return self._base / f"{safe}.json"

    def load(self, key: str = WORKBENCH_KEY) -> dict[str, Any]:
        workbench = _is_workbench_key(key)
        version = _WORKBENCH_VERSION if workbench else _VERSION
        path = self.path_for(key)
        state = empty_state(version=version)
        if not path.is_file():
            return self._migrate_legacy(workbench=workbench) if workbench else state
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return state
        if not isinstance(payload, dict) or payload.get("version") != version:
            return state
        conversations: list[dict[str, Any]] = []
        raw_conversations = payload.get("conversations")
        if isinstance(raw_conversations, list):
            for item in raw_conversations:
                conversation = _normalize_conversation(item)
                if conversation is not None and not any(
                    existing["id"] == conversation["id"] for existing in conversations
                ):
                    conversations.append(conversation)
        conversations = conversations[:_MAX_CONVERSATIONS]
        active_id = str(payload.get("active_id") or "")
        if conversations and not any(item["id"] == active_id for item in conversations):
            active_id = conversations[0]["id"]
        result = empty_state(version=version)
        result["workspace_id"] = str(payload.get("workspace_id") or "")
        result["active_id"] = active_id
        result["conversations"] = conversations
        return result

    def _migrate_legacy(self, *, workbench: bool) -> dict[str, Any]:
        """Import legacy per-workspace v1 conversation files into the global store."""
        state = empty_state(version=_WORKBENCH_VERSION)
        if not workbench or not self._base.is_dir():
            return state
        conversations: list[dict[str, Any]] = []
        seen: set[str] = set()
        preferred_active: list[str] = []
        try:
            paths = sorted(self._base.glob("*.json"))
        except OSError:
            return state
        for path in paths:
            if path.name == f"{WORKBENCH_KEY}.json":
                continue
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(payload, dict) or payload.get("version") != _VERSION:
                continue
            workspace_id = str(payload.get("workspace_id") or "")
            raw = payload.get("conversations")
            if not isinstance(raw, list):
                continue
            preferred_active.append(str(payload.get("active_id") or ""))
            for item in raw:
                conversation = _normalize_conversation(item)
                if conversation is None or conversation["id"] in seen:
                    continue
                conversation["workspace_id"] = workspace_id
                seen.add(conversation["id"])
                conversations.append(conversation)
        conversations.sort(key=lambda item: str(item.get("updated_at") or ""), reverse=True)
        state["conversations"] = conversations[:_MAX_CONVERSATIONS]
        if conversations:
            active_id = next(
                (
                    candidate
                    for candidate in reversed(preferred_active)
                    if any(item["id"] == candidate for item in conversations)
                ),
                "",
            )
            state["active_id"] = active_id or str(conversations[0]["id"])
        return state

    def save(self, key: str = WORKBENCH_KEY, state: dict[str, Any] | None = None) -> Path:
        if state is None:
            state, key = key, WORKBENCH_KEY
        workbench = _is_workbench_key(key)
        version = _WORKBENCH_VERSION if workbench else _VERSION
        conversations: list[dict[str, Any]] = []
        raw_conversations = state.get("conversations")
        if isinstance(raw_conversations, list):
            for item in raw_conversations:
                conversation = _normalize_conversation(item)
                if conversation is not None:
                    conversations.append(conversation)
        conversations = conversations[:_MAX_CONVERSATIONS]
        active_id = str(state.get("active_id") or "")
        if conversations and not any(item["id"] == active_id for item in conversations):
            active_id = conversations[0]["id"]
        payload = {
            "version": version,
            "workspace_id": str(state.get("workspace_id") or ""),
            "active_id": active_id,
            "updated_at": _now(),
            "conversations": conversations,
        }
        path = self.path_for(key)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_name(path.name + ".tmp")
            temp.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            try:
                os.chmod(temp, 0o600)
            except OSError:
                pass
            os.replace(temp, path)
        except OSError:
            raise
        return path

    def clear(self, key: str) -> bool:
        path = self.path_for(key)
        try:
            path.unlink(missing_ok=True)
            return True
        except OSError:
            return False


__all__ = [
    "ConversationStore",
    "WORKBENCH_KEY",
    "conversation_key",
    "default_conversation_root",
    "empty_state",
]
