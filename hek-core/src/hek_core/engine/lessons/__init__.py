"""Project lesson memory engine (candidate/retrieval/preflight).

Closed loop: failure event -> lesson candidate -> explicit approval -> active
project lesson -> retrieval/preflight. Lessons are advisory prevention guidance;
they never replace deterministic gates or project policy.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from ...kernel.paths import PathSafetyError, normalize_posix
from ...kernel.versioning import utc_now

LESSONS_REL = ".hek/state/lessons"
FAILURE_EVENTS_REL = "openspec/changes/{change_id}/evidence/failure-events.jsonl"
CANDIDATE_REL = "openspec/changes/{change_id}/lesson-candidate.json"
DECISION_REL = "openspec/changes/{change_id}/lesson-decision.json"
PREFLIGHT_REL = "openspec/changes/{change_id}/lesson-preflight.json"


def _diag(code: str, message: str, *, remedy: str | None = None, file: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {"code": code, "level": "blocked", "area": "lessons", "message": message}
    if remedy:
        item["remedy"] = remedy
    if file:
        item["file"] = file
    return item


def _error(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {
        "status": "blocked",
        "exit_code": 2,
        "ok": False,
        "error_code": code,
        "errors": [message],
        "diagnostics": [_diag(code, message)],
        **extra,
    }


def _change_dir(root: Path, change_id: str) -> Path | None:
    value = str(change_id or "").strip()
    if not value or "/" in value or "\\" in value or ".." in value:
        return None
    path = root / "openspec" / "changes" / value
    return path if path.is_dir() else None


def _normalize_paths(root: Path, paths: object) -> tuple[list[str], list[str]]:
    normalized: list[str] = []
    errors: list[str] = []
    if paths is None:
        return normalized, errors
    if not isinstance(paths, (list, tuple)):
        return normalized, ["paths must be a list of relative paths"]
    for item in paths:
        try:
            cleaned = normalize_posix(str(item))
        except PathSafetyError:
            errors.append(f"invalid relative path: {item!r}")
            continue
        if cleaned not in normalized:
            normalized.append(cleaned)
    return normalized, errors


def _candidate_digest(payload: dict[str, Any]) -> str:
    fields = {
        "change_id": str(payload.get("change_id") or ""),
        "pattern": str(payload.get("pattern") or ""),
        "root_cause": str(payload.get("root_cause") or ""),
        "prevention": str(payload.get("prevention") or ""),
        "verification": str(payload.get("verification") or ""),
        "paths": list(payload.get("paths") or []),
        "source_failure_ids": list(payload.get("source_failure_ids") or []),
    }
    raw = json.dumps(fields, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def record_failure(
    root: Path | str,
    change_id: str,
    *,
    rule: str,
    category: str,
    message: str,
    paths: list[str] | tuple[str, ...] = (),
    evidence: object = None,
) -> dict[str, Any]:
    """Append an immutable failure observation for a change."""
    root = Path(root)
    change = _change_dir(root, change_id)
    if change is None:
        return _error("lesson.change-missing", f"change not found: {change_id}")
    cleaned = {
        "rule": str(rule or "").strip(),
        "category": str(category or "").strip(),
        "message": str(message or "").strip(),
    }
    for field, value in cleaned.items():
        if not value:
            return _error("lesson.invalid", f"{field} is required")
    normalized, path_errors = _normalize_paths(root, paths)
    if path_errors:
        return _error("lesson.invalid", "; ".join(path_errors))
    stamp = utc_now()
    event_id = "fail-" + hashlib.sha256(
        f"{change_id}\0{stamp}\0{cleaned['rule']}\0{cleaned['message']}".encode("utf-8")
    ).hexdigest()[:12]
    event = {
        "schema_version": 1,
        "kind": "failure-event",
        "id": event_id,
        "at": stamp,
        "change_id": str(change_id),
        **cleaned,
        "paths": normalized,
        "evidence": evidence if isinstance(evidence, (dict, list, str)) else None,
    }
    relative = FAILURE_EVENTS_REL.format(change_id=str(change_id))
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, ensure_ascii=False) + "\n")
    return {
        "status": "ok",
        "exit_code": 0,
        "ok": True,
        "event": event,
        "path": relative,
    }


def create_lesson_candidate(
    root: Path | str,
    change_id: str,
    *,
    pattern: str,
    root_cause: str,
    prevention: str,
    verification: str,
    paths: list[str] | tuple[str, ...] = (),
    source_failure_ids: list[str] | tuple[str, ...] = (),
) -> dict[str, Any]:
    """Write openspec/changes/<id>/lesson-candidate.json (pending approval)."""
    root = Path(root)
    change = _change_dir(root, change_id)
    if change is None:
        return _error("lesson.change-missing", f"change not found: {change_id}")
    fields = {
        "pattern": str(pattern or "").strip(),
        "root_cause": str(root_cause or "").strip(),
        "prevention": str(prevention or "").strip(),
        "verification": str(verification or "").strip(),
    }
    for field, value in fields.items():
        if not value:
            return _error("lesson.invalid", f"{field} is required")
    normalized, path_errors = _normalize_paths(root, paths)
    if path_errors:
        return _error("lesson.invalid", "; ".join(path_errors))
    failure_ids = [str(item).strip() for item in source_failure_ids or () if str(item).strip()]
    payload = {
        "schema_version": 1,
        "kind": "lesson-candidate",
        "change_id": str(change_id),
        "created_at": utc_now(),
        "status": "pending",
        **fields,
        "paths": normalized,
        "source_failure_ids": failure_ids,
    }
    digest = _candidate_digest(payload)
    payload["id"] = "lesson-" + digest.split(":", 1)[1][:12]
    payload["digest"] = digest
    relative = CANDIDATE_REL.format(change_id=str(change_id))
    _write_json(root / relative, payload)
    return {
        "status": "ok",
        "exit_code": 0,
        "ok": True,
        "candidate": payload,
        "path": relative,
    }


def approve_lesson_candidate(
    root: Path | str,
    change_id: str,
    *,
    approver: str,
    reference: str = "",
) -> dict[str, Any]:
    """Promote a reviewed candidate into .hek/state/lessons/<id>.json."""
    root = Path(root)
    change = _change_dir(root, change_id)
    if change is None:
        return _error("lesson.change-missing", f"change not found: {change_id}")
    actor = str(approver or "").strip()
    if not actor:
        return _error("lesson.invalid", "approver is required")
    relative = CANDIDATE_REL.format(change_id=str(change_id))
    path = root / relative
    if not path.is_file():
        return _error("lesson.candidate-missing", f"lesson candidate is missing: {relative}")
    try:
        candidate = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return _error("lesson.invalid", f"invalid lesson candidate: {exc}")
    if not isinstance(candidate, dict) or candidate.get("kind") != "lesson-candidate":
        return _error("lesson.invalid", "not a lesson-candidate document")
    expected = _candidate_digest(candidate)
    if candidate.get("digest") != expected:
        return _error("lesson.invalid", "lesson candidate digest does not match its content")
    lesson_id = str(candidate.get("id") or "")
    if not lesson_id or "/" in lesson_id or "\\" in lesson_id:
        return _error("lesson.invalid", "lesson candidate id is invalid")
    lesson = {
        "schema_version": 1,
        "kind": "lesson",
        "id": lesson_id,
        "status": "active",
        "change_id": str(change_id),
        "pattern": candidate.get("pattern"),
        "root_cause": candidate.get("root_cause"),
        "prevention": candidate.get("prevention"),
        "verification": candidate.get("verification"),
        "paths": list(candidate.get("paths") or []),
        "source_failure_ids": list(candidate.get("source_failure_ids") or []),
        "candidate_digest": expected,
        "approver": actor,
        "reference": str(reference or ""),
        "approved_at": utc_now(),
    }
    target = root / LESSONS_REL / f"{lesson_id}.json"
    existing = None
    if target.is_file():
        try:
            existing = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            existing = None
    if isinstance(existing, dict):
        if existing.get("candidate_digest") != expected:
            return _error("lesson.exists", f"lesson {lesson_id} already exists with different content")
        return {
            "status": "ok",
            "exit_code": 0,
            "ok": True,
            "lesson": existing,
            "path": target.relative_to(root).as_posix(),
            "idempotent": True,
        }
    _write_json(target, lesson)
    return {
        "status": "ok",
        "exit_code": 0,
        "ok": True,
        "lesson": lesson,
        "path": target.relative_to(root).as_posix(),
        "idempotent": False,
    }


def _active_lessons(root: Path) -> list[dict[str, Any]]:
    directory = root / LESSONS_REL
    lessons: list[dict[str, Any]] = []
    if not directory.is_dir():
        return lessons
    for path in sorted(directory.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(payload, dict) and payload.get("status") == "active":
            lessons.append(payload)
    return lessons


def retrieve_lessons(
    root: Path | str,
    *,
    keywords: list[str] | tuple[str, ...] = (),
    paths: list[str] | tuple[str, ...] = (),
    scope: str = "",
    limit: int = 20,
) -> dict[str, Any]:
    """Return active lessons matching keywords/paths (or all when no query)."""
    root = Path(root)
    normalized_paths, path_errors = _normalize_paths(root, paths)
    if path_errors:
        return _error("lesson.invalid", "; ".join(path_errors))
    words = [str(item).strip().lower() for item in keywords or () if str(item).strip()]
    scope_text = str(scope or "").strip().lower()
    matched: list[dict[str, Any]] = []
    query_active = bool(words or normalized_paths or scope_text)
    for lesson in _active_lessons(root):
        haystack = " ".join(
            str(lesson.get(field) or "")
            for field in ("pattern", "root_cause", "prevention", "verification", "scope")
        ).lower()
        basis: list[str] = []
        if words:
            hits = [word for word in words if word in haystack]
            if hits:
                basis.append("keyword:" + ",".join(hits))
        if normalized_paths:
            lesson_paths = [str(item) for item in lesson.get("paths") or []]
            path_hits = [
                target
                for target in normalized_paths
                if any(target == item or target.startswith(item.rstrip("/") + "/") for item in lesson_paths)
            ]
            if path_hits:
                basis.append("path:" + ",".join(path_hits))
        if scope_text and (scope_text in str(lesson.get("scope") or "").lower() or scope_text in haystack):
            basis.append("scope:" + scope_text)
        if query_active and not basis:
            continue
        matched.append(
            {
                "id": str(lesson.get("id") or ""),
                "pattern": str(lesson.get("pattern") or ""),
                "root_cause": str(lesson.get("root_cause") or ""),
                "prevention": str(lesson.get("prevention") or ""),
                "verification": str(lesson.get("verification") or ""),
                "paths": list(lesson.get("paths") or []),
                "approver": str(lesson.get("approver") or ""),
                "basis": basis or ["all"],
            }
        )
        if len(matched) >= max(1, int(limit)):
            break
    return {
        "status": "ok",
        "exit_code": 0,
        "ok": True,
        "query": {"keywords": words, "paths": normalized_paths, "scope": scope_text},
        "lessons": matched,
        "count": len(matched),
        "no_match": bool(query_active and not matched),
    }


def record_lesson_decision(
    root: Path | str,
    change_id: str,
    *,
    decision: str,
    reason: str,
    actor: str,
    source_failure_ids: list[str] | tuple[str, ...] = (),
) -> dict[str, Any]:
    """Close failure observations that should not become reusable lessons."""
    root = Path(root)
    change = _change_dir(root, change_id)
    if change is None:
        return _error("lesson.change-missing", f"change not found: {change_id}")
    decision_value = str(decision or "").strip().lower()
    if decision_value not in ("not-generalizable", "deferred"):
        return _error("lesson.invalid", "decision must be 'not-generalizable' or 'deferred'")
    reason_value = str(reason or "").strip()
    actor_value = str(actor or "").strip()
    if not reason_value or not actor_value:
        return _error("lesson.invalid", "reason and actor are required")
    failure_ids = [str(item).strip() for item in source_failure_ids or () if str(item).strip()]
    if not failure_ids:
        failure_ids = _failure_event_ids(root, change_id)
    if not failure_ids:
        return _error("lesson.invalid", "source_failure_ids is required (no recorded failures found)")
    payload = {
        "schema_version": 1,
        "kind": "lesson-decision",
        "change_id": str(change_id),
        "status": "closed",
        "decision": decision_value,
        "reason": reason_value,
        "source_failure_ids": failure_ids,
        "actor": actor_value,
        "at": utc_now(),
    }
    relative = DECISION_REL.format(change_id=str(change_id))
    _write_json(root / relative, payload)
    return {
        "status": "ok",
        "exit_code": 0,
        "ok": True,
        "decision": payload,
        "path": relative,
    }


def _failure_event_ids(root: Path, change_id: str) -> list[str]:
    path = root / FAILURE_EVENTS_REL.format(change_id=str(change_id))
    if not path.is_file():
        return []
    ids: list[str] = []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ids
    for line in lines:
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict) and payload.get("id"):
            ids.append(str(payload["id"]))
    return ids


def validate_lesson_closure(root: Path | str, change_id: str) -> dict[str, Any]:
    """When a change recorded failures, require a lesson candidate or decision."""
    root = Path(root)
    failure_ids = _failure_event_ids(root, change_id)
    if not failure_ids:
        return {"status": "skipped", "ok": True, "diagnostics": []}
    candidate = root / CANDIDATE_REL.format(change_id=str(change_id))
    decision = root / DECISION_REL.format(change_id=str(change_id))
    if candidate.is_file():
        try:
            payload = json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return {
                "status": "invalid",
                "ok": False,
                "diagnostics": [_diag("lesson.invalid", f"invalid lesson candidate: {exc}", file=CANDIDATE_REL.format(change_id=change_id))],
            }
        if not isinstance(payload, dict) or payload.get("kind") != "lesson-candidate":
            return {
                "status": "invalid",
                "ok": False,
                "diagnostics": [_diag("lesson.invalid", "not a lesson-candidate document", file=CANDIDATE_REL.format(change_id=change_id))],
            }
        if payload.get("digest") != _candidate_digest(payload):
            return {
                "status": "invalid",
                "ok": False,
                "diagnostics": [_diag("lesson.invalid", "lesson candidate digest does not match content", file=CANDIDATE_REL.format(change_id=change_id))],
            }
        return {"status": "ok", "ok": True, "diagnostics": []}
    if decision.is_file():
        try:
            payload = json.loads(decision.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return {
                "status": "invalid",
                "ok": False,
                "diagnostics": [_diag("lesson.invalid", f"invalid lesson decision: {exc}", file=DECISION_REL.format(change_id=change_id))],
            }
        if (
            not isinstance(payload, dict)
            or payload.get("kind") != "lesson-decision"
            or payload.get("status") != "closed"
            or str(payload.get("decision") or "") not in ("not-generalizable", "deferred")
            or not str(payload.get("reason") or "").strip()
            or not str(payload.get("actor") or "").strip()
            or not isinstance(payload.get("source_failure_ids"), list)
            or not payload.get("source_failure_ids")
        ):
            return {
                "status": "invalid",
                "ok": False,
                "diagnostics": [_diag("lesson.invalid", "lesson-decision.json must close with decision, reason, actor and source_failure_ids", file=DECISION_REL.format(change_id=change_id))],
            }
        return {"status": "ok", "ok": True, "diagnostics": []}
    relative = f"openspec/changes/{change_id}"
    return {
        "status": "missing",
        "ok": False,
        "diagnostics": [
            _diag(
                "lesson.invalid",
                f"{len(failure_ids)} failure event(s) recorded but no lesson-candidate.json or lesson-decision.json exists",
                remedy="Propose a lesson candidate with hek_lesson_propose or record a lesson decision before archive",
                file=relative,
            )
        ],
    }


def preflight_lessons(
    root: Path | str,
    change_id: str,
    *,
    keywords: list[str] | tuple[str, ...] = (),
    paths: list[str] | tuple[str, ...] = (),
    scope: str = "",
) -> dict[str, Any]:
    """Retrieve matching lessons and record lesson-preflight.json for Explore."""
    root = Path(root)
    change = _change_dir(root, change_id)
    if change is None:
        return _error("lesson.change-missing", f"change not found: {change_id}")
    retrieved = retrieve_lessons(root, keywords=keywords, paths=paths, scope=scope)
    if not retrieved.get("ok"):
        return retrieved
    payload = {
        "schema_version": 1,
        "kind": "lesson-preflight",
        "change_id": str(change_id),
        "at": utc_now(),
        "query": retrieved["query"],
        "matched_ids": [item["id"] for item in retrieved["lessons"]],
        "matched": retrieved["lessons"],
        "no_match": retrieved["no_match"],
    }
    relative = PREFLIGHT_REL.format(change_id=str(change_id))
    _write_json(root / relative, payload)
    return {
        "status": "ok",
        "exit_code": 0,
        "ok": True,
        "path": relative,
        "record": payload,
        "lessons": retrieved["lessons"],
        "count": retrieved["count"],
        "no_match": retrieved["no_match"],
    }


__all__ = [
    "CANDIDATE_REL",
    "DECISION_REL",
    "FAILURE_EVENTS_REL",
    "LESSONS_REL",
    "PREFLIGHT_REL",
    "approve_lesson_candidate",
    "create_lesson_candidate",
    "preflight_lessons",
    "record_failure",
    "record_lesson_decision",
    "retrieve_lessons",
    "validate_lesson_closure",
]
