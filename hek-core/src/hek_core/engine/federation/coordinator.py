"""Coordinator governance rules (primary repo coordinator change + local implementation changes)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ...contracts import validate
from ...contracts.legacy import LegacyReadError
from ...kernel.paths import PathSafetyError, normalize_posix
from .binding import get_binding
from .identity import IDENTITY_REL, load_identity, membership_for

ROLES = ("coordinator", "provider", "consumer", "independent")


def _diag(code: str, message: str, *, remedy: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {"code": code, "level": "blocked", "area": "coordinator", "message": message}
    if remedy:
        item["remedy"] = remedy
    return item


def _read_governance(change_dir: Path) -> dict[str, Any] | None:
    path = change_dir / "governance.json"
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def workspace_block(change_dir: Path) -> dict[str, Any] | None:
    payload = _read_governance(Path(change_dir))
    if isinstance(payload, dict) and isinstance(payload.get("workspace"), dict):
        return payload["workspace"]
    return None


def _local_identity(root: Path) -> dict[str, Any] | None:
    if not (root / IDENTITY_REL).is_file():
        return None
    try:
        return load_identity(root)
    except (LegacyReadError, ValueError):
        return None


def _active_changes(root: Path) -> list[Path]:
    changes = Path(root) / "openspec" / "changes"
    if not changes.is_dir():
        return []
    return [item for item in sorted(changes.iterdir()) if item.is_dir() and item.name != "archive"]


def _archived_changes(root: Path) -> list[Path]:
    archive = Path(root) / "openspec" / "changes" / "archive"
    if not archive.is_dir():
        return []
    result: list[Path] = []
    for item in sorted(archive.iterdir()):
        if item.is_dir():
            result.append(item)
    return result


def find_coordinator_changes(root: Path | str, workspace_id: str | None = None) -> list[dict[str, Any]]:
    root = Path(root)
    found: list[dict[str, Any]] = []
    for change in _active_changes(root):
        workspace = workspace_block(change)
        if workspace and workspace.get("role") == "coordinator":
            if workspace_id is None or workspace.get("workspace_id") == workspace_id:
                found.append({"change_id": change.name, "workspace": workspace, "path": change})
    return found


def validate_governance_change(
    root: Path | str,
    change_id: str,
    *,
    primary_unit_id: str | None = None,
) -> dict[str, Any]:
    """Validate an active change's governance.json (v2 coordinator/implementation rules)."""
    root = Path(root)
    change_dir = root / "openspec" / "changes" / change_id
    diagnostics: list[dict[str, Any]] = []
    if not change_dir.is_dir():
        return {"ok": False, "change_id": change_id, "diagnostics": [_diag("spec.missing", f"change not found: {change_id}")]}
    governance_path = change_dir / "governance.json"
    if not governance_path.is_file():
        return {"ok": False, "change_id": change_id, "diagnostics": [_diag("configuration.invalid", f"governance.json missing for {change_id}")], "workspace": None}
    try:
        payload = json.loads(governance_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"ok": False, "change_id": change_id, "diagnostics": [_diag("configuration.invalid", f"invalid governance.json: {exc}")], "workspace": None}
    if not isinstance(payload, dict):
        return {"ok": False, "change_id": change_id, "diagnostics": [_diag("configuration.invalid", "governance.json must be an object")], "workspace": None}
    version = payload.get("schema_version")
    if version == 1:
        return {"ok": False, "change_id": change_id, "diagnostics": [_diag("migration.required", "governance v1 requires one-time migration", remedy="Run the migration wizard")], "workspace": None}
    if version not in (2,):
        return {"ok": False, "change_id": change_id, "diagnostics": [_diag("schema.unsupported", f"unsupported governance schema_version: {version!r}")], "workspace": None}
    workspace = payload.get("workspace")
    if not isinstance(workspace, dict):
        return {"ok": False, "change_id": change_id, "diagnostics": [_diag("coordinator.invalid", "governance.workspace block is missing")], "workspace": None}
    schema_errors = validate("governance.workspace.v2", workspace)
    if schema_errors:
        diagnostics.extend(_diag("coordinator.invalid", message) for message in schema_errors)
        return {"ok": False, "change_id": change_id, "diagnostics": diagnostics, "workspace": workspace}
    role = workspace.get("role")
    identity = _local_identity(root)
    local_unit = workspace.get("unit_id")
    workspace_id = workspace.get("workspace_id")
    if identity is not None:
        membership = membership_for(identity, workspace_id)
        if membership is None:
            diagnostics.append(_diag("workspace.membership-invalid", f"unit {identity.get('unit_id')} is not a member of workspace {workspace_id}"))
        elif local_unit != identity.get("unit_id"):
            diagnostics.append(_diag("coordinator.invalid", f"workspace.unit_id {local_unit} does not match local identity {identity.get('unit_id')}"))
        if primary_unit_id is None:
            primaries = [identity.get("unit_id") for item in identity.get("workspaces", []) if item.get("workspace_id") == workspace_id and item.get("primary")]
            if len(primaries) == 1:
                primary_unit_id = identity.get("unit_id") if primaries[0] == identity.get("unit_id") else primaries[0]
    if workspace.get("change_id") != change_id:
        diagnostics.append(_diag("coordinator.invalid", f"workspace.change_id {workspace.get('change_id')} does not match directory {change_id}"))
    if role == "coordinator":
        if primary_unit_id is not None and workspace.get("primary_unit_id") != primary_unit_id:
            diagnostics.append(_diag("coordinator.invalid", "coordinator change must reference the workspace primary_unit_id"))
        if workspace.get("unit_id") != workspace.get("primary_unit_id"):
            diagnostics.append(_diag("coordinator.invalid", "coordinator change must be located in the primary repository (unit_id == primary_unit_id)"))
        if workspace.get("skip_specs") is not True:
            diagnostics.append(_diag("coordinator.invalid", "coordinator change must set skip_specs: true; implementation changes use a separate change"))
        related = workspace.get("related_changes", [])
        coordinators = [item for item in related if item.get("role") == "coordinator"]
        self_entries = [item for item in coordinators if item.get("unit") == local_unit and item.get("change_id") == change_id]
        if len(self_entries) != 1:
            diagnostics.append(_diag("coordinator.invalid", "coordinator related_changes must include exactly one self coordinator entry"))
        if len(coordinators) > 1:
            diagnostics.append(_diag("coordinator.invalid", "coordinator related_changes must contain exactly one coordinator entry"))
        seen_impl_units: dict[str, str] = {}
        for item in related:
            if item.get("role") == "coordinator":
                continue
            unit = item.get("unit")
            if unit in seen_impl_units:
                diagnostics.append(_diag("coordinator.invalid", f"duplicate implementation change for unit {unit}: {seen_impl_units[unit]} and {item.get('change_id')}"))
            seen_impl_units[unit] = item.get("change_id")
            specs = item.get("specs") or []
            if not specs:
                diagnostics.append(_diag("spec.missing", f"related change {item.get('change_id')} for {unit} has no local spec reference"))
        integration = workspace.get("integration")
        if isinstance(integration, dict):
            for member in integration.get("members", []) or []:
                evidence = member.get("evidence") if isinstance(member, dict) else None
                if evidence is not None:
                    try:
                        normalize_posix(str(evidence))
                    except PathSafetyError:
                        diagnostics.append(_diag("coordinator.invalid", f"integration evidence path must be a relative path: {evidence}"))
    else:
        related = workspace.get("related_changes", [])
        coordinator_refs = [item for item in related if item.get("role") == "coordinator"]
        if not coordinator_refs:
            diagnostics.append(_diag("coordinator.invalid", "implementation change related_changes must reference the coordinator change"))
        # Local spec presence at unit at least one local spec (I15)
        specs_dir = change_dir / "specs"
        spec_files = list(specs_dir.rglob("*.md")) if specs_dir.is_dir() else []
        if not spec_files:
            diagnostics.append(_diag("spec.missing", "implementation change requires at least one local spec under specs/**/*.md"))
    # Validate local spec path references and cross-unit sanity.
    for item in workspace.get("related_changes", []):
        for spec in item.get("specs", []) or []:
            spec_path = spec.get("path")
            spec_unit = spec.get("unit")
            if not spec_path:
                continue
            try:
                normalized = normalize_posix(spec_path)
            except PathSafetyError:
                diagnostics.append(_diag("spec.reference", f"invalid spec path: {spec_path}"))
                continue
            if spec_unit in (local_unit, identity.get("unit_id") if identity else None):
                if not (root / normalized).is_file():
                    diagnostics.append(_diag("spec.reference", f"referenced spec does not exist: {normalized}"))
    return {
        "ok": not diagnostics,
        "change_id": change_id,
        "workspace": workspace,
        "diagnostics": diagnostics,
    }


def validate_workspace_coordination(workspace_id: str, member_paths: dict[str, Path]) -> dict[str, Any]:
    """Validate coordinator uniqueness/completeness across a workspace's member repos."""
    diagnostics: list[dict[str, Any]] = []
    primaries: list[str] = []
    for unit_id, path in sorted(member_paths.items()):
        identity = _local_identity(Path(path))
        if identity is not None:
            membership = membership_for(identity, workspace_id)
            if membership and membership.get("primary") and identity.get("unit_id") == unit_id:
                primaries.append(unit_id)
    if not primaries:
        diagnostics.append(_diag("workspace.primary-missing", f"workspace {workspace_id} has no primary repository"))
        return {"ok": False, "diagnostics": diagnostics, "coordinator": None}
    if len(primaries) > 1:
        diagnostics.append(_diag("workspace.primary-duplicate", f"workspace {workspace_id} has multiple primaries: {', '.join(primaries)}"))
        return {"ok": False, "diagnostics": diagnostics, "coordinator": None}
    primary_unit = primaries[0]
    primary_path = Path(member_paths[primary_unit])
    coordinators = find_coordinator_changes(primary_path, workspace_id)
    if not coordinators:
        diagnostics.append(_diag("coordinator.missing", f"workspace {workspace_id} has no active coordinator change in primary {primary_unit}", remedy="Create a coordinator change in the primary repository"))
        return {"ok": False, "diagnostics": diagnostics, "coordinator": None}
    if len(coordinators) > 1:
        diagnostics.append(_diag("coordinator.multiple", f"workspace {workspace_id} has multiple active coordinators: {', '.join(item['change_id'] for item in coordinators)}"))
    coordinator = coordinators[0]
    validation = validate_governance_change(primary_path, coordinator["change_id"], primary_unit_id=primary_unit)
    diagnostics.extend(validation["diagnostics"])
    workspace = validation.get("workspace") or {}
    related = workspace.get("related_changes", []) if isinstance(workspace, dict) else []
    coordinator_units = {item.get("unit") for item in related if item.get("role") != "coordinator"}
    for unit_id, path in sorted(member_paths.items()):
        path = Path(path)
        active = [change for change in _active_changes(path) if _is_implementation_change(change, unit_id)]
        if len(active) > 1:
            diagnostics.append(_diag("coordinator.invalid", f"unit {unit_id} has more than one active implementation change: {', '.join(item.name for item in active)}"))
        if unit_id != primary_unit and active and unit_id not in coordinator_units:
            diagnostics.append(_diag("coordinator.invalid", f"member {unit_id} has implementation change not referenced by coordinator"))
        for change in active:
            blocks = workspace_block(change)
            if blocks is None:
                continue
            refs = blocks.get("related_changes", [])
            if not any(item.get("role") == "coordinator" and item.get("change_id") == coordinator["change_id"] for item in refs):
                diagnostics.append(_diag("coordinator.invalid", f"{unit_id}/{change.name} does not reference coordinator {coordinator['change_id']}"))
            if blocks.get("role") != "coordinator":
                ws_specs = _change_spec_paths(change)
                if not ws_specs:
                    diagnostics.append(_diag("spec.missing", f"{unit_id}/{change.name} requires at least one local spec"))
    return {
        "ok": not diagnostics,
        "workspace_id": workspace_id,
        "primary_unit_id": primary_unit,
        "coordinator": {"change_id": coordinator["change_id"], "path": str(coordinator["path"])},
        "diagnostics": diagnostics,
    }


def _is_implementation_change(change_dir: Path, unit_id: str) -> bool:
    blocks = workspace_block(change_dir)
    if blocks is None:
        return True
    return blocks.get("role") != "coordinator"


def _change_spec_paths(change_dir: Path) -> list[Path]:
    specs_dir = change_dir / "specs"
    return list(specs_dir.rglob("*.md")) if specs_dir.is_dir() else []


def check_coordinator_archive(
    root: Path | str,
    change_id: str,
    *,
    member_paths: dict[str, Path] | None = None,
) -> dict[str, Any]:
    """Block coordinator archival until all related implementation changes are archived."""
    root = Path(root)
    change_dir = root / "openspec" / "changes" / change_id
    workspace = workspace_block(change_dir)
    diagnostics: list[dict[str, Any]] = []
    if not workspace or workspace.get("role") != "coordinator":
        return {"ok": True, "diagnostics": diagnostics}
    workspace_id = workspace.get("workspace_id")
    local_unit = workspace.get("unit_id")
    bindings = get_binding(workspace_id) if workspace_id else None
    paths: dict[str, Path] = dict(member_paths or {})
    if bindings:
        for unit in bindings.get("units", []):
            if Path(unit["path"]).is_dir() and unit["unit_id"] not in paths:
                paths[unit["unit_id"]] = Path(unit["path"])
    paths.setdefault(local_unit, root)
    for item in workspace.get("related_changes", []):
        if item.get("role") == "coordinator":
            continue
        unit = item.get("unit")
        related_id = item.get("change_id")
        if not related_id:
            continue
        member_root = paths.get(unit)
        if member_root is None:
            diagnostics.append(
                _diag(
                    "coordinator.incomplete",
                    f"cannot verify related change {related_id} in unit {unit}: workspace binding missing",
                    remedy="Bind the workspace in Desktop so coordinator archival can verify member repositories",
                )
            )
            continue
        if not Path(member_root).is_dir():
            diagnostics.append(_diag("workspace.path-missing", f"member path missing for unit {unit}: {member_root}"))
            continue
        active_dir = Path(member_root) / "openspec" / "changes" / related_id
        if active_dir.is_dir():
            diagnostics.append(
                _diag(
                    "coordinator.incomplete",
                    f"related implementation change {related_id} in {unit} is still active (not archived)",
                    remedy="Archive the implementation change first",
                )
            )
            continue
        archived = [path for path in _archived_changes(member_root) if path.name == related_id or path.name.endswith(f"-{related_id}")]
        if not archived:
            diagnostics.append(
                _diag(
                    "coordinator.incomplete",
                    f"related implementation change {related_id} in {unit} has not been archived",
                    remedy="Archive the implementation change before the coordinator",
                )
            )
    return {"ok": not diagnostics, "diagnostics": diagnostics}


__all__ = [
    "check_coordinator_archive",
    "find_coordinator_changes",
    "validate_governance_change",
    "validate_workspace_coordination",
    "workspace_block",
]
