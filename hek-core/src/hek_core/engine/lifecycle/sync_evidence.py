"""Sync evidence helper: pre-sync canonical spec snapshots and validation.

OpenSpec sync remains the lifecycle authority; v2 sync gate evidence is
``gate-report v1`` (stage sync). This module migrates v1's pre-sync snapshot
and source/destination digest evidence as an optional, validated artifact at
``openspec/changes/<id>/sync-evidence.json``.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

from ...kernel.paths import PathSafetyError, normalize_posix
from ...kernel.versioning import utc_now

SYNC_EVIDENCE_FILE = "sync-evidence.json"


def _diag(message: str, *, file: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {
        "code": "sync-evidence.invalid",
        "level": "blocked",
        "area": "lifecycle",
        "message": message,
        "remedy": "Record pre-sync snapshots and source/destination digests in sync-evidence.json (use the workflow template/capture helper)",
    }
    if file:
        item["file"] = file
    return item


def _sha256(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return "missing"


def _safe_relative(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return normalize_posix(value)
    except PathSafetyError:
        return None


def _capability_specs(change_dir: Path) -> list[tuple[str, str]]:
    """Return (capability, relative spec path) for change delta specs."""
    specs_dir = change_dir / "specs"
    if not specs_dir.is_dir():
        return []
    found: list[tuple[str, str]] = []
    for path in sorted(specs_dir.rglob("*.md")):
        relative = path.relative_to(change_dir).as_posix()
        parts = Path(relative).parts
        capability = parts[1] if len(parts) > 2 and parts[0] == "specs" else path.parent.name
        found.append((capability, relative))
    return found


def capture_pre_sync_snapshot(root: Path | str, change_id: str) -> dict[str, Any]:
    """Copy current canonical specs into change/evidence/pre-sync/<capability>/spec.md."""
    root = Path(root)
    change_dir = root / "openspec" / "changes" / change_id
    if not change_dir.is_dir():
        return {
            "status": "blocked",
            "exit_code": 2,
            "ok": False,
            "errors": [f"change not found: {change_id}"],
            "diagnostics": [_diag(f"change not found: {change_id}")],
        }
    targets: list[dict[str, Any]] = []
    for capability, source_relative in _capability_specs(change_dir):
        source_path = change_dir / source_relative
        destination_relative = f"openspec/specs/{capability}/spec.md"
        destination_path = root / destination_relative
        before_relative = f"evidence/pre-sync/{capability}/spec.md"
        before_path = change_dir / before_relative
        before_sha = "absent"
        if destination_path.is_file():
            before_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(destination_path, before_path)
            before_sha = _sha256(before_path)
        targets.append(
            {
                "capability": capability,
                "source": source_relative,
                "destination": destination_relative,
                "source_sha256": _sha256(source_path),
                "before_snapshot": before_relative if before_sha != "absent" else None,
                "before_sha256": before_sha,
            }
        )
    manifest = {
        "schema_version": 1,
        "kind": "sync-pre-snapshot",
        "change_id": change_id,
        "captured_at": utc_now(),
        "targets": targets,
    }
    manifest_relative = "evidence/pre-sync/manifest.json"
    manifest_path = change_dir / manifest_relative
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {
        "status": "ok",
        "exit_code": 0,
        "ok": True,
        "manifest": manifest,
        "path": f"openspec/changes/{change_id}/{manifest_relative}",
    }


def validate_sync_evidence(root: Path | str, change_id: str) -> dict[str, Any]:
    """Validate openspec/changes/<id>/sync-evidence.json when present."""
    root = Path(root)
    change_dir = root / "openspec" / "changes" / change_id
    relative = f"openspec/changes/{change_id}/{SYNC_EVIDENCE_FILE}"
    path = change_dir / SYNC_EVIDENCE_FILE
    if not path.is_file():
        return {"status": "missing", "ok": True, "required": False, "path": relative, "diagnostics": []}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "status": "invalid",
            "ok": False,
            "required": True,
            "path": relative,
            "diagnostics": [_diag(f"invalid sync-evidence.json: {exc}", file=relative)],
        }
    if not isinstance(payload, dict):
        return {
            "status": "invalid",
            "ok": False,
            "required": True,
            "path": relative,
            "diagnostics": [_diag("sync-evidence.json must be an object", file=relative)],
        }
    errors: list[str] = []
    if payload.get("schema_version") not in (1, 2, 3):
        errors.append("schema_version must be 1, 2 or 3")
    if not isinstance(payload.get("actor"), str) or not payload.get("actor", "").strip():
        errors.append("actor is required")
    if not isinstance(payload.get("at"), str) or not payload.get("at", "").strip():
        errors.append("at is required")
    targets = payload.get("targets")
    if not isinstance(targets, list) or not targets:
        errors.append("targets must be a non-empty array")
        targets = []
    for index, target in enumerate(targets):
        label = f"targets[{index}]"
        if not isinstance(target, dict):
            errors.append(f"{label} must be an object")
            continue
        source = _safe_relative(target.get("source"))
        destination = _safe_relative(target.get("destination"))
        if source is None:
            errors.append(f"{label}.source must be a project-relative path")
            source_path = None
        else:
            source_path = change_dir / source
            if not source_path.is_file():
                errors.append(f"{label}.source does not exist: {source}")
        if destination is None:
            errors.append(f"{label}.destination must be a project-relative path")
            destination_path = None
        else:
            destination_path = root / destination
            if not destination_path.is_file():
                errors.append(f"{label}.destination does not exist: {destination}")
        source_sha = target.get("source_sha256")
        destination_sha = target.get("destination_sha256")
        if source_path is not None and source_path.is_file() and source_sha != _sha256(source_path):
            errors.append(f"{label}.source_sha256 does not match current source spec")
        if (
            destination_path is not None
            and destination_path.is_file()
            and destination_sha != _sha256(destination_path)
        ):
            errors.append(f"{label}.destination_sha256 does not match current canonical spec")
        before = target.get("before_snapshot")
        before_sha = target.get("before_sha256")
        if before in (None, "", "absent", "missing"):
            if before_sha not in (None, "", "absent", "missing"):
                errors.append(f"{label}.before_sha256 must be absent when before_snapshot is absent")
        else:
            before_rel = _safe_relative(before)
            if before_rel is None:
                errors.append(f"{label}.before_snapshot must be a relative path inside the change")
            else:
                before_path = change_dir / before_rel
                if not before_path.is_file():
                    errors.append(f"{label}.before_snapshot does not exist: {before_rel}")
                elif before_sha != _sha256(before_path):
                    errors.append(f"{label}.before_sha256 does not match before_snapshot")
    checks = payload.get("checks")
    if checks is not None:
        if not isinstance(checks, list):
            errors.append("checks must be an array")
        else:
            for index, check in enumerate(checks):
                if not isinstance(check, dict):
                    errors.append(f"checks[{index}] must be an object")
                    continue
                if str(check.get("status") or "") != "passed":
                    errors.append(f"checks[{index}].status must be passed")
                if check.get("exit_code") != 0 or isinstance(check.get("exit_code"), bool):
                    errors.append(f"checks[{index}].exit_code must be integer 0")
    if errors:
        return {
            "status": "invalid",
            "ok": False,
            "required": True,
            "path": relative,
            "diagnostics": [_diag(message, file=relative) for message in errors],
        }
    return {
        "status": "ok",
        "ok": True,
        "required": True,
        "path": relative,
        "targets": len(targets),
        "diagnostics": [],
    }


__all__ = [
    "SYNC_EVIDENCE_FILE",
    "capture_pre_sync_snapshot",
    "validate_sync_evidence",
]
