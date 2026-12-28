"""Workflow profiles (simple / standard / strict) and reflection contracts."""

from .profiles import (
    LEGACY_PROFILE,
    PROFILE_IDS,
    PROFILE_RULES,
    WorkflowError,
    normalize_profile,
    profile_rules,
    resolve_workflow,
    workflow_view,
)
from .reflection import (
    REFLECTION_FILES,
    reflection_digest,
    reflection_path,
    validate_reflection,
)

__all__ = [
    "LEGACY_PROFILE",
    "PROFILE_IDS",
    "PROFILE_RULES",
    "REFLECTION_FILES",
    "WorkflowError",
    "normalize_profile",
    "profile_rules",
    "reflection_digest",
    "reflection_path",
    "resolve_workflow",
    "validate_reflection",
    "workflow_view",
]
