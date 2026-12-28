"""Agent platform registry: one data table drives adapters and Skill roots."""

from .registry import AGENTS, AgentSpec, find_agent

__all__ = ["AGENTS", "AgentSpec", "find_agent"]
