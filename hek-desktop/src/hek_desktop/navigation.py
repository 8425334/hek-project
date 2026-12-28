"""Page keys and the Navigator used for all communication between pages.

Pages never import each other and never reach into the main window; they only
call ``Navigator.go(...)`` / emit ``Navigator`` signals.  The main window owns
persistence concerns (such as the last opened workspace).
"""

from __future__ import annotations

from enum import IntEnum
from typing import Any

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QStackedWidget, QWidget


class PageKey(IntEnum):
    """Indexes into the main window's QStackedWidget."""

    WORKSPACE_LIST = 0  # home: select or create a workspace
    WORKSPACE_OVERVIEW = 1  # workspace scope overview: projects, lifecycle, requests
    PROJECT_DETAIL = 2
    SETTINGS = 3  # settings page (separate page with back navigation)
    REQUIREMENT_DETAIL = 4  # requirement working area (separate page)
    REQUIREMENT_CREATE = 5  # pre-creation discussion and draft confirmation page


class Navigator(QObject):
    status_message = Signal(str, int)
    page_changed = Signal(object)
    navigated = Signal(object, dict)
    open_settings_requested = Signal()

    def __init__(self, stack: QStackedWidget, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._stack = stack
        self._pages: dict[PageKey, QWidget] = {}
        self._current: PageKey | None = None

    @property
    def current(self) -> PageKey | None:
        return self._current

    def register(self, key: PageKey, page: QWidget) -> None:
        self._pages[PageKey(key)] = page
        self._stack.addWidget(page)

    def page(self, key: PageKey) -> QWidget:
        return self._pages[PageKey(key)]

    def go(self, key: PageKey, **kwargs: Any) -> None:
        target_key = PageKey(key)
        if target_key not in self._pages:
            return
        previous = self._pages.get(self._current) if self._current is not None else None
        if previous is not None:
            on_leave = getattr(previous, "on_leave", None)
            if callable(on_leave):
                on_leave()
        self._current = target_key
        target = self._pages[target_key]
        self._stack.setCurrentWidget(target)
        self.navigated.emit(target_key, dict(kwargs))
        self.page_changed.emit(target_key)
        on_enter = getattr(target, "on_enter", None)
        if callable(on_enter):
            on_enter(**kwargs)

    def status(self, message: str, timeout_ms: int = 5000) -> None:
        self.status_message.emit(message, timeout_ms)

    def open_settings(self) -> None:
        self.open_settings_requested.emit()
