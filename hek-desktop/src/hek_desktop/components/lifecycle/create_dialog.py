"""Dialog for creating a new OpenSpec change through HEK Core."""

from __future__ import annotations

import re

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...i18n import language_manager, tr
from ...theme import M3
from ...ui.style import (
    add_clear_action,
    apply_style,
    make_button,
    make_label,
    set_label_color,
)

_CHANGE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
DEFAULT_SCHEMA = "harness-engineering"


def normalize_change_id(raw: str) -> str:
    return re.sub(r"[^a-z0-9._-]+", "-", (raw or "").strip().lower()).strip("-.")


def is_valid_change_id(value: str) -> bool:
    text = (value or "").strip()
    return bool(
        text
        and _CHANGE_ID_RE.match(text)
        and ".." not in text
        and text != "archive"
        and not text.endswith(".")
    )


class CreateChangeDialog(QDialog):
    create_requested = Signal(str, str)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        projects: list[tuple[str, str]] | None = None,
    ) -> None:
        super().__init__(parent)
        self._projects = list(projects or [])
        self._submitting = False
        self._server_error: str | None = None
        self.setModal(True)
        self.setMinimumWidth(480)
        apply_style(self)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 20)
        root.setSpacing(10)

        self.title_label = make_label("", "headline_small", parent=self)
        self.subtitle_label = make_label(
            "", "body_medium", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        root.addWidget(self.title_label)
        root.addWidget(self.subtitle_label)

        self.name_caption = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self
        )
        root.addWidget(self.name_caption)
        self.name_field = QLineEdit(self)
        self.name_field.setObjectName("lifecycleChangeIdInput")
        self.name_clear_action = add_clear_action(self.name_field, tr("create.clear_tooltip"))
        root.addWidget(self.name_field)

        self.description_caption = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self
        )
        root.addWidget(self.description_caption)
        self.description_field = QLineEdit(self)
        self.description_field.setObjectName("lifecycleChangeDescriptionInput")
        root.addWidget(self.description_field)

        self.members_caption = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self
        )
        self.members_hint = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        self.member_list = QListWidget(self)
        self.member_list.setObjectName("lifecycleMemberList")
        self.member_list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.member_list.setFixedHeight(min(140, max(44, len(self._projects) * 28 + 8)))
        for path, name in self._projects:
            item = QListWidgetItem(name)
            item.setData(Qt.ItemDataRole.UserRole, path)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.member_list.addItem(item)
        show_members = bool(self._projects)
        for widget in (self.members_caption, self.members_hint, self.member_list):
            widget.setVisible(show_members)
        root.addWidget(self.members_caption)
        root.addWidget(self.members_hint)
        root.addWidget(self.member_list)

        self.helper_label = make_label("", "body_small", parent=self, wrap=True)
        root.addWidget(self.helper_label)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        actions.addStretch(1)
        self.cancel_button = make_button(
            "", "ghost", self.reject, parent=self, object_name="lifecycleCreateCancel"
        )
        self.create_button = make_button(
            "", "primary", self._try_create, parent=self, object_name="lifecycleCreateButton"
        )
        actions.addWidget(self.cancel_button)
        actions.addWidget(self.create_button)
        root.addLayout(actions)

        self.name_field.textChanged.connect(self._on_changed)
        self.description_field.textChanged.connect(self._on_changed)
        language_manager.language_changed.connect(self.retranslate)
        self.retranslate()
        self._on_changed()

    @property
    def change_id(self) -> str:
        return normalize_change_id(self.name_field.text())

    @property
    def description(self) -> str:
        return self.description_field.text().strip()

    def selected_member_projects(self) -> list[str]:
        selected: list[str] = []
        for index in range(self.member_list.count()):
            item = self.member_list.item(index)
            if item is None or item.checkState() != Qt.CheckState.Checked:
                continue
            path = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(path, str) and path:
                selected.append(path)
        return selected

    def _on_changed(self, *_args: object) -> None:
        valid = is_valid_change_id(self.change_id)
        self.create_button.setEnabled(valid and not self._submitting)
        if self._server_error is not None:
            self._set_helper(self._server_error, error=True)
        elif not self.name_field.text().strip():
            self._set_helper(tr("lifecycle.create.helper"), error=False)
        elif not valid:
            self._set_helper(tr("lifecycle.create.name_invalid"), error=True)
        else:
            self._set_helper(tr("lifecycle.create.schema", schema=DEFAULT_SCHEMA), error=False)

    def _set_helper(self, text: str, *, error: bool) -> None:
        self.helper_label.setText(text)
        set_label_color(self.helper_label, M3["error"] if error else M3["on_surface_variant"])

    def _try_create(self) -> None:
        if self._submitting or not is_valid_change_id(self.change_id):
            return
        self._server_error = None
        self.create_requested.emit(self.change_id, self.description)

    def set_busy(self, busy: bool) -> None:
        self._submitting = bool(busy)
        self._server_error = None
        self.name_field.setEnabled(not busy)
        self.description_field.setEnabled(not busy)
        self.member_list.setEnabled(not busy)
        self.cancel_button.setEnabled(not busy)
        self.create_button.setEnabled(not busy and is_valid_change_id(self.change_id))
        self.create_button.setText(
            tr("lifecycle.create.busy") if busy else tr("lifecycle.create.submit")
        )
        if busy:
            self._set_helper(tr("lifecycle.create.busy"), error=False)
        else:
            self._on_changed()

    def set_error(self, message: str) -> None:
        self._server_error = str(message or tr("common.unknown_error"))
        self._submitting = False
        self.name_field.setEnabled(True)
        self.description_field.setEnabled(True)
        self.member_list.setEnabled(True)
        self.cancel_button.setEnabled(True)
        self.create_button.setText(tr("lifecycle.create.submit"))
        self.create_button.setEnabled(is_valid_change_id(self.change_id))
        self._set_helper(self._server_error, error=True)

    def retranslate(self, *_args: object) -> None:
        self.setWindowTitle(tr("lifecycle.create.title"))
        self.title_label.setText(tr("lifecycle.create.title"))
        self.subtitle_label.setText(tr("lifecycle.create.subtitle"))
        self.name_caption.setText(tr("lifecycle.create.name_label"))
        self.name_field.setPlaceholderText(tr("lifecycle.create.name_placeholder"))
        self.name_field.setAccessibleName(tr("lifecycle.create.name_label"))
        self.description_caption.setText(tr("lifecycle.create.description_label"))
        self.description_field.setPlaceholderText(
            tr("lifecycle.create.description_placeholder")
        )
        self.description_field.setAccessibleName(
            tr("lifecycle.create.description_label")
        )
        self.members_caption.setText(tr("lifecycle.create.members_label"))
        self.members_hint.setText(tr("lifecycle.create.members_hint"))
        self.cancel_button.setText(tr("common.cancel"))
        if not self._submitting:
            self.create_button.setText(tr("lifecycle.create.submit"))
        self._on_changed()

    def showEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)  # type: ignore[arg-type]
        QTimer.singleShot(0, self.name_field.setFocus)

    def reject(self) -> None:  # noqa: D401 - Qt API
        if self._submitting:
            return
        super().reject()

    def closeEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        if self._submitting:
            event.ignore()  # type: ignore[attr-defined]
            return
        super().closeEvent(event)  # type: ignore[arg-type]
