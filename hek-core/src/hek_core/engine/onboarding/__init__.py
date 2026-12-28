"""Onboarding engine (initialization is Desktop GUI-only; this is the internal engine API)."""

from .inspect import ProjectInspection, inspect_project
from .preset import PresetError, export_preset, load_preset_file, prefill_from_preset, validate_preset
from .service import (
    apply_onboarding,
    build_plan,
    check_installation,
    check_project,
    detect,
    handoff,
    legacy_active_files,
    migration_required,
    plan_onboarding,
)

__all__ = [
    "PresetError",
    "ProjectInspection",
    "apply_onboarding",
    "build_plan",
    "check_installation",
    "check_project",
    "detect",
    "export_preset",
    "handoff",
    "inspect_project",
    "legacy_active_files",
    "load_preset_file",
    "migration_required",
    "plan_onboarding",
    "prefill_from_preset",
    "validate_preset",
]
