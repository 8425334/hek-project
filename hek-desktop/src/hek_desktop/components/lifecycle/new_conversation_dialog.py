"""Agent configuration dialog shown before creating a workbench conversation.

Clicking "New conversation" opens this modal dialog so the user can choose a
working project (or keep the default workspace), Agent, permission mode and an
optional first message before any conversation record is created. The component
only emits intent signals; the workbench controller owns project registration,
Agent transactions and session lifecycle.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QGuiApplication, QIcon
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QFrame,
    QHBoxLayout,
    QPlainTextEdit,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ...i18n import language_manager, tr
from ...theme import M3, make_font
from ...ui import metrics
from ...ui.style import (
    apply_style,
    make_button,
    make_icon_button,
    make_label,
    material_icon,
    repolish,
    set_label_color,
)
from ...ui.widgets import MaterialComboBox

_BROWSE_VALUE = "__browse__"
_DEFAULT_WORKSPACE_VALUE = "__default_workspace__"
_PERMISSION_MODES = (
    ("approve-all", "workflow.agent.permission_mode_approve_all", "workspace.chat.new_permission_approve_all_desc"),
    ("approve-reads", "workflow.agent.permission_mode_approve_reads", "workspace.chat.new_permission_approve_reads_desc"),
    ("deny-all", "workflow.agent.permission_mode_deny_all", "workspace.chat.new_permission_deny_all_desc"),
)


class _OptionRow(QFrame):
    """Clickable radio row used by the agent and permission option lists."""

    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("newConversationOptionRow")
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mouseReleaseEvent(self, event: Any) -> None:  # noqa: N802 - Qt API
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self.isEnabled()
            and self.rect().contains(event.position().toPoint())
        ):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class NewConversationDialog(QDialog):
    """Modal dialog collecting the configuration for a new Agent conversation."""

    create_requested = Signal(dict)
    browse_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("newConversationDialog")
        self.setModal(True)
        screen = QGuiApplication.primaryScreen()
        available = screen.availableGeometry() if screen is not None else None
        max_w = metrics.px(640)
        max_h = metrics.px(720)
        if available is not None and available.isValid():
            max_w = min(max_w, max(metrics.px(320), available.width() - metrics.px(48)))
            max_h = min(max_h, max(metrics.px(320), available.height() - metrics.px(48)))
        self.setMinimumWidth(min(metrics.px(520), max_w))
        self.setMinimumHeight(min(metrics.px(520), max_h))
        self.setMaximumWidth(max_w)
        self.setMaximumHeight(max_h)
        self.resize(min(metrics.px(560), max_w), min(metrics.px(700), max_h))
        apply_style(self)

        self._projects: list[dict[str, str]] = []
        self._agents: list[dict[str, Any]] = []
        self._agent_tag_keys: dict[str, str] = {}
        self._agent_widgets: dict[str, dict[str, Any]] = {}
        self._permission_widgets: dict[str, dict[str, Any]] = {}
        self._project_path = ""
        self._project_ready = True
        self._default_workspace_path = ""
        self._default_workspace_name = ""
        self._use_default_workspace = True
        self._hek_version = ""
        self._agent_id = ""
        self._permission_mode = "approve-all"
        self._busy = False
        self._error = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ── header ──────────────────────────────────────────────────────
        header = QFrame(self)
        header.setObjectName("newConversationHeader")
        metrics.fixed_height(header, 48)
        header_layout = QHBoxLayout(header)
        metrics.margins(header_layout, 20, 0, 16, 0)
        metrics.spacing(header_layout, 8)
        self.title_label = make_label(
            "", "title_medium", parent=header, object_name="newConversationTitle"
        )
        header_layout.addWidget(self.title_label, 1)
        self.close_button = make_icon_button(
            "close",
            tr("common.cancel"),
            self.reject,
            parent=header,
            object_name="newConversationCloseButton",
            icon_size=18,
        )
        metrics.fixed_size(self.close_button, 26, 26)
        header_layout.addWidget(self.close_button, 0)
        root.addWidget(header)

        # ── scrollable form body ────────────────────────────────────────
        scroll = QScrollArea(self)
        scroll.setObjectName("newConversationScroll")
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(0)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QFrame(scroll)
        content.setObjectName("newConversationContent")
        content.setMinimumWidth(0)
        content.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        body = QVBoxLayout(content)
        metrics.margins(body, 20, 16, 20, 14)
        metrics.spacing(body, 12)
        scroll.setWidget(content)
        root.addWidget(scroll, 1)

        # Working project (defaults to the active/default workspace)
        self.project_label = self._make_field_label(content)
        body.addWidget(self.project_label)
        project_row = QHBoxLayout()
        project_row.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(project_row, 8)
        self.project_combo = MaterialComboBox(content, size="medium")
        self.project_combo.setObjectName("newConversationProjectCombo")
        self.project_combo.currentIndexChanged.connect(self._on_project_index_changed)
        project_row.addWidget(self.project_combo, 1)
        self.browse_button = make_button(
            "",
            "outlined",
            self.browse_requested.emit,
            parent=content,
            object_name="newConversationBrowseButton",
        )
        self.browse_button.setFont(make_font("label_medium"))
        metrics.fixed_height(self.browse_button, 36)
        self.browse_button.setIcon(
            material_icon("folder_open", M3["workspace_muted"], 16)
        )
        icon_side = metrics.px(16)
        self.browse_button.setIconSize(QSize(icon_side, icon_side))
        project_row.addWidget(self.browse_button, 0)
        body.addLayout(project_row)

        hint_row = QHBoxLayout()
        hint_row.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(hint_row, 6)
        self.project_dot = QFrame(content)
        self.project_dot.setObjectName("newConversationStatusDot")
        metrics.fixed_size(self.project_dot, 6, 6)
        self.project_dot.setProperty("statusTone", "ready")
        hint_row.addWidget(self.project_dot, 0)
        self.project_hint = make_label(
            "", "body_small", parent=content, object_name="newConversationProjectHint", wrap=True
        )
        metrics.spacing(hint_row, 7)
        self._make_shrinkable(self.project_hint)
        hint_row.addWidget(self.project_hint, 1)
        body.addLayout(hint_row)
        body.addWidget(self._make_divider(content))

        # Agent
        self.agent_label = self._make_field_label(content)
        body.addWidget(self.agent_label)
        self.agent_list = QFrame(content)
        self.agent_list.setObjectName("newConversationOptionList")
        self.agent_list_layout = QVBoxLayout(self.agent_list)
        self.agent_list_layout.setContentsMargins(0, 0, 0, 0)
        self.agent_list_layout.setSpacing(0)
        self._agent_group = QButtonGroup(self)
        self._agent_group.setExclusive(True)
        body.addWidget(self.agent_list)
        self.agent_hint = make_label(
            "", "body_small", color=M3["workspace_muted"], parent=content,
            object_name="newConversationHint", wrap=True,
        )
        self._make_shrinkable(self.agent_hint)
        body.addWidget(self.agent_hint)
        body.addWidget(self._make_divider(content))

        # Permission mode
        self.permission_label = self._make_field_label(content)
        body.addWidget(self.permission_label)
        self.permission_list = QFrame(content)
        self.permission_list.setObjectName("newConversationOptionList")
        self.permission_list_layout = QVBoxLayout(self.permission_list)
        self.permission_list_layout.setContentsMargins(0, 0, 0, 0)
        self.permission_list_layout.setSpacing(0)
        self._permission_group = QButtonGroup(self)
        self._permission_group.setExclusive(True)
        self._build_permission_rows()
        body.addWidget(self.permission_list)
        body.addWidget(self._make_divider(content))

        # Optional first message
        self.prompt_label = self._make_field_label(content)
        body.addWidget(self.prompt_label)
        self.prompt_edit = QPlainTextEdit(content)
        self.prompt_edit.setObjectName("newConversationPromptEdit")
        metrics.fixed_height(self.prompt_edit, 64)
        self.prompt_edit.textChanged.connect(self._sync_state)
        body.addWidget(self.prompt_edit)
        body.addStretch(1)

        # ── footer ──────────────────────────────────────────────────────
        footer = QFrame(self)
        footer.setObjectName("newConversationFooter")
        footer_layout = QHBoxLayout(footer)
        metrics.margins(footer_layout, 20, 11, 20, 11)
        metrics.spacing(footer_layout, 8)
        self.footer_hint = make_label(
            "", "body_small", parent=footer, object_name="newConversationFooterHint", wrap=True
        )
        self._make_shrinkable(self.footer_hint)
        footer_layout.addWidget(self.footer_hint, 1)
        self.cancel_button = make_button(
            "", "ghost", self.reject, parent=footer, object_name="newConversationCancelButton"
        )
        self.cancel_button.setFont(make_font("label_medium"))
        metrics.fixed_height(self.cancel_button, 32)
        footer_layout.addWidget(self.cancel_button, 0)
        self.create_button = make_button(
            "", "primary", self._try_create, parent=footer, object_name="newConversationCreateButton"
        )
        self.create_button.setFont(make_font("label_medium"))
        metrics.fixed_height(self.create_button, 32)
        metrics.min_width(self.create_button, 104)
        footer_layout.addWidget(self.create_button, 0)
        root.addWidget(footer)

        self.set_permission_mode(self._permission_mode)
        self.retranslate()
        language_manager.language_changed.connect(self.retranslate)

    # ── public state ──────────────────────────────────────────────────────
    @staticmethod
    def _make_field_label(parent: QWidget) -> Any:
        return make_label(
            "", "label_medium", parent=parent, object_name="newConversationFieldLabel"
        )

    @staticmethod
    def _make_shrinkable(label: Any) -> None:
        """Allow wrapped labels to shrink below their text size hint."""
        label.setMinimumWidth(0)
        label.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )

    @staticmethod
    def _make_divider(parent: QWidget) -> QFrame:
        divider = QFrame(parent)
        divider.setObjectName("newConversationDivider")
        divider.setFixedHeight(1)
        return divider

    def _effective_project_path(self) -> str:
        """Return the path that will be bound when creating the conversation."""
        if self._use_default_workspace:
            return str(self._default_workspace_path or "")
        return str(self._project_path or "")

    def config(self) -> dict[str, str]:
        """Return the selected conversation configuration."""
        return {
            "project_path": self._effective_project_path(),
            "use_default_workspace": "true" if self._use_default_workspace else "false",
            "agent_id": str(self._agent_id or ""),
            "permission_mode": str(self._permission_mode or "approve-all"),
            "initial_message": str(self.prompt_edit.toPlainText() or "").strip(),
        }

    def set_default_workspace(self, path: str, name: str = "") -> None:
        """Set the resolved default workspace used by the default option."""
        self._default_workspace_path = str(path or "")
        self._default_workspace_name = str(name or "")
        self._sync_state()

    def select_default_workspace(self) -> None:
        """Select the default workspace option without forcing a project choice."""
        self._use_default_workspace = True
        self._project_path = ""
        self._error = ""
        self.project_combo.setCurrentIndex(0)
        self._sync_state()

    def set_projects(self, projects: list[dict[str, str]]) -> None:
        """Populate known working projects, preserving the current selection."""
        self._projects = [
            dict(item)
            for item in projects
            if isinstance(item, dict) and str(item.get("path") or "")
        ]
        folder_icon = material_icon("folder_open", M3["workspace_muted"], 16)
        default_icon = material_icon("workspaces", M3["workspace_muted"], 16)
        self.project_combo.blockSignals(True)
        try:
            self.project_combo.clear()
            self.project_combo.addItem(
                QIcon(default_icon),
                tr("workspace.chat.new_default_workspace"),
                _DEFAULT_WORKSPACE_VALUE,
            )
            seen: set[str] = set()
            for item in self._projects:
                path = str(item.get("path") or "")
                key = os.path.normcase(os.path.normpath(path))
                if key in seen:
                    continue
                seen.add(key)
                name = str(item.get("name") or Path(path).name or path)
                self.project_combo.addItem(QIcon(folder_icon), name, path)
            self.project_combo.addItem(tr("workspace.chat.new_browse"), _BROWSE_VALUE)
            if self._use_default_workspace:
                self.project_combo.setCurrentIndex(0)
            else:
                self._select_project_combo(self._project_path)
        finally:
            self.project_combo.blockSignals(False)
        self._sync_state()

    def set_hek_version(self, version: str) -> None:
        """Show the installed HEK version in the ready project hint."""
        self._hek_version = str(version or "")
        self._sync_state()

    def set_project_path(self, path: str) -> None:
        """Select a project, including a directory picked by the user."""
        raw = str(path or "")
        if not raw or raw == _DEFAULT_WORKSPACE_VALUE:
            self.select_default_workspace()
            return
        self._select_project_combo(raw)
        self._sync_state()

    def set_agents(self, agents: list[dict[str, Any]]) -> None:
        """Render the agent options with their driver tags and availability."""
        for widgets in self._agent_widgets.values():
            self._agent_group.removeButton(widgets["radio"])
        while self.agent_list_layout.count():
            item = self.agent_list_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        self._agent_widgets = {}
        self._agent_tag_keys = {}
        self._agents = [
            dict(item) for item in agents if isinstance(item, dict) and item.get("id")
        ]
        for item in self._agents:
            agent_id = str(item.get("id") or "")
            row = _OptionRow(self.agent_list)
            metrics.min_height(row, 36)
            row_layout = QHBoxLayout(row)
            metrics.margins(row_layout, 10, 7, 10, 7)
            metrics.spacing(row_layout, 9)
            radio = QRadioButton("", row)
            radio.setObjectName("newConversationRadio")
            radio.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            radio.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            radio.toggled.connect(
                lambda checked, aid=agent_id: self._select_agent(aid) if checked else None
            )
            self._agent_group.addButton(radio)
            name = make_label(
                str(item.get("label") or agent_id),
                "body_medium",
                parent=row,
                object_name="newConversationOptionName",
            )
            tag_key = str(item.get("tag_key") or "")
            tag = make_label(
                "", "label_small", parent=row, object_name="newConversationOptionTag"
            )
            name.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            tag.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            name.setSizePolicy(
                QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
            )
            row_layout.addWidget(radio, 0)
            row_layout.addWidget(name, 1)
            row_layout.addWidget(tag, 0)
            row.clicked.connect(lambda aid=agent_id: self.select_agent(aid))
            # Every managed agent stays selectable; config-only agents still
            # carry their tag so the runtime limitation stays visible.
            row.setEnabled(True)
            if not bool(item.get("enabled", True)):
                row.setToolTip(tr("workspace.chat.new_agent_disabled_tip"))
            self.agent_list_layout.addWidget(row)
            self._agent_widgets[agent_id] = {
                "row": row, "radio": radio, "name": name, "tag": tag,
            }
            self._agent_tag_keys[agent_id] = tag_key
        self._mark_row_positions(self.agent_list_layout, self._agent_widgets)
        self.select_agent(self._agent_id)
        self.retranslate()

    @staticmethod
    def _mark_row_positions(layout: QVBoxLayout, widgets: dict[str, dict[str, Any]]) -> None:
        """Tag first/last rows so QSS can round corners and drop the last divider."""
        rows = [widgets[key]["row"] for key in widgets if layout.indexOf(widgets[key]["row"]) >= 0]
        rows.sort(key=layout.indexOf)
        count = len(rows)
        for index, row in enumerate(rows):
            if count == 1:
                position = "single"
            elif index == 0:
                position = "first"
            elif index == count - 1:
                position = "last"
            else:
                position = "middle"
            row.setProperty("rowPosition", position)
            repolish(row)

    def _repolish_row(self, widgets: dict[str, Any]) -> None:
        widgets["row"].setProperty(
            "selected", "true" if widgets["radio"].isChecked() else "false"
        )
        repolish(widgets["row"])
        for key in ("name", "desc", "tag"):
            child = widgets.get(key)
            if child is not None:
                repolish(child)

    def select_agent(self, agent_id: str) -> None:
        """Select an enabled agent row by id."""
        widgets = self._agent_widgets.get(str(agent_id or ""))
        if widgets is None or not widgets["row"].isEnabled():
            first = next(
                (aid for aid, row in self._agent_widgets.items() if row["row"].isEnabled()),
                "",
            )
            agent_id = first
            widgets = self._agent_widgets.get(agent_id)
        self._agent_id = str(agent_id or "")
        for aid, row in self._agent_widgets.items():
            selected = aid == self._agent_id
            row["radio"].blockSignals(True)
            row["radio"].setChecked(selected)
            row["radio"].blockSignals(False)
            row["row"].setProperty("selected", "true" if selected else "false")
            self._repolish_row(row)
        self._sync_state()

    def set_permission_mode(self, mode: str) -> None:
        """Select one of the supported permission modes."""
        value = str(mode or "").strip().lower().replace("_", "-")
        if value not in self._permission_widgets:
            value = "approve-all"
        self._permission_mode = value
        for key, row in self._permission_widgets.items():
            selected = key == value
            row["radio"].blockSignals(True)
            row["radio"].setChecked(selected)
            row["radio"].blockSignals(False)
            row["row"].setProperty("selected", "true" if selected else "false")
            self._repolish_row(row)
        self._sync_state()

    def set_busy(self, busy: bool) -> None:
        """Show the submitting state and block edits while creating."""
        self._busy = bool(busy)
        self.project_combo.setEnabled(not self._busy)
        self.browse_button.setEnabled(not self._busy)
        self.agent_list.setEnabled(not self._busy)
        self.permission_list.setEnabled(not self._busy)
        self.prompt_edit.setEnabled(not self._busy)
        self.cancel_button.setEnabled(not self._busy)
        self.close_button.setEnabled(not self._busy)
        self._sync_state()

    def set_error(self, message: str) -> None:
        """Show a localized or runtime error near the relevant field."""
        self._error = str(message or "")
        self._sync_state()

    # ── internals ─────────────────────────────────────────────────────────
    def _select_project_combo(self, path: str) -> None:
        target = str(path or "")
        if not target or target == _DEFAULT_WORKSPACE_VALUE:
            self._use_default_workspace = True
            self._project_path = ""
            self._project_ready = True
            self.project_combo.setCurrentIndex(0)
            return
        index = self.project_combo.findData(target)
        if index < 0 and target != _BROWSE_VALUE:
            folder_icon = material_icon("folder_open", M3["workspace_muted"], 16)
            self.project_combo.addItem(
                QIcon(folder_icon), Path(target).name or target, target
            )
            index = self.project_combo.findData(target)
        self.project_combo.setCurrentIndex(index if index >= 0 else 0)
        self._use_default_workspace = False
        self._project_path = str(self.project_combo.currentData() or "")
        known = any(
            os.path.normcase(os.path.normpath(str(item.get("path") or "")))
            == os.path.normcase(os.path.normpath(self._project_path))
            for item in self._projects
        )
        self._project_ready = known

    def _build_permission_rows(self) -> None:
        for mode, _label_key, _desc_key in _PERMISSION_MODES:
            row = _OptionRow(self.permission_list)
            metrics.min_height(row, 36)
            row_layout = QHBoxLayout(row)
            metrics.margins(row_layout, 10, 7, 10, 7)
            metrics.spacing(row_layout, 9)
            radio = QRadioButton("", row)
            radio.setObjectName("newConversationRadio")
            radio.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            radio.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            radio.toggled.connect(
                lambda checked, key=mode: self.set_permission_mode(key) if checked else None
            )
            self._permission_group.addButton(radio)
            name = make_label(
                "", "body_medium", parent=row, object_name="newConversationOptionName"
            )
            desc = make_label(
                "", "body_small", color=M3["workspace_muted"], parent=row,
                object_name="newConversationOptionDesc", wrap=True,
            )
            name.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            desc.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            name.setSizePolicy(
                QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred
            )
            self._make_shrinkable(desc)
            row_layout.addWidget(radio, 0)
            row_layout.addWidget(name, 0)
            row_layout.addWidget(desc, 1)
            row.clicked.connect(lambda key=mode: self.set_permission_mode(key))
            self.permission_list_layout.addWidget(row)
            self._permission_widgets[mode] = {
                "row": row, "radio": radio, "name": name, "desc": desc,
            }
        self._mark_row_positions(self.permission_list_layout, self._permission_widgets)

    def _on_project_index_changed(self, _index: int) -> None:
        data = self.project_combo.currentData()
        if data == _BROWSE_VALUE:
            previous = self._effective_project_path()
            self.select_default_workspace() if not previous else self.set_project_path(previous)
            self.browse_requested.emit()
            return
        self._error = ""
        if data == _DEFAULT_WORKSPACE_VALUE:
            self._use_default_workspace = True
            self._project_path = ""
            self._project_ready = True
        else:
            self._use_default_workspace = False
            self._project_path = str(data or "")
            known = any(
                os.path.normcase(os.path.normpath(str(item.get("path") or "")))
                == os.path.normcase(os.path.normpath(self._project_path))
                for item in self._projects
            )
            self._project_ready = known
        self._sync_state()

    def _select_agent(self, agent_id: str) -> None:
        self.select_agent(agent_id)

    def _try_create(self) -> None:
        if self._busy or not self._effective_project_path():
            return
        self.create_requested.emit(self.config())

    def _sync_state(self) -> None:
        """Synchronize inline hints, status dot and submit affordance."""
        path = self._effective_project_path()
        self.project_combo.setProperty(
            "needsProject", "true" if not path else "false"
        )
        repolish(self.project_combo)
        if self._error:
            self.project_dot.setProperty("statusTone", "error")
            self.project_hint.setText(self._error)
            set_label_color(self.project_hint, M3["error"])
        elif not path:
            self.project_dot.setProperty("statusTone", "info")
            self.project_hint.setText(
                tr("workspace.chat.new_default_workspace_hint_empty")
                if self._use_default_workspace
                else tr("workspace.chat.new_project_hint_empty")
            )
            set_label_color(self.project_hint, M3["workspace_accent_ink"])
        elif self._use_default_workspace:
            self.project_dot.setProperty("statusTone", "ready")
            self.project_hint.setText(
                tr("workspace.chat.new_default_workspace_hint", path=path)
            )
            set_label_color(self.project_hint, M3["workspace_muted"])
        elif self._project_ready:
            self.project_dot.setProperty("statusTone", "ready")
            if self._hek_version:
                self.project_hint.setText(
                    tr(
                        "workspace.chat.new_project_hint_version",
                        path=path,
                        version=self._hek_version,
                    )
                )
            else:
                self.project_hint.setText(
                    tr("workspace.chat.new_project_hint", path=path)
                )
            set_label_color(self.project_hint, M3["workspace_muted"])
        else:
            self.project_dot.setProperty("statusTone", "warning")
            self.project_hint.setText(
                tr("workspace.chat.new_project_hint_pending", path=path)
            )
            set_label_color(self.project_hint, M3["workspace_muted"])
        repolish(self.project_dot)

        self.create_button.setEnabled(bool(path) and not self._busy)
        self.create_button.setText(
            tr("workspace.chat.new_creating") if self._busy else tr("workspace.chat.new_create")
        )
        self.footer_hint.setText("")
        set_label_color(self.footer_hint, M3["workspace_muted"])
        if self._busy:
            self.footer_hint.setText(tr("workspace.chat.new_create_busy_hint"))
        elif self._error:
            self.footer_hint.setText(tr("workspace.chat.new_error_footer_hint"))
            set_label_color(self.footer_hint, M3["error"])
        elif not path:
            self.footer_hint.setText(tr("workspace.chat.new_project_required"))
        elif self.prompt_edit.toPlainText().strip():
            self.footer_hint.setText(tr("workspace.chat.new_prompt_send_hint"))
        else:
            self.footer_hint.setText(tr("workspace.chat.new_prompt_hint"))

    def retranslate(self, *_args: object) -> None:
        self.setWindowTitle(tr("workspace.chat.new_dialog_title"))
        self.title_label.setText(tr("workspace.chat.new_dialog_title"))
        self.close_button.setToolTip(tr("common.close"))
        self.close_button.setAccessibleName(tr("common.close"))
        self.project_label.setText(tr("workspace.chat.new_project_label"))
        if self.project_combo.count():
            self.project_combo.setItemText(
                0, tr("workspace.chat.new_default_workspace")
            )
        self.browse_button.setText(tr("workspace.chat.new_browse"))
        self.browse_button.setIcon(
            material_icon("folder_open", M3["workspace_muted"], 16)
        )
        self.project_combo.setAccessibleName(tr("workspace.chat.new_project_label"))
        self.browse_button.setAccessibleName(tr("workspace.chat.new_browse"))
        self.agent_label.setText(tr("workspace.chat.new_agent_label"))
        self.agent_hint.setText(tr("workspace.chat.new_agent_hint"))
        for agent_id, widgets in self._agent_widgets.items():
            tag_key = self._agent_tag_keys.get(agent_id, "")
            widgets["tag"].setText(tr(tag_key) if tag_key else "")
        self.permission_label.setText(tr("workspace.chat.new_permission_label"))
        for mode, label_key, desc_key in _PERMISSION_MODES:
            widgets = self._permission_widgets.get(mode)
            if widgets is not None:
                widgets["name"].setText(tr(label_key))
                widgets["desc"].setText(tr(desc_key))
        self.prompt_label.setText(tr("workspace.chat.new_prompt_label"))
        self.prompt_edit.setPlaceholderText(tr("workspace.chat.new_prompt_placeholder"))
        self.cancel_button.setText(tr("common.cancel"))
        self._sync_state()

    def showEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)  # type: ignore[arg-type]
        # Focus the project selector (top of the form) so the scroll area
        # never jumps down to the prompt and hides the first field label.
        self.project_combo.setFocus()

    def reject(self) -> None:  # noqa: D401 - Qt API
        if self._busy:
            return
        super().reject()

    def closeEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        if self._busy:
            event.ignore()  # type: ignore[attr-defined]
            return
        super().closeEvent(event)  # type: ignore[arg-type]


__all__ = ["NewConversationDialog"]
