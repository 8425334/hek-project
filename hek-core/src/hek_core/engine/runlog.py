"""Append-only agent run ledger with bounded, redacted events and artifacts.

Every agent turn can create one run directory under the global HEK directory::

    <HEK_GLOBAL_DIR>/runs/<project-key>/<run_id>/
        meta.json       # run id, kind, status, timestamps, redacted metadata
        events.jsonl    # ordered events (seq + ts + kind + redacted data)
        result.txt ...  # optional named artifacts (bounded, redacted)

The ledger complements the project operation log, skill audit events and gate
reports with a machine-readable record of what an agent turn actually did.
Event kinds come from a closed enumeration so typos surface early; free-text
fields are truncated and redacted before writing, and every file is bounded.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..config import global_dir
from ..kernel.redact import redact_text, redact_value
from ..kernel.versioning import utc_now

RUNS_DIRNAME = "runs"
SCHEMA_VERSION = 1
RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")
ARTIFACT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
EVENT_TYPES = frozenset(
    {
        "run_start",
        "turn_start",
        "turn_end",
        "status",
        "progress",
        "message",
        "tool_call",
        "tool_result",
        "permission",
        "policy",
        "model_call",
        "artifact",
        "error",
        "run_end",
    }
)
MAX_EVENTS = 2000
MAX_EVENT_DATA_BYTES = 8192
MAX_TEXT_CHARS = 4000
MAX_PREVIEW_CHARS = 300
MAX_ARTIFACT_BYTES = 2 * 1024 * 1024
MAX_LIST_ITEMS = 50
MAX_ARTIFACTS = 20


class RunLogError(ValueError):
    """Raised for invalid run ids, event kinds or artifact names."""


def runs_root(root: Path | str) -> Path:
    resolved = Path(root).resolve()
    key = hashlib.sha256(os.path.normcase(str(resolved)).encode("utf-8")).hexdigest()[:16]
    return global_dir() / RUNS_DIRNAME / key


def _validate_run_id(run_id: str) -> str:
    value = str(run_id or "").strip()
    if not RUN_ID_RE.match(value):
        raise RunLogError(f"invalid run id: {run_id!r}")
    return value


def run_dir(root: Path | str, run_id: str) -> Path:
    return runs_root(root) / _validate_run_id(run_id)


def _new_run_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    return f"run-{stamp}-{os.urandom(4).hex()}"


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_bytes(data)
    os.replace(temp, path)


def _truncate_text(text: str) -> str:
    value = redact_text(str(text))
    if len(value) > MAX_TEXT_CHARS:
        value = value[:MAX_TEXT_CHARS] + "…[truncated]"
    return value


def _sanitize(value: Any, *, depth: int = 0) -> Any:
    if depth > 5:
        return "<max-depth>"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return _truncate_text(value)
    if isinstance(value, Path):
        return _truncate_text(str(value))
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for index, (key, item) in enumerate(value.items()):
            if index >= MAX_LIST_ITEMS:
                break
            result[str(key)[:128]] = _sanitize(item, depth=depth + 1)
        return result
    if isinstance(value, (list, tuple, set)):
        return [_sanitize(item, depth=depth + 1) for item in list(value)[:MAX_LIST_ITEMS]]
    return _truncate_text(str(value))


def _bounded_data(data: dict[str, Any]) -> dict[str, Any]:
    sanitized = _sanitize(data)
    encoded = json.dumps(sanitized, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if len(encoded.encode("utf-8")) <= MAX_EVENT_DATA_BYTES:
        return sanitized
    preview = redact_text(encoded)
    return {
        "truncated": True,
        "preview": preview[: MAX_EVENT_DATA_BYTES // 2],
    }


class RunRecorder:
    """Writer for one run directory; append-only events and bounded artifacts."""

    def __init__(
        self,
        root: Path | str,
        *,
        run_id: str | None = None,
        kind: str = "agent_turn",
        metadata: dict[str, Any] | None = None,
    ) -> None:
        self.root = Path(root).resolve()
        self.run_id = _validate_run_id(run_id) if run_id else _new_run_id()
        self.directory = run_dir(self.root, self.run_id)
        self.directory.mkdir(parents=True, exist_ok=True)
        self._events_path = self.directory / "events.jsonl"
        self._meta_path = self.directory / "meta.json"
        self._count = 0
        self._artifacts: list[str] = []
        self._truncated = False
        now = utc_now()
        self.meta: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "run_id": self.run_id,
            "kind": str(kind or "agent_turn")[:64],
            "status": "running",
            "outcome": "",
            "started_at": now,
            "finished_at": "",
            "project_root": str(self.root),
            "artifacts": [],
        }
        if metadata:
            for key, value in metadata.items():
                self.meta[str(key)[:64]] = _sanitize(value)
        self._write_meta()
        self.event("run_start", kind=self.meta["kind"])

    def _write_meta(self) -> None:
        payload = json.dumps(self.meta, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        _atomic_write(self._meta_path, payload.encode("utf-8"))

    def event(self, event_kind: str, /, **data: Any) -> dict[str, Any] | None:
        if event_kind not in EVENT_TYPES:
            raise RunLogError(f"unknown runlog event kind: {event_kind!r}")
        if self._count >= MAX_EVENTS:
            if not self._truncated:
                self._truncated = True
                self.meta["events_truncated"] = True
                self._write_meta()
            return None
        self._count += 1
        entry = {
            "seq": self._count,
            "ts": utc_now(),
            "kind": event_kind,
            "data": _bounded_data(data),
        }
        line = json.dumps(redact_value(entry), ensure_ascii=False, separators=(",", ":")) + "\n"
        with self._events_path.open("a", encoding="utf-8") as handle:
            handle.write(line)
        return entry

    def artifact(self, name: str, content: str | bytes, *, append: bool = False) -> dict[str, Any] | None:
        clean_name = str(name or "").strip()
        if not ARTIFACT_NAME_RE.match(clean_name):
            raise RunLogError(f"invalid artifact name: {name!r}")
        if clean_name not in self._artifacts and len(self._artifacts) >= MAX_ARTIFACTS:
            return None
        if isinstance(content, bytes):
            raw = content[:MAX_ARTIFACT_BYTES]
        else:
            raw = _truncate_text(str(content))[:MAX_ARTIFACT_BYTES].encode("utf-8")
        truncated = len(raw) >= MAX_ARTIFACT_BYTES
        target = self.directory / clean_name
        if append and target.is_file():
            existing = target.read_bytes()
            room = max(0, MAX_ARTIFACT_BYTES - len(existing))
            if room <= 0:
                truncated = True
            else:
                chunk = raw[:room]
                truncated = truncated or len(raw) > room
                _atomic_write(target, existing + chunk)
        else:
            _atomic_write(target, raw)
        if clean_name not in self._artifacts:
            self._artifacts.append(clean_name)
            self.meta["artifacts"] = list(self._artifacts)
            self._write_meta()
        self.event(
            "artifact",
            name=clean_name,
            bytes=len(raw),
            truncated=truncated,
            append=bool(append),
        )
        return {"name": clean_name, "bytes": len(raw), "truncated": truncated}

    def update_meta(self, **fields: Any) -> None:
        for key, value in fields.items():
            self.meta[str(key)[:64]] = _sanitize(value)
        self._write_meta()

    def finish(self, outcome: str = "completed", **extra: Any) -> None:
        payload = {"outcome": str(outcome or "completed"), **extra}
        self.event("run_end", **payload)
        self.meta["status"] = "finished"
        self.meta["outcome"] = str(outcome or "completed")
        self.meta["finished_at"] = utc_now()
        for key, value in extra.items():
            self.meta[str(key)[:64]] = _sanitize(value)
        self._write_meta()

    def close(self) -> None:
        if self.meta.get("status") != "finished":
            self.finish("cancelled")


def new_run(
    root: Path | str,
    *,
    run_id: str | None = None,
    kind: str = "agent_turn",
    metadata: dict[str, Any] | None = None,
) -> RunRecorder:
    return RunRecorder(root, run_id=run_id, kind=kind, metadata=metadata)


def read_run(root: Path | str, run_id: str) -> dict[str, Any]:
    directory = run_dir(root, run_id)
    meta: dict[str, Any] = {}
    events: list[dict[str, Any]] = []
    artifacts: list[str] = []
    meta_path = directory / "meta.json"
    if meta_path.is_file():
        try:
            payload = json.loads(meta_path.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                meta = payload
        except (OSError, ValueError):
            meta = {}
    events_path = directory / "events.jsonl"
    if events_path.is_file():
        try:
            lines = events_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = []
        for line in lines:
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict):
                events.append(item)
    if directory.is_dir():
        artifacts = sorted(
            path.name
            for path in directory.iterdir()
            if path.is_file() and path.name not in ("meta.json", "events.jsonl")
        )
    return {
        "run_id": run_id,
        "exists": directory.is_dir(),
        "meta": meta,
        "events": events,
        "artifacts": artifacts,
    }


def list_runs(root: Path | str, *, limit: int = 50) -> list[dict[str, Any]]:
    base = runs_root(root)
    if not base.is_dir():
        return []
    runs: list[dict[str, Any]] = []
    try:
        entries = sorted(base.iterdir(), key=lambda item: item.stat().st_mtime, reverse=True)
    except OSError:
        return []
    for entry in entries:
        if not entry.is_dir() or not RUN_ID_RE.match(entry.name):
            continue
        meta_path = entry / "meta.json"
        meta: dict[str, Any] = {}
        if meta_path.is_file():
            try:
                payload = json.loads(meta_path.read_text(encoding="utf-8"))
                if isinstance(payload, dict):
                    meta = payload
            except (OSError, ValueError):
                meta = {}
        runs.append({"run_id": entry.name, "meta": meta})
        if len(runs) >= max(1, int(limit)):
            break
    return runs


__all__ = [
    "ARTIFACT_NAME_RE",
    "EVENT_TYPES",
    "MAX_ARTIFACT_BYTES",
    "MAX_EVENTS",
    "MAX_EVENT_DATA_BYTES",
    "RUN_ID_RE",
    "RunLogError",
    "RunRecorder",
    "list_runs",
    "new_run",
    "read_run",
    "run_dir",
    "runs_root",
]
