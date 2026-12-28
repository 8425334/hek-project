"""Plan/Apply/Receipt primitives: target snapshots, plan_id and operation locks."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

from .paths import is_path_link


@dataclass(frozen=True)
class Action:
    kind: str
    target: str
    reason: str = ""
    source: str | None = None
    from_target: str | None = None
    expected_sha256: str | None = None
    content_digest: str | None = None
    content: str | None = None
    executable: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"kind": self.kind, "target": self.target, "reason": self.reason}
        for key in ("source", "from_target", "expected_sha256", "content_digest", "content", "executable"):
            value = getattr(self, key)
            if value is not None:
                data[key] = value
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Action":
        return cls(
            kind=str(data.get("kind", "")),
            target=str(data.get("target", "")),
            reason=str(data.get("reason", "")),
            source=data.get("source"),
            from_target=data.get("from_target"),
            expected_sha256=data.get("expected_sha256"),
            content_digest=data.get("content_digest"),
            content=data.get("content"),
            executable=data.get("executable"),
        )


@dataclass
class Plan:
    schema_version: int = 1
    status: str = "preview"
    project_root: str = ""
    tier: int = 2
    agent: str | None = None
    actions: list[Action] = field(default_factory=list)
    blocked: bool = False
    warnings: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    plan_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "status": self.status,
            "project_root": self.project_root,
            "tier": self.tier,
            "agent": self.agent,
            "actions": [action.to_dict() for action in self.actions],
            "blocked": self.blocked,
            "warnings": self.warnings,
            "errors": self.errors,
            "plan_id": self.plan_id,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Plan":
        plan = cls(
            schema_version=int(data.get("schema_version", 1)),
            status=str(data.get("status", "preview")),
            project_root=str(data.get("project_root", "")),
            tier=int(data.get("tier", 2)),
            agent=data.get("agent"),
            actions=[Action.from_dict(item) for item in data.get("actions", [])],
            blocked=bool(data.get("blocked", False)),
            warnings=list(data.get("warnings", [])),
            errors=list(data.get("errors", [])),
            plan_id=data.get("plan_id"),
        )
        return plan


def snapshot(path: Path, *, tree: bool = False) -> list[Any]:
    if is_path_link(path):
        try:
            return ["link", os.readlink(path)]
        except OSError:
            return ["reparse-point", getattr(path.lstat(), "st_reparse_tag", 0)]
    if path.is_file():
        return ["file", hashlib.sha256(path.read_bytes()).hexdigest()]
    if path.is_dir():
        if tree:
            return ["directory", {entry.name: snapshot(entry, tree=True) for entry in sorted(path.iterdir())}]
        return ["directory"]
    return ["absent" if not path.exists() else "special"]


def plan_id(root: Path, plan: dict[str, Any], *, targets: dict[str, bool]) -> str:
    """Bind a plan to the current bytes/links of every target it may touch."""
    files: dict[str, Any] = {}
    for relative, tree in sorted(targets.items()):
        if Path(relative).anchor or ".." in Path(relative).parts:
            raise OSError(f"invalid operation target: {relative}")
        target = root
        for component in Path(relative).parts:
            target /= component
            if is_path_link(target):
                break
        files[relative] = snapshot(target, tree=tree)
    content = json.dumps([plan, files], sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


@contextmanager
def operation_lock(root: Path) -> Iterator[None]:
    """Serialise project mutations across processes with kernel-release on exit."""
    key = hashlib.sha256(os.path.normcase(str(root.resolve())).encode("utf-8")).hexdigest()
    name = "hek-operation-locks" if os.name == "nt" else f"hek-operation-locks-{os.getuid()}"
    directory = Path(tempfile.gettempdir()) / name
    directory.mkdir(mode=0o700, exist_ok=True)
    if is_path_link(directory):
        raise OSError("operation lock directory must be a real directory")
    with (directory / key).open("a+b") as handle:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise OSError("another HEK write is running for this repository") from exc
        else:
            import fcntl

            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise OSError("another HEK write is running for this repository") from exc
        try:
            yield
        finally:
            if os.name == "nt":
                try:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            else:
                try:
                    fcntl.flock(handle, fcntl.LOCK_UN)
                except OSError:
                    pass
