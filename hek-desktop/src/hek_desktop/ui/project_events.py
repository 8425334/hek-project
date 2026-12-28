"""File-watch controller for Core's per-project event stream.

Watches ``<global HEK dir>/events/*.jsonl`` via ``QFileSystemWatcher`` and
delivers newly appended events to pages/wizards without polling. A page owns a
single :class:`ProjectEventHub`; controllers on the page subscribe to it rather
than opening their own watchers.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer
from PySide6.QtWidgets import QWidget


class ProjectEventWatcher(QObject):
    def __init__(
        self,
        parent: QWidget,
        root_provider: Callable[[], object],
        on_events: Callable[[list[dict]], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self._root_provider = root_provider
        self._on_events = on_events
        self._watcher = QFileSystemWatcher(self)
        self._watcher.directoryChanged.connect(self._on_fs_change)
        self._watcher.fileChanged.connect(self._on_fs_change)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(60)
        self._debounce.timeout.connect(self._flush)
        self._root = ""
        self._roots: list[str] = []
        self._offsets: dict[str, int] = {}
        self._watched_dirs: set[str] = set()
        self._watched_files: set[str] = set()

    # ── lifecycle ─────────────────────────────────────────────────────────
    @staticmethod
    def _normalize_roots(raw: object) -> list[str]:
        if raw is None:
            return []
        if isinstance(raw, str):
            items = [raw]
        elif isinstance(raw, (list, tuple, set)):
            items = [str(item) for item in raw if item]
        else:
            items = [str(raw)]
        roots: list[str] = []
        for item in items:
            value = str(item).strip()
            if value and value not in roots:
                roots.append(value)
        return roots

    def _resolve_roots(self) -> list[str]:
        try:
            raw = self._root_provider()
        except Exception:  # noqa: BLE001
            raw = None
        return self._normalize_roots(raw)

    def start(self) -> None:
        self.stop()
        roots = self._resolve_roots()
        if not roots:
            return
        self._roots = roots
        self._root = roots[0]
        events_mod = self._events_module()
        if events_mod is None:
            return
        self._watch_dir(str(events_mod.event_log_dir()))
        for root in roots:
            path = events_mod.event_log_path(root)
            try:
                self._offsets[root] = path.stat().st_size if path.is_file() else 0
            except OSError:
                self._offsets[root] = 0
            if path.is_file():
                self._watch_file(str(path))

    def stop(self) -> None:
        self._debounce.stop()
        for path in list(self._watched_files):
            try:
                self._watcher.removePath(path)
            except Exception:  # noqa: BLE001
                pass
        for path in list(self._watched_dirs):
            try:
                self._watcher.removePath(path)
            except Exception:  # noqa: BLE001
                pass
        self._watched_files.clear()
        self._watched_dirs.clear()
        self._root = ""
        self._roots = []
        self._offsets = {}

    def refresh_now(self) -> None:
        """Process pending log appends immediately."""
        self._flush()

    # ── internals ─────────────────────────────────────────────────────────
    @staticmethod
    def _events_module() -> object | None:
        try:
            from hek_core.engine import events as events_mod  # type: ignore[import-not-found]
        except Exception:  # noqa: BLE001
            return None
        return events_mod

    def _watch_dir(self, path: str) -> None:
        if path in self._watched_dirs:
            return
        try:
            if self._watcher.addPath(path):
                self._watched_dirs.add(path)
        except Exception:  # noqa: BLE001
            pass

    def _watch_file(self, path: str) -> None:
        if path in self._watched_files:
            return
        try:
            if self._watcher.addPath(path):
                self._watched_files.add(path)
        except Exception:  # noqa: BLE001
            pass

    def _on_fs_change(self, *_args: object) -> None:
        if self._roots:
            self._debounce.start()

    def _flush(self) -> None:
        if not self._roots:
            return
        events_mod = self._events_module()
        if events_mod is None:
            return
        directory = str(events_mod.event_log_dir())
        self._watch_dir(directory)
        collected: list[dict] = []
        for root in self._roots:
            path = events_mod.event_log_path(root)
            if path.is_file():
                if str(path) not in self._watched_files:
                    self._watch_file(str(path))
            else:
                self._watched_files.discard(str(path))
            try:
                new_events, new_offset, exists = events_mod.read_events(
                    root, after_offset=self._offsets.get(root, 0)
                )
            except Exception:  # noqa: BLE001
                continue
            if exists:
                self._offsets[root] = new_offset
            if new_events:
                collected.extend(new_events)
        if collected and self._on_events is not None:
            self._on_events(collected)


class ProjectEventHub(QObject):
    """Single per-page event watcher shared by several page controllers."""

    def __init__(
        self,
        parent: QWidget,
        root_provider: Callable[[], object],
    ) -> None:
        super().__init__(parent)
        self._subscribers: list[Callable[[list[dict]], None]] = []
        self._watcher = ProjectEventWatcher(parent, root_provider, self._dispatch)

    def subscribe(self, callback: Callable[[list[dict]], None]) -> None:
        if callback not in self._subscribers:
            self._subscribers.append(callback)

    def unsubscribe(self, callback: Callable[[list[dict]], None]) -> None:
        try:
            self._subscribers.remove(callback)
        except ValueError:
            pass

    @property
    def subscribers(self) -> list[Callable[[list[dict]], None]]:
        return list(self._subscribers)

    def start(self) -> None:
        self._watcher.start()

    def stop(self) -> None:
        self._watcher.stop()

    def refresh_now(self) -> None:
        self._watcher.refresh_now()

    def _dispatch(self, events: list[dict]) -> None:
        for callback in list(self._subscribers):
            try:
                callback(events)
            except RuntimeError:
                # A subscriber's Qt object may already be deleted.
                continue
