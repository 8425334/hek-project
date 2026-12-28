"""Desktop-side adapter for the one-time forced migration engine (1.x -> 2.x)."""

from __future__ import annotations

from pathlib import Path
from typing import Any


class MigrationServiceError(RuntimeError):
    """HEK Core migration engine is unavailable."""


class MigrationService:
    def __init__(self, core: Any | None = None) -> None:
        self._core = core

    def _load(self) -> Any:
        if self._core is not None:
            return self._core
        try:
            from hek_core.engine.migration import service as migration  # type: ignore[import-not-found]
        except Exception as exc:  # noqa: BLE001 - surface as domain error
            raise MigrationServiceError(
                f"HEK Core migration engine is not available: {exc}"
            ) from exc
        self._core = migration
        return migration

    def needs_migration(self, project_root: str | Path) -> bool:
        try:
            module = self._load()
            if hasattr(module, "needs_migration"):
                return bool(module.needs_migration(Path(project_root)))
            legacy = module.detect_legacy(Path(project_root))
            return bool(legacy.get("needs_migration"))
        except Exception:  # noqa: BLE001 - detection is best-effort
            return False

    def preflight(self, project_root: str | Path) -> dict[str, Any]:
        return dict(self._load().preflight(Path(project_root)))

    def plan(
        self,
        project_root: str | Path,
        *,
        confirmations: list[str] | None = None,
        primary: bool = True,
        agent: str | None = None,
    ) -> dict[str, Any]:
        return dict(
            self._load().plan_migration(
                Path(project_root),
                confirmations=list(confirmations or []),
                primary=primary,
                agent=agent,
            )
        )

    def apply(self, project_root: str | Path, plan_id: str) -> dict[str, Any]:
        return dict(self._load().apply_migration(Path(project_root), str(plan_id)))

    def rollback(self, project_root: str | Path, backup_id: str) -> dict[str, Any]:
        return dict(self._load().rollback_migration(Path(project_root), str(backup_id)))


__all__ = ["MigrationService", "MigrationServiceError"]
