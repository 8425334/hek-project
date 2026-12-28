"""Desktop-side adapter for HEK Core upgrade and reinstall plans."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

_VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)")


class UpgradeError(RuntimeError):
    """HEK Core upgrade/reinstall failed unexpectedly."""


def _version_key(value: str) -> tuple[int, int, int] | None:
    match = _VERSION_RE.match((value or "").strip())
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


class UpgradeService:
    def __init__(self, core: Any | None = None) -> None:
        self._core = core

    def _load(self) -> Any:
        if self._core is not None:
            return self._core
        try:
            from hek_core.engine.onboarding import service as onboarding  # type: ignore[import-not-found]
        except Exception as exc:  # noqa: BLE001 - surface as domain error
            raise UpgradeError(f"HEK Core upgrade engine is not available: {exc}") from exc
        self._core = onboarding
        return onboarding

    def current_version(self) -> str:
        if self._core is not None:
            version = getattr(self._core, "KIT_VERSION", None) or getattr(self._core, "__version__", None)
            if version:
                return str(version)
        try:
            from hek_core import KIT_VERSION  # type: ignore[import-not-found]

            return str(KIT_VERSION)
        except Exception:  # noqa: BLE001 - Core unavailable in some dev/test setups
            return ""

    def upgrade_available(self, project: object) -> bool:
        installed = str(getattr(project, "hek_version", None) or "").strip()
        latest = self.current_version().strip()
        installed_key = _version_key(installed)
        latest_key = _version_key(latest)
        if installed_key is None or latest_key is None:
            return False
        return installed_key < latest_key

    def plan(self, project_root: str | Path, mode: str = "upgrade") -> dict[str, Any]:
        core = self._load()
        planner = getattr(
            core,
            "plan_reinstall" if mode == "reinstall" else "plan_upgrade",
            None,
        )
        if planner is None:
            raise UpgradeError(f"HEK Core does not support {mode} plans")
        return dict(planner(Path(project_root)))

    def apply(self, project_root: str | Path, plan_id: str) -> dict[str, Any]:
        core = self._load()
        applier = getattr(core, "apply_upgrade", None) or getattr(core, "apply_onboarding", None)
        if applier is None:
            raise UpgradeError("HEK Core does not support applying upgrade plans")
        return dict(applier(Path(project_root), str(plan_id)))

    def check(self, project_root: str | Path) -> dict[str, Any]:
        core = self._load()
        checker = getattr(core, "check_installation", None)
        if checker is None:
            raise UpgradeError("HEK Core does not support installation checks")
        return dict(checker(Path(project_root)))

    def handoff(
        self,
        project_root: str | Path,
        plan_id: str | None = None,
        *,
        mode: str = "upgrade",
        previous_version: str | None = None,
        reasons: list[str] | None = None,
    ) -> dict[str, Any]:
        core = self._load()
        handoff_fn = getattr(core, "handoff", None)
        if handoff_fn is None:
            return {}
        try:
            return dict(
                handoff_fn(
                    Path(project_root),
                    plan_id,
                    mode=mode,
                    previous_version=previous_version,
                    reasons=reasons,
                )
            )
        except TypeError:
            return dict(handoff_fn(Path(project_root), plan_id))

    def agent_state(self, project_root: str | Path) -> dict[str, Any]:
        root = Path(project_root)
        try:
            from hek_core.engine.onboarding.agent_state import inspect_state  # type: ignore[import-not-found]
        except Exception:  # noqa: BLE001
            return {
                "present": False,
                "valid": True,
                "state": None,
                "allowed_next": ["pending"],
                "message": "",
                "errors": [],
            }
        return dict(inspect_state(root))
