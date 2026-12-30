"""Desktop adapter around the Core structured agent runtime.

Desktop UI threads never touch driver coroutines directly: :class:`DesktopAgentTurn`
runs the Core runner on its own daemon thread and forwards structured events through
a thread-safe queue that Qt controllers drain on the main thread.
"""

from __future__ import annotations

import queue
import threading
from pathlib import Path
from typing import Any, Callable

from .desktop_request_service import DesktopRequestService

_PERMISSION_MODES = ("approve-all", "approve-reads", "deny-all")


def _normalize_permission_mode(value: Any) -> str:
    text = str(value or "").strip().lower().replace("_", "-")
    if text.startswith("--"):
        text = text[2:]
    return text if text in _PERMISSION_MODES else "approve-all"


def _driver_for(agent_id: str) -> Any:
    try:
        from hek_core.engine.agent_runtime import driver_for  # type: ignore[import-not-found]
    except Exception as exc:  # noqa: BLE001 - optional Core runtime import boundary
        raise RuntimeError(f"HEK Core structured agent runtime is unavailable: {exc}") from exc
    return driver_for(agent_id)


def agent_runtime_info(agent_id: str) -> dict[str, Any]:
    """Describe the structured driver capability for an agent id."""
    try:
        from hek_core.engine.agent_runtime import driver_info  # type: ignore[import-not-found]
    except Exception as exc:  # noqa: BLE001
        return {
            "agent": agent_id,
            "driver": "unsupported",
            "available": False,
            "error": str(exc),
        }
    try:
        return dict(driver_info(agent_id))
    except Exception as exc:  # noqa: BLE001
        return {
            "agent": agent_id,
            "driver": "unsupported",
            "available": False,
            "error": str(exc),
        }


def agent_available(agent_id: str) -> bool:
    return bool(agent_runtime_info(agent_id).get("available"))


class DesktopAgentTurn:
    """Threaded structured agent turn with a Qt-friendly event queue."""

    def __init__(
        self,
        *,
        root: str | Path,
        agent_id: str,
        prompt: str,
        session_id: str = "",
        session_env: dict[str, str] | None = None,
        resume_session: str = "",
        model: str = "",
        permission_mode: str = "approve-all",
        permission_handler: Callable[[Any], Any] | None = None,
        user_prompt_handler: Callable[[Any], Any] | None = None,
        driver: Any | None = None,
        request_service: Any | None = None,
    ) -> None:
        self._root = str(root or "")
        self._agent_id = str(agent_id or "")
        self._prompt = str(prompt or "")
        self._session_id = str(session_id or "")
        self._session_env = {
            str(key): str(value)
            for key, value in dict(session_env or {}).items()
        }
        self._resume_session = str(resume_session or "")
        self._model = str(model or "")
        self._permission_mode = _normalize_permission_mode(permission_mode)
        self._permission_handler = permission_handler
        self._user_prompt_handler = user_prompt_handler
        self._driver = driver
        self._request_service = request_service or DesktopRequestService()
        self._queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._stop_event = threading.Event()
        self._runner: Any | None = None
        self._started = False
        self._done = False
        self._result: dict[str, Any] | None = None
        self._start_error = ""
        self._run_recorder: Any | None = None

    @property
    def queue(self) -> queue.Queue[tuple[str, Any]]:
        return self._queue

    @property
    def running(self) -> bool:
        runner = self._runner
        return bool(runner is not None and runner.running and not self._done)

    @property
    def done(self) -> bool:
        return self._done

    @property
    def result(self) -> dict[str, Any] | None:
        return dict(self._result) if isinstance(self._result, dict) else None

    @property
    def start_error(self) -> str:
        return self._start_error

    @property
    def permission_mode(self) -> str:
        return self._permission_mode

    def set_permission_mode(self, mode: str) -> str:
        """Change the permission mode for the running turn's next tool request."""
        normalized = _normalize_permission_mode(mode)
        self._permission_mode = normalized
        runner = self._runner
        if runner is not None:
            try:
                runner.set_permission_mode(normalized)
            except Exception:  # noqa: BLE001 - runner may already be finished
                pass
        return normalized

    def start(self) -> bool:
        if self._started:
            return not self._start_error
        self._started = True
        try:
            from hek_core.engine.agent_runtime import (  # type: ignore[import-not-found]
                AgentTurnRunner,
                DesktopPermissionBroker,
                DesktopUserPromptBroker,
                TurnRequest,
            )
        except Exception as exc:  # noqa: BLE001
            self._start_error = str(exc)
            self._finish(
                {
                    "text": "",
                    "is_error": True,
                    "error": self._start_error,
                    "session_id": "",
                    "stop_reason": "",
                }
            )
            return False
        driver = self._driver
        if driver is None:
            try:
                driver = _driver_for(self._agent_id)
            except Exception as exc:  # noqa: BLE001
                self._start_error = str(exc)
                self._finish(
                    {
                        "text": "",
                        "is_error": True,
                        "error": self._start_error,
                        "session_id": "",
                        "stop_reason": "",
                    }
                )
                return False
        if driver is None:
            self._start_error = f"no structured driver available for agent: {self._agent_id}"
            self._finish(
                {
                    "text": "",
                    "is_error": True,
                    "error": self._start_error,
                    "session_id": "",
                    "stop_reason": "",
                }
            )
            return False
        session_id = self._session_id or self._session_env.get("HEK_DESKTOP_SESSION_ID", "")
        session_token = self._session_env.get("HEK_DESKTOP_SESSION_TOKEN", "")
        handler = self._permission_handler
        if handler is None:
            broker = DesktopPermissionBroker(
                self._root,
                session_id=session_id,
                session_token=session_token,
                stop_event=self._stop_event,
            )
            handler = broker
        prompt_handler = self._user_prompt_handler
        if prompt_handler is None:
            prompt_broker = DesktopUserPromptBroker(
                self._root,
                session_id=session_id,
                session_token=session_token,
                stop_event=self._stop_event,
            )
            prompt_handler = prompt_broker
        request = TurnRequest(
            root=self._root,
            agent_id=self._agent_id,
            prompt=self._prompt,
            session_id=session_id,
            session_env=dict(self._session_env),
            resume_session=self._resume_session,
            model=self._model,
            permission_mode=self._permission_mode,
        )
        try:
            runner = AgentTurnRunner(
                driver,
                request,
                permission_handler=handler,
                user_prompt_handler=prompt_handler,
                on_event=self._on_event,
                on_done=self._on_result,
                stop_event=self._stop_event,
            )
        except Exception as exc:  # noqa: BLE001
            self._start_error = str(exc)
            self._finish(
                {
                    "text": "",
                    "is_error": True,
                    "error": self._start_error,
                    "session_id": "",
                    "stop_reason": "",
                }
            )
            return False
        self._runner = runner
        self._start_runlog()
        runner.start()
        return True

    def _start_runlog(self) -> None:
        if not self._root:
            return
        try:
            from hek_core.engine import runlog  # type: ignore[import-not-found]

            recorder = runlog.new_run(
                self._root,
                kind="agent_turn",
                metadata={
                    "agent": self._agent_id,
                    "permission_mode": self._permission_mode,
                    "session_kind": "workspace",
                },
            )
            recorder.artifact("prompt.txt", self._prompt)
            self._run_recorder = recorder
        except Exception:  # noqa: BLE001 - run ledger is best-effort observability
            self._run_recorder = None

    def _record_run_event(self, payload: dict[str, Any]) -> None:
        recorder = self._run_recorder
        if recorder is None:
            return
        try:
            kind = str(payload.get("type") or "")
            if kind == "tool":
                data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
                recorder.event(
                    "tool_call",
                    name=str(payload.get("name") or "tool"),
                    text=str(payload.get("text") or ""),
                    data=data,
                )
            elif kind == "error":
                recorder.event("error", text=str(payload.get("text") or ""))
        except Exception:  # noqa: BLE001 - never break the turn on logging
            pass

    def _finish_runlog(self, payload: dict[str, Any]) -> None:
        recorder = self._run_recorder
        if recorder is None:
            return
        self._run_recorder = None
        try:
            is_error = bool(payload.get("is_error"))
            stop_reason = str(payload.get("stop_reason") or "")
            outcome = (
                "cancelled"
                if stop_reason == "cancelled"
                else ("error" if is_error else "completed")
            )
            text = str(payload.get("text") or "")
            if text:
                recorder.artifact("result.txt", text)
            recorder.finish(
                outcome,
                is_error=is_error,
                stop_reason=stop_reason,
                session_id=str(payload.get("session_id") or ""),
                error=str(payload.get("error") or ""),
            )
        except Exception:  # noqa: BLE001 - ledger failure must not lose the turn result
            pass

    def _on_event(self, event: Any) -> None:
        try:
            payload = event.model_dump() if hasattr(event, "model_dump") else dict(event)
        except Exception:  # noqa: BLE001
            payload = {"type": "status", "text": str(event)}
        self._record_run_event(payload)
        self._queue.put(("event", payload))

    def _on_result(self, result: Any) -> None:
        try:
            payload = result.model_dump() if hasattr(result, "model_dump") else dict(result)
        except Exception:  # noqa: BLE001
            payload = {
                "text": "",
                "is_error": True,
                "error": str(result),
                "session_id": "",
                "stop_reason": "",
            }
        self._finish(payload)

    def _finish(self, payload: dict[str, Any]) -> None:
        if self._done:
            return
        self._finish_runlog(payload)
        self._result = dict(payload)
        self._done = True
        self._queue.put(("done", dict(payload)))

    def drain(self) -> list[tuple[str, Any]]:
        items: list[tuple[str, Any]] = []
        while True:
            try:
                items.append(self._queue.get_nowait())
            except queue.Empty:
                break
        return items

    def cancel(self) -> None:
        self._stop_event.set()
        runner = self._runner
        if runner is not None:
            try:
                runner.cancel()
            except Exception:  # noqa: BLE001
                pass

    def wait(self, timeout: float | None = None) -> bool:
        runner = self._runner
        if runner is not None:
            return bool(runner.wait(timeout))
        return self._done


def create_agent_turn(**kwargs: Any) -> DesktopAgentTurn:
    """Factory used by Desktop controllers; patchable in tests."""
    return DesktopAgentTurn(**kwargs)


__all__ = [
    "DesktopAgentTurn",
    "agent_available",
    "agent_runtime_info",
    "create_agent_turn",
]
