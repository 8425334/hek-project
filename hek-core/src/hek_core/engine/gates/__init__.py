"""Gate catalog and configuration engine (common / frontend / backend)."""

from .catalog import CatalogError, catalog, catalog_digest, detect_stacks, find_gate, gate_count, load_catalog, manifests
from .config import GatesConfigError, load_gates_config, resolve_effective, validate_config
from .runner import GatesRunCancelled, GatesRunError, explain_gate, run_gates

__all__ = [
    "CatalogError",
    "GatesConfigError",
    "GatesRunCancelled",
    "GatesRunError",
    "catalog",
    "catalog_digest",
    "detect_stacks",
    "explain_gate",
    "find_gate",
    "gate_count",
    "load_catalog",
    "load_gates_config",
    "manifests",
    "resolve_effective",
    "run_gates",
    "validate_config",
]
