"""Small reusable Material 3 widgets built on plain Qt classes."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QModelIndex, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QLabel,
    QLineEdit,
    QListView,
    QListWidget,
    QSizePolicy,
    QStyle,
    QStyleOptionViewItem,
    QStyledItemDelegate,
    QWidget,
)

from ..i18n import tr
from ..theme import M3, make_font
from .style import material_icon


class FitListWidget(QListWidget):
    """QListWidget whose row widgets follow the viewport width.

    Qt does not shrink persistent item widgets when the viewport becomes
    narrower (only the underlying item rect shrinks), which leaves rows wider
    than the list after enlarging and then shrinking the window.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.viewport().installEventFilter(self)

    def eventFilter(self, watched: object, event: object) -> bool:  # noqa: N802 - Qt API
        if watched is self.viewport() and getattr(event, "type", lambda: None)() == QEvent.Type.Resize:
            QTimer.singleShot(0, self.fit_items)
        return super().eventFilter(watched, event)  # type: ignore[arg-type]

    def showEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)  # type: ignore[arg-type]
        QTimer.singleShot(0, self.fit_items)

    def fit_items(self) -> None:
        for index in range(self.count()):
            item = self.item(index)
            widget = self.itemWidget(item)
            if widget is None:
                continue
            rect = self.visualItemRect(item)
            if rect.isValid() and widget.width() != rect.width():
                widget.setGeometry(rect.x(), rect.y(), rect.width(), widget.height())


class _ComboItemDelegate(QStyledItemDelegate):
    """Paints popup rows as Material 3 rounded menu items."""

    def __init__(self, parent: object | None = None, *, row_height: int = 36) -> None:
        super().__init__(parent)
        self._row_height = int(row_height)

    def paint(
        self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex
    ) -> None:
        painter.save()
        rect = option.rect.adjusted(6, 2, -6, -2)
        view = self.parent()
        is_current = isinstance(view, QListView) and view.currentIndex().row() == index.row()
        highlighted = is_current or bool(
            option.state & (QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_MouseOver)
        )
        if highlighted:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(M3["primary_container"]))
            painter.drawRoundedRect(rect, 6, 6)
        text_color = M3["on_primary_container"] if highlighted else M3["on_surface"]
        painter.setPen(QColor(text_color))
        painter.setFont(option.font)
        painter.drawText(
            rect.adjusted(10, 0, -10, 0),
            int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
            str(index.data()),
        )
        painter.restore()

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:
        size = super().sizeHint(option, index)
        size.setHeight(self._row_height)
        return size


COMBO_SIZES: dict[str, dict[str, object]] = {
    "large": {"font_role": "body_large", "row_height": 42},
    "medium": {"font_role": "body_medium", "row_height": 36},
    "small": {"font_role": "body_small", "row_height": 28},
}
DEFAULT_COMBO_SIZE = "medium"


class MaterialComboBox(QComboBox):
    """QComboBox with a Material 3 popup list; supports large/medium/small sizes."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        size: str = DEFAULT_COMBO_SIZE,
        font_role: str | None = None,
    ) -> None:
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._combo_size = DEFAULT_COMBO_SIZE
        self._font_role: str | None = None
        self._applying_font = False
        popup = QListView(self)
        popup.setFrameShape(QFrame.Shape.NoFrame)
        popup.setMouseTracking(True)
        popup.viewport().setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        popup.setObjectName("materialComboPopup")
        self._delegate = _ComboItemDelegate(popup)
        popup.setItemDelegate(self._delegate)
        self.setView(popup)

        # The popup container is a top-level window; keep it transparent so
        # only the rounded list view is visible.
        container = popup.window()
        container.setStyleSheet("QComboBoxPrivateContainer { background: transparent; border: none; }")
        self.set_size(size, font_role=font_role)

    @property
    def size_name(self) -> str:
        return self._combo_size

    def set_size(self, size: str = DEFAULT_COMBO_SIZE, *, font_role: str | None = None) -> None:
        normalized = str(size or DEFAULT_COMBO_SIZE).lower()
        if normalized not in COMBO_SIZES:
            normalized = DEFAULT_COMBO_SIZE
        self._combo_size = normalized
        self._font_role = font_role
        spec = COMBO_SIZES[normalized]
        self.setProperty("comboSize", normalized)
        view = self.view()
        self._delegate._row_height = int(spec["row_height"])
        from ..ui.style import repolish

        repolish(self)
        self._apply_visuals()

    def _apply_visuals(self, font: object | None = None) -> None:
        spec = COMBO_SIZES.get(self._combo_size, COMBO_SIZES[DEFAULT_COMBO_SIZE])
        resolved = font if font is not None else make_font(self._font_role or str(spec["font_role"]))
        self._applying_font = True
        try:
            self.setFont(resolved)
            view = self.view()
            if view is not None:
                view.setFont(resolved)
        finally:
            self._applying_font = False

    def changeEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        super().changeEvent(event)  # type: ignore[arg-type]
        if (
            getattr(event, "type", lambda: None)() == QEvent.Type.FontChange
            and not self._applying_font
        ):
            self._apply_visuals()

    def showEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)  # type: ignore[arg-type]
        self._apply_visuals()


INPUT_SIZES: dict[str, dict[str, object]] = {
    "large": {"font_role": "body_large", "icon_size": 20},
    "medium": {"font_role": "body_medium", "icon_size": 18},
    "small": {"font_role": "body_small", "icon_size": 14},
}


class MaterialLineEdit(QLineEdit):
    """Material 3 line edit supporting large / medium / small sizes."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        size: str = DEFAULT_COMBO_SIZE,
        placeholder: str = "",
    ) -> None:
        super().__init__(parent)
        self._input_size = DEFAULT_COMBO_SIZE
        self._applying_font = False
        if placeholder:
            self.setPlaceholderText(placeholder)
        self.set_size(size)

    @property
    def size_name(self) -> str:
        return self._input_size

    def set_size(self, size: str = DEFAULT_COMBO_SIZE) -> None:
        normalized = str(size or DEFAULT_COMBO_SIZE).lower()
        if normalized not in INPUT_SIZES:
            normalized = DEFAULT_COMBO_SIZE
        self._input_size = normalized
        spec = INPUT_SIZES[normalized]
        self.setProperty("inputSize", normalized)
        from .style import repolish

        repolish(self)
        self._apply_visuals()

    def _apply_visuals(self) -> None:
        spec = INPUT_SIZES.get(self._input_size, INPUT_SIZES[DEFAULT_COMBO_SIZE])
        self._applying_font = True
        try:
            self.setFont(make_font(str(spec["font_role"])))
            self._refresh_icons()
        finally:
            self._applying_font = False

    def _refresh_icons(self) -> None:
        return

    def changeEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        super().changeEvent(event)  # type: ignore[arg-type]
        if (
            getattr(event, "type", lambda: None)() == QEvent.Type.FontChange
            and not self._applying_font
        ):
            self._apply_visuals()

    def showEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)  # type: ignore[arg-type]
        self._apply_visuals()


class MaterialSearchField(MaterialLineEdit):
    """Search input with a leading search icon and trailing clear action."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        size: str = DEFAULT_COMBO_SIZE,
        placeholder: str = "",
    ) -> None:
        super().__init__(parent, size=size, placeholder=placeholder)
        self.setProperty("searchField", True)
        self.search_action = QAction(self)
        self.search_action.setEnabled(False)
        self.addAction(self.search_action, QLineEdit.ActionPosition.LeadingPosition)
        self.clear_action = QAction(self)
        self.clear_action.setToolTip(tr("create.clear_tooltip"))
        self.clear_action.triggered.connect(self.clear)
        self.addAction(self.clear_action, QLineEdit.ActionPosition.TrailingPosition)
        self.textChanged.connect(self._sync_clear_action)
        self._sync_clear_action(self.text())
        self._refresh_icons()
        from .style import repolish

        repolish(self)

    def set_size(self, size: str = DEFAULT_COMBO_SIZE) -> None:
        super().set_size(size)

    def _refresh_icons(self) -> None:
        if not hasattr(self, "search_action"):
            return
        spec = INPUT_SIZES.get(self._input_size, INPUT_SIZES[DEFAULT_COMBO_SIZE])
        icon_size = int(spec["icon_size"])
        color = M3["on_surface_variant"]
        self.search_action.setIcon(material_icon("search", color, icon_size))
        self.clear_action.setIcon(material_icon("close", color, icon_size))

    def _sync_clear_action(self, text: str) -> None:
        if hasattr(self, "clear_action"):
            self.clear_action.setVisible(bool(text))


class ElidedLabel(QLabel):
    """Adaptive single-line label: elides overflow and exposes full text on hover."""

    def __init__(
        self,
        text: str = "",
        parent: QWidget | None = None,
        *,
        elide_mode: Qt.TextElideMode = Qt.TextElideMode.ElideRight,
    ) -> None:
        super().__init__(parent)
        self._full_text = ""
        self._elide_mode = elide_mode
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(0)
        self.setText(str(text or ""))

    def full_text(self) -> str:
        return self._full_text

    def text(self) -> str:  # report the original text to callers/tests
        return self._full_text

    def setText(self, text: str) -> None:  # noqa: N802 - Qt API
        self._full_text = str(text or "")
        self.setToolTip(self._full_text)
        self.setAccessibleName(self._full_text)
        self._apply_elide()

    def sizeHint(self):  # noqa: N802 - Qt API
        hint = super().sizeHint()
        hint.setWidth(0)
        return hint

    def minimumSizeHint(self):  # noqa: N802 - Qt API
        hint = super().minimumSizeHint()
        hint.setWidth(0)
        return hint

    def is_elided(self) -> bool:
        width = self.contentsRect().width()
        return width > 0 and self.fontMetrics().horizontalAdvance(self._full_text) > width

    def _apply_elide(self) -> None:
        width = self.contentsRect().width()
        if width <= 0:
            display = self._full_text
        else:
            display = self.fontMetrics().elidedText(
                self._full_text, self._elide_mode, width
            )
        super().setText(display)

    def resizeEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)  # type: ignore[arg-type]
        self._apply_elide()

    def changeEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        super().changeEvent(event)  # type: ignore[arg-type]
        if getattr(event, "type", lambda: None)() == QEvent.Type.FontChange:
            self._apply_elide()


__all__ = [
    "COMBO_SIZES",
    "DEFAULT_COMBO_SIZE",
    "ElidedLabel",
    "FitListWidget",
    "INPUT_SIZES",
    "MaterialComboBox",
    "MaterialLineEdit",
    "MaterialSearchField",
]
