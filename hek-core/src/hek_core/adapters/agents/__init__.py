"""Agent platform registry: one normalized descriptor table drives adapters and Skill roots."""

from .registry import (
    AGENTS,
    MANAGED_AGENT_IDS,
    AgentSpec,
    capabilities_for,
    find_agent,
    launch_argv,
    managed_agents,
)

__all__ = [
    "AGENTS",
    "MANAGED_AGENT_IDS",
    "AgentSpec",
    "capabilities_for",
    "find_agent",
    "launch_argv",
    "managed_agents",
]
