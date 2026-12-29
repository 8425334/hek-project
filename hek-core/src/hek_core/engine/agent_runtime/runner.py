"""Background thread runner for structured agent drivers."""

from __future__ import annotations

import asyncio
import inspect
import threading
from collections.abc import Callable
from typing import Any

from .base import AgentDriver, EventEmitter
from .models import (
    AgentEvent,
    PermissionDecision,
    PermissionRequest,
    TurnRequest,
    TurnResult,
    UserPromptDecision,
    UserPromptRequest,
    normalize_permission_mode,
)

PermissionHandler = Callable[[PermissionRequest], PermissionDecision]
UserPromptHandler = Callable[[UserPromptRequest], UserPromptDecision]
DoneCallback = Callable[[TurnResult], None]


class AgentTurnRunner:
    """Run one driver turn on a daemon thread with a private asyncio loop."""

    def __init__(
        self,
        driver: AgentDriver,
        request: TurnRequest,
        *,
        permission_handler: PermissionHandler,
        user_prompt_handler: UserPromptHandler | None = None,
        on_event: EventEmitter | None = None,
        on_done: DoneCallback | None = None,
        stop_event: threading.Event | None = None,
    ) -> None:
        self._driver = driver
        self._request = request
        self._permission_handler = permission_handler
        self._user_prompt_handler = user_prompt_handler
        self._on_event = on_event
        self._on_done = on_done
        self._stop_event = stop_event or threading.Event()
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task[TurnResult] | None = None
        self._done = threading.Event()
        self._result: TurnResult | None = None
        self._lock = threading.Lock()

    @property
    def stop_event(self) -> threading.Event:
        return self._stop_event

    @property
    def done(self) -> bool:
        return self._done.is_set()

    @property
    def result(self) -> TurnResult | None:
        return self._result

    @property
    def running(self) -> bool:
        thread = self._thread
        return bool(thread is not None and thread.is_alive() and not self._done.is_set())

    def set_permission_mode(self, mode: str) -> str:
        """Update the active turn's permission mode for subsequent tool requests."""
        normalized = normalize_permission_mode(mode)
        with self._lock:
            self._request.permission_mode = normalized
        return normalized

    def start(self) -> None:
        with self._lock:
            if self._thread is not None:
                return
            self._thread = threading.Thread(
                target=self._run_thread,
                name="hek-agent-turn",
                daemon=True,
            )
            self._thread.start()

    def _run_thread(self) -> None:
        try:
            result = asyncio.run(self._run_async())
        except BaseException as exc:  # noqa: BLE001 - surface every failure as data
            result = TurnResult(
                is_error=True,
                error=str(exc) or type(exc).__name__,
            )
        self._result = result
        self._done.set()
        if self._on_done is not None:
            try:
                self._on_done(result)
            except Exception:  # noqa: BLE001 - callback boundary
                pass

    async def _run_async(self) -> TurnResult:
        loop = asyncio.get_running_loop()
        self._loop = loop

        async def request_permission(request: PermissionRequest) -> PermissionDecision:
            if self._stop_event.is_set():
                return PermissionDecision(
                    option_id="deny", allowed=False, message="cancelled"
                )
            try:
                decision = await asyncio.to_thread(
                    self._permission_handler, request
                )
            except Exception as exc:  # noqa: BLE001 - permission boundary fails closed
                return PermissionDecision(
                    option_id="deny",
                    allowed=False,
                    message=str(exc) or "permission handler failed",
                )
            return decision if isinstance(decision, PermissionDecision) else PermissionDecision(
                option_id="deny", allowed=False, message="invalid permission decision"
            )

        async def request_user_prompt(
            request: UserPromptRequest,
        ) -> UserPromptDecision:
            if self._stop_event.is_set():
                return UserPromptDecision(status="cancelled", error="cancelled")
            handler = self._user_prompt_handler
            if handler is None:
                return UserPromptDecision(
                    status="failed",
                    error="user prompt handler is unavailable",
                )
            try:
                decision = await asyncio.to_thread(handler, request)
            except Exception as exc:  # noqa: BLE001 - prompt boundary fails closed
                return UserPromptDecision(
                    status="failed",
                    error=str(exc) or "user prompt handler failed",
                )
            if isinstance(decision, UserPromptDecision):
                return decision
            if isinstance(decision, dict):
                try:
                    return UserPromptDecision.model_validate(decision)
                except Exception:  # noqa: BLE001
                    pass
            return UserPromptDecision(
                status="failed", error="invalid user prompt decision"
            )

        def emit(event: AgentEvent) -> None:
            if self._on_event is None:
                return
            try:
                self._on_event(event)
            except Exception:  # noqa: BLE001 - callback boundary
                pass

        run_kwargs: dict[str, Any] = {
            "emit": emit,
            "request_permission": request_permission,
        }
        try:
            run_params = inspect.signature(self._driver.run).parameters
        except (TypeError, ValueError):
            run_params = {}
        accepts_prompt = "request_user_prompt" in run_params or any(
            parameter.kind == inspect.Parameter.VAR_KEYWORD
            for parameter in run_params.values()
        )
        if accepts_prompt:
            run_kwargs["request_user_prompt"] = request_user_prompt
        self._task = asyncio.create_task(
            self._driver.run(self._request, **run_kwargs)
        )
        if self._stop_event.is_set():
            self._task.cancel()
        try:
            return await self._task
        except asyncio.CancelledError:
            return TurnResult(stop_reason="cancelled")

    def cancel(self) -> None:
        self._stop_event.set()
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            loop.call_soon_threadsafe(self._cancel_on_loop)
        except RuntimeError:
            pass

    def _cancel_on_loop(self) -> None:
        task = self._task
        if task is not None and not task.done():
            task.cancel()

    def wait(self, timeout: float | None = None) -> bool:
        return self._done.wait(timeout)


__all__ = [
    "AgentTurnRunner",
    "DoneCallback",
    "PermissionHandler",
    "UserPromptHandler",
]
