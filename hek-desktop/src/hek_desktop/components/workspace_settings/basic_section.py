"""Basic info section of the workspace settings dialog."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from ...i18n import language_manager, tr
from ...theme import M3
from ...ui.style import (
    add_clear_action,
    make_button,
    make_icon_button,
    make_label,
    set_label_color,
)
from ...ui.time_format import format_display_time
from ...services.workspace_service import Workspace

_REASON_KEYS: dict[str, str] = {
    "incomplete-input": "workspace_settings.binding_reason_incomplete-input",
    "core-unavailable": "workspace_settings.binding_reason_core-unavailable",
    "no-members": "workspace_settings.binding_reason_no-members",
    "primary-missing": "workspace_settings.binding_reason_primary-missing",
    "primary-duplicate": "workspace_settings.binding_reason_primary-duplicate",
}


def binding_status_text(binding: dict[str, Any] | None) -> tuple[str, bool]:
    """Return (localized text, is_problem) for a binding sync result."""
    payload = binding if isinstance(binding, dict) else {}
    status = str(payload.get("status") or "")
    if status == "ok":
        primary = str(payload.get("primary_path") or "")
        units = payload.get("unit_ids")
        if primary and isinstance(units, list) and units:
            return (
                tr(
                    "workspace_settings.binding_status_ok",
                    primary=primary,
                    count=len(units),
                ),
                False,
            )
        return tr("workspace_settings.binding_status_ok_generic"), False
    if status == "skipped":
        reason = str(payload.get("reason") or "")
        key = _REASON_KEYS.get(reason, "workspace_settings.binding_reason_unknown")
        return (
            tr("workspace_settings.binding_skipped", reason=tr(key, reason=reason)),
            True,
        )
    error = str(payload.get("error") or tr("common.unknown_error"))
    return tr("workspace_settings.binding_error", error=error), True


class BasicInfoSection(QWidget):
    """Editable workspace name/owner/path plus read-only identifiers and binding status."""

    save_requested = Signal(str, str)
    resync_requested = Signal()
    path_relocate_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.workspace_id = ""
        self.created_at = ""
        self.current_path = ""
        self._busy = False
        self._server_error: str | None = None
        self._info_message: str | None = None
        self._binding: dict[str, Any] = {}
        self._binding_error = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        # ── editable fields card ──────────────────────────────────────────
        edit_card = QFrame(self)
        edit_card.setObjectName("card")
        edit_layout = QVBoxLayout(edit_card)
        edit_layout.setContentsMargins(20, 18, 20, 18)
        edit_layout.setSpacing(10)
        self.edit_title = make_label("", "title_medium", parent=edit_card)
        edit_layout.addWidget(self.edit_title)

        self.name_label = make_label("", "body_small", color=M3["on_surface_variant"], parent=edit_card)
        edit_layout.addWidget(self.name_label)
        self.name_field = QLineEdit(edit_card)
        self.name_clear_action = add_clear_action(self.name_field, "")
        edit_layout.addWidget(self.name_field)

        self.owner_label = make_label("", "body_small", color=M3["on_surface_variant"], parent=edit_card)
        edit_layout.addWidget(self.owner_label)
        self.owner_field = QLineEdit(edit_card)
        self.owner_clear_action = add_clear_action(self.owner_field, "")
        edit_layout.addWidget(self.owner_field)

        save_row = QHBoxLayout()
        save_row.setContentsMargins(0, 0, 0, 0)
        self.message_label = make_label("", "body_small", parent=edit_card, wrap=True)
        self.message_label.setVisible(False)
        save_row.addWidget(self.message_label, 1, Qt.AlignmentFlag.AlignVCenter)
        self.save_button = make_button(
            "", "primary", self._emit_save, parent=edit_card, object_name="workspaceSettingsSaveButton"
        )
        save_row.addWidget(self.save_button, 0, Qt.AlignmentFlag.AlignVCenter)
        edit_layout.addLayout(save_row)
        layout.addWidget(edit_card)

        # ── read-only info card ───────────────────────────────────────────
        info_card = QFrame(self)
        info_card.setObjectName("card")
        info_layout = QVBoxLayout(info_card)
        info_layout.setContentsMargins(20, 18, 20, 18)
        info_layout.setSpacing(8)
        self.info_title = make_label("", "title_medium", parent=info_card)
        info_layout.addWidget(self.info_title)

        id_row = QHBoxLayout()
        id_row.setSpacing(8)
        self.id_caption = make_label("", "body_small", color=M3["on_surface_variant"], parent=info_card)
        id_row.addWidget(self.id_caption)
        self.id_value = make_label("-", "body_medium", parent=info_card)
        self.id_value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        id_row.addWidget(self.id_value, 1)
        self.copy_id_button = make_icon_button(
            "content_copy", "", self._copy_id, parent=info_card, object_name="workspaceSettingsCopyId"
        )
        id_row.addWidget(self.copy_id_button)
        info_layout.addLayout(id_row)

        created_row = QHBoxLayout()
        created_row.setSpacing(8)
        self.created_caption = make_label("", "body_small", color=M3["on_surface_variant"], parent=info_card)
        created_row.addWidget(self.created_caption)
        self.created_value = make_label("-", "body_medium", parent=info_card)
        self.created_value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        created_row.addWidget(self.created_value, 1)
        info_layout.addLayout(created_row)

        path_row = QHBoxLayout()
        path_row.setSpacing(8)
        self.path_caption = make_label("", "body_small", color=M3["on_surface_variant"], parent=info_card)
        path_row.addWidget(self.path_caption)
        self.path_value = make_label("-", "body_medium", parent=info_card, wrap=True)
        self.path_value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        path_row.addWidget(self.path_value, 1)
        self.copy_path_button = make_icon_button(
            "content_copy", "", self._copy_path, parent=info_card, object_name="workspaceSettingsCopyPath"
        )
        path_row.addWidget(self.copy_path_button)
        self.open_path_button = make_icon_button(
            "folder_open", "", self._open_path, parent=info_card, object_name="workspaceSettingsOpenPath"
        )
        path_row.addWidget(self.open_path_button)
        info_layout.addLayout(path_row)

        binding_row = QHBoxLayout()
        binding_row.setSpacing(8)
        self.binding_title = make_label("", "body_small", color=M3["on_surface_variant"], parent=info_card)
        binding_row.addWidget(self.binding_title)
        self.binding_label = make_label("", "body_medium", parent=info_card, wrap=True)
        binding_row.addWidget(self.binding_label, 1)
        self.resync_button = make_button(
            "", "tonal", self.resync_requested.emit, parent=info_card, object_name="workspaceSettingsResyncButton"
        )
        binding_row.addWidget(self.resync_button)
        info_layout.addLayout(binding_row)
        layout.addWidget(info_card)

        # ── relocate path card ────────────────────────────────────────────
        path_card = QFrame(self)
        path_card.setObjectName("card")
        path_layout = QVBoxLayout(path_card)
        path_layout.setContentsMargins(20, 18, 20, 18)
        path_layout.setSpacing(8)
        self.path_title = make_label("", "title_medium", parent=path_card)
        path_layout.addWidget(self.path_title)
        self.path_hint = make_label("", "body_small", color=M3["on_surface_variant"], parent=path_card, wrap=True)
        path_layout.addWidget(self.path_hint)
        relocate_row = QHBoxLayout()
        relocate_row.setSpacing(8)
        self.path_field = QLineEdit(path_card)
        self.path_clear_action = add_clear_action(self.path_field, "")
        relocate_row.addWidget(self.path_field, 1)
        self.browse_button = make_icon_button(
            "folder_open", "", self._choose_directory, parent=path_card, object_name="workspaceSettingsBrowsePath"
        )
        relocate_row.addWidget(self.browse_button)
        self.relocate_button = make_button(
            "", "outlined", self._emit_relocate, parent=path_card, object_name="workspaceSettingsRelocateButton"
        )
        relocate_row.addWidget(self.relocate_button)
        path_layout.addLayout(relocate_row)
        layout.addWidget(path_card)
        layout.addStretch(1)

        language_manager.language_changed.connect(self.retranslate)
        self.retranslate()

    # ── state ─────────────────────────────────────────────────────────────
    @property
    def busy(self) -> bool:
        return self._busy

    def set_snapshot(self, workspace: Workspace, binding: dict[str, Any] | None) -> None:
        self.workspace_id = workspace.workspace_id
        self.created_at = workspace.created_at
        self.current_path = workspace.path
        self.name_field.setText(workspace.name)
        self.owner_field.setText(workspace.owner)
        self.id_value.setText(workspace.workspace_id or "-")
        self.created_value.setText(format_display_time(workspace.created_at))
        self.path_value.setText(workspace.path or "-")
        self.path_value.setToolTip(workspace.path or "")
        self.path_field.setText(workspace.path or "")
        self._server_error = None
        self._info_message = None
        self.set_binding(binding)
        self._sync_message()

    def set_binding(self, binding: dict[str, Any] | None) -> None:
        self._binding = dict(binding or {})
        text, is_problem = binding_status_text(self._binding)
        self._binding_error = is_problem
        self.binding_label.setText(text)
        set_label_color(self.binding_label, M3["error"] if is_problem else M3["on_surface_variant"])

    def set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        for widget in (
            self.name_field,
            self.owner_field,
            self.save_button,
            self.resync_button,
            self.path_field,
            self.browse_button,
            self.relocate_button,
            self.copy_id_button,
            self.copy_path_button,
            self.open_path_button,
        ):
            widget.setEnabled(not self._busy)

    def set_error(self, message: str) -> None:
        self._server_error = message
        self._info_message = None
        self._sync_message()

    def set_message(self, message: str) -> None:
        self._info_message = message
        self._server_error = None
        self._sync_message()

    def clear_message(self) -> None:
        self._server_error = None
        self._info_message = None
        self._sync_message()

    def _sync_message(self) -> None:
        text = self._server_error or self._info_message or ""
        error = bool(self._server_error)
        self.message_label.setText(text)
        self.message_label.setVisible(bool(text))
        set_label_color(self.message_label, M3["error"] if error else M3["on_surface_variant"])

    # ── actions ───────────────────────────────────────────────────────────
    def _emit_save(self) -> None:
        if self._busy:
            return
        self.clear_message()
        self.save_requested.emit(
            self.name_field.text().strip(), self.owner_field.text().strip()
        )

    def _emit_relocate(self) -> None:
        if self._busy:
            return
        self.clear_message()
        self.path_relocate_requested.emit(self.path_field.text().strip())

    def _choose_directory(self) -> None:
        start = self.path_field.text().strip() or self.current_path
        chosen = QFileDialog.getExistingDirectory(self, tr("workspace_settings.path_browse_title"), start)
        if chosen:
            self.path_field.setText(chosen)

    def _copy_id(self) -> None:
        clipboard = QApplication.clipboard()
        if clipboard is not None and self.workspace_id:
            clipboard.setText(self.workspace_id)
            self.set_message(tr("workspace_settings.copied"))

    def _copy_path(self) -> None:
        clipboard = QApplication.clipboard()
        if clipboard is not None and self.current_path:
            clipboard.setText(self.current_path)
            self.set_message(tr("workspace_settings.copied"))

    def _open_path(self) -> None:
        if not self.current_path:
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(self.current_path)):
            self.set_error(tr("workspace_settings.open_failed", error=self.current_path))

    # ── i18n ──────────────────────────────────────────────────────────────
    def retranslate(self, *_args: object) -> None:
        self.edit_title.setText(tr("workspace_settings.basic_title"))
        self.name_label.setText(tr("workspace_settings.basic_field_name"))
        self.name_field.setPlaceholderText(tr("workspace_settings.name_placeholder"))
        self.name_field.setAccessibleName(tr("workspace_settings.basic_field_name"))
        self.name_clear_action.setToolTip(tr("create.clear_tooltip"))
        self.owner_label.setText(tr("workspace_settings.basic_field_owner"))
        self.owner_field.setAccessibleName(tr("workspace_settings.basic_field_owner"))
        self.owner_clear_action.setToolTip(tr("create.clear_tooltip"))
        self.save_button.setText(tr("workspace_settings.save"))
        self.info_title.setText(tr("workspace_settings.info_title"))
        self.id_caption.setText(tr("workspace_settings.basic_id"))
        self.created_caption.setText(tr("workspace_settings.basic_created"))
        self.path_caption.setText(tr("workspace_settings.basic_path"))
        self.copy_id_button.setToolTip(tr("workspace_settings.copy_id"))
        self.copy_id_button.setAccessibleName(tr("workspace_settings.copy_id"))
        self.copy_path_button.setToolTip(tr("workspace_settings.copy_path"))
        self.copy_path_button.setAccessibleName(tr("workspace_settings.copy_path"))
        self.open_path_button.setToolTip(tr("workspace_settings.open_folder"))
        self.open_path_button.setAccessibleName(tr("workspace_settings.open_folder"))
        self.binding_title.setText(tr("workspace_settings.binding_title"))
        self.resync_button.setText(tr("workspace_settings.binding_resync"))
        self.path_title.setText(tr("workspace_settings.path_title"))
        self.path_hint.setText(tr("workspace_settings.path_hint"))
        self.path_field.setPlaceholderText(tr("workspace_settings.path_placeholder"))
        self.path_field.setAccessibleName(tr("workspace_settings.path_label"))
        self.path_clear_action.setToolTip(tr("create.clear_tooltip"))
        self.browse_button.setToolTip(tr("workspace_settings.path_browse"))
        self.browse_button.setAccessibleName(tr("workspace_settings.path_browse"))
        self.relocate_button.setText(tr("workspace_settings.path_change"))
        if self._binding:
            self.set_binding(self._binding)
