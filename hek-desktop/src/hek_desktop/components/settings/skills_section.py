"""Settings section for Skill packs and extensions management.

The component only renders state and emits intent signals; async execution,
dialogs orchestration and state refreshes are owned by ``SkillsController``.
"""

from __future__ import annotations

import re
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QPlainTextEdit,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ...i18n import current_language, tr
from ...services.chat_actions_service import resolve_label
from ...theme import M3
from ...ui import metrics
from ...ui.style import apply_style, make_button, make_label, make_notice
from ...ui.widgets import MaterialComboBox


def _action_title(action: dict[str, Any]) -> str:
    title = resolve_label(action.get("title"), locale=current_language(), translate=tr)
    return title or str(action.get("id") or "")


def _plan_text(plan: dict[str, Any]) -> str:
    preview = plan.get("preview") if isinstance(plan.get("preview"), dict) else {}
    name = str(preview.get("name") or "")
    version = str(preview.get("version") or "")
    scope = str(preview.get("scope") or plan.get("scope") or "global")
    scope_label = tr(f"settings.skills_scope_{scope}") if scope in ("global", "project") else scope
    lines: list[str] = [
        tr("settings.skills_preview_name", name=name, version=version, scope=scope_label)
    ]
    if preview.get("update"):
        lines.append(
            tr(
                "settings.skills_preview_update",
                previous_version=str(preview.get("previous_version") or "-"),
                previous_digest=str(preview.get("previous_digest") or "-"),
            )
        )
    files = preview.get("files") if isinstance(preview.get("files"), list) else []
    lines.append(tr("settings.skills_preview_files", count=len(files)))
    for item in files:
        if isinstance(item, dict):
            lines.append(f"  - {item.get('path')} ({item.get('bytes', 0)} bytes)")
    scripts = preview.get("scripts") if isinstance(preview.get("scripts"), list) else []
    lines.append(tr("settings.skills_preview_scripts"))
    if scripts:
        for script in scripts:
            if not isinstance(script, dict):
                continue
            risk = str(script.get("risk") or "read")
            risk_label = tr("settings.skills_risk_write" if risk == "write" else "settings.skills_risk_read")
            env_names = ", ".join(str(item) for item in script.get("env_required") or []) or tr(
                "settings.skills_preview_none"
            )
            lines.append(
                tr(
                    "settings.skills_preview_script_line",
                    id=str(script.get("id") or ""),
                    runtime=str(script.get("runtime") or "python"),
                    risk=risk_label,
                    env=env_names,
                )
            )
    else:
        lines.append(f"  - {tr('settings.skills_preview_none')}")
    actions = preview.get("actions") if isinstance(preview.get("actions"), list) else []
    lines.append(tr("settings.skills_preview_actions"))
    if actions:
        for action in actions:
            if isinstance(action, dict):
                lines.append(f"  - {action.get('id')}")
    else:
        lines.append(f"  - {tr('settings.skills_preview_none')}")
    missing = preview.get("missing_env") if isinstance(preview.get("missing_env"), list) else []
    if missing:
        lines.append(tr("settings.skills_env_missing", names=", ".join(str(item) for item in missing)))
    diagnostics = plan.get("diagnostics") if isinstance(plan.get("diagnostics"), list) else []
    for item in diagnostics:
        if isinstance(item, dict) and item.get("level") in ("warning", "blocked"):
            lines.append(f"[{item.get('level')}] {item.get('message')}")
    return "\n".join(lines)


class SkillsImportPreviewDialog(QDialog):
    """Preview dialog shown before applying a Skill pack import plan."""

    confirmed = Signal()

    def __init__(
        self,
        parent: QWidget | None,
        plan: dict[str, Any],
        *,
        scope: str,
        project_root: str,
    ) -> None:
        super().__init__(parent)
        self._plan = plan
        self._scope = str(scope or "global")
        self._project_root = str(project_root or "")
        self.setObjectName("skillsImportPreviewDialog")
        self.setModal(True)
        metrics.min_width(self, 560)
        apply_style(self)
        root = QVBoxLayout(self)
        metrics.margins(root, 20, 18, 20, 16)
        metrics.spacing(root, 10)
        self.heading_label = make_label("", "title_medium", parent=self)
        root.addWidget(self.heading_label)
        self.detail_view = QPlainTextEdit(self)
        self.detail_view.setObjectName("skillsImportPreviewText")
        self.detail_view.setReadOnly(True)
        self.detail_view.setMinimumHeight(metrics.px(240))
        root.addWidget(self.detail_view, 1)
        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(buttons, 8)
        buttons.addStretch(1)
        self.cancel_button = make_button(tr("settings.skills_import_cancel"), "outlined", parent=self)
        self.apply_button = make_button(tr("settings.skills_import_apply"), "primary", parent=self)
        self.cancel_button.clicked.connect(self.reject)
        self.apply_button.clicked.connect(self._on_confirm)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.apply_button)
        root.addLayout(buttons)
        self.retranslate()

    @property
    def plan_id(self) -> str:
        return str(self._plan.get("plan_id") or "")

    @property
    def scope(self) -> str:
        return self._scope

    @property
    def project_root(self) -> str:
        return self._project_root

    def _on_confirm(self) -> None:
        self.accept()
        self.confirmed.emit()

    def retranslate(self, *_args: object) -> None:
        self.setWindowTitle(tr("settings.skills_import_preview_title"))
        self.heading_label.setText(tr("settings.skills_import_preview_title"))
        self.detail_view.setPlainText(_plan_text(self._plan))
        self.cancel_button.setText(tr("settings.skills_import_cancel"))
        self.apply_button.setText(tr("settings.skills_import_apply"))


class SkillsSettingsSection(QWidget):
    """Render built-in/imported Skills and emit management intent signals."""

    refresh_requested = Signal()
    create_skill_requested = Signal(str)
    skill_env_save_requested = Signal(str, dict)
    skill_env_toggle_requested = Signal(str, dict)
    skill_update_requested = Signal(str, str, str)
    import_file_requested = Signal(str)
    import_directory_requested = Signal(str)
    import_apply_requested = Signal(str, str, str)
    remove_requested = Signal(str, str)
    skill_enabled_requested = Signal(str, str, bool)
    action_enabled_requested = Signal(str, bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("skillsSettingsSection")
        self._project_root = ""
        self._result: dict[str, Any] | None = None
        self._loading = False
        self._preview_dialog: SkillsImportPreviewDialog | None = None
        self.skill_checkboxes: dict[str, QCheckBox] = {}
        self.action_checkboxes: dict[str, QCheckBox] = {}
        self.env_inputs: dict[str, dict[str, QLineEdit]] = {}
        self._build_ui()
        self.retranslate()

    # ── layout ────────────────────────────────────────────────────────────
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        metrics.margins(layout, 24, 16, 24, 24)
        metrics.spacing(layout, 12)
        self.heading_label = make_label("", "title_medium", parent=self)
        layout.addWidget(self.heading_label)
        self.hint_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        layout.addWidget(self.hint_label)
        self.project_hint_label = make_label(
            "", "body_small", color=M3["warning"], parent=self, wrap=True
        )
        self.project_hint_label.setVisible(False)
        layout.addWidget(self.project_hint_label)

        toolbar_card = QFrame(self)
        toolbar_card.setObjectName("card")
        toolbar = QHBoxLayout(toolbar_card)
        metrics.margins(toolbar, 16, 12, 16, 12)
        metrics.spacing(toolbar, 8)
        self.scope_label = make_label("", "body_small", parent=toolbar_card)
        toolbar.addWidget(self.scope_label)
        self.scope_combo = MaterialComboBox(toolbar_card, size="small")
        self.scope_combo.setObjectName("skillsImportScopeCombo")
        self.scope_combo.addItem("", "global")
        self.scope_combo.addItem("", "project")
        metrics.min_width(self.scope_combo, 140)
        toolbar.addWidget(self.scope_combo)
        toolbar.addStretch(1)
        self.create_skill_button = make_button("", "primary", parent=toolbar_card)
        self.import_zip_button = make_button("", "outlined", parent=toolbar_card)
        self.import_folder_button = make_button("", "outlined", parent=toolbar_card)
        self.refresh_button = make_button("", "outlined", parent=toolbar_card)
        toolbar.addWidget(self.create_skill_button)
        toolbar.addWidget(self.import_zip_button)
        toolbar.addWidget(self.import_folder_button)
        toolbar.addWidget(self.refresh_button)
        layout.addWidget(toolbar_card)

        self.status_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        self.status_label.setVisible(False)
        layout.addWidget(self.status_label)
        self.error_notice = make_notice("", tone="error", parent=self)
        self.error_notice.setWordWrap(True)
        self.error_notice.setVisible(False)
        layout.addWidget(self.error_notice)

        self.scroll = QScrollArea(self)
        self.scroll.setObjectName("skillsSettingsScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_host = QWidget(self.scroll)
        self.list_host.setObjectName("skillsSettingsList")
        self.list_layout = QVBoxLayout(self.list_host)
        metrics.margins(self.list_layout, 0, 0, 4, 0)
        metrics.spacing(self.list_layout, 10)
        self.scroll.setWidget(self.list_host)
        layout.addWidget(self.scroll, 1)

        self.create_skill_button.clicked.connect(
            lambda: self.create_skill_requested.emit(self.current_scope())
        )
        self.import_zip_button.clicked.connect(
            lambda: self.import_file_requested.emit(self.current_scope())
        )
        self.import_folder_button.clicked.connect(
            lambda: self.import_directory_requested.emit(self.current_scope())
        )
        self.refresh_button.clicked.connect(self.refresh_requested.emit)

    # ── public API ────────────────────────────────────────────────────────
    def current_scope(self) -> str:
        data = self.scope_combo.currentData()
        return str(data) if isinstance(data, str) and data else "global"

    def set_project_root(self, root: str) -> None:
        self._project_root = str(root or "").strip()
        has_project = bool(self._project_root)
        self._set_project_scope_enabled(has_project)
        self.project_hint_label.setVisible(not has_project)
        if has_project:
            self.scope_combo.setCurrentIndex(1)
        elif self.current_scope() == "project":
            self.scope_combo.setCurrentIndex(0)

    def _set_project_scope_enabled(self, enabled: bool) -> None:
        try:
            item = self.scope_combo.model().item(1)
            if item is not None:
                item.setEnabled(bool(enabled))
            self.scope_combo.setItemData(
                1,
                tr("settings.skills_scope_project") if enabled else tr("settings.skills_scope_project_unavailable"),
                Qt.ItemDataRole.ToolTipRole,
            )
        except Exception:  # noqa: BLE001 - model item availability is best-effort
            pass

    def set_loading(self, loading: bool) -> None:
        self._loading = bool(loading)
        enabled = not self._loading
        for button in (
            self.create_skill_button,
            self.import_zip_button,
            self.import_folder_button,
            self.refresh_button,
        ):
            button.setEnabled(enabled)
        if self._loading:
            self.status_label.setText(tr("settings.skills_loading"))
            self.status_label.setVisible(True)
        elif self.status_label.text() == tr("settings.skills_loading"):
            self.status_label.setText("")
            self.status_label.setVisible(False)

    def set_result(self, result: dict[str, Any] | None) -> None:
        self._result = dict(result) if isinstance(result, dict) else {}
        self._render_list()

    def show_info(self, text: str) -> None:
        self.status_label.setText(str(text or ""))
        self.status_label.setVisible(bool(text))

    def show_error(self, message: str) -> None:
        text = str(message or "")
        self.error_notice.setText(text)
        self.error_notice.setVisible(bool(text))

    def clear_error(self) -> None:
        self.error_notice.setText("")
        self.error_notice.setVisible(False)

    def show_import_preview(
        self,
        plan: dict[str, Any],
        *,
        scope: str,
        project_root: str,
    ) -> None:
        if not isinstance(plan, dict) or plan.get("status") != "preview":
            detail = ""
            if isinstance(plan, dict):
                errors = plan.get("errors")
                if isinstance(errors, list) and errors:
                    detail = str(errors[0])
                elif plan.get("error_code"):
                    detail = str(plan.get("error_code"))
            self.show_error(detail or tr("common.unknown_error"))
            return
        self.clear_error()
        self._close_preview_dialog()
        dialog = SkillsImportPreviewDialog(
            self,
            plan,
            scope=scope,
            project_root=project_root,
        )
        dialog.confirmed.connect(
            lambda d=dialog: self._on_preview_confirmed(d)
        )
        dialog.finished.connect(lambda _result, d=dialog: self._on_preview_finished(d))
        self._preview_dialog = dialog
        dialog.open()

    @property
    def import_preview_dialog(self) -> SkillsImportPreviewDialog | None:
        return self._preview_dialog

    def _on_preview_confirmed(self, dialog: SkillsImportPreviewDialog) -> None:
        plan_id = dialog.plan_id
        scope = dialog.scope
        project_root = dialog.project_root
        self.show_info(tr("settings.skills_importing"))
        self.import_apply_requested.emit(plan_id, scope, project_root)

    def _on_preview_finished(self, dialog: SkillsImportPreviewDialog) -> None:
        if self._preview_dialog is dialog:
            self._preview_dialog = None
        try:
            dialog.deleteLater()
        except RuntimeError:
            pass

    def close_preview(self) -> None:
        self._close_preview_dialog()

    def _close_preview_dialog(self) -> None:
        dialog = self._preview_dialog
        if dialog is None:
            return
        self._preview_dialog = None
        try:
            dialog.close()
            dialog.deleteLater()
        except RuntimeError:
            pass

    def retranslate(self, *_args: object) -> None:
        self.heading_label.setText(tr("settings.skills_heading"))
        self.hint_label.setText(tr("settings.skills_hint"))
        self.scope_label.setText(tr("settings.skills_scope_label"))
        self.scope_combo.setItemText(0, tr("settings.skills_scope_global"))
        self.scope_combo.setItemText(1, tr("settings.skills_scope_project"))
        self.project_hint_label.setText(tr("settings.skills_create_needs_project"))
        self.project_hint_label.setVisible(not bool(self._project_root))
        self._set_project_scope_enabled(bool(self._project_root))
        self.create_skill_button.setText(tr("settings.skills_create"))
        self.import_zip_button.setText(tr("settings.skills_import_zip"))
        self.import_folder_button.setText(tr("settings.skills_import_folder"))
        self.refresh_button.setText(tr("settings.skills_refresh"))
        if self._loading:
            self.status_label.setText(tr("settings.skills_loading"))
        dialog = self._preview_dialog
        if dialog is not None:
            dialog.retranslate()
        if self._result is not None:
            self._render_list()

    # ── rendering ─────────────────────────────────────────────────────────
    def _clear_list(self) -> None:
        while self.list_layout.count():
            item = self.list_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def _render_list(self) -> None:
        self._clear_list()
        self.skill_checkboxes = {}
        self.action_checkboxes = {}
        self.env_inputs = {}
        self._env_input_meta = {}
        result = self._result if isinstance(self._result, dict) else {}
        skills = result.get("skills") if isinstance(result.get("skills"), list) else []
        disabled_actions = set(
            item for item in (result.get("disabled_actions") or []) if isinstance(item, str)
        )
        if not skills:
            empty = make_label(
                tr("settings.skills_empty"),
                "body_small",
                color=M3["on_surface_variant"],
                parent=self.list_host,
                wrap=True,
            )
            self.list_layout.addWidget(empty)
        for skill in skills:
            if not isinstance(skill, dict):
                continue
            self.list_layout.addWidget(self._build_skill_card(skill, disabled_actions))
        diagnostics = result.get("diagnostics") if isinstance(result.get("diagnostics"), list) else []
        issues = [
            item
            for item in diagnostics
            if isinstance(item, dict) and item.get("level") in ("blocked", "warning")
        ]
        if issues:
            notice = make_notice(
                "\n".join(str(item.get("message") or item.get("code") or "") for item in issues),
                tone="warning",
                parent=self.list_host,
            )
            notice.setWordWrap(True)
            self.list_layout.addWidget(notice)
        self.list_layout.addStretch(1)

    def _build_skill_card(self, skill: dict[str, Any], disabled_actions: set[str]) -> QFrame:
        name = str(skill.get("name") or "")
        source = str(skill.get("source") or "builtin")
        scope = str(skill.get("scope") or source)
        card = QFrame(self.list_host)
        card.setObjectName("card")
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        layout = QVBoxLayout(card)
        metrics.margins(layout, 16, 12, 16, 12)
        metrics.spacing(layout, 6)
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(header, 8)
        title_label = make_label(name, "title_small", parent=card)
        header.addWidget(title_label)
        source_key = (
            f"settings.skills_source_{source}"
            if source in ("builtin", "global", "project")
            else "settings.skills_source_builtin"
        )
        meta_label = make_label(
            tr(
                "settings.skills_meta",
                source=tr(source_key),
                version=str(skill.get("version") or "-"),
            ),
            "body_small",
            color=M3["on_surface_variant"],
            parent=card,
        )
        header.addWidget(meta_label)
        header.addStretch(1)
        if skill.get("legacy") or (source == "builtin" and not skill.get("actions") and not skill.get("scripts")):
            header.addWidget(
                make_label(
                    tr("settings.skills_builtin_readonly"),
                    "body_small",
                    color=M3["on_surface_variant"],
                    parent=card,
                )
            )
        if source != "builtin":
            checkbox = QCheckBox(tr("settings.skills_enabled"), card)
            checkbox.setChecked(bool(skill.get("enabled", True)))
            checkbox.toggled.connect(
                lambda checked, n=name, s=source: self.skill_enabled_requested.emit(
                    n, s, bool(checked)
                )
            )
            self.skill_checkboxes[name] = checkbox
            header.addWidget(checkbox)
            revision = str(skill.get("revision") or "")
            update_button = make_button(
                tr("settings.skills_update"), "outlined", parent=card
            )
            update_button.setEnabled(bool(revision))
            update_button.clicked.connect(
                lambda _checked=False, n=name, s=source, r=revision: self.skill_update_requested.emit(
                    n, s, r
                )
            )
            header.addWidget(update_button)
            remove_button = make_button(tr("settings.skills_remove"), "outlined", parent=card)
            remove_button.clicked.connect(
                lambda _checked=False, n=name, s=source: self.remove_requested.emit(n, s)
            )
            header.addWidget(remove_button)
        layout.addLayout(header)
        description = str(skill.get("description") or "")
        if description:
            layout.addWidget(
                make_label(
                    description,
                    "body_small",
                    color=M3["on_surface_variant"],
                    parent=card,
                    wrap=True,
                )
            )
        scripts = skill.get("scripts") if isinstance(skill.get("scripts"), list) else []
        if scripts:
            layout.addWidget(make_label(tr("settings.skills_scripts"), "label_medium", parent=card))
            for script in scripts:
                if not isinstance(script, dict):
                    continue
                risk = str(script.get("risk") or "read")
                risk_label = tr(
                    "settings.skills_risk_write" if risk == "write" else "settings.skills_risk_read"
                )
                env_names = ", ".join(str(item) for item in script.get("env_required") or [])
                text = tr(
                    "settings.skills_preview_script_line",
                    id=str(script.get("id") or ""),
                    runtime=str(script.get("runtime") or "python"),
                    risk=risk_label,
                    env=env_names or tr("settings.skills_preview_none"),
                )
                layout.addWidget(
                    make_label(
                        text.strip(),
                        "body_small",
                        color=M3["on_surface_variant"],
                        parent=card,
                        wrap=True,
                    )
                )
        self._build_env_config(card, layout, name, skill)
        actions = skill.get("actions") if isinstance(skill.get("actions"), list) else []
        if actions:
            layout.addWidget(make_label(tr("settings.skills_actions"), "label_medium", parent=card))
            for action in actions:
                if not isinstance(action, dict):
                    continue
                action_id = str(action.get("id") or "")
                if not action_id:
                    continue
                checkbox = QCheckBox(f"{_action_title(action)} ({action_id})", card)
                checkbox.setChecked(action_id not in disabled_actions)
                checkbox.toggled.connect(
                    lambda checked, a=action_id: self.action_enabled_requested.emit(
                        a, bool(checked)
                    )
                )
                self.action_checkboxes[action_id] = checkbox
                layout.addWidget(checkbox)
        return card

    def _env_groups_for(self, skill: dict[str, Any]) -> list[dict[str, Any]]:
        raw_groups = skill.get("env_groups") if isinstance(skill.get("env_groups"), list) else []
        groups: list[dict[str, Any]] = []
        for group in raw_groups:
            if not isinstance(group, dict):
                continue
            names = [
                str(item)
                for item in (group.get("names") if isinstance(group.get("names"), list) else [])
                if str(item).strip()
            ]
            if not names:
                continue
            groups.append(
                {
                    "id": str(group.get("id") or "default"),
                    "level": str(group.get("level") or ""),
                    "names": names,
                }
            )
        if groups:
            return groups
        names: list[str] = []
        for script in skill.get("scripts") or []:
            if not isinstance(script, dict):
                continue
            for env_name in script.get("env_required") or []:
                text = str(env_name)
                if text and text not in names:
                    names.append(text)
        if names:
            return [{"id": "default", "level": "", "names": names}]
        return []

    def _build_env_config(
        self,
        card: QFrame,
        layout: QVBoxLayout,
        skill_name: str,
        skill: dict[str, Any],
    ) -> None:
        groups = self._env_groups_for(skill)
        missing_raw = skill.get("missing_env") if isinstance(skill.get("missing_env"), list) else []
        missing = {str(item) for item in missing_raw}
        env_status = skill.get("env_status") if isinstance(skill.get("env_status"), dict) else {}
        env_bindings = skill.get("env_bindings") if isinstance(skill.get("env_bindings"), list) else []
        all_names = {
            name
            for group in groups
            for name in group.get("names") or []
        }
        missing_required = sorted(name for name in all_names if name in missing)
        if not groups and not missing:
            return
        if not groups:
            groups = [{"id": "default", "level": "", "names": sorted(missing)}]
            missing_required = sorted(missing)
        counts: dict[str, int] = {}
        for group in groups:
            for var_name in group.get("names") or []:
                counts[var_name] = counts.get(var_name, 0) + 1
        layout.addWidget(make_label(tr("settings.skills_env_title"), "label_medium", parent=card))
        layout.addWidget(
            make_label(
                tr("settings.skills_env_hint"),
                "body_small",
                color=M3["on_surface_variant"],
                parent=card,
                wrap=True,
            )
        )
        if any(group.get("id") != "default" for group in groups):
            layout.addWidget(
                make_label(
                    tr("settings.skills_env_safety_hint"),
                    "body_small",
                    color=M3["on_surface_variant"],
                    parent=card,
                    wrap=True,
                )
            )
        if not missing_required:
            layout.addWidget(
                make_label(
                    tr("settings.skills_env_all_configured"),
                    "body_small",
                    color=M3["success"],
                    parent=card,
                    wrap=True,
                )
            )
        inputs_for_skill: dict[str, QLineEdit] = {}
        meta_for_skill: dict[str, dict[str, str]] = {}
        seen: set[str] = set()
        for group in groups:
            group_id = str(group.get("id") or "default")
            environment = "" if group_id == "default" else group_id
            level = str(group.get("level") or "")
            if group_id == "default":
                group_label = tr("settings.skills_env_group_default")
            else:
                group_label = tr(
                    "settings.skills_env_group_env",
                    env=group_id,
                    level=level or group_id,
                )
            layout.addWidget(make_label(group_label, "label_small", parent=card))
            status_map = (
                env_status.get(group_id)
                if isinstance(env_status.get(group_id), dict)
                else {}
            )
            for var_name in group.get("names") or []:
                input_key = f"{group_id}:{var_name}"
                if input_key in seen:
                    continue
                seen.add(input_key)
                status_value = str(
                    status_map.get(var_name)
                    or ("configured" if var_name not in missing else "missing")
                )
                status_key = {
                    "configured": "settings.skills_env_configured",
                    "missing": "settings.skills_env_missing_badge",
                    "disabled": "settings.skills_env_disabled",
                    "conflict": "settings.skills_env_conflict",
                    "invalid": "settings.skills_env_invalid",
                }.get(status_value, "settings.skills_env_missing_badge")
                status_color = (
                    M3["success"] if status_value == "configured" else M3["warning"]
                )
                credential_key = self._credential_key_for(
                    group_id, var_name, counts
                )
                binding = next(
                    (
                        item
                        for item in env_bindings
                        if isinstance(item, dict)
                        and str(item.get("environment") or "") == environment
                        and str(item.get("env_key") or "") == var_name
                    ),
                    None,
                )
                row = QHBoxLayout()
                row.setContentsMargins(0, 0, 0, 0)
                metrics.spacing(row, 8)
                row.addWidget(
                    make_label(var_name, "body_small", parent=card, wrap=True),
                    1,
                )
                status_label = make_label(
                    tr(status_key),
                    "body_small",
                    color=status_color,
                    parent=card,
                )
                row.addWidget(status_label, 0)
                if binding is not None:
                    toggle = make_button(
                        tr(
                            "settings.skills_env_enable"
                            if str(binding.get("status") or "active") == "disabled"
                            else "settings.skills_env_disable"
                        ),
                        "outlined",
                        None,
                        parent=card,
                    )
                    toggle.setProperty("compact", "true")
                    target_enable = str(binding.get("status") or "active") == "disabled"
                    toggle.clicked.connect(
                        lambda _checked=False,
                        n=skill_name,
                        e=environment,
                        k=var_name,
                        c=credential_key,
                        target=target_enable: self._on_env_toggle_clicked(
                            n,
                            e,
                            k,
                            c,
                            target,
                        )
                    )
                    row.addWidget(toggle, 0)
                layout.addLayout(row)
                input_field = QLineEdit(card)
                input_field.setObjectName("skillEnvInput")
                input_field.setEchoMode(QLineEdit.EchoMode.Password)
                input_field.setMaxLength(8192)
                has_value = status_value in ("configured", "disabled")
                input_field.setPlaceholderText(
                    tr(
                        "settings.skills_env_placeholder_configured"
                        if has_value
                        else "settings.skills_env_placeholder_missing"
                    )
                )
                input_field.setAccessibleName(f"{group_id}.{var_name}")
                layout.addWidget(input_field)
                last_used = (
                    binding.get("last_used_at")
                    if isinstance(binding, dict)
                    else None
                )
                if last_used:
                    layout.addWidget(
                        make_label(
                            tr("settings.skills_env_last_used", time=str(last_used)),
                            "body_small",
                            color=M3["on_surface_variant"],
                            parent=card,
                            wrap=True,
                        )
                    )
                inputs_for_skill[input_key] = input_field
                meta_for_skill[input_key] = {
                    "environment": environment,
                    "env_key": var_name,
                    "credential_key": credential_key,
                }
        if inputs_for_skill:
            self.env_inputs[skill_name] = inputs_for_skill
            self._env_input_meta = getattr(self, "_env_input_meta", {})
            self._env_input_meta[skill_name] = meta_for_skill
            save_button = make_button(
                tr("settings.skills_env_save"), "outlined", parent=card
            )
            save_button.clicked.connect(
                lambda _checked=False, n=skill_name: self._on_env_save_clicked(n)
            )
            layout.addWidget(save_button, 0)

    @staticmethod
    def _credential_key_for(group_id: str, var_name: str, counts: dict[str, int]) -> str:
        if counts.get(var_name, 0) <= 1:
            return var_name
        prefix = re.sub(r"[^A-Za-z0-9_]", "_", group_id or "default").upper()
        if not prefix or not prefix[0].isalpha():
            prefix = "ENV_" + prefix
        key = f"{prefix}_{var_name}"
        key = re.sub(r"[^A-Z0-9_]", "_", key)
        return key[:64]

    def _on_env_save_clicked(self, skill_name: str) -> None:
        inputs = self.env_inputs.get(skill_name) or {}
        meta = (getattr(self, "_env_input_meta", {}) or {}).get(skill_name) or {}
        entries: list[dict[str, Any]] = []
        for key, field in inputs.items():
            value = field.text().strip()
            if not value:
                continue
            entry_meta = meta.get(key) or {}
            entries.append(
                {
                    "environment": str(entry_meta.get("environment") or ""),
                    "env_key": str(entry_meta.get("env_key") or key),
                    "credential_key": str(entry_meta.get("credential_key") or key),
                    "value": value,
                }
            )
        self.skill_env_save_requested.emit(str(skill_name), {"set": entries})

    def _on_env_toggle_clicked(
        self,
        skill_name: str,
        environment: str,
        env_key: str,
        credential_key: str,
        enable: bool,
    ) -> None:
        entry = {
            "environment": environment,
            "env_key": env_key,
            "credential_key": credential_key,
        }
        self.skill_env_toggle_requested.emit(
            str(skill_name),
            {"enable": [entry]} if enable else {"disable": [entry]},
        )


__all__ = ["SkillsImportPreviewDialog", "SkillsSettingsSection"]
