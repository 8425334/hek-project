"""Workspace project discovery for multi-repo requirement lifecycle management."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from ..federation.binding import get_binding, make_binding, save_binding
from ..federation.identity import load_identity, membership_for


def _safe_identity(root: Path) -> dict[str, Any] | None:
    if not (root / ".hek" / "project" / "identity.yaml").is_file():
        return None
    try:
        identity = load_identity(root)
    except Exception:  # noqa: BLE001 - discovery is best-effort
        return None
    return identity if isinstance(identity, dict) else None


def discover_workspace_projects(
    project_root: Path | str, workspace_id: str
) -> dict[str, Path]:
    """Map ``unit_id -> repo path`` for local members of a workspace.

    Uses the registered workspace binding plus sibling-directory discovery
    around the given repository, filtered by HEK identity membership so
    unrelated repositories are never included.
    """
    root = Path(project_root).resolve()
    candidates: set[Path] = {root}
    try:
        binding = get_binding(workspace_id) if workspace_id else None
    except Exception:  # noqa: BLE001
        binding = None
    if isinstance(binding, dict):
        for unit in binding.get("units", []) or []:
            if not isinstance(unit, dict) or not unit.get("path"):
                continue
            try:
                candidate = Path(str(unit["path"])).resolve()
            except OSError:
                continue
            if candidate.is_dir():
                candidates.add(candidate)
    parent = root.parent
    try:
        if parent.is_dir():
            for child in parent.iterdir():
                if child.is_dir():
                    candidates.add(child.resolve())
    except OSError:
        pass
    projects: dict[str, Path] = {}
    for candidate in sorted(candidates, key=lambda item: str(item)):
        identity = _safe_identity(candidate)
        if identity is None:
            continue
        if membership_for(identity, workspace_id) is None:
            continue
        unit_id = str(identity.get("unit_id") or "").strip()
        if not unit_id:
            continue
        projects.setdefault(unit_id, candidate)
    root_identity = _safe_identity(root)
    if root_identity is not None and membership_for(root_identity, workspace_id) is not None:
        unit_id = str(root_identity.get("unit_id") or "").strip()
        if unit_id:
            projects[unit_id] = root
    return projects


def resolve_workspace_context(
    project_root: Path | str, workspace_id: str | None = None
) -> dict[str, Any]:
    """Resolve the workspace, its local projects and the primary repository."""
    root = Path(project_root).resolve()
    identity = _safe_identity(root)
    if identity is None:
        return {
            "ok": False,
            "error_code": "workspace.identity-missing",
            "error": f"project identity is missing: {root}",
            "workspace_id": "",
            "root_unit_id": "",
            "primary_unit_id": "",
            "primary_path": None,
            "projects": {},
            "project_identities": {},
        }
    root_unit = str(identity.get("unit_id") or "").strip()
    memberships_list = [
        item
        for item in identity.get("workspaces", []) or []
        if isinstance(item, dict) and item.get("workspace_id")
    ]
    candidate_ids: list[str] = []
    if workspace_id:
        candidate_ids = [workspace_id]
    else:
        # Prefer a workspace in which this project is the primary repository,
        # then any workspace that resolves a unique primary.
        candidate_ids = [
            str(item["workspace_id"])
            for item in memberships_list
            if item.get("primary")
        ] + [
            str(item["workspace_id"])
            for item in memberships_list
            if not item.get("primary")
        ]
    last_error = "workspace.membership-invalid"
    for candidate in candidate_ids:
        if membership_for(identity, candidate) is None:
            last_error = "workspace.membership-invalid"
            continue
        projects = discover_workspace_projects(root, candidate)
        identities: dict[str, dict[str, Any]] = {}
        primaries: list[str] = []
        for unit_id, path in projects.items():
            member_identity = _safe_identity(path)
            if member_identity is None:
                continue
            identities[unit_id] = member_identity
            membership = membership_for(member_identity, candidate)
            if (
                membership
                and membership.get("primary")
                and member_identity.get("unit_id") == unit_id
            ):
                primaries.append(unit_id)
        if len(primaries) == 1:
            primary_unit = primaries[0]
            return {
                "ok": True,
                "error_code": None,
                "error": None,
                "workspace_id": candidate,
                "root_unit_id": root_unit,
                "primary_unit_id": primary_unit,
                "primary_path": projects[primary_unit],
                "projects": projects,
                "project_identities": identities,
            }
        if not primaries:
            last_error = "workspace.primary-missing"
        elif len(primaries) > 1:
            last_error = "workspace.primary-duplicate"
    return {
        "ok": False,
        "error_code": last_error,
        "error": (
            f"workspace primary repository could not be resolved for {root}"
            if last_error == "workspace.primary-missing"
            else "workspace membership or primary repository is invalid"
        ),
        "workspace_id": workspace_id or "",
        "root_unit_id": root_unit,
        "primary_unit_id": "",
        "primary_path": None,
        "projects": {},
        "project_identities": {},
    }


def sync_workspace_binding(
    workspace_id: str,
    primary_unit_id: str,
    projects: dict[str, Path],
    *,
    name: str | None = None,
) -> dict[str, Any]:
    """Persist/refresh the Core workspace binding for the discovered projects."""
    if not workspace_id or not primary_unit_id or primary_unit_id not in projects:
        return {"ok": False, "error": "workspace binding inputs are incomplete"}
    try:
        existing = get_binding(workspace_id)
    except Exception:  # noqa: BLE001
        existing = None
    existing_units: dict[str, dict[str, Any]] = {}
    if isinstance(existing, dict):
        for unit in existing.get("units", []) or []:
            if isinstance(unit, dict) and unit.get("unit_id"):
                existing_units[str(unit["unit_id"])] = dict(unit)
    units: list[dict[str, Any]] = []
    for unit_id, path in sorted(projects.items()):
        resolved = str(Path(path).resolve())
        previous = existing_units.get(unit_id)
        entry: dict[str, Any] = {"unit_id": unit_id, "path": resolved}
        if isinstance(previous, dict):
            if (
                previous.get("path")
                and os.path.normcase(str(Path(str(previous["path"])).resolve()))
                == os.path.normcase(resolved)
            ):
                for key in ("repo_url", "availability"):
                    if previous.get(key):
                        entry[key] = previous[key]
            else:
                for key in ("repo_url", "availability"):
                    if previous.get(key):
                        entry[key] = previous[key]
        units.append(entry)
    binding_name = (
        name
        or (str(existing.get("name")) if isinstance(existing, dict) and existing.get("name") else "")
        or workspace_id
    )
    try:
        binding = make_binding(workspace_id, binding_name, primary_unit_id, units)
        path = save_binding(binding)
    except Exception as exc:  # noqa: BLE001 - best effort, surface warning
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "path": str(path), "binding": binding}


__all__ = [
    "discover_workspace_projects",
    "resolve_workspace_context",
    "sync_workspace_binding",
]
