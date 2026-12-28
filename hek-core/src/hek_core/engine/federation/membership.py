"""Workspace membership changes: add initialized member, route uninitialized, change primary."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from ...adapters.storage.jsonio import write_json
from ...kernel.apply import bind_plan
from ...kernel.backup import restore_backup
from ...kernel.git import GitError, is_git_repo, run_git
from ...kernel.operation import Action, Plan
from ...kernel.plan_store import apply_stored_plan, load_plan, load_plan_record, save_plan
from ...kernel.versioning import utc_now
from ...kernel.yaml import dump_yaml
from ..onboarding.service import detect as onboarding_detect
from ..onboarding.service import legacy_active_files
from .binding import (
    binding_path,
    bindings_dir,
    get_binding,
    save_binding,
    validate_binding,
)
from .brief import regenerate_briefs
from .identity import (
    IDENTITY_REL,
    add_membership,
    load_identity,
    membership_for,
    remove_membership,
    set_primary,
    write_identity,
)


def _diag(code: str, message: str, *, level: str = "blocked", remedy: str | None = None, unit_id: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {"code": code, "level": level, "area": "workspace", "message": message}
    if remedy:
        item["remedy"] = remedy
    if unit_id:
        item["unit_id"] = unit_id
    return item


def _combined_plan_dir() -> Path:
    return bindings_dir() / "plans"


def _root_identity_sync_plan(root: Path, updated: dict[str, Any], *, reason: str, operation: str, extra: dict[str, Any]) -> Plan:
    content = dump_yaml(updated)
    plan = Plan(project_root=str(root), status="preview", actions=[Action(kind="sync", target=IDENTITY_REL, reason=reason, content=content)])
    plan.plan_id = bind_plan(plan, root)
    save_plan(root, plan, operation=operation, extra=extra)
    return plan


def _respond_plan(plan: Plan, root: Path, **extra: Any) -> dict[str, Any]:
    return {
        "status": "preview",
        "exit_code": 0,
        "blocked": False,
        "plan_id": plan.plan_id,
        "plan": plan.to_dict(),
        "root": str(root),
        **extra,
    }


def add_member_plan(
    workspace_id: str,
    member_path: str | Path,
    *,
    primary: bool | None = None,
    unit_id: str | None = None,
    unit_kind: str | None = None,
    agent: str | None = None,
) -> dict[str, Any]:
    """Plan adding a member project to a workspace.

    Uninitialized projects are routed to the initialization wizard with a
    prefill payload; no files are written on blocked/onboarding-required paths.
    """
    binding = get_binding(workspace_id)
    if binding is None:
        return {"status": "blocked", "exit_code": 2, "blocked": True, "plan_id": None, "errors": [f"workspace binding not found: {workspace_id}"], "diagnostics": [_diag("workspace.binding-stale", f"binding not found: {workspace_id}")]}
    path = Path(member_path)
    if not path.is_dir():
        return {"status": "blocked", "exit_code": 2, "blocked": True, "plan_id": None, "errors": [f"member path does not exist: {member_path}"], "diagnostics": [_diag("workspace.path-missing", f"member path does not exist: {member_path}")]}
    try:
        if not is_git_repo(path):
            raise GitError("not a repo")
        top = Path(run_git(path, "rev-parse", "--show-toplevel").stdout.strip()).resolve()
        if top != path.resolve():
            return {"status": "blocked", "exit_code": 2, "blocked": True, "plan_id": None, "errors": ["member path must be a Git repository root"], "diagnostics": [_diag("project.not-git-repo", "member path must be a Git repository root")]}
    except GitError:
        return {"status": "blocked", "exit_code": 2, "blocked": True, "plan_id": None, "errors": [f"not a Git repository: {member_path}"], "diagnostics": [_diag("project.not-git-repo", f"not a Git repository: {member_path}")]}
    resolved = path.resolve()
    detect_data = onboarding_detect(resolved)
    state = detect_data.get("state")
    has_membership_primary = any(unit["unit_id"] == binding.get("primary_unit_id") for unit in binding.get("units", []))
    suggested_primary = bool(primary) if primary is not None else (not has_membership_primary)
    prefill = {
        "workspace_id": workspace_id,
        "path": str(resolved),
        "unit_id": unit_id or resolved.name.lower().replace("_", "-"),
        "unit_kind": unit_kind,
        "primary": suggested_primary,
        "agent": agent,
        "detected_stacks": detect_data.get("stacks", {}).get("domains", {}),
    }
    if state in ("legacy", "relayout") or legacy_active_files(resolved):
        return {
            "status": "migration-required",
            "exit_code": 0,
            "blocked": False,
            "plan_id": None,
            "next_action": "migrate-and-associate",
            "prefill": prefill,
            "errors": [],
            "diagnostics": [_diag("migration.required", "member project requires one-time migration before association", level="warning", remedy="Run the migration wizard, then add the member again")],
        }
    if state in ("fresh", "partial") or not (resolved / ".hek" / "VERSION").is_file():
        return {
            "status": "onboarding-required",
            "exit_code": 0,
            "blocked": False,
            "plan_id": None,
            "next_action": "initialize-and-associate",
            "prefill": prefill,
            "errors": [],
            "diagnostics": [_diag("unit.no-harness", "member project is not onboarded to HEK", level="warning", remedy="Initialize the project in the wizard, then associate it with the workspace")],
        }
    try:
        identity = load_identity(resolved)
    except Exception as exc:  # noqa: BLE001
        return {"status": "blocked", "exit_code": 2, "blocked": True, "plan_id": None, "errors": [str(exc)], "diagnostics": [_diag("identity.schema", str(exc))]}
    member_unit_id = identity.get("unit_id")
    if any(unit["unit_id"] == member_unit_id for unit in binding.get("units", [])) or membership_for(identity, workspace_id):
        return {
            "status": "blocked",
            "exit_code": 2,
            "blocked": True,
            "plan_id": None,
            "errors": [f"member already associated: {member_unit_id}"],
            "diagnostics": [_diag("workspace.duplicate-membership", f"member {member_unit_id} already belongs to workspace {workspace_id}")],
        }
    if suggested_primary and has_membership_primary and binding.get("primary_unit_id"):
        return {
            "status": "blocked",
            "exit_code": 2,
            "blocked": True,
            "plan_id": None,
            "errors": ["workspace already has a primary repository; use set_primary to change it"],
            "diagnostics": [_diag("workspace.primary-duplicate", "workspace already has a primary repository", remedy="Use workspace.set-primary after adding the member")],
        }
    updated = add_membership(identity, workspace_id, primary=suggested_primary)
    plan = _root_identity_sync_plan(
        resolved,
        updated,
        reason=f"add workspace membership {workspace_id}",
        operation="workspace.add-member",
        extra={"action": "add-member", "workspace_id": workspace_id, "member_path": str(resolved), "unit_id": member_unit_id, "primary": suggested_primary},
    )
    return _respond_plan(plan, resolved, workspace_id=workspace_id, unit_id=member_unit_id, primary=suggested_primary, next_action="apply")


def apply_member_plan(workspace_id: str, member_path: str | Path, plan_id: str) -> dict[str, Any]:
    resolved = Path(member_path).resolve()
    record = load_plan_record(resolved, plan_id)
    if record is None:
        return {"status": "error", "exit_code": 2, "error_code": "operation.not-found", "errors": [f"plan not found: {plan_id}"]}
    extra = record.get("extra") or {}
    if extra.get("workspace_id") != workspace_id:
        return {"status": "blocked", "exit_code": 2, "error_code": "workspace.membership-invalid", "errors": ["plan belongs to a different workspace"]}
    outcome = apply_stored_plan(resolved, plan_id, operation="workspace.add-member")
    if outcome.get("status") != "ok":
        return outcome
    binding = get_binding(workspace_id)
    if binding is None:
        return {**outcome, "status": "error", "exit_code": 2, "error_code": "workspace.binding-stale", "errors": ["binding disappeared during apply"]}
    identity = load_identity(resolved)
    unit_id = identity.get("unit_id")
    primary = bool(extra.get("primary", False))
    units = [unit for unit in binding.get("units", []) if unit["unit_id"] != unit_id]
    units.append({"unit_id": unit_id, "path": str(resolved), **({"repo_url": identity["repo_url"]} if identity.get("repo_url") else {})})
    if primary or not any(unit["unit_id"] == binding.get("primary_unit_id") for unit in units):
        binding["primary_unit_id"] = unit_id
    binding["units"] = units
    validation = validate_binding(binding)
    if not validation["ok"]:
        return {**outcome, "status": "error", "exit_code": 2, "error_code": "workspace.membership-invalid", "errors": [item["message"] for item in validation["diagnostics"] if item["level"] == "blocked"], "diagnostics": validation["diagnostics"]}
    save_binding(binding)
    briefs = regenerate_briefs(workspace_id, binding=binding)
    return {**outcome, "binding": binding, "briefs": briefs, "unit_id": unit_id}


def _store_combined_plan(record: dict[str, Any]) -> str:
    plan_id = hashlib.sha256(json.dumps(record, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    directory = _combined_plan_dir()
    directory.mkdir(parents=True, exist_ok=True)
    write_json(directory / f"{plan_id}.json", {**record, "plan_id": plan_id})
    return plan_id


def _load_combined_plan(plan_id: str) -> dict[str, Any] | None:
    if not plan_id or any(char in plan_id for char in "/\\") or ".." in plan_id:
        return None
    path = _combined_plan_dir() / f"{plan_id}.json"
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def set_primary_plan(workspace_id: str, new_primary_unit_id: str) -> dict[str, Any]:
    binding = get_binding(workspace_id)
    if binding is None:
        return {"status": "blocked", "exit_code": 2, "blocked": True, "plan_id": None, "errors": [f"binding not found: {workspace_id}"], "diagnostics": [_diag("workspace.binding-stale", f"binding not found: {workspace_id}")]}
    units = {unit["unit_id"]: unit for unit in binding.get("units", [])}
    if new_primary_unit_id not in units:
        return {"status": "blocked", "exit_code": 2, "blocked": True, "plan_id": None, "errors": [f"unit not in workspace: {new_primary_unit_id}"], "diagnostics": [_diag("workspace.membership-invalid", f"unit not in workspace: {new_primary_unit_id}")]}
    old_primary = binding.get("primary_unit_id")
    if old_primary == new_primary_unit_id:
        return {"status": "preview", "exit_code": 0, "blocked": False, "plan_id": None, "noop": True, "warnings": [{"code": "workspace.noop", "level": "info", "area": "workspace", "message": "unit is already primary"}], "child_plans": []}
    children: list[dict[str, Any]] = []
    for unit_id in filter(None, [old_primary, new_primary_unit_id]):
        unit = units.get(unit_id)
        if unit is None or not Path(unit["path"]).is_dir():
            return {"status": "blocked", "exit_code": 2, "blocked": True, "plan_id": None, "errors": [f"unit path missing: {unit_id}"], "diagnostics": [_diag("workspace.path-missing", f"unit path missing: {unit_id}")]}
        root = Path(unit["path"]).resolve()
        identity = load_identity(root)
        updated = set_primary(identity, workspace_id, unit_id == new_primary_unit_id)
        plan = _root_identity_sync_plan(
            root,
            updated,
            reason=f"set workspace {workspace_id} primary",
            operation="workspace.set-primary",
            extra={"action": "set-primary", "workspace_id": workspace_id, "new_primary": new_primary_unit_id},
        )
        children.append({"unit_id": unit_id, "root": str(root), "plan_id": plan.plan_id, "plan": plan.to_dict()})
    combined_id = _store_combined_plan({"workspace_id": workspace_id, "old_primary": old_primary, "new_primary": new_primary_unit_id, "children": [{"unit_id": child["unit_id"], "root": child["root"], "plan_id": child["plan_id"]} for child in children]})
    return {
        "status": "preview",
        "exit_code": 0,
        "blocked": False,
        "plan_id": combined_id,
        "child_plans": children,
        "old_primary": old_primary,
        "new_primary": new_primary_unit_id,
    }


def set_primary_apply(workspace_id: str, plan_id: str) -> dict[str, Any]:
    record = _load_combined_plan(plan_id)
    if record is None or record.get("workspace_id") != workspace_id:
        return {"status": "error", "exit_code": 2, "error_code": "operation.not-found", "errors": [f"plan not found: {plan_id}"]}
    applied: list[dict[str, Any]] = []
    for child in record.get("children", []):
        outcome = apply_stored_plan(Path(child["root"]), child["plan_id"], operation="workspace.set-primary")
        if outcome.get("status") != "ok":
            rolled_back = False
            if applied:
                for previous in reversed(applied):
                    backup_id = previous.get("backup_id")
                    if backup_id:
                        try:
                            restore_backup(Path(previous["root"]), backup_id)
                            rolled_back = True
                        except Exception:  # noqa: BLE001
                            pass
            return {**outcome, "status": "error", "exit_code": 2, "error_code": outcome.get("error_code") or "operation.error", "rolled_back": rolled_back, "applied": applied}
        applied.append({"root": child["root"], "unit_id": child["unit_id"], "backup_id": outcome.get("backup_id"), "receipt": outcome.get("receipt")})
    binding = get_binding(workspace_id)
    if binding is not None:
        binding["primary_unit_id"] = record["new_primary"]
        validation = validate_binding(binding)
        if validation["ok"]:
            save_binding(binding)
            briefs = regenerate_briefs(workspace_id, binding=binding)
        else:
            briefs = {"ok": False, "diagnostics": validation["diagnostics"]}
    else:
        briefs = {"ok": False, "diagnostics": [_diag("workspace.binding-stale", "binding disappeared")]}
    try:
        (_combined_plan_dir() / f"{plan_id}.json").unlink()
    except OSError:
        pass
    return {
        "status": "ok",
        "exit_code": 0,
        "plan_id": plan_id,
        "applied": applied,
        "binding": binding,
        "briefs": briefs,
        "record": {"workspace_id": workspace_id, "old_primary": record.get("old_primary"), "new_primary": record.get("new_primary"), "applied_at": utc_now()},
    }


def remove_member_plan(workspace_id: str, unit_id: str, *, new_primary_unit_id: str | None = None) -> dict[str, Any]:
    binding = get_binding(workspace_id)
    if binding is None:
        return {"status": "blocked", "exit_code": 2, "blocked": True, "plan_id": None, "errors": [f"binding not found: {workspace_id}"], "diagnostics": [_diag("workspace.binding-stale", f"binding not found: {workspace_id}")]}
    units = {unit["unit_id"]: unit for unit in binding.get("units", [])}
    if unit_id not in units:
        return {"status": "blocked", "exit_code": 2, "blocked": True, "plan_id": None, "errors": [f"unit not in workspace: {unit_id}"], "diagnostics": [_diag("workspace.membership-invalid", f"unit not in workspace: {unit_id}")]}
    is_primary = binding.get("primary_unit_id") == unit_id
    remaining = [uid for uid in units if uid != unit_id]
    if is_primary and remaining and not new_primary_unit_id:
        return {
            "status": "blocked",
            "exit_code": 2,
            "blocked": True,
            "plan_id": None,
            "errors": ["removing the primary requires selecting a new primary"],
            "diagnostics": [_diag("workspace.primary-missing", "cannot remove primary without designating a new primary", remedy="Pass new_primary_unit_id")],
        }
    if new_primary_unit_id and new_primary_unit_id not in remaining:
        return {"status": "blocked", "exit_code": 2, "blocked": True, "plan_id": None, "errors": [f"invalid new primary: {new_primary_unit_id}"], "diagnostics": [_diag("workspace.membership-invalid", f"invalid new primary: {new_primary_unit_id}")]}
    unit = units[unit_id]
    root = Path(unit["path"]).resolve()
    if not (root / IDENTITY_REL).is_file():
        return {"status": "blocked", "exit_code": 2, "blocked": True, "plan_id": None, "errors": ["member identity missing"], "diagnostics": [_diag("identity.missing", "member identity missing")]}
    identity = load_identity(root)
    updated = remove_membership(identity, workspace_id)
    plan = _root_identity_sync_plan(
        root,
        updated,
        reason=f"remove workspace membership {workspace_id}",
        operation="workspace.remove-member",
        extra={"action": "remove-member", "workspace_id": workspace_id, "unit_id": unit_id, "new_primary_unit_id": new_primary_unit_id},
    )
    return _respond_plan(plan, root, workspace_id=workspace_id, unit_id=unit_id, new_primary_unit_id=new_primary_unit_id)


def apply_remove_member(workspace_id: str, plan_id: str) -> dict[str, Any]:
    directory = _combined_plan_dir()
    directory.mkdir(parents=True, exist_ok=True)
    binding = get_binding(workspace_id)
    if binding is None:
        return {"status": "blocked", "exit_code": 2, "error_code": "workspace.binding-stale", "errors": ["binding not found"]}
    # Locate the plan record inside its member repo.
    for unit in binding.get("units", []):
        path = Path(unit["path"])
        if not path.is_dir():
            continue
        record = load_plan_record(path, plan_id)
        if record is None:
            continue
        extra = record.get("extra") or {}
        if extra.get("action") != "remove-member" or extra.get("workspace_id") != workspace_id:
            continue
        outcome = apply_stored_plan(path, plan_id, operation="workspace.remove-member")
        if outcome.get("status") != "ok":
            return outcome
        binding["units"] = [item for item in binding.get("units", []) if item["unit_id"] != extra["unit_id"]]
        if binding.get("primary_unit_id") == extra["unit_id"] and extra.get("new_primary_unit_id"):
            binding["primary_unit_id"] = extra["new_primary_unit_id"]
            new_primary_unit = next((item for item in binding["units"] if item["unit_id"] == extra["new_primary_unit_id"]), None)
            if new_primary_unit and Path(new_primary_unit["path"]).is_dir():
                new_root = Path(new_primary_unit["path"])
                new_identity = load_identity(new_root)
                new_updated = set_primary(new_identity, workspace_id, True)
                write_identity(new_root, new_updated)
        save_binding(binding)
        briefs = regenerate_briefs(workspace_id, binding=binding)
        return {**outcome, "binding": binding, "briefs": briefs, "unit_id": extra["unit_id"]}
    return {"status": "error", "exit_code": 2, "error_code": "operation.not-found", "errors": [f"plan not found: {plan_id}"]}


__all__ = [
    "add_member_plan",
    "apply_member_plan",
    "apply_remove_member",
    "remove_member_plan",
    "set_primary_apply",
    "set_primary_plan",
]
