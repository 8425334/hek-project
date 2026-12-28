"""Member repositories section of the workspace settings dialog."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...i18n import language_manager, tr
from ...services.workspace_settings_service import MemberInfo
from ...theme import M3
from ...ui.style import make_button, make_label, set_label_color
from ...ui.widgets import MaterialComboBox


class MembersSection(QWidget):
    """Read-only member list plus intent signals for add/remove/set primary."""

    add_requested = Signal()
    remove_requested = Signal(str, str)
    set_primary_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._members: list[MemberInfo] = []
        self._busy = False
        self._server_error: str | None = None
        self._info_message: str | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        card = QFrame(self)
        card.setObjectName("card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(20, 18, 20, 18)
        card_layout.setSpacing(10)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        self.title_label = make_label("", "title_medium", parent=card)
        header.addWidget(self.title_label, 1)
        self.add_button = make_button(
            "", "tonal", self.add_requested.emit, parent=card, object_name="workspaceSettingsAddMemberButton"
        )
        header.addWidget(self.add_button)
        card_layout.addLayout(header)

        self.hint_label = make_label("", "body_small", color=M3["on_surface_variant"], parent=card, wrap=True)
        card_layout.addWidget(self.hint_label)

        self.member_list = QListWidget(card)
        self.member_list.setObjectName("workspaceMemberList")
        self.member_list.setFrameShape(QFrame.Shape.NoFrame)
        self.member_list.setMinimumHeight(160)
        self.member_list.currentRowChanged.connect(self._sync_selection)
        card_layout.addWidget(self.member_list, 1)

        replacement_row = QHBoxLayout()
        replacement_row.setSpacing(8)
        self.replacement_label = make_label("", "body_small", color=M3["on_surface_variant"], parent=card)
        replacement_row.addWidget(self.replacement_label)
        self.replacement_combo = MaterialComboBox(card, size="small")
        self.replacement_combo.setObjectName("workspaceSettingsReplacementCombo")
        self.replacement_combo.setMinimumWidth(220)
        replacement_row.addWidget(self.replacement_combo)
        replacement_row.addStretch(1)
        card_layout.addLayout(replacement_row)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.selection_hint = make_label("", "body_small", color=M3["on_surface_variant"], parent=card, wrap=True)
        actions.addWidget(self.selection_hint, 1)
        self.primary_button = make_button(
            "", "outlined", self._emit_set_primary, parent=card, object_name="workspaceSettingsSetPrimaryButton"
        )
        actions.addWidget(self.primary_button)
        self.remove_button = make_button(
            "", "danger", self._emit_remove, parent=card, object_name="workspaceSettingsRemoveMemberButton"
        )
        actions.addWidget(self.remove_button)
        card_layout.addLayout(actions)

        self.message_label = make_label("", "body_small", parent=card, wrap=True)
        self.message_label.setVisible(False)
        card_layout.addWidget(self.message_label)

        layout.addWidget(card)
        layout.addStretch(1)

        language_manager.language_changed.connect(self.retranslate)
        self.retranslate()

    # ── state ─────────────────────────────────────────────────────────────
    @property
    def busy(self) -> bool:
        return self._busy

    @property
    def members(self) -> list[MemberInfo]:
        return list(self._members)

    def set_members(self, members: list[MemberInfo]) -> None:
        selected = self.selected_member()
        selected_unit = selected.unit_id or selected.path if selected is not None else ""
        self._members = list(members)
        self.member_list.blockSignals(True)
        self.member_list.clear()
        for member in self._members:
            item = QListWidgetItem(self._item_text(member))
            item.setToolTip(f"{member.path}\n{self._item_text(member)}")
            item.setData(Qt.ItemDataRole.UserRole, member.unit_id or member.path)
            self.member_list.addItem(item)
        self.member_list.blockSignals(False)
        if selected_unit:
            for row in range(self.member_list.count()):
                item = self.member_list.item(row)
                if item is not None and str(item.data(Qt.ItemDataRole.UserRole)) == selected_unit:
                    self.member_list.setCurrentRow(row)
                    break
        if self.member_list.currentRow() < 0 and self._members:
            self.member_list.setCurrentRow(0)
        self._server_error = None
        self._info_message = None
        self._sync_message()
        self._sync_selection()

    def set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        self.add_button.setEnabled(not self._busy)
        self._sync_selection()

    def set_error(self, message: str) -> None:
        self._server_error = message
        self._info_message = None
        self._sync_message()

    def set_message(self, message: str) -> None:
        self._info_message = message
        self._server_error = None
        self._sync_message()

    def _sync_message(self) -> None:
        text = self._server_error or self._info_message or ""
        error = bool(self._server_error)
        self.message_label.setText(text)
        self.message_label.setVisible(bool(text))
        set_label_color(self.message_label, M3["error"] if error else M3["on_surface_variant"])

    def selected_member(self) -> MemberInfo | None:
        row = self.member_list.currentRow()
        if 0 <= row < len(self._members):
            return self._members[row]
        return None

    def _emit_set_primary(self) -> None:
        if self._busy:
            return
        member = self.selected_member()
        if member is None or not member.unit_id or member.is_primary:
            return
        self.set_primary_requested.emit(member.unit_id)

    def _emit_remove(self) -> None:
        if self._busy:
            return
        member = self.selected_member()
        if member is None or not member.unit_id:
            return
        new_primary = ""
        if member.is_primary and len(self._members) > 1:
            new_primary = str(self.replacement_combo.currentData() or "")
            if not new_primary:
                self.set_error(tr("workspace_settings.members_remove_primary_hint"))
                return
        self.remove_requested.emit(member.unit_id, new_primary)

    def _sync_selection(self, *_args: object) -> None:
        member = self.selected_member()
        has_member = member is not None
        has_unit = bool(member is not None and member.unit_id)
        needs_replacement = bool(has_unit and member is not None and member.is_primary and len(self._members) > 1)
        self.replacement_combo.blockSignals(True)
        self.replacement_combo.clear()
        if needs_replacement and member is not None:
            for other in self._members:
                if other is member or not other.unit_id:
                    continue
                label = f"{other.name} ({other.unit_id})"
                self.replacement_combo.addItem(label, other.unit_id)
        self.replacement_combo.blockSignals(False)
        self.replacement_label.setVisible(needs_replacement)
        self.replacement_combo.setVisible(needs_replacement)
        self.remove_button.setEnabled(not self._busy and has_unit)
        self.primary_button.setEnabled(
            not self._busy and has_unit and member is not None and not member.is_primary
        )
        if not has_member:
            self.selection_hint.setText(tr("workspace_settings.members_empty"))
        elif not has_unit:
            self.selection_hint.setText(tr("workspace_settings.members_no_unit_id"))
        elif needs_replacement:
            self.selection_hint.setText(tr("workspace_settings.members_remove_primary_hint"))
        else:
            self.selection_hint.setText("")

    def _item_text(self, member: MemberInfo) -> str:
        unit = member.unit_id or tr("workspace_settings.members_no_unit_id")
        primary = tr("workspace_settings.members_primary_badge") if member.is_primary else "-"
        if member.hek_version:
            status = tr("workspace_settings.members_initialized", version=member.hek_version)
        else:
            status = tr("workspace_settings.members_uninitialized")
        return f"{member.name} · {member.path} · {unit} · {primary} · {status}"

    # ── i18n ──────────────────────────────────────────────────────────────
    def retranslate(self, *_args: object) -> None:
        self.title_label.setText(tr("workspace_settings.section_members"))
        self.add_button.setText(tr("workspace_settings.members_add"))
        self.hint_label.setText(tr("workspace_settings.members_hint"))
        self.replacement_label.setText(tr("workspace_settings.members_replacement"))
        self.primary_button.setText(tr("workspace_settings.members_set_primary"))
        self.remove_button.setText(tr("workspace_settings.members_remove"))
        self.member_list.blockSignals(True)
        for row, member in enumerate(self._members):
            item = self.member_list.item(row)
            if item is not None:
                text = self._item_text(member)
                item.setText(text)
                item.setToolTip(f"{member.path}\n{text}")
        self.member_list.blockSignals(False)
        self._sync_selection()
