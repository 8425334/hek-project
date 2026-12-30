"""Deterministic ``skill-risk.v1`` summaries for Skill drafts/packages.

The summary is a redacted, user-facing view over already-validated pack data:
it never includes credential values or full file contents and never executes
scripts.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from . import store

_URL_RE = re.compile(r"https?://[^\s'\"]+", re.IGNORECASE)
_DEPENDENCY_COMMAND_RE = re.compile(
    r"\b(?:npm|pnpm|yarn|pip|pip3|uv|curl|wget|go|apt|brew)\s+(?:install|add|get|download)\b",
    re.IGNORECASE,
)


def env_groups(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    """Return runtime-effective variable groups grouped by environment."""
    safety = manifest.get("safety") if isinstance(manifest.get("safety"), dict) else {}
    if safety:
        environments = safety.get("environments") if isinstance(safety.get("environments"), dict) else {}
        by_env: dict[str, list[str]] = {}
        for script in safety.get("scripts") or []:
            if not isinstance(script, dict):
                continue
            env_required = script.get("env_required") if isinstance(script.get("env_required"), dict) else {}
            for env_id, names in env_required.items():
                if not isinstance(names, list):
                    continue
                bucket = by_env.setdefault(str(env_id), [])
                for name in names:
                    text = str(name)
                    if text and text not in bucket:
                        bucket.append(text)
        groups: list[dict[str, Any]] = []
        for env_id in sorted(by_env):
            names = by_env[env_id]
            if not names:
                continue
            meta = environments.get(env_id) if isinstance(environments.get(env_id), dict) else {}
            groups.append(
                {
                    "id": env_id,
                    "level": str(meta.get("level") or ""),
                    "names": list(names),
                }
            )
        return groups
    names: list[str] = []
    for script in manifest.get("scripts") or []:
        if not isinstance(script, dict):
            continue
        for name in script.get("env_required") or []:
            text = str(name)
            if text and text not in names:
                names.append(text)
    if names:
        return [{"id": "default", "level": "", "names": names}]
    return []


def skill_revision(
    manifest: dict[str, Any],
    files: dict[str, Any],
    *,
    description: str | None = None,
) -> str:
    """Deterministic package revision including metadata and file content hashes.

    Enable/disable state and disabled_actions are intentionally excluded.
    """
    file_hashes: dict[str, str] = {}
    for relative in sorted(files):
        raw = files[relative]
        data = bytes(raw) if isinstance(raw, (bytes, bytearray)) else str(raw).encode("utf-8")
        file_hashes[str(relative)] = hashlib.sha256(data).hexdigest()
    payload = {
        "name": str(manifest.get("name") or ""),
        "description": str(
            manifest.get("description") if description is None else description
        ),
        "version": str(manifest.get("version") or ""),
        "entry": str(manifest.get("entry") or "SKILL.md"),
        "files": file_hashes,
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def build_risk_summary(
    manifest: dict[str, Any],
    files: dict[str, bytes],
    *,
    source_type: str = "draft",
    diagnostics: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    scripts = [item for item in manifest.get("scripts") or [] if isinstance(item, dict)]
    read_count = sum(1 for item in scripts if str(item.get("risk") or "read") != "write")
    write_count = len(scripts) - read_count
    contains_external = False
    contains_dependency = False
    for raw in files.values():
        text = raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
        if _URL_RE.search(text):
            contains_external = True
        if _DEPENDENCY_COMMAND_RE.search(text):
            contains_dependency = True
        if contains_external and contains_dependency:
            break
    groups = env_groups(manifest)
    declared_keys: list[str] = []
    for group in groups:
        for name in group.get("names") or []:
            text = str(name)
            if text and text not in declared_keys:
                declared_keys.append(text)
    safety = manifest.get("safety") if isinstance(manifest.get("safety"), dict) else {}
    production_governed = any(
        isinstance(env, dict) and str(env.get("level") or "").lower() == "production"
        for env in (safety.get("environments") or {}).values()
    ) if safety else False
    warnings: list[str] = []
    static_count = 0
    for item in diagnostics or []:
        if not isinstance(item, dict):
            continue
        if item.get("code") == "skill.static-risk":
            static_count += 1
        message = str(item.get("message") or "").strip()
        if message and len(warnings) < 50:
            warnings.append(message[:500])
    requires_explicit = bool(
        production_governed
        or scripts
        or write_count > 0
        or contains_external
        or contains_dependency
        or static_count > 0
    )
    digest = str(manifest.get("digest") or store.pack_digest(files))
    return {
        "schema_version": 1,
        "content_digest": digest,
        "source_type": str(source_type if source_type in ("draft", "import", "update") else "draft"),
        "files_count": len(files),
        "scripts_count": len(scripts),
        "script_risks": {"read": read_count, "write": write_count},
        "contains_scripts": bool(scripts),
        "contains_external_references": bool(contains_external),
        "contains_dependency_download_commands": bool(contains_dependency),
        "requires_environment_variables": bool(declared_keys),
        "declared_environment_keys": sorted(declared_keys),
        "environment_groups": groups,
        "production_governed": bool(production_governed),
        "static_risk_count": static_count,
        "requires_explicit_approval": requires_explicit,
        "warnings": warnings,
    }


__all__ = ["build_risk_summary", "env_groups", "skill_revision"]
