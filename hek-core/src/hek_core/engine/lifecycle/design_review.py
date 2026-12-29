"""Implementation-ready design packet validation (migrated v1 check_design).

Validates every active change that requires a design artifact against the
v2 ``harness-engineering`` design.md template structure: required sections,
Mermaid diagrams, numbered decisions, developer confirmation items and no
unresolved template placeholders. Used by the ``common.design-review`` gate.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from ..governance import change_skip_specs
from ..workflow.profiles import resolve_workflow

REQUIRED_SECTIONS: tuple[str, ...] = (
    "Design Summary",
    "Scope and Constraints",
    "Current State",
    "Architecture and Relationship Topology",
    "Responsibilities",
    "Runtime Flows",
    "Interfaces and Data",
    "Quality and Operations",
    "Delivery and Rollback",
    "Decisions and Alternatives",
    "Verification Strategy",
    "Risks and Open Questions",
    "Developer Confirmation",
)

_HEADING_RE = re.compile(r"(?m)^##\s+(.+?)\s*$")
_PLACEHOLDER_RE = re.compile(r"\{\{\s*[A-Z0-9_]+\s*\}\}")
_MERMAID_RE = re.compile(r"```mermaid\b", re.IGNORECASE)
_DECISION_RE = re.compile(r"(?m)^###\s+D\d+\b")
_CONFIRMATION_RE = re.compile(r"(?m)^\s*[-*]\s*\[\s*[xX]?\s*\]\s*C\d+\b")


def _diag(message: str, *, file: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {
        "code": "design.review-incomplete",
        "level": "blocked",
        "area": "gates",
        "message": message,
        "remedy": "Complete design.md using the harness-engineering design template (sections, Mermaid diagrams, D<n> decisions and C<n> confirmation items)",
    }
    if file:
        item["file"] = file
    return item


def validate_design_text(text: str) -> list[dict[str, Any]]:
    """Validate one design.md document; return blocked diagnostics."""
    diagnostics: list[dict[str, Any]] = []
    headings = {
        match.group(1).strip().rstrip(":：").strip().lower()
        for match in _HEADING_RE.finditer(text)
    }
    missing = [
        section for section in REQUIRED_SECTIONS if section.lower() not in headings
    ]
    if missing:
        diagnostics.append(
            _diag("design.md missing required sections: " + ", ".join(missing))
        )
    if _PLACEHOLDER_RE.search(text):
        diagnostics.append(_diag("design.md still contains unresolved template placeholders"))
    if not _MERMAID_RE.search(text):
        diagnostics.append(_diag("design.md must include at least one Mermaid diagram"))
    if not _DECISION_RE.search(text):
        diagnostics.append(_diag("design.md must include at least one numbered decision (### D1: ...)"))
    if not _CONFIRMATION_RE.search(text):
        diagnostics.append(
            _diag("design.md must include at least one developer confirmation item (- [ ] C1 ...)")
        )
    return diagnostics


def validate_design_review(root: Path | str, *, change_id: str | None = None) -> dict[str, Any]:
    """Validate active design-requiring changes (or one explicit change)."""
    root = Path(root)
    changes_dir = root / "openspec" / "changes"
    if change_id:
        candidates = [changes_dir / change_id]
    elif changes_dir.is_dir():
        candidates = [
            path
            for path in sorted(changes_dir.iterdir())
            if path.is_dir() and path.name != "archive"
        ]
    else:
        candidates = []

    diagnostics: list[dict[str, Any]] = []
    checked: list[str] = []
    skipped: list[str] = []
    for change in candidates:
        if not change.is_dir() or change.name == "archive":
            continue
        resolved = resolve_workflow(change)
        if not resolved.get("valid"):
            skipped.append(change.name)
            continue
        rules = resolved.get("rules") or {}
        if not rules.get("requires_design_specs") or change_skip_specs(change):
            skipped.append(change.name)
            continue
        design_path = change / "design.md"
        relative = design_path.relative_to(root).as_posix()
        checked.append(change.name)
        if not design_path.is_file():
            diagnostics.append(
                _diag(f"{change.name}: design.md is missing", file=relative)
            )
            continue
        try:
            text = design_path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            diagnostics.append(
                _diag(f"{change.name}: cannot read design.md: {exc}", file=relative)
            )
            continue
        for item in validate_design_text(text):
            copy = dict(item)
            copy["message"] = f"{change.name}: {copy['message']}"
            copy["file"] = relative
            diagnostics.append(copy)

    if not checked:
        return {
            "status": "skipped",
            "ok": True,
            "message": "no active changes require design review",
            "checked": [],
            "skipped": skipped,
            "diagnostics": [],
        }
    ok = not diagnostics
    return {
        "status": "passed" if ok else "failed",
        "ok": ok,
        "message": (
            "design reviews valid: " + ", ".join(checked)
            if ok
            else f"{len(diagnostics)} design review finding(s)"
        ),
        "checked": checked,
        "skipped": skipped,
        "diagnostics": diagnostics,
    }


__all__ = [
    "REQUIRED_SECTIONS",
    "validate_design_review",
    "validate_design_text",
]
