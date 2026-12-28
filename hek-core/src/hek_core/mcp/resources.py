"""MCP resources exposed by HEK (read-only guidance documents and the Core-hosted Skill)."""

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


class ResourceNotFound(LookupError):
    """The requested MCP resource URI is not served by HEK."""


def _mime_type(relative: str) -> str:
    return "text/markdown" if relative.endswith(".md") else "text/yaml"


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
