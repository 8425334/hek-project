"""Shared agent session monitor for onboarding and upgrade dialogs.

Owns the project event watcher, agent state machine reads (including stale
``ready`` filtering), terminal permission/idle/finishing detection and
process-finished forwarding. Dialogs only react to its signals and own their
UI phases/checks.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QWidget

from ...services.terminal_prompt import (
    IDLE_CONFIRM_DELAY_MS,
    is_agent_idle_prompt,
    is_agent_working,
    is_permission_prompt,
)
from ...ui.project_events import ProjectEventWatcher


class AgentRunMonitor(QObject):
    state_updated = Signal(str, object)
    check_requested = Signal(str)
    permission_changed = Signal(bool)
    finish_settled = Signal()
    terminal_finished = Signal()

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
        self._terminal_panel = terminal_panel
        self._state_provider = state_provider
        self._idle_fallback = bool(idle_fallback)
        self._active = False
        self._state_info: dict[str, Any] | None = None
        self._baseline: tuple[str, str, str] | None = None
        self._finishing = False
        self._idle_snapshot: str | None = None
        self._finish_snapshot: str | None = None
        self._idle_timer = QTimer(self)
        self._idle_timer.setSingleShot(True)
        self._idle_timer.setInterval(IDLE_CONFIRM_DELAY_MS)
        self._idle_timer.timeout.connect(self._on_idle_timeout)
        self._finish_timer = QTimer(self)
        self._finish_timer.setSingleShot(True)
        self._finish_timer.setInterval(IDLE_CONFIRM_DELAY_MS)
        self._finish_timer.timeout.connect(self._on_finish_timeout)
        self._watcher = ProjectEventWatcher(parent, root_provider, self.refresh_from_events)
        terminal_panel.terminal.output_received.connect(self._on_output)
        terminal_panel.process_finished.connect(self._on_process_finished)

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

    # ── lifecycle ─────────────────────────────────────────────────────────
    def start(self) -> None:
        self._active = True
        self._finishing = False
        self._idle_snapshot = None
        self._finish_snapshot = None
        self._state_info = None
        self._baseline = None
        try:
            baseline = self._state_provider()
        except Exception:  # noqa: BLE001
            baseline = None
        if isinstance(baseline, dict) and baseline.get("present") and baseline.get("valid"):
            self._baseline = self._signature(baseline)
        self._state_info = None
        self._watcher.start()
        self.refresh_state()

    def stop(self) -> None:
        self._active = False
        self._finishing = False
        self._idle_timer.stop()
        self._finish_timer.stop()
        self._idle_snapshot = None
        self._finish_snapshot = None
        self._watcher.stop()

    def pause_idle(self) -> None:
        self._idle_timer.stop()
        self._idle_snapshot = None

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
            self._idle_timer.stop()
            self._idle_snapshot = None
            self.check_requested.emit("state")

    # ── finishing ─────────────────────────────────────────────────────────
    def begin_finishing(self) -> None:
        self._finishing = True
        self._finish_snapshot = None
        try:
            self._finish_snapshot = self._terminal_panel.terminal.screen_text()
        except RuntimeError:
            self._finish_snapshot = None
        self._finish_timer.start()

    def cancel_finishing(self) -> None:
        self._finishing = False
        self._finish_timer.stop()
        self._finish_snapshot = None

    def _on_finish_timeout(self) -> None:
        if not self._active or not self._finishing:
            return
        try:
            terminal = self._terminal_panel.terminal
            pending = bool(terminal.has_pending_output())
            screen_text = terminal.screen_text()
        except RuntimeError:
            pending = False
            screen_text = ""
        if pending:
            # Output is already queued for rendering; settle only after it has
            # been painted into the terminal buffer.
            self._finish_timer.start()
            return
        if self._finish_snapshot is not None and screen_text != self._finish_snapshot:
            self._finish_snapshot = screen_text
            self._finish_timer.start()
            return
        if is_permission_prompt(screen_text):
            return
        if is_agent_working(screen_text):
            self._finish_timer.start()
            return
        self._finishing = False
        self.finish_settled.emit()

    # ── terminal output / events ──────────────────────────────────────────
    def _on_output(self, _data: object = None) -> None:
        if not self._active:
            return
        try:
            screen_text = self._terminal_panel.terminal.screen_text()
        except RuntimeError:
            return
        permission = is_permission_prompt(screen_text)
        self.permission_changed.emit(permission)
        if self._finishing:
            if self._finish_snapshot != screen_text:
                self._finish_snapshot = screen_text
                self._finish_timer.start()
            return
        if self._idle_fallback:
            if self.state_tracked():
                self._idle_timer.stop()
                self._idle_snapshot = None
            elif permission or not is_agent_idle_prompt(screen_text):
                self._idle_timer.stop()
                self._idle_snapshot = None
            elif self._idle_snapshot != screen_text:
                self._idle_snapshot = screen_text
                self._idle_timer.start()

    def _on_idle_timeout(self) -> None:
        if not self._active or self._finishing:
            return
        if self.state_tracked():
            self._idle_snapshot = None
            return
        try:
            screen_text = self._terminal_panel.terminal.screen_text()
        except RuntimeError:
            return
        if is_permission_prompt(screen_text) or not is_agent_idle_prompt(screen_text):
            self._idle_snapshot = None
            return
        if self._idle_snapshot is not None and screen_text != self._idle_snapshot:
            self._idle_snapshot = screen_text
            self._idle_timer.start()
            return
        self._idle_snapshot = None
        self.check_requested.emit("idle")

    def refresh_from_events(self, events: list[dict]) -> None:
        if any(
            isinstance(event, dict) and event.get("type") == "onboarding.state"
            for event in events
        ):
            self.refresh_state()

    def _on_process_finished(self) -> None:
        if not self._active:
            return
        self._idle_timer.stop()
        self._idle_snapshot = None
        self.terminal_finished.emit()


__all__ = ["AgentRunMonitor"]
