"""Initialization preset validation, GUI import prefill and export (init-preset.v1)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ...adapters.storage.jsonio import read_json
from ...contracts import validate
from ...kernel.paths import PathSafetyError, normalize_posix
from ...kernel.redact import contains_secret_like
from ...kernel.yaml import YamlError, parse_yaml

FORBIDDEN_KEYS = {
    "script",
    "scripts",
    "code",
    "eval",
    "exec",
    "postinstall",
    "preinstall",
    "post_install",
    "pre_install",
    "hook",
    "hooks",
    "shell",
    "command_hook",
}
SENSITIVE_KEY_RE = re.compile(r"(token|secret|password|passwd|api[_-]?key|private[_-]?key|credential|cookie)", re.IGNORECASE)
ABS_PATH_RE = re.compile(r"^(?:/|\\\\|[A-Za-z]:[\\/]|~[\\/])")
SHELL_CHAIN_RE = re.compile(r"(\$\(|`|&&|\|\||;\s*\w|>\s*/|eval\s*\(|exec\s*\()")
EXECUTABLE_EXT_RE = re.compile(r"\.(?:exe|bat|cmd|ps1|sh|dll|so|dylib|py|js)$", re.IGNORECASE)


class PresetError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _walk(value: Any, path: str, problems: list[str]) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            key_str = str(key)
            key_path = f"{path}.{key_str}" if path else key_str
            if key_str.lower() in FORBIDDEN_KEYS:
                problems.append(f"{key_path}: executable/script fields are not allowed in presets")
            if SENSITIVE_KEY_RE.search(key_str):
                problems.append(f"{key_path}: secret-like fields are not allowed in presets")
            _walk(item, key_path, problems)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _walk(item, f"{path}[{index}]", problems)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return
        if ABS_PATH_RE.match(text):
            problems.append(f"{path}: absolute paths are not allowed: {text!r}")
        if text.startswith("../") or "/../" in text or "\\..\\" in text or text == "..":
            problems.append(f"{path}: path traversal is not allowed: {text!r}")
        if "\n" in value or "#!" in text:
            problems.append(f"{path}: multiline/shebang content is not allowed")
        if SHELL_CHAIN_RE.search(text):
            problems.append(f"{path}: shell chaining/executable expressions are not allowed")
        if EXECUTABLE_EXT_RE.search(text) and path.endswith("commands.test") is False and ("/" in text or "\\" in text):
            problems.append(f"{path}: executable file references are not allowed: {text!r}")
        if contains_secret_like(text):
            problems.append(f"{path}: secret-like value rejected")


def validate_preset(data: Any) -> dict[str, Any]:
    errors: list[str] = []
    if not isinstance(data, dict):
        return {"ok": False, "errors": ["preset must be a JSON/YAML object"], "diagnostics": [{"code": "configuration.invalid", "level": "blocked", "area": "preset", "message": "preset must be an object"}]}
    schema_errors = validate("init-preset.v1", data)
    errors.extend(schema_errors)
    _walk(data, "", errors)
    # De-duplicate preserving order.
    unique: list[str] = []
    for item in errors:
        if item not in unique:
            unique.append(item)
    diagnostics = [
        {
            "code": "configuration.invalid",
            "level": "blocked",
            "area": "preset",
            "message": message,
            "remedy": "Remove unsupported fields, absolute paths, executable code or secrets from the preset",
        }
        for message in unique
    ]
    return {"ok": not unique, "errors": unique, "diagnostics": diagnostics}


def load_preset_file(path: Path | str) -> dict[str, Any]:
    file_path = Path(path)
    if not file_path.is_file():
        raise PresetError("configuration.invalid", f"preset file not found: {file_path}")
    text = file_path.read_text(encoding="utf-8")
    try:
        if file_path.suffix.lower() == ".json":
            data = json.loads(text)
        else:
            data = parse_yaml(text)
    except (YamlError, ValueError) as exc:
        raise PresetError("configuration.invalid", f"cannot parse preset: {exc}") from exc
    result = validate_preset(data)
    if not result["ok"]:
        raise PresetError("configuration.invalid", "; ".join(result["errors"]))
    return data


def prefill_from_preset(preset: dict[str, Any]) -> dict[str, Any]:
    """Map a validated preset to onboarding wizard fields and plan params."""
    result = validate_preset(preset)
    if not result["ok"]:
        raise PresetError("configuration.invalid", "; ".join(result["errors"]))
    target = preset.get("target") or {}
    memberships = target.get("memberships") if isinstance(target, dict) else None
    workspace_id = target.get("workspace_id") if isinstance(target, dict) else None
    primary = True
    if isinstance(memberships, list) and memberships:
        workspace_id = memberships[0].get("workspace_id") or workspace_id
        primary = bool(memberships[0].get("primary", True))
    units = preset.get("units") or []
    unit = units[0] if isinstance(units, list) and units else {}
    gates = preset.get("gates") or {}
    gates_config = {
        "schema_version": 1,
        "preset": gates.get("preset", "standard"),
        "auto_detect": True,
        "domains": {},
        "gates": dict(gates.get("overrides") or {}),
    }
    facts = dict(preset.get("project_facts") or {})
    return {
        "preset_name": preset.get("name"),
        "description": preset.get("description"),
        "tier": preset.get("tier", 2),
        "agent": preset.get("agent"),
        "workspace_id": workspace_id or "workspace",
        "primary": primary,
        "unit_id": unit.get("unit_id") if isinstance(unit, dict) else None,
        "unit_kind": unit.get("unit_kind") if isinstance(unit, dict) else None,
        "repo_url": unit.get("repo_url") if isinstance(unit, dict) else None,
        "gates": gates_config,
        "git_add": bool(preset.get("git_add", False)),
        "project_facts": facts,
    }


def _sanitize_facts(value: Any) -> Any:
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if SENSITIVE_KEY_RE.search(str(key)):
                continue
            result[str(key)] = _sanitize_facts(item)
        return result
    if isinstance(value, list):
        return [_sanitize_facts(item) for item in value]
    if isinstance(value, str):
        text = value.replace("{{", "").replace("}}", "").strip() if "{{" in value else value
        if text.startswith("/") or ABS_PATH_RE.match(text):
            return None
        return text
    return value


def export_preset(root: Path | str, *, name: str | None = None) -> dict[str, Any]:
    """Export a sanitized init-preset.v1 from an initialized project."""
    root = Path(root)
    from ...contracts.legacy import read_identity
    from ..gates.config import load_gates_config

    identity: dict[str, Any] = {}
    try:
        identity = read_identity(root / ".hek" / "project" / "identity.yaml")
    except Exception:  # noqa: BLE001
        identity = {}
    try:
        gates_config = load_gates_config(root)
    except Exception:  # noqa: BLE001
        gates_config = {"preset": "standard", "gates": {}}
    policy: dict[str, Any] = {}
    policy_path = root / ".hek" / "project" / "agent-policy.yaml"
    if policy_path.is_file():
        try:
            parsed = parse_yaml(policy_path.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                policy = parsed
        except (OSError, YamlError):
            policy = {}
    onboarding: dict[str, Any] = {}
    onboarding_path = root / ".hek" / "state" / "onboarding.json"
    if onboarding_path.is_file():
        try:
            onboarding = read_json(onboarding_path)
        except (OSError, ValueError):
            onboarding = {}
    preset_name = name or identity.get("unit_id") or root.name
    cleaned_name = re.sub(r"[^a-z0-9-]+", "-", str(preset_name).lower()).strip("-") or "exported"
    if len(cleaned_name) < 2:
        cleaned_name = cleaned_name + "-preset"
    memberships = []
    workspaces = identity.get("workspaces") if isinstance(identity.get("workspaces"), list) else []
    for item in workspaces:
        if isinstance(item, dict):
            memberships.append({"workspace_id": item.get("workspace_id"), "primary": bool(item.get("primary"))})
    facts: dict[str, Any] = {}
    for key in ("name", "owner", "stack", "commands", "readable_paths", "writable_paths", "denied_paths"):
        if key in policy:
            cleaned = _sanitize_facts(policy[key])
            if cleaned not in (None, "", [], {}):
                facts[key] = cleaned
    units = []
    if identity.get("unit_id"):
        unit = {"unit_id": identity["unit_id"], "unit_kind": identity.get("unit_kind", "library")}
        repo_url = identity.get("repo_url")
        if repo_url and not ABS_PATH_RE.match(str(repo_url)):
            unit["repo_url"] = repo_url
        units.append(unit)
    gates_preset = gates_config.get("preset", "standard")
    preset: dict[str, Any] = {
        "schema_version": 1,
        "kind": "hek-init-preset",
        "name": cleaned_name,
        "description": "Exported from initialized project (sanitized)",
        "target": {
            "type": "single",
            "workspace_id": (memberships[0]["workspace_id"] if memberships else "workspace"),
            "memberships": memberships or [{"workspace_id": "workspace", "primary": True}],
        },
        "units": units,
        "tier": int(onboarding.get("tier", 2)),
        "agent": onboarding.get("agent"),
        "gates": {
            "preset": gates_preset,
            "overrides": dict(gates_config.get("gates") or {}),
        },
        "git_add": False,
        "project_facts": facts,
    }
    result = validate_preset(preset)
    if not result["ok"]:
        # Fall back to a minimal valid preset if sanitization left something invalid.
        preset["project_facts"] = {}
        preset["units"] = []
        preset["gates"]["overrides"] = {}
        result = validate_preset(preset)
        if not result["ok"]:
            raise PresetError("configuration.invalid", "; ".join(result["errors"]))
    return preset


__all__ = [
    "PresetError",
    "export_preset",
    "load_preset_file",
    "prefill_from_preset",
    "validate_preset",
]
