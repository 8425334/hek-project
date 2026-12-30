"""MCP resources exposed by HEK (read-only guidance documents and hosted Skills)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..engine.onboarding.engineering_skill import (
    ENGINEERING_SKILL_SUB_URI_PREFIX,
    ENGINEERING_SKILL_URI,
    engineering_skill_files,
    resolve_engineering_skill_path,
)
from ..engine.onboarding.guide import render_guide

GUIDE_URI = "hek://guide/onboarding"
SKILL_URI = ENGINEERING_SKILL_URI
SKILL_URI_PREFIX = "hek://skill/"


class ResourceNotFound(LookupError):
    """The requested MCP resource URI is not served by HEK."""


def _mime_type(relative: str) -> str:
    suffix = Path(relative).suffix.lower()
    if suffix == ".md":
        return "text/markdown"
    if suffix in (".yaml", ".yml"):
        return "text/yaml"
    if suffix == ".json":
        return "application/json"
    if suffix == ".py":
        return "text/x-python"
    return "text/plain"


def _resource_description(relative: str) -> str:
    if relative == "SKILL.md":
        return "HEK engineering Skill entry (SDD workflow, gates, evidence and review rules)."
    if relative == "manifest.yaml":
        return "HEK engineering Skill manifest and version."
    if relative.startswith("profiles/"):
        return f"HEK engineering Skill mode profile: {Path(relative).stem}."
    if relative.startswith("references/"):
        return f"HEK engineering Skill reference: {Path(relative).stem}."
    return f"HEK engineering Skill asset: {relative}."


def _skill_resource(relative: str) -> dict[str, Any]:
    uri = SKILL_URI if relative == "SKILL.md" else f"{ENGINEERING_SKILL_SUB_URI_PREFIX}{relative}"
    return {
        "uri": uri,
        "name": f"HEK engineering Skill: {relative}",
        "description": _resource_description(relative),
        "mimeType": _mime_type(relative),
    }


def _generic_skill_resource(name: str, relative: str) -> dict[str, Any]:
    uri = f"{SKILL_URI_PREFIX}{name}" if relative == "SKILL.md" else f"{SKILL_URI_PREFIX}{name}/{relative}"
    if relative == "SKILL.md":
        description = f"HEK Skill entry: {name}."
    elif relative == "manifest.yaml":
        description = f"HEK Skill manifest: {name}."
    else:
        description = f"HEK Skill asset: {name}/{relative}."
    return {
        "uri": uri,
        "name": f"HEK skill {name}: {relative}",
        "description": description,
        "mimeType": _mime_type(relative),
    }


def _extra_skill_resources() -> list[dict[str, Any]]:
    """Built-in and global effective Skills plus project-scoped ones for cwd."""
    try:
        from ..engine.skills import catalog

        records, _diagnostics, _disabled = catalog.resolve_records(Path.cwd())
    except Exception:  # noqa: BLE001 - resource listing must stay available
        return []
    resources: list[dict[str, Any]] = []
    for name in sorted(records):
        if name == "engineering":
            continue
        files = records[name].get("files") or {}
        for relative in sorted(files):
            resources.append(_generic_skill_resource(name, relative))
    return resources


def list_resources() -> list[dict[str, Any]]:
    resources: list[dict[str, Any]] = [
        {
            "uri": GUIDE_URI,
            "name": "HEK onboarding guide",
            "description": "Global agent onboarding guide: install verification, placeholder rules and the onboarding state machine.",
            "mimeType": "text/markdown",
        }
    ]
    resources.extend(_skill_resource(relative) for relative in sorted(engineering_skill_files()))
    resources.extend(_extra_skill_resources())
    return resources


def read_resource(uri: str) -> dict[str, Any]:
    """Return an MCP ``resources/read`` result for a known URI."""
    if uri == GUIDE_URI:
        text = render_guide()
        mime = "text/markdown"
    elif uri == SKILL_URI or uri.startswith(ENGINEERING_SKILL_SUB_URI_PREFIX):
        relative = resolve_engineering_skill_path(uri)
        if relative is None:
            raise ResourceNotFound(f"unknown resource: {uri}")
        text = engineering_skill_files()[relative].decode("utf-8", errors="replace")
        mime = _mime_type(relative)
    elif isinstance(uri, str) and uri.startswith(SKILL_URI_PREFIX):
        rest = uri[len(SKILL_URI_PREFIX) :]
        if not rest:
            raise ResourceNotFound(f"unknown resource: {uri}")
        if "/" in rest:
            name, relative = rest.split("/", 1)
        else:
            name, relative = rest, "SKILL.md"
        if not name or not relative:
            raise ResourceNotFound(f"unknown resource: {uri}")
        try:
            from ..engine.skills import catalog

            result = catalog.read_skill_file(Path.cwd(), name, relative)
        except Exception:  # noqa: BLE001 - treat resolution failures as unknown resources
            raise ResourceNotFound(f"unknown resource: {uri}") from None
        if result.get("status") != "ok":
            raise ResourceNotFound(f"unknown resource: {uri}")
        text = str(result.get("content") or "")
        mime = _mime_type(str(result.get("path") or relative))
    else:
        raise ResourceNotFound(f"unknown resource: {uri}")
    return {"contents": [{"uri": uri, "mimeType": mime, "text": text}]}


__all__ = [
    "GUIDE_URI",
    "SKILL_URI",
    "ResourceNotFound",
    "list_resources",
    "read_resource",
]
