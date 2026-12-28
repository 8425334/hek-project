"""Workflow profile presets pinned on requirements in governance.json."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ...contracts import validate

PROFILE_IDS = ("simple", "standard", "strict")
LEGACY_PROFILE = "legacy"
PHASE_ORDER = ("EXPLORE", "PROPOSE", "DESIGN", "EXECUTE", "REVIEW", "SYNC", "ARCHIVE")

PROFILE_RULES: dict[str, dict[str, Any]] = {
    "simple": {
        "profile": "simple",
        "schema": "harness-quick",
        "active_phases": ("PROPOSE", "EXECUTE", "ARCHIVE"),
        "requires_design_specs": False,
        "approval_required": False,
        "gate_stages": (),
        "gate_min_tier": None,
        "reflection_stages": (),
        "legacy": False,
    },
    "standard": {
        "profile": "standard",
        "schema": "harness-engineering",
        "active_phases": PHASE_ORDER,
        "requires_design_specs": True,
        "approval_required": False,
        "gate_stages": ("review", "sync"),
        "gate_min_tier": "normal",
        "reflection_stages": ("design", "review"),
        "legacy": False,
    },
    "strict": {
        "profile": "strict",
        "schema": "harness-engineering",
        "active_phases": PHASE_ORDER,
        "requires_design_specs": True,
        "approval_required": True,
        "gate_stages": ("review", "sync"),
        "gate_min_tier": "normal",
        "reflection_stages": ("design", "review"),
        "legacy": False,
    },
    LEGACY_PROFILE: {
        "profile": LEGACY_PROFILE,
        "schema": "harness-engineering",
        "active_phases": PHASE_ORDER,
        "requires_design_specs": True,
        "approval_required": True,
        "gate_stages": ("review", "sync"),
        "gate_min_tier": None,
        "reflection_stages": (),
        "legacy": True,
    },
}

_PROFILE_RANK = {"simple": 1, "standard": 2, "strict": 3}


class WorkflowError(ValueError):
    """Invalid workflow profile request."""


def normalize_profile(value: object) -> str | None:
    profile = str(value or "").strip().lower()
    return profile if profile in PROFILE_IDS else None


def profile_rules(profile: str) -> dict[str, Any]:
    normalized = normalize_profile(profile)
    if normalized is None:
        raise WorkflowError(f"unknown workflow profile: {profile!r}")
    return dict(PROFILE_RULES[normalized])


def profile_rank(profile: str) -> int:
    normalized = normalize_profile(profile)
    if normalized is None:
        return 0
    return _PROFILE_RANK[normalized]


def _diag(code: str, message: str, *, remedy: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {
        "code": code,
        "level": "blocked",
        "area": "workflow",
        "message": message,
    }
    if remedy:
        item["remedy"] = remedy
    return item


def _invalid_result(message: str, remedy: str) -> dict[str, Any]:
    return {
        "profile": None,
        "legacy": False,
        "valid": False,
        "rules": None,
        "diagnostics": [_diag("workflow.profile-invalid", message, remedy=remedy)],
    }


def resolve_workflow(change_dir: Path | str) -> dict[str, Any]:
    """Resolve the pinned workflow profile for one change directory.

    Missing governance.json or missing workflow.profile resolves to legacy
    (pre-profile behavior). Invalid JSON, invalid contract data or an unknown
    profile fails closed with ``workflow.profile-invalid``.
    """
    change_dir = Path(change_dir)
    governance = change_dir / "governance.json"
    if not governance.is_file():
        rules = dict(PROFILE_RULES[LEGACY_PROFILE])
        return {
            "profile": LEGACY_PROFILE,
            "legacy": True,
            "valid": True,
            "rules": rules,
            "diagnostics": [],
        }
    try:
        payload = json.loads(governance.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return _invalid_result(
            f"cannot read governance.json: {exc}",
            "Fix openspec/changes/<id>/governance.json or restore it from version control",
        )
    if not isinstance(payload, dict):
        return _invalid_result(
            "governance.json must be a JSON object",
            "Fix openspec/changes/<id>/governance.json",
        )
    workflow = payload.get("workflow")
    if workflow is None:
        rules = dict(PROFILE_RULES[LEGACY_PROFILE])
        return {
            "profile": LEGACY_PROFILE,
            "legacy": True,
            "valid": True,
            "rules": rules,
            "diagnostics": [],
        }
    if not isinstance(workflow, dict):
        return _invalid_result(
            "governance.json workflow must be an object",
            "Set workflow.profile to simple, standard or strict through the Desktop flow",
        )
    errors = validate("workflow.v1", workflow)
    if errors:
        return _invalid_result(
            "governance.json workflow is invalid: " + "; ".join(errors),
            "Select the workflow profile again from the Desktop create/upgrade flow",
        )
    profile = normalize_profile(workflow.get("profile"))
    if profile is None:
        return _invalid_result(
            f"unknown workflow profile: {workflow.get('profile')!r}",
            "Use simple, standard or strict",
        )
    rules = dict(PROFILE_RULES[profile])
    return {
        "profile": profile,
        "legacy": False,
        "valid": True,
        "rules": rules,
        "diagnostics": [],
        "workflow": workflow,
    }


def workflow_view(resolved: dict[str, Any]) -> dict[str, Any]:
    """Build the public workflow summary exposed by lifecycle APIs/UI."""
    rules = resolved.get("rules") if isinstance(resolved.get("rules"), dict) else None
    profile = resolved.get("profile") or LEGACY_PROFILE
    if not resolved.get("valid") or rules is None:
        return {
            "profile": profile,
            "active_phases": list(PHASE_ORDER),
            "min_gate_tier": None,
            "reflection_stages": [],
            "approval_required": True,
            "legacy": bool(resolved.get("legacy", False)),
            "valid": False,
            "diagnostics": list(resolved.get("diagnostics") or []),
        }
    return {
        "profile": profile,
        "active_phases": list(rules.get("active_phases") or ()),
        "min_gate_tier": rules.get("gate_min_tier"),
        "reflection_stages": list(rules.get("reflection_stages") or ()),
        "approval_required": bool(rules.get("approval_required")),
        "schema": rules.get("schema"),
        "legacy": bool(rules.get("legacy")),
        "valid": True,
        "diagnostics": [],
    }


def next_action_for_profile(profile: str, phase: str | None) -> str:
    """Human/agent readable next action hint for lifecycle responses."""
    if not phase:
        return "All active lifecycle phases pass; archive is ready"
    plans = {
        "simple": {
            "PROPOSE": "Complete proposal.md and tasks.md for the harness-quick change",
            "EXECUTE": "Implement the tasks in tasks.md and mark them complete",
            "ARCHIVE": "Archive the change after the simple profile checks pass",
        },
        "standard": {
            "EXPLORE": "Explore context and confirm scope with the engineering Skill",
            "PROPOSE": "Complete proposal.md and tasks.md",
            "DESIGN": "Complete design.md, specs/** and requirement-reflection.json (design reflection)",
            "EXECUTE": "Implement tasks.md and record verification",
            "REVIEW": "Run review gates (tier >= normal), complete review-reflection.json and pass REVIEW checks",
            "SYNC": "Sync specs and run sync gates (tier >= normal)",
            "ARCHIVE": "Archive the change after ARCHIVE checks pass",
        },
        "strict": {
            "EXPLORE": "Explore context and confirm scope with the engineering Skill",
            "PROPOSE": "Complete proposal.md and tasks.md",
            "DESIGN": "Complete design.md, specs/**, requirement-reflection.json (design) and request GUI design approval",
            "EXECUTE": "Approve the design in Desktop, implement tasks.md and record verification",
            "REVIEW": "Run review gates (tier >= normal), complete review-reflection.json and pass REVIEW checks",
            "SYNC": "Sync specs and run sync gates (tier >= normal)",
            "ARCHIVE": "Archive the change after ARCHIVE checks pass",
        },
    }
    legacy = {
        "EXPLORE": "Explore context and confirm scope",
        "PROPOSE": "Complete proposal.md and tasks.md",
        "DESIGN": "Complete design.md, specs/** and request design approval",
        "EXECUTE": "Approve the design in Desktop, implement tasks.md",
        "REVIEW": "Run review gates and pass REVIEW checks",
        "SYNC": "Run sync gates and sync specs",
        "ARCHIVE": "Archive the change after ARCHIVE checks pass",
    }
    table = plans.get(profile, legacy)
    return table.get(str(phase).upper(), "Complete the required artifacts for this phase")
