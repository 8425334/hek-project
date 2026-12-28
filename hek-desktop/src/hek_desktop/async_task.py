"""Minimal QThreadPool + QRunnable helper.

Work is executed off the GUI thread; results come back to the owning page
(which lives on the GUI thread) through queued signal delivery.  Callers pass a
monotonic token and discard responses whose token no longer matches.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal


class AsyncTaskSignals(QObject):
    finished = Signal(int, object)
    failed = Signal(int, object)
    progress = Signal(int, object)


class _Runnable(QRunnable):
    def __init__(self, token: int, fn: Callable[[], Any], signals: AsyncTaskSignals) -> None:
        super().__init__()
        self._token = token
        self._fn = fn
        self._signals = signals

    def run(self) -> None:  # pragma: no cover - exercised through pages
        try:
            result = self._fn()
        except Exception as exc:  # noqa: BLE001 - reported to the GUI thread
            self._emit(self._signals.failed, exc)
        else:
            self._emit(self._signals.finished, result)

    def _emit(self, signal: Any, payload: Any) -> None:
        try:
            signal.emit(self._token, payload)
        except RuntimeError:
            # The owning page was destroyed while the task was still running.
            pass


def submit(token: int, fn: Callable[[], Any], signals: AsyncTaskSignals) -> None:
    """Run ``fn`` on the global thread pool, reporting back via ``signals``."""
    QThreadPool.globalInstance().start(_Runnable(token, fn, signals))


class _ProgressRunnable(QRunnable):
    def __init__(self, token: int, fn: Callable[[Callable[[Any], None]], Any], signals: AsyncTaskSignals) -> None:
        super().__init__()
        self._token = token
        self._fn = fn
        self._signals = signals

    def run(self) -> None:  # pragma: no cover - exercised through pages
        def report(payload: Any) -> None:
            try:
                self._signals.progress.emit(self._token, payload)
            except RuntimeError:
                pass

        try:
            result = self._fn(report)
        except Exception as exc:  # noqa: BLE001 - reported to the GUI thread
            try:
                self._signals.failed.emit(self._token, exc)
            except RuntimeError:
                pass
        else:
            try:
                self._signals.finished.emit(self._token, result)
            except RuntimeError:
                pass


def submit_progress(
    token: int,
    fn: Callable[[Callable[[Any], None]], Any],
    signals: AsyncTaskSignals,
) -> None:
    """Run fn(progress_callback) on the thread pool, reporting progress."""
    QThreadPool.globalInstance().start(_ProgressRunnable(token, fn, signals))
