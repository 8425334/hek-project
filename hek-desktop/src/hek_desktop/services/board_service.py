"""Desktop-side adapter for the Core workspace board and session config."""

from __future__ import annotations

from typing import Any


class BoardServiceError(RuntimeError):
    """HEK Core workspace board support is unavailable."""


class BoardService:
    def __init__(self, core: Any | None = None) -> None:
        self._core = core

    def board(
        self,
        workspace_id: str,
        *,
        page: int = 1,
        page_size: int = 50,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        if self._core is not None and hasattr(self._core, "board"):
            board_fn = self._core.board
        else:
            try:
                import importlib

                board_mod = importlib.import_module(
                    "hek_core.engine.federation.board"
                )
            except Exception as exc:  # noqa: BLE001 - surface as domain error
                raise BoardServiceError(
                    f"HEK Core workspace board is not available: {exc}"
                ) from exc
            board_fn = board_mod.board
        return dict(
            board_fn(
                workspace_id,
                page=int(page),
                page_size=int(page_size),
                force_refresh=bool(force_refresh),
            )
        )

    def session(self, workspace_id: str) -> dict[str, Any]:
        if self._core is not None and hasattr(self._core, "session"):
            session_fn = self._core.session
        else:
            try:
                import importlib

                session_mod = importlib.import_module(
                    "hek_core.engine.federation.session"
                )
            except Exception as exc:  # noqa: BLE001 - surface as domain error
                raise BoardServiceError(
                    f"HEK Core workspace session is not available: {exc}"
                ) from exc
            session_fn = session_mod.build_session
        return dict(session_fn(workspace_id))


__all__ = ["BoardService", "BoardServiceError"]
