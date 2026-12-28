"""Local workspace bindings (per-user, multi-workspace) and validation."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from ...adapters.storage.jsonio import read_json, write_json
from ...contracts import validate
from ...contracts.legacy import LegacyReadError
from ...kernel.git import GitError, is_git_repo
from ..federation.identity import (
    IDENTITY_REL,
    is_primary_for,
    load_identity,
    membership_for,
    memberships,
    project_workspace,
)

WORKSPACE_ID_RE = r"^[a-z0-9][a-z0-9-]{1,63}$"


def _diag(code: str, message: str, *, level: str = "blocked", unit_id: str | None = None, remedy: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {"code": code, "level": level, "area": "workspace", "message": message}
    if unit_id:
        item["unit_id"] = unit_id
    if remedy:
        item["remedy"] = remedy
    return item


def bindings_dir() -> Path:
    override = os.environ.get("HEK_WORKSPACE_BINDINGS")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".hek-desktop" / "workspaces"


def binding_path(workspace_id: str) -> Path:
    if not workspace_id or any(char in workspace_id for char in "/\\") or ".." in workspace_id:
        raise ValueError(f"invalid workspace_id: {workspace_id!r}")
    return bindings_dir() / f"{workspace_id}.json"


def make_binding(
    workspace_id: str,
    name: str | None,
    primary_unit_id: str,
    units: list[dict[str, Any]],
) -> dict[str, Any]:
    binding = {
        "schema_version": 1,
        "workspace_id": workspace_id,
        "name": name or workspace_id,
        "primary_unit_id": primary_unit_id,
        "units": [
            {
                "unit_id": item["unit_id"],
                "path": str(item["path"]),
                **({"repo_url": item["repo_url"]} if item.get("repo_url") else {}),
                **({"availability": item["availability"]} if item.get("availability") else {}),
            }
            for item in units
        ],
    }
    errors = validate("workspace-binding.v1", binding)
    if errors:
        raise ValueError("workspace-binding.v1 validation failed: " + "; ".join(errors))
    return binding


def save_binding(binding: dict[str, Any]) -> Path:
    errors = validate("workspace-binding.v1", binding)
    if errors:
        raise ValueError("workspace-binding.v1 validation failed: " + "; ".join(errors))
    path = binding_path(binding["workspace_id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json(path, binding)
    return path


def get_binding(workspace_id: str) -> dict[str, Any] | None:
    try:
        path = binding_path(workspace_id)
    except ValueError:
        return None
    if not path.is_file():
        return None
    try:
        return read_json(path)
    except (OSError, ValueError):
        return None


def list_bindings() -> list[dict[str, Any]]:
    directory = bindings_dir()
    if not directory.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.json")):
        try:
            binding = read_json(path)
        except (OSError, ValueError):
            continue
        if isinstance(binding, dict):
            items.append(binding)
    return items


def bindings_for_root(root: Path | str) -> list[dict[str, Any]]:
    resolved = Path(root).resolve()
    matches: list[dict[str, Any]] = []
    for binding in list_bindings():
        for unit in binding.get("units", []):
            try:
                if Path(unit.get("path", "")).resolve() == resolved:
                    matches.append(binding)
                    break
            except OSError:
                continue
    return matches


def remove_binding(workspace_id: str) -> bool:
    path = binding_path(workspace_id)
    if path.is_file():
        path.unlink()
        return True
    return False


def update_binding_name(workspace_id: str, name: str) -> dict[str, Any]:
    """Update only the display name of an existing workspace binding.

    Returns ``{"ok", "updated", "path", "error"}``. The workspace id, primary
    unit and unit list are preserved; the binding is validated against
    ``workspace-binding.v1`` before saving. Missing bindings are not created.
    """
    try:
        path = binding_path(workspace_id)
    except ValueError as exc:
        return {"ok": False, "updated": False, "path": None, "error": str(exc)}
    if not path.is_file():
        return {"ok": False, "updated": False, "path": None, "error": "binding not found"}
    cleaned = str(name or "").strip()
    if not cleaned:
        return {"ok": False, "updated": False, "path": None, "error": "binding name is required"}
    try:
        binding = read_json(path)
    except (OSError, ValueError) as exc:
        return {"ok": False, "updated": False, "path": None, "error": str(exc)}
    if not isinstance(binding, dict):
        return {"ok": False, "updated": False, "path": None, "error": "binding is invalid"}
    updated = dict(binding)
    updated["name"] = cleaned
    errors = validate("workspace-binding.v1", updated)
    if errors:
        return {"ok": False, "updated": False, "path": None, "error": "; ".join(errors)}
    try:
        saved = save_binding(updated)
    except Exception as exc:  # noqa: BLE001 - surface storage/validation errors
        return {"ok": False, "updated": False, "path": None, "error": str(exc)}
    return {"ok": True, "updated": True, "path": str(saved), "error": None}


def binding_digest(binding: dict[str, Any]) -> str:
    payload = json.dumps(binding, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def validate_binding(binding: dict[str, Any], *, check_paths: bool = True, check_identities: bool = True) -> dict[str, Any]:
    diagnostics: list[dict[str, Any]] = []
    errors = validate("workspace-binding.v1", binding)
    if errors:
        diagnostics.extend(_diag("workspace.membership-invalid", message) for message in errors)
        return {"ok": False, "diagnostics": diagnostics, "units": [], "identities": []}
    workspace_id = binding["workspace_id"]
    primary_unit_id = binding.get("primary_unit_id")
    seen: set[str] = set()
    identities: list[dict[str, Any]] = []
    resolved_units: list[dict[str, Any]] = []
    for unit in binding["units"]:
        unit_id = unit["unit_id"]
        if unit_id in seen:
            diagnostics.append(_diag("workspace.membership-invalid", f"duplicate unit in binding: {unit_id}", unit_id=unit_id))
        seen.add(unit_id)
        path = Path(unit["path"])
        availability = unit.get("availability", "local")
        entry = dict(unit)
        entry["exists"] = path.is_dir()
        entry["resolved_path"] = str(path.resolve()) if path.exists() else str(path)
        if check_paths and availability != "remote":
            if not path.is_dir():
                diagnostics.append(_diag("workspace.path-missing", f"bound member path missing: {unit['path']}", unit_id=unit_id, remedy="Relink the workspace member path"))
            else:
                try:
                    if not is_git_repo(path):
                        diagnostics.append(_diag("workspace.membership-invalid", f"member {unit_id} is not a Git repository", unit_id=unit_id))
                except GitError:
                    diagnostics.append(_diag("workspace.membership-invalid", f"member {unit_id} Git check failed", unit_id=unit_id))
        if check_identities and availability != "remote" and path.is_dir() and (path / IDENTITY_REL).is_file():
            try:
                identity = load_identity(path)
            except (LegacyReadError, FileNotFoundError, ValueError) as exc:
                diagnostics.append(_diag(getattr(exc, "code", "identity.schema"), f"{unit_id}: {exc}", unit_id=unit_id))
                resolved_units.append(entry)
                continue
            identities.append(identity)
            membership = membership_for(identity, workspace_id)
            if membership is None:
                diagnostics.append(_diag("workspace.membership-invalid", f"member {unit_id} identity has no membership for {workspace_id}", unit_id=unit_id))
            else:
                expected_primary = unit_id == primary_unit_id
                if bool(membership.get("primary")) != expected_primary:
                    diagnostics.append(
                        _diag(
                            "workspace.primary-mismatch",
                            f"binding primary_unit_id={primary_unit_id} disagrees with identity.yaml membership for {unit_id}",
                            unit_id=unit_id,
                            remedy="Relink or update identity.yaml via plan/apply",
                        )
                    )
        resolved_units.append(entry)
    if primary_unit_id not in seen:
        diagnostics.append(_diag("workspace.primary-missing", f"primary_unit_id {primary_unit_id} is not a binding member"))
    if identities:
        projection = project_workspace(identities, workspace_id=workspace_id)
        for item in projection["diagnostics"]:
            if item["code"] in ("workspace.primary-missing", "workspace.primary-duplicate", "contract.orphan", "contract.duplicate-provider", "contract.cycle", "identity.duplicate"):
                diagnostics.append(item)
    # Deduplicate diagnostics.
    unique: list[dict[str, Any]] = []
    seen_codes: set[tuple[str, str]] = set()
    for item in diagnostics:
        key = (item["code"], item["message"])
        if key not in seen_codes:
            unique.append(item)
            seen_codes.add(key)
    return {"ok": not any(item["level"] == "blocked" for item in unique), "diagnostics": unique, "units": resolved_units, "identities": identities}


__all__ = [
    "binding_digest",
    "binding_path",
    "bindings_dir",
    "bindings_for_root",
    "get_binding",
    "list_bindings",
    "make_binding",
    "remove_binding",
    "save_binding",
    "update_binding_name",
    "validate_binding",
]
