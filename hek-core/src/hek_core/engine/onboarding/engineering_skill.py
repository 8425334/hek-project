"""HEK Core-hosted engineering Skill assets.

The canonical skill files live in Core assets (``assets/engineering/**``) and
are served exclusively through the HEK MCP server (resource tree and the
``hek_skill_read`` tool). Nothing is materialized into the global HEK
directory or into project Skill roots.
"""

from __future__ import annotations

import re
from pathlib import Path

from ...config import assets_root

ENGINEERING_SKILL_URI = "hek://skill/engineering"
ENGINEERING_SKILL_SUB_URI_PREFIX = ENGINEERING_SKILL_URI + "/"


def engineering_skill_source() -> Path:
    return assets_root() / "engineering"


def engineering_skill_files() -> dict[str, bytes]:
    source = engineering_skill_source()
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


SKILL_REQUIRED_FILES: tuple[str, ...] = (
    "SKILL.md",
    "manifest.yaml",
    "profiles/backend.yaml",
    "profiles/frontend.yaml",
    "profiles/fullstack.yaml",
    "references/backend.md",
    "references/context.md",
    "references/frontend.md",
    "references/fullstack.md",
    "references/abstraction-first.md",
    "references/ddd-modeling.md",
    "references/design-review.md",
    "references/frontend-architecture.md",
    "references/debug-log-discipline.md",
    "references/requirement-reflection.md",
    "references/methodology-governance.md",
    "references/self-refine.md",
    "references/lesson-memory.md",
    "references/task-evidence.md",
    "references/production-control.md",
    "references/compaction.md",
    "references/agent-normalization.md",
    "references/knowledge-base.md",
    "references/onboarding.md",
    "references/requirement-draft.md",
    "references/self-repair.md",
    "references/workflow-profiles.md",
)


def engineering_skill_version() -> str:
    manifest = engineering_skill_files().get("manifest.yaml", b"").decode("utf-8", errors="replace")
    match = re.search(r"^version:\s*([^\s#]+)", manifest, re.MULTILINE)
    return match.group(1) if match else "unknown"


def resolve_engineering_skill_path(value: str) -> str | None:
    """Resolve a Skill-relative path or MCP resource URI to a whitelisted asset key.

    Returns ``None`` when the value is not an existing file inside the Core
    engineering Skill tree (absolute paths, ``.``/``..`` segments, backslashes
    and unknown files are rejected).
    """
    if not isinstance(value, str):
        return None
    candidate = value.strip()
    if candidate == ENGINEERING_SKILL_URI:
        candidate = "SKILL.md"
    elif candidate.startswith(ENGINEERING_SKILL_SUB_URI_PREFIX):
        candidate = candidate[len(ENGINEERING_SKILL_SUB_URI_PREFIX) :]
    if not candidate or "\\" in candidate or candidate.startswith("/"):
        return None
    parts = candidate.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return None
    files = engineering_skill_files()
    if candidate not in files:
        return None
    return candidate


def inspect_engineering_skill() -> dict[str, object]:
    """Inspect the Core-hosted engineering Skill assets (read-only)."""
    expected = engineering_skill_files()
    manifest = expected.get("manifest.yaml", b"").decode("utf-8", errors="replace")
    match = re.search(r"^version:\s*([^\s#]+)", manifest, re.MULTILINE)
    version = match.group(1) if match else "unknown"
    missing_required = [relative for relative in SKILL_REQUIRED_FILES if relative not in expected]
    return {
        "core_ok": bool(expected) and not missing_required,
        "core_files": len(expected),
        "missing_required": missing_required,
        "version": version,
        "hosted_by": "mcp",
        "resource": ENGINEERING_SKILL_URI,
    }


__all__ = [
    "ENGINEERING_SKILL_SUB_URI_PREFIX",
    "ENGINEERING_SKILL_URI",
    "SKILL_REQUIRED_FILES",
    "engineering_skill_files",
    "engineering_skill_source",
    "engineering_skill_version",
    "inspect_engineering_skill",
    "resolve_engineering_skill_path",
]
