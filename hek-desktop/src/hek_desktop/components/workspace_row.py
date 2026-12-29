"""Row component for one workspace in the home workspace list."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ..i18n import tr
from ..services.workspace_service import Workspace
from ..theme import M3, icon_font
from ..ui.style import make_button, make_icon_button, make_label

class WorkspaceRow(QFrame):
    enter_requested = Signal()
    delete_requested = Signal()

    def __init__(self, workspace: Workspace, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("workspaceRow")
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setFixedHeight(64)
        self.workspace_id = workspace.workspace_id
        self._owner = workspace.owner

        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 8, 12, 8)
        layout.setSpacing(10)

        # Workspace icon tile.
        self.icon_label = QLabel("folder_open", self)
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon_label.setFixedSize(32, 32)
        self.icon_label.setFont(icon_font(18))
        self.icon_label.setObjectName("workspaceIcon")
        layout.addWidget(self.icon_label, 0, Qt.AlignmentFlag.AlignVCenter)

        texts = QVBoxLayout()
        texts.setContentsMargins(0, 0, 0, 0)
        texts.setSpacing(3)

        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(8)
        self.name_label = make_label(workspace.name, "title_small", parent=self)
        title_row.addWidget(self.name_label)
        self.owner_label = None
        if workspace.owner:
            self.owner_label = make_label(
                tr("list.owner_tag", owner=workspace.owner), "label_medium", parent=self
            )
            self.owner_label.setObjectName("ownerTag")
            title_row.addWidget(self.owner_label)
        title_row.addStretch(1)
        texts.addLayout(title_row)

        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(0, 0, 0, 0)
        meta_row.setSpacing(8)
        self.id_label = make_label(
            workspace.workspace_id, "label_medium", color=M3["on_surface_variant"], parent=self
        )
        self.id_label.setObjectName("idTag")
        meta_row.addWidget(self.id_label)
        self.path_label = make_label(
            workspace.path or "-",
            "body_small",
            color=M3["on_surface_variant"],
            parent=self,
        )
        if workspace.path:
            self.path_label.setToolTip(workspace.path)
        meta_row.addWidget(self.path_label, 1)
        texts.addLayout(meta_row)

        # Backward-compatible alias for the secondary text label.
        self.subtitle_label = self.path_label

        labels: list[QWidget] = [self.name_label, self.id_label, self.path_label, self.icon_label]
        if self.owner_label is not None:
            labels.append(self.owner_label)
        # Clicks should reach the row/list, not be swallowed by labels.
        for label in labels:
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addLayout(texts, 1)

        self.enter_button = make_button(
            tr("list.enter"),
            "tonal",
            self.enter_requested.emit,
            parent=self,
            object_name="workspaceEnterButton",
        )
        self.enter_button.setFixedSize(72, 28)
        layout.addWidget(self.enter_button, 0, Qt.AlignmentFlag.AlignVCenter)

        self.delete_button = make_icon_button(
            "delete",
            tr("list.delete_tooltip"),
            self.delete_requested.emit,
            parent=self,
            object_name="workspaceDeleteButton",
            danger=True,
            icon_size=16,
        )
        self.delete_button.setFixedSize(28, 28)
        self.delete_button.hide()
        layout.addWidget(self.delete_button, 0, Qt.AlignmentFlag.AlignVCenter)

    def enterEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        """悬停项目行时显现删除操作，默认保持列表整洁。"""
        self.delete_button.show()
        super().enterEvent(event)  # type: ignore[arg-type]

    def leaveEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        """指针离开后隐藏删除按钮。"""
        self.delete_button.hide()
        super().leaveEvent(event)  # type: ignore[arg-type]

    def retranslate(self) -> None:
        self.enter_button.setText(tr("list.enter"))
        self.delete_button.setToolTip(tr("list.delete_tooltip"))
        self.delete_button.setAccessibleName(tr("list.delete_tooltip"))
        if self.owner_label is not None:
            self.owner_label.setText(tr("list.owner_tag", owner=self._owner))

    def mouseDoubleClickEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        self.enter_requested.emit()
        super().mouseDoubleClickEvent(event)  # type: ignore[arg-type]
