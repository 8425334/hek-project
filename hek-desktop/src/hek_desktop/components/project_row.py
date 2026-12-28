"""Row component for one project (Git repository) inside a workspace."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from ..i18n import tr
from ..services.project_service import Project
from ..theme import M3
from ..ui.style import make_icon_button, make_label


class ProjectRow(QFrame):
    open_requested = Signal()
    git_requested = Signal(str)
    approval_config_requested = Signal(str)

    def __init__(self, project: Project, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("projectRow")
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(60)
        self.project = project

        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 8, 8, 8)
        layout.setSpacing(8)

        texts = QVBoxLayout()
        texts.setContentsMargins(0, 0, 0, 0)
        texts.setSpacing(2)
        name_label = make_label(project.name, "title_medium", parent=self)
        subtitle_label = make_label(
            project.display_path, "body_small", color=M3["on_surface_variant"], parent=self
        )
        subtitle_label.setToolTip(project.path)
        for label in (name_label, subtitle_label):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        texts.addWidget(name_label)
        texts.addWidget(subtitle_label)
        layout.addLayout(texts, 1)

        self.git_button = make_icon_button(
            "commit",
            tr("git.button"),
            lambda: self.git_requested.emit(self.project.path),
            parent=self,
            object_name="projectGitButton",
        )
        layout.addWidget(self.git_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.approval_config_button = make_icon_button(
            "verified_user",
            tr("approval_config.button"),
            lambda: self.approval_config_requested.emit(self.project.path),
            parent=self,
            object_name="projectRowApprovalConfigButton",
        )
        layout.addWidget(
            self.approval_config_button, 0, Qt.AlignmentFlag.AlignVCenter
        )
        self.open_button = make_icon_button(
            "chevron_right",
            tr("detail.open_project"),
            self.open_requested.emit,
            parent=self,
            object_name="projectOpenButton",
        )
        layout.addWidget(self.open_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.retranslate()

    def retranslate(self) -> None:
        self.git_button.setToolTip(tr("git.button"))
        self.git_button.setAccessibleName(tr("git.button"))
        self.approval_config_button.setToolTip(tr("approval_config.button"))
        self.approval_config_button.setAccessibleName(tr("approval_config.button"))
        self.open_button.setToolTip(tr("detail.open_project"))
        self.open_button.setAccessibleName(tr("detail.open_project"))

    def mouseReleaseEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        if getattr(event, "button", lambda: None)() == Qt.MouseButton.LeftButton:
            self.open_requested.emit()
        super().mouseReleaseEvent(event)  # type: ignore[arg-type]
