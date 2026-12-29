"""Context-impact declaration validation (v1 context-capability contract)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ...kernel.paths import PathSafetyError, normalize_posix

CONTEXT_IMPACT_FILE = "context-impact.json"
AI_JSON_SIGNALS = {"project-summary", "module-topology", "context-route", "entrypoint"}
AI_MD_SIGNALS = {
    "responsibility",
    "boundary",
    "invariant",
    "dependency",
    "contract",
    "local-verification",
}


def _diag(code: str, message: str, *, remedy: str | None = None, file: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {"code": code, "level": "blocked", "area": "context", "message": message}
    if remedy:
        item["remedy"] = remedy
    if file:
        item["file"] = file
    return item


def _safe_path(root: Path, value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return normalize_posix(value)
    except PathSafetyError:
        return None


def validate_context_impact(root: Path | str, change_id: str) -> dict[str, Any]:
    """Validate openspec/changes/<id>/context-impact.json when present."""
    root = Path(root)
    relative = f"openspec/changes/{change_id}/{CONTEXT_IMPACT_FILE}"
    path = root / relative
    if not path.is_file():
        return {
            "status": "missing",
            "ok": True,
            "required": False,
            "path": relative,
            "diagnostics": [],
        }
    diagnostics: list[dict[str, Any]] = []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "status": "invalid",
            "ok": False,
            "required": True,
            "path": relative,
            "diagnostics": [_diag("context.invalid", f"invalid {CONTEXT_IMPACT_FILE}: {exc}", file=relative)],
        }
    if not isinstance(payload, dict):
        return {
            "status": "invalid",
            "ok": False,
            "required": True,
            "path": relative,
            "diagnostics": [_diag("context.invalid", "context-impact.json must be an object", file=relative)],
        }
    if payload.get("schema_version") != 1:
        diagnostics.append(_diag("context.invalid", "context-impact.json schema_version must be 1", file=relative))
    analyzed = payload.get("analyzed_paths")
    if not isinstance(analyzed, list) or not analyzed:
        diagnostics.append(_diag("context.invalid", "analyzed_paths must be a non-empty list", file=relative))
    else:
        for item in analyzed:
            if _safe_path(root, item) is None:
                diagnostics.append(_diag("context.invalid", f"analyzed_paths contains an invalid relative path: {item!r}", file=relative))
    signals_raw = payload.get("signals")
    signals: list[str] = []
    if not isinstance(signals_raw, list) or not signals_raw:
        diagnostics.append(_diag("context.invalid", "signals must be a non-empty list", file=relative))
    else:
        for item in signals_raw:
            if not isinstance(item, str) or not item.strip():
                diagnostics.append(_diag("context.invalid", "signals must contain non-empty strings", file=relative))
                continue
            signals.append(item.strip())
    allowed = AI_JSON_SIGNALS | AI_MD_SIGNALS | {"none"}
    unknown = [item for item in signals if item not in allowed]
    if unknown:
        diagnostics.append(_diag("context.invalid", "unknown context signals: " + ", ".join(unknown), file=relative))
    if "none" in signals and len(signals) > 1:
        diagnostics.append(_diag("context.invalid", "signal 'none' must be the only signal", file=relative))
    for key, required_signals in (("ai_json", AI_JSON_SIGNALS), ("ai_md", AI_MD_SIGNALS)):
        declaration = payload.get(key)
        if not isinstance(declaration, dict):
            diagnostics.append(_diag("context.invalid", f"{key} declaration must be an object", file=relative))
            continue
        required = declaration.get("required")
        if not isinstance(required, bool):
            diagnostics.append(_diag("context.invalid", f"{key}.required must be a boolean", file=relative))
            required = False
        reason = declaration.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            diagnostics.append(_diag("context.invalid", f"{key}.reason must explain the context decision", file=relative))
        paths = declaration.get("paths")
        if not isinstance(paths, list):
            diagnostics.append(_diag("context.invalid", f"{key}.paths must be a list", file=relative))
            paths = []
        normalized_paths: list[str] = []
        for item in paths:
            normalized = _safe_path(root, item)
            if normalized is None:
                diagnostics.append(_diag("context.invalid", f"{key}.paths contains an invalid relative path: {item!r}", file=relative))
                continue
            normalized_paths.append(normalized)
        signature_required = any(signal in required_signals for signal in signals)
        if signature_required and not required:
            diagnostics.append(_diag("context.invalid", f"{key}.required must be true for the declared signals", file=relative))
        if required:
            if not normalized_paths:
                diagnostics.append(_diag("context.invalid", f"{key}.paths must list the context files to update", file=relative))
            for item in normalized_paths:
                if not (root / item).is_file():
                    diagnostics.append(_diag("context.missing", f"{key} target does not exist: {item}", file=item))
        elif normalized_paths:
            diagnostics.append(_diag("context.invalid", f"{key}.paths must be empty when required is false", file=relative))
    ok = not diagnostics
    return {
        "status": "ok" if ok else "invalid",
        "ok": ok,
        "required": True,
        "path": relative,
        "diagnostics": diagnostics,
    }


__all__ = [
    "AI_JSON_SIGNALS",
    "AI_MD_SIGNALS",
    "CONTEXT_IMPACT_FILE",
    "validate_context_impact",
]
