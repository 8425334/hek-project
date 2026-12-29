"""Deterministic context resolution for .hek/context/ai.json + AI.md files.

Supports the v2 compact index format (``entries`` list) and the optional v1
style module routing tables (``modules`` with ``read_when`` keywords). Returns
one fail-closed load order: declared entries first, then matched module
context documents from parent to child, with byte accounting.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ...kernel.paths import PathSafetyError, normalize_posix

AI_JSON_REL = ".hek/context/ai.json"
DEFAULT_MAX_INPUT_BYTES = 262144
_MAX_READ_WHEN = 8
_MAX_SUMMARY = 500


def _diag(code: str, message: str, *, remedy: str | None = None, file: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {"code": code, "level": "blocked", "area": "context", "message": message}
    if remedy:
        item["remedy"] = remedy
    if file:
        item["file"] = file
    return item


def _relative(root: Path, value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return normalize_posix(value)
    except PathSafetyError:
        return None


def load_context_index(root: Path | str) -> dict[str, Any]:
    root = Path(root)
    path = root / AI_JSON_REL
    diagnostics: list[dict[str, Any]] = []
    if not path.is_file():
        return {
            "ok": False,
            "path": AI_JSON_REL,
            "data": None,
            "diagnostics": [
                _diag(
                    "context.missing",
                    f"{AI_JSON_REL} is missing",
                    remedy="Create .hek/context/ai.json or run initialization/repair",
                    file=AI_JSON_REL,
                )
            ],
        }
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "ok": False,
            "path": AI_JSON_REL,
            "data": None,
            "diagnostics": [_diag("context.invalid", f"invalid {AI_JSON_REL}: {exc}", file=AI_JSON_REL)],
        }
    if not isinstance(data, dict):
        return {
            "ok": False,
            "path": AI_JSON_REL,
            "data": None,
            "diagnostics": [_diag("context.invalid", f"{AI_JSON_REL} must be a JSON object", file=AI_JSON_REL)],
        }
    if data.get("schema_version") != 1:
        diagnostics.append(_diag("context.invalid", "ai.json schema_version must be 1", file=AI_JSON_REL))
    budget = data.get("budget") if isinstance(data.get("budget"), dict) else {}
    max_input = budget.get("max_input_bytes", DEFAULT_MAX_INPUT_BYTES)
    if not isinstance(max_input, int) or isinstance(max_input, bool) or max_input <= 0:
        diagnostics.append(_diag("context.invalid", "ai.json budget.max_input_bytes must be a positive integer", file=AI_JSON_REL))
    entries = data.get("entries")
    if entries is not None:
        if not isinstance(entries, list) or not entries:
            diagnostics.append(_diag("context.invalid", "ai.json entries must be a non-empty list", file=AI_JSON_REL))
        else:
            for index, entry in enumerate(entries):
                if not isinstance(entry, dict):
                    diagnostics.append(_diag("context.invalid", f"ai.json entries[{index}] must be an object", file=AI_JSON_REL))
                    continue
                relative = _relative(root, entry.get("path"))
                if relative is None:
                    diagnostics.append(_diag("context.invalid", f"ai.json entries[{index}].path must be a relative path inside the project", file=AI_JSON_REL))
                    continue
                if not (root / relative).is_file():
                    diagnostics.append(_diag("context.missing", f"context entry does not exist: {relative}", file=relative))
    else:
        diagnostics.append(_diag("context.invalid", "ai.json entries list is required", file=AI_JSON_REL))
    modules = data.get("modules")
    if modules is not None:
        if not isinstance(modules, list):
            diagnostics.append(_diag("context.invalid", "ai.json modules must be a list", file=AI_JSON_REL))
        else:
            root_module = False
            for index, module in enumerate(modules):
                if not isinstance(module, dict):
                    diagnostics.append(_diag("context.invalid", f"ai.json modules[{index}] must be an object", file=AI_JSON_REL))
                    continue
                raw_path = module.get("path")
                if raw_path == ".":
                    root_module = True
                    module_path = "."
                else:
                    module_path = _relative(root, raw_path)
                    if module_path is None:
                        diagnostics.append(_diag("context.invalid", f"ai.json modules[{index}].path is invalid", file=AI_JSON_REL))
                        continue
                context_rel = _relative(root, module.get("context"))
                if context_rel is None:
                    diagnostics.append(_diag("context.invalid", f"ai.json modules[{index}].context must be a relative path", file=AI_JSON_REL))
                elif not (root / context_rel).is_file():
                    diagnostics.append(_diag("context.missing", f"module context does not exist: {context_rel}", file=context_rel))
                summary = module.get("summary")
                if not isinstance(summary, str) or not summary.strip() or len(summary) > _MAX_SUMMARY:
                    diagnostics.append(_diag("context.invalid", f"ai.json modules[{index}].summary is required (max {_MAX_SUMMARY} chars)", file=AI_JSON_REL))
                read_when = module.get("read_when")
                if read_when is not None:
                    if not isinstance(read_when, list) or not all(isinstance(item, str) and item.strip() for item in read_when):
                        diagnostics.append(_diag("context.invalid", f"ai.json modules[{index}].read_when must be a list of strings", file=AI_JSON_REL))
                    elif len(read_when) > _MAX_READ_WHEN:
                        diagnostics.append(_diag("context.invalid", f"ai.json modules[{index}].read_when may have at most {_MAX_READ_WHEN} keywords", file=AI_JSON_REL))
            if not root_module:
                diagnostics.append(_diag("context.invalid", "ai.json modules must include a root module with path '.'", file=AI_JSON_REL))
    return {
        "ok": not diagnostics,
        "path": AI_JSON_REL,
        "data": data,
        "diagnostics": diagnostics,
    }


def _select_modules(
    modules: list[Any],
    *,
    targets: list[str],
    keywords: list[str],
) -> list[dict[str, Any]]:
    normalized_targets = []
    for target in targets:
        try:
            normalized_targets.append(normalize_posix(target))
        except PathSafetyError:
            continue
    normalized_keywords = {str(item).strip().lower() for item in keywords if str(item).strip()}
    matched: list[dict[str, Any]] = []
    for module in modules:
        if not isinstance(module, dict):
            continue
        raw_path = module.get("path")
        module_path = "." if raw_path == "." else _relative(Path("."), raw_path)
        if module_path is None:
            continue
        by_path = module_path == "." or any(
            target == module_path or target.startswith(module_path.rstrip("/") + "/")
            for target in normalized_targets
        )
        read_when = module.get("read_when") if isinstance(module.get("read_when"), list) else []
        by_keyword = bool(normalized_keywords) and any(
            str(item).strip().lower() in normalized_keywords for item in read_when
        )
        if not by_path and not by_keyword:
            continue
        matched.append(
            {
                "path": module_path,
                "context": _relative(Path("."), module.get("context")),
                "summary": str(module.get("summary") or ""),
                "basis": "path" if by_path else "keyword",
            }
        )
    # Ancestors before children, deterministic by depth then path.
    matched.sort(key=lambda item: (0 if item["path"] == "." else item["path"].count("/") + 1, item["path"]))
    return matched


def resolve_context(
    root: Path | str,
    targets: list[str] | tuple[str, ...] = (),
    keywords: list[str] | tuple[str, ...] = (),
) -> dict[str, Any]:
    """Resolve the deterministic context load order and byte budget."""
    root = Path(root)
    loaded = load_context_index(root)
    if not loaded["ok"]:
        return {
            "status": "blocked",
            "exit_code": 2,
            "ok": False,
            "root": str(root),
            "files": [],
            "modules": [],
            "input_bytes": 0,
            "max_input_bytes": DEFAULT_MAX_INPUT_BYTES,
            "diagnostics": list(loaded["diagnostics"]),
        }
    data = loaded["data"] or {}
    diagnostics: list[dict[str, Any]] = []
    files: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in data.get("entries") or []:
        if not isinstance(entry, dict):
            continue
        relative = _relative(root, entry.get("path"))
        if relative is None or relative in seen:
            continue
        seen.add(relative)
        files.append({"path": relative, "role": str(entry.get("role") or "entry"), "basis": "entry"})
    modules = data.get("modules") if isinstance(data.get("modules"), list) else []
    selected = _select_modules(modules, targets=[str(item) for item in targets], keywords=[str(item) for item in keywords])
    for item in selected:
        relative = item.get("context")
        if not relative or relative in seen:
            continue
        seen.add(relative)
        files.append({"path": relative, "role": "module", "basis": item["basis"], "module": item["path"]})
    total_bytes = 0
    for item in files:
        path = root / item["path"]
        if not path.is_file():
            diagnostics.append(_diag("context.missing", f"context file does not exist: {item['path']}", file=item["path"]))
            continue
        try:
            item["bytes"] = path.stat().st_size
        except OSError:
            item["bytes"] = 0
        total_bytes += int(item.get("bytes") or 0)
    budget = data.get("budget") if isinstance(data.get("budget"), dict) else {}
    max_input = budget.get("max_input_bytes", DEFAULT_MAX_INPUT_BYTES)
    if not isinstance(max_input, int) or isinstance(max_input, bool) or max_input <= 0:
        max_input = DEFAULT_MAX_INPUT_BYTES
    if total_bytes > max_input:
        diagnostics.append(
            _diag(
                "context.budget",
                f"context input {total_bytes} bytes exceeds {max_input}",
                remedy="Reduce context files or raise budget.max_input_bytes deliberately",
                file=AI_JSON_REL,
            )
        )
    blocked = any(item.get("level") == "blocked" for item in diagnostics)
    return {
        "status": "blocked" if blocked else "ok",
        "exit_code": 2 if blocked else 0,
        "ok": not blocked,
        "root": str(root),
        "project": str(data.get("project") or ""),
        "files": files,
        "modules": selected,
        "input_bytes": total_bytes,
        "max_input_bytes": max_input,
        "diagnostics": diagnostics,
    }


__all__ = [
    "AI_JSON_REL",
    "DEFAULT_MAX_INPUT_BYTES",
    "load_context_index",
    "resolve_context",
]
