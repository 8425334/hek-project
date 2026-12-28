"""Detect and migrate stale HEK v1 path references in project context docs.

HEK v2 keeps kit assets in Core/Core-materialized global directories and never
copies ``.hek/kit/**`` into projects. Projects onboarded by v1 can still carry
root entry docs, context indexes and policy files that point at removed v1
paths; check reports them and upgrade/reinstall plans migrate them
transactionally.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ...kernel.yaml import YamlError, parse_yaml

ROOT_ENTRY_FILES: tuple[str, ...] = ("CLAUDE.md", "AGENTS.md", "GEMINI.md")
FIXED_DOC_FILES: tuple[str, ...] = (
    ".hek/context/ai.json",
    ".hek/project/agent-policy.yaml",
)

# Conservative matcher: explicit v1 file paths only (never ``.hek/kit/**``),
# plus retired engineering Skill copy paths (global and project Skill roots).
STALE_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_./-])"
    r"("
    r"(?:\.hek/(?:kit|project/production)/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*)"
    r"|openspec/README\.md"
    r"|(?:~/|/)?\.hek-desktop/skills/engineering(?:/[A-Za-z0-9_.-]+)*"
    r"|\.(?:claude|agents|opencode|cursor|gemini|trae)/skills/engineering(?:/[A-Za-z0-9_.-]+)*"
    r")"
    r"(?![A-Za-z0-9_*])"
)

ENGINEERING_SKILL_URI = "hek://skill/engineering"

PATH_REPLACEMENTS: dict[str, str] = {
    ".hek/kit/core/requirement-reflection.md": ENGINEERING_SKILL_URI,
    ".hek/kit/core/harness-engineering.md": "~/.hek-desktop/guides/agent-onboarding.md",
    ".hek/kit/core/change-lifecycle.md": ENGINEERING_SKILL_URI,
    ".hek/kit/core/ddd-modeling.md": ".hek/context/AI.md",
    "openspec/README.md": "openspec/config.yaml",
    ".hek/project/production/policy.yaml": ".hek/project/profile.yaml",
}
DEFAULT_REPLACEMENT = ENGINEERING_SKILL_URI


def _is_retired_skill_reference(reference: str) -> bool:
    return "/skills/engineering" in reference


def _candidate_files(root: Path) -> list[str]:
    files: list[str] = []
    for relative in ROOT_ENTRY_FILES + FIXED_DOC_FILES:
        if (root / relative).is_file():
            files.append(relative)
    context_dir = root / ".hek" / "context"
    if context_dir.is_dir():
        for path in sorted(context_dir.rglob("*.md")):
            if path.is_file() and not path.is_symlink():
                relative = path.relative_to(root).as_posix()
                if relative not in files:
                    files.append(relative)
    return files


def find_stale_references(root: Path | str) -> list[dict[str, str]]:
    """Return stale v1 references whose target does not exist in the project."""
    root = Path(root)
    findings: list[dict[str, str]] = []
    for relative in _candidate_files(root):
        try:
            text = (root / relative).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        seen: set[str] = set()
        for match in STALE_PATH_RE.finditer(text):
            reference = match.group(1)
            if reference in seen:
                continue
            if not _is_retired_skill_reference(reference) and (root / reference).exists():
                continue
            seen.add(reference)
            findings.append({"file": relative, "reference": reference})
    return findings


def _looks_like_legacy_hek_entry(text: str) -> bool:
    return ".hek/kit/core/" in text and (
        "Requirement Reflection" in text or "harness-engineering.md" in text
    )


def _replace_references(text: str) -> str:
    def substitute(match: re.Match[str]) -> str:
        reference = match.group(1)
        return PATH_REPLACEMENTS.get(reference, DEFAULT_REPLACEMENT)

    return STALE_PATH_RE.sub(substitute, text)


def _migrate_policy(text: str, stale_refs: set[str]) -> str:
    kept: list[str] = []
    for line in text.splitlines(keepends=True):
        if any(reference in line for reference in stale_refs):
            continue
        kept.append(line)
    candidate = "".join(kept)
    try:
        parsed = parse_yaml(candidate)
    except (OSError, YamlError):
        parsed = None
    if isinstance(parsed, dict):
        return candidate if candidate.endswith("\n") else candidate + "\n"
    replaced = _replace_references(text)
    return replaced if replaced.endswith("\n") else replaced + "\n"


def _contains_stale(value: Any, stale_refs: set[str]) -> bool:
    if isinstance(value, str):
        return any(reference in value for reference in stale_refs)
    if isinstance(value, list):
        return any(_contains_stale(item, stale_refs) for item in value)
    if isinstance(value, dict):
        return any(_contains_stale(item, stale_refs) for item in value.values())
    return False


def _sanitize_json(value: Any, stale_refs: set[str]) -> tuple[Any, bool]:
    changed = False
    if isinstance(value, str):
        if _contains_stale(value, stale_refs):
            changed = True
            return _replace_references(value), changed
        return value, changed
    if isinstance(value, list):
        items: list[Any] = []
        for item in value:
            cleaned, item_changed = _sanitize_json(item, stale_refs)
            changed = changed or item_changed
            if isinstance(item, str) and item_changed and any(ref in item for ref in stale_refs):
                continue
            items.append(cleaned)
        return items, changed
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in value.items():
            cleaned, item_changed = _sanitize_json(item, stale_refs)
            changed = changed or item_changed
            if isinstance(item, str) and item_changed and any(ref in item for ref in stale_refs):
                continue
            result[key] = cleaned
        return result, changed
    return value, changed


def _migrate_ai_json(text: str, stale_refs: set[str]) -> str:
    try:
        data = json.loads(text)
    except (OSError, ValueError):
        return _replace_references(text)
    if not isinstance(data, dict):
        return _replace_references(text)
    cleaned, _changed = _sanitize_json(data, stale_refs)
    if not isinstance(cleaned, dict):
        return _replace_references(text)
    # Upgrade v1 routing indexes to the v2 compact context index shape while
    # preserving project summary and module entries.
    cleaned.setdefault("schema_version", 1)
    cleaned.setdefault("context_root", ".hek/context")
    cleaned.setdefault("budget", {"max_input_bytes": 262144})
    entries = cleaned.get("entries")
    if not isinstance(entries, list):
        cleaned["entries"] = [
            {"path": ".hek/context/AI.md", "role": "index"},
            {"path": ".hek/project/agent-policy.yaml", "role": "policy"},
            {"path": ".hek/project/profile.yaml", "role": "profile"},
        ]
    if isinstance(cleaned.get("entrypoints"), dict):
        # v2 routing lives in ``entries``; the v1 entrypoints map is superseded.
        cleaned.pop("entrypoints", None)
    return json.dumps(cleaned, ensure_ascii=False, indent=2) + "\n"


def migrate_references(
    root: Path | str,
    *,
    root_entry_templates: dict[str, str] | None = None,
) -> dict[str, str]:
    """Return migrated content per project file; unchanged files are omitted."""
    root = Path(root)
    templates = dict(root_entry_templates or {})
    stale_by_file: dict[str, set[str]] = {}
    for item in find_stale_references(root):
        stale_by_file.setdefault(item["file"], set()).add(item["reference"])
    migrated: dict[str, str] = {}
    for relative, stale_refs in sorted(stale_by_file.items()):
        try:
            original = (root / relative).read_text(encoding="utf-8")
        except OSError:
            continue
        if relative in ROOT_ENTRY_FILES and relative in templates and _looks_like_legacy_hek_entry(original):
            updated = templates[relative]
        elif relative == ".hek/project/agent-policy.yaml":
            updated = _migrate_policy(original, stale_refs)
        elif relative == ".hek/context/ai.json":
            updated = _migrate_ai_json(original, stale_refs)
        else:
            updated = _replace_references(original)
        if updated != original:
            migrated[relative] = updated
    return migrated


__all__ = [
    "PATH_REPLACEMENTS",
    "ROOT_ENTRY_FILES",
    "STALE_PATH_RE",
    "find_stale_references",
    "migrate_references",
]
