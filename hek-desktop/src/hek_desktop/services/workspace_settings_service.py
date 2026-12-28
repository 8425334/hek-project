"""Read/write orchestration for workspace-level settings (Qt-free).

Aggregates the workspace record, its member repositories (resolved read-only
from ``.hek/project/identity.yaml``), the Core workspace binding sync status
and workspace-level preferences (Agent language, gates handled via GatesService).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..i18n import tr
from .agent_language import resolve_effective_agent_language
from .project_service import Project, scan_projects
from .workspace_binding_service import WorkspaceBindingService
from .workspace_service import (
    Workspace,
    WorkspaceNotFound,
    WorkspaceService,
    WorkspaceValidationError,
    validate_workspace_path,
)


@dataclass(frozen=True)
class MemberInfo:
    """One repository that is a member of a workspace."""

    project: Project
    unit_id: str = ""
    is_primary: bool = False

    @property
    def name(self) -> str:
        return self.project.name

    @property
    def path(self) -> str:
        return self.project.path

    @property
    def relative_path(self) -> str:
        return self.project.relative_path

    @property
    def hek_version(self) -> str | None:
        return self.project.hek_version

    @property
    def is_initialized(self) -> bool:
        return bool(self.project.hek_version)


@dataclass(frozen=True)
class WorkspaceSettingsSnapshot:
    workspace: Workspace
    members: tuple[MemberInfo, ...]
    binding: dict[str, Any]
    effective_agent_language: str


def _default_identity_reader(workspace_id: str) -> Callable[[Project], tuple[str, bool]]:
    """Return a reader resolving (unit_id, is_primary) for one workspace."""

    identity_mod: Any | None = None
    try:
        from hek_core.engine.federation import identity as identity_mod  # type: ignore[import-not-found]
    except Exception:  # noqa: BLE001 - HEK Core is optional for the GUI
        identity_mod = None

    def reader(project: Project) -> tuple[str, bool]:
        root = Path(project.path)
        if identity_mod is not None:
            try:
                if not (root / identity_mod.IDENTITY_REL).is_file():
                    return "", False
                identity = identity_mod.load_identity(root)
                unit_id = str(identity.get("unit_id") or "").strip()
                membership = identity_mod.membership_for(identity, workspace_id)
                is_primary = bool(membership and membership.get("primary"))
                return unit_id, is_primary
            except Exception:  # noqa: BLE001 - unreadable identity is treated as absent
                return "", False
        return "", False

    return reader


class WorkspaceSettingsService:
    """Qt-free facade used by the workspace settings controller."""

    def __init__(
        self,
        workspace_service: WorkspaceService | None = None,
        binding_service: WorkspaceBindingService | None = None,
        identity_reader: Callable[[str], Callable[[Project], tuple[str, bool]]] | None = None,
    ) -> None:
        self._service = workspace_service or WorkspaceService()
        self._binding = binding_service or WorkspaceBindingService()
        self._identity_reader = identity_reader or _default_identity_reader

    # ── reads ─────────────────────────────────────────────────────────────
    def load(self, workspace_id: str) -> WorkspaceSettingsSnapshot:
        workspace = self._service.get_workspace(workspace_id)
        projects = scan_projects(workspace.path)
        binding = self.sync_binding(workspace.workspace_id)
        reader = self._identity_reader(workspace.workspace_id)
        binding_primary = str(binding.get("primary_path") or "")
        members: list[MemberInfo] = []
        for project in projects:
            unit_id, is_primary = reader(project)
            if not is_primary and binding_primary and _norm(project.path) == _norm(binding_primary):
                is_primary = True
            members.append(
                MemberInfo(project=project, unit_id=unit_id, is_primary=is_primary)
            )
        return WorkspaceSettingsSnapshot(
            workspace=workspace,
            members=tuple(members),
            binding=binding,
            effective_agent_language=resolve_effective_agent_language(
                workspace.agent_language
            ),
        )

    def preview_path(self, path: str) -> list[Project]:
        """Validate a candidate workspace path and return discovered projects."""
        resolved = validate_workspace_path(path)
        projects = scan_projects(resolved)
        if not projects:
            raise WorkspaceValidationError(
                tr("workspace_settings.error_no_projects", path=resolved)
            )
        return projects

    # ── writes ────────────────────────────────────────────────────────────
    def update_basic(
        self,
        workspace_id: str,
        *,
        name: str | None = None,
        owner: str | None = None,
    ) -> tuple[Workspace, dict[str, Any] | None]:
        current = self._service.get_workspace(workspace_id)
        renaming = name is not None and str(name).strip() != current.name
        workspace = self._service.update_workspace(
            workspace_id, name=name, owner=owner
        )
        if not renaming:
            return workspace, None
        binding = self._after_rename(workspace)
        return workspace, binding

    def update_name(self, workspace_id: str, name: str) -> tuple[Workspace, dict[str, Any]]:
        workspace = self._service.update_workspace(workspace_id, name=name)
        return workspace, self._after_rename(workspace)

    def _after_rename(self, workspace: Workspace) -> dict[str, Any]:
        name_result = self._binding.update_binding_name(
            workspace.workspace_id, workspace.name
        )
        binding = dict(
            self._sync_safely(
                workspace.workspace_id, workspace.path, name=workspace.name
            )
        )
        binding["name_update"] = name_result
        if binding.get("status") != "ok" and not name_result.get("updated"):
            error = name_result.get("error")
            if error and not binding.get("error"):
                binding["name_error"] = str(error)
        return binding

    def relocate_path(self, workspace_id: str, path: str) -> tuple[Workspace, dict[str, Any]]:
        # Validate and preview first so an invalid path never touches the store.
        resolved = validate_workspace_path(path)
        self.preview_path(resolved)
        workspace = self._service.update_workspace(workspace_id, path=resolved)
        binding = self._sync_safely(
            workspace.workspace_id, workspace.path, name=workspace.name
        )
        return workspace, binding

    def save_agent_language(self, workspace_id: str, agent_language: str) -> Workspace:
        return self._service.update_workspace(
            workspace_id, agent_language=agent_language
        )

    def save_owner(self, workspace_id: str, owner: str) -> Workspace:
        return self._service.update_workspace(workspace_id, owner=owner)

    def sync_binding(self, workspace_id: str) -> dict[str, Any]:
        try:
            workspace = self._service.get_workspace(workspace_id)
        except WorkspaceNotFound as exc:
            return {"status": "error", "error": str(exc)}
        return self._sync_safely(workspace.workspace_id, workspace.path, name=workspace.name)

    # ── internals ─────────────────────────────────────────────────────────
    def _sync_safely(
        self, workspace_id: str, path: str, *, name: str | None = None
    ) -> dict[str, Any]:
        try:
            result = self._binding.sync_workspace(workspace_id, path, name=name)
        except Exception as exc:  # noqa: BLE001 - surface as status, never raise
            return {"status": "error", "error": str(exc)}
        if not isinstance(result, dict):
            return {"status": "error", "error": "invalid response"}
        return dict(result)


def _norm(path: str | Path) -> str:
    import os

    return os.path.normcase(os.path.normpath(str(path)))


__all__ = [
    "MemberInfo",
    "WorkspaceSettingsService",
    "WorkspaceSettingsSnapshot",
]
