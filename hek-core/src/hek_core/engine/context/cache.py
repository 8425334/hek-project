"""Stable context prefix fingerprint and cache telemetry protocol."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from ...kernel.versioning import utc_now
from .resolver import resolve_context

CACHE_EVENTS_REL = ".hek/state/context-cache.jsonl"
VALID_OUTCOMES = ("hit", "miss", "bypass")


def context_fingerprint(
    root: Path | str,
    targets: list[str] | tuple[str, ...] = (),
    keywords: list[str] | tuple[str, ...] = (),
) -> dict[str, Any]:
    """Hash the exact ordered bytes of the resolved context files."""
    resolved = resolve_context(root, targets, keywords)
    root_path = Path(root)
    lines: list[str] = []
    for item in resolved.get("files") or []:
        path = root_path / item["path"]
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            digest = "missing"
        lines.append(f"{item['path']}\0{digest}\n")
    prefix = "sha256:" + hashlib.sha256("".join(lines).encode("utf-8")).hexdigest()
    return {
        "status": resolved["status"],
        "ok": resolved["ok"],
        "prefix_digest": prefix,
        "files": [item["path"] for item in resolved.get("files") or []],
        "input_bytes": resolved.get("input_bytes", 0),
        "diagnostics": resolved.get("diagnostics", []),
    }


def record_cache_event(
    root: Path | str,
    outcome: str,
    *,
    prefix_digest: str = "",
    provider: str = "",
    source: str = "",
) -> dict[str, Any]:
    """Append one hit/miss/bypass telemetry record under .hek/state."""
    normalized = str(outcome or "").strip().lower()
    if normalized not in VALID_OUTCOMES:
        raise ValueError(f"invalid context cache outcome: {outcome!r}")
    event = {
        "schema_version": 1,
        "kind": "context-cache-event",
        "at": utc_now(),
        "outcome": normalized,
        "prefix_digest": str(prefix_digest or ""),
        "provider": str(provider or ""),
        "source": str(source or ""),
    }
    path = Path(root) / CACHE_EVENTS_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, ensure_ascii=False) + "\n")
    return event


def cache_stats(root: Path | str) -> dict[str, Any]:
    """Compute hit-rate metrics; bypass events are excluded from the denominator."""
    path = Path(root) / CACHE_EVENTS_REL
    counts = {"hit": 0, "miss": 0, "bypass": 0}
    if path.is_file():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            outcome = str(payload.get("outcome") or "").lower() if isinstance(payload, dict) else ""
            if outcome in counts:
                counts[outcome] += 1
    denominator = counts["hit"] + counts["miss"]
    hit_rate = (counts["hit"] / denominator) if denominator else 0.0
    return {
        "counts": counts,
        "hit_rate": hit_rate,
        "target": 0.995,
        "meets_target": (hit_rate >= 0.995) if denominator else False,
    }


__all__ = [
    "CACHE_EVENTS_REL",
    "VALID_OUTCOMES",
    "cache_stats",
    "context_fingerprint",
    "record_cache_event",
]
