"""Skill pack import/update/enable/remove transactions.

Every state change is a snapshot-bound ``Plan → Confirm → Apply → Receipt``
operation executed through ``kernel.apply``/``kernel.plan_store``.  Plans inline
the validated UTF-8 pack files and state content so ``plan_id`` binds the exact
bytes that will be written; apply backs up existing targets and rolls back on
failure.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from ...config import global_dir
from ...kernel.apply import bind_plan
from ...kernel.operation import Action, Plan
from ...kernel.plan_store import apply_stored_plan, load_plan_record, save_plan
from . import store

IMPORT_APPLY_OPERATION = "skill.import.apply"
SET_ENABLED_APPLY_OPERATION = "skill.set-enabled.apply"
REMOVE_APPLY_OPERATION = "skill.remove.apply"


def _first_blocked(diagnostics: list[dict[str, Any]]) -> dict[str, Any]:
    for item in diagnostics:
        if isinstance(item, dict):
            return item
    return store.diag("skill.manifest-invalid", "skill operation blocked")


def _blocked_plan(
    diagnostics: list[dict[str, Any]],
    *,
    default_code: str = "skill.manifest-invalid",
    default_message: str = "skill operation blocked",
    **extra: Any,
) -> dict[str, Any]:
    first = _first_blocked(diagnostics) if diagnostics else store.diag(default_code, default_message)
    code = str(first.get("code") or default_code)
    message = str(first.get("message") or default_message)
    return {
        "status": "blocked",
        "exit_code": 2,
        "ok": False,
        "blocked": True,
        "plan_id": None,
        "plan": None,
        "error_code": code,
        "errors": [message],
        "diagnostics": diagnostics or [first],
        **extra,
    }


def _scope_context(
    scope: str,
    project_root: Path | str | None,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    scope_value = str(scope or "").strip().lower()
    if scope_value == "global":
        state, state_diagnostics = store.read_global_state()
        return {
            "scope": "global",
            "root": global_dir(),
            "plugins_prefix": store.GLOBAL_PLUGINS_REL,
            "state_rel": store.GLOBAL_STATE_REL,
            "state_fmt": "json",
            "state": state,
        }, state_diagnostics
    if scope_value == "project":
        root = store.validate_project_root(project_root)
        if root is None:
            return None, [
                store.diag(
                    "project.root-missing",
                    f"project scope requires an existing project directory: {project_root!r}",
                )
            ]
        state, state_diagnostics = store.read_project_state(root)
        return {
            "scope": "project",
            "root": root,
            "plugins_prefix": store.PROJECT_PLUGINS_REL,
            "state_rel": store.PROJECT_STATE_REL,
            "state_fmt": "yaml",
            "state": state,
        }, state_diagnostics
    return None, [store.diag("skill.scope-invalid", f"unsupported skill scope: {scope!r} (expected global or project)")]


def _state_action(ctx: dict[str, Any], state: dict[str, Any], reason: str) -> Action:
    state_path = Path(ctx["root"]) / ctx["state_rel"]
    kind = "update" if state_path.is_file() else "create"
    return Action(
        kind=kind,
        target=ctx["state_rel"],
        reason=reason,
        content=store.state_text(state, fmt=ctx["state_fmt"]),
    )


def _plan_response(
    operation: str,
    plan: Plan,
    *,
    scope: str,
    preview: dict[str, Any],
    warnings: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "status": "preview",
        "exit_code": 0,
        "ok": True,
        "blocked": False,
        "operation": operation,
        "scope": scope,
        "plan_id": plan.plan_id,
        "plan": plan.to_dict(),
        "preview": preview,
        "diagnostics": list(warnings or []),
    }


def _apply_result(
    operation: str,
    result: dict[str, Any],
) -> dict[str, Any]:
    status = str(result.get("status") or "error")
    ok = status == "ok"
    payload = {
        "status": status,
        "exit_code": int(result.get("exit_code") if isinstance(result.get("exit_code"), int) else (0 if ok else 2)),
        "ok": ok,
        **result,
    }
    extra = result.get("extra") if isinstance(result.get("extra"), dict) else {}
    if extra:
        payload["preview"] = extra.get("preview")
        payload["scope"] = extra.get("scope")
    if not ok:
        errors = payload.get("errors")
        if not isinstance(errors, list) or not errors:
            payload["errors"] = [str(payload.get("error_code") or status)]
        if not payload.get("error_code"):
            payload["error_code"] = str(payload.get("status") or "operation.error")
    return payload


def _read_plan_extra(root: Path, plan_id: str, operation: str) -> dict[str, Any] | None:
    record = load_plan_record(root, plan_id)
    if record is None:
        return None
    if record.get("operation") != operation:
        return None
    extra = record.get("extra")
    return extra if isinstance(extra, dict) else {}


def _preview_summary(
    manifest: dict[str, Any],
    files: dict[str, bytes],
    *,
    scope: str,
    update: bool,
    previous_version: str = "",
    previous_digest: str = "",
    missing_env: list[str] | None = None,
) -> dict[str, Any]:
    name = str(manifest["name"])
    scripts = [
        {
            "id": script["id"],
            "path": script["path"],
            "runtime": script.get("runtime", "python"),
            "risk": script.get("risk", "read"),
            "timeout_seconds": script.get("timeout_seconds", 60),
            "env_required": list(script.get("env_required") or []),
            "description": script.get("description", ""),
        }
        for script in manifest.get("scripts") or []
    ]
    env_required: list[str] = []
    for script in scripts:
        for env_name in script["env_required"]:
            if env_name not in env_required:
                env_required.append(env_name)
    actions = [
        {
            "id": f"{name}.{action['id']}",
            "action_id": action["id"],
            "kind": action.get("kind", "prompt"),
            "labels": action.get("labels") or {},
            "icon": action.get("icon"),
            "order": int(action.get("order", 100)),
            "reference": action.get("reference"),
            "when": action.get("when") or {},
        }
        for action in manifest.get("actions") or []
    ]
    file_list = [
        {
            "path": relative,
            "bytes": len(files[relative]),
            "sha256": "sha256:" + hashlib.sha256(files[relative]).hexdigest(),
        }
        for relative in sorted(files)
    ]
    return {
        "name": name,
        "version": manifest.get("version", ""),
        "description": manifest.get("description", ""),
        "scope": scope,
        "digest": manifest.get("digest", ""),
        "update": update,
        "previous_version": previous_version,
        "previous_digest": previous_digest,
        "conflicts": [],
        "files": file_list,
        "scripts": scripts,
        "env_required": env_required,
        "missing_env": list(missing_env or []),
        "actions": actions,
    }


def skill_import_plan(
    source: Path | str,
    scope: str = "global",
    project_root: Path | str | None = None,
    locale: str = "en",
) -> dict[str, Any]:
    """Validate a Skill pack source and create a snapshot-bound import/update plan."""
    del locale
    ctx, scope_diagnostics = _scope_context(scope, project_root)
    if ctx is None or any(item.get("level") == "blocked" for item in scope_diagnostics):
        return _blocked_plan(scope_diagnostics or [store.diag("skill.scope-invalid", "invalid scope")], scope=scope)
    files, source_diagnostics = store.collect_pack_source(source)
    if source_diagnostics:
        return _blocked_plan(source_diagnostics, scope=ctx["scope"])
    manifest, manifest_diagnostics = store.validate_pack(files)
    if manifest is None:
        return _blocked_plan(manifest_diagnostics, scope=ctx["scope"])
    name = str(manifest["name"])
    state = ctx["state"]
    state_skills = state.get("skills") if isinstance(state.get("skills"), dict) else {}
    existing = state_skills.get(name) if isinstance(state_skills, dict) else None
    pack_dir = Path(ctx["root"]) / ctx["plugins_prefix"] / name
    if not isinstance(existing, dict) and pack_dir.exists():
        return _blocked_plan(
            [
                store.diag(
                    "skill.conflict",
                    f"skill directory already exists without a state record: {name}",
                    remedy="remove the unmanaged directory or choose a different skill name",
                )
            ],
            scope=ctx["scope"],
        )
    update = isinstance(existing, dict)
    old_files = set()
    previous_version = ""
    previous_digest = ""
    if update:
        previous_version = str(existing.get("version") or "")
        previous_digest = str(existing.get("digest") or "")
        recorded = existing.get("files")
        if isinstance(recorded, dict):
            old_files = {str(rel) for rel in recorded.keys()}

    env_required: list[str] = []
    for script in manifest.get("scripts") or []:
        for env_name in script.get("env_required") or []:
            if env_name not in env_required:
                env_required.append(env_name)
    _values, missing_env = store.resolve_env_values(name, env_required)

    actions: list[Action] = []
    prefix = f"{ctx['plugins_prefix']}/{name}"
    new_files = set(files)
    for relative in sorted(files):
        kind = "update" if relative in old_files else "create"
        actions.append(
            Action(
                kind=kind,
                target=f"{prefix}/{relative}",
                reason=f"install skill {name} file {relative}",
                content=files[relative].decode("utf-8"),
            )
        )
    for relative in sorted(old_files - new_files):
        actions.append(
            Action(
                kind="delete",
                target=f"{prefix}/{relative}",
                reason=f"remove obsolete file {relative} from skill {name}",
            )
        )
    entry = {
        "version": manifest["version"],
        "digest": manifest["digest"],
        "files": dict(manifest["files"]),
        "enabled": existing.get("enabled") is not False if update else True,
        "installed_at": str(existing.get("installed_at") or store.now_iso()) if update else store.now_iso(),
        "updated_at": store.now_iso(),
    }
    new_state = {
        "schema_version": 1,
        "skills": {**state_skills, name: entry},
        "disabled_actions": list(state.get("disabled_actions") or []),
    }
    actions.append(_state_action(ctx, new_state, f"record skill {name} state ({ctx['scope']})"))
    plan = Plan(
        schema_version=1,
        status="preview",
        project_root=str(ctx["root"]),
        tier=2,
        actions=actions,
        warnings=(
            [store.diag("skill.env-missing", f"missing required environment variable(s) for {name}: {', '.join(missing_env)}", level="warning")]
            if missing_env
            else []
        ),
        errors=[],
    )
    bind_plan(plan, Path(ctx["root"]))
    preview = _preview_summary(
        manifest,
        files,
        scope=ctx["scope"],
        update=update,
        previous_version=previous_version,
        previous_digest=previous_digest,
        missing_env=missing_env,
    )
    extra = {
        "operation_kind": "import",
        "scope": ctx["scope"],
        "project_root": str(ctx["root"]) if ctx["scope"] == "project" else "",
        "preview": preview,
    }
    save_plan(Path(ctx["root"]), plan, operation=IMPORT_APPLY_OPERATION, extra=extra)
    return _plan_response(
        "skill.import.plan",
        plan,
        scope=ctx["scope"],
        preview=preview,
        warnings=list(plan.warnings),
    )


def skill_import_apply(
    plan_id: str,
    *,
    confirm: bool = False,
    scope: str = "global",
    project_root: Path | str | None = None,
) -> dict[str, Any]:
    if confirm is not True:
        return store.blocked("operation.confirm-required", "apply requires explicit confirmation (confirm=true)")
    ctx, scope_diagnostics = _scope_context(scope, project_root)
    if ctx is None or any(item.get("level") == "blocked" for item in scope_diagnostics):
        return _blocked_plan(scope_diagnostics or [store.diag("skill.scope-invalid", "invalid scope")], scope=scope)
    root = Path(ctx["root"])
    extra = _read_plan_extra(root, str(plan_id or ""), IMPORT_APPLY_OPERATION)
    if extra is None:
        return store.blocked("operation.not-found", f"skill import plan not found: {plan_id}")
    if extra.get("scope") and extra.get("scope") != ctx["scope"]:
        return store.blocked("skill.scope-invalid", f"plan belongs to scope {extra.get('scope')}, not {ctx['scope']}")
    result = apply_stored_plan(root, str(plan_id), operation=IMPORT_APPLY_OPERATION)
    response = _apply_result("skill.import.apply", result)
    if not response.get("ok"):
        _cleanup_empty_pack_dir(ctx, str(extra.get("preview", {}).get("name") or ""))
    return response


def _cleanup_empty_pack_dir(ctx: dict[str, Any], name: str) -> None:
    """Best-effort removal of an empty pack directory left behind by a rolled-back apply."""
    if not name or not store.NAME_RE.match(name):
        return
    pack_dir = Path(ctx["root"]) / ctx["plugins_prefix"] / name
    if not pack_dir.is_dir() or is_path_link_dir(pack_dir):
        return
    try:
        for path in sorted(pack_dir.rglob("*"), reverse=True):
            if path.is_dir():
                path.rmdir()
        pack_dir.rmdir()
    except OSError:
        pass


def is_path_link_dir(path: Path) -> bool:
    try:
        return path.is_symlink()
    except OSError:
        return False


def _find_action_record(
    root: Path | str | None,
    skill_name: str,
    action_id: str,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    from . import catalog

    records, diagnostics, _disabled = catalog.resolve_records(root, include_disabled=True)
    record = records.get(skill_name)
    if record is None:
        return None, diagnostics
    if not any(action.get("id") == action_id for action in record["manifest"].get("actions") or []):
        return None, diagnostics
    return record, diagnostics


def skill_set_enabled_plan(
    *,
    scope: str = "global",
    skill: str | None = None,
    action_id: str | None = None,
    enabled: bool = True,
    project_root: Path | str | None = None,
) -> dict[str, Any]:
    ctx, scope_diagnostics = _scope_context(scope, project_root)
    if ctx is None or any(item.get("level") == "blocked" for item in scope_diagnostics):
        return _blocked_plan(scope_diagnostics or [store.diag("skill.scope-invalid", "invalid scope")], scope=scope)
    if not isinstance(enabled, bool):
        return store.blocked("request.params-invalid", "enabled must be a boolean")
    state = ctx["state"]
    scope_root = Path(ctx["root"]) if ctx["scope"] == "project" else None
    skill_name = str(skill or "").strip()
    action_value = str(action_id or "").strip()
    if bool(skill_name) == bool(action_value):
        return _blocked_plan(
            [store.diag("skill.request-invalid", "provide exactly one of skill or action_id")],
            scope=ctx["scope"],
        )
    preview: dict[str, Any] = {"scope": ctx["scope"], "enabled": bool(enabled)}
    new_state = {
        "schema_version": 1,
        "skills": {name: dict(entry) for name, entry in (state.get("skills") or {}).items()},
        "disabled_actions": list(state.get("disabled_actions") or []),
    }
    if skill_name:
        if skill_name in set(store.builtin_skill_names()) | set(store.RESERVED_SKILL_NAMES) or any(
            skill_name.startswith(prefix) for prefix in store.RESERVED_PREFIXES
        ):
            return _blocked_plan(
                [store.diag("skill.builtin-readonly", f"built-in skill cannot be enabled/disabled: {skill_name}")],
                scope=ctx["scope"],
            )
        entry = new_state["skills"].get(skill_name)
        if not isinstance(entry, dict):
            return _blocked_plan(
                [store.diag("skill.not-found", f"skill is not installed in the {ctx['scope']} scope: {skill_name}")],
                scope=ctx["scope"],
            )
        entry["enabled"] = bool(enabled)
        preview.update({"kind": "set-enabled", "skill": skill_name})
        reason = f"{'enable' if enabled else 'disable'} skill {skill_name} ({ctx['scope']})"
    else:
        parts = action_value.split(".", 1)
        if len(parts) != 2 or not parts[0] or not parts[1]:
            return _blocked_plan(
                [store.diag("skill.not-found", f"invalid action id: {action_value!r} (expected <skill>.<action>)")],
                scope=ctx["scope"],
            )
        owner, action_local = parts
        record, _diagnostics = _find_action_record(
            scope_root,
            owner,
            action_local,
        )
        if record is None:
            return _blocked_plan(
                [store.diag("skill.not-found", f"unknown action id: {action_value}")],
                scope=ctx["scope"],
            )
        disabled = new_state["disabled_actions"]
        if enabled:
            new_state["disabled_actions"] = [item for item in disabled if item != action_value]
        elif action_value not in disabled:
            new_state["disabled_actions"] = sorted([*disabled, action_value])
        preview.update({"kind": "set-enabled", "action_id": action_value, "skill": owner})
        reason = f"{'enable' if enabled else 'disable'} action {action_value}"
    action = _state_action(ctx, new_state, reason)
    plan = Plan(
        schema_version=1,
        status="preview",
        project_root=str(ctx["root"]),
        tier=2,
        actions=[action],
        warnings=[],
        errors=[],
    )
    bind_plan(plan, Path(ctx["root"]))
    extra = {
        "operation_kind": "set-enabled",
        "scope": ctx["scope"],
        "project_root": str(ctx["root"]) if ctx["scope"] == "project" else "",
        "preview": preview,
    }
    save_plan(Path(ctx["root"]), plan, operation=SET_ENABLED_APPLY_OPERATION, extra=extra)
    return _plan_response("skill.set-enabled.plan", plan, scope=ctx["scope"], preview=preview)


def skill_set_enabled_apply(
    plan_id: str,
    *,
    confirm: bool = False,
    scope: str = "global",
    project_root: Path | str | None = None,
) -> dict[str, Any]:
    if confirm is not True:
        return store.blocked("operation.confirm-required", "apply requires explicit confirmation (confirm=true)")
    ctx, scope_diagnostics = _scope_context(scope, project_root)
    if ctx is None or any(item.get("level") == "blocked" for item in scope_diagnostics):
        return _blocked_plan(scope_diagnostics or [store.diag("skill.scope-invalid", "invalid scope")], scope=scope)
    root = Path(ctx["root"])
    extra = _read_plan_extra(root, str(plan_id or ""), SET_ENABLED_APPLY_OPERATION)
    if extra is None:
        return store.blocked("operation.not-found", f"skill state plan not found: {plan_id}")
    if extra.get("scope") and extra.get("scope") != ctx["scope"]:
        return store.blocked("skill.scope-invalid", f"plan belongs to scope {extra.get('scope')}, not {ctx['scope']}")
    result = apply_stored_plan(root, str(plan_id), operation=SET_ENABLED_APPLY_OPERATION)
    return _apply_result("skill.set-enabled.apply", result)


def skill_remove_plan(
    skill: str,
    *,
    scope: str = "global",
    project_root: Path | str | None = None,
) -> dict[str, Any]:
    ctx, scope_diagnostics = _scope_context(scope, project_root)
    if ctx is None or any(item.get("level") == "blocked" for item in scope_diagnostics):
        return _blocked_plan(scope_diagnostics or [store.diag("skill.scope-invalid", "invalid scope")], scope=scope)
    name = str(skill or "").strip()
    if not name:
        return _blocked_plan([store.diag("skill.request-invalid", "skill name is required")], scope=ctx["scope"])
    if name in set(store.builtin_skill_names()) | set(store.RESERVED_SKILL_NAMES) or any(
        name.startswith(prefix) for prefix in store.RESERVED_PREFIXES
    ):
        return _blocked_plan(
            [store.diag("skill.builtin-readonly", f"built-in skill cannot be removed: {name}")],
            scope=ctx["scope"],
        )
    state = ctx["state"]
    state_skills = state.get("skills") if isinstance(state.get("skills"), dict) else {}
    entry = state_skills.get(name) if isinstance(state_skills, dict) else None
    if not isinstance(entry, dict):
        return _blocked_plan(
            [store.diag("skill.not-found", f"skill is not installed in the {ctx['scope']} scope: {name}")],
            scope=ctx["scope"],
        )
    files_map = entry.get("files") if isinstance(entry.get("files"), dict) else {}
    prefix = f"{ctx['plugins_prefix']}/{name}"
    actions: list[Action] = []
    for relative in sorted(str(item) for item in files_map.keys()):
        actions.append(
            Action(
                kind="delete",
                target=f"{prefix}/{relative}",
                reason=f"remove skill {name} file {relative}",
            )
        )
    actions.append(
        Action(
            kind="delete",
            target=prefix,
            reason=f"remove skill {name} directory",
        )
    )
    disabled_actions = [
        item
        for item in (state.get("disabled_actions") or [])
        if not (isinstance(item, str) and item.startswith(f"{name}."))
    ]
    new_state = {
        "schema_version": 1,
        "skills": {key: value for key, value in state_skills.items() if key != name},
        "disabled_actions": disabled_actions,
    }
    actions.append(_state_action(ctx, new_state, f"remove skill {name} state ({ctx['scope']})"))
    plan = Plan(
        schema_version=1,
        status="preview",
        project_root=str(ctx["root"]),
        tier=2,
        actions=actions,
        warnings=[],
        errors=[],
    )
    bind_plan(plan, Path(ctx["root"]))
    preview = {
        "kind": "remove",
        "name": name,
        "version": str(entry.get("version") or ""),
        "digest": str(entry.get("digest") or ""),
        "scope": ctx["scope"],
        "files": sorted(str(item) for item in files_map.keys()),
    }
    extra = {
        "operation_kind": "remove",
        "scope": ctx["scope"],
        "project_root": str(ctx["root"]) if ctx["scope"] == "project" else "",
        "preview": preview,
    }
    save_plan(Path(ctx["root"]), plan, operation=REMOVE_APPLY_OPERATION, extra=extra)
    return _plan_response("skill.remove.plan", plan, scope=ctx["scope"], preview=preview)


def skill_remove_apply(
    plan_id: str,
    *,
    confirm: bool = False,
    scope: str = "global",
    project_root: Path | str | None = None,
) -> dict[str, Any]:
    if confirm is not True:
        return store.blocked("operation.confirm-required", "apply requires explicit confirmation (confirm=true)")
    ctx, scope_diagnostics = _scope_context(scope, project_root)
    if ctx is None or any(item.get("level") == "blocked" for item in scope_diagnostics):
        return _blocked_plan(scope_diagnostics or [store.diag("skill.scope-invalid", "invalid scope")], scope=scope)
    root = Path(ctx["root"])
    extra = _read_plan_extra(root, str(plan_id or ""), REMOVE_APPLY_OPERATION)
    if extra is None:
        return store.blocked("operation.not-found", f"skill removal plan not found: {plan_id}")
    if extra.get("scope") and extra.get("scope") != ctx["scope"]:
        return store.blocked("skill.scope-invalid", f"plan belongs to scope {extra.get('scope')}, not {ctx['scope']}")
    result = apply_stored_plan(root, str(plan_id), operation=REMOVE_APPLY_OPERATION)
    return _apply_result("skill.remove.apply", result)


def skill_apply(
    plan_id: str,
    *,
    confirm: bool = False,
    scope: str = "global",
    project_root: Path | str | None = None,
) -> dict[str, Any]:
    """Apply any stored skill plan by id, dispatching on its recorded operation."""
    if confirm is not True:
        return store.blocked("operation.confirm-required", "apply requires explicit confirmation (confirm=true)")
    ctx, scope_diagnostics = _scope_context(scope, project_root)
    if ctx is None or any(item.get("level") == "blocked" for item in scope_diagnostics):
        return _blocked_plan(scope_diagnostics or [store.diag("skill.scope-invalid", "invalid scope")], scope=scope)
    root = Path(ctx["root"])
    record = load_plan_record(root, str(plan_id or ""))
    if record is None:
        return store.blocked("operation.not-found", f"skill plan not found: {plan_id}")
    operation = str(record.get("operation") or "")
    if operation == IMPORT_APPLY_OPERATION:
        return skill_import_apply(plan_id, confirm=True, scope=scope, project_root=project_root)
    if operation == SET_ENABLED_APPLY_OPERATION:
        return skill_set_enabled_apply(plan_id, confirm=True, scope=scope, project_root=project_root)
    if operation == REMOVE_APPLY_OPERATION:
        return skill_remove_apply(plan_id, confirm=True, scope=scope, project_root=project_root)
    return store.blocked("operation.not-found", f"unknown skill plan operation: {operation!r}")


__all__ = [
    "IMPORT_APPLY_OPERATION",
    "REMOVE_APPLY_OPERATION",
    "SET_ENABLED_APPLY_OPERATION",
    "skill_apply",
    "skill_import_apply",
    "skill_import_plan",
    "skill_remove_apply",
    "skill_remove_plan",
    "skill_set_enabled_apply",
    "skill_set_enabled_plan",
]
