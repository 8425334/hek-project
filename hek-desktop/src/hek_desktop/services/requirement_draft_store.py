"""Desktop-local draft store for the pre-creation requirement discussion.

Drafts never live in project repositories; they are stored per workspace under
the user's Desktop state directory with restrictive permissions and bounded
conversation history. Successful creation or explicit discard clears them.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

_DRAFT_VERSION = 1
_MAX_EVENTS = 160
_MAX_EVENT_TEXT = 8000
_KEY_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


def _now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def default_draft_root() -> Path:
    base = os.environ.get("HEK_GLOBAL_DIR")
    root = Path(base) if base else Path.home() / ".hek-desktop"
    return root / "v2" / "requirement-drafts"


def draft_key(workspace_id: str, root: str | Path = "") -> str:
    """Stable per-workspace file key (workspace id when safe, else root hash)."""
    candidate = str(workspace_id or "").strip()
    if candidate and _KEY_RE.match(candidate):
        return candidate
    normalized = os.path.normcase(str(Path(root).resolve())) if root else ""
    if normalized:
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]
    return "workspace"


def _bounded_event(event: dict[str, Any]) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for key, value in event.items():
        if isinstance(value, str) and len(value) > _MAX_EVENT_TEXT:
            value = value[:_MAX_EVENT_TEXT]
        if key in ("type", "text", "detail", "icon", "agent", "title", "id") or key in (
            "options",
            "live",
            "time",
        ):
            cleaned[key] = value
    return cleaned


class RequirementDraftStore:
    def __init__(self, base_dir: str | Path | None = None) -> None:
        self._base = Path(base_dir) if base_dir is not None else default_draft_root()

    @property
    def base_dir(self) -> Path:
        return self._base

    def path_for(self, key: str) -> Path:
        safe = key if _KEY_RE.match(str(key or "")) else hashlib.sha256(
            str(key or "").encode("utf-8")
        ).hexdigest()[:16]
        return self._base / f"{safe}.json"

    def load(self, key: str) -> dict[str, Any] | None:
        path = self.path_for(key)
        if not path.is_file():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(payload, dict) or payload.get("version") != _DRAFT_VERSION:
            return None
        return payload

    def save(self, key: str, draft: dict[str, Any]) -> Path:
        events: list[dict[str, Any]] = []
        raw_events = draft.get("events")
        if isinstance(raw_events, list):
            events = [
                _bounded_event(dict(item))
                for item in raw_events
                if isinstance(item, dict)
            ][-_MAX_EVENTS:]
        raw_form = draft.get("form")
        form = dict(raw_form) if isinstance(raw_form, dict) else {}
        payload = {
            "version": _DRAFT_VERSION,
            "workspace_id": str(draft.get("workspace_id") or ""),
            "primary_root": str(draft.get("primary_root") or ""),
            "events": events,
            "form": form,
            "updated_at": _now(),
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


__all__ = ["RequirementDraftStore", "default_draft_root", "draft_key"]
