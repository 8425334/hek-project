"""Global agent onboarding guide materialization.

The onboarding guide is written to the global HEK directory. The engineering
Skill is hosted by HEK Core and served through the HEK MCP server; any legacy
materialized copy under ``<global>/skills/engineering`` is removed here.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from ... import KIT_VERSION
from ...config import assets_root, global_dir

GUIDE_DIR_NAME = "guides"
GUIDE_FILENAME = "agent-onboarding.md"
AGENT_STATE_REL = ".hek/state/agent-onboarding.json"


def guide_path() -> Path:
    return global_dir() / GUIDE_DIR_NAME / GUIDE_FILENAME


def render_guide() -> str:
    template = assets_root() / "guides" / "agent-onboarding.md.tmpl"
    try:
        text = template.read_text(encoding="utf-8")
    except OSError:
        text = (
            "# HEK V2 接入指南\n\n"
            "读取项目事实，使用仓库事实填写占位符，调用 `hek_project_check`，"
            "并通过 HEK MCP 工具 `hek_onboarding_state_begin` / `hek_onboarding_state_set` 记录进度直到 `ready`。\n"
        )
    replacements = {
        "{{kit_version}}": str(KIT_VERSION),
        "{{global_dir}}": str(global_dir()),
        "{{guide_path}}": str(guide_path()),
        "{{state_file_rel}}": AGENT_STATE_REL,
    }
    for key, value in replacements.items():
        text = text.replace(key, value)
    return text if text.endswith("\n") else text + "\n"


def _cleanup_legacy_global_skill() -> None:
    """Remove the retired global engineering Skill copy (HEK Core owns the Skill now)."""
    skills_dir = global_dir() / "skills"
    legacy = skills_dir / "engineering"
    try:
        if legacy.is_symlink() or legacy.is_file():
            legacy.unlink()
        elif legacy.is_dir():
            shutil.rmtree(legacy)
        if skills_dir.is_dir() and not skills_dir.is_symlink() and not any(skills_dir.iterdir()):
            skills_dir.rmdir()
    except OSError:
        pass


def ensure_guide() -> Path:
    """Write/update the global agent onboarding guide and clean legacy Skill copies."""
    path = guide_path()
    content = render_guide()
    try:
        if not (path.is_file() and path.read_text(encoding="utf-8") == content):
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_name(path.name + ".tmp")
            temp.write_text(content, encoding="utf-8")
            os.replace(temp, path)
    except OSError:
        pass
    _cleanup_legacy_global_skill()
    return path


__all__ = ["AGENT_STATE_REL", "GUIDE_FILENAME", "ensure_guide", "guide_path", "render_guide"]
