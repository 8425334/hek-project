"""Read-only project inspection used before any onboarding/repair/upgrade operation."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ...config import assets_root
from ...kernel.diagnostics import BLOCKED, Diagnostic
from ...kernel.git import GitError, git_toplevel
from ...kernel.paths import PathSafetyError
from ...kernel.versioning import classify_versions, read_version
from ... import KIT_VERSION

HEK_VERSION_REL = ".hek/VERSION"
POLICY_REL = ".hek/project/agent-policy.yaml"
IDENTITY_REL = ".hek/project/identity.yaml"
INSTALL_MARKERS = (HEK_VERSION_REL, POLICY_REL, ".hek/state/onboarding.json")


@dataclass
class ProjectInspection:
    project_root: str
    git_root: str | None
    status: str
    installed_version: str | None
    kit_version: str
    version_relation: str
    identity_present: bool
    recommended_actions: list[str] = field(default_factory=list)
    diagnostics: list[Diagnostic] = field(default_factory=list)

    @property
    def blocked(self) -> bool:
        return any(item.level == BLOCKED for item in self.diagnostics)

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_root": self.project_root,
            "git_root": self.git_root,
            "status": self.status,
            "installed_version": self.installed_version,
            "kit_version": self.kit_version,
            "version_relation": self.version_relation,
            "identity_present": self.identity_present,
            "recommended_actions": self.recommended_actions,
            "diagnostics": [item.to_dict() for item in self.diagnostics],
        }


def inspect_project(path: Path | str | None = None) -> ProjectInspection:
    raw = Path(path) if path else Path.cwd()
    diagnostics: list[Diagnostic] = []
    root = raw.resolve()
    if not root.is_dir():
        diagnostics.append(
            Diagnostic("project.root-missing", BLOCKED, f"project directory does not exist: {raw}", area="project")
        )
        return ProjectInspection(
            project_root=str(root),
            git_root=None,
            status="blocked",
            installed_version=None,
            kit_version=KIT_VERSION,
            version_relation="unknown-target",
            identity_present=False,
            diagnostics=diagnostics,
        )
    try:
        git_root = git_toplevel(root)
    except GitError as exc:
        git_root = None
        diagnostics.append(Diagnostic("project.git-error", BLOCKED, str(exc), area="project"))
    if git_root is None:
        diagnostics.append(
            Diagnostic(
                "project.not-git-repo",
                BLOCKED,
                f"not inside a Git repository: {root}",
                area="project",
                remedy="Select a Git repository root or a workspace parent directory.",
            )
        )
        status = "blocked"
    else:
        root = git_root
        installed = read_version(root / HEK_VERSION_REL)
        markers = any((root / marker).exists() for marker in INSTALL_MARKERS)
        if installed is None:
            status = "partial" if markers else "fresh"
        else:
            status = "current"
        version_relation = classify_versions(installed, KIT_VERSION)

    installed_version = read_version(root / HEK_VERSION_REL) if git_root else None
    if git_root and status == "current":
        version_relation = classify_versions(installed_version, KIT_VERSION)
    else:
        version_relation = classify_versions(installed_version, KIT_VERSION) if installed_version else "fresh"
    identity_present = (root / IDENTITY_REL).is_file()
    recommendations: list[str] = []
    if status == "blocked":
        recommendations = []
    elif status == "fresh":
        recommendations = ["initialize"]
    elif status == "partial":
        recommendations = ["repair", "complete-initialization"]
    elif version_relation == "upgrade":
        recommendations = ["upgrade"]
    elif version_relation == "downgrade":
        recommendations = ["update-desktop"]
    elif version_relation == "same":
        recommendations = ["inspect", "configure-gates", "check"]
    else:
        recommendations = ["migrate"]
    return ProjectInspection(
        project_root=str(root),
        git_root=str(git_root) if git_root else None,
        status=status,
        installed_version=installed_version,
        kit_version=KIT_VERSION,
        version_relation=version_relation,
        identity_present=identity_present,
        recommended_actions=recommendations,
        diagnostics=diagnostics,
    )
