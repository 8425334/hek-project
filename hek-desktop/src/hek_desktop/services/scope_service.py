"""Unified workspace scope loader for Desktop pages.

A Desktop workspace is always a scope: a single-repo workspace is an N=1
scope. Pages, controllers and dialogs consume :class:`WorkspaceScope` instead
of branching on project count, so single-repo and multi-repo workspaces share
the same navigation and operation model.

Loading a scope is also the single place where the workspace binding is
synchronized with HEK Core, so pages never write bindings themselves.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .project_service import Project, scan_projects
from .workspace_binding_service import WorkspaceBindingService
from .workspace_service import Workspace, WorkspaceService


def _norm(path: str | Path) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


@dataclass(frozen=True)
class WorkspaceScope:
    """Resolved view of one workspace and its projects."""

    workspace: Workspace
    projects: tuple[Project, ...]
    primary: Project | None
    core_workspace_id: str | None = None
    binding: dict[str, Any] | None = None

    @property
    def workspace_id(self) -> str:
        return self.workspace.workspace_id

    @property
    def is_single(self) -> bool:
        return len(self.projects) == 1

    @property
    def project_paths(self) -> list[str]:
        return [project.path for project in self.projects]

    @property
    def member_projects(self) -> list[Project]:
        if self.primary is None:
            return list(self.projects)
        primary_norm = _norm(self.primary.path)
        return [project for project in self.projects if _norm(project.path) != primary_norm]

    @property
    def lifecycle_root(self) -> str | None:
        """Primary project path usable for requirement lifecycle operations."""
        if self.primary is not None and self.primary.hek_version:
            return self.primary.path
        return None

    @property
    def initialized_primary(self) -> bool:
        return self.lifecycle_root is not None

    def project_for_path(self, path: str | None) -> Project | None:
        if not path:
            return None
        target = _norm(path)
        for project in self.projects:
            if _norm(project.path) == target:
                return project
        return None


class WorkspaceScopeService:
    def __init__(
        self,
        workspace_service: WorkspaceService,
        binding_service: WorkspaceBindingService | None = None,
    ) -> None:
        self._service = workspace_service
        self._binding = binding_service or WorkspaceBindingService()

    def load(self, workspace_id: str) -> WorkspaceScope:
        workspace = self._service.get_workspace(workspace_id)
        projects = tuple(scan_projects(workspace.path))
        binding: dict[str, Any] = {}
        try:
            binding = self._binding.sync_workspace(
                workspace.workspace_id, workspace.path, name=workspace.name
            )
        except Exception:  # noqa: BLE001 - binding sync is best-effort
            binding = {}
        if not isinstance(binding, dict):
            binding = {}
        core_workspace_id: str | None = None
        primary: Project | None = None
        if binding.get("status") == "ok":
            core_workspace_id = str(binding.get("workspace_id") or workspace.workspace_id)
            primary_path = binding.get("primary_path")
            if isinstance(primary_path, str) and primary_path:
                target = _norm(primary_path)
                primary = next(
                    (project for project in projects if _norm(project.path) == target),
                    None,
                )
        if primary is None:
            initialized = [project for project in projects if project.hek_version]
            if len(initialized) == 1:
                primary = initialized[0]
            elif projects:
                primary = projects[0]
        return WorkspaceScope(
            workspace=workspace,
            projects=projects,
            primary=primary,
            core_workspace_id=core_workspace_id,
            binding=binding,
        )


__all__ = ["WorkspaceScope", "WorkspaceScopeService"]
