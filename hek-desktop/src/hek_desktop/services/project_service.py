"""Read-only discovery of projects inside a workspace directory.

In HEK terms a "project" (unit) is a Git repository.  For a single-repo
workspace the workspace directory itself carries ``.git``; for a multi-repo
workspace the direct child directories that carry ``.git`` are listed.
Nested repositories are not scanned (workspace federation invariant I4).

A workspace directory that is neither a Git repository nor a container of Git
repositories can be requested as a single uninitialized project candidate
(``include_uninitialized_root=True``) so automatic preflight can initialize it
(including ``git init``) instead of silently skipping the workspace.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from ..i18n import tr

HEK_VERSION_REL = Path(".hek") / "VERSION"
UNINSTALL_RECORD_REL = Path(".hek") / "state" / "uninstall.json"


class ProjectScanError(RuntimeError):
    """The workspace directory could not be read."""


@dataclass(frozen=True)
class Project:
    name: str
    path: str
    relative_path: str
    hek_version: str | None = None

    @property
    def display_path(self) -> str:
        return self.path


def _is_git_repo(path: Path) -> bool:
    try:
        return (path / ".git").exists()
    except OSError:
        return False


def _uninstalled_after(root: Path, version_file: Path) -> bool:
    """True when an uninstall record exists and is newer than ``.hek/VERSION``.

    Older Core uninstall plans did not include ``.hek/VERSION`` in their
    removal manifest, leaving a stale marker behind.  A later re-onboarding
    writes a fresh marker whose mtime is newer than the uninstall record.
    """
    record_path = root / UNINSTALL_RECORD_REL
    try:
        if not record_path.is_file():
            return False
        payload = json.loads(record_path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or payload.get("status") != "uninstalled":
            return False
        return version_file.stat().st_mtime_ns <= record_path.stat().st_mtime_ns
    except (OSError, ValueError):
        return False


def _read_hek_version(root: Path) -> str | None:
    version_file = root / HEK_VERSION_REL
    try:
        if not version_file.is_file():
            return None
        if _uninstalled_after(root, version_file):
            return None
        version = version_file.read_text(encoding="utf-8").strip()
        return version or None
    except OSError:
        return None


def _make_project(root: Path, relative_path: str) -> Project:
    resolved = root.resolve()
    return Project(
        name=root.name or str(resolved),
        path=str(resolved),
        relative_path=relative_path,
        hek_version=_read_hek_version(resolved),
    )


def scan_projects(
    workspace_path: str, *, include_uninitialized_root: bool = False
) -> list[Project]:
    """Return the projects directly under ``workspace_path`` (sorted by name)."""
    raw = (workspace_path or "").strip()
    if not raw:
        return []
    try:
        root = Path(raw).expanduser()
        if not root.is_dir():
            return []
        if _is_git_repo(root):
            return [_make_project(root, ".")]
        children = sorted(root.iterdir(), key=lambda item: item.name.casefold())
    except OSError as exc:
        raise ProjectScanError(tr("error.project_scan", error=exc)) from exc

    projects: list[Project] = []
    for child in children:
        if child.name.startswith("."):
            continue
        try:
            if child.is_dir() and _is_git_repo(child):
                projects.append(_make_project(child, child.name))
        except OSError:
            continue
    if projects or not include_uninitialized_root:
        return projects
    # No child repositories: the workspace directory itself is the working
    # project, even before Git/HEK has been initialized there.
    return [_make_project(root, ".")]
