"""Main window shell: page stack, menu bar, status bar, geometry and persistence.

Contains no business logic; pages communicate only through ``Navigator``.
"""

from __future__ import annotations

import json
from typing import Any

from PySide6.QtCore import QEvent, QRect, QSettings, Qt
from PySide6.QtGui import QAction, QColor, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QMainWindow,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QVBoxLayout,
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
from ..pages.project_hub_controller import ProjectHubController
from ..pages.settings_dialog_controller import SettingsDialogController
from ..pages.workspace_chat_page import WorkspaceChatPage
from ..services.agent_language import (
    DEFAULT_AGENT_LANGUAGE,
    KEY_AGENT_LANGUAGE,
    set_agent_language,
)
from ..services.conversation_store import ConversationStore
from ..services.desktop_request_service import DesktopRequestService
from ..services.gates_service import GatesService
from ..services.knowledge_service import KnowledgeService
from ..services.scope_service import WorkspaceScopeService
from ..services.workspace_binding_service import WorkspaceBindingService
from ..services.onboarding_service import OnboardingService
from ..services.workspace_service import WorkspaceService
from ..components.window_title_bar import WindowTitleBar
from ..theme import (
    DEFAULT_FONT_MODE,
    DEFAULT_FONT_SCALE_MODE,
    DEFAULT_THEME,
    ELEVATION,
    KEY_FONT,
    KEY_FONT_SCALE,
    KEY_THEME,
    app_icon,
    current_theme,
    normalize_font_mode,
    normalize_font_scale_mode,
    normalize_theme,
    register_fonts,
    set_font_mode,
    set_font_scale_mode,
    set_theme,
    theme_manager,
)
from ..ui import metrics
from ..ui.style import apply_style

KEY_LAST_WORKSPACE = "last_workspace_id"
KEY_GEOMETRY = "window/geometry"
KEY_SPLITTER_SIZES = "window/splitter_sizes"

# Material 3 elevation 3 shadow around the frameless window shell.
_SHADOW_ELEVATION = 3
_SHADOW_MARGIN = 28
_SHADOW_DARK_ALPHA = 104
# Sizes describe the usable shell; the top-level adds the shadow margin.
DEFAULT_SIZE = (1180 + 2 * _SHADOW_MARGIN, 780 + 2 * _SHADOW_MARGIN)
MINIMUM_SIZE = (960 + 2 * _SHADOW_MARGIN, 640 + 2 * _SHADOW_MARGIN)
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
        desktop_request_service: DesktopRequestService | None = None,
        workspace_binding_service: WorkspaceBindingService | None = None,
        gates_service: GatesService | None = None,
        conversation_store: ConversationStore | None = None,
        preflight_service: object | None = None,
    ) -> None:
        super().__init__()
        register_fonts()
        self._service = workspace_service or WorkspaceService()
        self._onboarding_service = onboarding_service
        self._desktop_request_service = desktop_request_service
        self._workspace_binding_service = (
            workspace_binding_service or WorkspaceBindingService()
        )
        self._gates_service = gates_service
        self._conversation_store = conversation_store
        self._preflight_service = preflight_service
        self._settings = settings or QSettings(ORGANIZATION, APPLICATION)
        stored_language = self._settings.value(KEY_LANGUAGE, DEFAULT_LANGUAGE)
        set_language(normalize_language(str(stored_language or DEFAULT_LANGUAGE)))
        stored_theme = self._settings.value(KEY_THEME, DEFAULT_THEME)
        set_theme(normalize_theme(str(stored_theme or DEFAULT_THEME)))
        stored_font = self._settings.value(KEY_FONT, DEFAULT_FONT_MODE)
        set_font_mode(normalize_font_mode(str(stored_font or DEFAULT_FONT_MODE)))
        stored_font_scale = self._settings.value(KEY_FONT_SCALE, DEFAULT_FONT_SCALE_MODE)
        set_font_scale_mode(
            normalize_font_scale_mode(str(stored_font_scale or DEFAULT_FONT_SCALE_MODE))
        )
        stored_agent_language = self._settings.value(
            KEY_AGENT_LANGUAGE, DEFAULT_AGENT_LANGUAGE
        )
        set_agent_language(str(stored_agent_language or DEFAULT_AGENT_LANGUAGE))
        self._last_workspace_id = str(self._settings.value(KEY_LAST_WORKSPACE, "") or "").strip()

        self.setWindowTitle("HEK Desktop")
        self.setWindowIcon(app_icon())
        self._apply_minimum_size()
        metrics.bind(self, self._apply_minimum_size)
        # Custom title bar (Windows-style caption with page actions) inside an
        # inset shell; the transparent margin hosts a soft drop shadow so the
        # window reads as a distinct layer alongside other open windows.
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        self._shadow_backdrop = QFrame(self)
        self._shadow_backdrop.setObjectName("windowShadowBackdrop")
        self._shadow_backdrop.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        self._shadow_effect = QGraphicsDropShadowEffect(self._shadow_backdrop)
        self._shadow_backdrop.setGraphicsEffect(self._shadow_effect)

        self._shell = QFrame(self)
        self._shell.setObjectName("windowShell")
        shell_layout = QVBoxLayout(self._shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(0)
        # The shell is positioned explicitly (not setCentralWidget) so
        # QMainWindowLayout never overrides the shadow margin.

        self._title_bar = WindowTitleBar(self._shell)
        shell_layout.addWidget(self._title_bar)
        self.stack = QStackedWidget(self._shell)
        self.stack.setObjectName("pageStack")
        shell_layout.addWidget(self.stack, 1)
        self._status_bar = QStatusBar(self._shell)
        self._status_bar.setObjectName("windowStatusBar")
        self._status_bar.setSizeGripEnabled(False)
        shell_layout.addWidget(self._status_bar)
        self._status_bar.hide()

        self._build_resize_handles()
        apply_style(self)
        self._sync_shadow_chrome()
        metrics.bind(self, self._sync_shadow_chrome)
        theme_manager.theme_changed.connect(self._sync_shadow_effect)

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
        # Quit shortcut only; the File menu and title-bar logo were removed.
        self._quit_action = QAction(self)
        self._quit_action.setShortcut(QKeySequence.StandardKey.Quit)
        self._quit_action.triggered.connect(self.close)
        self.addAction(self._quit_action)
        self._title_bar.attach_window(self)

    def retranslate(self, *_args: object) -> None:
        self._title_bar.retranslate()

    # ── frameless window chrome ───────────────────────────────────────────
    @staticmethod
    def _available_screen_geometry() -> QRect:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return QRect()
        return screen.availableGeometry()

    def _shadow_margin(self) -> int:
        """Transparent border reserved for the drop shadow (zero when maximized)."""
        if self.isMaximized() or self.isFullScreen():
            return 0
        return metrics.px(_SHADOW_MARGIN)

    def _sync_shadow_effect(self, *_args: object) -> None:
        blur, y_offset, alpha = ELEVATION[_SHADOW_ELEVATION]
        if current_theme() == "dark":
            alpha = _SHADOW_DARK_ALPHA
        self._shadow_effect.setBlurRadius(float(metrics.px(blur)))
        self._shadow_effect.setOffset(0.0, float(metrics.px(y_offset)))
        self._shadow_effect.setColor(QColor(0, 0, 0, alpha))

    def _sync_shadow_chrome(self) -> None:
        """Re-apply shadow parameters and shell/resize geometry after a scale change."""
        self._sync_shadow_effect()
        self._sync_shell_geometry()
        self._sync_resize_handles()

    def _sync_shell_geometry(self) -> None:
        margin = self._shadow_margin()
        inner = QRect(
            margin, margin, max(0, self.width() - 2 * margin), max(0, self.height() - 2 * margin)
        )
        self._shadow_backdrop.setVisible(margin > 0)
        self._shadow_backdrop.setGeometry(inner)
        self._shadow_backdrop.lower()
        self._shell.setGeometry(inner)

    def _apply_minimum_size(self) -> None:
        """Scale the minimum window size without exceeding the active screen."""
        width = metrics.px(MINIMUM_SIZE[0])
        height = metrics.px(MINIMUM_SIZE[1])
        available = self._available_screen_geometry()
        if available.isValid():
            width = min(width, max(320, available.width() - metrics.px(24)))
            height = min(height, max(240, available.height() - metrics.px(24)))
        self.setMinimumSize(width, height)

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
        border, corner = metrics.px(_RESIZE_BORDER), metrics.px(_RESIZE_CORNER)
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
        self._sync_shell_geometry()
        self._sync_resize_handles()

    def showEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)  # type: ignore[arg-type]
        self._sync_shell_geometry()
        self._sync_resize_handles()

    def changeEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        super().changeEvent(event)  # type: ignore[arg-type]
        if getattr(event, "type", lambda: None)() == QEvent.Type.WindowStateChange:
            self._sync_shadow_chrome()

    def _build_pages(self) -> None:
        scope_service = WorkspaceScopeService(
            self._service, self._workspace_binding_service
        )
        workspace_chat = WorkspaceChatPage(self.navigator, settings=self._settings)
        self.workspace_chat_page = workspace_chat
        self.navigator.register(PageKey.WORKSPACE_CHAT, workspace_chat)

        self.project_hub_controller = ProjectHubController(
            self,
            workspace_service=self._service,
            workspace_binding_service=self._workspace_binding_service,
            scope_service=scope_service,
            onboarding_service=self._onboarding_service,
            desktop_request_service=self._desktop_request_service,
            conversation_store=self._conversation_store,
            preflight_service=self._preflight_service,
            workspace_page=workspace_chat,
        )
        self.project_hub_controller.status_message.connect(self._show_status)
        self.project_hub_controller.settings_requested.connect(self._open_settings)
        self.project_hub_controller.workspace_changed.connect(self._remember_workspace)
        self.project_hub_controller.skills_changed.connect(self._on_skills_changed)
        self.settings_dialog_controller = SettingsDialogController(
            self,
            self._settings,
            self._gates_service or GatesService(),
            knowledge_service=KnowledgeService(),
            workspace_project_provider=self._knowledge_project_targets,
            active_project_provider=self._knowledge_active_project,
        )
        self.settings_dialog_controller.skills_changed.connect(
            self._on_skills_changed
        )
        self.settings_dialog_controller.create_skill_requested.connect(
            self._on_create_skill_requested
        )

    def _on_skills_changed(self) -> None:
        try:
            chat_controller = self.project_hub_controller.chat_controller
        except Exception:  # noqa: BLE001 - controller may not be ready yet
            chat_controller = None
        if chat_controller is not None:
            refresh = getattr(chat_controller, "refresh_auxiliary_actions", None)
            if callable(refresh):
                try:
                    refresh()
                except Exception:  # noqa: BLE001 - refresh is best-effort
                    pass
        skills_controller = (
            self.settings_dialog_controller.skills_controller
            if getattr(self, "settings_dialog_controller", None) is not None
            else None
        )
        if skills_controller is not None:
            try:
                skills_controller.load()
            except Exception:  # noqa: BLE001 - refresh is best-effort
                pass

    def _on_create_skill_requested(self, scope: str, project_root: str) -> None:
        try:
            self.settings_dialog_controller.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            chat_controller = self.project_hub_controller.chat_controller
        except Exception:  # noqa: BLE001
            return
        if chat_controller is None:
            return
        starter = getattr(chat_controller, "start_skill_creator", None)
        if callable(starter):
            try:
                starter(scope, project_root)
            except Exception:  # noqa: BLE001 - entry is best-effort
                pass

    def _knowledge_project_targets(self) -> list[dict[str, Any]]:
        try:
            return self.project_hub_controller.knowledge_target_options()
        except Exception:  # noqa: BLE001 - best-effort picker
            return []

    def _knowledge_active_project(self) -> str:
        try:
            return str(self.workspace_chat_page.current_project_path() or "")
        except Exception:  # noqa: BLE001
            return ""

    def _restore_geometry(self) -> None:
        geometry = self._settings.value(KEY_GEOMETRY)
        if geometry is not None and not isinstance(geometry, str):
            if self.restoreGeometry(geometry):
                return
        width = metrics.px(DEFAULT_SIZE[0])
        height = metrics.px(DEFAULT_SIZE[1])
        available = self._available_screen_geometry()
        if available.isValid():
            # Fit the first-run window inside the available work area at every
            # resolution (e.g. 1366x768 laptops with a taskbar).
            width = min(width, available.width() - metrics.px(48))
            height = min(height, available.height() - metrics.px(48))
            self.resize(width, height)
            frame = self.frameGeometry()
            frame.moveCenter(available.center())
            self.move(frame.topLeft())
            return
        self.resize(width, height)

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
        # The workbench is the only page: open it immediately and bind the last
        # active workspace (or the first known project) without a home screen.
        self.navigator.go(PageKey.WORKSPACE_CHAT)
        self.project_hub_controller.startup(self._last_workspace_id)

    # ── navigator hooks ───────────────────────────────────────────────────
    def _on_navigated(self, key: PageKey, params: dict[str, Any]) -> None:
        del params
        self.setWindowTitle("")
        self._title_bar.set_title("")
        page = self.navigator.page(key)
        actions_getter = getattr(page, "title_bar_actions", None)
        page_actions = list(actions_getter()) if callable(actions_getter) else []
        self._title_bar.set_actions(page_actions)

    def _show_status(self, message: str, timeout_ms: int) -> None:
        self._status_bar.show()
        self._status_bar.showMessage(message, timeout_ms)

    def _remember_workspace(self, workspace_id: str) -> None:
        key = str(workspace_id or "").strip()
        if not key:
            return
        self._last_workspace_id = key
        self._settings.setValue(KEY_LAST_WORKSPACE, key)
        self._settings.sync()

    def open_workspace(self, workspace_id: str) -> None:
        key = str(workspace_id or "").strip()
        if not key:
            return
        self._remember_workspace(key)
        self.project_hub_controller.open(key)

    # Backward-compatible alias used by external activation/tests.
    _open_project_hub = open_workspace

    def _open_settings(self) -> None:
        self.settings_dialog_controller.open()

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
                self._open_project_hub(args[index + 1])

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
        self.project_hub_controller.close()
        self.settings_dialog_controller.close()
        self._persist_window_state()
        super().closeEvent(event)  # type: ignore[arg-type]
