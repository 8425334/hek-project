"""Agent CLI invocation helpers derived from the Core agent descriptor registry."""

from __future__ import annotations


def _managed_specs():
    try:
        from hek_core.adapters.agents.registry import managed_agents  # type: ignore[import-not-found]

        return tuple(managed_agents())
    except Exception:  # noqa: BLE001 - Core unavailable in some dev setups
        return ()


_SPECS = _managed_specs()
AGENT_LABELS: dict[str, str] = {spec.id: spec.label for spec in _SPECS}
AGENT_SPECS: dict[str, tuple[str, str]] = {
    spec.id: (spec.command or spec.id, spec.kind) for spec in _SPECS
}


def agent_label(agent_id: str) -> str:
    return AGENT_LABELS.get(agent_id, agent_id or "Agent")
