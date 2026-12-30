"""Conversation history sidebar for the workspace agent workbench.

Renders persisted conversations grouped by working project.  The sidebar can
collapse to a compact rail and each project group expands/collapses with a
smooth height + opacity transition; chevrons rotate to reflect state.  The
component only emits intent signals and never touches persistence or agent
sessions.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import (
    QEasingCurve,
    QParallelAnimationGroup,
    Property,
    QPropertyAnimation,
    QRect,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QGuiApplication, QPainter
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from ...i18n import tr
from ...theme import M3, font_manager, icon_font, make_font
from ...ui import metrics
from ...ui.style import (
    apply_style,
    make_label,
    material_icon,
    repolish,
    set_label_color,
)
from ...ui.widgets import ElidedLabel

_GROUP_ROLE = "group"
_ANIMATION_MS = 220
_GROUP_ANIMATION_MS = 190
_MENU_ANIMATION_MS = 130
_MENU_SLIDE_PX = 4

__all__ = ["ConversationList"]


# ── animated glyph helpers ────────────────────────────────────────────────
class _RotatingGlyph(QWidget):
    """Non-interactive Material Icons glyph with an animated rotation."""

    def __init__(
        self,
        glyph: str,
        *,
        glyph_size: int = 16,
        box_size: int = 18,
        color_role: str = "workspace_muted",
        parent: QWidget | None = None,
        object_name: str = "",
    ) -> None:
        super().__init__(parent)
        self._glyph = glyph
        self._glyph_size = int(glyph_size)
        self._color_role = color_role
        self._rotation = 0.0
        if object_name:
            self.setObjectName(object_name)
        metrics.fixed_size(self, box_size, box_size)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._animation = QPropertyAnimation(self, b"glyphRotation", self)
        self._animation.setDuration(180)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)

    def _get_rotation(self) -> float:
        return self._rotation

    def _set_rotation(self, value: float) -> None:
        self._rotation = float(value)
        self.update()

    glyphRotation = Property(float, _get_rotation, _set_rotation)

    def set_rotation_animated(self, target: float, *, animated: bool = True) -> None:
        self._animation.stop()
        if not animated or not self.isVisible():
            self._set_rotation(target)
            return
        self._animation.setStartValue(self._rotation)
        self._animation.setEndValue(float(target))
        self._animation.start()

    def paintEvent(self, _event: object) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QColor(M3.get(self._color_role, M3["workspace_muted"])))
        painter.setFont(icon_font(self._glyph_size))
        painter.translate(self.rect().center())
        painter.rotate(self._rotation)
        rect = QRect(-self.width() // 2, -self.height() // 2, self.width(), self.height())
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self._glyph)
        painter.end()


class _ChevronToggleButton(QPushButton):
    """Icon-less button that paints a rotating Material chevron over QSS chrome."""

    def __init__(
        self,
        glyph: str,
        *,
        glyph_size: int = 18,
        parent: QWidget | None = None,
        object_name: str = "",
    ) -> None:
        super().__init__(parent)
        self._glyph = glyph
        self._glyph_size = int(glyph_size)
        self._rotation = 0.0
        self.setText("")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        if object_name:
            self.setObjectName(object_name)
        self._animation = QPropertyAnimation(self, b"glyphRotation", self)
        self._animation.setDuration(_ANIMATION_MS)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)

    def _get_rotation(self) -> float:
        return self._rotation

    def _set_rotation(self, value: float) -> None:
        self._rotation = float(value)
        self.update()

    glyphRotation = Property(float, _get_rotation, _set_rotation)

    def set_rotation_animated(self, target: float, *, animated: bool = True) -> None:
        self._animation.stop()
        if not animated or not self.isVisible():
            self._set_rotation(target)
            return
        self._animation.setStartValue(self._rotation)
        self._animation.setEndValue(float(target))
        self._animation.start()

    def enterEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        super().enterEvent(event)  # type: ignore[arg-type]
        self.update()

    def leaveEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        super().leaveEvent(event)  # type: ignore[arg-type]
        self.update()

    def paintEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        super().paintEvent(event)  # type: ignore[arg-type]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self.isDown():
            color = M3.get("workspace_accent_ink", M3["primary"])
        elif self.underMouse():
            color = M3.get("workspace_ink", M3["on_surface"])
        else:
            color = M3.get("workspace_muted", M3["on_surface_variant"])
        painter.setPen(QColor(color))
        painter.setFont(icon_font(self._glyph_size))
        painter.translate(self.rect().center())
        painter.rotate(self._rotation)
        rect = QRect(-self.width() // 2, -self.height() // 2, self.width(), self.height())
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self._glyph)
        painter.end()


def _enable_fade(effect: QGraphicsOpacityEffect) -> None:
    effect.setEnabled(True)


def _settle_fade(effect: QGraphicsOpacityEffect, *, visible: bool) -> None:
    """Disable an opacity effect at rest so text stays pixel-crisp."""
    if visible:
        effect.setOpacity(1.0)
        effect.setEnabled(False)
    else:
        effect.setOpacity(1.0)
        effect.setEnabled(True)


# ── group section with animated collapse ──────────────────────────────────
class _GroupSection(QWidget):
    """A project group header plus its collapsible conversation body."""

    def __init__(
        self,
        group_key: str,
        name: str,
        count: int,
        *,
        collapsed: bool,
        on_toggled: Any,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._key = str(group_key)
        self._on_toggled = on_toggled
        self._expanded = not bool(collapsed)
        self._animation: QParallelAnimationGroup | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(root, 2)

        self.header = QPushButton(self)
        self.header.setObjectName("conversationGroupHeader")
        self.header.setCursor(Qt.CursorShape.PointingHandCursor)
        self.header.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.header.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        metrics.fixed_height(self.header, 30)
        header_layout = QHBoxLayout(self.header)
        metrics.margins(header_layout, 6, 0, 6, 0)
        metrics.spacing(header_layout, 6)

        self.chevron = _RotatingGlyph(
            "expand_more",
            glyph_size=16,
            box_size=18,
            color_role="workspace_muted",
            parent=self.header,
            object_name="conversationGroupChevron",
        )
        header_layout.addWidget(self.chevron, 0, Qt.AlignmentFlag.AlignVCenter)

        self.folder_icon = make_label(
            "folder_open",
            "label_small",
            color=M3["workspace_muted"],
            parent=self.header,
            object_name="conversationGroupIcon",
        )
        self.folder_icon.setFont(icon_font(15))
        self.folder_icon.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        header_layout.addWidget(self.folder_icon, 0, Qt.AlignmentFlag.AlignVCenter)

        self.name_label = ElidedLabel(str(name or ""), self.header)
        self.name_label.setObjectName("conversationGroupName")
        self.name_label.setProperty("hekFontRole", "label_medium")
        self.name_label.setProperty("labelRole", "label_medium")
        self.name_label.setFont(make_font("label_medium"))
        set_label_color(self.name_label, M3["workspace_muted"])
        self.name_label.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        header_layout.addWidget(self.name_label, 1, Qt.AlignmentFlag.AlignVCenter)

        self.count_label = make_label(
            str(count),
            "label_small",
            color=M3["workspace_muted"],
            parent=self.header,
            object_name="conversationGroupCount",
        )
        self.count_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.count_label.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        header_layout.addWidget(self.count_label, 0, Qt.AlignmentFlag.AlignVCenter)
        self.header.clicked.connect(self.toggle)
        root.addWidget(self.header)

        self.body = QWidget(self)
        self.body.setObjectName("conversationGroupBody")
        self.body.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.body.setMinimumWidth(0)
        self.body_layout = QVBoxLayout(self.body)
        metrics.margins(self.body_layout, 0, 0, 0, 2)
        metrics.spacing(self.body_layout, 2)
        self._effect = QGraphicsOpacityEffect(self.body)
        self._effect.setOpacity(1.0)
        self._effect.setEnabled(False)
        self.body.setGraphicsEffect(self._effect)
        root.addWidget(self.body)

        if self._expanded:
            self._effect.setEnabled(False)
            self._effect.setOpacity(1.0)
            self.body.setMaximumHeight(16777215)
            self.body.show()
            self.chevron.set_rotation_animated(0.0, animated=False)
        else:
            self._effect.setEnabled(False)
            self.body.setMaximumHeight(0)
            self.body.hide()
            self.chevron.set_rotation_animated(-90.0, animated=False)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

    def is_expanded(self) -> bool:
        return self._expanded

    def set_name(self, name: str) -> None:
        self.name_label.setText(str(name or ""))

    def set_count(self, count: int) -> None:
        self.count_label.setText(str(count))

    def _stop_animation(self) -> None:
        animation = self._animation
        if animation is not None:
            self._animation = None
            animation.stop()
            animation.deleteLater()

    def toggle(self) -> None:
        self.set_expanded(not self._expanded, animated=True, notify=True)

    def set_expanded(
        self, expanded: bool, *, animated: bool = True, notify: bool = False
    ) -> None:
        value = bool(expanded)
        if value == self._expanded:
            return
        self._expanded = value
        self._stop_animation()
        self.chevron.set_rotation_animated(
            0.0 if value else -90.0,
            animated=bool(animated and self.isVisible()),
        )
        if notify and callable(self._on_toggled):
            self._on_toggled(self._key, not value)

        if not animated or not self.isVisible():
            self._finish_state(value)
            return

        _enable_fade(self._effect)
        if value:
            self.body.show()
            self.body.setMinimumHeight(0)
            self.body.setMaximumHeight(0)
            self._effect.setOpacity(0.0)
            self.body_layout.activate()
            target_height = max(1, int(self.body.sizeHint().height()))
            start_height = 0
        else:
            self.body.show()
            self.body.setMinimumHeight(0)
            start_height = max(0, int(self.body.height()))
            self.body.setMaximumHeight(start_height)
            target_height = 0

        group = QParallelAnimationGroup(self)
        height_anim = QPropertyAnimation(self.body, b"maximumHeight", group)
        height_anim.setDuration(_GROUP_ANIMATION_MS)
        height_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        height_anim.setStartValue(start_height)
        height_anim.setEndValue(target_height)
        fade_anim = QPropertyAnimation(self._effect, b"opacity", group)
        fade_anim.setDuration(
            _GROUP_ANIMATION_MS if value else _GROUP_ANIMATION_MS - 50
        )
        fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        fade_anim.setStartValue(self._effect.opacity())
        fade_anim.setEndValue(1.0 if value else 0.0)
        group.addAnimation(height_anim)
        group.addAnimation(fade_anim)
        group.finished.connect(lambda v=value: self._on_animation_finished(v))
        self._animation = group
        group.start()

    def _on_animation_finished(self, expanded: bool) -> None:
        self._animation = None
        try:
            if expanded != self._expanded:
                return
        except RuntimeError:
            return
        self._finish_state(expanded)

    def _finish_state(self, expanded: bool) -> None:
        try:
            if expanded:
                self.body.show()
                self.body.setMaximumHeight(16777215)
                _settle_fade(self._effect, visible=True)
            else:
                self.body.hide()
                self.body.setMaximumHeight(0)
                self._effect.setOpacity(1.0)
                self._effect.setEnabled(False)
        except RuntimeError:
            return


# ── right-click action menu ───────────────────────────────────────────────
class _ConversationContextMenu(QFrame):
    """Frameless popup with a light fade + slide entrance for row actions."""

    def __init__(
        self,
        parent: QWidget,
        *,
        on_delete: Any,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("conversationContextMenu")
        self.setWindowFlags(
            Qt.WindowType.Popup
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setAutoFillBackground(False)
        self.setMinimumWidth(0)
        apply_style(self)
        self._on_delete = on_delete
        self._animation: QParallelAnimationGroup | None = None

        layout = QVBoxLayout(self)
        metrics.margins(layout, 4, 4, 4, 4)
        layout.setSpacing(0)
        self.delete_action = QPushButton(self)
        self.delete_action.setObjectName("conversationContextAction")
        self.delete_action.setProperty("danger", "true")
        self.delete_action.setCursor(Qt.CursorShape.PointingHandCursor)
        self.delete_action.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.delete_action.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        metrics.fixed_height(self.delete_action, 34)
        metrics.min_width(self.delete_action, 148)
        self.delete_action.clicked.connect(self._trigger_delete)
        layout.addWidget(self.delete_action)
        self.retranslate()

    def _trigger_delete(self) -> None:
        self.hide()
        if callable(self._on_delete):
            self._on_delete()

    def _stop_animation(self) -> None:
        animation = self._animation
        self._animation = None
        if animation is not None:
            animation.stop()
            animation.deleteLater()
        try:
            self.setWindowOpacity(1.0)
        except RuntimeError:
            pass

    def show_at(self, anchor: QPoint) -> None:
        """Position inside the anchor's screen and play the entrance effect."""
        screen = QGuiApplication.screenAt(anchor) or QGuiApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        margin = metrics.px(6)
        size = self.sizeHint()
        width = max(metrics.px(148), size.width())
        height = max(metrics.px(42), size.height())
        x = max(available.left() + margin, min(anchor.x(), available.right() - margin - width))
        below = available.bottom() - anchor.y() - margin
        if below >= height or below >= anchor.y() - available.top():
            y = min(anchor.y() + 2, available.bottom() - margin - height)
            offset = -metrics.px(_MENU_SLIDE_PX)
        else:
            y = max(available.top() + margin, anchor.y() - height - 2)
            offset = metrics.px(_MENU_SLIDE_PX)
        geometry = QRect(int(x), int(y), int(width), int(height))
        start_rect = geometry.translated(0, offset)
        self._stop_animation()
        self.setGeometry(start_rect)
        self.show()
        self.raise_()

        group = QParallelAnimationGroup(self)
        fade = QPropertyAnimation(self, b"windowOpacity", group)
        fade.setDuration(_MENU_ANIMATION_MS)
        fade.setStartValue(0.0)
        fade.setEndValue(1.0)
        fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        slide = QPropertyAnimation(self, b"pos", group)
        slide.setDuration(_MENU_ANIMATION_MS)
        slide.setStartValue(start_rect.topLeft())
        slide.setEndValue(geometry.topLeft())
        slide.setEasingCurve(QEasingCurve.Type.OutCubic)
        group.addAnimation(fade)
        group.addAnimation(slide)
        group.finished.connect(self._on_animation_finished)
        self._animation = group
        group.start()

    def _on_animation_finished(self) -> None:
        self._animation = None
        try:
            self.setWindowOpacity(1.0)
        except RuntimeError:
            return

    def hideEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        self._stop_animation()
        super().hideEvent(event)  # type: ignore[arg-type]

    def retranslate(self) -> None:
        text = tr("workspace.chat.delete_conversation")
        self.delete_action.setText(text)
        self.delete_action.setAccessibleName(text)
        self.delete_action.setToolTip(text)
        self.delete_action.setIcon(
            material_icon("delete", M3["error"], 15)
        )
        icon_side = metrics.px(15)
        self.delete_action.setIconSize(QSize(icon_side, icon_side))


# ── conversation row ──────────────────────────────────────────────────────
class _ConversationRow(QFrame):
    """Single selectable conversation entry with a right-click action menu."""

    def __init__(
        self,
        conversation_id: str,
        display: str,
        preview: str,
        *,
        active: bool,
        on_select: Any,
        on_context_menu: Any,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.conversation_id = str(conversation_id)
        self._active = bool(active)
        self._on_select = on_select
        self._on_context_menu = on_context_menu
        self.setObjectName("conversationRow")
        self.setProperty("active", "true" if active else "false")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setToolTip(display)

        layout = QHBoxLayout(self)
        metrics.margins(layout, 8, 6, 8, 6)
        metrics.spacing(layout, 8)

        self.indicator = QFrame(self)
        self.indicator.setObjectName("conversationActiveIndicator")
        self.indicator.setProperty("active", "true" if active else "false")
        self.indicator.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        metrics.fixed_width(self.indicator, 3)
        layout.addWidget(self.indicator, 0, Qt.AlignmentFlag.AlignVCenter)

        text_column = QVBoxLayout()
        text_column.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(text_column, 1)

        self.title_label = ElidedLabel(display, self)
        self.title_label.setObjectName("conversationTitleLabel")
        self.title_label.setProperty("hekFontRole", "body_small")
        self.title_label.setProperty("labelRole", "body_small")
        self.title_label.setFont(make_font("body_small"))
        self.title_label.setAlignment(
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        )
        set_label_color(
            self.title_label,
            M3["workspace_accent_ink"] if active else M3["workspace_ink"],
        )
        self.title_label.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        text_column.addWidget(self.title_label)

        self.preview_label = ElidedLabel(preview, self)
        self.preview_label.setObjectName("conversationPreviewLabel")
        self.preview_label.setProperty("hekFontRole", "body_small")
        self.preview_label.setProperty("labelRole", "body_small")
        self.preview_label.setFont(make_font("body_small"))
        self.preview_label.setAlignment(
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        )
        set_label_color(self.preview_label, M3["workspace_muted"])
        self.preview_label.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        self.preview_label.setVisible(bool(preview))
        text_column.addWidget(self.preview_label)
        layout.addLayout(text_column, 1)

    def mouseReleaseEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        button = getattr(event, "button", lambda: None)()
        if button == Qt.MouseButton.LeftButton and self.isEnabled():
            pos = event.position().toPoint()  # type: ignore[attr-defined]
            if self.rect().contains(pos):
                if callable(self._on_select):
                    self._on_select(self.conversation_id)
                event.accept()  # type: ignore[attr-defined]
                return
        super().mouseReleaseEvent(event)  # type: ignore[arg-type]

    def contextMenuEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        if self.isEnabled() and callable(self._on_context_menu):
            self._on_context_menu(self.conversation_id, event.globalPos())  # type: ignore[attr-defined]
            event.accept()  # type: ignore[attr-defined]
            return
        super().contextMenuEvent(event)  # type: ignore[arg-type]

    def set_active(self, active: bool, *, animated: bool = True) -> None:
        value = bool(active)
        self._active = value
        self.setProperty("active", "true" if value else "false")
        self.indicator.setProperty("active", "true" if value else "false")
        set_label_color(
            self.title_label,
            M3["workspace_accent_ink"] if value else M3["workspace_ink"],
        )
        repolish(self)
        repolish(self.indicator)
        repolish(self.title_label)

    def set_title(self, title: str) -> None:
        self.title_label.setText(str(title or ""))
        self.setToolTip(str(title or ""))

    def set_preview(self, preview: str) -> None:
        value = str(preview or "").strip()
        self.preview_label.setText(value)
        self.preview_label.setVisible(bool(value))


# ── sidebar ───────────────────────────────────────────────────────────────
class ConversationList(QFrame):
    """Left sidebar with the new-conversation action and project-grouped list."""

    new_requested = Signal()
    conversation_selected = Signal(str)
    conversation_delete_requested = Signal(str)
    collapsed_changed = Signal(bool)

    _EXPANDED_WIDTH = 276
    _COLLAPSED_WIDTH = 52

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("conversationSidebar")
        self._collapsed = False
        self._groups: list[dict[str, Any]] = []
        self._conversations: list[dict[str, Any]] = []
        self._active_conversation_id = ""
        self._suppress_history_signal = False
        self._collapsed_groups: set[str] = set()
        self._row_views: dict[str, _ConversationRow] = {}
        self._group_sections: dict[str, _GroupSection] = {}
        self._context_menu: _ConversationContextMenu | None = None
        self._context_menu_target = ""
        self._sidebar_animation: QParallelAnimationGroup | None = None
        self._sidebar_width = metrics.px(self._EXPANDED_WIDTH)
        self.setFixedWidth(self._sidebar_width)
        metrics.bind(self, self._apply_scale_width)

        root = QVBoxLayout(self)
        metrics.margins(root, 12, 12, 12, 12)
        metrics.spacing(root, 8)

        # ── header: title + collapse/expand chevron toggle ────────────────
        header_host = QWidget(self)
        header_host.setObjectName("conversationSidebarHeader")
        metrics.fixed_height(header_host, 28)
        header = QHBoxLayout(header_host)
        header.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(header, 4)
        self._header_layout = header
        self.history_title_label = ElidedLabel("", header_host)
        self.history_title_label.setObjectName("historyTitleLabel")
        self.history_title_label.setProperty("hekFontRole", "label_medium")
        self.history_title_label.setProperty("labelRole", "label_medium")
        self.history_title_label.setFont(make_font("label_medium"))
        self.history_title_label.setAlignment(
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        )
        set_label_color(self.history_title_label, M3["workspace_muted"])
        header.addWidget(
            self.history_title_label, 1, Qt.AlignmentFlag.AlignVCenter
        )
        self.collapse_button = _ChevronToggleButton(
            "chevron_left",
            glyph_size=18,
            parent=header_host,
            object_name="conversationHistoryCollapseButton",
        )
        metrics.fixed_size(self.collapse_button, 28, 28)
        self.collapse_button.clicked.connect(self._on_collapse_clicked)
        header.addWidget(
            self.collapse_button, 0, Qt.AlignmentFlag.AlignVCenter
        )
        root.addWidget(header_host)

        self._title_effect = QGraphicsOpacityEffect(self.history_title_label)
        self._title_effect.setOpacity(1.0)
        self._title_effect.setEnabled(False)
        self.history_title_label.setGraphicsEffect(self._title_effect)

        # ── expanded content: new-conversation button + scrollable list ───
        self._expanded_host = QWidget(self)
        self._expanded_host.setObjectName("conversationExpandedHost")
        self._expanded_host.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        expanded_layout = QVBoxLayout(self._expanded_host)
        expanded_layout.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(expanded_layout, 8)
        self.new_conversation_button = QPushButton("", self._expanded_host)
        self.new_conversation_button.setObjectName("workspaceNewConversationButton")
        self.new_conversation_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_conversation_button.setFont(make_font("label_medium"))
        self.new_conversation_button.setProperty("hekFontRole", "label_medium")
        metrics.fixed_height(self.new_conversation_button, 34)
        self.new_conversation_button.clicked.connect(self.new_requested.emit)
        expanded_layout.addWidget(self.new_conversation_button)

        self._scroll = QScrollArea(self._expanded_host)
        self._scroll.setObjectName("conversationHistoryList")
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self._scroll.setMinimumWidth(0)
        self.list_widget = self._scroll
        self._content = QWidget(self._scroll)
        self._content.setObjectName("conversationHistoryContent")
        self._content.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._content.setMinimumWidth(0)
        self._content.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        self._content_layout = QVBoxLayout(self._content)
        metrics.margins(self._content_layout, 0, 0, 4, 0)
        metrics.spacing(self._content_layout, 6)
        self._scroll.setWidget(self._content)
        expanded_layout.addWidget(self._scroll, 1)
        root.addWidget(self._expanded_host, 0)

        self._expanded_effect = QGraphicsOpacityEffect(self._expanded_host)
        self._expanded_effect.setOpacity(1.0)
        self._expanded_effect.setEnabled(False)
        self._expanded_host.setGraphicsEffect(self._expanded_effect)

        # ── collapsed rail action: compact new-conversation button ────────
        self.rail_new_button = QPushButton("", self)
        self.rail_new_button.setObjectName("workspaceNewConversationRailButton")
        self.rail_new_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rail_new_button.setFont(icon_font(18))
        self.rail_new_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        metrics.fixed_size(self.rail_new_button, 28, 28)
        self.rail_new_button.clicked.connect(self.new_requested.emit)
        root.addWidget(
            self.rail_new_button,
            0,
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
        )
        self._rail_effect = QGraphicsOpacityEffect(self.rail_new_button)
        self._rail_effect.setOpacity(1.0)
        self._rail_effect.setEnabled(False)
        self.rail_new_button.setGraphicsEffect(self._rail_effect)

        self.collapse_button.set_rotation_animated(0.0, animated=False)
        self._apply_collapsed_state(False)
        self.retranslate()
        font_manager.font_changed.connect(self.retranslate)
        font_manager.font_scale_changed.connect(self.retranslate)

    # ── sidebar collapse / expand ─────────────────────────────────────────
    def _get_sidebar_width(self) -> int:
        return int(self._sidebar_width)

    def _set_sidebar_width(self, value: int) -> None:
        self._sidebar_width = int(value)
        self.setFixedWidth(self._sidebar_width)

    sidebarWidth = Property(int, _get_sidebar_width, _set_sidebar_width)

    def _apply_scale_width(self) -> None:
        if self._sidebar_animation is not None:
            return
        target = metrics.px(
            self._COLLAPSED_WIDTH if self._collapsed else self._EXPANDED_WIDTH
        )
        self._set_sidebar_width(target)

    def _stop_sidebar_animation(self) -> None:
        animation = self._sidebar_animation
        if animation is not None:
            self._sidebar_animation = None
            animation.stop()
            animation.deleteLater()

    def _apply_collapsed_state(self, collapsed: bool) -> None:
        """Final, resting visual state for the given collapse state."""
        target = metrics.px(
            self._COLLAPSED_WIDTH if collapsed else self._EXPANDED_WIDTH
        )
        self._set_sidebar_width(target)
        if collapsed:
            self.history_title_label.hide()
            self._expanded_host.hide()
            self._reset_effect(self._title_effect)
            self._reset_effect(self._expanded_effect)
            self.rail_new_button.show()
            self._reset_effect(self._rail_effect)
        else:
            self.history_title_label.show()
            self._expanded_host.show()
            self._reset_effect(self._title_effect)
            self._reset_effect(self._expanded_effect)
            self.rail_new_button.hide()
            self._reset_effect(self._rail_effect)

    @staticmethod
    def _reset_effect(effect: QGraphicsOpacityEffect) -> None:
        effect.setOpacity(1.0)
        effect.setEnabled(False)

    def is_collapsed(self) -> bool:
        return self._collapsed

    def set_collapsed(self, collapsed: bool) -> None:
        """Collapse the whole history sidebar to a compact rail or expand it."""
        value = bool(collapsed)
        if value == self._collapsed:
            return
        self._collapsed = value
        self._update_collapse_tooltip()
        self.collapse_button.set_rotation_animated(
            180.0 if value else 0.0,
            animated=bool(self.isVisible()),
        )
        self._animate_sidebar(value)
        self.collapsed_changed.emit(value)

    def _on_collapse_clicked(self, _checked: bool = False) -> None:
        self.set_collapsed(not self._collapsed)

    def _update_collapse_tooltip(self) -> None:
        key = (
            "workspace.chat.expand_history"
            if self._collapsed
            else "workspace.chat.collapse_history"
        )
        self.collapse_button.setToolTip(tr(key))
        self.collapse_button.setAccessibleName(tr(key))

    def _animate_sidebar(self, collapsed: bool) -> None:
        self._stop_sidebar_animation()
        target_width = metrics.px(
            self._COLLAPSED_WIDTH if collapsed else self._EXPANDED_WIDTH
        )
        if not self.isVisible():
            self._apply_collapsed_state(collapsed)
            return

        # Capture resting visibility before showing layers for the cross-fade.
        title_was_hidden = self.history_title_label.isHidden()
        expanded_was_hidden = self._expanded_host.isHidden()
        rail_was_hidden = self.rail_new_button.isHidden()
        if collapsed:
            title_start = (
                1.0 if title_was_hidden
                else self._effect_opacity(self._title_effect, 1.0)
            )
            expanded_start = (
                1.0 if expanded_was_hidden
                else self._effect_opacity(self._expanded_effect, 1.0)
            )
            rail_start = (
                0.0 if rail_was_hidden
                else self._effect_opacity(self._rail_effect, 0.0)
            )
        else:
            title_start = (
                0.0 if title_was_hidden
                else self._effect_opacity(self._title_effect, 0.0)
            )
            expanded_start = (
                0.0 if expanded_was_hidden
                else self._effect_opacity(self._expanded_effect, 0.0)
            )
            rail_start = (
                1.0 if rail_was_hidden
                else self._effect_opacity(self._rail_effect, 1.0)
            )
        # Prepare both layers so the cross-fade starts from real opacity.
        self.history_title_label.show()
        self._expanded_host.show()
        self.rail_new_button.show()
        self._title_effect.setEnabled(True)
        self._expanded_effect.setEnabled(True)
        self._rail_effect.setEnabled(True)
        self._title_effect.setOpacity(title_start)
        self._expanded_effect.setOpacity(expanded_start)
        self._rail_effect.setOpacity(rail_start)

        group = QParallelAnimationGroup(self)

        width_anim = QPropertyAnimation(self, b"sidebarWidth", group)
        width_anim.setDuration(_ANIMATION_MS)
        width_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        width_anim.setStartValue(int(self._sidebar_width))
        width_anim.setEndValue(int(target_width))
        group.addAnimation(width_anim)

        def add_fade(
            effect: QGraphicsOpacityEffect, start: float, end: float, ms: int
        ) -> None:
            anim = QPropertyAnimation(effect, b"opacity", group)
            anim.setDuration(ms)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            anim.setStartValue(float(start))
            anim.setEndValue(float(end))
            group.addAnimation(anim)

        if collapsed:
            add_fade(self._title_effect, title_start, 0.0, 120)
            add_fade(self._expanded_effect, expanded_start, 0.0, 140)
            add_fade(self._rail_effect, rail_start, 1.0, 180)
        else:
            add_fade(self._title_effect, title_start, 1.0, 180)
            add_fade(self._expanded_effect, expanded_start, 1.0, 200)
            add_fade(self._rail_effect, rail_start, 0.0, 90)

        group.finished.connect(
            lambda v=collapsed: self._on_sidebar_animation_finished(v)
        )
        self._sidebar_animation = group
        group.start()

    @staticmethod
    def _effect_opacity(effect: QGraphicsOpacityEffect, default: float) -> float:
        try:
            return float(effect.opacity())
        except RuntimeError:
            return default

    def _on_sidebar_animation_finished(self, collapsed: bool) -> None:
        self._sidebar_animation = None
        if collapsed != self._collapsed:
            return
        self._apply_collapsed_state(collapsed)
        self._refresh_icons()

    # ── public API ────────────────────────────────────────────────────────
    @property
    def conversations(self) -> list[dict[str, Any]]:
        return [dict(item) for item in self._conversations]

    @property
    def groups(self) -> list[dict[str, Any]]:
        return [
            {
                "key": str(group.get("key") or ""),
                "name": str(group.get("name") or ""),
                "conversations": [dict(item) for item in group.get("conversations", [])],
            }
            for group in self._groups
        ]

    def group_header(self, key: str) -> QWidget | None:
        section = self._group_sections.get(str(key))
        return section.header if section is not None else None

    def group_item(self, key: str) -> QWidget | None:
        return self._group_sections.get(str(key))

    def row_item(self, conversation_id: str) -> QWidget | None:
        return self._row_views.get(str(conversation_id))

    def current_conversation_id(self) -> str:
        return self._active_conversation_id

    def set_conversations(
        self, conversations: list[dict[str, Any]], active_id: str = ""
    ) -> None:
        """Compatibility wrapper: render a flat list in a single group."""
        items = [
            {
                "id": str(item.get("id") or ""),
                "title": str(item.get("title") or ""),
                "preview": str(item.get("preview") or ""),
                "updated_at": str(item.get("updated_at") or ""),
                "project_path": str(item.get("project_path") or ""),
                "project_name": str(item.get("project_name") or ""),
            }
            for item in conversations
            if isinstance(item, dict) and item.get("id")
        ]
        self.set_grouped_conversations(
            [
                {
                    "key": "",
                    "name": tr("workspace.chat.unassigned_group"),
                    "conversations": items,
                }
            ],
            active_id,
        )

    def set_grouped_conversations(
        self, groups: list[dict[str, Any]], active_id: str = ""
    ) -> None:
        self._groups = []
        self._conversations = []
        for group in groups:
            if not isinstance(group, dict):
                continue
            items = [
                {
                    "id": str(item.get("id") or ""),
                    "title": str(item.get("title") or ""),
                    "preview": str(item.get("preview") or ""),
                    "updated_at": str(item.get("updated_at") or ""),
                    "project_path": str(item.get("project_path") or ""),
                    "project_name": str(item.get("project_name") or ""),
                }
                for item in (group.get("conversations") or [])
                if isinstance(item, dict) and item.get("id")
            ]
            if not items and not str(group.get("key") or ""):
                continue
            key = str(group.get("key") or "")
            name = str(group.get("name") or "") or tr("workspace.chat.unassigned_group")
            self._groups.append({"key": key, "name": name, "conversations": items})
            self._conversations.extend(items)
        self._active_conversation_id = str(active_id or "")
        self._render()

    def clear(self) -> None:
        self._groups = []
        self._conversations = []
        self._active_conversation_id = ""
        self._collapsed_groups = set()
        self._row_views = {}
        self._group_sections = {}
        self._context_menu_target = ""
        if self._context_menu is not None:
            self._context_menu.hide()
        self._render()

    def update_conversation_title(self, conversation_id: str, title: str) -> None:
        cid = str(conversation_id)
        for group in self._groups:
            for item in group["conversations"]:
                if item["id"] == cid:
                    item["title"] = str(title or "")
                    break
        for item in self._conversations:
            if item["id"] == cid:
                item["title"] = str(title or "")
                break
        display = str(title or "") or self._conversation_title({"title": ""})
        row = self._row_views.get(cid)
        if row is not None:
            row.set_title(display)

    def update_conversation_preview(
        self, conversation_id: str, preview: str
    ) -> None:
        cid = str(conversation_id)
        value = str(preview or "").strip()
        for group in self._groups:
            for item in group["conversations"]:
                if item["id"] == cid:
                    item["preview"] = value
                    break
        for item in self._conversations:
            if item["id"] == cid:
                item["preview"] = value
                break
        row = self._row_views.get(cid)
        if row is not None:
            row.set_preview(value)

    def set_enabled(self, enabled: bool) -> None:
        self.new_conversation_button.setEnabled(bool(enabled))
        self.rail_new_button.setEnabled(bool(enabled))
        self._scroll.setEnabled(bool(enabled))

    # ── rendering ─────────────────────────────────────────────────────────
    def _clear_content(self) -> None:
        while self._content_layout.count():
            item = self._content_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def _render(self) -> None:
        self._suppress_history_signal = True
        self._row_views = {}
        self._group_sections = {}
        try:
            scroll_bar = self._scroll.verticalScrollBar()
            previous_scroll = scroll_bar.value() if scroll_bar is not None else 0
            self._clear_content()
            if not self._groups:
                empty = make_label(
                    tr("workspace.chat.empty_history"),
                    "body_small",
                    color=M3["workspace_muted"],
                    parent=self._content,
                    object_name="conversationEmptyLabel",
                    wrap=True,
                    align=Qt.AlignmentFlag.AlignCenter,
                )
                self._content_layout.addWidget(empty)
            else:
                for group in self._groups:
                    group_key = str(group["key"] or "")
                    name = str(group["name"] or "")
                    items = list(group["conversations"])
                    section = _GroupSection(
                        group_key,
                        name,
                        len(items),
                        collapsed=group_key in self._collapsed_groups,
                        on_toggled=self._on_group_toggled,
                        parent=self._content,
                    )
                    self._group_sections[group_key] = section
                    for item in items:
                        conversation_id = str(item["id"])
                        display = self._conversation_title(item)
                        preview = str(item.get("preview") or "").strip()
                        active = conversation_id == self._active_conversation_id
                        row = _ConversationRow(
                            conversation_id,
                            display,
                            preview,
                            active=active,
                            on_select=self._on_row_selected,
                            on_context_menu=self._on_row_context_menu,
                            parent=section.body,
                        )
                        section.body_layout.addWidget(row)
                        self._row_views[conversation_id] = row
                    self._content_layout.addWidget(section)
            self._content_layout.addStretch(1)
            if previous_scroll:
                QTimer.singleShot(
                    0, lambda v=previous_scroll: self._restore_scroll(v)
                )
        finally:
            self._suppress_history_signal = False

    def _restore_scroll(self, value: int) -> None:
        if not isValid(self):
            return
        bar = self._scroll.verticalScrollBar()
        if bar is not None:
            bar.setValue(min(int(value), bar.maximum()))

    def _on_group_toggled(self, group_key: str, collapsed: bool) -> None:
        if collapsed:
            self._collapsed_groups.add(str(group_key))
        else:
            self._collapsed_groups.discard(str(group_key))

    def _on_row_selected(self, conversation_id: str) -> None:
        if self._suppress_history_signal:
            return
        cid = str(conversation_id)
        if not cid or cid == self._active_conversation_id:
            return
        self._active_conversation_id = cid
        for key, row in self._row_views.items():
            row.set_active(key == cid, animated=True)
        self.conversation_selected.emit(cid)

    def _on_row_context_menu(self, conversation_id: str, global_pos: object) -> None:
        if self._suppress_history_signal or not self.isEnabled():
            return
        cid = str(conversation_id)
        if not cid:
            return
        self._context_menu_target = cid
        if self._context_menu is None:
            self._context_menu = _ConversationContextMenu(
                self, on_delete=self._on_context_menu_delete
            )
        self._context_menu.show_at(global_pos)  # type: ignore[arg-type]

    def _on_context_menu_delete(self) -> None:
        cid = self._context_menu_target
        self._context_menu_target = ""
        if cid and not self._suppress_history_signal:
            self.conversation_delete_requested.emit(cid)

    def _conversation_title(self, item: dict[str, Any]) -> str:
        return str(item.get("title") or "") or tr("workspace.chat.untitled")

    # ── i18n / theme ──────────────────────────────────────────────────────
    def _refresh_icons(self) -> None:
        accent = M3.get("workspace_accent_ink", M3["primary"])
        icon_side = metrics.px(16)
        self.new_conversation_button.setIcon(material_icon("add", accent, 16))
        self.new_conversation_button.setIconSize(QSize(icon_side, icon_side))
        self.rail_new_button.setIcon(material_icon("add", accent, 18))
        rail_side = metrics.px(18)
        self.rail_new_button.setIconSize(QSize(rail_side, rail_side))
        self.collapse_button.update()

    def retranslate(self, *_args: object) -> None:
        self.history_title_label.setText(tr("workspace.chat.history_title"))
        self._update_collapse_tooltip()
        new_text = tr("workspace.chat.new")
        self.new_conversation_button.setText(new_text)
        self.new_conversation_button.setAccessibleName(new_text)
        self.rail_new_button.setToolTip(new_text)
        self.rail_new_button.setAccessibleName(new_text)
        if self._context_menu is not None:
            self._context_menu.retranslate()
        self._refresh_icons()
        self._render()
