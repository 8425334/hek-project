"""Desktop-side adapter for HEK Core requirement lifecycle management.

All reads/writes go through Core's lifecycle service (the same service used by
the JSON-RPC API and HEK MCP tools), so the GUI never maintains its own
lifecycle state or writes change artifacts directly.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


class LifecycleServiceError(RuntimeError):
    """HEK Core lifecycle service is unavailable."""


class LifecycleService:
    def __init__(self, core: Any | None = None) -> None:
        self._core = core

    def _load(self) -> Any:
        if self._core is not None:
            return self._core
        try:
            from hek_core.engine.lifecycle import service as lifecycle  # type: ignore[import-not-found]
        except Exception as exc:  # noqa: BLE001 - surface as domain error
            raise LifecycleServiceError(
                f"HEK Core lifecycle service is not available: {exc}"
            ) from exc
        self._core = lifecycle
        return lifecycle

    def requirement_overview(
        self, project_root: str | Path, *, workspace_id: str | None = None
    ) -> dict[str, Any]:
        return dict(
            self._load().requirement_overview(
                Path(project_root), workspace_id=workspace_id
            )
        )

    def create_requirement(
        self,
        project_root: str | Path,
        change_id: str,
        member_paths: list[str],
        *,
        schema: str = "harness-engineering",
        description: str | None = None,
        workspace_id: str | None = None,
    ) -> dict[str, Any]:
        return dict(
            self._load().create_requirement(
                Path(project_root),
                change_id,
                [str(path) for path in member_paths],
                schema=schema,
                description=description,
                workspace_id=workspace_id,
            )
        )

    def validate_requirement(
        self,
        project_root: str | Path,
        requirement_id: str,
        *,
        workspace_id: str | None = None,
    ) -> dict[str, Any]:
        return dict(
            self._load().validate_requirement(
                Path(project_root), requirement_id, workspace_id=workspace_id
            )
        )

    def run_requirement_gates(
        self,
        project_root: str | Path,
        requirement_id: str,
        *,
        stage: str = "review",
        tier: str = "normal",
        workspace_id: str | None = None,
    ) -> dict[str, Any]:
        return dict(
            self._load().run_requirement_gates(
                Path(project_root),
                requirement_id,
                stage=stage,
                tier=tier,
                workspace_id=workspace_id,
            )
        )

    def archive_requirement(
        self,
        project_root: str | Path,
        requirement_id: str,
        *,
        confirm: bool = True,
        workspace_id: str | None = None,
    ) -> dict[str, Any]:
        return dict(
            self._load().archive_requirement(
                Path(project_root),
                requirement_id,
                confirm=confirm,
                workspace_id=workspace_id,
            )
        )
