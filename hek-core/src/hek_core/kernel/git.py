"""Git facts used by workspace/session boundary checks."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path


class GitError(RuntimeError):
    pass


@dataclass(frozen=True)
class GitResult:
    returncode: int
    stdout: str
    stderr: str


def run_git(cwd: Path, *args: str, timeout: int = 15) -> GitResult:
    try:
        completed = subprocess.run(
            ["git", "-C", str(cwd), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GitError(f"git {' '.join(args)} failed: {exc}") from exc
    return GitResult(completed.returncode, completed.stdout, completed.stderr)


def git_toplevel(path: Path) -> Path | None:
    target = Path(path)
    if not target.exists():
        for parent in target.parents:
            if parent.exists():
                target = parent
                break
        else:
            return None
    # Fast path: a .git marker identifies the toplevel without spawning git.
    for candidate in (target, *target.parents):
        if (candidate / ".git").exists():
            return candidate.resolve()
    result = run_git(target, "rev-parse", "--show-toplevel")
    if result.returncode != 0 or not result.stdout.strip():
        return None
    return Path(result.stdout.strip()).resolve()


def is_git_repo(path: Path) -> bool:
    return git_toplevel(path) is not None


def is_tracked(repo: Path, relative: str) -> bool:
    result = run_git(repo, "ls-files", "--error-unmatch", "--", relative)
    return result.returncode == 0


def superproject(path: Path) -> Path | None:
    result = run_git(path, "rev-parse", "--show-superproject-working-tree")
    if result.returncode != 0 or not result.stdout.strip():
        return None
    return Path(result.stdout.strip()).resolve()
