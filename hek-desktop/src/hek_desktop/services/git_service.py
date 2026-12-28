"""Desktop-side adapter for controlled Git operations (status/diff/commit).

Commits are per repository, run repository hooks normally, never auto-push
and never use ``--no-verify`` (enforced by HEK Core ``gitops``).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


class GitServiceError(RuntimeError):
    """HEK Core Git engine is unavailable."""


class GitService:
    def __init__(self, core: Any | None = None) -> None:
        self._core = core

    def _load(self) -> Any:
        if self._core is not None:
            return self._core
        try:
            from hek_core.engine import gitops  # type: ignore[import-not-found]
        except Exception as exc:  # noqa: BLE001 - surface as domain error
            raise GitServiceError(f"HEK Core Git engine is not available: {exc}") from exc
        self._core = gitops
        return gitops

    def status(self, repo_root: str | Path) -> dict[str, Any]:
        return dict(self._load().git_status(Path(repo_root)))

    def diff(
        self,
        repo_root: str | Path,
        files: list[str] | None = None,
        *,
        staged: bool = False,
    ) -> dict[str, Any]:
        return dict(
            self._load().git_diff(
                Path(repo_root), files=list(files or []), staged=bool(staged)
            )
        )

    def commit(
        self, repo_root: str | Path, files: list[str], message: str
    ) -> dict[str, Any]:
        return dict(
            self._load().git_commit(
                Path(repo_root), files=list(files), message=str(message)
            )
        )


__all__ = ["GitService", "GitServiceError"]
