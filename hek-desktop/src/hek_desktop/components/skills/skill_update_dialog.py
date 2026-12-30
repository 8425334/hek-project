"""Dialog for reviewing and confirming an explicit Skill update plan."""

from __future__ import annotations

import json
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLineEdit,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from ...i18n import language_manager, tr
from ...theme import M3
from ...ui import metrics
from ...ui.style import apply_style, make_button, make_label, set_label_color
from ...ui.widgets import MaterialComboBox


class SkillUpdateDialog(QDialog):
    preview_requested = Signal(dict)
    confirm_requested = Signal()
    browse_requested = Signal(str)

    def __init__(
        self,
        parent: QWidget | None,
        *,
        skill: str,
        scope: str,
        base_revision: str,
    ) -> None:
        super().__init__(parent)
        self._skill = str(skill or "")
        self._scope = str(scope or "global")
        self._base_revision = str(base_revision or "")
        self._plan: dict[str, Any] | None = None
        self._busy = False
        self.setObjectName("skillUpdateDialog")
        self.setModal(True)
        metrics.min_width(self, 680)
        metrics.min_height(self, 620)
        apply_style(self)
        root = QVBoxLayout(self)
        metrics.margins(root, 20, 18, 20, 16)
        metrics.spacing(root, 8)

        self.heading_label = make_label("", "title_medium", parent=self)
        root.addWidget(self.heading_label)
        self.meta_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        root.addWidget(self.meta_label)

        self.mode_label = make_label("", "label_medium", parent=self)
        root.addWidget(self.mode_label)
        self.mode_combo = MaterialComboBox(self, size="small")
        self.mode_combo.setObjectName("skillUpdateModeCombo")
        self.mode_combo.addItem("", "edit")
        self.mode_combo.addItem("", "replace")
        self.mode_combo.currentIndexChanged.connect(self._sync_mode)
        root.addWidget(self.mode_combo)

        self.source_host = QWidget(self)
        source_layout = QVBoxLayout(self.source_host)
        source_layout.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(source_layout, 4)
        self.source_label = make_label("", "label_medium", parent=self.source_host)
        source_layout.addWidget(self.source_label)
        source_row = QHBoxLayout()
        source_row.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(source_row, 6)
        self.source_edit = QLineEdit(self.source_host)
        self.source_edit.setObjectName("skillUpdateSourceEdit")
        source_row.addWidget(self.source_edit, 1)
        self.browse_file_button = make_button(
            "", "outlined", parent=self.source_host
        )
        self.browse_folder_button = make_button(
            "", "outlined", parent=self.source_host
        )
        self.browse_file_button.clicked.connect(
            lambda: self.browse_requested.emit("file")
        )
        self.browse_folder_button.clicked.connect(
            lambda: self.browse_requested.emit("folder")
        )
        source_row.addWidget(self.browse_file_button)
        source_row.addWidget(self.browse_folder_button)
        source_layout.addLayout(source_row)
        root.addWidget(self.source_host)

        self.edit_host = QWidget(self)
        edit_layout = QVBoxLayout(self.edit_host)
        edit_layout.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(edit_layout, 4)
        self.content_label = make_label("", "label_medium", parent=self.edit_host)
        edit_layout.addWidget(self.content_label)
        self.content_edit = QPlainTextEdit(self.edit_host)
        self.content_edit.setObjectName("skillUpdateContentEdit")
        self.content_edit.setMinimumHeight(metrics.px(180))
        edit_layout.addWidget(self.content_edit)
        self.description_edit = QLineEdit(self.edit_host)
        self.description_edit.setObjectName("skillUpdateDescriptionEdit")
        self.description_edit.setPlaceholderText(tr("skill_update.description"))
        edit_layout.addWidget(self.description_edit)
        self.version_edit = QLineEdit(self.edit_host)
        self.version_edit.setObjectName("skillUpdateVersionEdit")
        self.version_edit.setPlaceholderText(tr("skill_update.version"))
        edit_layout.addWidget(self.version_edit)
        root.addWidget(self.edit_host)

        self.preview_button = make_button(tr("skill_update.preview"), "outlined", parent=self)
        self.preview_button.clicked.connect(self._on_preview)
        root.addWidget(self.preview_button, 0, Qt.AlignmentFlag.AlignLeft)

        self.preview_label = make_label(
            "", "label_medium", parent=self, wrap=True
        )
        root.addWidget(self.preview_label)
        self.preview_view = QPlainTextEdit(self)
        self.preview_view.setObjectName("skillUpdatePreviewView")
        self.preview_view.setReadOnly(True)
        self.preview_view.setMinimumHeight(metrics.px(150))
        root.addWidget(self.preview_view, 1)

        self.status_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        root.addWidget(self.status_label)
        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(actions, 8)
        actions.addStretch(1)
        self.cancel_button = make_button(tr("skill_update.cancel"), "outlined", parent=self)
        self.confirm_button = make_button(tr("skill_update.confirm"), "primary", parent=self)
        self.cancel_button.clicked.connect(self.reject)
        self.confirm_button.clicked.connect(self._on_confirm)
        actions.addWidget(self.cancel_button)
        actions.addWidget(self.confirm_button)
        root.addLayout(actions)
        language_manager.language_changed.connect(self.retranslate)
        self._sync_mode()
        self.retranslate()

    @property
    def skill_name(self) -> str:
        return self._skill

    @property
    def scope(self) -> str:
        return self._scope

    @property
    def base_revision(self) -> str:
        return self._base_revision

    @property
    def plan(self) -> dict[str, Any] | None:
        return dict(self._plan) if isinstance(self._plan, dict) else None

    def mode(self) -> str:
        value = self.mode_combo.currentData()
        return str(value) if isinstance(value, str) and value else "edit"

    def set_edit_content(self, content: str) -> None:
        self.content_edit.setPlainText(str(content or ""))

    def set_source_path(self, path: str) -> None:
        self.source_edit.setText(str(path or ""))

    def _sync_mode(self, *_args: object) -> None:
        is_edit = self.mode() == "edit"
        self.edit_host.setVisible(is_edit)
        self.source_host.setVisible(not is_edit)
        self._plan = None
        self.confirm_button.setEnabled(False)

    def _preview_payload(self) -> dict[str, Any]:
        mode = self.mode()
        payload: dict[str, Any] = {"mode": mode}
        if mode == "edit":
            edit: dict[str, Any] = {"content": self.content_edit.toPlainText()}
            description = self.description_edit.text().strip()
            if description:
                edit["description"] = description
            version = self.version_edit.text().strip()
            if version:
                edit["version"] = version
            payload["edit"] = edit
        else:
            payload["source"] = self.source_edit.text().strip()
        return payload

    def _on_preview(self) -> None:
        if self._busy:
            return
        self._plan = None
        self.confirm_button.setEnabled(False)
        self.set_error("")
        self.set_busy(True, key="skill_update.previewing")
        self.preview_requested.emit(self._preview_payload())

    def _on_confirm(self) -> None:
        if self._busy:
            return
        if not isinstance(self._plan, dict) or not self._plan.get("plan_id"):
            self.set_error(tr("skill_update.need_preview"))
            return
        self.set_busy(True, key="skill_update.applying")
        self.confirm_requested.emit()

    def _format_plan(self, plan: dict[str, Any]) -> str:
        lines: list[str] = []
        lines.append(f"{tr('skill_update.mode')}: {plan.get('mode', '')}")
        lines.append(f"{tr('skill_update.base_revision', revision=str(plan.get('base_revision') or ''))}")
        new_revision = str(plan.get("new_revision") or "")
        if new_revision:
            lines.append(f"{tr('skill_update.base_revision', revision=new_revision)}")
        changes = plan.get("changes") if isinstance(plan.get("changes"), dict) else {}
        for key in ("added", "modified", "deleted"):
            items = changes.get(key) if isinstance(changes.get(key), list) else []
            lines.append(f"{key}: {', '.join(str(item) for item in items) or '-'}")
        lines.append(f"unchanged: {changes.get('unchanged_count', 0)}")
        risk_summary = plan.get("risk_summary")
        if isinstance(risk_summary, dict) and risk_summary:
            lines.append("")
            lines.append(tr("workspace.chat.skill_draft_risk_title"))
            lines.append(json.dumps(risk_summary, ensure_ascii=False, indent=2))
        diagnostics = plan.get("diagnostics") if isinstance(plan.get("diagnostics"), list) else []
        if diagnostics:
            lines.append("")
            lines.append(tr("workspace.chat.skill_draft_diagnostics"))
            for item in diagnostics:
                if isinstance(item, dict):
                    lines.append(f"[{item.get('code', '')}] {item.get('message', '')}")
                else:
                    lines.append(str(item))
        return "\n".join(lines)

    def set_plan(self, plan: dict[str, Any]) -> None:
        self._busy = False
        self._plan = dict(plan) if isinstance(plan, dict) else None
        status = str((self._plan or {}).get("status") or "")
        valid = status == "preview" and bool((self._plan or {}).get("plan_id"))
        if valid and isinstance(self._plan, dict):
            self.preview_view.setPlainText(self._format_plan(self._plan))
            self.status_label.setText("")
            self.status_label.setVisible(False)
        else:
            self.preview_view.setPlainText("")
            self.set_error(_plan_error(self._plan))
        self.confirm_button.setEnabled(valid)
        self.preview_button.setEnabled(True)
        self.cancel_button.setEnabled(True)
        self.mode_combo.setEnabled(True)

    def set_error(self, message: str) -> None:
        text = str(message or "")
        self.status_label.setText(text)
        set_label_color(self.status_label, M3["error"] if text else M3["on_surface_variant"])
        self.status_label.setVisible(bool(text))

    def set_busy(self, busy: bool, *, key: str = "") -> None:
        self._busy = bool(busy)
        for widget in (
            self.preview_button,
            self.confirm_button,
            self.cancel_button,
            self.mode_combo,
            self.browse_file_button,
            self.browse_folder_button,
        ):
            widget.setEnabled(not self._busy)
        if self._busy and key:
            self.status_label.setText(tr(key))
            set_label_color(self.status_label, M3["on_surface_variant"])
            self.status_label.setVisible(True)
        if not self._busy:
            self.confirm_button.setEnabled(
                isinstance(self._plan, dict)
                and self._plan.get("status") == "preview"
                and bool(self._plan.get("plan_id"))
            )

    def retranslate(self, *_args: object) -> None:
        self.setWindowTitle(tr("skill_update.title"))
        self.heading_label.setText(tr("skill_update.title"))
        self.meta_label.setText(
            f"{tr('skill_update.skill', name=self._skill)} · "
            f"{tr('skill_update.base_revision', revision=self._base_revision)}"
        )
        self.mode_label.setText(tr("skill_update.mode"))
        self.mode_combo.setItemText(0, tr("skill_update.mode_edit"))
        self.mode_combo.setItemText(1, tr("skill_update.mode_replace"))
        self.source_label.setText(tr("skill_update.source"))
        self.browse_file_button.setText(tr("skill_update.browse_file"))
        self.browse_folder_button.setText(tr("skill_update.browse_folder"))
        self.content_label.setText(tr("skill_update.content"))
        self.description_edit.setPlaceholderText(tr("skill_update.description"))
        self.version_edit.setPlaceholderText(tr("skill_update.version"))
        self.preview_button.setText(tr("skill_update.preview"))
        self.preview_label.setText(tr("skill_update.preview_title"))
        self.cancel_button.setText(tr("skill_update.cancel"))
        self.confirm_button.setText(tr("skill_update.confirm"))
        if isinstance(self._plan, dict) and self._plan.get("status") == "preview":
            self.preview_view.setPlainText(self._format_plan(self._plan))


def _plan_error(payload: object) -> str:
    if isinstance(payload, dict):
        errors = payload.get("errors")
        if isinstance(errors, list) and errors:
            return str(errors[0])
        if payload.get("error_code"):
            return str(payload.get("error_code"))
        diagnostics = payload.get("diagnostics")
        if isinstance(diagnostics, list):
            for item in diagnostics:
                if isinstance(item, dict) and item.get("message"):
                    return str(item["message"])
    if payload is not None and str(payload):
        return str(payload)
    return tr("common.unknown_error")


__all__ = ["SkillUpdateDialog"]
