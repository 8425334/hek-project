"""Bottom-left runtime environment status tags (Python / Node.js / OpenSpec)."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, QSize, Signal, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from ..async_task import AsyncTaskSignals, submit
from ..i18n import language_manager, tr
from ..services.environment_service import (
    CORE_TOOLS,
    CORE_VERSION_KEY,
    REQUIRED_RUNTIME_KEYS,
    InstallResult,
    ToolInfo,
    install_tool,
    probe_tools,
)
from ..theme import M3, icon_font, make_font, theme_manager
from ..ui.style import make_icon_button, make_label, material_icon
from .tag import LoadingTag, clear_layout, make_tag_label

CORE_NAMES: dict[str, str] = {key: name for key, name, _command in CORE_TOOLS}

# Status-bar icons are one step smaller than the title-bar action glyphs (22px).
_REFRESH_ICON_SIZE = 18
_TAG_ICON_SIZE = 12

class RuntimeEnvironmentTags(QWidget):
    """Bottom-left runtime status tags with click-to-install for missing tools."""

    state_changed = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        tool_probe: Callable[[], list[ToolInfo]] | None = None,
        tool_installer: Callable[[str], InstallResult] | None = None,
    ) -> None:
        super().__init__(parent)
        self._probe = tool_probe or probe_tools
        self._installer = tool_installer or install_tool
        self._refresh_seq = 0
        self._install_seq = 0
        self._detecting = False
        self._installing_key: str | None = None
        self._installing_name = ""
        self._error_payload: tuple[str, dict[str, object]] | None = None
        self._tools: list[ToolInfo] = []
        self._tag_labels: list[QLabel] = []
        self._install_buttons: dict[str, QPushButton] = {}
        self._hovered_install_buttons: set[QPushButton] = set()

        self._signals = AsyncTaskSignals(self)
        self._signals.finished.connect(self._on_finished)
        self._signals.failed.connect(self._on_failed)
        self._install_signals = AsyncTaskSignals(self)
        self._install_signals.finished.connect(self._on_install_finished)
        self._install_signals.failed.connect(self._on_install_failed)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        self._tags_host = QWidget(self)
        self._tags_host.setStyleSheet("background: transparent;")
        self._tags_layout = QHBoxLayout(self._tags_host)
        self._tags_layout.setContentsMargins(0, 0, 0, 0)
        self._tags_layout.setSpacing(6)
        self.refresh_button = make_icon_button(
            "refresh",
            tr("environment.refresh"),
            self.refresh,
            parent=self,
            object_name="environmentRefreshButton",
        )
        self.refresh_button.setFont(icon_font(_REFRESH_ICON_SIZE))
        self.refresh_button.setFixedSize(28, 28)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(self._tags_host)
        row.addWidget(self.refresh_button)
        layout.addLayout(row)

        self.error_label = make_label("", "body_small", color=M3["error"], parent=self)
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)
        layout.addWidget(self.error_label)

        language_manager.language_changed.connect(self.retranslate)
        theme_manager.theme_changed.connect(self._on_theme_changed)
        self.refresh()

    # ── public state ──────────────────────────────────────────────────────
    @property
    def detecting(self) -> bool:
        return self._detecting

    @property
    def installing(self) -> bool:
        return self._installing_key is not None

    @property
    def tools(self) -> list[ToolInfo]:
        return list(self._tools)

    @property
    def tags(self) -> list[str]:
        texts: list[str] = []
        for index in range(self._tags_layout.count()):
            widget = self._tags_layout.itemAt(index).widget()
            if widget is not None and hasattr(widget, "text"):
                texts.append(widget.text())
        return texts

    @property
    def tag_widgets(self) -> list[QWidget]:
        widgets: list[QWidget] = []
        for index in range(self._tags_layout.count()):
            widget = self._tags_layout.itemAt(index).widget()
            if widget is not None:
                widgets.append(widget)
        return widgets

    @property
    def install_buttons(self) -> dict[str, QPushButton]:
        return dict(self._install_buttons)

    @property
    def missing_required(self) -> list[ToolInfo]:
        if self._detecting:
            return []
        return [tool for tool in self._tools if not tool.version]

    @property
    def runtime_ready(self) -> bool:
        return not self._detecting and not self.missing_required

    # ── actions ───────────────────────────────────────────────────────────
    def refresh(self) -> None:
        self._refresh_seq += 1
        seq = self._refresh_seq
        self._detecting = True
        self._clear_error()
        self.refresh_button.setEnabled(False)
        self._tags_host.setVisible(True)
        self._render_loading_tags()
        self.state_changed.emit()
        submit(seq, self._probe, self._signals)

    def cancel(self) -> None:
        self._refresh_seq += 1
        self._install_seq += 1
        self._detecting = False
        self._installing_key = None

    def _start_install(self, tool_key: str) -> None:
        if self._detecting or self._installing_key is not None:
            return
        if tool_key == CORE_VERSION_KEY:
            return  # bundled with the app; online update is handled separately
        tool = next((item for item in self._tools if item.key == tool_key), None)
        if tool is None or tool.version:
            return
        self._installing_key = tool_key
        self._installing_name = tool.name
        self._install_seq += 1
        seq = self._install_seq
        self._clear_error()
        self.refresh_button.setEnabled(False)
        self._render_tags()
        self.state_changed.emit()
        submit(seq, lambda: self._installer(tool_key), self._install_signals)

    # ── results ───────────────────────────────────────────────────────────
    def _on_finished(self, seq: int, payload: object) -> None:
        if seq != self._refresh_seq:
            return
        self._detecting = False
        self.refresh_button.setEnabled(True)
        by_key = {tool.key: tool for tool in (payload if isinstance(payload, list) else [])}
        runtime: list[ToolInfo] = []
        for key in REQUIRED_RUNTIME_KEYS:
            name = CORE_NAMES.get(key, key)
            runtime.append(by_key.get(key) or ToolInfo(key, name, None))
        self._tools = runtime
        self._render_tags()
        self._tags_host.setVisible(True)
        self.state_changed.emit()

    def _on_failed(self, seq: int, _error: object) -> None:
        if seq != self._refresh_seq:
            return
        self._detecting = False
        self._tools = []
        self.refresh_button.setEnabled(True)
        clear_layout(self._tags_layout)
        self._install_buttons = {}
        self._hovered_install_buttons.clear()
        self._tags_host.setVisible(False)
        self._show_error("environment.detect_failed")
        self.state_changed.emit()

    def _on_install_finished(self, seq: int, result: object) -> None:
        if seq != self._install_seq:
            return
        key = self._installing_key or ""
        name = self._installing_name or CORE_NAMES.get(key, key)
        self._installing_key = None
        if isinstance(result, InstallResult) and result.ok:
            self.refresh()
            return
        message = result.message if isinstance(result, InstallResult) else ""
        self._install_failed(name, message)

    def _on_install_failed(self, seq: int, error: object) -> None:
        if seq != self._install_seq:
            return
        key = self._installing_key or ""
        name = self._installing_name or CORE_NAMES.get(key, key)
        self._installing_key = None
        self._install_failed(name, str(error))

    def _install_failed(self, tool_name: str, message: str) -> None:
        self.refresh_button.setEnabled(True)
        self._render_tags()
        self._show_error(
            "environment.install_failed",
            tool=tool_name,
            error=message or tr("common.unknown_error"),
        )
        self.state_changed.emit()

    def _render_loading_tags(self) -> None:
        clear_layout(self._tags_layout)
        self._tag_labels = []
        self._install_buttons = {}
        self._hovered_install_buttons.clear()
        for key in REQUIRED_RUNTIME_KEYS:
            tag = LoadingTag(CORE_NAMES.get(key, key), self._tags_host)
            self._tags_layout.addWidget(tag)

    def _install_icon(self, button: QPushButton) -> QIcon:
        """Material glyph matching the button's current state (same family/style as refresh)."""
        if not button.isEnabled():
            color = M3["on_surface_variant"]
        elif button in self._hovered_install_buttons:
            color = M3["on_error"]
        else:
            color = M3["on_error_container"]
        return material_icon("download", color, _TAG_ICON_SIZE)

    def _sync_install_icon(self, button: QPushButton) -> None:
        try:
            button.setIcon(self._install_icon(button))
        except RuntimeError:
            self._hovered_install_buttons.discard(button)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802 - Qt API
        if isinstance(watched, QPushButton) and watched in self._install_buttons.values():
            etype = event.type()
            if etype == QEvent.Type.Enter:
                self._hovered_install_buttons.add(watched)
                self._sync_install_icon(watched)
            elif etype == QEvent.Type.Leave:
                self._hovered_install_buttons.discard(watched)
                self._sync_install_icon(watched)
            elif etype == QEvent.Type.EnabledChange:
                if not watched.isEnabled():
                    self._hovered_install_buttons.discard(watched)
                self._sync_install_icon(watched)
        return super().eventFilter(watched, event)

    def _on_theme_changed(self, *_args: object) -> None:
        for button in self._install_buttons.values():
            self._sync_install_icon(button)

    def _render_tags(self) -> None:
        clear_layout(self._tags_layout)
        self._tag_labels = []
        self._install_buttons = {}
        self._hovered_install_buttons.clear()
        order = {tool.key: index for index, tool in enumerate(self._tools)}
        widgets: list[tuple[int, QWidget]] = []
        for tool in self._tools:
            if tool.version:
                tag = make_tag_label(
                    f"{tool.name} {tool.version}", self._tags_host, tooltip=tool.path or ""
                )
                self._tag_labels.append(tag)
                widgets.append((order[tool.key], tag))
                continue
            if tool.key == CORE_VERSION_KEY:
                tag = make_tag_label(
                    f"{tool.name} {tr('environment.not_installed')}", self._tags_host
                )
                self._tag_labels.append(tag)
                widgets.append((order[tool.key], tag))
                continue
            installing = self._installing_key == tool.key
            text = (
                f"{tool.name} {tr('environment.installing')}"
                if installing
                else f"{tool.name} {tr('environment.not_installed')}"
            )
            button = QPushButton(text, self._tags_host)
            button.setFont(make_font("label_medium"))
            button.setObjectName("tagInstallButton")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setIconSize(QSize(_TAG_ICON_SIZE, _TAG_ICON_SIZE))
            button.setToolTip(tr("environment.install", tool=tool.name))
            button.setAccessibleName(tr("environment.install", tool=tool.name))
            button.clicked.connect(lambda _checked=False, key=tool.key: self._start_install(key))
            button.setEnabled(not installing and self._installing_key is None)
            button.setIcon(self._install_icon(button))
            button.installEventFilter(self)
            self._install_buttons[tool.key] = button
            widgets.append((order[tool.key], button))
        for _index, widget in sorted(widgets, key=lambda item: item[0]):
            self._tags_layout.addWidget(widget)

    # ── errors & i18n ─────────────────────────────────────────────────────
    def _show_error(self, key: str, **kwargs: object) -> None:
        self._error_payload = (key, kwargs)
        self.error_label.setText(tr(key, **kwargs))
        self.error_label.setVisible(True)

    def _clear_error(self) -> None:
        self._error_payload = None
        self.error_label.setVisible(False)

    def retranslate(self, *_args: object) -> None:
        self.refresh_button.setToolTip(tr("environment.refresh"))
        self.refresh_button.setAccessibleName(tr("environment.refresh"))
        if self._error_payload is not None:
            key, kwargs = self._error_payload
            self.error_label.setText(tr(key, **kwargs))
        if self._tools and not self._detecting:
            self._render_tags()


