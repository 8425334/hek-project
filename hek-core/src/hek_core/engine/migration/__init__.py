"""One-time forced migration engine (target major release)."""

from .fitness import build_gates_config_from_legacy, scan_legacy_fitness
from .service import (
    apply_migration,
    detect_legacy,
    plan_migration,
    post_check,
    preflight,
    rollback_migration,
)

__all__ = [
    "apply_migration",
    "build_gates_config_from_legacy",
    "detect_legacy",
    "plan_migration",
    "post_check",
    "preflight",
    "rollback_migration",
    "scan_legacy_fitness",
]
