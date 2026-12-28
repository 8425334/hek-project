"""Desktop-side adapter for the HEK Core uninstall engine.

Core owns the receipt-driven preview/apply; this service keeps the import lazy
so the GUI/tests can inject a fake core implementation.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


class UninstallError(RuntimeError):
    """HEK Core uninstall engine is unavailable or failed unexpectedly."""


class UninstallService:
    def __init__(self, core: Any | None = None) -> None:
        self._core = core

    def _load(self) -> Any:
        if self._core is not None:
            return self._core
        try:
            from hek_core.engine.repair import uninstall as uninstall  # type: ignore[import-not-found]
        except Exception as exc:  # noqa: BLE001 - surface as domain error
            raise UninstallError(f"HEK Core uninstall is not available: {exc}") from exc
        self._core = uninstall
        return uninstall

    def plan(self, project_root: str | Path, *, keep_project_facts: bool = True) -> dict[str, Any]:
        return dict(self._load().plan_uninstall(Path(project_root), keep_project_facts=keep_project_facts))

    def apply(self, project_root: str | Path, plan_id: str) -> dict[str, Any]:
        return dict(self._load().apply_uninstall(Path(project_root), str(plan_id)))
