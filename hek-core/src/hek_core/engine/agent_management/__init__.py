"""Unified agent management normalization pipeline."""

from .service import (
    analyze_agents,
    capabilities_for_spec,
    detect_drift,
    desired_agent_files,
    find_root_entry_template,
    public_drift,
    render_root_entry,
    resolve_targets,
    root_entry_file_for,
)
from .plan import apply_normalize, plan_normalize
from .selection import apply_select, plan_select, selected_agent

__all__ = [
    "analyze_agents",
    "apply_normalize",
    "apply_select",
    "capabilities_for_spec",
    "detect_drift",
    "desired_agent_files",
    "find_root_entry_template",
    "plan_normalize",
    "plan_select",
    "public_drift",
    "render_root_entry",
    "resolve_targets",
    "root_entry_file_for",
    "selected_agent",
]
