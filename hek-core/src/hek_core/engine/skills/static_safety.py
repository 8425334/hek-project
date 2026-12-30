"""Deterministic static safety checks for Skills Creator drafts.

This module only inspects text/AST metadata; it never imports or executes draft
scripts.  The checks are defense-in-depth diagnostics, not an OS sandbox.
"""

from __future__ import annotations

import re
from typing import Any

from .store import diag

_DANGEROUS_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "sql-ddl",
        re.compile(
            r"\b(?:drop|alter|truncate)\s+(?:table|database|schema|index|view)\b|\bcreate\s+table\b",
            re.IGNORECASE,
        ),
    ),
    (
        "sql-dml",
        re.compile(
            r"\binsert\s+into\b|\bupdate\s+[A-Za-z0-9_.`\"]+\s+set\b|\bdelete\s+from\b",
            re.IGNORECASE,
        ),
    ),
    (
        "process-control",
        re.compile(
            r"\b(?:systemctl\s+(?:stop|restart|kill|disable)|service\s+\S+\s+(?:stop|restart)|kill\s+-|pkill|killall|taskkill|os\.kill)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "destructive-shell",
        re.compile(r"\brm\s+-[a-zA-Z]*f[a-zA-Z]*r|\bshutil\.rmtree\b|\brmtree\s*\(", re.IGNORECASE),
    ),
    (
        "shell-exec",
        re.compile(
            r"\bos\.system\s*\(|\bos\.popen\s*\(|\bsubprocess\.(?:run|Popen|call|check_call|check_output)\s*\(|\bshell\s*=\s*True\b",
            re.IGNORECASE,
        ),
    ),
    (
        "eval-exec",
        re.compile(r"\beval\s*\(|\bexec\s*\(", re.IGNORECASE),
    ),
)

_SENSITIVE_ARG_RE = re.compile(
    r"(?<![a-z])(?:sql|query|statement|command|cmd|shell|script|exec|code|raw)(?![a-z])",
    re.IGNORECASE,
)
_BOUNDED_SCHEMA_KEYS = ("enum", "const", "pattern")


def _production_environments(safety: dict[str, Any] | None) -> set[str]:
    if not isinstance(safety, dict):
        return set()
    environments = safety.get("environments")
    if not isinstance(environments, dict):
        return set()
    return {
        env_id
        for env_id, env in environments.items()
        if isinstance(env, dict) and str(env.get("level") or "").lower() == "production"
    }


def _script_environments(safety: dict[str, Any] | None, script_id: str) -> list[str]:
    if not isinstance(safety, dict):
        return []
    for item in safety.get("scripts") or []:
        if isinstance(item, dict) and item.get("id") == script_id:
            return [str(env) for env in item.get("environments") or []]
    return []


def _scan_script_text(relative: str, text: str) -> list[dict[str, Any]]:
    diagnostics: list[dict[str, Any]] = []
    for line_number, line in enumerate(text.splitlines(), 1):
        for pattern_name, pattern in _DANGEROUS_PATTERNS:
            if pattern.search(line):
                item = diag(
                    "skill.static-risk",
                    f"production-bound script contains forbidden pattern {pattern_name} at {relative}:{line_number}",
                    file=relative,
                    remedy="use bounded read-only checks; remove write/process/shell execution from production scripts",
                )
                item["line"] = line_number
                item["pattern"] = pattern_name
                diagnostics.append(item)
    return diagnostics


def _scan_production_args(
    relative: str,
    script_id: str,
    script: dict[str, Any],
) -> list[dict[str, Any]]:
    diagnostics: list[dict[str, Any]] = []
    schema = script.get("args_schema")
    if not isinstance(schema, dict):
        return diagnostics
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        return diagnostics
    for prop_name, prop_schema in properties.items():
        if not isinstance(prop_schema, dict):
            continue
        if not _SENSITIVE_ARG_RE.search(str(prop_name)):
            continue
        if str(prop_schema.get("type") or "") != "string":
            continue
        bounded = any(key in prop_schema for key in _BOUNDED_SCHEMA_KEYS)
        if not bounded:
            item = diag(
                "skill.static-risk",
                f"production-bound script {script_id!r} accepts unbounded {prop_name!r} input; use enum/const/pattern check ids",
                file="manifest.yaml",
                remedy="replace arbitrary SQL/shell string parameters with bounded enum or fixed check ids",
            )
            item["script"] = script_id
            item["field"] = prop_name
            diagnostics.append(item)
    return diagnostics


def analyze_draft(
    manifest: dict[str, Any],
    files: dict[str, bytes],
) -> list[dict[str, Any]]:
    """Return deterministic safety diagnostics for production-bound scripts."""
    safety = manifest.get("safety") if isinstance(manifest.get("safety"), dict) else None
    production = _production_environments(safety)
    diagnostics: list[dict[str, Any]] = []
    for script in manifest.get("scripts") or []:
        if not isinstance(script, dict):
            continue
        script_id = str(script.get("id") or "")
        environments = set(_script_environments(safety, script_id))
        if not production or not (environments & production):
            continue
        if str(script.get("risk") or "read") == "write":
            diagnostics.append(
                diag(
                    "skill.static-risk",
                    f"production-bound script {script_id!r} must be risk: read",
                    file="manifest.yaml",
                    remedy="remove write capability from production scripts or move it to a separately approved non-production flow",
                )
            )
        relative = str(script.get("path") or "")
        raw = files.get(relative)
        if raw is None:
            continue
        text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw)
        diagnostics.extend(_scan_script_text(relative, text))
        diagnostics.extend(_scan_production_args(relative, script_id, script))
    # A draft that declares production environments must include safety policy.
    if safety is None and any(
        isinstance(env, dict) and str(env.get("level") or "").lower() == "production"
        for env in (manifest.get("safety") or {}).get("environments", {}).values()
    ):
        diagnostics.append(diag("skill.static-risk", "production environment policy is required"))
    return diagnostics


__all__ = ["analyze_draft"]
