"""Material 3 style circular (ring) loading indicator."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from ..theme import M3, theme_manager


class RingSpinner(QWidget):
    """Animated ring spinner; hidden when stopped."""

    def __init__(
        self,
        diameter: int = 18,
        line_width: float = 2.5,
        parent: QWidget | None = None,
        *,
        color: str | None = None,
        track_color: str | None = None,
    ) -> None:
        super().__init__(parent)
        self._line_width = line_width
        self._use_theme_color = color is None
        self._use_theme_track = track_color is None
        self._color = color or M3["primary"]
        self._track_color = track_color or M3["surface_variant"]
        theme_manager.theme_changed.connect(self._on_theme_changed)
        self._angle = 0
        self.setFixedSize(diameter, diameter)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._advance)
        self.hide()

    @property
    def spinning(self) -> bool:
        return self._timer.isActive()

    def start(self) -> None:
        self.show()
        if not self._timer.isActive():
            self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        self.hide()

    def _advance(self) -> None:
        self._angle = (self._angle + 8) % 360
        self.update()

    def _on_theme_changed(self, *_args: object) -> None:
        if self._use_theme_color:
            self._color = M3["primary"]
        if self._use_theme_track:
            self._track_color = M3["surface_variant"]
        self.update()

    def paintEvent(self, _event: object) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen_width = self._line_width
        inset = pen_width / 2.0
        rect = QRectF(
            inset, inset, self.width() - pen_width, self.height() - pen_width
        )

        track_pen = QPen(QColor(self._track_color), pen_width)
        track_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(track_pen)
        painter.drawEllipse(rect)

        arc_pen = QPen(QColor(self._color), pen_width)
        arc_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(arc_pen)
        # Qt angles are in 1/16 degree; rotate counter-clockwise from 3 o'clock.
        painter.drawArc(rect, int(-self._angle * 16), int(100 * 16))
        painter.end()
