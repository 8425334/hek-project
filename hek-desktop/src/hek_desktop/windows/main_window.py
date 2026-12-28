"""Main window shell: page stack, menu bar, status bar, geometry and persistence.

Contains no business logic; pages communicate only through ``Navigator``.
"""

from __future__ import annotations

import json
from typing import Any

from PySide6.QtCore import QEvent, QRect, QSettings, Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QMainWindow,
    QMenuBar,
    QSplitter,
    QStackedWidget,
    QWidget,
)

from ..constants import APPLICATION, ORGANIZATION
from ..i18n import (
    DEFAULT_LANGUAGE,
    KEY_LANGUAGE,
    language_manager,
    normalize_language,
    set_language,
    tr,
)
from ..navigation import Navigator, PageKey
from ..pages.project_detail_page import ProjectDetailPage
from ..pages.requirement_create_page import RequirementCreatePage
from ..pages.requirement_detail_page import RequirementDetailPage
from ..pages.settings_page import SettingsPage
from ..pages.workspace_overview_page import WorkspaceOverviewPage
from ..pages.workspace_list_page import WorkspaceListPage
from ..services.agent_language import (
    DEFAULT_AGENT_LANGUAGE,
    KEY_AGENT_LANGUAGE,
    set_agent_language,
)
from ..services.desktop_request_service import DesktopRequestService
from ..services.approval_config_service import ApprovalConfigService
from ..services.board_service import BoardService
from ..services.gates_service import GatesService
from ..services.git_service import GitService
from ..services.lifecycle_service import LifecycleService
from ..services.maintenance_service import MaintenanceService
from ..services.migration_service import MigrationService
from ..services.membership_service import MembershipService
from ..services.scope_service import WorkspaceScopeService
from ..services.workspace_binding_service import WorkspaceBindingService
from ..services.onboarding_service import OnboardingService
from ..services.requirement_draft_store import RequirementDraftStore
from ..services.uninstall_service import UninstallService
from ..services.upgrade_service import UpgradeService
from ..services.workspace_service import WorkspaceService
from ..components.window_title_bar import WindowTitleBar
from ..theme import DEFAULT_THEME, KEY_THEME, app_icon, normalize_theme, register_fonts, set_theme
from ..ui.style import apply_style

KEY_LAST_WORKSPACE = "last_workspace_id"
KEY_GEOMETRY = "window/geometry"
KEY_SPLITTER_SIZES = "window/splitter_sizes"

DEFAULT_SIZE = (1180, 780)
MINIMUM_SIZE = (960, 640)
_RESIZE_BORDER = 5
_RESIZE_CORNER = 10


class _WindowResizeHandle(QWidget):
    """Invisible edge/corner strip that starts native system resizing."""

    def __init__(
        self,
        parent: QWidget,
        edges: Qt.Edge,
        cursor: Qt.CursorShape,
    ) -> None:
        super().__init__(parent)
        self._edges = edges
        self.setCursor(cursor)

    def mousePressEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        if getattr(event, "button", lambda: None)() == Qt.MouseButton.LeftButton:
            window = self.window()
            handle = window.windowHandle() if window is not None else None
            if handle is not None and handle.startSystemResize(self._edges):
                event.accept()  # type: ignore[attr-defined]
                return
        super().mousePressEvent(event)  # type: ignore[arg-type]


class MainWindow(QMainWindow):
    def __init__(
        self,
        *,
        workspace_service: WorkspaceService | None = None,
        settings: QSettings | None = None,
        onboarding_service: OnboardingService | None = None,
        uninstall_service: UninstallService | None = None,
        terminal_session_factory: object | None = None,
        upgrade_service: UpgradeService | None = None,
        lifecycle_service: LifecycleService | None = None,
        desktop_request_service: DesktopRequestService | None = None,
        workspace_binding_service: WorkspaceBindingService | None = None,
        membership_service: MembershipService | None = None,
        maintenance_service: MaintenanceService | None = None,
        git_service: GitService | None = None,
        board_service: BoardService | None = None,
        approval_config_service: ApprovalConfigService | None = None,
        migration_service: MigrationService | None = None,
        gates_service: GatesService | None = None,
        requirement_draft_store: RequirementDraftStore | None = None,
    ) -> None:
        super().__init__()
        register_fonts()
        self._service = workspace_service or WorkspaceService()
        self._onboarding_service = onboarding_service
        self._uninstall_service = uninstall_service
        self._upgrade_service = upgrade_service
        self._lifecycle_service = lifecycle_service
        self._desktop_request_service = desktop_request_service
        self._workspace_binding_service = (
            workspace_binding_service or WorkspaceBindingService()
        )
        self._membership_service = membership_service
        self._maintenance_service = maintenance_service
        self._git_service = git_service
        self._board_service = board_service
        self._approval_config_service = approval_config_service
        self._migration_service = migration_service
        self._gates_service = gates_service
        self._requirement_draft_store = requirement_draft_store
        self._terminal_session_factory = terminal_session_factory
        self._settings = settings or QSettings(ORGANIZATION, APPLICATION)
        stored_language = self._settings.value(KEY_LANGUAGE, DEFAULT_LANGUAGE)
        set_language(normalize_language(str(stored_language or DEFAULT_LANGUAGE)))
        stored_theme = self._settings.value(KEY_THEME, DEFAULT_THEME)
        set_theme(normalize_theme(str(stored_theme or DEFAULT_THEME)))
        stored_agent_language = self._settings.value(
            KEY_AGENT_LANGUAGE, DEFAULT_AGENT_LANGUAGE
        )
        set_agent_language(str(stored_agent_language or DEFAULT_AGENT_LANGUAGE))
        self._last_workspace_id = str(self._settings.value(KEY_LAST_WORKSPACE, "") or "").strip()
        self._return_location: tuple[PageKey, dict[str, Any]] = (PageKey.WORKSPACE_LIST, {})

        self.setWindowTitle("HEK Desktop")
        self.setWindowIcon(app_icon())
        self.setMinimumSize(*MINIMUM_SIZE)
        # Custom title bar (Windows-style caption with page actions).
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        self._title_bar = WindowTitleBar(self)
        self.setMenuWidget(self._title_bar)

        self.stack = QStackedWidget(self)
        self.stack.setObjectName("pageStack")
        self.setCentralWidget(self.stack)
        self._build_resize_handles()
        apply_style(self)

        self.navigator = Navigator(self.stack, self)
        self.navigator.status_message.connect(self._show_status)
        self.navigator.navigated.connect(self._on_navigated)
        self.navigator.open_settings_requested.connect(self._open_settings)
        language_manager.language_changed.connect(self.retranslate)

        self._build_menu()
        self._build_pages()
        self._restore_geometry()
        self._restore_splitter_sizes()
        self._startup_navigate()

    @property
    def settings(self) -> QSettings:
        return self._settings

    # ── setup ─────────────────────────────────────────────────────────────
    def _build_menu(self) -> None:
        self._menu_bar = QMenuBar(self._title_bar)
        self._file_menu = self._menu_bar.addMenu(tr("menu.file"))
        self._quit_action = QAction(tr("menu.quit"), self)
        self._quit_action.setShortcut(QKeySequence.StandardKey.Quit)
        self._quit_action.triggered.connect(self.close)
        self._file_menu.addAction(self._quit_action)
        self._title_bar.set_menu_bar(self._menu_bar)
        self._title_bar.attach_window(self)

    def retranslate(self, *_args: object) -> None:
        self._file_menu.setTitle(tr("menu.file"))
        self._quit_action.setText(tr("menu.quit"))
        self._title_bar.retranslate()

    # ── frameless window chrome ───────────────────────────────────────────
    def _build_resize_handles(self) -> None:
        edge = Qt.Edge
        cursor = Qt.CursorShape
        specs = (
            ("left", edge.LeftEdge, cursor.SizeHorCursor),
            ("right", edge.RightEdge, cursor.SizeHorCursor),
            ("top", edge.TopEdge, cursor.SizeVerCursor),
            ("bottom", edge.BottomEdge, cursor.SizeVerCursor),
            (
                "top_left",
                edge.TopEdge | edge.LeftEdge,
                cursor.SizeFDiagCursor,
            ),
            (
                "bottom_right",
                edge.BottomEdge | edge.RightEdge,
                cursor.SizeFDiagCursor,
            ),
            (
                "top_right",
                edge.TopEdge | edge.RightEdge,
                cursor.SizeBDiagCursor,
            ),
            (
                "bottom_left",
                edge.BottomEdge | edge.LeftEdge,
                cursor.SizeBDiagCursor,
            ),
        )
        self._resize_handles = {
            name: _WindowResizeHandle(self, edges, shape)
            for name, edges, shape in specs
        }
        self._sync_resize_handles()

    def _sync_resize_handles(self) -> None:
        handles = getattr(self, "_resize_handles", None)
        if not handles:
            return
        visible = not (self.isMaximized() or self.isFullScreen())
        width, height = self.width(), self.height()
        border, corner = _RESIZE_BORDER, _RESIZE_CORNER
        geometry = {
            "left": QRect(0, corner, border, max(0, height - 2 * corner)),
            "right": QRect(
                width - border, corner, border, max(0, height - 2 * corner)
            ),
            "top": QRect(corner, 0, max(0, width - 2 * corner), border),
            "bottom": QRect(
                corner, height - border, max(0, width - 2 * corner), border
            ),
            "top_left": QRect(0, 0, corner, corner),
            "top_right": QRect(width - corner, 0, corner, corner),
            "bottom_left": QRect(0, height - corner, corner, corner),
            "bottom_right": QRect(width - corner, height - corner, corner, corner),
        }
        for name, handle in handles.items():
            handle.setGeometry(geometry[name])
            handle.setVisible(visible)
            if visible:
                handle.raise_()

    def resizeEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)  # type: ignore[arg-type]
        self._sync_resize_handles()

    def changeEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        super().changeEvent(event)  # type: ignore[arg-type]
        if getattr(event, "type", lambda: None)() == QEvent.Type.WindowStateChange:
            self._sync_resize_handles()

    def _build_pages(self) -> None:
        scope_service = WorkspaceScopeService(
            self._service, self._workspace_binding_service
        )
        workspace_list = WorkspaceListPage(
            self.navigator,
            self._service,
            workspace_binding_service=self._workspace_binding_service,
        )
        workspace_overview = WorkspaceOverviewPage(
            self.navigator,
            self._service,
            scope_service=scope_service,
            lifecycle_service=self._lifecycle_service,
            desktop_request_service=self._desktop_request_service,
            onboarding_service=self._onboarding_service,
            terminal_session_factory=self._terminal_session_factory,
            membership_service=self._membership_service,
            git_service=self._git_service,
            board_service=self._board_service,
            gates_service=self._gates_service,
            upgrade_service=self._upgrade_service,
            approval_config_service=self._approval_config_service,
        )
        project_detail = ProjectDetailPage(
            self.navigator,
            self._service,
            onboarding_service=self._onboarding_service,
            uninstall_service=self._uninstall_service,
            terminal_session_factory=self._terminal_session_factory,
            upgrade_service=self._upgrade_service,
            scope_service=scope_service,
            maintenance_service=self._maintenance_service,
            git_service=self._git_service,
            approval_config_service=self._approval_config_service,
            migration_service=self._migration_service,
            gates_service=self._gates_service,
            desktop_request_service=self._desktop_request_service,
        )

        requirement_detail = RequirementDetailPage(
            self.navigator,
            self._service,
            lifecycle_service=self._lifecycle_service,
            desktop_request_service=self._desktop_request_service,
            scope_service=scope_service,
            terminal_session_factory=self._terminal_session_factory,
            approval_config_service=self._approval_config_service,
        )
        requirement_create = RequirementCreatePage(
            self.navigator,
            self._service,
            lifecycle_service=self._lifecycle_service,
            desktop_request_service=self._desktop_request_service,
            scope_service=scope_service,
            terminal_session_factory=self._terminal_session_factory,
            draft_store=self._requirement_draft_store,
        )

        settings_page = SettingsPage(
            self.navigator,
            settings=self._settings,
            gates_service=self._gates_service,
        )
        pages = {
            PageKey.WORKSPACE_LIST: workspace_list,
            PageKey.WORKSPACE_OVERVIEW: workspace_overview,
            PageKey.PROJECT_DETAIL: project_detail,
            PageKey.SETTINGS: settings_page,
            PageKey.REQUIREMENT_DETAIL: requirement_detail,
            PageKey.REQUIREMENT_CREATE: requirement_create,
        }
        for key in PageKey:
            self.navigator.register(key, pages[key])

        self.workspace_list_page = workspace_list
        self.workspace_overview_page = workspace_overview
        self.project_detail_page = project_detail
        self.requirement_detail_page = requirement_detail
        self.requirement_create_page = requirement_create
        self.settings_page = settings_page

    def _restore_geometry(self) -> None:
        geometry = self._settings.value(KEY_GEOMETRY)
        if geometry is not None and not isinstance(geometry, str):
            if self.restoreGeometry(geometry):
                return
        self.resize(*DEFAULT_SIZE)

    def _restore_splitter_sizes(self) -> None:
        raw = self._settings.value(KEY_SPLITTER_SIZES)
        if not raw:
            return
        splitters = self.findChildren(QSplitter)
        if not splitters:
            return
        try:
            groups = json.loads(str(raw))
            if not isinstance(groups, list):
                return
            for splitter, sizes in zip(splitters, groups):
                if isinstance(sizes, list) and sizes:
                    splitter.setSizes([int(value) for value in sizes])
        except (ValueError, TypeError):
            return

    def _startup_navigate(self) -> None:
        # Always open the workspace chooser first; never jump straight into a
        # previously opened workspace.
        self.navigator.go(PageKey.WORKSPACE_LIST)

    # ── navigator hooks ───────────────────────────────────────────────────
    def _on_navigated(self, key: PageKey, params: dict[str, Any]) -> None:
        if key != PageKey.SETTINGS:
            self._return_location = (key, dict(params))
        # The home page keeps a chrome-minimal title bar without the app name.
        home = key == PageKey.WORKSPACE_LIST
        if key == PageKey.SETTINGS:
            title = tr("settings.title")
        else:
            title = "" if home else "HEK Desktop"
        self.setWindowTitle(title)
        self._title_bar.set_title(title)
        page = self.navigator.page(key)
        actions_getter = getattr(page, "title_bar_actions", None)
        page_actions = list(actions_getter()) if callable(actions_getter) else []
        self._title_bar.set_actions(page_actions)
        if key == PageKey.SETTINGS:
            return
        if key != PageKey.WORKSPACE_OVERVIEW:
            return
        if params.get("startup_restore"):
            return
        workspace_id = str(params.get("workspace_id") or "").strip()
        if workspace_id:
            # Persist immediately when a workspace is entered from the list page.
            self._last_workspace_id = workspace_id
            self._settings.setValue(KEY_LAST_WORKSPACE, workspace_id)
            self._settings.sync()

    def _show_status(self, message: str, timeout_ms: int) -> None:
        self.statusBar().showMessage(message, timeout_ms)

    def _open_settings(self) -> None:
        if self.navigator.current == PageKey.SETTINGS:
            return
        key, params = self._return_location
        if key == PageKey.SETTINGS:
            key, params = PageKey.WORKSPACE_LIST, {}
        self.navigator.go(PageKey.SETTINGS, return_to=key, return_params=dict(params))

    # ── external activation (second instance) ─────────────────────────────
    def handle_external_args(self, args: list[str]) -> None:
        self.external_args = list(args)
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()
        if "--workspace" in args:
            index = args.index("--workspace")
            if index + 1 < len(args) and args[index + 1]:
                self.navigator.go(PageKey.WORKSPACE_OVERVIEW, workspace_id=args[index + 1])

    # ── persistence ───────────────────────────────────────────────────────
    def _persist_window_state(self) -> None:
        self._settings.setValue(KEY_GEOMETRY, self.saveGeometry())
        splitters = self.findChildren(QSplitter)
        self._settings.setValue(
            KEY_SPLITTER_SIZES,
            json.dumps([[int(value) for value in splitter.sizes()] for splitter in splitters]),
        )
        if self._last_workspace_id:
            self._settings.setValue(KEY_LAST_WORKSPACE, self._last_workspace_id)
        self._settings.sync()

    def closeEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        self._persist_window_state()
        super().closeEvent(event)  # type: ignore[arg-type]
