"""Desktop-side adapter for project backups and diagnostics.

Backups are stored by Core outside the repository (``~/.hek-desktop/backups``
or ``HEK_BACKUP_ROOT``). Diagnostics come from the read-only Core repair
service (``repair.diagnose``) and include severity, message and remedy text.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


class MaintenanceServiceError(RuntimeError):
    """HEK Core maintenance support is unavailable."""


def _core_backup() -> Any:
    try:
        from hek_core.kernel import backup as backup_mod  # type: ignore[import-not-found]
    except Exception as exc:  # noqa: BLE001 - surface as domain error
        raise MaintenanceServiceError(
            f"HEK Core backup engine is not available: {exc}"
        ) from exc
    return backup_mod


def _core_repair() -> Any:
    try:
        from hek_core.engine.repair import service as repair_mod  # type: ignore[import-not-found]
    except Exception as exc:  # noqa: BLE001 - surface as domain error
        raise MaintenanceServiceError(
            f"HEK Core repair engine is not available: {exc}"
        ) from exc
    return repair_mod


class MaintenanceService:
    def __init__(self, core: Any | None = None) -> None:
        self._core = core

    def list_backups(self, project_root: str | Path) -> list[dict[str, Any]]:
        module = self._core if self._core is not None else _core_backup()
        try:
            items = module.list_backups(Path(project_root))
        except AttributeError as exc:
            raise MaintenanceServiceError(str(exc)) from exc
        return [dict(item) for item in items if isinstance(item, dict)]

    def restore_backup(self, project_root: str | Path, backup_id: str) -> dict[str, Any]:
        module = self._core if self._core is not None else _core_backup()
        try:
            return dict(module.restore_backup(Path(project_root), str(backup_id)))
        except AttributeError as exc:
            raise MaintenanceServiceError(str(exc)) from exc

    def diagnose(self, project_root: str | Path) -> dict[str, Any]:
        module = self._core if self._core is not None else _core_repair()
        try:
            return dict(module.diagnose(Path(project_root)))
        except AttributeError as exc:
            raise MaintenanceServiceError(str(exc)) from exc


__all__ = ["MaintenanceService", "MaintenanceServiceError"]
