"""Desktop-side synchronization of workspaces with Core workspace bindings.

Core keeps per-user workspace bindings under ``~/.hek-desktop/workspaces``
(``workspace-binding.v1``). Desktop workspaces live in
``~/.hek-desktop/v2/workspaces.json`` and discover repositories from disk. This
service rebuilds the Core binding from the repositories in a Desktop workspace
whose ``.hek/project/identity.yaml`` declares membership in that workspace, so
Core lifecycle/requirement operations and the GUI always see the same bindings.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .project_service import scan_projects


class WorkspaceBindingService:
    def __init__(self, core: Any | None = None) -> None:
        self._core = core

    def _load(self) -> Any:
        if self._core is not None:
            return self._core
        try:
            from hek_core.engine.lifecycle import workspace as workspace_mod  # type: ignore[import-not-found]
            from hek_core.engine.federation import binding as binding_mod  # type: ignore[import-not-found]
            from hek_core.engine.federation import identity as identity_mod  # type: ignore[import-not-found]
        except Exception:  # noqa: BLE001 - HEK Core is optional for the GUI
            return None
        self._core = {
            "workspace": workspace_mod,
            "binding": binding_mod,
            "identity": identity_mod,
        }
        return self._core

    def sync_workspace(
        self,
        workspace_id: str,
        workspace_path: str | Path,
        *,
        name: str | None = None,
    ) -> dict[str, Any]:
        """Best-effort sync of one Desktop workspace to its Core binding."""
        if not workspace_id or not workspace_path:
            return {"status": "skipped", "reason": "incomplete-input"}
        core = self._load()
        if core is None:
            return {"status": "skipped", "reason": "core-unavailable"}
        try:
            projects = scan_projects(str(workspace_path))
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "error": str(exc)}
        identity_mod = core["identity"]
        workspace_mod = core["workspace"]
        units: dict[str, Path] = {}
        primaries: list[str] = []
        for project in projects:
            root = Path(project.path)
            if not (root / identity_mod.IDENTITY_REL).is_file():
                continue
            try:
                identity = identity_mod.load_identity(root)
            except Exception:  # noqa: BLE001 - unreadable identity is skipped
                continue
            membership = identity_mod.membership_for(identity, workspace_id)
            if not membership:
                continue
            unit_id = str(identity.get("unit_id") or "").strip()
            if not unit_id or unit_id in units:
                continue
            units[unit_id] = root
            if membership.get("primary"):
                primaries.append(unit_id)
        if not units:
            return {"status": "skipped", "reason": "no-members"}
        if len(primaries) != 1:
            return {
                "status": "skipped",
                "reason": (
                    "primary-missing" if not primaries else "primary-duplicate"
                ),
            }
        try:
            result = workspace_mod.sync_workspace_binding(
                workspace_id, primaries[0], units, name=name
            )
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "error": str(exc)}
        if not isinstance(result, dict) or not result.get("ok"):
            error = result.get("error") if isinstance(result, dict) else None
            return {"status": "error", "error": str(error or "sync failed")}
        return {
            "status": "ok",
            "path": result.get("path"),
            "workspace_id": workspace_id,
            "primary_unit_id": primaries[0],
            "primary_path": str(Path(units[primaries[0]]).resolve()),
            "unit_ids": sorted(units),
            "unit_paths": {
                unit_id: str(Path(path).resolve()) for unit_id, path in sorted(units.items())
            },
        }

    def update_binding_name(self, workspace_id: str, name: str) -> dict[str, Any]:
        """Update only the binding display name of an existing workspace binding."""
        if not workspace_id:
            return {"ok": False, "updated": False, "path": None, "error": "invalid workspace id"}
        core = self._load()
        if core is None:
            return {"ok": False, "updated": False, "path": None, "error": "core-unavailable"}
        try:
            result = core["binding"].update_binding_name(str(workspace_id), str(name))
        except Exception as exc:  # noqa: BLE001 - best-effort caller surfaces status
            return {"ok": False, "updated": False, "path": None, "error": str(exc)}
        if not isinstance(result, dict):
            return {"ok": False, "updated": False, "path": None, "error": "invalid response"}
        return {
            "ok": bool(result.get("ok")),
            "updated": bool(result.get("updated")),
            "path": result.get("path"),
            "error": result.get("error"),
        }

    def remove_binding(self, workspace_id: str) -> bool:
        """Remove the Core binding when a Desktop workspace is deleted."""
        if not workspace_id:
            return False
        core = self._load()
        if core is None:
            return False
        try:
            return bool(core["binding"].remove_binding(workspace_id))
        except Exception:  # noqa: BLE001
            return False
