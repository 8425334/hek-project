"""Projects section of the workspace detail page: header, list and empty state."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import QFrame, QListWidget, QListWidgetItem, QStackedWidget, QVBoxLayout, QWidget

from ..i18n import tr
from ..services.project_service import Project
from ..theme import M3
from ..ui.style import make_button, make_icon_button
from ..ui.widgets import FitListWidget
from .page_header import SectionHeader
from .project_row import ProjectRow
from .state_views import EmptyState


class ProjectListSection(QWidget):
    open_requested = Signal(str)
    refresh_requested = Signal()
    add_requested = Signal()
    git_requested = Signal(str)
    onboard_all_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        self.header = SectionHeader("", self)
        self._can_add = True
        self._can_onboard = False
        self.onboard_all_button = make_button(
            tr("detail.onboard_all"),
            "primary",
            self.onboard_all_requested.emit,
            parent=self,
            object_name="projectsOnboardAllButton",
        )
        self.onboard_all_button.setProperty("compact", True)
        self.onboard_all_button.setVisible(False)
        self.add_button = make_icon_button(
            "add",
            tr("detail.add_project_title"),
            self.add_requested.emit,
            parent=self,
            object_name="projectAddButton",
        )
        self.refresh_button = make_icon_button(
            "refresh",
            tr("detail.projects_refresh"),
            self.refresh_requested.emit,
            parent=self,
            object_name="projectsRefreshButton",
        )
        self.header.add_action(self.onboard_all_button)
        self.header.add_action(self.add_button)
        self.header.add_action(self.refresh_button)
        layout.addWidget(self.header)

        self.stack = QStackedWidget(self)
        self.empty_state = EmptyState(
            "",
            "",
            title_role="title_medium",
            title_color=M3["on_surface_variant"],
            hint_role="body_small",
            hint_color=M3["on_surface_variant"],
            spacing=4,
            top_margin=12,
            parent=self,
        )
        self.stack.addWidget(self.empty_state)

        self.list_widget = FitListWidget(self.stack)
        self.list_widget.setObjectName("projectList")
        self.list_widget.setSpacing(4)
        self.list_widget.setFrameShape(QFrame.Shape.NoFrame)
        self.list_widget.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_widget.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.stack.addWidget(self.list_widget)
        layout.addWidget(self.stack, 1)

        self._projects: list[Project] = []
        self._rows: list[ProjectRow] = []
        self.retranslate()

    # ── public state ──────────────────────────────────────────────────────
    @property
    def projects(self) -> list[Project]:
        return list(self._projects)

    @property
    def project_rows(self) -> list[ProjectRow]:
        return list(self._rows)

    # ── actions ───────────────────────────────────────────────────────────
    def set_projects(self, projects: list[Project]) -> None:
        self._projects = list(projects)
        self._rows = []
        self.list_widget.clear()
        for project in self._projects:
            item = QListWidgetItem()
            item.setSizeHint(QSize(0, 64))
            self.list_widget.addItem(item)
            row = ProjectRow(project, self.list_widget)
            row.open_requested.connect(lambda path=project.path: self.open_requested.emit(path))
            row.git_requested.connect(lambda path=project.path: self.git_requested.emit(path))
            self.list_widget.setItemWidget(item, row)
            self._rows.append(row)
        self.list_widget.fit_items()
        self._update_title()
        self.stack.setCurrentIndex(1 if self._projects else 0)

    def set_can_add(self, can_add: bool) -> None:
        """Show/hide the add-project entry (hidden for root-repo workspaces)."""
        self._can_add = bool(can_add)
        self.add_button.setVisible(self._can_add)

    def set_can_onboard(self, can_onboard: bool) -> None:
        """Show/hide the merged one-click onboarding entry."""
        self._can_onboard = bool(can_onboard)
        self.onboard_all_button.setVisible(self._can_onboard)

    def _update_title(self) -> None:
        self.header.title_label.setText(
            tr("detail.projects_title_count", count=len(self._projects))
        )

    def retranslate(self, *_args: object) -> None:
        self.onboard_all_button.setText(tr("detail.onboard_all"))
        self.onboard_all_button.setToolTip(tr("detail.onboard_all_desc"))
        self.onboard_all_button.setAccessibleName(tr("detail.onboard_all"))
        self.add_button.setToolTip(tr("detail.add_project_title"))
        self.add_button.setAccessibleName(tr("detail.add_project_title"))
        self.refresh_button.setToolTip(tr("detail.projects_refresh"))
        self.refresh_button.setAccessibleName(tr("detail.projects_refresh"))
        self.empty_state.set_title(tr("detail.projects_empty"))
        self.empty_state.set_hint(tr("detail.projects_empty_hint"))
        self._update_title()
        for row in self._rows:
            row.retranslate()
