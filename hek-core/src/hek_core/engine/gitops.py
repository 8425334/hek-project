"""Controlled Git operations for the GUI commit panel (no push, no --no-verify)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..kernel.git import GitError, git_toplevel, is_git_repo, run_git
from ..kernel.paths import PathSafetyError, ensure_safe_target, normalize_posix


def _error(code: str, message: str) -> dict[str, Any]:
    return {"status": "error", "exit_code": 2, "error_code": code, "errors": [message], "diagnostics": [{"code": code, "level": "blocked", "area": "git", "message": message}]}


def _repo(repo: Path | str) -> Path | None:
    path = Path(repo)
    if not path.is_dir():
        return None
    try:
        if not is_git_repo(path):
            return None
        return git_toplevel(path)
    except GitError:
        return None


def git_author(repo: Path) -> dict[str, str | None]:
    name = run_git(repo, "config", "user.name").stdout.strip() or None
    email = run_git(repo, "config", "user.email").stdout.strip() or None
    return {"name": name, "email": email}


def parse_status_porcelain(text: str) -> list[dict[str, Any]]:
    files: list[dict[str, Any]] = []
    for line in text.splitlines():
        if len(line) < 4:
            continue
        code = line[:2]
        raw = line[3:]
        if " -> " in raw:
            raw = raw.split(" -> ", 1)[1]
        path = raw.strip().strip('"')
        staged = code[0] not in (" ", "?")
        unstaged = code[1] not in (" ", "?")
        untracked = code == "??"
        files.append({"path": path, "code": code.strip() or "  ", "staged": staged, "unstaged": unstaged, "untracked": untracked})
    return files


def git_status(repo: Path | str) -> dict[str, Any]:
    root = _repo(repo)
    if root is None:
        return _error("project.not-git-repo", f"not a Git repository: {repo}")
    branch = run_git(root, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() or "HEAD"
    status = run_git(root, "status", "--porcelain=v1", "-uall")
    if status.returncode != 0:
        return _error("operation.error", status.stderr.strip() or "git status failed")
    files = parse_status_porcelain(status.stdout)
    author = git_author(root)
    has_head = run_git(root, "rev-parse", "--verify", "HEAD").returncode == 0
    result = {
        "status": "ok",
        "exit_code": 0,
        "repo_root": str(root),
        "branch": branch,
        "detached": branch == "HEAD",
        "has_commits": has_head,
        "files": files,
        "staged": [item["path"] for item in files if item["staged"]],
        "unstaged": [item["path"] for item in files if item["unstaged"]],
        "untracked": [item["path"] for item in files if item["untracked"]],
        "pending_count": len(files),
        "clean": not files,
        "author": author,
        "author_configured": bool(author.get("name") and author.get("email")),
        "warnings": [] if (author.get("name") and author.get("email")) else [{"code": "configuration.invalid", "level": "warning", "area": "git", "message": "git user.name/user.email not configured"}],
    }
    return result


def _validated_files(root: Path, files: list[str] | None) -> tuple[list[str], str | None]:
    selected: list[str] = []
    for raw in files or []:
        if not isinstance(raw, str):
            return [], "file paths must be strings"
        if raw.startswith("-"):
            return [], f"invalid file argument: {raw}"
        try:
            normalized = normalize_posix(raw)
        except PathSafetyError:
            return [], f"file path must be a normalized relative path: {raw}"
        if normalized == ".git" or normalized.startswith(".git/"):
            return [], f"refusing to operate on .git internals: {raw}"
        try:
            ensure_safe_target(root, root / normalized)
        except PathSafetyError as exc:
            return [], str(exc)
        selected.append(normalized)
    return selected, None


def git_diff(repo: Path | str, *, files: list[str] | None = None, staged: bool = False) -> dict[str, Any]:
    root = _repo(repo)
    if root is None:
        return _error("project.not-git-repo", f"not a Git repository: {repo}")
    selected, problem = _validated_files(root, files)
    if problem:
        return _error("configuration.invalid", problem)
    arguments = ["diff"]
    if staged:
        arguments.append("--cached")
    arguments.append("--")
    arguments.extend(selected)
    result = run_git(root, *arguments, timeout=60)
    if result.returncode != 0:
        return _error("operation.error", result.stderr.strip() or "git diff failed")
    return {
        "status": "ok",
        "exit_code": 0,
        "repo_root": str(root),
        "files": selected,
        "staged": staged,
        "diff": result.stdout,
    }


def git_commit(repo: Path | str, *, files: list[str], message: str) -> dict[str, Any]:
    """Commit selected files in one repository; hooks run (never --no-verify); no push."""
    root = _repo(repo)
    if root is None:
        return _error("project.not-git-repo", f"not a Git repository: {repo}")
    if not isinstance(message, str) or not message.strip():
        return _error("configuration.invalid", "commit message is required")
    if not files:
        return _error("configuration.invalid", "at least one file must be selected for commit")
    selected, problem = _validated_files(root, files)
    if problem:
        return _error("configuration.invalid", problem)
    missing = [item for item in selected if not (root / item).exists() and not _is_tracked_deleted(root, item)]
    if missing:
        return _error("configuration.invalid", f"selected files not found: {', '.join(missing)}")
    author = git_author(root)
    if not (author.get("name") and author.get("email")):
        return _error("configuration.invalid", "git user.name and user.email must be configured for this repository")
    add = run_git(root, "add", "--", *selected)
    if add.returncode != 0:
        return _error("operation.error", add.stderr.strip() or "git add failed")
    commit = run_git(root, "commit", "-m", message, "--", *selected, timeout=120)
    if commit.returncode != 0:
        output = (commit.stderr or commit.stdout).strip()
        return {
            **_error("operation.error", output or "git commit failed"),
            "hook_failure": "hook" in output.lower(),
            "repo_root": str(root),
            "files": selected,
        }
    head = run_git(root, "rev-parse", "HEAD").stdout.strip()
    return {
        "status": "ok",
        "exit_code": 0,
        "repo_root": str(root),
        "commit": head,
        "branch": run_git(root, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() or "HEAD",
        "message": message,
        "files": selected,
        "author": author,
        "hooks_ran": True,
        "pushed": False,
        "stdout": commit.stdout.strip(),
        "stderr": commit.stderr.strip(),
    }


def _is_tracked_deleted(root: Path, relative: str) -> bool:
    result = run_git(root, "ls-files", "--error-unmatch", "--", relative)
    return result.returncode == 0


def commit_many(repositories: list[dict[str, Any]]) -> dict[str, Any]:
    """Commit several repositories independently; one failure never affects others."""
    results: list[dict[str, Any]] = []
    failed = 0
    for entry in repositories:
        repo = entry.get("repo")
        result = git_commit(repo, files=list(entry.get("files") or []), message=str(entry.get("message") or ""))
        result["repo"] = str(repo)
        results.append(result)
        if result.get("status") != "ok":
            failed += 1
    return {
        "status": "ok" if failed == 0 else ("partially-applied" if failed < len(results) else "error"),
        "exit_code": 0 if failed == 0 else 2,
        "results": results,
        "failed_count": failed,
    }


def commit_summary(repositories: list[tuple[str, Path]]) -> dict[str, Any]:
    summary = []
    for unit_id, path in repositories:
        status = git_status(path) if Path(path).is_dir() else {"status": "error", "errors": [f"path missing: {path}"], "pending_count": 0, "files": []}
        summary.append(
            {
                "unit_id": unit_id,
                "path": str(path),
                "status": status.get("status"),
                "branch": status.get("branch"),
                "pending_count": status.get("pending_count", 0),
                "files": status.get("files", []),
                "clean": status.get("clean", False),
            }
        )
    pending = [item["unit_id"] for item in summary if item.get("pending_count", 0) > 0]
    return {"units": summary, "pending_units": pending, "all_clean": not pending}


__all__ = [
    "commit_many",
    "commit_summary",
    "git_author",
    "git_commit",
    "git_diff",
    "git_status",
    "parse_status_porcelain",
]
