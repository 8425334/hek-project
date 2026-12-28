"""Dialog for editing approval.yaml through Core plan -> confirm -> apply."""

from __future__ import annotations

import copy
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..i18n import language_manager, tr
from ..theme import M3
from ..ui.style import (
    apply_style,
    make_button,
    make_icon_button,
    make_label,
    make_progress,
    set_label_color,
)
from ..ui.widgets import MaterialComboBox
from .approval_config_form import APPROVER_SCOPES, ApprovalApproversForm


class ApprovalConfigDialog(QDialog):
    plan_requested = Signal(str)
    apply_requested = Signal()
    refresh_requested = Signal()
    cancel_requested = Signal()
    config_edited = Signal(dict)

    def __init__(self, parent: QWidget | None, *, project_name: str = "") -> None:
        super().__init__(parent)
        self.setObjectName("approvalConfigDialog")
        self.setModal(True)
        self.setMinimumSize(880, 660)
        apply_style(self)
        self._project_name = project_name
        self._loaded: dict[str, Any] = {}
        self._preview: dict[str, Any] | None = None
        self._busy = False
        self._busy_key = "approval_config.loading"
        self._status_text = ""
        self._status_error = False
        self._loading_text = False
        self._base_config: dict[str, Any] | None = None
        self._source_mode = "raw"
        self._syncing_form = False

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 18)
        root.setSpacing(8)
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        titles = QVBoxLayout()
        titles.setContentsMargins(0, 0, 0, 0)
        titles.setSpacing(2)
        self.heading_label = make_label("", "headline_small", parent=self)
        titles.addWidget(self.heading_label)
        self.subtitle_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        titles.addWidget(self.subtitle_label)
        header.addLayout(titles, 1)
        self.refresh_button = make_icon_button(
            "refresh",
            "",
            self.refresh_requested.emit,
            parent=self,
            object_name="approvalConfigRefresh",
        )
        header.addWidget(self.refresh_button)
        root.addLayout(header)

        self.current_label = make_label("", "body_small", parent=self, wrap=True)
        root.addWidget(self.current_label)
        self.editor_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self
        )
        root.addWidget(self.editor_label)

        # ── structured approver form ──────────────────────────────────────
        self.form_section = QWidget(self)
        form_layout = QVBoxLayout(self.form_section)
        form_layout.setContentsMargins(0, 0, 0, 0)
        form_layout.setSpacing(8)

        mode_row = QHBoxLayout()
        mode_row.setContentsMargins(0, 0, 0, 0)
        mode_row.setSpacing(8)
        self.mode_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self.form_section
        )
        mode_row.addWidget(self.mode_label)
        self.mode_combo = MaterialComboBox(self.form_section)
        self.mode_combo.setObjectName("approvalConfigModeCombo")
        self.mode_combo.currentIndexChanged.connect(self._on_form_edited)
        mode_row.addWidget(self.mode_combo, 0)
        mode_row.addStretch(1)
        form_layout.addLayout(mode_row)

        self.approvers_title_label = make_label(
            "", "title_small", parent=self.form_section
        )
        form_layout.addWidget(self.approvers_title_label)
        self.approvers_form = ApprovalApproversForm(self.form_section)
        self.approvers_form.changed.connect(self._on_form_edited)
        form_layout.addWidget(self.approvers_form, 1)
        self.add_approver_button = self.approvers_form.add_button
        self.approvers_hint_label = make_label(
            "",
            "label_small",
            color=M3["on_surface_variant"],
            parent=self.form_section,
            wrap=True,
        )
        form_layout.addWidget(self.approvers_hint_label)
        root.addWidget(self.form_section, 1)

        # ── raw YAML fallback (invalid/unparseable files) ─────────────────
        self.raw_section = QWidget(self)
        raw_layout = QVBoxLayout(self.raw_section)
        raw_layout.setContentsMargins(0, 0, 0, 0)
        raw_layout.setSpacing(6)
        self.raw_hint_label = make_label(
            "",
            "body_small",
            color=M3["on_surface_variant"],
            parent=self.raw_section,
            wrap=True,
        )
        raw_layout.addWidget(self.raw_hint_label)
        self.editor = QPlainTextEdit(self.raw_section)
        self.editor.setObjectName("approvalConfigEditor")
        self.editor.setMinimumHeight(280)
        self.editor.textChanged.connect(self._on_edited)
        raw_layout.addWidget(self.editor, 1)
        root.addWidget(self.raw_section, 1)
        self._set_source_mode("raw")

        self.preview_label = make_label("", "body_small", parent=self, wrap=True)
        self.preview_label.setVisible(False)
        root.addWidget(self.preview_label)

        progress_row = QHBoxLayout()
        progress_row.setContentsMargins(0, 0, 0, 0)
        progress_row.setSpacing(8)
        self.progress_bar = make_progress(self)
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setVisible(False)
        progress_row.addWidget(self.progress_bar, 1)
        self.progress_label = make_label("", "body_small", parent=self)
        progress_row.addWidget(self.progress_label)
        self.cancel_button = make_button(
            "", "ghost", self.cancel_requested.emit, parent=self, object_name="approvalConfigCancel"
        )
        self.cancel_button.setVisible(False)
        progress_row.addWidget(self.cancel_button)
        root.addLayout(progress_row)

        self.status_label = make_label("", "body_small", parent=self, wrap=True)
        self.status_label.setVisible(False)
        root.addWidget(self.status_label)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        actions.addStretch(1)
        self.close_button = make_button(
            "", "ghost", self.accept, parent=self, object_name="approvalConfigClose"
        )
        actions.addWidget(self.close_button)
        self.plan_button = make_button(
            "", "tonal", self._try_plan, parent=self, object_name="approvalConfigPlan"
        )
        actions.addWidget(self.plan_button)
        self.apply_button = make_button(
            "", "primary", self._try_apply, parent=self, object_name="approvalConfigApply"
        )
        actions.addWidget(self.apply_button)
        root.addLayout(actions)

        self.retranslate()
        self._apply_enabled_state()
        self._update_buttons()
        language_manager.language_changed.connect(self.retranslate)

    # ── public state ──────────────────────────────────────────────────────
    @property
    def busy(self) -> bool:
        return self._busy

    @property
    def preview_ready(self) -> bool:
        return bool(self._preview and not self._preview.get("unchanged"))

    @property
    def source_mode(self) -> str:
        return self._source_mode

    def current_text(self) -> str:
        return self.editor.toPlainText()

    def set_busy(self, busy: bool, message_key: str = "approval_config.loading") -> None:
        self._busy = bool(busy)
        self._busy_key = message_key
        self.progress_bar.setVisible(self._busy)
        self.cancel_button.setVisible(self._busy)
        self.cancel_button.setEnabled(self._busy)
        self.progress_label.setText(tr(message_key) if self._busy else "")
        if self._busy:
            self.set_status("")
        self._apply_enabled_state()
        self._update_buttons()

    def set_loaded(
        self,
        payload: dict[str, Any],
        *,
        status_text: str | None = None,
        error: bool = False,
    ) -> None:
        self._busy = False
        self._loaded = dict(payload)
        self._preview = None
        self.progress_bar.setVisible(False)
        self.cancel_button.setVisible(False)
        self.progress_label.setText("")
        self.preview_label.setVisible(False)
        self.preview_label.setText("")
        text = str(payload.get("raw") or "")
        config = payload.get("config")
        if self._is_form_config(config):
            self._base_config = copy.deepcopy(config)
            self._populate_form(config)
            self._set_source_mode("form")
        else:
            self._base_config = None
            self._set_source_mode("raw")
        self._loading_text = True
        self.editor.setPlainText(text)
        self._loading_text = False
        self._apply_enabled_state()
        if status_text:
            self.set_status(status_text, error=error)
        else:
            self.set_status("")
        self._update_current_label()
        self._update_buttons()

    def set_yaml_text(self, text: str) -> None:
        self._loading_text = True
        self.editor.setPlainText(str(text or ""))
        self._loading_text = False
        self._preview = None
        self.preview_label.setVisible(False)
        self.preview_label.setText("")
        self._update_buttons()

    def set_preview(self, payload: dict[str, Any]) -> None:
        self._busy = False
        self._preview = dict(payload)
        self.progress_bar.setVisible(False)
        self.cancel_button.setVisible(False)
        self.progress_label.setText("")
        self._apply_enabled_state()
        self._update_preview_text()
        self.preview_label.setVisible(True)
        self.set_status("")
        self._update_buttons()

    def set_error(self, message: str) -> None:
        self._busy = False
        self.progress_bar.setVisible(False)
        self.cancel_button.setVisible(False)
        self.progress_label.setText("")
        self._apply_enabled_state()
        self.set_status(message, error=True)
        self._update_buttons()

    def set_cancelled(self) -> None:
        self.set_error("")
        self.set_status(tr("approval_config.cancelled"), error=False)

    def set_status(self, message: str, *, error: bool = False) -> None:
        self._status_text = message
        self._status_error = bool(error)
        self.status_label.setText(message)
        self.status_label.setVisible(bool(message))
        set_label_color(
            self.status_label,
            M3["error"] if error else M3["on_surface_variant"],
        )

    # ── form editing ──────────────────────────────────────────────────────
    def _is_form_config(self, config: object) -> bool:
        if not isinstance(config, dict):
            return False
        if config.get("schema_version") != 1:
            return False
        mode = config.get("approval_mode", "single")
        if mode not in ("single", "team"):
            return False
        approvers = config.get("approvers")
        if not isinstance(approvers, list) or any(
            not isinstance(item, dict) for item in approvers
        ):
            return False
        allowed_scopes = set(APPROVER_SCOPES)
        for item in approvers:
            scopes = item.get("scopes", [])
            if not isinstance(scopes, list) or any(
                str(scope) not in allowed_scopes for scope in scopes
            ):
                return False
            roles = item.get("roles", [])
            if not isinstance(roles, list):
                return False
        return True

    def _set_source_mode(self, mode: str) -> None:
        self._source_mode = "form" if mode == "form" else "raw"
        self.form_section.setVisible(self._source_mode == "form")
        self.raw_section.setVisible(self._source_mode == "raw")

    def _set_mode_options(self, selected: str = "single") -> None:
        current = str(selected or "single")
        if current not in ("single", "team"):
            current = "single"
        self.mode_combo.blockSignals(True)
        self.mode_combo.clear()
        self.mode_combo.addItem(tr("approval_config.mode.single"), "single")
        self.mode_combo.addItem(tr("approval_config.mode.team"), "team")
        index = self.mode_combo.findData(current)
        self.mode_combo.setCurrentIndex(index if index >= 0 else 0)
        self.mode_combo.blockSignals(False)

    def _populate_form(self, config: dict[str, Any]) -> None:
        self._syncing_form = True
        try:
            self._set_mode_options(str(config.get("approval_mode") or "single"))
            approvers = config.get("approvers")
            self.approvers_form.set_approvers(
                [item for item in approvers if isinstance(item, dict)]
                if isinstance(approvers, list)
                else []
            )
            self.approvers_form.retranslate()
        finally:
            self._syncing_form = False

    def _draft_config(self) -> dict[str, Any] | None:
        if self._base_config is None or self._source_mode != "form":
            return None
        config = copy.deepcopy(self._base_config)
        config["schema_version"] = config.get("schema_version", 1)
        config["approval_mode"] = str(self.mode_combo.currentData() or "single")
        config["approvers"] = self.approvers_form.approvers()
        return config

    def _on_form_edited(self, *_args: object) -> None:
        if self._syncing_form or self._busy:
            return
        config = self._draft_config()
        if config is None:
            return
        self._preview = None
        self.preview_label.setVisible(False)
        self.preview_label.setText("")
        self.config_edited.emit(config)
        self._update_buttons()

    def _on_edited(self) -> None:
        if self._loading_text:
            return
        if self._preview is not None:
            self._preview = None
            self.preview_label.setVisible(False)
            self.preview_label.setText("")
        self._update_buttons()

    # ── button state ──────────────────────────────────────────────────────
    def _apply_enabled_state(self) -> None:
        enabled = not self._busy
        form_mode = self._source_mode == "form"
        self.editor.setEnabled(enabled)
        self.refresh_button.setEnabled(enabled)
        self.close_button.setEnabled(enabled)
        self.mode_combo.setEnabled(enabled and form_mode)
        self.approvers_form.setEnabled(enabled and form_mode)

    def _update_buttons(self) -> None:
        self.plan_button.setEnabled(not self._busy and bool(self.current_text().strip()))
        self.apply_button.setEnabled(not self._busy and self.preview_ready)
        self.apply_button.setText(
            tr("approval_config.applying")
            if self._busy and self._busy_key == "approval_config.applying"
            else tr("approval_config.apply")
        )
        self.plan_button.setText(
            tr("approval_config.planning")
            if self._busy and self._busy_key == "approval_config.planning"
            else tr("approval_config.plan")
        )

    def _try_plan(self) -> None:
        if self._busy or not self.current_text().strip():
            return
        self.plan_requested.emit(self.current_text())

    def _try_apply(self) -> None:
        if self._busy or not self.preview_ready:
            return
        self.apply_requested.emit()

    def _update_current_label(self) -> None:
        payload = self._loaded
        if not payload:
            self.current_label.setText("")
            return
        if payload.get("missing"):
            self.current_label.setText(tr("approval_config.missing"))
            return
        status = str(payload.get("status") or "")
        if status == "invalid" or not payload.get("valid", False):
            errors = payload.get("errors") if isinstance(payload.get("errors"), list) else []
            self.current_label.setText(
                tr("approval_config.invalid", errors="; ".join(str(item) for item in errors) or "-")
            )
        else:
            self.current_label.setText(
                tr("approval_config.valid", digest=str(payload.get("digest") or "-"))
            )

    def _update_preview_text(self) -> None:
        payload = self._preview or {}
        if payload.get("unchanged"):
            self.preview_label.setText(tr("approval_config.preview_unchanged"))
            return
        actions = payload.get("actions") if isinstance(payload.get("actions"), list) else []
        action = actions[0] if actions and isinstance(actions[0], dict) else {}
        text = tr(
            "approval_config.preview",
            plan_id=str(payload.get("plan_id") or "-"),
            kind=str(action.get("kind") or "-"),
            target=str(action.get("target") or "-"),
            digest=str(payload.get("digest") or "-"),
        )
        warnings = payload.get("warnings") if isinstance(payload.get("warnings"), list) else []
        warning_texts = [
            str(item.get("message") or "") if isinstance(item, dict) else str(item)
            for item in warnings
        ]
        warning_texts = [item for item in warning_texts if item]
        if warning_texts:
            text = f"{text}\n{tr('approval_config.warnings', warnings='; '.join(warning_texts))}"
        self.preview_label.setText(text)

    def retranslate(self, *_args: object) -> None:
        self.setWindowTitle(tr("approval_config.title"))
        self.heading_label.setText(tr("approval_config.title"))
        subtitle = tr("approval_config.subtitle")
        self.subtitle_label.setText(
            f"{self._project_name} · {subtitle}" if self._project_name else subtitle
        )
        self.refresh_button.setToolTip(tr("maintenance.refresh"))
        self.refresh_button.setAccessibleName(tr("maintenance.refresh"))
        self.editor_label.setText(tr("approval_config.editor_label"))
        self.mode_label.setText(tr("approval_config.mode_label"))
        self.approvers_title_label.setText(tr("approval_config.approvers_title"))
        self.approvers_hint_label.setText(tr("approval_config.approvers_hint"))
        self.raw_hint_label.setText(tr("approval_config.raw_mode_hint"))
        self.approvers_form.retranslate()
        if self.mode_combo.count() == 0:
            self._set_mode_options("single")
        else:
            self._set_mode_options(str(self.mode_combo.currentData() or "single"))
        self.cancel_button.setText(tr("common.cancel"))
        self.close_button.setText(tr("common.close"))
        self._update_buttons()
        if self._busy:
            self.progress_label.setText(tr(self._busy_key))
        if self._loaded:
            self._update_current_label()
        if self._preview is not None:
            self._update_preview_text()


__all__ = ["ApprovalConfigDialog"]
