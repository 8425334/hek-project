"""Requirement-governance facts shared by gates and agent runtime hooks.

This module answers one deterministic question: are source-code changes in the
repository covered by a complete active OpenSpec change? It is used by
``common.requirement-governance`` / ``backend.java.requirement-governance`` and
by the Claude Code PreToolUse/Stop hooks installed into ``.claude/settings.json``.

Design notes:

* Changed files come from ``git status --porcelain`` (tracked modifications,
  deletions, renames and untracked files). Repositories without Git fall back
  to scanning for source files under the project root.
* Build/VCS/HEK/agent directories (``.hek``, ``openspec``, ``.claude``, ``out``,
  ``target`` ...) are never treated as governed source.
* A change archived after the last source edit covers those edits (so the
  normal ``apply -> archive`` flow without an immediate commit does not
  produce a false positive). New edits after the archive require a new active
  change.
"""

from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath
from typing import Any

from ..kernel.git import GitError, run_git
from ..kernel.yaml import YamlError, parse_yaml

SOURCE_SUFFIXES = {
    ".py", ".pyi", ".java", ".kt", ".kts", ".scala", ".groovy",
    ".go", ".rs", ".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp",
    ".cs", ".rb", ".php", ".swift", ".m", ".mm",
    ".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs", ".vue", ".svelte",
    ".sql", ".sh", ".bash", ".zsh", ".ps1", ".bat", ".cmd",
    ".lua", ".dart", ".r", ".ex", ".exs", ".erl", ".clj", ".fs", ".vb",
}

EXCLUDED_DIRS = {
    ".git", ".hek", ".claude", ".agents", ".idea", ".vscode", ".vs",
    "openspec", "node_modules", "dist", "build", "target", "out", "bin", "obj",
    "coverage", ".venv", "venv", "__pycache__", ".mypy_cache", ".pytest_cache",
    ".next", ".nuxt", ".gradle", ".mvn", ".tox", ".ruff_cache", ".cache",
}

CHANGES_REL = "openspec/changes"
ARCHIVE_DIR_NAME = "archive"
PROTECTED_CONTROL_PATHS = (
    ".hek/VERSION",
    ".hek/state/kit-identity.json",
    ".hek/state/onboarding.json",
    ".hek/state/agent-onboarding.json",
    ".hek/project/gates.yaml",
)


def _diag(code: str, level: str, message: str, *, remedy: str | None = None, file: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {"code": code, "level": level, "area": "gates", "message": message}
    if remedy:
        item["remedy"] = remedy
    if file:
        item["file"] = file
    return item


def normalize_relative(relative: str) -> str:
    """Normalize a project-relative path to POSIX form without stripping dot-directories."""
    normalized = relative.replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized.lstrip("/")


def is_governed_source(relative: str) -> bool:
    """Return True when a project-relative POSIX path is governed source code."""
    normalized = normalize_relative(relative)
    if not normalized:
        return False
    parts = PurePosixPath(normalized).parts
    if not parts:
        return False
    if any(part in EXCLUDED_DIRS for part in parts[:-1]) or parts[0] in EXCLUDED_DIRS:
        return False
    return PurePosixPath(parts[-1]).suffix.lower() in SOURCE_SUFFIXES


def is_agent_protected_control_path(relative: str) -> bool:
    """True when an agent write target is a HEK-controlled control file.

    Agents must never create or alter protected fitness rules, governance
    sidecars, or HEK-owned state directly; those paths are written by HEK
    plans or Desktop flows. Project knowledge entries (``.hek/knowledge/**``)
    are also agent-protected: agents add knowledge only through the
    ``hek_knowledge_*`` MCP tools (draft + explicit confirmation to activate).
    """
    normalized = normalize_relative(relative)
    if not normalized:
        return False
    parts = PurePosixPath(normalized).parts
    if not parts:
        return False
    if normalized in PROTECTED_CONTROL_PATHS:
        return True
    if normalized == ".hek/fitness" or normalized.startswith(".hek/fitness/"):
        return True
    if normalized == ".hek/knowledge" or normalized.startswith(".hek/knowledge/"):
        return True
    if normalized in (".hek/skills.yaml", ".hek/state/skill-events.jsonl"):
        return True
    if normalized == ".hek/plugins/skills" or normalized.startswith(".hek/plugins/skills/"):
        return True
    if len(parts) >= 4 and parts[0] == "openspec" and parts[1] == "changes" and parts[-1] in (
        "governance.json",
        ".openspec.yaml",
    ):
        return True
    return False


def _git_changed_sources(root: Path) -> list[str] | None:
    try:
        result = run_git(root, "-c", "core.quotepath=false", "status", "--porcelain", "--untracked-files=all")
    except GitError:
        return None
    if result.returncode != 0:
        return None
    changed: list[str] = []
    for line in result.stdout.splitlines():
        if len(line) < 4:
            continue
        status = line[:2]
        if status == "!!":
            continue
        path = line[3:]
        if " -> " in path:
            path = path.rsplit(" -> ", 1)[-1]
        path = path.strip().strip('"').replace("\\", "/")
        if is_governed_source(path) and path not in changed:
            changed.append(path)
    return sorted(changed)


def _scan_sources(root: Path) -> list[str]:
    found: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(name for name in dirnames if name not in EXCLUDED_DIRS)
        for name in sorted(filenames):
            if PurePosixPath(name).suffix.lower() not in SOURCE_SUFFIXES:
                continue
            full = Path(dirpath) / name
            if full.is_symlink():
                continue
            relative = full.relative_to(root).as_posix()
            if is_governed_source(relative):
                found.append(relative)
    return sorted(found)


def changed_source_files(root: Path | str) -> tuple[list[str], str]:
    """Return ``(relative paths, source)`` where source is ``git`` or ``scan``."""
    root = Path(root)
    git_files = _git_changed_sources(root)
    if git_files is not None:
        return git_files, "git"
    return _scan_sources(root), "scan"


def change_skip_specs(change_dir: Path | str) -> bool:
    """True when workspace governance or .openspec.yaml declares skip_specs."""
    change_dir = Path(change_dir)
    governance = change_dir / "governance.json"
    if governance.is_file():
        try:
            payload = json.loads(governance.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = None
        if isinstance(payload, dict):
            workspace = payload.get("workspace")
            if isinstance(workspace, dict) and bool(workspace.get("skip_specs")):
                return True
    config = change_dir / ".openspec.yaml"
    if config.is_file():
        try:
            payload = parse_yaml(config.read_text(encoding="utf-8"))
        except (OSError, YamlError):
            payload = None
        if isinstance(payload, dict) and bool(payload.get("skip_specs")):
            return True
    return False


def _change_scope(change_dir: Path) -> str:
    governance = change_dir / "governance.json"
    if governance.is_file():
        try:
            payload = json.loads(governance.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = None
        if isinstance(payload, dict):
            workspace = payload.get("workspace")
            if isinstance(workspace, dict) and workspace.get("role") == "coordinator":
                return "coordinator"
    return "design"


def inspect_changes(root: Path | str) -> list[dict[str, Any]]:
    """Inspect active (non-archived) OpenSpec changes under ``openspec/changes``."""
    root = Path(root)
    changes_dir = root / CHANGES_REL
    if not changes_dir.is_dir():
        return []
    changes: list[dict[str, Any]] = []
    for change in sorted(changes_dir.iterdir()):
        if not change.is_dir() or change.name == ARCHIVE_DIR_NAME:
            continue
        required_missing = [name for name in ("proposal.md", "tasks.md") if not (change / name).is_file()]
        skip_specs = change_skip_specs(change)
        from .workflow.profiles import resolve_workflow

        resolved = resolve_workflow(change)
        rules = resolved.get("rules") if isinstance(resolved.get("rules"), dict) else {}
        requires_design_specs = bool(rules.get("requires_design_specs", True)) if resolved.get("valid") else True
        incomplete: list[str] = []
        if requires_design_specs and not skip_specs:
            if not (change / "design.md").is_file():
                incomplete.append("design.md")
            specs_dir = change / "specs"
            spec_files = list(specs_dir.rglob("*.md")) if specs_dir.is_dir() else []
            if not spec_files:
                incomplete.append("specs/**/*.md")
        if not resolved.get("valid"):
            incomplete.append("valid workflow profile")
        governance_file = change / "governance.json"
        if governance_file.is_file():
            try:
                payload = json.loads(governance_file.read_text(encoding="utf-8"))
                if not isinstance(payload, dict):
                    raise ValueError("governance.json must be an object")
            except (OSError, ValueError) as exc:
                incomplete.append(f"valid governance.json ({exc})")
        changes.append(
            {
                "id": change.name,
                "path": f"{CHANGES_REL}/{change.name}",
                "required_missing": required_missing,
                "incomplete": incomplete,
                "skip_specs": skip_specs,
                "scope": _change_scope(change),
                "workflow": resolved.get("profile"),
                "workflow_valid": bool(resolved.get("valid")),
                "ready": not required_missing and not incomplete,
            }
        )
    return changes


def _latest_archive_mtime(root: Path) -> int | None:
    archive = root / CHANGES_REL / ARCHIVE_DIR_NAME
    if not archive.is_dir():
        return None
    latest: int | None = None
    for path in archive.rglob("*"):
        if not path.is_file():
            continue
        try:
            mtime = path.stat().st_mtime_ns
        except OSError:
            continue
        if latest is None or mtime > latest:
            latest = mtime
    return latest


def archive_covers(root: Path | str, changed: list[str]) -> bool:
    """True when an archived change is newer than every existing changed source file."""
    root = Path(root)
    latest = _latest_archive_mtime(root)
    if latest is None:
        return False
    newest_changed = 0
    for relative in changed:
        target = root / relative
        try:
            mtime = target.stat().st_mtime_ns
        except OSError:
            continue
        if mtime > newest_changed:
            newest_changed = mtime
    return newest_changed <= latest


def evaluate_requirement_governance(
    root: Path | str,
    *,
    commit_paths: list[str] | tuple[str, ...] = (),
    allow_archived: bool = True,
) -> dict[str, Any]:
    """Evaluate whether current source changes are covered by OpenSpec governance.

    ``commit_paths`` lets a PreToolUse hook evaluate a file that is about to be
    written (it may not be dirty yet).
    """
    root = Path(root)
    diagnostics: list[dict[str, Any]] = []
    changes = inspect_changes(root)

    for change in changes:
        if not change.get("workflow_valid", True):
            diagnostics.append(
                _diag(
                    "workflow.profile-invalid",
                    "blocked",
                    f"{change['id']}: invalid workflow profile in governance.json",
                    remedy="Fix governance.json workflow.profile through the Desktop flow",
                    file=f"{change['path']}/governance.json",
                )
            )
        for missing in change["required_missing"]:
            diagnostics.append(
                _diag(
                    "gates.hard-gate-failed",
                    "blocked",
                    f"{change['id']}: {missing} missing",
                    file=f"{change['path']}/{missing}",
                )
            )
        if change["incomplete"]:
            diagnostics.append(
                _diag(
                    "governance.change-incomplete",
                    "warning",
                    f"{change['id']}: incomplete for apply ({', '.join(change['incomplete'])})",
                    remedy="Complete the OpenSpec artifacts (openspec-propose) before implementation",
                    file=change["path"],
                )
            )

    changed, source = changed_source_files(root)
    merged = list(changed)
    for path in commit_paths:
        normalized = normalize_relative(str(path))
        if is_governed_source(normalized) and normalized not in merged:
            merged.append(normalized)
    merged.sort()

    ready = [change for change in changes if change["ready"]]
    archive_covered = False

    if merged:
        if ready:
            pass
        elif allow_archived and archive_covers(root, merged):
            archive_covered = True
            diagnostics.append(
                _diag(
                    "gates.archived-change",
                    "info",
                    "source changes are covered by an archived OpenSpec change",
                )
            )
        else:
            listed = ", ".join(merged[:10]) + (" ..." if len(merged) > 10 else "")
            diagnostics.append(
                _diag(
                    "gates.governance-change-required",
                    "blocked",
                    f"source changes without a complete active OpenSpec change: {listed}",
                    remedy="Create the requirement in HEK Desktop first (discuss read-only and submit a draft with hek_requirement_propose, then confirm in Desktop), or complete the existing change with openspec-propose, then implement with openspec-apply-change",
                )
            )

    blocked = [item for item in diagnostics if item["level"] == "blocked"]
    if blocked:
        status = "failed"
        message = blocked[0]["message"]
    elif merged:
        status = "passed"
        if ready:
            message = "source changes covered by active OpenSpec change(s): " + ", ".join(c["id"] for c in ready)
        elif archive_covered:
            message = "source changes covered by an archived OpenSpec change"
        else:
            message = "requirement governance ok"
    elif changes:
        status = "passed"
        message = "requirement governance ok"
    else:
        status = "skipped"
        message = "no changes"
        diagnostics.append(_diag("gates.skipped", "info", "no changes"))

    return {
        "status": status,
        "message": message,
        "diagnostics": diagnostics,
        "changed": merged,
        "source": source,
        "changes": changes,
        "ready_changes": [change["id"] for change in ready],
        "archive_covered": archive_covered,
    }


__all__ = [
    "EXCLUDED_DIRS",
    "SOURCE_SUFFIXES",
    "archive_covers",
    "change_skip_specs",
    "changed_source_files",
    "evaluate_requirement_governance",
    "inspect_changes",
    "is_governed_source",
    "is_agent_protected_control_path",
    "normalize_relative",
]
