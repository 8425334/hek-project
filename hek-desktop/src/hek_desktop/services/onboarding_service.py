"""Desktop-side adapter for the HEK Core onboarding engine.

The Core engine owns detection, plan binding and transactional apply; this
service only normalizes the calls for the GUI and keeps Core import lazy so
tests can inject a fake core object.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


class OnboardingError(RuntimeError):
    """HEK Core is unavailable or an onboarding call failed unexpectedly."""


class OnboardingService:
    def __init__(self, core: Any | None = None) -> None:
        self._core = core
        self._uses_real_core = core is None
        self._probe_adapter: Any | None = None

    def clear_cache(self) -> None:
        adapter = self._probe_adapter
        if adapter is not None:
            try:
                adapter.clear_cache()
            except Exception:  # noqa: BLE001 - cache reset is best-effort
                pass

    def _load(self) -> Any:
        if self._core is not None:
            return self._core
        try:
            from hek_core.engine.onboarding import service as onboarding  # type: ignore[import-not-found]
        except Exception as exc:  # noqa: BLE001 - surface as domain error
            raise OnboardingError(f"HEK Core is not available: {exc}") from exc
        self._core = onboarding
        return onboarding

    def list_agents(self) -> list[tuple[str, str]]:
        try:
            from hek_core.adapters.agents.registry import managed_agents  # type: ignore[import-not-found]

            return [(agent.id, agent.label) for agent in managed_agents()]
        except Exception:  # noqa: BLE001 - Core descriptors unavailable
            return []

    def detect(self, project_root: str | Path) -> dict[str, Any]:
        core = self._load()
        if self._uses_real_core:
            if self._probe_adapter is None:
                from hek_core.adapters.openspec import OpenSpecAdapter  # type: ignore[import-not-found]

                self._probe_adapter = OpenSpecAdapter()
            return dict(core.detect(Path(project_root), adapter=self._probe_adapter))
        return dict(core.detect(Path(project_root)))

    def plan(self, project_root: str | Path, params: dict[str, Any]) -> dict[str, Any]:
        return dict(self._load().plan_onboarding(Path(project_root), dict(params)))

    def apply(self, project_root: str | Path, plan_id: str) -> dict[str, Any]:
        return dict(self._load().apply_onboarding(Path(project_root), str(plan_id)))

    def check(self, project_root: str | Path) -> dict[str, Any]:
        return dict(self._load().check_installation(Path(project_root)))

    def handoff(self, project_root: str | Path, plan_id: str | None = None) -> dict[str, Any]:
        core = self._load()
        handoff_fn = getattr(core, "handoff", None)
        if handoff_fn is None:
            return {}
        return dict(handoff_fn(Path(project_root), plan_id))

    def rollback(self, project_root: str | Path, backup_id: str) -> dict[str, Any]:
        """Restore the pre-onboarding backup created by the apply step."""
        try:
            from hek_core.kernel.backup import restore_backup  # type: ignore[import-not-found]
        except Exception as exc:  # noqa: BLE001 - surface as domain error
            raise OnboardingError(f"HEK Core backup restore is not available: {exc}") from exc
        return dict(restore_backup(Path(project_root), str(backup_id)))

    def agent_state(self, project_root: str | Path) -> dict[str, Any]:
        """Read the agent onboarding state machine file (non-raising)."""
        root = Path(project_root)
        try:
            from hek_core.engine.onboarding.agent_state import inspect_state  # type: ignore[import-not-found]
        except Exception as exc:  # noqa: BLE001 - Core unavailable -> treat as not recorded
            return {
                "present": False,
                "valid": True,
                "state": None,
                "allowed_next": ["pending"],
                "message": "",
                "errors": [],
                "state_file": ".hek/state/agent-onboarding.json",
                "path": str(root / ".hek" / "state" / "agent-onboarding.json"),
                "guide": "",
                "unavailable": str(exc),
            }
        return dict(inspect_state(root))
