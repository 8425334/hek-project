"""Core-hosted engineering Skill audit: metrics events and structural verification."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ..kernel.versioning import utc_now
from .onboarding.engineering_skill import (
    engineering_skill_files,
    engineering_skill_version,
    inspect_engineering_skill,
)

SKILL_EVENTS_REL = ".hek/state/skill-events.jsonl"
SKILL_EVENTS = (
    "loaded",
    "selected",
    "verified",
    "fallback",
    "completed",
    "run",
    "run-failed",
    "run-denied",
)
RUN_SKILL_EVENTS = ("run", "run-failed", "run-denied")
_RUN_DETAIL_FIELDS = (
    "script",
    "environment",
    "policy_read_only",
    "policy_requires_approval",
    "exit_code",
    "duration_ms",
    "truncated",
    "redacted",
    "ok",
    "error_code",
    "approval_request_id",
)
_HEADING_RE = re.compile(r"(?m)^#{1,3}\s+(.+?)\s*$")
_REQUIRED_MANIFEST_FIELDS = (
    "name",
    "version",
    "entry",
    "hosting",
    "resource",
    "tool",
    "platforms",
    "routes",
    "modes",
    "required_sections",
    "capabilities",
    "fallback",
)


def _diag(code: str, message: str) -> dict[str, Any]:
    return {"code": code, "level": "blocked", "area": "skill", "message": message}


def _sanitize_run_detail(detail: object) -> dict[str, Any]:
    """Keep only bounded metadata fields for script run events (never output/secret text)."""
    if not isinstance(detail, dict):
        return {}
    cleaned: dict[str, Any] = {}
    for field in _RUN_DETAIL_FIELDS:
        if field not in detail:
            continue
        value = detail.get(field)
        if isinstance(value, bool):
            cleaned[field] = value
        elif isinstance(value, int) and not isinstance(value, bool):
            cleaned[field] = value
        elif isinstance(value, str):
            cleaned[field] = value[:200]
    return cleaned


def record_skill_event(
    root: Path | str,
    event: str,
    *,
    skill: str = "engineering",
    version: str = "",
    change_id: str = "",
    actor: str = "",
    detail: object = None,
) -> dict[str, Any]:
    """Append one skill telemetry event under .hek/state/skill-events.jsonl."""
    normalized = str(event or "").strip().lower()
    if normalized not in SKILL_EVENTS:
        return {
            "status": "blocked",
            "exit_code": 2,
            "ok": False,
            "error_code": "skill.event-invalid",
            "errors": [f"invalid skill event: {event!r} (expected one of {', '.join(SKILL_EVENTS)})"],
            "diagnostics": [_diag("skill.event-invalid", f"invalid skill event: {event!r}")],
        }
    if normalized in RUN_SKILL_EVENTS:
        detail = _sanitize_run_detail(detail)
    elif not isinstance(detail, (dict, list, str)):
        detail = None
    record = {
        "schema_version": 1,
        "kind": "skill-event",
        "at": utc_now(),
        "event": normalized,
        "skill": str(skill or "engineering"),
        "version": str(version or ""),
        "change_id": str(change_id or ""),
        "actor": str(actor or ""),
        "detail": detail,
    }
    path = Path(root) / SKILL_EVENTS_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return {"status": "ok", "exit_code": 0, "ok": True, "event": record, "path": SKILL_EVENTS_REL}


def skill_metrics(root: Path | str, *, skill: str = "") -> dict[str, Any]:
    """Aggregate recorded skill events (counts by event/skill/version/change)."""
    path = Path(root) / SKILL_EVENTS_REL
    counts: dict[str, int] = {}
    by_version: dict[str, int] = {}
    by_skill: dict[str, int] = {}
    by_script: dict[str, int] = {}
    changes: set[str] = set()
    total = 0
    if path.is_file():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(payload, dict):
                continue
            item_skill = str(payload.get("skill") or "")
            if skill and item_skill != skill:
                continue
            event = str(payload.get("event") or "")
            if event not in SKILL_EVENTS:
                continue
            total += 1
            counts[event] = counts.get(event, 0) + 1
            if item_skill:
                by_skill[item_skill] = by_skill.get(item_skill, 0) + 1
            version = str(payload.get("version") or "")
            if version:
                by_version[version] = by_version.get(version, 0) + 1
            change_id = str(payload.get("change_id") or "")
            if change_id:
                changes.add(change_id)
            detail = payload.get("detail")
            if isinstance(detail, dict) and isinstance(detail.get("script"), str) and detail["script"]:
                script_id = detail["script"]
                by_script[script_id] = by_script.get(script_id, 0) + 1
    return {
        "status": "ok",
        "exit_code": 0,
        "ok": True,
        "skill": skill,
        "total": total,
        "by_event": counts,
        "by_skill": by_skill,
        "by_version": by_version,
        "by_script": by_script,
        "changes": len(changes),
    }


def verify_engineering_skill() -> dict[str, Any]:
    """Validate Core-hosted engineering Skill assets and manifest structure."""
    diagnostics: list[dict[str, Any]] = []
    info = inspect_engineering_skill()
    files = engineering_skill_files()
    if not files:
        diagnostics.append(_diag("skill.assets-missing", "engineering Skill assets are missing from HEK Core"))
        return {
            "status": "blocked",
            "exit_code": 2,
            "ok": False,
            "version": engineering_skill_version(),
            "file_count": 0,
            "missing_sections": [],
            "missing_files": list(info.get("missing_required") or []),
            "diagnostics": diagnostics,
        }
    missing_required = list(info.get("missing_required") or [])
    if missing_required:
        diagnostics.append(
            _diag("skill.files-missing", "missing required Skill files: " + ", ".join(missing_required))
        )
    manifest_text = files.get("manifest.yaml", b"").decode("utf-8", errors="replace")
    for field in _REQUIRED_MANIFEST_FIELDS:
        if not re.search(rf"^{re.escape(field)}:\s*\S", manifest_text, re.MULTILINE):
            diagnostics.append(_diag("skill.manifest-invalid", f"manifest missing field: {field}"))
    sections_raw = re.search(r"^required_sections:\s*\[(.*?)\]", manifest_text, re.MULTILINE)
    required_sections = (
        [item.strip() for item in sections_raw.group(1).split(",") if item.strip()]
        if sections_raw
        else []
    )
    skill_text = files.get("SKILL.md", b"").decode("utf-8", errors="replace")
    headings = {match.group(1).strip().lower() for match in _HEADING_RE.finditer(skill_text)}
    missing_sections = [
        section for section in required_sections if section.lower() not in headings
    ]
    if missing_sections:
        diagnostics.append(
            _diag("skill.sections-missing", "SKILL.md missing required sections: " + ", ".join(missing_sections))
        )
    entry = str(manifest_text.split("entry:", 1)[1].splitlines()[0].strip()) if "entry:" in manifest_text else "SKILL.md"
    if entry not in files:
        diagnostics.append(_diag("skill.manifest-invalid", f"manifest entry file is missing: {entry}"))
    ok = not diagnostics
    return {
        "status": "ok" if ok else "blocked",
        "exit_code": 0 if ok else 2,
        "ok": ok,
        "version": engineering_skill_version(),
        "file_count": len(files),
        "missing_sections": missing_sections,
        "missing_files": missing_required,
        "diagnostics": diagnostics,
    }


__all__ = [
    "SKILL_EVENTS",
    "SKILL_EVENTS_REL",
    "record_skill_event",
    "skill_metrics",
    "verify_engineering_skill",
]
