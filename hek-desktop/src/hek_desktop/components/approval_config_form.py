"""Editable form widgets for approval.yaml approvers."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..i18n import tr
from ..theme import M3
from ..ui.style import make_button, make_card, make_label

APPROVER_SCOPES = (
    "design",
    "coordinator",
    "gate_config",
    "fitness_change",
    "production",
)
_KNOWN_KEYS = {"id", "name", "email", "roles", "scopes", "enabled"}


def split_values(text: str) -> list[str]:
    normalized = str(text or "").replace("，", ",").replace("；", ",").replace(";", ",")
    values: list[str] = []
    for chunk in normalized.split(","):
        item = chunk.strip()
        if item and item not in values:
            values.append(item)
    return values


class ApprovalApproverForm(QFrame):
    """One approver form card with labeled fields and scope checkboxes."""

    changed = Signal()
    remove_requested = Signal(object)

    def __init__(
        self,
        approver: dict[str, Any] | None = None,
        *,
        index: int = 1,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("approvalApproverCard")
        self._index = index
        self._extras: dict[str, Any] = {}
        self._updating = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        self.title_label = make_label("", "title_small", parent=self)
        header.addWidget(self.title_label)
        header.addStretch(1)
        self.enabled_check = QCheckBox(self)
        self.enabled_check.setObjectName("approvalConfigEnabled")
        self.enabled_check.toggled.connect(self._on_changed)
        header.addWidget(self.enabled_check)
        self.remove_button = make_button(
            "",
            "ghost",
            lambda: self.remove_requested.emit(self),
            parent=self,
            object_name="approvalConfigRemoveApprover",
        )
        header.addWidget(self.remove_button)
        layout.addLayout(header)

        body = make_card(self)
        self._body_card = body
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(12, 10, 12, 10)
        body_layout.setSpacing(8)

        self.id_edit = self._field_row(
            body_layout, "approval_config.field.id", object_name="approvalConfigId"
        )
        self.name_edit = self._field_row(
            body_layout, "approval_config.field.name", object_name="approvalConfigName"
        )
        self.email_edit = self._field_row(
            body_layout, "approval_config.field.email", object_name="approvalConfigEmail"
        )
        self.roles_label, self.roles_edit = self._add_field_row(
            body_layout, "approval_config.field.roles"
        )
        self.roles_edit.setObjectName("approvalConfigRoles")
        self.scopes_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=body
        )
        body_layout.addWidget(self.scopes_label)
        self.scopes_row = QHBoxLayout()
        self.scopes_row.setContentsMargins(0, 0, 0, 0)
        self.scopes_row.setSpacing(12)
        self.scope_checks: dict[str, QCheckBox] = {}
        for scope in APPROVER_SCOPES:
            check = QCheckBox(self)
            check.setObjectName(f"approvalConfigScope_{scope}")
            check.toggled.connect(self._on_changed)
            self.scope_checks[scope] = check
            self.scopes_row.addWidget(check)
        self.scopes_row.addStretch(1)
        body_layout.addLayout(self.scopes_row)
        layout.addWidget(body)

        for edit in (self.id_edit, self.name_edit, self.email_edit, self.roles_edit):
            edit.textChanged.connect(self._on_changed)
        self.set_approver(approver or {}, emit=False)
        self.retranslate()

    # ── public API ────────────────────────────────────────────────────────
    def set_index(self, index: int) -> None:
        self._index = max(1, int(index))
        self.retranslate()

    def set_approver(self, approver: dict[str, Any], *, emit: bool = False) -> None:
        self._updating = True
        try:
            self._extras = {
                key: value
                for key, value in approver.items()
                if key not in _KNOWN_KEYS
            }
            self.enabled_check.setChecked(bool(approver.get("enabled", True)))
            self.id_edit.setText(str(approver.get("id") or ""))
            self.name_edit.setText(str(approver.get("name") or ""))
            self.email_edit.setText(str(approver.get("email") or ""))
            roles = approver.get("roles")
            self.roles_edit.setText(
                ", ".join(str(item) for item in roles)
                if isinstance(roles, list)
                else str(roles or "")
            )
            scopes = approver.get("scopes")
            selected = (
                {str(item) for item in scopes}
                if isinstance(scopes, list)
                else {item.strip() for item in str(scopes or "").split(",") if item.strip()}
            )
            for name, check in self.scope_checks.items():
                check.setChecked(name in selected)
        finally:
            self._updating = False
        if emit:
            self.changed.emit()

    def approver(self) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "id": self.id_edit.text().strip(),
            "name": self.name_edit.text().strip(),
        }
        email = self.email_edit.text().strip()
        if email:
            entry["email"] = email
        entry["roles"] = split_values(self.roles_edit.text())
        entry["scopes"] = [
            name for name in APPROVER_SCOPES if self.scope_checks[name].isChecked()
        ]
        entry["enabled"] = self.enabled_check.isChecked()
        for key, value in self._extras.items():
            if key not in _KNOWN_KEYS and key not in entry:
                entry[key] = value
        return entry

    def set_editable(self, editable: bool) -> None:
        enabled = bool(editable)
        self.setEnabled(enabled)

    def retranslate(self, *_args: object) -> None:
        self.title_label.setText(
            tr("approval_config.approver_card_title", index=self._index)
        )
        self.enabled_check.setText(tr("approval_config.field.enabled"))
        self.remove_button.setText(tr("approval_config.remove_approver"))
        self.id_label.setText(tr("approval_config.field.id"))
        self.name_label.setText(tr("approval_config.field.name"))
        self.email_label.setText(tr("approval_config.field.email"))
        self.roles_label.setText(tr("approval_config.field.roles"))
        self.roles_edit.setPlaceholderText(tr("approval_config.field.roles_placeholder"))
        self.scopes_label.setText(tr("approval_config.field.scopes"))
        for scope, check in self.scope_checks.items():
            check.setText(tr(f"approval_config.scope.{scope}"))
            check.setToolTip(scope)

    # ── internals ─────────────────────────────────────────────────────────
    def _add_field_row(
        self, layout: QVBoxLayout, key: str
    ) -> tuple[Any, QLineEdit]:
        label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self._body_card
        )
        edit = QLineEdit(self._body_card)
        layout.addWidget(label)
        layout.addWidget(edit)
        return label, edit

    def _field_row(
        self, layout: QVBoxLayout, key: str, *, object_name: str
    ) -> QLineEdit:
        label, edit = self._add_field_row(layout, key)
        label.setObjectName(f"{object_name}Label")
        edit.setObjectName(object_name)
        setattr(self, f"{object_name.split('approvalConfig')[1].lower()}_label", label)
        return edit

    def _on_changed(self, *_args: object) -> None:
        if not self._updating:
            self.changed.emit()


class ApprovalApproversForm(QWidget):
    """Scrollable list of approver form cards plus add/remove actions."""

    changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._updating = False
        self._cards: list[ApprovalApproverForm] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.empty_label = make_label(
            "",
            "body_small",
            color=M3["on_surface_variant"],
            parent=self,
            wrap=True,
        )
        layout.addWidget(self.empty_label)
        self.scroll = QScrollArea(self)
        self.scroll.setObjectName("approvalApproversScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.container = QWidget(self.scroll)
        self.cards_layout = QVBoxLayout(self.container)
        self.cards_layout.setContentsMargins(0, 0, 0, 0)
        self.cards_layout.setSpacing(8)
        self.cards_layout.addStretch(1)
        self.scroll.setWidget(self.container)
        layout.addWidget(self.scroll, 1)
        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        self.add_button = make_button(
            "",
            "tonal",
            self.add_approver,
            parent=self,
            object_name="approvalConfigAddApprover",
        )
        actions.addWidget(self.add_button)
        actions.addStretch(1)
        layout.addLayout(actions)
        self.retranslate()
        self._update_empty_state()

    # ── public API ────────────────────────────────────────────────────────
    @property
    def cards(self) -> list[ApprovalApproverForm]:
        return list(self._cards)

    def set_approvers(self, approvers: list[dict[str, Any]]) -> None:
        self._updating = True
        try:
            for card in list(self._cards):
                self._remove_card_widget(card)
            self._cards = []
            for approver in approvers:
                if isinstance(approver, dict):
                    self._append_card(approver)
            self._renumber()
        finally:
            self._updating = False
        self._update_empty_state()

    def approvers(self) -> list[dict[str, Any]]:
        return [card.approver() for card in self._cards]

    def add_approver(self) -> ApprovalApproverForm:
        card = self._append_card(
            {
                "id": "",
                "name": "",
                "email": "",
                "roles": [],
                "scopes": list(APPROVER_SCOPES),
                "enabled": True,
            }
        )
        self._renumber()
        self._update_empty_state()
        if not self._updating:
            self.changed.emit()
        return card

    def retranslate(self, *_args: object) -> None:
        self.empty_label.setText(tr("approval_config.no_approvers"))
        self.add_button.setText(tr("approval_config.add_approver"))
        for card in self._cards:
            card.retranslate()

    # ── internals ─────────────────────────────────────────────────────────
    def _append_card(self, approver: dict[str, Any]) -> ApprovalApproverForm:
        card = ApprovalApproverForm(
            approver, index=len(self._cards) + 1, parent=self.container
        )
        card.changed.connect(self._on_card_changed)
        card.remove_requested.connect(self._remove_card)
        self.cards_layout.insertWidget(self.cards_layout.count() - 1, card)
        self._cards.append(card)
        return card

    def _remove_card(self, card: object) -> None:
        if not isinstance(card, ApprovalApproverForm) or card not in self._cards:
            return
        self._cards.remove(card)
        self._remove_card_widget(card)
        self._renumber()
        self._update_empty_state()
        if not self._updating:
            self.changed.emit()

    def _remove_card_widget(self, card: ApprovalApproverForm) -> None:
        try:
            self.cards_layout.removeWidget(card)
            card.setParent(None)
            card.deleteLater()
        except RuntimeError:
            pass

    def _renumber(self) -> None:
        for index, card in enumerate(self._cards, start=1):
            card.set_index(index)

    def _update_empty_state(self) -> None:
        has_cards = bool(self._cards)
        self.empty_label.setVisible(not has_cards)
        self.scroll.setVisible(has_cards)

    def _on_card_changed(self) -> None:
        if not self._updating:
            self.changed.emit()


__all__ = [
    "APPROVER_SCOPES",
    "ApprovalApproverForm",
    "ApprovalApproversForm",
    "split_values",
]
