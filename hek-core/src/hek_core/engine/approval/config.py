"""approval.yaml (project fact) validation and GUI plan/apply changes."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from ...contracts import validate
from ...kernel.apply import bind_plan
from ...kernel.diagnostics import BLOCKED, Diagnostic
from ...kernel.operation import Action, Plan
from ...kernel.yaml import YamlError, dump_yaml, parse_yaml

APPROVAL_CONFIG_REL = ".hek/project/approval.yaml"
SCOPES = ("design", "coordinator", "gate_config", "fitness_change", "production")


def default_approval_config() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "approval_mode": "single",
        "approvers": [],
        "policy": {
            "design": {"required_roles": ["tech-lead"], "min_approvals": 1, "allow_self_approval": False, "require_local_reauth": True},
            "coordinator": {"required_roles": ["architect"], "min_approvals": 1, "allow_self_approval": False},
            "gate_config": {"required_roles": ["architect"], "min_approvals": 1, "allow_self_approval": False},
            "fitness_change": {"required_roles": ["security-lead"], "min_approvals": 1, "allow_self_approval": False},
            "production": {"required_roles": ["tech-lead", "security-lead"], "min_approvals": 1, "allow_self_approval": False, "require_local_reauth": True},
        },
    }


def validate_approval_config(config: dict[str, Any]) -> list[str]:
    errors = validate("approval-config.v1", config)
    if errors:
        return errors
    mode = config.get("approval_mode")
    if mode not in ("single", "team"):
        errors.append(f"unsupported approval_mode: {mode}")
    ids = []
    for approver in config.get("approvers", []):
        if approver.get("id") in ids:
            errors.append(f"duplicate approver id: {approver.get('id')}")
        ids.append(approver.get("id"))
        for scope in approver.get("scopes", []):
            if scope not in SCOPES:
                errors.append(f"unknown approval scope {scope!r} for approver {approver.get('id')}")
    policy = config.get("policy") or {}
    if not isinstance(policy, dict):
        errors.append("policy must be an object")
    else:
        for scope, item in policy.items():
            if scope not in SCOPES:
                errors.append(f"unknown policy scope: {scope}")
            elif not isinstance(item, dict):
                errors.append(f"policy.{scope} must be an object")
    return errors


def load_approval_config(root: Path) -> dict[str, Any] | None:
    path = Path(root) / APPROVAL_CONFIG_REL
    if not path.is_file():
        return None
    try:
        data = parse_yaml(path.read_text(encoding="utf-8"))
    except (OSError, YamlError) as exc:
        raise ValueError(f"cannot parse approval.yaml: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("approval.yaml must be a mapping")
    if data.get("schema_version") != 1:
        raise ValueError(f"unsupported approval.yaml schema_version: {data.get('schema_version')!r}")
    return data


def approver_config_digest(config: dict[str, Any]) -> str:
    payload = json.dumps(config, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def plan_approval_config(
    root: Path,
    new_config: dict[str, Any],
    *,
    actor: str = "desktop-gui",
    reason: str = "update approval configuration",
) -> tuple[Plan, list[Diagnostic]]:
    """Build a plan for changing approval.yaml (GUI-only, audited, backed up)."""
    root = Path(root)
    diagnostics: list[Diagnostic] = []
    plan = Plan(project_root=str(root), status="preview")
    errors = validate_approval_config(new_config)
    if errors:
        for message in errors:
            diagnostics.append(Diagnostic("approval.config-invalid", BLOCKED, message, area="approval", remedy="Fix approval configuration fields"))
        plan.status = "blocked"
        plan.blocked = True
        plan.errors = errors
        return plan, diagnostics
    if not new_config.get("approvers"):
        diagnostics.append(Diagnostic("approval.config-invalid", BLOCKED, "at least one approver is required", area="approval"))
        plan.status = "blocked"
        plan.blocked = True
        plan.errors = ["at least one approver is required"]
        return plan, diagnostics
    if new_config.get("approval_mode") == "team":
        plan.warnings.append({"code": "approval.invalid", "level": "warning", "area": "approval", "message": "team approval mode is reserved for a later release; MVP uses single approvers"})
    content = dump_yaml(new_config)
    target = APPROVAL_CONFIG_REL
    existing = root / target
    if existing.is_file() and existing.read_text(encoding="utf-8") == content:
        plan.plan_id = bind_plan(plan, root, targets={})
        return plan, diagnostics
    plan.actions.append(
        Action(
            kind="sync" if existing.is_file() else "create",
            target=target,
            reason=reason,
            content=content,
            content_digest="sha256:" + hashlib.sha256(content.encode("utf-8")).hexdigest(),
        )
    )
    plan.plan_id = bind_plan(plan, root)
    return plan, diagnostics


__all__ = [
    "APPROVAL_CONFIG_REL",
    "SCOPES",
    "approver_config_digest",
    "default_approval_config",
    "load_approval_config",
    "plan_approval_config",
    "validate_approval_config",
]
