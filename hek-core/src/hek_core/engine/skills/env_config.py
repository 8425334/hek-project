"""Low-code management of per-skill global secret environment variables.

Values are written to ``<HEK_GLOBAL_DIR>/secrets/<skill>.env`` as simple
``KEY=VALUE`` lines (never into the project or Skill pack).  Values are never
returned to callers; Desktop only receives names/configured status elsewhere.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Any

from ...kernel.paths import is_path_link
from . import store


def _validate_updates(skill: str, updates: Any) -> tuple[str, dict[str, str | None], list[dict[str, Any]]]:
    name = str(skill or "").strip()
    if not store.NAME_RE.match(name):
        return "", {}, [store.diag("skill.name-invalid", f"invalid skill name: {skill!r}")]
    if not isinstance(updates, dict) or not updates:
        return name, {}, [store.diag("skill.env-invalid", "no environment variables provided")]
    cleaned: dict[str, str | None] = {}
    diagnostics: list[dict[str, Any]] = []
    if len(updates) > 128:
        return name, {}, [store.diag("skill.env-invalid", "too many environment variables in one update")]
    for key, raw in updates.items():
        if not isinstance(key, str) or not store.ENV_NAME_RE.match(key):
            diagnostics.append(
                store.diag("skill.env-invalid", f"invalid environment variable name: {key!r}")
            )
            continue
        if raw is None:
            cleaned[key] = None
            continue
        if not isinstance(raw, str):
            diagnostics.append(
                store.diag("skill.env-invalid", f"value for {key} must be a string")
            )
            continue
        if "\n" in raw or "\r" in raw or "\x00" in raw:
            diagnostics.append(
                store.diag("skill.env-invalid", f"value for {key} must be a single line")
            )
            continue
        value = raw.strip()
        if len(value) > store.MAX_SECRET_VALUE_LENGTH:
            diagnostics.append(
                store.diag(
                    "skill.env-invalid",
                    f"value for {key} exceeds {store.MAX_SECRET_VALUE_LENGTH} characters",
                )
            )
            continue
        cleaned[key] = value or None
    if diagnostics:
        return name, {}, diagnostics
    return name, cleaned, []


def _rewrite_lines(existing_text: str, updates: dict[str, str | None], existing_keys: set[str]) -> list[str]:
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
        if value is not None and key not in handled and key not in existing_keys:
            lines.append(f"{key}={value}")
    return lines


def save_skill_env(skill: str, updates: dict[str, Any]) -> dict[str, Any]:
    """Atomically upsert/remove secret values for one Skill.

    ``updates`` maps environment variable names to values; an empty string or
    ``None`` removes the key.  Existing unrelated keys/comments are preserved.
    """
    name, cleaned_updates, diagnostics = _validate_updates(skill, updates)
    if diagnostics:
        first = diagnostics[0]
        return store.blocked(
            str(first.get("code") or "skill.env-invalid"),
            str(first.get("message") or "invalid skill environment configuration"),
            diagnostics=diagnostics,
            data={"skill": name, "diagnostics": diagnostics},
        )
    path = store.global_secrets_path(name)
    parent = path.parent
    try:
        if parent.exists() and is_path_link(parent):
            return store.blocked("skill.env-invalid", "global secrets directory cannot be a symlink")
        if path.exists() and (is_path_link(path) or not path.is_file()):
            return store.blocked("skill.env-invalid", "skill secrets path is not a regular file")
        parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return store.blocked("skill.env-invalid", f"cannot prepare secrets directory: {exc}")
    existing = store.read_secrets_file(name)
    existing_text = ""
    if path.is_file():
        try:
            existing_text = path.read_text(encoding="utf-8")
        except OSError as exc:
            return store.blocked("skill.env-invalid", f"cannot read existing secrets file: {exc}")
    lines = _rewrite_lines(existing_text, cleaned_updates, set(existing))
    merged = dict(existing)
    for key, value in cleaned_updates.items():
        if value is None:
            merged.pop(key, None)
        else:
            merged[key] = value
    try:
        if not lines or all(not line.strip() for line in lines):
            path.unlink(missing_ok=True)
        else:
            data = "\n".join(lines).rstrip("\n") + "\n"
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
    except OSError as exc:
        return store.blocked("skill.env-invalid", f"cannot write skill secrets file: {exc}")
    return store.ok(
        skill=name,
        configured=sorted(merged),
        updated=sorted(key for key, value in cleaned_updates.items() if value is not None),
        removed=sorted(key for key, value in cleaned_updates.items() if value is None),
    )


__all__ = ["save_skill_env"]
