"""Context resolution, budget and cache protocol engine."""

from .cache import (
    CACHE_EVENTS_REL,
    VALID_OUTCOMES,
    cache_stats,
    context_fingerprint,
    record_cache_event,
)
from .impact import (
    AI_JSON_SIGNALS,
    AI_MD_SIGNALS,
    CONTEXT_IMPACT_FILE,
    validate_context_impact,
)
from .resolver import (
    AI_JSON_REL,
    DEFAULT_MAX_INPUT_BYTES,
    load_context_index,
    resolve_context,
)

__all__ = [
    "AI_JSON_REL",
    "AI_JSON_SIGNALS",
    "AI_MD_SIGNALS",
    "CACHE_EVENTS_REL",
    "CONTEXT_IMPACT_FILE",
    "DEFAULT_MAX_INPUT_BYTES",
    "VALID_OUTCOMES",
    "cache_stats",
    "context_fingerprint",
    "load_context_index",
    "record_cache_event",
    "resolve_context",
    "validate_context_impact",
]
