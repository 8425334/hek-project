"""Workspace sessions (launched from primary only) and write-boundary guard."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from ...adapters.storage.jsonio import read_json
from ...kernel.git import GitError, git_toplevel
from ...kernel.paths import is_path_link
from .binding import (
    binding_digest,
    binding_path,
    get_binding,
    validate_binding,
)
from .brief import brief_status
from .identity import IDENTITY_REL, load_identity


def _diag(code: str, message: str, *, level: str = "blocked", remedy: str | None = None, unit_id: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {"code": code, "level": level, "area": "workspace", "message": message}
    if remedy:
        item["remedy"] = remedy
    if unit_id:
        item["unit_id"] = unit_id
    return item


def _blocked(code: str, message: str, *, mode: str, remedy: str | None = None, extra: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    diagnostics = [_diag(code, message, remedy=remedy), *(extra or [])]
    return {
        "allowed": False,
        "status": "blocked",
        "exit_code": 2,
        "code": code,
        "mode": mode,
        "message": message,
        "diagnostics": diagnostics,
    }


def _nearest_existing(path: Path) -> Path:
    current = path
    if current.is_file():
        current = current.parent
    while not current.is_dir():
        parent = current.parent
        if parent == current:
            break
        current = parent
    return current


def _repo_root_for(path: Path) -> Path | None:
    try:
        return git_toplevel(_nearest_existing(path))
    except GitError:
        return None


def _has_nested_repo(repo_root: Path, target: Path) -> Path | None:
    try:
        relative = target.resolve().relative_to(repo_root.resolve())
    except (OSError, ValueError):
        try:
            relative = Path(os.path.abspath(target)).relative_to(Path(os.path.abspath(repo_root)))
        except ValueError:
            return None
    current = repo_root
    for part in relative.parts:
        current = current / part
        if current.name in (".git",):
            continue
        git_marker = current / ".git"
        if git_marker.exists() and current != repo_root:
            return current
    return None


def _harness_issue(repo_root: Path) -> dict[str, Any] | None:
    version = repo_root / ".hek" / "VERSION"
    policy = repo_root / ".hek" / "project" / "agent-policy.yaml"
    if not version.exists() and not policy.exists():
        return _diag("unit.no-harness", f"target repository has no HEK harness: {repo_root}", remedy="Initialize the repository before writing")
    if not version.exists() or not policy.exists():
        return _diag("harness.mismatch", f"target repository harness is incomplete (need .hek/VERSION + agent-policy.yaml): {repo_root}")
    return None


def build_session(workspace_id: str, *, root: Path | str | None = None, binding: dict[str, Any] | None = None) -> dict[str, Any]:
    """Prepare a workspace Agent session; it may only be started from the primary repository."""
    binding = binding or get_binding(workspace_id)
    if binding is None:
        return _blocked("workspace.binding-stale", f"workspace binding not found: {workspace_id}", mode="workspace", remedy="Bind the workspace in Desktop")
    validation = validate_binding(binding)
    if not validation["ok"]:
        blocked_items = [item for item in validation["diagnostics"] if item["level"] == "blocked"]
        return _blocked(blocked_items[0]["code"], blocked_items[0]["message"], mode="workspace", extra=blocked_items[1:])
    primary_unit = binding["primary_unit_id"]
    primary_entry = next((unit for unit in binding["units"] if unit["unit_id"] == primary_unit), None)
    if primary_entry is None or not Path(primary_entry["path"]).is_dir():
        return _blocked("workspace.primary-missing", f"primary repository path missing for workspace {workspace_id}", mode="workspace")
    primary_path = Path(primary_entry["path"]).resolve()
    if root is not None:
        resolved_root = Path(root).resolve()
        unit_entry = next((unit for unit in binding["units"] if Path(unit["path"]).resolve() == resolved_root), None)
        if unit_entry is None:
            return _blocked("boundary.outside-workspace", f"{root} is not a member of workspace {workspace_id}", mode="workspace")
        if unit_entry["unit_id"] != primary_unit:
            return _blocked(
                "workspace.primary-mismatch",
                f"workspace session must be launched from the primary repository {primary_unit}, not {unit_entry['unit_id']}",
                mode="workspace",
                remedy="Open the workspace board and launch the Agent from the primary repository",
            )
    writable = [unit["unit_id"] for unit in binding["units"] if Path(unit["path"]).is_dir() and unit.get("availability", "local") != "remote"]
    env = {
        "HEK_WORKSPACE_ID": workspace_id,
        "HEK_WORKSPACE_BINDING": str(binding_path(workspace_id)),
        "HEK_SESSION_SCOPE": "workspace",
        "HEK_SESSION_ROOT": str(primary_path),
        "HEK_PRIMARY_UNIT": primary_unit,
    }
    prompt = (
        f"Workspace session {workspace_id}\n"
        f"Primary repository: {primary_path} ({primary_unit})\n"
        f"Writable members: {', '.join(writable)}\n"
        "Read `hek workspace brief --json` first; each target repository keeps its own gates, approvals and evidence. "
        "Writes outside bound member repositories or into nested repositories are blocked."
    )
    return {
        "allowed": True,
        "status": "ok",
        "exit_code": 0,
        "mode": "workspace",
        "workspace_id": workspace_id,
        "primary_unit_id": primary_unit,
        "primary_path": str(primary_path),
        "writable_units": writable,
        "env": env,
        "prompt": prompt,
        "binding_digest": binding_digest(binding),
        "diagnostics": [],
    }


def _load_binding_from_env(env: dict[str, str], workspace_id: str | None) -> tuple[dict[str, Any] | None, Path | None]:
    path_value = env.get("HEK_WORKSPACE_BINDING")
    if path_value:
        path = Path(path_value)
        if path.is_file():
            try:
                return read_json(path), path
            except (OSError, ValueError):
                return None, path
        return None, path
    if workspace_id:
        binding = get_binding(workspace_id)
        try:
            return binding, binding_path(workspace_id)
        except ValueError:
            return binding, None
    return None, None


def guard_path(
    target: Path | str,
    *,
    session_root: Path | str | None = None,
    env: dict[str, str] | None = None,
    binding_path_override: Path | str | None = None,
) -> dict[str, Any]:
    """Mechanical write-boundary guard for unit and workspace sessions.

    Unit sessions allow writes only inside the session root repository.
    Workspace sessions allow writes inside bound member repositories and block
    targets outside the workspace, unbound repositories and nested repositories.
    """
    environment = dict(os.environ if env is None else env)
    mode = environment.get("HEK_SESSION_SCOPE", "unit")
    if mode not in ("unit", "workspace"):
        mode = "unit"
    target_path = Path(os.path.abspath(Path(target)))
    if is_path_link(target_path):
        # Guard checks the link location, not its destination; link itself is within/outside based on location.
        pass
    repo_root = _repo_root_for(target_path)
    if repo_root is None:
        return _blocked("boundary.outside-workspace", f"target is not inside a Git repository: {target_path}", mode=mode)
    nested = _has_nested_repo(repo_root, target_path)
    if nested is not None:
        return _blocked("unit.nested", f"target is inside nested repository: {nested}", mode=mode, remedy="Target the outer repository instead")
    if mode == "workspace":
        workspace_id = environment.get("HEK_WORKSPACE_ID")
        if binding_path_override is not None and "HEK_WORKSPACE_BINDING" not in environment:
            environment["HEK_WORKSPACE_BINDING"] = str(binding_path_override)
        binding, loaded_path = _load_binding_from_env(environment, workspace_id)
        if binding is None or (loaded_path is not None and not loaded_path.is_file()):
            return _blocked("workspace.binding-stale", "workspace binding is missing or unreadable", mode=mode, remedy="Relink the workspace in Desktop")
        if workspace_id and binding.get("workspace_id") != workspace_id:
            return _blocked("workspace.membership-invalid", f"binding workspace {binding.get('workspace_id')} does not match session workspace {workspace_id}", mode=mode)
        validation = validate_binding(binding)
        if not validation["ok"]:
            blocked_items = [item for item in validation["diagnostics"] if item["level"] == "blocked"]
            first = blocked_items[0]
            return _blocked(first["code"], first["message"], mode=mode, extra=blocked_items[1:], remedy=first.get("remedy"))
        by_path: dict[str, dict[str, Any]] = {}
        for unit in binding["units"]:
            if unit.get("availability", "local") == "remote":
                continue
            try:
                by_path[str(Path(unit["path"]).resolve())] = unit
            except OSError:
                continue
        primary_unit = binding["primary_unit_id"]
        primary_entry = next((unit for unit in binding["units"] if unit["unit_id"] == primary_unit), None)
        if primary_entry is None:
            return _blocked("workspace.primary-missing", "binding has no primary unit", mode=mode)
        session_root_value = environment.get("HEK_SESSION_ROOT") or session_root
        if session_root_value is not None:
            try:
                if Path(session_root_value).resolve() != Path(primary_entry["path"]).resolve():
                    return _blocked("workspace.primary-mismatch", "workspace session root must be the primary repository", mode=mode)
            except OSError:
                return _blocked("workspace.primary-mismatch", "workspace session root cannot be resolved", mode=mode)
        # Stale brief detection (identity or binding changed since brief generation).
        primary_root = Path(primary_entry["path"])
        if primary_root.is_dir():
            stale = brief_status(primary_root, binding["workspace_id"], binding=binding)
            if stale.get("stale") and not stale.get("missing"):
                return _blocked(
                    "workspace.binding-stale",
                    "workspace brief is stale (binding or identity changed); relink/regenerate before writing",
                    mode=mode,
                    remedy="Open Desktop and regenerate the workspace brief",
                )
        repo_key = str(repo_root.resolve())
        unit = by_path.get(repo_key)
        if unit is None:
            # Nested inside a bound member repo?
            for bound_path, bound_unit in by_path.items():
                try:
                    Path(repo_key).relative_to(Path(bound_path))
                    return _blocked("unit.nested", f"target repository {repo_key} is nested inside bound member {bound_unit['unit_id']}", mode=mode)
                except ValueError:
                    continue
            return _blocked(
                "boundary.outside-workspace",
                f"target repository {repo_key} is not a bound member of workspace {binding['workspace_id']}",
                mode=mode,
                remedy="Only write inside bound member repositories of the active workspace",
            )
        harness = _harness_issue(repo_root)
        if harness is not None:
            return _blocked(harness["code"], harness["message"], mode=mode, remedy=harness.get("remedy"))
        return {
            "allowed": True,
            "status": "ok",
            "exit_code": 0,
            "code": None,
            "mode": "workspace",
            "workspace_id": binding["workspace_id"],
            "unit_id": unit["unit_id"],
            "repo_root": str(repo_root),
            "target": str(target_path),
            "message": f"allowed: {unit['unit_id']} (workspace {binding['workspace_id']})",
            "diagnostics": [],
        }
    # Unit session.
    root_value = session_root or environment.get("HEK_SESSION_ROOT") or repo_root
    try:
        root_resolved = Path(root_value).resolve()
    except OSError:
        return _blocked("boundary.cross-repo", f"session root cannot be resolved: {root_value}", mode="unit")
    if repo_root.resolve() != root_resolved:
        try:
            repo_root.resolve().relative_to(root_resolved)
            return _blocked(
                "unit.nested",
                f"target repository {repo_root} is nested inside session root {root_resolved}",
                mode="unit",
                remedy="Target the outer repository instead",
            )
        except ValueError:
            pass
        return _blocked(
            "boundary.cross-repo",
            f"target repository {repo_root} differs from unit session root {root_resolved}",
            mode="unit",
            remedy="Start a workspace session from the primary repository for cross-repository writes",
        )
    harness = _harness_issue(repo_root)
    if harness is not None:
        return _blocked(harness["code"], harness["message"], mode="unit", remedy=harness.get("remedy"))
    unit_id = None
    if (repo_root / IDENTITY_REL).is_file():
        try:
            unit_id = load_identity(repo_root).get("unit_id")
        except Exception:  # noqa: BLE001 - guard stays fail-closed only on boundaries
            unit_id = None
    return {
        "allowed": True,
        "status": "ok",
        "exit_code": 0,
        "code": None,
        "mode": "unit",
        "unit_id": unit_id,
        "repo_root": str(repo_root),
        "target": str(target_path),
        "message": f"allowed: unit session ({unit_id or repo_root.name})",
        "diagnostics": [],
    }


__all__ = ["build_session", "guard_path"]
