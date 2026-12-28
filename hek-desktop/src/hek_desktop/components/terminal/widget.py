"""PTY-backed terminal widget rendered with pyte (ANSI screen emulator)."""

from __future__ import annotations

import unicodedata
from collections import deque
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QPointF, QRectF, QThread, QTimer, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QKeyEvent,
    QLinearGradient,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import QApplication, QMenu, QWidget

from ...i18n import tr
from ...services.terminal_session import TerminalSession, create_pty_session

try:  # pragma: no cover - dependency is declared in pyproject
    import pyte
except Exception:  # pragma: no cover
    pyte = None  # type: ignore[assignment]

try:
    from wcwidth import wcwidth as _wcwidth

    def _char_width(char: str) -> int:
        return int(_wcwidth(char))

except Exception:  # pragma: no cover - fallback when wcwidth is unavailable

    def _char_width(char: str) -> int:
        if not char:
            return 0
        return 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1

# Warp-inspired dark palette: deep navy canvas, soft white text and a vivid
# 16-colour ANSI set (Tokyo Night style) for rich CLI output.
_BG_TOP = "#141A26"
_BG = "#0E1117"
_BORDER = "#263041"
_FG = "#E6EDF3"
_CURSOR_COLOR = "#7AA2F7"
_SELECTION_BG = QColor(122, 162, 247, 76)
_PAD_X = 16.0
_PAD_Y = 12.0
_DEFAULT_FONT_SIZE = 14
_SCROLLBACK_LIMIT = 5000
_SCROLLBAR_WIDTH = 4.0
_ANSI_16 = (
    "#1B2230",  # black
    "#F7768E",  # red
    "#9ECE6A",  # green
    "#E0AF68",  # yellow
    "#7AA2F7",  # blue
    "#BB9AF7",  # magenta
    "#7DCFFF",  # cyan
    "#C0CAF5",  # white
    "#565F89",  # bright black
    "#FF899D",  # bright red
    "#B9F27C",  # bright green
    "#FFC777",  # bright yellow
    "#8FB3FF",  # bright blue
    "#C7A9FF",  # bright magenta
    "#9BE8FF",  # bright cyan
    "#FFFFFF",  # bright white
)
_ANSI_COLORS = {
    "black": _ANSI_16[0],
    "red": _ANSI_16[1],
    "green": _ANSI_16[2],
    "brown": _ANSI_16[3],
    "yellow": _ANSI_16[3],
    "blue": _ANSI_16[4],
    "magenta": _ANSI_16[5],
    "cyan": _ANSI_16[6],
    "white": _ANSI_16[7],
    "brightblack": _ANSI_16[8],
    "brightred": _ANSI_16[9],
    "brightgreen": _ANSI_16[10],
    "brightyellow": _ANSI_16[11],
    "brightblue": _ANSI_16[12],
    "brightmagenta": _ANSI_16[13],
    "brightcyan": _ANSI_16[14],
    "brightwhite": _ANSI_16[15],
}
_ARROW_CODES: dict[int, str] = {
    int(Qt.Key.Key_Up): "A",
    int(Qt.Key.Key_Down): "B",
    int(Qt.Key.Key_Right): "C",
    int(Qt.Key.Key_Left): "D",
}
_TILDE_CODES: dict[int, str] = {
    int(Qt.Key.Key_Insert): "2",
    int(Qt.Key.Key_Delete): "3",
    int(Qt.Key.Key_PageUp): "5",
    int(Qt.Key.Key_PageDown): "6",
}


SessionFactory = Callable[[list[str], str, int, int, dict[str, str] | None], TerminalSession]


def _filter_terminal_input(data: bytes, pending: bytes) -> tuple[bytes, bytes]:
    """Drop non-SGR private CSI sequences ending in ``m`` (e.g. ``CSI > 4;2 m``).

    Such sequences are keyboard-protocol negotiation (modifyOtherKeys), not
    colour/style commands. pyte treats any CSI ending in ``m`` as SGR and
    would otherwise leave the underline attribute permanently enabled,
    underlining all subsequent text.
    """
    data = pending + data
    out = bytearray()
    index = 0
    length = len(data)
    while index < length:
        if data[index] == 0x1B and index + 1 < length and data[index + 1] == 0x5B:
            cursor = index + 2
            if cursor < length and data[cursor] in b"<=>?":
                cursor += 1
                while cursor < length and data[cursor] in b"0123456789;:":
                    cursor += 1
                if cursor >= length:
                    return bytes(out), data[index:]
                if data[cursor] == 0x6D:  # final 'm' -> ignore, not SGR
                    index = cursor + 1
                    continue
                out.extend(data[index : cursor + 1])
                index = cursor + 1
                continue
            out.extend(data[index : index + 2])
            index += 2
            continue
        out.append(data[index])
        index += 1
    return bytes(out), b""


if pyte is not None:

    class _ScrollbackScreen(pyte.Screen):
        """pyte Screen that retains scrolled-off lines with stable global rows."""

        def __init__(self, columns: int, lines: int, history: int = _SCROLLBACK_LIMIT) -> None:
            self.scrollback: deque[tuple[Any, ...]] = deque(maxlen=history)
            self.history_base = 0
            super().__init__(columns, lines)

        def index(self) -> None:
            top, bottom = self.margins or (0, self.lines - 1)
            if self.cursor.y == bottom:
                if len(self.scrollback) == self.scrollback.maxlen:
                    self.history_base += 1
                row = self.buffer[top]
                blank = self.default_char
                self.scrollback.append(
                    tuple(row.get(x, blank) for x in range(self.columns))
                )
            super().index()

        def resize(self, lines: int | None = None, columns: int | None = None) -> None:
            new_lines = lines or self.lines
            new_columns = columns or self.columns
            if new_lines == self.lines and new_columns == self.columns:
                return
            if new_lines < self.lines:
                # Preserve top content (logs stay visible) instead of clipping
                # rows from the top when the terminal gets shorter.
                for y in range(new_lines, self.lines):
                    self.buffer.pop(y, None)
                if new_columns != self.columns:
                    if new_columns < self.columns:
                        for line in self.buffer.values():
                            for x in range(new_columns, self.columns):
                                line.pop(x, None)
                    self.columns = new_columns
                self.lines = new_lines
                self.cursor.y = min(self.cursor.y, max(0, new_lines - 1))
                self.cursor.x = min(self.cursor.x, max(0, new_columns - 1))
                self.set_margins()
                self.dirty.update(range(new_lines))
                return
            super().resize(new_lines, new_columns)
            self.cursor.y = min(self.cursor.y, max(0, self.lines - 1))
            self.cursor.x = min(self.cursor.x, max(0, self.columns - 1))

        def reset(self) -> None:
            super().reset()
            self.scrollback.clear()
            self.history_base = 0

        def erase_in_display(self, how: int = 0, *args: Any, **kwargs: Any) -> None:
            super().erase_in_display(how, *args, **kwargs)
            if how == 3:
                self.scrollback.clear()
                self.history_base = 0

else:  # pragma: no cover - pyte is a declared dependency
    _ScrollbackScreen = None  # type: ignore[assignment,misc]


class _ReaderThread(QThread):
    data_received = Signal(object)
    session_ended = Signal()

    def __init__(self, session: TerminalSession, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._session = session
        self._running = True
        self._pending = 0

    def stop(self) -> None:
        self._running = False

    @property
    def pending(self) -> int:
        return self._pending

    def run(self) -> None:  # pragma: no cover - exercised through the widget
        try:
            # Always attempt one read before honoring stop: buffered PTY output
            # produced before exit/termination must be drained, not discarded.
            while True:
                data = self._session.read(4096)
                if not data:
                    if not self._running or not self._session.is_alive:
                        break
                    continue
                self._pending += 1
                try:
                    self.data_received.emit(bytes(data))
                except RuntimeError:
                    self._pending = max(0, self._pending - 1)
                    break
        finally:
            try:
                self.session_ended.emit()
            except RuntimeError:
                pass


class TerminalWidget(QWidget):
    """Interactive terminal view backed by a PTY session and pyte screen."""

    running_changed = Signal(bool)
    output_received = Signal(object)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        cols: int = 80,
        rows: int = 24,
        session_factory: SessionFactory | None = None,
        font_size: int = _DEFAULT_FONT_SIZE,
    ) -> None:
        super().__init__(parent)
        self._session_factory = session_factory or create_pty_session
        self._session: TerminalSession | None = None
        self._reader: _ReaderThread | None = None
        self._running = False
        self._argv: list[str] = []
        self._cwd = ""
        self._selection_anchor: tuple[int, int] | None = None
        self._selection_cursor: tuple[int, int] | None = None
        self._selection_enabled = False
        self._selecting = False
        self._scroll_offset = 0
        self._wheel_accum = 0.0
        self._pending_input = b""
        self._scrollbar_dragging = False
        self._scrollbar_drag_offset = 0.0
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)
        self.setCursor(Qt.CursorShape.IBeamCursor)
        self.setMinimumSize(480, 280)
        self._cursor_blink_on = True
        self._cursor_timer = QTimer(self)
        self._cursor_timer.setInterval(530)
        self._cursor_timer.timeout.connect(self._on_cursor_blink)

        self._font = QFont()
        self._font.setFamilies(
            [
                "Cascadia Mono",
                "JetBrains Mono",
                "Consolas",
                "DejaVu Sans Mono",
                "Courier New",
                "MiSans",
                "Segoe UI Symbol",
                "Noto Sans Symbols 2",
                "Segoe UI Emoji",
                "monospace",
            ]
        )
        self._font.setStyleHint(QFont.StyleHint.Monospace)
        self._font.setPixelSize(font_size)
        self._font.setWeight(QFont.Weight.Medium)
        self._font_variants: dict[tuple[bool, bool], QFont] = {}
        self._cell_w, self._cell_h = self._measure_cell()

        self._cols = max(20, cols)
        self._rows = max(5, rows)
        if pyte is not None and _ScrollbackScreen is not None:
            self._screen = _ScrollbackScreen(self._cols, self._rows)
            self._stream = pyte.ByteStream(self._screen)
        else:  # pragma: no cover - pyte is a declared dependency
            self._screen = None
            self._stream = None
            self._fallback_lines: list[str] = []

    # ── public state ──────────────────────────────────────────────────────
    @property
    def running(self) -> bool:
        return self._running

    def has_pending_output(self) -> bool:
        """True while reader output signals are still queued for rendering."""
        reader = self._reader
        return bool(reader is not None and reader.pending > 0)

    @property
    def argv(self) -> list[str]:
        return list(self._argv)

    @property
    def cwd(self) -> str:
        return self._cwd

    @property
    def columns(self) -> int:
        return self._cols

    @property
    def rows(self) -> int:
        return self._rows

    def display_lines(self) -> list[str]:
        if self._screen is None:
            return list(getattr(self, "_fallback_lines", []))
        # Do not use ``pyte.Screen.display``: pyte indexes ``char[0]`` for every
        # cell, which raises IndexError when a wide-char stub cell (data ``""``)
        # is left behind after its leading cell was overwritten. ``_line_text``
        # already skips empty stub cells and handles wide glyphs safely.
        cols = self._screen.columns
        start = self._screen.history_base + len(self._screen.scrollback)
        lines: list[str] = []
        for row in range(self._screen.lines):
            lines.append(self._line_text(self._row_at(start + row), cols))
        return lines

    def screen_text(self) -> str:
        return "\n".join(self.display_lines())

    def transcript_text(self, *, max_lines: int = 1000) -> str:
        """Return scrollback + current screen as plain text for live output views."""
        if self._screen is None:
            return "\n".join(getattr(self, "_fallback_lines", []))
        cols = self._screen.columns
        total = len(self._screen.scrollback) + self._screen.lines
        start_row = self._screen.history_base + max(0, total - max_lines)
        lines: list[str] = []
        for row in range(max(0, total - max_lines), total):
            lines.append(self._line_text(self._row_at(start_row + row), cols).rstrip())
        while lines and not lines[-1]:
            lines.pop()
        return "\n".join(lines)

    def viewport_text(self) -> str:
        """Return the currently visible viewport (history + live screen)."""
        if self._screen is None:
            return self.screen_text()
        start = self._visible_start_row()
        cols = self._screen.columns
        lines: list[str] = []
        for display_row in range(self._screen.lines):
            line = self._row_at(start + display_row)
            lines.append(self._line_text(line, cols))
        return "\n".join(lines)

    def _line_text(
        self,
        line: object | None,
        cols: int,
        first_col: int = 0,
        last_col: int | None = None,
    ) -> str:
        """Extract text from a row, skipping pyte's empty wide-char stub cells."""
        if last_col is None:
            last_col = cols - 1
        parts: list[str] = []
        for col in range(max(0, first_col), min(cols - 1, last_col) + 1):
            cell = self._row_cell(line, col)
            data = getattr(cell, "data", "") or ""
            if data == "":
                continue
            parts.append(data)
        return "".join(parts).rstrip()

    # ── process lifecycle ─────────────────────────────────────────────────
    def start_process(
        self,
        argv: list[str],
        cwd: str,
        env: dict[str, str] | None = None,
    ) -> bool:
        self.stop_process()
        # A new process resets the screen; drop any old reader reference so
        # stale queued signals cannot leak into the fresh session.
        self._reader = None
        self._argv = list(argv)
        self._cwd = str(cwd)
        self._reset_screen()
        try:
            session = self._session_factory(
                list(argv), str(cwd), self._cols, self._rows, env
            )
        except Exception as exc:  # noqa: BLE001 - show error inside terminal
            self.feed_data(f"\r\n[terminal error] {exc}\r\n".encode("utf-8"))
            self._running = False
            self.running_changed.emit(False)
            return False
        self._session = session
        self._running = True
        self._cursor_blink_on = True
        self._cursor_timer.start()
        reader = _ReaderThread(session, self)
        reader.data_received.connect(self._on_data)
        reader.session_ended.connect(self._on_session_ended)
        reader.start()
        self._reader = reader
        self.running_changed.emit(True)
        self.update()
        return True

    def stop_process(self) -> None:
        reader = self._reader
        session = self._session
        self._session = None
        was_running = self._running
        if reader is not None:
            reader.stop()
        if session is not None:
            try:
                session.terminate()
            except Exception:  # noqa: BLE001
                pass
        # Let the reader drain output that was already buffered by the PTY
        # before closing the session. The reader reference stays in place so
        # queued data_received signals are still accepted and rendered.
        if reader is not None and reader.isRunning():
            reader.wait(800)
        if session is not None:
            try:
                session.close()
            except Exception:  # noqa: BLE001
                pass
        if reader is not None and reader.isRunning():
            reader.wait(300)
        self._running = False
        self._cursor_timer.stop()
        self._cursor_blink_on = True
        if was_running:
            self.running_changed.emit(False)
        self.update()

    def _on_cursor_blink(self) -> None:
        if not self._running:
            self._cursor_timer.stop()
            return
        self._cursor_blink_on = not self._cursor_blink_on
        self.update()

    def _wake_cursor(self) -> None:
        self._cursor_blink_on = True
        if self._running:
            self._cursor_timer.start()
        self.update()

    def write_input(self, data: bytes) -> None:
        if self._session is not None and self._running:
            self._session.write(data)

    def feed_data(self, data: bytes | str) -> None:
        payload = data.encode("utf-8", errors="replace") if isinstance(data, str) else bytes(data)
        before_total = self._content_epoch()
        if self._stream is not None:
            filtered, self._pending_input = _filter_terminal_input(
                payload, self._pending_input
            )
            if filtered:
                self._stream.feed(filtered)
        else:  # pragma: no cover
            self._fallback_lines.append(payload.decode("utf-8", errors="replace"))
        added = self._content_epoch() - before_total
        if added > 0 and self._scroll_offset > 0:
            max_offset = self._max_scroll_offset()
            self._scroll_offset = min(max_offset, self._scroll_offset + added)
        self.update()

    def _content_epoch(self) -> int:
        if self._screen is None:
            return 0
        return self._screen.history_base + len(self._screen.scrollback)

    # ── scrollback ────────────────────────────────────────────────────────
    @property
    def scroll_offset(self) -> int:
        return self._scroll_offset

    @property
    def scrollback_length(self) -> int:
        if self._screen is None:
            return 0
        return len(self._screen.scrollback)

    def _max_scroll_offset(self) -> int:
        if self._screen is None:
            return 0
        return len(self._screen.scrollback)

    def scroll_up(self, lines: int = 1) -> None:
        if self._screen is None:
            return
        offset = min(self._max_scroll_offset(), self._scroll_offset + max(0, int(lines)))
        if offset != self._scroll_offset:
            self._scroll_offset = offset
            self.update()

    def scroll_down(self, lines: int = 1) -> None:
        offset = max(0, self._scroll_offset - max(0, int(lines)))
        if offset != self._scroll_offset:
            self._scroll_offset = offset
            self.update()

    def scroll_to_bottom(self) -> None:
        if self._scroll_offset != 0:
            self._scroll_offset = 0
            self.update()

    # ── selection / clipboard ─────────────────────────────────────────────
    @property
    def has_selection(self) -> bool:
        return self._selection_enabled and self._selection_anchor is not None

    def _selection_bounds(self) -> tuple[tuple[int, int], tuple[int, int]] | None:
        if not self.has_selection:
            return None
        anchor = self._selection_anchor
        cursor = self._selection_cursor or anchor
        if anchor is None:
            return None
        return (anchor, cursor) if anchor <= cursor else (cursor, anchor)

    def _is_cell_selected(self, row: int, col: int) -> bool:
        bounds = self._selection_bounds()
        if bounds is None:
            return False
        start, end = bounds
        return start <= (row, col) <= end

    def _selection_run(self, global_row: int, cols: int) -> tuple[int, int] | None:
        bounds = self._selection_bounds()
        if bounds is None:
            return None
        start, end = bounds
        start_row, start_col = start
        end_row, end_col = end
        if global_row < start_row or global_row > end_row:
            return None
        first = max(0, start_col if global_row == start_row else 0)
        last = min(cols - 1, end_col if global_row == end_row else cols - 1)
        if last < first:
            return None
        return first, last

    def _visible_start_row(self) -> int:
        if self._screen is None:
            return 0
        return (
            self._screen.history_base
            + len(self._screen.scrollback)
            - self._scroll_offset
        )

    def _row_at(self, global_row: int) -> object | None:
        if self._screen is None:
            return None
        index = global_row - self._screen.history_base
        if index < 0:
            return None
        history_count = len(self._screen.scrollback)
        if index < history_count:
            return self._screen.scrollback[index]
        screen_row = index - history_count
        if 0 <= screen_row < self._screen.lines:
            return self._screen.buffer[screen_row]
        return None

    def _row_cell(self, line: object | None, col: int) -> object:
        blank = self._screen.default_char if self._screen is not None else None
        if line is None:
            return blank
        if isinstance(line, tuple):
            return line[col] if 0 <= col < len(line) else blank
        try:
            return line[col]  # type: ignore[index]
        except (KeyError, IndexError):
            return blank

    def _cell_char(self, global_row: int, col: int) -> str:
        cell = self._row_cell(self._row_at(global_row), col)
        return getattr(cell, "data", None) or " "

    def copy_selection(self) -> bool:
        text = self.selected_text()
        if not text:
            return False
        clipboard = QApplication.clipboard()
        if clipboard is None:
            return False
        clipboard.setText(text)
        return True

    def selected_text(self) -> str:
        bounds = self._selection_bounds()
        if bounds is None or self._screen is None:
            return ""
        start, end = bounds
        start_row, start_col = start
        end_row, end_col = end
        cols = self._screen.columns
        first_content = self._screen.history_base
        last_content = (
            first_content + len(self._screen.scrollback) + self._screen.lines - 1
        )
        start_row = max(start_row, first_content)
        end_row = min(end_row, last_content)
        if start_row > end_row:
            return ""
        lines: list[str] = []
        for row in range(start_row, end_row + 1):
            first_col = max(0, start_col if row == start_row else 0)
            last_col = min(cols - 1, end_col if row == end_row else cols - 1)
            line = self._row_at(row)
            lines.append(self._line_text(line, cols, first_col, last_col))
        return "\n".join(lines).rstrip()

    def select_all(self) -> None:
        if self._screen is None:
            return
        first_row = self._screen.history_base
        last_row = (
            first_row + len(self._screen.scrollback) + self._screen.lines - 1
        )
        self._selection_anchor = (first_row, 0)
        self._selection_cursor = (last_row, self._screen.columns - 1)
        self._selection_enabled = True
        self.update()

    def clear_selection(self) -> None:
        self._selection_anchor = None
        self._selection_cursor = None
        self._selection_enabled = False
        self._selecting = False
        self.update()

    def _cell_at(self, x: float, y: float) -> tuple[int, int]:
        cols = self._screen.columns if self._screen is not None else self._cols
        rows = self._screen.lines if self._screen is not None else self._rows
        col = int((x - _PAD_X) / max(1.0, self._cell_w))
        display_row = int((y - _PAD_Y) / max(1.0, self._cell_h))
        col = max(0, min(cols - 1, col))
        display_row = max(0, min(rows - 1, display_row))
        return self._visible_start_row() + display_row, col

    def _word_range(self, global_row: int, col: int) -> tuple[int, int]:
        cols = self._screen.columns if self._screen is not None else self._cols
        start = col
        end = col
        if self._cell_char(global_row, col).isspace():
            return start, end
        while start > 0 and not self._cell_char(global_row, start - 1).isspace():
            start -= 1
        while end < cols - 1 and not self._cell_char(global_row, end + 1).isspace():
            end += 1
        return start, end

    def paste_clipboard(self) -> bool:
        clipboard = QApplication.clipboard()
        text = clipboard.text() if clipboard is not None else ""
        if not text:
            return False
        normalized = text.replace("\r\n", "\r").replace("\n", "\r")
        self.write_input(normalized.encode("utf-8"))
        self.update()
        return True

    # ── internals ─────────────────────────────────────────────────────────
    def _reset_screen(self) -> None:
        self._selection_anchor = None
        self._selection_cursor = None
        self._selection_enabled = False
        self._selecting = False
        self._scroll_offset = 0
        self._wheel_accum = 0.0
        self._pending_input = b""
        self._scrollbar_dragging = False
        if self._screen is not None:
            self._screen.reset()
            self._screen.resize(self._rows, self._cols)
        else:  # pragma: no cover
            self._fallback_lines = []

    def _on_data(self, data: object) -> None:
        sender = self.sender()
        if sender is not None and sender is not self._reader:
            return
        if isinstance(sender, _ReaderThread):
            sender._pending = max(0, sender._pending - 1)
        if isinstance(data, (bytes, bytearray)):
            payload = bytes(data)
        elif isinstance(data, str):
            payload = data.encode("utf-8", errors="replace")
        else:
            return
        self.feed_data(payload)
        try:
            self.output_received.emit(payload)
        except RuntimeError:
            pass

    def _on_session_ended(self) -> None:
        sender = self.sender()
        if sender is not None and sender is not self._reader:
            return
        if self._running:
            self._running = False
            self._cursor_timer.stop()
            self.running_changed.emit(False)
        self.update()

    def _measure_cell(self) -> tuple[float, float]:
        metrics = QFontMetricsF(self._font)
        width = max(6.0, metrics.horizontalAdvance("M"))
        height = max(16.0, metrics.height() + 5.0)
        return width, height

    def _visible_columns(self) -> int:
        return max(20, int((max(1, self.width() - 2 * _PAD_X)) / self._cell_w))

    def _visible_rows(self) -> int:
        return max(5, int((max(1, self.height() - 2 * _PAD_Y)) / self._cell_h))

    def resizeEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)  # type: ignore[arg-type]
        cols = self._visible_columns()
        rows = self._visible_rows()
        if cols == self._cols and rows == self._rows:
            return
        self._cols = cols
        self._rows = rows
        if self._screen is not None:
            self._screen.resize(rows, cols)
        if self._session is not None:
            try:
                self._session.resize(cols, rows)
            except Exception:  # noqa: BLE001
                pass
        self.update()

    def _scrollbar_geometry(self) -> tuple[float, float, float, float] | None:
        if self._screen is None:
            return None
        history_count = len(self._screen.scrollback)
        if history_count <= 0:
            return None
        lines = self._screen.lines
        track_top = _PAD_Y
        track_h = max(1.0, lines * self._cell_h)
        total = history_count + lines
        thumb_h = min(track_h, max(24.0, track_h * lines / max(1, total)))
        ratio = (history_count - self._scroll_offset) / history_count
        ratio = max(0.0, min(1.0, ratio))
        thumb_y = track_top + (track_h - thumb_h) * ratio
        return track_top, track_h, thumb_y, thumb_h

    def _scrollbar_hit(self, x: float) -> bool:
        return (
            self._scrollbar_geometry() is not None
            and x >= self.width() - _PAD_X - 2.0
        )

    def _scrollbar_scroll_to(self, y: float) -> None:
        geometry = self._scrollbar_geometry()
        if geometry is None or self._screen is None:
            return
        track_top, track_h, _thumb_y, thumb_h = geometry
        history_count = len(self._screen.scrollback)
        usable = max(1.0, track_h - thumb_h)
        ratio = (y - self._scrollbar_drag_offset - track_top) / usable
        ratio = max(0.0, min(1.0, ratio))
        top_line = ratio * history_count
        offset = int(round(history_count - top_line))
        offset = max(0, min(history_count, offset))
        if offset != self._scroll_offset:
            self._scroll_offset = offset
            self.update()

    def wheelEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        pixel = event.pixelDelta().y()  # type: ignore[attr-defined]
        if pixel:
            self._wheel_accum += pixel
            steps = int(self._wheel_accum / max(1.0, self._cell_h))
            self._wheel_accum -= steps * self._cell_h
        else:
            angle = event.angleDelta().y()  # type: ignore[attr-defined]
            steps = int(angle / 120.0 * 3)
            if steps == 0 and angle:
                steps = 1 if angle > 0 else -1
        if steps > 0:
            self.scroll_up(steps)
        elif steps < 0:
            self.scroll_down(-steps)
        event.accept()  # type: ignore[attr-defined]

    def mousePressEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        self._wake_cursor()
        if getattr(event, "button", lambda: None)() == Qt.MouseButton.LeftButton:
            pos = event.position()  # type: ignore[attr-defined]
            geometry = self._scrollbar_geometry()
            if geometry is not None and self._scrollbar_hit(pos.x()):
                _track_top, _track_h, thumb_y, thumb_h = geometry
                self._scrollbar_dragging = True
                if thumb_y <= pos.y() <= thumb_y + thumb_h:
                    self._scrollbar_drag_offset = pos.y() - thumb_y
                else:
                    self._scrollbar_drag_offset = thumb_h / 2.0
                    self._scrollbar_scroll_to(pos.y())
                self._selecting = False
                event.accept()  # type: ignore[attr-defined]
                return
            cell = self._cell_at(pos.x(), pos.y())
            self._selection_anchor = cell
            self._selection_cursor = cell
            self._selection_enabled = False
            self._selecting = True
            self.update()
            event.accept()  # type: ignore[attr-defined]
            return
        super().mousePressEvent(event)  # type: ignore[arg-type]

    def mouseMoveEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        if self._scrollbar_dragging and (
            event.buttons() & Qt.MouseButton.LeftButton  # type: ignore[attr-defined]
        ):
            pos = event.position()  # type: ignore[attr-defined]
            self._scrollbar_scroll_to(pos.y())
            event.accept()  # type: ignore[attr-defined]
            return
        if self._selecting and (
            event.buttons() & Qt.MouseButton.LeftButton  # type: ignore[attr-defined]
        ):
            pos = event.position()  # type: ignore[attr-defined]
            cell = self._cell_at(pos.x(), pos.y())
            if cell != self._selection_cursor:
                self._selection_cursor = cell
                self._selection_enabled = True
                self.update()
            event.accept()  # type: ignore[attr-defined]
            return
        super().mouseMoveEvent(event)  # type: ignore[arg-type]

    def mouseReleaseEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        if (
            self._scrollbar_dragging
            and getattr(event, "button", lambda: None)() == Qt.MouseButton.LeftButton
        ):
            self._scrollbar_dragging = False
            self.update()
            event.accept()  # type: ignore[attr-defined]
            return
        if (
            self._selecting
            and getattr(event, "button", lambda: None)() == Qt.MouseButton.LeftButton
        ):
            pos = event.position()  # type: ignore[attr-defined]
            cell = self._cell_at(pos.x(), pos.y())
            self._selection_cursor = cell
            self._selecting = False
            if self._selection_anchor is not None and self._selection_anchor != cell:
                self._selection_enabled = True
            self.update()
            event.accept()  # type: ignore[attr-defined]
            return
        super().mouseReleaseEvent(event)  # type: ignore[arg-type]

    def mouseDoubleClickEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        if (
            self._screen is not None
            and getattr(event, "button", lambda: None)() == Qt.MouseButton.LeftButton
        ):
            pos = event.position()  # type: ignore[attr-defined]
            row, col = self._cell_at(pos.x(), pos.y())
            start, end = self._word_range(row, col)
            self._selection_anchor = (row, start)
            self._selection_cursor = (row, end)
            self._selection_enabled = True
            self._selecting = False
            self.update()
            event.accept()  # type: ignore[attr-defined]
            return
        super().mouseDoubleClickEvent(event)  # type: ignore[arg-type]

    def contextMenuEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        menu = QMenu(self)
        copy_action = menu.addAction(tr("terminal.copy"))
        copy_action.setEnabled(self.has_selection)
        copy_action.triggered.connect(self.copy_selection)
        select_all_action = menu.addAction(tr("terminal.select_all"))
        select_all_action.setEnabled(self._screen is not None)
        select_all_action.triggered.connect(self.select_all)
        paste_action = menu.addAction(tr("terminal.paste"))
        clipboard = QApplication.clipboard()
        paste_action.setEnabled(bool(clipboard.text()) if clipboard is not None else False)
        paste_action.triggered.connect(self.paste_clipboard)
        menu.exec(event.globalPos())  # type: ignore[attr-defined]
        event.accept()  # type: ignore[attr-defined]

    def focusNextPrevChild(self, _next: bool) -> bool:  # noqa: N802 - Qt API
        return False

    @staticmethod
    def _modifier_param(modifiers: Qt.KeyboardModifier) -> int:
        param = 1
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            param += 1
        if modifiers & Qt.KeyboardModifier.AltModifier:
            param += 2
        if modifiers & Qt.KeyboardModifier.ControlModifier:
            param += 4
        return param

    def _send(self, payload: bytes) -> None:
        self.write_input(payload)
        self.update()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - Qt API
        key = int(event.key())
        modifiers = event.modifiers()
        shift = bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
        ctrl = bool(modifiers & Qt.KeyboardModifier.ControlModifier)
        alt = bool(modifiers & Qt.KeyboardModifier.AltModifier)
        param = self._modifier_param(modifiers)

        # Copy shortcuts work even after the process has exited.
        if ctrl and key == int(Qt.Key.Key_Insert) and self.has_selection:
            self.copy_selection()
            event.accept()
            return
        if ctrl and shift and key == int(Qt.Key.Key_C):
            self.copy_selection()
            event.accept()
            return
        if ctrl and not shift and key == int(Qt.Key.Key_C) and self.has_selection:
            self.copy_selection()
            event.accept()
            return

        page = max(1, self._screen.lines - 1) if self._screen is not None else 10
        if shift and key == int(Qt.Key.Key_PageUp):
            self.scroll_up(page)
            event.accept()
            return
        if shift and key == int(Qt.Key.Key_PageDown):
            self.scroll_down(page)
            event.accept()
            return

        if not self._running:
            if key in (int(Qt.Key.Key_PageUp), int(Qt.Key.Key_Up)):
                self.scroll_up(page if key == int(Qt.Key.Key_PageUp) else 1)
                event.accept()
                return
            if key in (int(Qt.Key.Key_PageDown), int(Qt.Key.Key_Down)):
                self.scroll_down(page if key == int(Qt.Key.Key_PageDown) else 1)
                event.accept()
                return
            event.ignore()
            return
        self._wake_cursor()
        if self._scroll_offset:
            self.scroll_to_bottom()

        # Shift+Tab (Qt reports Key_Backtab or Key_Tab+Shift) -> reverse tab.
        if key == int(Qt.Key.Key_Backtab) or (key == int(Qt.Key.Key_Tab) and shift):
            self._send((b"\x1b" if alt else b"") + b"\x1b[Z")
            event.accept()
            return

        # Ctrl+Shift+V pastes from the system clipboard.
        if ctrl and shift and key == int(Qt.Key.Key_V):
            self.paste_clipboard()
            event.accept()
            return

        if key in _ARROW_CODES:
            code = _ARROW_CODES[key]
            payload = f"\x1b[1;{param}{code}" if param > 1 else f"\x1b[{code}"
            self._send(payload.encode("ascii"))
            event.accept()
            return

        if key in _TILDE_CODES:
            code = _TILDE_CODES[key]
            payload = f"\x1b[{code};{param}~" if param > 1 else f"\x1b[{code}~"
            self._send(payload.encode("ascii"))
            event.accept()
            return

        if key in (int(Qt.Key.Key_Home), int(Qt.Key.Key_End)):
            code = "H" if key == int(Qt.Key.Key_Home) else "F"
            payload = f"\x1b[1;{param}{code}" if param > 1 else f"\x1b[{code}"
            self._send(payload.encode("ascii"))
            event.accept()
            return

        if key in (int(Qt.Key.Key_Return), int(Qt.Key.Key_Enter)):
            self._send((b"\x1b" if alt else b"") + b"\r")
            event.accept()
            return

        if key == int(Qt.Key.Key_Backspace):
            self._send(b"\x08" if ctrl else b"\x7f")
            event.accept()
            return

        if key == int(Qt.Key.Key_Tab):
            self._send(b"\t")
            event.accept()
            return

        if key == int(Qt.Key.Key_Escape):
            self._send((b"\x1b" if alt else b"") + b"\x1b")
            event.accept()
            return

        if ctrl and int(Qt.Key.Key_A) <= key <= int(Qt.Key.Key_Z):
            self._send(bytes([key - int(Qt.Key.Key_A) + 1]))
            event.accept()
            return

        if ctrl and key == int(Qt.Key.Key_Space):
            self._send(b"\x00")
            event.accept()
            return

        text = event.text()
        if not text:
            event.ignore()
            return
        payload = text.encode("utf-8")
        if alt:
            payload = b"\x1b" + payload
        self._send(payload)
        event.accept()

    def focusInEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        super().focusInEvent(event)  # type: ignore[arg-type]
        self._wake_cursor()

    def focusOutEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        super().focusOutEvent(event)  # type: ignore[arg-type]
        self.update()

    def closeEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        self.stop_process()
        super().closeEvent(event)  # type: ignore[arg-type]

    def _color(self, name: str, default: str) -> str:
        if not name or name == "default":
            return default
        key = str(name).lower()
        if key in _ANSI_COLORS:
            return _ANSI_COLORS[key]
        raw = key[1:] if key.startswith("#") else key
        if len(raw) in (3, 6) and all(ch in "0123456789abcdef" for ch in raw):
            return "#" + raw
        return default

    def _font_for(self, bold: bool, italic: bool) -> QFont:
        key = (bold, italic)
        font = self._font_variants.get(key)
        if font is None:
            font = QFont(self._font)
            font.setBold(bold)
            font.setItalic(italic)
            self._font_variants[key] = font
        return font

    def paintEvent(self, _event: object) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        outer = QRectF(
            0.5, 0.5, max(0.0, self.width() - 1.0), max(0.0, self.height() - 1.0)
        )
        gradient = QLinearGradient(0.0, 0.0, 0.0, float(self.height()))
        gradient.setColorAt(0.0, QColor(_BG_TOP))
        gradient.setColorAt(1.0, QColor(_BG))
        painter.setPen(QPen(QColor(_BORDER), 1.0))
        painter.setBrush(gradient)
        painter.drawRoundedRect(outer, 12.0, 12.0)
        if self._screen is None or self._stream is None:
            painter.end()
            return

        painter.save()
        painter.setClipRect(outer.adjusted(1.0, 1.0, -1.0, -1.0))
        cols = self._screen.columns
        lines = self._screen.lines
        cell_w = self._cell_w
        cell_h = self._cell_h
        cursor = self._screen.cursor
        cursor_visible = (
            self._running
            and self._scroll_offset == 0
            and not getattr(cursor, "hidden", False)
        )
        focused = self.hasFocus()
        show_block = cursor_visible and focused and self._cursor_blink_on
        cx = max(0, min(cols - 1, cursor.x)) if cursor_visible else -1
        cy = max(0, min(lines - 1, cursor.y)) if cursor_visible else -1
        start_global = self._visible_start_row()
        text_flags = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        current_font: QFont | None = None

        for y in range(lines):
            global_row = start_global + y
            row = self._row_at(global_row)
            top = _PAD_Y + y * cell_h
            cells: list[tuple[int, object, str, str, bool]] = []
            for x in range(cols):
                char = self._row_cell(row, x)
                data = char.data or " "
                default_bg = (not char.bg or char.bg == "default") and not char.reverse
                foreground = self._color(char.fg, _FG)
                background = self._color(char.bg, _BG)
                if char.bold and (not char.fg or char.fg == "default"):
                    foreground = _ANSI_16[15]
                if char.reverse:
                    foreground, background = background, foreground
                if not default_bg:
                    painter.fillRect(
                        QRectF(_PAD_X + x * cell_w, top, cell_w + 0.5, cell_h),
                        QColor(background),
                    )
                cells.append((x, char, data, foreground, default_bg))

            run = self._selection_run(global_row, cols)
            if run is not None:
                first, last = run
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(_SELECTION_BG)
                painter.drawRoundedRect(
                    QRectF(
                        _PAD_X + first * cell_w + 1.0,
                        top + 2.0,
                        (last - first + 1) * cell_w - 2.0,
                        cell_h - 4.0,
                    ),
                    3.0,
                    3.0,
                )

            if y == cy and show_block:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(_CURSOR_COLOR))
                painter.drawRoundedRect(
                    QRectF(
                        _PAD_X + cx * cell_w + 1.0,
                        top + 2.0,
                        cell_w - 2.0,
                        cell_h - 4.0,
                    ),
                    3.0,
                    3.0,
                )

            for x, char, data, foreground, default_bg in cells:
                is_cursor_cell = y == cy and x == cx and show_block
                raw_data = getattr(char, "data", "") or ""
                if raw_data == "":
                    # pyte stores an empty stub cell after each wide character.
                    continue
                if (
                    data == " "
                    and default_bg
                    and not char.underscore
                    and not char.strikethrough
                    and not is_cursor_cell
                ):
                    continue
                span = 1
                if _char_width(raw_data[0]) == 2 and x + 1 < cols:
                    span = 2
                font = self._font_for(bool(char.bold), bool(char.italics))
                if font is not current_font:
                    painter.setFont(font)
                    current_font = font
                color = QColor(_BG if is_cursor_cell else foreground)
                xpos = _PAD_X + x * cell_w
                rect = QRectF(xpos, top, cell_w * span, cell_h)
                painter.setPen(color)
                painter.drawText(rect, text_flags, data)
                if char.underscore:
                    y_line = top + cell_h * 0.82
                    painter.setPen(QPen(color, 1.2))
                    painter.drawLine(
                        QPointF(xpos, y_line),
                        QPointF(xpos + cell_w * span, y_line),
                    )
                if char.strikethrough:
                    y_line = top + cell_h * 0.52
                    painter.setPen(QPen(color, 1.2))
                    painter.drawLine(
                        QPointF(xpos, y_line),
                        QPointF(xpos + cell_w * span, y_line),
                    )

            if y == cy and cursor_visible and not focused:
                painter.setPen(QPen(QColor(_CURSOR_COLOR), 1.2))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(
                    QRectF(
                        _PAD_X + cx * cell_w + 1.5,
                        top + 2.5,
                        cell_w - 3.0,
                        cell_h - 5.0,
                    ),
                    2.5,
                    2.5,
                )

        scrollbar = self._scrollbar_geometry()
        if scrollbar is not None:
            track_top, track_h, thumb_y, thumb_h = scrollbar
            bar_x = self.width() - _PAD_X / 2.0 - _SCROLLBAR_WIDTH / 2.0
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 255, 255, 22))
            painter.drawRoundedRect(
                QRectF(bar_x, track_top, _SCROLLBAR_WIDTH, track_h),
                _SCROLLBAR_WIDTH / 2.0,
                _SCROLLBAR_WIDTH / 2.0,
            )
            painter.setBrush(
                QColor(_CURSOR_COLOR)
                if self._scrollbar_dragging
                else QColor(255, 255, 255, 96)
            )
            painter.drawRoundedRect(
                QRectF(bar_x, thumb_y, _SCROLLBAR_WIDTH, thumb_h),
                _SCROLLBAR_WIDTH / 2.0,
                _SCROLLBAR_WIDTH / 2.0,
            )

        painter.restore()
        painter.end()
