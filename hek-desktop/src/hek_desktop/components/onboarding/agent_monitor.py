"""Shared structured agent monitor for onboarding and upgrade dialogs.

Owns the project event watcher, agent state machine reads (including stale
``ready`` filtering) and structured turn lifecycle polling. No terminal screen
scraping is involved: completion/checks come from the onboarding state machine
and the driver turn completion signal.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QWidget

from ...ui.project_events import ProjectEventWatcher


class AgentRunMonitor(QObject):
    state_updated = Signal(str, object)
    check_requested = Signal(str)
    finish_settled = Signal()
    terminal_finished = Signal()
    event_received = Signal(object)

    def __init__(
        self,
        parent: QWidget,
        terminal_panel: Any,
        state_provider: Callable[[], dict[str, Any] | None],
        root_provider: Callable[[], str | None],
        *,
        idle_fallback: bool = False,
    ) -> None:
        super().__init__(parent)
        del idle_fallback
        self._terminal_panel = terminal_panel
        self._state_provider = state_provider
        self._active = False
        self._state_info: dict[str, Any] | None = None
        self._baseline: tuple[str, str, str] | None = None
        self._finishing = False
        self._turn: Any | None = None
        self._turn_done = False
        self._turn_result: dict[str, Any] | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(60)
        self._timer.timeout.connect(self._poll_turn)
        self._watcher = ProjectEventWatcher(
            parent, root_provider, self.refresh_from_events
        )

    # ── state accessors ───────────────────────────────────────────────────
    @staticmethod
    def _signature(info: dict[str, Any]) -> tuple[str, str, str]:
        return (
            str(info.get("state") or ""),
            str(info.get("updated_at") or ""),
            str(info.get("message") or ""),
        )

    def state_info(self) -> dict[str, Any] | None:
        return self._state_info

    def state_value(self) -> str | None:
        info = self._state_info
        if not isinstance(info, dict):
            return None
        if not info.get("present") or not info.get("valid"):
            return None
        state = info.get("state")
        return str(state) if isinstance(state, str) and state else None

    def state_tracked(self) -> bool:
        info = self._state_info
        return bool(isinstance(info, dict) and info.get("present") and info.get("valid"))

    def stale_ready(self, info: dict[str, Any] | None) -> bool:
        if not isinstance(info, dict) or str(info.get("state") or "") != "ready":
            return False
        baseline = self._baseline
        if baseline is None or baseline[0] != "ready":
            return False
        return self._signature(info) == baseline

    def fetch_state(self) -> dict[str, Any] | None:
        if not self._active:
            return self._state_info
        try:
            info = self._state_provider()
        except Exception:  # noqa: BLE001 - state read is best-effort
            info = None
        if isinstance(info, dict):
            self._state_info = dict(info)
            return self._state_info
        return self._state_info if isinstance(self._state_info, dict) else None

    @property
    def turn_result(self) -> dict[str, Any] | None:
        return dict(self._turn_result) if isinstance(self._turn_result, dict) else None

    @property
    def turn_running(self) -> bool:
        turn = self._turn
        if turn is None or self._turn_done:
            return False
        return True

    # ── lifecycle ─────────────────────────────────────────────────────────
    def start(self, turn: Any | None = None) -> None:
        self._active = True
        self._finishing = False
        self._state_info = None
        self._baseline = None
        self._turn = turn
        self._turn_done = False
        self._turn_result = None
        try:
            baseline = self._state_provider()
        except Exception:  # noqa: BLE001
            baseline = None
        if isinstance(baseline, dict) and baseline.get("present") and baseline.get("valid"):
            self._baseline = self._signature(baseline)
        self._state_info = None
        self._watcher.start()
        self.refresh_state()
        if turn is not None:
            if getattr(turn, "done", False):
                result = getattr(turn, "result", None)
                if isinstance(result, dict):
                    self._on_turn_done(dict(result))
            else:
                self._timer.start()

    def stop(self) -> None:
        self._active = False
        self._finishing = False
        self._timer.stop()
        self._watcher.stop()
        turn = self._turn
        self._turn = None
        if turn is not None:
            try:
                turn.cancel()
            except Exception:  # noqa: BLE001 - cleanup is best-effort
                pass

    def pause_idle(self) -> None:
        """Compatibility no-op: structured turns have no screen idle heuristic."""

    def refresh_state(self) -> None:
        if not self._active:
            return
        info = self.fetch_state()
        if not isinstance(info, dict) or not info.get("present") or not info.get("valid"):
            return
        state = str(info.get("state") or "")
        self.state_updated.emit(state, info)
        if state in ("ready", "failed", "blocked"):
            if self.stale_ready(info):
                return
            if self._finishing:
                return
            self.check_requested.emit("state")

    # ── finishing ─────────────────────────────────────────────────────────
    def begin_finishing(self) -> None:
        self._finishing = True
        if self._turn is None or self._turn_done:
            QTimer.singleShot(0, self._emit_finish_settled)

    def cancel_finishing(self) -> None:
        self._finishing = False

    def _emit_finish_settled(self) -> None:
        if not self._active:
            return
        self._finishing = False
        self.finish_settled.emit()

    # ── structured turn polling ───────────────────────────────────────────
    def _poll_turn(self) -> None:
        if not self._active:
            self._timer.stop()
            return
        turn = self._turn
        if turn is None:
            self._timer.stop()
            return
        try:
            items = turn.drain()
        except Exception:  # noqa: BLE001
            items = []
        for kind, payload in items:
            if kind == "event" and isinstance(payload, dict):
                self._on_turn_event(payload)
            elif kind == "done" and isinstance(payload, dict):
                self._on_turn_done(payload)
        if self._turn_done:
            self._timer.stop()

    def _feed_terminal(self, text: str) -> None:
        if not text:
            return
        panel = self._terminal_panel
        if panel is None:
            return
        try:
            panel.terminal.feed_data(text.replace("\n", "\r\n"))
        except (RuntimeError, AttributeError):
            pass

    def _on_turn_event(self, payload: dict[str, Any]) -> None:
        kind = str(payload.get("type") or "")
        text = str(payload.get("text") or "")
        if kind == "message":
            self._feed_terminal(text)
        elif kind == "tool":
            name = str(payload.get("name") or text or "tool")
            self._feed_terminal(f"\n[tool] {name}\n")
        elif kind == "error":
            self._feed_terminal(f"\n[error] {text}\n")
        elif kind == "status" and text:
            self._feed_terminal(f"\n[status] {text}\n")
        self.event_received.emit(dict(payload))

    def _on_turn_done(self, payload: dict[str, Any]) -> None:
        if self._turn_done:
            return
        self._turn_done = True
        self._turn_result = dict(payload)
        self._timer.stop()
        if self._finishing:
            self._finishing = False
            self.finish_settled.emit()
        else:
            self.terminal_finished.emit()

    def refresh_from_events(self, events: list[dict]) -> None:
        if any(
            isinstance(event, dict) and event.get("type") == "onboarding.state"
            for event in events
        ):
            self.refresh_state()


__all__ = ["AgentRunMonitor"]
