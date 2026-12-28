"""Unified GUI approval center (single-approver MVP) and legacy compatibility."""

from .center import (
    ApprovalError,
    approve_subject,
    list_pending,
    preview_approval,
    verify_approval,
)
from .config import (
    APPROVAL_CONFIG_REL,
    default_approval_config,
    load_approval_config,
    plan_approval_config,
    validate_approval_config,
)
from .protection import check_fitness_protection, legacy_env_validation

__all__ = [
    "APPROVAL_CONFIG_REL",
    "ApprovalError",
    "approve_subject",
    "check_fitness_protection",
    "default_approval_config",
    "legacy_env_validation",
    "list_pending",
    "load_approval_config",
    "plan_approval_config",
    "preview_approval",
    "validate_approval_config",
    "verify_approval",
]
