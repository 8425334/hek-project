"""Structured lifecycle reflection artifacts and digest binding."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from ...contracts import validate
from ...kernel.paths import PathSafetyError, normalize_posix

REFLECTION_FILES = {
    "design": "requirement-reflection.json",
    "review": "review-reflection.json",
}


def reflection_path(root: Path | str, change_id: str, stage: str) -> Path:
    filename = REFLECTION_FILES.get(str(stage))
    if filename is None:
        raise ValueError(f"unknown reflection stage: {stage!r}")
    return Path(root) / "openspec" / "changes" / change_id / filename


def _file_lines(change_dir: Path, relative: str) -> bytes:
    path = change_dir / relative
    if not path.is_file():
        return b""
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    return f"{relative}\0{digest}\n".encode("utf-8")


def reflection_digest(root: Path | str, change_id: str, stage: str) -> str:
    """Compute reviewed_digest for a change/stage.

    design: proposal.md + specs/**/*.md + design.md (excludes tasks.md so
    checking tasks off never invalidates the reflection).
    review: design inputs + evidence/gates-review.json.
    """
    root = Path(root)
    change_dir = root / "openspec" / "changes" / change_id
    files: list[str] = []
    for name in ("proposal.md", "design.md"):
        if (change_dir / name).is_file():
            files.append(name)
    specs_dir = change_dir / "specs"
    if specs_dir.is_dir():
        for path in sorted(specs_dir.rglob("*.md")):
            if path.is_file():
                files.append(path.relative_to(change_dir).as_posix())
    if stage == "review":
        gate_report = change_dir / "evidence" / "gates-review.json"
        if gate_report.is_file():
            files.append("evidence/gates-review.json")
    payload = b"".join(_file_lines(change_dir, relative) for relative in sorted(files))
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def _diag(code: str, message: str, *, remedy: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {
        "code": code,
        "level": "blocked",
        "area": "reflection",
        "message": message,
    }
    if remedy:
        item["remedy"] = remedy
    return item


def _verify_finding_evidence(root: Path, findings: list[Any]) -> list[dict[str, Any]]:
    """Verify optional finding evidence references against workspace files."""
    diagnostics: list[dict[str, Any]] = []
    for finding in findings:
        if not isinstance(finding, dict):
            continue
        finding_id = str(finding.get("id") or "?")
        evidence = finding.get("evidence")
        if evidence is None:
            continue
        if not isinstance(evidence, list):
            diagnostics.append(
                _diag(
                    "reflection.evidence-invalid",
                    f"finding {finding_id} evidence must be an array",
                )
            )
            continue
        for index, item in enumerate(evidence):
            if not isinstance(item, dict) or not isinstance(item.get("path"), str):
                diagnostics.append(
                    _diag(
                        "reflection.evidence-invalid",
                        f"finding {finding_id} evidence[{index}] requires a path",
                    )
                )
                continue
            raw_path = str(item.get("path") or "").strip()
            try:
                relative = normalize_posix(raw_path)
            except PathSafetyError:
                diagnostics.append(
                    _diag(
                        "reflection.evidence-invalid",
                        f"finding {finding_id} evidence path is not project-relative: {raw_path!r}",
                    )
                )
                continue
            if not relative or Path(relative).is_absolute():
                diagnostics.append(
                    _diag(
                        "reflection.evidence-invalid",
                        f"finding {finding_id} evidence path is not project-relative: {raw_path!r}",
                    )
                )
                continue
            target = root / relative
            try:
                resolved_root = root.resolve()
                resolved_target = target.resolve()
                resolved_target.relative_to(resolved_root)
            except (OSError, ValueError):
                diagnostics.append(
                    _diag(
                        "reflection.evidence-invalid",
                        f"finding {finding_id} evidence path escapes the project: {relative}",
                    )
                )
                continue
            if target.is_symlink() or not target.is_file():
                diagnostics.append(
                    _diag(
                        "reflection.evidence-missing",
                        f"finding {finding_id} evidence file is missing: {relative}",
                        remedy="Reference an existing project-relative file or remove the stale evidence entry",
                    )
                )
                continue
            try:
                text = target.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                diagnostics.append(
                    _diag(
                        "reflection.evidence-missing",
                        f"finding {finding_id} evidence file is unreadable: {relative} ({exc})",
                    )
                )
                continue
            line_value = item.get("line")
            if isinstance(line_value, int) and not isinstance(line_value, bool) and line_value > 0:
                line_count = len(text.splitlines()) or 1
                if line_value > line_count:
                    diagnostics.append(
                        _diag(
                            "reflection.evidence-invalid",
                            f"finding {finding_id} evidence line {line_value} is beyond {relative} ({line_count} lines)",
                        )
                    )
            excerpt = item.get("excerpt")
            if isinstance(excerpt, str) and excerpt and excerpt not in text:
                diagnostics.append(
                    _diag(
                        "reflection.evidence-invalid",
                        f"finding {finding_id} evidence excerpt was not found in {relative}",
                    )
                )
    return diagnostics


def validate_reflection(
    root: Path | str, change_id: str, stage: str
) -> dict[str, Any]:
    """Validate a reflection file for one change/stage (deterministic, read-only)."""
    stage = str(stage or "").strip().lower()
    if stage not in REFLECTION_FILES:
        return {
            "ok": False,
            "stage": stage,
            "status": "invalid",
            "path": None,
            "diagnostics": [_diag("reflection.invalid", f"unknown reflection stage: {stage}")],
        }
    root = Path(root)
    path = reflection_path(root, change_id, stage)
    relative = path.relative_to(root).as_posix()
    if not path.is_file():
        return {
            "ok": False,
            "stage": stage,
            "status": "missing",
            "path": relative,
            "expected_digest": reflection_digest(root, change_id, stage),
            "diagnostics": [
                _diag(
                    "reflection.missing",
                    f"{stage} reflection is missing: {relative}",
                    remedy=(
                        f"Write {relative} following the reflection.v1 contract and bind "
                        "reviewed_digest to the current reviewed artifacts"
                    ),
                )
            ],
        }
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "ok": False,
            "stage": stage,
            "status": "invalid",
            "path": relative,
            "expected_digest": reflection_digest(root, change_id, stage),
            "diagnostics": [
                _diag("reflection.invalid", f"cannot parse {relative}: {exc}")
            ],
        }
    if not isinstance(payload, dict):
        return {
            "ok": False,
            "stage": stage,
            "status": "invalid",
            "path": relative,
            "diagnostics": [_diag("reflection.invalid", f"{relative} must be a JSON object")],
        }
    schema_errors = validate("reflection.v1", payload)
    if schema_errors:
        return {
            "ok": False,
            "stage": stage,
            "status": "invalid",
            "path": relative,
            "diagnostics": [
                _diag(
                    "reflection.invalid",
                    f"{relative} failed reflection.v1 validation: " + "; ".join(schema_errors),
                )
            ],
        }
    if str(payload.get("change_id")) != str(change_id):
        return {
            "ok": False,
            "stage": stage,
            "status": "invalid",
            "path": relative,
            "diagnostics": [
                _diag(
                    "reflection.invalid",
                    f"{relative} change_id {payload.get('change_id')!r} does not match {change_id!r}",
                )
            ],
        }
    if str(payload.get("stage")) != stage:
        return {
            "ok": False,
            "stage": stage,
            "status": "invalid",
            "path": relative,
            "diagnostics": [
                _diag(
                    "reflection.invalid",
                    f"{relative} stage {payload.get('stage')!r} does not match {stage!r}",
                )
            ],
        }
    findings = payload.get("findings") if isinstance(payload.get("findings"), list) else []
    ids = [str(item.get("id")) for item in findings if isinstance(item, dict)]
    if len(ids) != len(set(ids)):
        return {
            "ok": False,
            "stage": stage,
            "status": "invalid",
            "path": relative,
            "diagnostics": [_diag("reflection.invalid", f"{relative} has duplicate finding ids")],
        }
    evidence_diagnostics = _verify_finding_evidence(root, findings)
    if evidence_diagnostics:
        return {
            "ok": False,
            "stage": stage,
            "status": "invalid",
            "path": relative,
            "expected_digest": reflection_digest(root, change_id, stage),
            "diagnostics": evidence_diagnostics,
        }
    expected_digest = reflection_digest(root, change_id, stage)
    if str(payload.get("reviewed_digest")) != expected_digest:
        return {
            "ok": False,
            "stage": stage,
            "status": "stale",
            "path": relative,
            "expected_digest": expected_digest,
            "diagnostics": [
                _diag(
                    "reflection.stale",
                    (
                        f"{relative} reviewed_digest does not match current reviewed artifacts "
                        f"(expected {expected_digest})"
                    ),
                    remedy=(
                        f"Regenerate {relative} with reviewed_digest={expected_digest} after "
                        "reviewing the current artifacts"
                    ),
                )
            ],
        }
    return {
        "ok": True,
        "stage": stage,
        "status": "ok",
        "path": relative,
        "expected_digest": expected_digest,
        "diagnostics": [],
    }
