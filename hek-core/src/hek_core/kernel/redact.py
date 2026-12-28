"""Redaction helpers for logs, support bundles and untrusted subprocess output."""

from __future__ import annotations

import re
from typing import Any

_SENSITIVE_KEY = re.compile(r"(token|secret|password|passwd|pwd|api[_-]?key|credential|authorization|cookie|private[_-]?key)", re.IGNORECASE)
_SECRET_PATTERNS = [
    re.compile(r"(?i)(authorization\s*:\s*(?:bearer|token)\s+)[A-Za-z0-9._\-]+"),
    re.compile(r"(?i)((?:token|secret|password|api[_-]?key|access[_-]?key)\s*[=:]\s*)[^\s,;\"']+"),
    re.compile(r"\bsk-[A-Za-z0-9]{16,}\b"),
    re.compile(r"\bghp_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
]
_REDACTED = "[REDACTED]"


def redact_text(text: str, *, extra_secrets: list[str] | None = None) -> str:
    result = text
    for secret in extra_secrets or []:
        if secret and len(secret) >= 4:
            result = result.replace(secret, _REDACTED)
    for pattern in _SECRET_PATTERNS:
        if pattern.groups:
            result = pattern.sub(lambda match: match.group(1) + _REDACTED, result)
        else:
            result = pattern.sub(_REDACTED, result)
    return result


def redact_value(value: Any, *, key: str | None = None) -> Any:
    if key is not None and _SENSITIVE_KEY.search(key):
        return _REDACTED
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {str(item_key): redact_value(item, key=str(item_key)) for item_key, item in value.items()}
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    return value


def contains_secret_like(value: Any) -> bool:
    if isinstance(value, str):
        return redact_text(value) != value
    if isinstance(value, dict):
        return any(contains_secret_like(item) for item in value.values())
    if isinstance(value, list):
        return any(contains_secret_like(item) for item in value)
    return False
