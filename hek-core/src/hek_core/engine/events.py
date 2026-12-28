"""Durable per-project event stream for real-time Desktop updates.

Events are appended as newline-delimited JSON under the global HEK directory
(``<global>/events/<project-key>.jsonl``) so uninitialized projects are never
modified. Core engines emit events for onboarding state transitions,
MCP-originated Desktop requests, lifecycle updates and project
install/upgrade/uninstall operations; the Desktop watches the log and reacts
immediately instead of polling project state files.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from ..config import global_dir
from ..kernel.versioning import utc_now
from .desktop_requests import root_key

EVENT_SCHEMA_VERSION = 1
MAX_EVENT_LOG_BYTES = 1024 * 1024
KEEP_LINES_ON_TRIM = 500


def _norm_root(root: Path | str) -> Path:
    return Path(root).resolve()


def event_log_dir() -> Path:
    return global_dir() / "events"


def event_log_path(root: Path | str) -> Path:
    return event_log_dir() / f"{root_key(_norm_root(root))}.jsonl"


def _trim_if_needed(path: Path) -> None:
    try:
        if path.stat().st_size <= MAX_EVENT_LOG_BYTES:
            return
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        kept = lines[-KEEP_LINES_ON_TRIM:]
        temp = path.with_name(path.name + ".tmp")
        temp.write_text("\n".join(kept) + "\n", encoding="utf-8")
        os.replace(temp, path)
    except OSError:
        pass


def emit_event(root: Path | str, event_type: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
    """Append one event for a project. Best-effort: never breaks domain calls."""
    root_path = _norm_root(root)
    record: dict[str, Any] = {
        "schema_version": EVENT_SCHEMA_VERSION,
        "at": utc_now(),
        "type": str(event_type),
        "project_root": str(root_path),
        "data": dict(data or {}),
    }
    path = event_log_path(root_path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
        _trim_if_needed(path)
    except OSError:
        pass
    return record


def read_events(
    root: Path | str,
    *,
    after_offset: int = 0,
) -> tuple[list[dict[str, Any]], int, bool]:
    """Read complete events appended after a byte offset.

    Returns ``(events, new_offset, exists)``. If the log shrank (rotated or
    removed), reading restarts from byte 0. A trailing partial line is left
    for the next read (its bytes are not consumed).
    """
    path = event_log_path(_norm_root(root))
    try:
        size = path.stat().st_size
    except OSError:
        return [], 0, False
    offset = int(after_offset)
    if offset < 0 or offset > size:
        offset = 0
    try:
        with path.open("rb") as handle:
            handle.seek(offset)
            raw = handle.read()
    except OSError:
        return [], offset, True
    if not raw:
        return [], offset, True
    last_newline = raw.rfind(b"\n")
    if last_newline < 0:
        return [], offset, True
    complete = raw[: last_newline + 1]
    new_offset = offset + len(complete)
    events: list[dict[str, Any]] = []
    for line in complete.decode("utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except ValueError:
            continue
        if not isinstance(payload, dict):
            continue
        if payload.get("schema_version") != EVENT_SCHEMA_VERSION:
            continue
        if not isinstance(payload.get("type"), str):
            continue
        events.append(payload)
    return events, new_offset, True


__all__ = [
    "EVENT_SCHEMA_VERSION",
    "emit_event",
    "event_log_dir",
    "event_log_path",
    "read_events",
]
