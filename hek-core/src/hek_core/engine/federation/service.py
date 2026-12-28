"""Workspace federation facade: binding CRUD, validation, sessions and board."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ...adapters.storage.jsonio import read_json
from ...kernel.diagnostics import BLOCKED
from .binding import (
    binding_path,
    bindings_for_root,
    get_binding,
    list_bindings,
    make_binding,
    remove_binding,
    save_binding,
    validate_binding,
)
from .board import board, board_commit_summary, board_run_gates
from .brief import brief_status, generate_brief, regenerate_briefs, relink_workspace
from .compat import check_workspace_compat
from .coordinator import validate_workspace_coordination
from .identity import IDENTITY_REL, contract_graph, load_identity, project_workspace
from .membership import (
    add_member_plan,
    apply_member_plan,
    apply_remove_member,
    remove_member_plan,
    set_primary_apply,
    set_primary_plan,
)
from .session import build_session, guard_path


def _error(code: str, message: str, diagnostics: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "status": "blocked",
        "exit_code": 2,
        "error_code": code,
        "errors": [message],
        "diagnostics": diagnostics or [{"code": code, "level": "blocked", "area": "workspace", "message": message}],
    }


def list_workspaces(root: Path | str | None = None) -> dict[str, Any]:
    items = []
    bindings = list_bindings()
    if root is not None:
        relevant = bindings_for_root(root)
        for binding in relevant:
            if not any(item["workspace_id"] == binding["workspace_id"] for item in items):
                items.append({"workspace_id": binding["workspace_id"], "name": binding.get("name"), "primary_unit_id": binding.get("primary_unit_id"), "units": binding.get("units", [])})
        return {"status": "ok", "exit_code": 0, "workspaces": items, "for_root": [item["workspace_id"] for item in relevant]}
    for binding in bindings:
        items.append(
            {
                "workspace_id": binding.get("workspace_id"),
                "name": binding.get("name"),
                "primary_unit_id": binding.get("primary_unit_id"),
                "units": binding.get("units", []),
            }
        )
    return {"status": "ok", "exit_code": 0, "workspaces": items}


def get_workspace(workspace_id: str) -> dict[str, Any]:
    binding = get_binding(workspace_id)
    if binding is None:
        return _error("workspace.binding-stale", f"workspace binding not found: {workspace_id}")
    validation = validate_binding(binding)
    briefs = {}
    for unit in binding.get("units", []):
        path = Path(unit["path"])
        if path.is_dir():
            briefs[unit["unit_id"]] = brief_status(path, workspace_id, binding=binding)
    return {"status": "ok", "exit_code": 0, "binding": binding, "validation": validation, "briefs": briefs}


def validate_workspace(workspace_id: str | None = None, *, binding: dict[str, Any] | None = None) -> dict[str, Any]:
    if binding is None:
        if not workspace_id:
            return _error("workspace.membership-invalid", "workspace_id or binding is required")
        binding = get_binding(workspace_id)
        if binding is None:
            return _error("workspace.binding-stale", f"workspace binding not found: {workspace_id}")
    validation = validate_binding(binding)
    member_paths = {unit["unit_id"]: Path(unit["path"]) for unit in binding.get("units", []) if Path(unit["path"]).is_dir()}
    coordination = validate_workspace_coordination(binding["workspace_id"], member_paths) if member_paths else {"ok": False, "diagnostics": [], "coordinator": None}
    diagnostics = list(validation["diagnostics"]) + list(coordination.get("diagnostics", []))
    return {
        "status": "ok" if validation["ok"] and coordination.get("ok", True) else "blocked",
        "exit_code": 0 if validation["ok"] else 2,
        "ok": validation["ok"] and coordination.get("ok", False),
        "binding_validation": validation,
        "coordination": coordination,
        "diagnostics": diagnostics,
    }


def create_workspace(
    workspace_id: str,
    name: str,
    primary_unit_id: str,
    units: list[dict[str, Any]],
    *,
    generate_briefs: bool = True,
) -> dict[str, Any]:
    try:
        binding = make_binding(workspace_id, name, primary_unit_id, units)
    except (ValueError, KeyError) as exc:
        return _error("workspace.membership-invalid", str(exc))
    validation = validate_binding(binding)
    if not validation["ok"]:
        return _error(
            validation["diagnostics"][0]["code"],
            validation["diagnostics"][0]["message"],
            validation["diagnostics"],
        )
    save_binding(binding)
    briefs = regenerate_briefs(workspace_id, binding=binding) if generate_briefs else {"ok": True, "results": [], "diagnostics": []}
    return {"status": "ok", "exit_code": 0, "binding": binding, "briefs": briefs, "diagnostics": validation["diagnostics"]}


def update_workspace(workspace_id: str, *, name: str | None = None, units: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    binding = get_binding(workspace_id)
    if binding is None:
        return _error("workspace.binding-stale", f"workspace binding not found: {workspace_id}")
    updated = dict(binding)
    if name is not None:
        updated["name"] = name
    if units is not None:
        normalized = []
        for item in units:
            entry = {"unit_id": item["unit_id"], "path": str(item["path"])}
            for key in ("repo_url", "availability"):
                if item.get(key):
                    entry[key] = item[key]
            normalized.append(entry)
        updated["units"] = normalized
        if not any(item["unit_id"] == updated.get("primary_unit_id") for item in normalized):
            return _error("workspace.primary-missing", "primary_unit_id must be one of the units")
    validation = validate_binding(updated)
    if not validation["ok"]:
        return _error(validation["diagnostics"][0]["code"], validation["diagnostics"][0]["message"], validation["diagnostics"])
    save_binding(updated)
    briefs = regenerate_briefs(workspace_id, binding=updated)
    return {"status": "ok", "exit_code": 0, "binding": updated, "briefs": briefs}


def remove_workspace(workspace_id: str) -> dict[str, Any]:
    binding = get_binding(workspace_id)
    if binding is None:
        return _error("workspace.binding-stale", f"workspace binding not found: {workspace_id}")
    for unit in binding.get("units", []):
        path = Path(unit["path"])
        if path.is_dir():
            brief_dir = path / ".hek" / "state" / "workspace" / workspace_id
            for name in ("brief.json", "brief.md", ".gitignore"):
                target = brief_dir / name
                if target.is_file():
                    try:
                        target.unlink()
                    except OSError:
                        pass
            try:
                if brief_dir.is_dir() and not any(brief_dir.iterdir()):
                    brief_dir.rmdir()
            except OSError:
                pass
    remove_binding(workspace_id)
    return {"status": "ok", "exit_code": 0, "workspace_id": workspace_id, "removed": True}


def apply_binding(binding: dict[str, Any], *, regenerate: bool = True) -> dict[str, Any]:
    validation = validate_binding(binding)
    if not validation["ok"]:
        return _error(validation["diagnostics"][0]["code"], validation["diagnostics"][0]["message"], validation["diagnostics"])
    save_binding(binding)
    briefs = regenerate_briefs(binding["workspace_id"], binding=binding) if regenerate else {"ok": True, "results": [], "diagnostics": []}
    return {"status": "ok", "exit_code": 0, "binding": binding, "briefs": briefs, "diagnostics": validation["diagnostics"]}


def workspace_brief(workspace_id: str, *, root: Path | str | None = None) -> dict[str, Any]:
    binding = get_binding(workspace_id)
    if binding is None:
        return _error("workspace.binding-stale", f"workspace binding not found: {workspace_id}")
    if root is not None and Path(root).is_dir():
        generated = generate_brief(root, workspace_id, binding=binding)
        return {"status": "ok", "exit_code": 0, "brief": generated["brief"], "path": generated["path"], "md_path": generated["md_path"]}
    generated = regenerate_briefs(workspace_id, binding=binding)
    if not generated["ok"]:
        return _error("workspace.path-missing", "cannot generate briefs for all members", generated["diagnostics"])
    return {"status": "ok", "exit_code": 0, "briefs": generated["results"]}


def workspace_status(workspace_id: str) -> dict[str, Any]:
    result = board(workspace_id, page=1, page_size=500)
    if result["status"] != "ok":
        return result
    data = result["data"]
    return {
        "status": "ok",
        "exit_code": 0,
        "data": {
            "workspace_id": workspace_id,
            "health": data["health"],
            "primary_unit_id": data["primary_unit_id"],
            "diagnostics": data["diagnostics"],
            "units": [
                {
                    "unit_id": unit["unit_id"],
                    "status": unit["status"],
                    "primary": unit["primary"],
                    "kit_version": unit["kit_version"],
                    "pending_files": (unit.get("git") or {}).get("pending_count", 0),
                    "changes": unit["total_changes"],
                }
                for unit in data["units"]
            ],
            "coordinator_change": data["coordinator_change"],
            "contracts": data["contracts"],
            "cached": result.get("cached", False),
        },
    }


def workspace_verify(workspace_id: str) -> dict[str, Any]:
    binding = get_binding(workspace_id)
    if binding is None:
        return _error("workspace.binding-stale", f"workspace binding not found: {workspace_id}")
    validation = validate_binding(binding)
    compat = check_workspace_compat(workspace_id, binding=binding)
    member_paths = {unit["unit_id"]: Path(unit["path"]) for unit in binding.get("units", []) if Path(unit["path"]).is_dir()}
    coordination = validate_workspace_coordination(workspace_id, member_paths) if member_paths else {"ok": False, "diagnostics": [], "coordinator": None}
    brief_diags = []
    for unit in binding.get("units", []):
        path = Path(unit["path"])
        if path.is_dir():
            state = brief_status(path, workspace_id, binding=binding)
            brief_diags.extend(state.get("diagnostics", []))
    diagnostics = list(validation["diagnostics"]) + list(compat["diagnostics"]) + list(coordination.get("diagnostics", [])) + brief_diags
    ok = not any(item.get("level") == "blocked" for item in diagnostics) and coordination.get("ok", True) and compat["ok"]
    return {
        "status": "ok" if ok else "blocked",
        "exit_code": 0 if ok else 2,
        "ok": ok,
        "workspace_id": workspace_id,
        "binding": validation,
        "compat": compat,
        "coordination": coordination,
        "diagnostics": diagnostics,
    }


def workspace_graph(workspace_id: str) -> dict[str, Any]:
    binding = get_binding(workspace_id)
    if binding is None:
        return _error("workspace.binding-stale", f"workspace binding not found: {workspace_id}")
    identities: list[dict[str, Any]] = []
    for unit in binding.get("units", []):
        path = Path(unit["path"])
        if path.is_dir() and (path / IDENTITY_REL).is_file():
            try:
                identities.append(load_identity(path))
            except Exception:  # noqa: BLE001
                continue
    graph = contract_graph(identities)
    projection = project_workspace(identities, workspace_id=workspace_id)
    return {"status": "ok", "exit_code": 0, "workspace_id": workspace_id, "contracts": graph["contracts"], "edges": graph["edges"], "diagnostics": graph["diagnostics"], "projection": projection}


__all__ = [
    "add_member_plan",
    "apply_binding",
    "apply_member_plan",
    "apply_remove_member",
    "board",
    "board_commit_summary",
    "board_run_gates",
    "build_session",
    "create_workspace",
    "get_workspace",
    "guard_path",
    "list_workspaces",
    "relink_workspace",
    "remove_member_plan",
    "remove_workspace",
    "set_primary_apply",
    "set_primary_plan",
    "update_workspace",
    "validate_workspace",
    "workspace_brief",
    "workspace_graph",
    "workspace_status",
    "workspace_verify",
]
