"""Structured driver resolution from the Core agent registry."""

from __future__ import annotations

import shutil
from typing import Any

from ...adapters.agents import find_agent
from .acp_driver import AcpDriver
from .base import AgentDriver
from .claude import ClaudeSdkDriver


def driver_for(agent_id: str) -> AgentDriver | None:
    """Return a structured driver instance for an agent id, if configured."""
    spec = find_agent(agent_id)
    if spec is None:
        return None
    if spec.runtime == "claude-sdk":
        driver: AgentDriver = ClaudeSdkDriver(agent_id=spec.id)
        return driver if driver.available() else None
    if spec.runtime == "acp" and spec.runtime_argv:
        driver = AcpDriver(agent_id=spec.id, argv=spec.runtime_argv)
        return driver if driver.available() else None
    return None


def driver_info(agent_id: str) -> dict[str, Any]:
    """Describe the structured runtime capability for an agent id."""
    spec = find_agent(agent_id)
    if spec is None:
        return {"agent": agent_id, "driver": "unsupported", "available": False}
    argv = list(spec.runtime_argv) or ([spec.command] if spec.command else [])
    if spec.runtime == "claude-sdk":
        driver = ClaudeSdkDriver(agent_id=spec.id)
        info = driver.info()
    elif spec.runtime == "acp" and argv:
        driver = AcpDriver(agent_id=spec.id, argv=argv)
        info = driver.info()
    else:
        info = {"driver": "unsupported", "available": False}
    return {
        "agent": spec.id,
        "driver": spec.runtime,
        "argv": argv,
        **info,
    }


def command_available(agent_id: str) -> bool:
    """Return whether the structured runtime for this agent can run now."""
    info = driver_info(agent_id)
    if not info.get("available"):
        return False
    if info.get("driver") == "claude-sdk":
        return True
    argv = info.get("argv") or []
    return bool(argv and shutil.which(str(argv[0])))


__all__ = ["driver_for", "driver_info", "command_available"]
