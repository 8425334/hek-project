"""Protected fitness control-plane checks with GUI approval and legacy env compatibility."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from ...kernel.git import GitError, is_git_repo, run_git
from .center import hash_file, subject_digest, verify_scope_approval

PROTECTED_TREES = (".hek/fitness", ".hek/kit/gates")
PROTECTED_FILES = (".hek/project/approval.yaml",)


def _diag(code: str, level: str, message: str, remedy: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {"code": code, "level": level, "area": "approval", "message": message}
    if remedy:
        item["remedy"] = remedy
    return item


def changed_protected_paths(root: Path) -> list[str]:
    """Protected paths changed relative to HEAD, plus untracked protected fitness files.

    Untracked Kit gate assets synced during migration/initialization are managed
    by Core and are not treated as untracked protected changes; tracked
    modifications still require approval.
    """
    root = Path(root)
    if not (root / ".git").exists():
        try:
            if not is_git_repo(root):
                return []
        except GitError:
            return []
    paths: list[str] = []
    has_head = False
    try:
        has_head = run_git(root, "rev-parse", "--verify", "HEAD").returncode == 0
    except GitError:
        has_head = False
    if has_head:
        try:
            diff = run_git(root, "diff", "--name-only", "HEAD", "--", *PROTECTED_TREES, *PROTECTED_FILES)
            if diff.returncode == 0:
                for line in diff.stdout.splitlines():
                    cleaned = line.strip().strip('"')
                    if cleaned:
                        paths.append(cleaned)
        except GitError:
            pass
    try:
        status = run_git(root, "status", "--porcelain", "-uall", "--", *PROTECTED_TREES, *PROTECTED_FILES)
    except GitError:
        status = None
    if status is not None and status.returncode == 0:
        for line in status.stdout.splitlines():
            if not line.strip():
                continue
            code = line[:2]
            raw = line[3:].strip()
            if " -> " in raw:
                raw = raw.split(" -> ", 1)[1]
            raw = raw.strip('"')
            if code != "??":
                continue
            if raw.startswith(".hek/kit/gates"):
                # Kit-managed asset synchronized by Core; new files do not require approval.
                continue
            path = root / raw
            if path.is_dir() and not path.is_file():
                try:
                    for child in sorted(path.rglob("*")):
                        if child.is_file() and ".hek/kit/gates" not in child.relative_to(root).as_posix():
                            paths.append(child.relative_to(root).as_posix())
                except OSError:
                    continue
            else:
                paths.append(raw)
    return sorted(set(paths))


def protected_digest(root: Path, paths: list[str]) -> str:
    root = Path(root)
    mapping: dict[str, str] = {}
    for relative in paths:
        target = root / relative
        mapping[relative] = hash_file(target) if target.is_file() else "absent"
    return subject_digest(mapping)


def legacy_env_validation(env: dict[str, str] | None = None) -> dict[str, Any]:
    """Read legacy FITNESS_CHANGE_APPROVAL_* variables (transition compatibility)."""
    source = dict(os.environ if env is None else env)
    approved_by = source.get("FITNESS_CHANGE_APPROVED_BY", "").strip()
    approval_id = (
        source.get("FITNESS_CHANGE_APPROVAL_ID", "").strip()
        or source.get("FITNESS_CHANGE_ID", "").strip()
    )
    approval_source = (
        source.get("FITNESS_CHANGE_APPROVAL_SOURCE", "").strip()
        or source.get("FITNESS_CHANGE_SOURCE", "").strip()
        or "legacy-env"
    )
    digest = (
        source.get("FITNESS_CHANGE_APPROVAL_DIGEST", "").strip()
        or source.get("FITNESS_CHANGE_DIGEST", "").strip()
    )
    present = bool(approved_by or approval_id or digest)
    diagnostics: list[dict[str, Any]] = []
    if present:
        diagnostics.append(
            _diag(
                "approval.legacy-env-deprecated",
                "warning",
                "legacy FITNESS_CHANGE_APPROVAL_* environment approval accepted for transition; migrate to a GUI approval record",
                "Use the Desktop approval center (scope fitness_change) and remove the environment variables",
            )
        )
    return {
        "present": present,
        "approved_by": approved_by or None,
        "approval_id": approval_id or None,
        "source": approval_source,
        "digest": digest or None,
        "accepted": bool(approved_by and approval_id),
        "diagnostics": diagnostics,
    }


def check_fitness_protection(root: Path, *, env: dict[str, str] | None = None) -> dict[str, Any]:
    """Verify changed protected paths carry a digest-bound approval record.

    Legacy environment variables are accepted for one transition major version
    with a deprecation warning; new approvals must be GUI approval.v2 records.
    """
    root = Path(root)
    paths = changed_protected_paths(root)
    if not paths:
        return {"blocked": False, "message": "no protected control-plane changes", "diagnostics": [], "paths": []}
    digest = protected_digest(root, paths)
    legacy = legacy_env_validation(env)
    diagnostics: list[dict[str, Any]] = []
    if legacy["present"]:
        diagnostics.extend(legacy["diagnostics"])
        if not legacy["accepted"]:
            diagnostics.append(
                _diag(
                    "approval.fitness-invalid",
                    "blocked",
                    "legacy approval environment variables are incomplete (require APPROVED_BY and APPROVAL_ID)",
                    "Use the Desktop approval center",
                )
            )
            return {"blocked": True, "message": "legacy fitness approval incomplete", "diagnostics": diagnostics, "paths": paths, "digest": digest}
        env_digest = legacy["digest"]
        if env_digest:
            normalized = env_digest.split(":", 1)[-1]
            if normalized != digest.split(":", 1)[-1]:
                diagnostics.append(
                    _diag(
                        "approval.digest-mismatch",
                        "blocked",
                        "legacy FITNESS_CHANGE_APPROVAL_DIGEST does not match current protected change digest",
                        "Re-approve via the Desktop approval center",
                    )
                )
                return {"blocked": True, "message": "legacy approval digest mismatch", "diagnostics": diagnostics, "paths": paths, "digest": digest}
        return {"blocked": False, "message": "protected change approved via legacy environment variables", "diagnostics": diagnostics, "paths": paths, "digest": digest}
    verification = verify_scope_approval(root, scope="fitness_change", digest=digest)
    if verification["ok"]:
        return {"blocked": False, "message": "protected change approved via GUI approval record", "diagnostics": verification["diagnostics"], "paths": paths, "digest": digest}
    diagnostics.extend(verification["diagnostics"])
    diagnostics.append(
        _diag(
            "approval.fitness-invalid",
            "blocked",
            "protected fitness control-plane files changed without a valid GUI approval record",
            "Approve scope fitness_change for the current digest in the Desktop approval center",
        )
    )
    return {"blocked": True, "message": "protected fitness change requires approval", "diagnostics": diagnostics, "paths": paths, "digest": digest}


__all__ = [
    "change_fitness_protection",
    "changed_protected_paths",
    "check_fitness_protection",
    "legacy_env_validation",
    "protected_digest",
]


def change_fitness_protection(root: Path, *, env: dict[str, str] | None = None) -> dict[str, Any]:
    return check_fitness_protection(root, env=env)
