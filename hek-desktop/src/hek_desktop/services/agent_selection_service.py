"""Qt-free Desktop service for transactional agent selection.

Selecting an agent in workspace chat writes the project agent policy and
normalizes the chosen agent's HEK MCP/asset configuration through Core's
Plan → Confirm → Apply → Receipt transaction.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


class AgentSelectionServiceError(RuntimeError):
    """HEK Core agent selection support is unavailable."""


class AgentSelectionService:
    def __init__(self, *, core: Any | None = None) -> None:
        self._core = core

    def _module(self) -> Any:
        if self._core is not None:
            return self._core
        try:
            from hek_core.engine.agent_management import selection  # type: ignore[import-not-found]
        except Exception as exc:  # noqa: BLE001
            raise AgentSelectionServiceError(
                f"HEK Core agent selection is unavailable: {exc}"
            ) from exc
        self._core = selection
        return selection

    def current_agent(self, root: str | Path) -> str:
        try:
            return str(self._module().selected_agent(Path(root)) or "")
        except Exception:  # noqa: BLE001 - best-effort probe
            return ""

    def select(
        self,
        root: str | Path,
        agent: str,
        *,
        expected_agent: str | None = None,
    ) -> dict[str, Any]:
        root = Path(root)
        core = self._module()
        planned = core.plan_select(root, agent, expected_agent=expected_agent)
        if not isinstance(planned, dict):
            return {
                "status": "error",
                "error_code": "agent.select-failed",
                "errors": ["invalid agent selection plan"],
            }
        if planned.get("blocked") or planned.get("status") not in ("preview", "ok"):
            return dict(planned)
        if planned.get("up_to_date") or not planned.get("plan_id"):
            return {
                "status": "ok",
                "up_to_date": True,
                "agent": str(planned.get("agent") or agent),
                "mcp": planned.get("mcp"),
                "actions": [],
                "plan_id": None,
            }
        outcome = core.apply_select(root, str(planned["plan_id"]), confirm=True)
        if not isinstance(outcome, dict):
            return {
                "status": "error",
                "error_code": "agent.select-failed",
                "errors": ["invalid agent selection apply result"],
            }
        return {
            **outcome,
            "status": "ok" if outcome.get("status") == "ok" else outcome.get("status"),
            "up_to_date": False,
            "agent": str(planned.get("agent") or agent),
            "mcp": planned.get("mcp"),
            "actions": list(planned.get("actions") or []),
        }


__all__ = ["AgentSelectionService", "AgentSelectionServiceError"]
