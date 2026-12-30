"""Custom window title bar replacing the native Windows caption.

Hosts leading page actions (for example the sidebar collapse toggle) and the
standard minimize / maximize / close controls. The window is frameless; dragging
uses ``startSystemMove`` and edges are resized through ``startSystemResize``
handles installed by the main window.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from ..i18n import tr
from ..ui import metrics
from ..ui.style import make_icon_button, make_label

# Title-bar glyphs are one step smaller than page-header icon buttons (22px).
TITLE_BAR_ICON_SIZE = 18


class WindowTitleBar(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("windowTitleBar")
        metrics.fixed_height(self, 40)

        self._layout = QHBoxLayout(self)
        metrics.margins(self._layout, 10, 0, 0, 0)
        metrics.spacing(self._layout, 8)

        # Leading page actions (e.g. sidebar collapse toggle) sit at the left.
        self._leading_layout = QHBoxLayout()
        self._leading_layout.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(self._leading_layout, 2)
        self._layout.addLayout(self._leading_layout)

        self.title_label = make_label("", "body_medium", parent=self)
        self.title_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._layout.addWidget(self.title_label, 0, Qt.AlignmentFlag.AlignVCenter)

        self._layout.addStretch(1)

        self._actions_layout = QHBoxLayout()
        self._actions_layout.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(self._actions_layout, 4)
        self._layout.addLayout(self._actions_layout)
        self._action_homes: dict[QWidget, QWidget | None] = {}
        self._action_hidden: dict[QWidget, bool] = {}
        self._action_layouts: dict[QWidget, QHBoxLayout] = {}
        self._action_buttons: list[QWidget] = []

        self.minimize_button = self._make_control(
            "titleBarMinButton", "remove", "window.minimize", self._minimize
        )
        self.maximize_button = self._make_control(
            "titleBarMaxButton", "crop_square", "window.maximize", self._toggle_maximize
        )
        self.close_button = self._make_control(
            "titleBarCloseButton", "close", "window.close", self._close
        )
        self.close_button.setProperty("titleBarControl", "close")
        controls = QHBoxLayout()
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(0)
        controls.addWidget(self.minimize_button)
        controls.addWidget(self.maximize_button)
        controls.addWidget(self.close_button)
        self._layout.addLayout(controls)

        self._window: QWidget | None = None
        self.retranslate()

    # ── configuration ─────────────────────────────────────────────────────
    def attach_window(self, window: QWidget) -> None:
        if self._window is not None:
            try:
                self._window.removeEventFilter(self)
            except RuntimeError:
                pass
        self._window = window
        window.installEventFilter(self)
        self._sync_maximize_button()

    def set_title(self, title: str) -> None:
        self.title_label.setText(title)
        self.title_label.setVisible(bool(title))

    def set_actions(self, buttons: list[QWidget]) -> None:
        """Place page actions in the title bar; restore actions no longer used."""
        wanted = list(buttons)
        for widget in list(self._action_buttons):
            if widget in wanted:
                continue
            self._action_hidden[widget] = widget.isHidden()
            layout = self._action_layouts.pop(widget, self._actions_layout)
            layout.removeWidget(widget)
            home = self._action_homes.get(widget)
            widget.setParent(home)
            self._action_buttons.remove(widget)
        for widget in wanted:
            if widget in self._action_buttons:
                continue
            hidden = self._action_hidden.pop(widget, False)
            self._action_homes[widget] = widget.parentWidget()
            widget.setParent(self)
            leading = str(widget.property("titleBarLeading") or "").lower() == "true"
            target_layout = self._leading_layout if leading else self._actions_layout
            target_layout.addWidget(widget, 0, Qt.AlignmentFlag.AlignVCenter)
            self._action_layouts[widget] = target_layout
            widget.setVisible(not hidden)
            self._action_buttons.append(widget)

    def title_bar_actions(self) -> list[QWidget]:
        return list(self._action_buttons)

    # ── controls ──────────────────────────────────────────────────────────
    def _make_control(
        self,
        object_name: str,
        icon_name: str,
        tooltip_key: str,
        callback: object,
    ) -> QPushButton:
        button = make_icon_button(
            icon_name,
            tr(tooltip_key),
            callback,  # type: ignore[arg-type]
            parent=self,
            object_name=object_name,
            icon_size=TITLE_BAR_ICON_SIZE,
        )
        metrics.fixed_size(button, 42, 40)
        button.setProperty("titleBarControl", "default")
        return button

    def _minimize(self) -> None:
        if self._window is not None:
            self._window.showMinimized()

    def _toggle_maximize(self) -> None:
        if self._window is None:
            return
        if self._window.isMaximized():
            self._window.showNormal()
        else:
            self._window.showMaximized()

    def _close(self) -> None:
        if self._window is not None:
            self._window.close()

    def _sync_maximize_button(self) -> None:
        maximized = bool(self._window is not None and self._window.isMaximized())
        self.maximize_button.setText("filter_none" if maximized else "crop_square")
        self.maximize_button.setToolTip(
            tr("window.restore") if maximized else tr("window.maximize")
        )
        self.maximize_button.setAccessibleName(self.maximize_button.toolTip())

    # ── events ────────────────────────────────────────────────────────────
    def eventFilter(self, watched: object, event: QEvent) -> bool:  # noqa: N802 - Qt API
        if watched is self._window and event.type() == QEvent.Type.WindowStateChange:
            self._sync_maximize_button()
        return super().eventFilter(watched, event)  # type: ignore[arg-type]

    def mousePressEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        if getattr(event, "button", lambda: None)() == Qt.MouseButton.LeftButton:
            window = self.window()
            handle = window.windowHandle() if window is not None else None
            if handle is not None and handle.startSystemMove():
                event.accept()  # type: ignore[attr-defined]
                return
        super().mousePressEvent(event)  # type: ignore[arg-type]

    def mouseDoubleClickEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        if getattr(event, "button", lambda: None)() == Qt.MouseButton.LeftButton:
            self._toggle_maximize()
            event.accept()  # type: ignore[attr-defined]
            return
        super().mouseDoubleClickEvent(event)  # type: ignore[arg-type]

    # ── i18n ──────────────────────────────────────────────────────────────
    def retranslate(self, *_args: object) -> None:
        self.minimize_button.setToolTip(tr("window.minimize"))
        self.minimize_button.setAccessibleName(tr("window.minimize"))
        self._sync_maximize_button()
        self.close_button.setToolTip(tr("window.close"))
        self.close_button.setAccessibleName(tr("window.close"))
