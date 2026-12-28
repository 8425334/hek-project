"""OpenSpec native Skill registration, OpenSpec schema assets and legacy Skill cleanup.

HEK Core hosts the engineering Skill through the HEK MCP server; nothing is
copied into project Skill roots for it. Agent runtimes still discover the
native OpenSpec ``openspec-*`` Skills from their project-level Skill roots
(``.claude/skills`` for Claude Code, ``.agents/skills`` for Codex, ...), so
this module keeps those platform copies and the bundled OpenSpec
``harness-engineering`` schema deterministic. It also detects retired
``engineering`` Skill copies left in project Skill roots so onboarding,
upgrade, repair and migration plans can remove them.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from ...adapters.agents.registry import AGENTS, AgentSpec, find_agent
from ...config import assets_root

OPENSPEC_SCHEMA_REL = "openspec/schemas/harness-engineering"
OPENSPEC_SCHEMA_NAME = "harness-engineering"
OPENSPEC_QUICK_SCHEMA_NAME = "harness-quick"
OPENSPEC_SCHEMA_NAMES = (OPENSPEC_SCHEMA_NAME, OPENSPEC_QUICK_SCHEMA_NAME)
OPENSPEC_SKILL_NAMES: tuple[str, ...] = (
    "openspec-explore",
    "openspec-propose",
    "openspec-apply-change",
    "openspec-update-change",
    "openspec-verify-change",
    "openspec-sync-specs",
    "openspec-archive-change",
)
OPENSPEC_COMMAND_FILES: tuple[str, ...] = (
    "apply.md",
    "archive.md",
    "explore.md",
    "propose.md",
    "sync.md",
    "update.md",
    "verify.md",
)


def _asset_tree(source: Path) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    if not source.is_dir():
        return files
    for path in sorted(source.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        if "__pycache__" in path.parts:
            continue
        files[path.relative_to(source).as_posix()] = path.read_bytes()
    return files


def openspec_schema_files() -> dict[str, bytes]:
    """Return bundled OpenSpec schema files (harness-engineering + harness-quick)."""
    files: dict[str, bytes] = {}
    for schema_name in OPENSPEC_SCHEMA_NAMES:
        source = assets_root() / "openspec" / "schema" / schema_name
        base = f"openspec/schemas/{schema_name}"
        for relative, data in _asset_tree(source).items():
            files[f"{base}/{relative}"] = data
    return files


def _openspec_skill_assets() -> dict[str, bytes]:
    return _asset_tree(assets_root() / "openspec" / "platform" / "skills")


def _openspec_command_assets() -> dict[str, bytes]:
    return _asset_tree(assets_root() / "openspec" / "platform" / "commands" / "opsx")


def platform_skill_files(agent: str | AgentSpec | None) -> dict[str, bytes]:
    """Return project-relative OpenSpec Skill files a given agent runtime can discover."""
    spec = agent if isinstance(agent, AgentSpec) else find_agent(agent)
    if spec is None or not spec.skill_root:
        return {}
    skill_root = spec.skill_root.rstrip("/")
    files: dict[str, bytes] = {}
    openspec_skills = _openspec_skill_assets()
    for name in OPENSPEC_SKILL_NAMES:
        data = openspec_skills.get(f"{name}/SKILL.md")
        if data is not None:
            files[f"{skill_root}/{name}/SKILL.md"] = data
    command_root = (spec.command_root or "").rstrip("/")
    if command_root:
        for name in OPENSPEC_COMMAND_FILES:
            data = _openspec_command_assets().get(name)
            if data is not None:
                files[f"{command_root}/{name}"] = data
    return files


def legacy_engineering_skill_dirs(root: Path | str) -> list[str]:
    """Return project-relative retired ``engineering`` Skill dirs in known Skill roots."""
    root = Path(root)
    found: list[str] = []
    for spec in AGENTS:
        if not spec.skill_root:
            continue
        relative = f"{spec.skill_root.rstrip('/')}/engineering"
        if relative in found:
            continue
        target = root / relative
        if target.exists() or target.is_symlink():
            found.append(relative)
    return found


def inspect_platform_skills(root: Path | str, agent: str | AgentSpec | None) -> dict[str, Any]:
    """Compare expected OpenSpec platform Skill files with the project copies."""
    root = Path(root)
    spec = agent if isinstance(agent, AgentSpec) else find_agent(agent)
    expected = platform_skill_files(spec)
    if spec is None or not spec.skill_root or not expected:
        return {
            "applicable": False,
            "agent": spec.id if spec else None,
            "skill_root": spec.skill_root if spec else None,
            "current": True,
            "present": True,
            "missing": [],
            "stale": [],
            "missing_count": 0,
            "stale_count": 0,
            "file_count": 0,
        }
    missing: list[str] = []
    stale: list[str] = []
    for relative, data in sorted(expected.items()):
        path = root / relative
        try:
            if not path.is_file():
                missing.append(relative)
            elif path.read_bytes() != data:
                stale.append(relative)
        except OSError:
            missing.append(relative)
    return {
        "applicable": True,
        "agent": spec.id,
        "skill_root": spec.skill_root,
        "current": not missing and not stale,
        "present": not missing,
        "missing": missing[:10],
        "stale": stale[:10],
        "missing_count": len(missing),
        "stale_count": len(stale),
        "file_count": len(expected),
    }


def inspect_openspec_schema(root: Path | str) -> dict[str, Any]:
    """Compare the bundled harness-engineering OpenSpec schema with the project."""
    root = Path(root)
    expected = openspec_schema_files()
    missing: list[str] = []
    stale: list[str] = []
    for relative, data in sorted(expected.items()):
        path = root / relative
        try:
            if not path.is_file():
                missing.append(relative)
            elif path.read_bytes() != data:
                stale.append(relative)
        except OSError:
            missing.append(relative)
    return {
        "current": bool(expected) and not missing and not stale,
        "present": bool(expected) and not missing,
        "missing": missing[:10],
        "stale": stale[:10],
        "missing_count": len(missing),
        "stale_count": len(stale),
        "file_count": len(expected),
    }


def managed_skill_manifest(agent: str | AgentSpec | None) -> dict[str, str]:
    """Map HEK-managed Skill/schema paths to sha256 digests for receipts."""
    files = dict(platform_skill_files(agent))
    files.update(openspec_schema_files())
    return {
        relative: "sha256:" + hashlib.sha256(data).hexdigest()
        for relative, data in sorted(files.items())
    }


__all__ = [
    "OPENSPEC_COMMAND_FILES",
    "OPENSPEC_QUICK_SCHEMA_NAME",
    "OPENSPEC_SCHEMA_NAMES",
    "OPENSPEC_SCHEMA_NAME",
    "OPENSPEC_SCHEMA_REL",
    "OPENSPEC_SKILL_NAMES",
    "inspect_openspec_schema",
    "inspect_platform_skills",
    "legacy_engineering_skill_dirs",
    "managed_skill_manifest",
    "openspec_schema_files",
    "platform_skill_files",
]
