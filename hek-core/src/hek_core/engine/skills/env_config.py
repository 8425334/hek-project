"""Low-code management of per-skill global secret environment variables.

Design:
- Binding metadata lives in ``<HEK_GLOBAL_DIR>/v2/skill-credentials.json``
  (no secret values).  Each binding maps an environment/env_key to a
  credential_key and records ``active``/``disabled`` and timestamps.
- Secret values stay in ``<HEK_GLOBAL_DIR>/secrets/<skill>.env`` as simple
  ``KEY=VALUE`` lines keyed by credential_key (atomic writes, 0600).
- Existing ``.env`` files without metadata are derived as active wildcard
  bindings (``credential_key = env_key``), preserving backward compatibility.
- Values are never returned to callers, diagnostics, audit or UI.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from pathlib import Path
from typing import Any

from ...kernel.paths import is_path_link
from . import store

_FLAT_KEYS = ("set", "remove", "disable", "enable")
_ENVIRONMENT_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_MAX_BINDINGS = 128


def _validate_environment(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if not text:
        return ""
    if not _ENVIRONMENT_RE.match(text):
        raise ValueError(f"invalid environment id: {value!r}")
    return text


def _validate_env_key(value: Any, field: str = "env_key") -> str:
    text = str(value or "").strip()
    if not store.ENV_NAME_RE.match(text):
        raise ValueError(f"invalid {field}: {value!r}")
    return text


def _validate_value(raw: Any, key: str) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValueError(f"value for {key} must be a string")
    if "\n" in raw or "\r" in raw or "\x00" in raw:
        raise ValueError(f"value for {key} must be a single line")
    value = raw.strip()
    if len(value) > store.MAX_SECRET_VALUE_LENGTH:
        raise ValueError(
            f"value for {key} exceeds {store.MAX_SECRET_VALUE_LENGTH} characters"
        )
    return value or None


def _meta_path() -> Path:
    return store.global_credentials_path()


def _load_metadata() -> tuple[dict[str, Any], str]:
    path = _meta_path()
    if not path.exists():
        return {"schema_version": 1, "skills": {}}, ""
    if is_path_link(path) or not path.is_file():
        return {"schema_version": 1, "skills": {}}, "metadata path is not a regular file"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"schema_version": 1, "skills": {}}, f"invalid metadata: {exc}"
    if not isinstance(raw, dict) or raw.get("schema_version") != 1:
        return {"schema_version": 1, "skills": {}}, "invalid metadata schema"
    skills = raw.get("skills")
    if not isinstance(skills, dict):
        return {"schema_version": 1, "skills": {}}, "invalid metadata skills"
    return {"schema_version": 1, "skills": skills}, ""


def _redacted_binding(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    return {
        "environment": str(raw.get("environment") or ""),
        "env_key": str(raw.get("env_key") or ""),
        "credential_key": str(raw.get("credential_key") or ""),
        "status": str(raw.get("status") or "active"),
        "created_at": str(raw.get("created_at") or ""),
        "updated_at": str(raw.get("updated_at") or ""),
        "last_used_at": raw.get("last_used_at"),
    }


def _derived_bindings(values: dict[str, str]) -> list[dict[str, Any]]:
    now = store.now_iso()
    return [
        {
            "environment": "",
            "env_key": key,
            "credential_key": key,
            "status": "active",
            "created_at": now,
            "updated_at": now,
            "last_used_at": None,
        }
        for key in sorted(values)
    ]


def credential_bindings(skill: str) -> list[dict[str, Any]]:
    """Return redacted bindings for a skill (derived from legacy .env if needed)."""
    name = str(skill or "").strip()
    if not store.NAME_RE.match(name):
        return []
    meta, error = _load_metadata()
    if error:
        return []
    entry = (meta.get("skills") or {}).get(name)
    if isinstance(entry, dict) and isinstance(entry.get("bindings"), list):
        return [
            item
            for item in (_redacted_binding(raw) for raw in entry["bindings"])
            if item is not None
        ]
    return _derived_bindings(store.read_secrets_file(name))


def _binding_candidates(
    bindings: list[Any], environment: str, env_key: str
) -> list[Any]:
    exact = [
        item
        for item in bindings
        if isinstance(item, dict)
        and str(item.get("env_key") or "") == env_key
        and str(item.get("environment") or "") == environment
    ]
    if exact:
        return exact
    return [
        item
        for item in bindings
        if isinstance(item, dict)
        and str(item.get("env_key") or "") == env_key
        and str(item.get("environment") or "") == ""
    ]


def _resolve_for_names(
    skill: str,
    environment: str,
    env_names: list[str] | tuple[str, ...],
) -> tuple[dict[str, str], dict[str, str]]:
    meta, error = _load_metadata()
    values = store.read_secrets_file(skill)
    if error:
        return {}, {str(name): "invalid" for name in env_names}
    entry = (meta.get("skills") or {}).get(skill)
    if isinstance(entry, dict) and isinstance(entry.get("bindings"), list):
        bindings: list[Any] = list(entry["bindings"])
    else:
        bindings = _derived_bindings(values)
    resolved: dict[str, str] = {}
    statuses: dict[str, str] = {}
    for raw_name in env_names:
        env_key = str(raw_name)
        if not store.ENV_NAME_RE.match(env_key):
            statuses[env_key] = "invalid"
            continue
        candidates = _binding_candidates(bindings, environment, env_key)
        if not candidates:
            host = os.environ.get(env_key)
            if host:
                resolved[env_key] = host
                statuses[env_key] = "configured"
            elif env_key in values and values[env_key]:
                resolved[env_key] = values[env_key]
                statuses[env_key] = "configured"
            else:
                statuses[env_key] = "missing"
            continue
        invalid = False
        for item in candidates:
            if not isinstance(item, dict):
                invalid = True
                break
            credential_key = str(item.get("credential_key") or "")
            status_value = str(item.get("status") or "active")
            if (
                not store.ENV_NAME_RE.match(credential_key)
                or status_value not in ("active", "disabled")
            ):
                invalid = True
                break
        if invalid:
            statuses[env_key] = "invalid"
            continue
        active = [
            item for item in candidates if str(item.get("status") or "active") == "active"
        ]
        if not active:
            statuses[env_key] = "disabled"
            continue
        credential_keys = {
            str(item.get("credential_key") or "") for item in active
        }
        if len(credential_keys) != 1:
            statuses[env_key] = "conflict"
            continue
        credential_key = next(iter(credential_keys))
        host = os.environ.get(env_key)
        if host:
            resolved[env_key] = host
            statuses[env_key] = "configured"
        elif credential_key in values and values[credential_key]:
            resolved[env_key] = values[credential_key]
            statuses[env_key] = "configured"
        else:
            statuses[env_key] = "missing"
    return resolved, statuses


def resolve_skill_env(
    skill: str,
    environment: str,
    env_names: list[str] | tuple[str, ...],
) -> tuple[dict[str, str], dict[str, str]]:
    """Resolve selected-environment values and per-key status (no side effects)."""
    return _resolve_for_names(skill, str(environment or ""), env_names)


def skill_env_status(
    skill: str,
    environment: str,
    env_names: list[str] | tuple[str, ...],
) -> dict[str, str]:
    _values, statuses = _resolve_for_names(
        skill, str(environment or ""), env_names
    )
    return statuses


def skill_env_state(
    skill: str,
    groups: list[dict[str, Any]],
) -> tuple[list[str], dict[str, dict[str, str]], list[dict[str, Any]]]:
    """Return (missing_env, env_status_by_group, redacted_bindings)."""
    missing: list[str] = []
    env_status: dict[str, dict[str, str]] = {}
    for group in groups:
        if not isinstance(group, dict):
            continue
        group_id = str(group.get("id") or "default")
        environment = "" if group_id == "default" else group_id
        names = [
            str(item)
            for item in (group.get("names") if isinstance(group.get("names"), list) else [])
            if str(item).strip()
        ]
        statuses = skill_env_status(skill, environment, names)
        env_status[group_id] = statuses
        for name in names:
            if statuses.get(name) != "configured" and name not in missing:
                missing.append(name)
    return missing, env_status, credential_bindings(skill)


def _named_items(
    raw: Any,
    field: str,
) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if isinstance(raw, dict):
        converted: list[dict[str, Any]] = []
        for key, value in raw.items():
            entry = {"environment": None, "env_key": key}
            if field == "set":
                entry["value"] = value
            converted.append(entry)
        raw = converted
    if not isinstance(raw, list):
        raise ValueError(f"{field} must be a list or object")
    items: list[dict[str, Any]] = []
    for index, item in enumerate(raw):
        if isinstance(item, str):
            items.append({"environment": None, "env_key": item})
            continue
        if not isinstance(item, dict):
            raise ValueError(f"{field}[{index}] must be a string or object")
        unknown = sorted(
            set(item)
            - {"environment", "env_key", "credential_key", "value"}
        )
        if unknown:
            raise ValueError(
                f"{field}[{index}] has unknown field(s): {', '.join(unknown)}"
            )
        environment_raw = item.get("environment")
        environment: str | None = (
            None if environment_raw is None else _validate_environment(environment_raw)
        )
        env_key = _validate_env_key(item.get("env_key"), f"{field}[{index}].env_key")
        entry: dict[str, Any] = {
            "environment": environment,
            "env_key": env_key,
        }
        if "credential_key" in item and item.get("credential_key") is not None:
            entry["credential_key"] = _validate_env_key(
                item.get("credential_key"), f"{field}[{index}].credential_key"
            )
        if "value" in item:
            entry["value"] = item.get("value")
        items.append(entry)
    return items


def _parse_updates(
    updates: Any,
) -> tuple[str | None, list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    if not isinstance(updates, dict) or not updates:
        raise ValueError("no environment variables provided")
    structured = bool(set(updates) & set(_FLAT_KEYS)) and all(
        key in _FLAT_KEYS for key in updates
    )
    if structured and any(isinstance(updates.get(key), dict) for key in ("set", "remove", "disable", "enable")):
        structured = True
    if not structured:
        entries: list[dict[str, Any]] = []
        for key, raw in updates.items():
            env_key = _validate_env_key(key)
            value = _validate_value(raw, env_key)
            entries.append(
                {
                    "environment": "",
                    "env_key": env_key,
                    "credential_key": env_key,
                    "value": value,
                }
            )
        return "", entries, [], [], []
    set_items = _named_items(updates.get("set"), "set")
    remove_items = _named_items(updates.get("remove"), "remove")
    disable_items = _named_items(updates.get("disable"), "disable")
    enable_items = _named_items(updates.get("enable"), "enable")
    set_entries: list[dict[str, Any]] = []
    for item in set_items:
        environment = item.get("environment")
        environment = "" if environment is None else str(environment)
        env_key = str(item["env_key"])
        credential_key = str(item.get("credential_key") or env_key)
        if "value" not in item:
            raise ValueError(f"set entry for {env_key} requires value")
        value = _validate_value(item.get("value"), env_key)
        set_entries.append(
            {
                "environment": environment,
                "env_key": env_key,
                "credential_key": credential_key,
                "value": value,
            }
        )
    return None, set_entries, remove_items, disable_items, enable_items


def _atomic_write(path: Path, data: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    temp.write_text(data, encoding="utf-8")
    try:
        os.chmod(temp, 0o600)
    except OSError:
        pass
    os.replace(temp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _rewrite_lines(
    existing_text: str,
    updates: dict[str, str | None],
) -> list[str]:
    lines: list[str] = []
    handled: set[str] = set()
    for raw_line in existing_text.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            lines.append(raw_line)
            continue
        key = stripped.split("=", 1)[0].strip()
        if key not in updates:
            lines.append(raw_line)
            continue
        if key in handled:
            continue
        handled.add(key)
        value = updates.get(key)
        if value is not None:
            lines.append(f"{key}={value}")
    for key in sorted(updates):
        value = updates.get(key)
        if value is not None and key not in handled:
            lines.append(f"{key}={value}")
    return lines


def _metadata_document(
    raw_meta: dict[str, Any],
    skill: str,
    bindings: list[dict[str, Any]],
    *,
    updated_at: str,
) -> dict[str, Any]:
    skills = dict(raw_meta.get("skills") or {})
    if bindings:
        skills[skill] = {"bindings": bindings, "updated_at": updated_at}
    else:
        skills.pop(skill, None)
    return {"schema_version": 1, "skills": skills}


def save_skill_env(skill: str, updates: dict[str, Any]) -> dict[str, Any]:
    """Atomically upsert/remove/disable/enable credential bindings for one Skill."""
    name = str(skill or "").strip()
    if not store.NAME_RE.match(name):
        return store.blocked(
            "skill.name-invalid",
            f"invalid skill name: {skill!r}",
            diagnostics=[store.diag("skill.name-invalid", f"invalid skill name: {skill!r}")],
        )
    try:
        if not isinstance(updates, dict) or not updates:
            raise ValueError("no environment variables provided")
        if len(updates) > 128:
            raise ValueError("too many environment variables in one update")
        _structured, set_entries, remove_items, disable_items, enable_items = _parse_updates(updates)
    except ValueError as exc:
        return store.blocked(
            "skill.env-invalid",
            str(exc),
            diagnostics=[store.diag("skill.env-invalid", str(exc))],
            data={"skill": name, "diagnostics": [store.diag("skill.env-invalid", str(exc))]},
        )
    meta_path = _meta_path()
    value_path = store.global_secrets_path(name)
    for path in (meta_path, value_path):
        for parent in (path.parent,):
            if parent.exists() and is_path_link(parent):
                return store.blocked(
                    "skill.env-invalid",
                    "global credential path cannot be a symlink",
                )
        if path.exists() and (is_path_link(path) or not path.is_file()):
            return store.blocked(
                "skill.env-invalid",
                "skill credential path is not a regular file",
            )
    raw_meta, meta_error = _load_metadata()
    if meta_error:
        return store.blocked("skill.env-invalid", meta_error)
    existing_values = store.read_secrets_file(name)
    entry = (raw_meta.get("skills") or {}).get(name)
    if isinstance(entry, dict) and isinstance(entry.get("bindings"), list):
        bindings: list[dict[str, Any]] = [
            dict(item) for item in entry["bindings"] if isinstance(item, dict)
        ]
        had_meta = True
    else:
        bindings = _derived_bindings(existing_values)
        had_meta = False
    now = store.now_iso()
    old_meta_text = meta_path.read_text(encoding="utf-8") if meta_path.is_file() else ""
    old_value_text = value_path.read_text(encoding="utf-8") if value_path.is_file() else ""
    value_updates: dict[str, str | None] = {}
    updated_keys: set[str] = set()
    removed_keys: set[str] = set()
    disabled_keys: set[str] = set()
    enabled_keys: set[str] = set()
    touched_bindings = False
    if disable_items or enable_items:
        for items, target_status in ((disable_items, "disabled"), (enable_items, "active")):
            for item in items:
                environment = item.get("environment")
                env_key = str(item["env_key"])
                credential_key = item.get("credential_key")
                matched = []
                for index, binding in enumerate(bindings):
                    if str(binding.get("env_key") or "") != env_key:
                        continue
                    binding_env = str(binding.get("environment") or "")
                    if environment is not None and binding_env != str(environment):
                        continue
                    if credential_key and str(binding.get("credential_key") or "") != credential_key:
                        continue
                    matched.append(index)
                if not matched:
                    message = f"credential binding not found for {env_key}"
                    return store.blocked(
                        "skill.env-invalid",
                        message,
                        diagnostics=[store.diag("skill.env-invalid", message)],
                    )
                for index in matched:
                    bindings[index]["status"] = target_status
                    bindings[index]["updated_at"] = now
                touched_bindings = True
                if target_status == "disabled":
                    disabled_keys.add(env_key)
                else:
                    enabled_keys.add(env_key)
    for item in remove_items:
        environment = item.get("environment")
        env_key = str(item["env_key"])
        credential_key = item.get("credential_key")
        kept: list[dict[str, Any]] = []
        removed_creds: set[str] = set()
        for binding in bindings:
            matches = str(binding.get("env_key") or "") == env_key
            if environment is not None:
                matches = matches and str(binding.get("environment") or "") == str(environment)
            if credential_key:
                matches = matches and str(binding.get("credential_key") or "") == credential_key
            if matches:
                removed_creds.add(str(binding.get("credential_key") or ""))
            else:
                kept.append(binding)
        bindings = kept
        touched_bindings = True
        removed_keys.add(env_key)
        for cred in removed_creds:
            if cred and not any(str(b.get("credential_key") or "") == cred for b in bindings):
                value_updates[cred] = None
    for item in set_entries:
        environment = str(item.get("environment") or "")
        env_key = str(item["env_key"])
        credential_key = str(item["credential_key"])
        value = item.get("value")
        matched = [
            binding
            for binding in bindings
            if str(binding.get("env_key") or "") == env_key
            and str(binding.get("environment") or "") == environment
        ]
        bindings = [
            binding
            for binding in bindings
            if not (
                str(binding.get("env_key") or "") == env_key
                and str(binding.get("environment") or "") == environment
            )
        ]
        old_creds = {
            str(binding.get("credential_key") or "")
            for binding in matched
            if binding.get("credential_key")
        }
        touched_bindings = True
        if value is None:
            removed_keys.add(env_key)
            for cred in old_creds:
                if cred and not any(str(b.get("credential_key") or "") == cred for b in bindings):
                    value_updates[cred] = None
            continue
        previous = matched[0] if matched else {}
        bindings.append(
            {
                "environment": environment,
                "env_key": env_key,
                "credential_key": credential_key,
                "status": "active",
                "created_at": str(previous.get("created_at") or now),
                "updated_at": now,
                "last_used_at": previous.get("last_used_at"),
            }
        )
        value_updates[credential_key] = str(value)
        updated_keys.add(credential_key)
        for cred in old_creds:
            if (
                cred
                and cred != credential_key
                and not any(str(b.get("credential_key") or "") == cred for b in bindings)
            ):
                value_updates[cred] = None
    if len(bindings) > _MAX_BINDINGS:
        message = "too many credential bindings for one skill"
        return store.blocked(
            "skill.env-invalid",
            message,
            diagnostics=[store.diag("skill.env-invalid", message)],
        )
    if not value_updates and not touched_bindings and had_meta:
        return store.ok(
            skill=name,
            configured=sorted(existing_values),
            updated=[],
            removed=[],
            disabled=sorted(disabled_keys),
            enabled=sorted(enabled_keys),
            bindings=credential_bindings(name),
        )
    try:
        if value_updates:
            lines = _rewrite_lines(old_value_text, value_updates)
            if not lines or all(not line.strip() for line in lines):
                if value_path.exists():
                    value_path.unlink(missing_ok=True)
            else:
                data = "\n".join(lines).rstrip("\n") + "\n"
                _atomic_write(value_path, data)
        meta_doc = _metadata_document(
            raw_meta, name, bindings, updated_at=now
        )
        if not meta_doc["skills"] and not meta_path.exists():
            pass
        else:
            _atomic_write(
                meta_path,
                json.dumps(meta_doc, ensure_ascii=False, indent=2, sort_keys=True)
                + "\n",
            )
    except OSError as exc:
        # Best-effort rollback of both files to their previous content.
        try:
            if old_value_text:
                _atomic_write(value_path, old_value_text)
            elif value_path.exists():
                value_path.unlink(missing_ok=True)
        except OSError:
            pass
        try:
            if old_meta_text:
                _atomic_write(meta_path, old_meta_text)
            elif meta_path.exists():
                meta_path.unlink(missing_ok=True)
        except OSError:
            pass
        message = f"cannot write skill credentials: {exc}"
        return store.blocked(
            "skill.env-invalid",
            message,
            diagnostics=[store.diag("skill.env-invalid", message)],
        )
    merged_values = store.read_secrets_file(name)
    return store.ok(
        skill=name,
        configured=sorted(merged_values),
        updated=sorted(updated_keys),
        removed=sorted(removed_keys),
        disabled=sorted(disabled_keys),
        enabled=sorted(enabled_keys),
        bindings=credential_bindings(name),
    )


def touch_skill_credentials(
    skill: str,
    environment: str,
    env_keys: list[str] | tuple[str, ...],
) -> bool:
    """Best-effort update of last_used_at for resolved bindings."""
    name = str(skill or "").strip()
    if not store.NAME_RE.match(name):
        return False
    meta, error = _load_metadata()
    if error:
        return False
    entry = (meta.get("skills") or {}).get(name)
    if isinstance(entry, dict) and isinstance(entry.get("bindings"), list):
        bindings = [dict(item) for item in entry["bindings"] if isinstance(item, dict)]
    else:
        bindings = _derived_bindings(store.read_secrets_file(name))
    now = store.now_iso()
    touched = False
    for binding in bindings:
        if str(binding.get("env_key") or "") not in {str(item) for item in env_keys}:
            continue
        binding_env = str(binding.get("environment") or "")
        if binding_env not in ("", str(environment or "")):
            continue
        if str(binding.get("status") or "active") != "active":
            continue
        binding["last_used_at"] = now
        touched = True
    if not touched:
        return False
    meta_doc = _metadata_document(meta, name, bindings, updated_at=now)
    try:
        if meta_doc["skills"] or _meta_path().exists():
            _atomic_write(
                _meta_path(),
                json.dumps(meta_doc, ensure_ascii=False, indent=2, sort_keys=True)
                + "\n",
            )
        return True
    except OSError:
        return False


__all__ = [
    "credential_bindings",
    "resolve_skill_env",
    "save_skill_env",
    "skill_env_state",
    "skill_env_status",
    "touch_skill_credentials",
]
