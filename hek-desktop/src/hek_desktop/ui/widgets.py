"""Small reusable Material 3 widgets built on plain Qt classes."""

from __future__ import annotations

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QModelIndex,
    QParallelAnimationGroup,
    QPoint,
    QPropertyAnimation,
    QRect,
    QSize,
    Qt,
    QTimer,
)
from PySide6.QtGui import QColor, QGuiApplication, QPainter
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
from . import metrics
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
        """控件销毁后忽略延迟触发的布局回调。"""
        try:
            count = self.count()
        except RuntimeError:
            return
        for index in range(count):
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
        self._base_row_height = int(row_height)
        self._row_height = metrics.px(row_height)

    def apply_scale(self) -> None:
        self._row_height = metrics.px(self._base_row_height)

    def paint(
        self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex
    ) -> None:
        painter.save()
        radius = metrics.px(6)
        rect = option.rect.adjusted(
            metrics.px(6), metrics.px(2), -metrics.px(6), -metrics.px(2)
        )
        view = self.parent()
        is_current = isinstance(view, QListView) and view.currentIndex().row() == index.row()
        highlighted = is_current or bool(
            option.state & (QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_MouseOver)
        )
        if highlighted:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(M3["primary_container"]))
            painter.drawRoundedRect(rect, radius, radius)
        text_color = M3["on_primary_container"] if highlighted else M3["on_surface"]
        painter.setPen(QColor(text_color))
        painter.setFont(option.font)
        painter.drawText(
            rect.adjusted(metrics.px(10), 0, -metrics.px(10), 0),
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

# 弹层与触发控件之间的间距，以及离屏幕边缘的最小留白。
POPUP_GAP = 4
POPUP_SCREEN_MARGIN = 6
POPUP_ANIM_MS = 150
POPUP_SLIDE_PX = 6


def compute_popup_geometry(
    anchor: QRect,
    popup_size: QSize,
    available: QRect,
    *,
    gap: int = POPUP_GAP,
) -> tuple[QRect, str]:
    """计算弹层位置与展开方向（``down`` / ``up``）。

    下方能完整放下，或下方剩余空间不少于上方时向下展开；否则翻转到控件
    上方展开。高度取列表理想高度与可用空间中的较小值，宽度不小于触发控件
    并夹在屏幕可用区域内，避免弹层越界。
    """
    margin = metrics.px(POPUP_SCREEN_MARGIN)
    gap = metrics.px(gap)
    min_width = metrics.px(120)
    min_height = metrics.px(40)
    width = max(
        anchor.width(),
        min(popup_size.width(), max(min_width, available.width() - margin * 2)),
    )
    width = min(width, max(min_width, available.width() - margin * 2))
    max_height = max(metrics.px(80), available.height() - margin * 2)
    desired_height = max(min_height, min(popup_size.height(), max_height))

    space_below = available.bottom() - anchor.bottom() - gap
    space_above = anchor.top() - available.top() - gap
    if space_below >= desired_height or space_below >= space_above:
        direction = "down"
        height = max(min_height, min(desired_height, max(space_below, min_height)))
        y = anchor.bottom() + metrics.px(1) + gap
    else:
        direction = "up"
        height = max(min_height, min(desired_height, max(space_above, min_height)))
        y = anchor.top() - gap - height

    y = max(available.top() + margin, min(y, available.bottom() - margin - height + 1))
    x = max(available.left() + margin, min(anchor.left(), available.right() - margin - width + 1))
    return QRect(x, y, width, height), direction


class MaterialComboBox(QComboBox):
    """QComboBox with a Material 3 popup list; supports large/medium/small sizes.

    The popup is a translucent floating layer: it opens downward by default,
    flips upward when the screen below is too short, and fades/slides in.
    """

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
        self._popup_animation: QParallelAnimationGroup | None = None
        self._popup_direction = "down"
        popup = QListView(self)
        popup.setFrameShape(QFrame.Shape.NoFrame)
        popup.setMouseTracking(True)
        popup.viewport().setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        popup.setObjectName("materialComboPopup")
        self._delegate = _ComboItemDelegate(popup)
        popup.setItemDelegate(self._delegate)
        self.setView(popup)

        # The popup container is a top-level window; keep it transparent and
        # translucent so only the rounded, slightly see-through list shows.
        # Windows (especially 10) only honors WA_TranslucentBackground on
        # frameless windows, otherwise the rgba background composites against
        # black and leaves dark/black edges around the rounded corners.
        container = popup.window()
        container.setWindowFlags(
            container.windowFlags()
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        container.setStyleSheet("QComboBoxPrivateContainer { background: transparent; border: none; }")
        container.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        container.installEventFilter(self)
        self._popup_container = container
        metrics.bind(self, self._delegate.apply_scale)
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
        self._delegate._base_row_height = int(spec["row_height"])
        self._delegate.apply_scale()
        from ..ui.style import repolish

        repolish(self)
        self._apply_visuals()

    def _apply_visuals(self, font: object | None = None) -> None:
        spec = COMBO_SIZES.get(self._combo_size, COMBO_SIZES[DEFAULT_COMBO_SIZE])
        resolved = font if font is not None else make_font(self._font_role or str(spec["font_role"]))
        self.setProperty("hekFontRole", self._font_role or str(spec["font_role"]))
        self._applying_font = True
        try:
            self.setFont(resolved)
            view = self.view()
            if view is not None:
                view.setFont(resolved)
        finally:
            self._applying_font = False

    def eventFilter(self, watched: object, event: object) -> bool:  # noqa: N802 - Qt API
        """拦截弹层显示/隐藏事件：显示时定位并启动动效，隐藏时清理动画。"""
        if watched is self._popup_container:
            event_type = getattr(event, "type", lambda: None)()
            if event_type == QEvent.Type.Show:
                self._prepare_popup()
            elif event_type == QEvent.Type.Hide:
                self._stop_popup_animation()
        return super().eventFilter(watched, event)  # type: ignore[arg-type]

    def popup_direction(self) -> str:
        """最近一次展开方向：``down`` 向下、``up`` 向上。"""
        return self._popup_direction

    def _popup_content_size(self, view: QListView) -> QSize:
        """按实际行数与文本宽度估算列表内容尺寸，避免弹层出现大片空白。"""
        model = view.model()
        row_count = model.rowCount() if model is not None else 0
        # 容器会为上下滚动按钮预留空间，并叠加列表自身的内边距与边框，
        # 行高之和要加上这部分高度才不会出现多余的滚动箭头。
        content_height = metrics.px(34)
        for index in range(row_count):
            content_height += max(1, view.sizeHintForRow(index))
        content_width = (
            view.sizeHintForColumn(0) + metrics.px(24) if row_count else self.width()
        )
        return QSize(
            max(content_width, metrics.px(120)),
            max(content_height, metrics.px(40)),
        )

    def _resolve_screen(self, anchor_rect: QRect) -> object:
        """优先取下拉框所在屏幕，取不到时回退到主屏。"""
        center = anchor_rect.center()
        return QGuiApplication.screenAt(self.mapToGlobal(center)) or QGuiApplication.primaryScreen()

    def _prepare_popup(self) -> None:
        """按可用屏幕空间决定向上或向下展开，并播放淡入滑动动效。"""
        container = self._popup_container
        view = self.view()
        anchor = QRect(self.mapToGlobal(QPoint(0, 0)), self.size())
        screen = self._resolve_screen(anchor)
        if screen is None:
            return
        popup_hint = self._popup_content_size(view)
        popup_size = QSize(
            max(self.width(), popup_hint.width()),
            popup_hint.height(),
        )
        geometry, direction = compute_popup_geometry(
            anchor,
            popup_size,
            screen.availableGeometry(),
        )
        self._popup_direction = direction
        slide_px = metrics.px(POPUP_SLIDE_PX)
        offset = slide_px if direction == "down" else -slide_px
        start_rect = geometry.translated(0, -offset)
        container.setGeometry(start_rect)

        self._stop_popup_animation()
        group = QParallelAnimationGroup(container)
        fade = QPropertyAnimation(container, b"windowOpacity", group)
        fade.setDuration(POPUP_ANIM_MS)
        fade.setStartValue(0.0)
        fade.setEndValue(1.0)
        fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        slide = QPropertyAnimation(container, b"pos", group)
        slide.setDuration(POPUP_ANIM_MS)
        slide.setStartValue(start_rect.topLeft())
        slide.setEndValue(geometry.topLeft())
        slide.setEasingCurve(QEasingCurve.Type.OutCubic)
        group.addAnimation(fade)
        group.addAnimation(slide)
        group.finished.connect(self._on_popup_animation_finished)
        self._popup_animation = group
        group.start()

    def _on_popup_animation_finished(self) -> None:
        """动效结束后恢复完全不透明并释放引用。"""
        try:
            self._popup_container.setWindowOpacity(1.0)
        except RuntimeError:
            return
        self._popup_animation = None

    def _stop_popup_animation(self) -> None:
        """停止进行中的弹层动效，避免隐藏或重开时残留半透明状态。"""
        group = self._popup_animation
        self._popup_animation = None
        if group is not None:
            try:
                group.finished.disconnect(self._on_popup_animation_finished)
            except (RuntimeError, TypeError):
                pass
            group.stop()
            group.deleteLater()
        try:
            self._popup_container.setWindowOpacity(1.0)
        except RuntimeError:
            pass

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
        role = str(spec["font_role"])
        self.setProperty("hekFontRole", role)
        self._applying_font = True
        try:
            self.setFont(make_font(role))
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
