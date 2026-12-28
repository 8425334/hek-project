"""Dialog for adding a project (Git repository) to a workspace.

Two-step flow mirroring Core's Plan -> Confirm -> Apply: entering a repository
path emits ``plan_requested``; after the page previews the bound plan the
dialog switches to a confirmation step and emits ``confirm_requested``.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QDialog, QFileDialog, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from ..i18n import language_manager, tr
from ..theme import M3
from ..ui.style import (
    add_clear_action,
    apply_style,
    make_button,
    make_icon_button,
    make_label,
)


class AddMemberDialog(QDialog):
    plan_requested = Signal(str)
    confirm_requested = Signal()

    def __init__(self, parent: QWidget | None, *, initial_path: str = "") -> None:
        super().__init__(parent)
        self.setObjectName("addMemberDialog")
        self.setModal(True)
        self.setMinimumWidth(540)
        apply_style(self)
        self._busy = False
        self._stage = "input"
        self._server_error: str | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 20)
        root.setSpacing(10)

        self.heading_label = make_label("", "headline_small", parent=self)
        root.addWidget(self.heading_label)
        self.subtitle_label = make_label(
            "", "body_medium", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        root.addWidget(self.subtitle_label)

        self.path_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self
        )
        root.addSpacing(4)
        root.addWidget(self.path_label)

        path_row = QHBoxLayout()
        path_row.setContentsMargins(0, 0, 0, 0)
        path_row.setSpacing(8)
        self.path_field = QLineEdit(self)
        self.path_field.setAccessibleName(tr("detail.add_project_path"))
        self.path_field.textChanged.connect(self._on_path_changed)
        self.path_field.returnPressed.connect(self._try_submit)
        self.path_clear_action = add_clear_action(
            self.path_field, tr("create.clear_tooltip")
        )
        path_row.addWidget(self.path_field, 1)
        self.browse_button = make_icon_button(
            "folder_open",
            tr("create.choose_dir_title"),
            self._choose_directory,
            parent=self,
            object_name="addMemberBrowse",
        )
        path_row.addWidget(self.browse_button)
        root.addLayout(path_row)

        self.preview_label = make_label("", "body_small", parent=self, wrap=True)
        self.preview_label.setObjectName("addMemberPreview")
        self.preview_label.setVisible(False)
        root.addWidget(self.preview_label)

        self.helper_label = make_label("", "body_small", parent=self, wrap=True)
        root.addWidget(self.helper_label)

        root.addSpacing(8)
        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        actions.addStretch(1)
        self.cancel_button = make_button(
            "", "ghost", self.reject, parent=self, object_name="addMemberCancel"
        )
        actions.addWidget(self.cancel_button)
        self.confirm_button = make_button(
            "", "primary", self._try_submit, parent=self, object_name="addMemberConfirm"
        )
        self.confirm_button.setDefault(True)
        actions.addWidget(self.confirm_button)
        root.addLayout(actions)

        if initial_path:
            self.path_field.setText(initial_path)
        self.retranslate()
        self._update_enabled()
        language_manager.language_changed.connect(self.retranslate)

    # ── state ─────────────────────────────────────────────────────────────
    @property
    def path(self) -> str:
        return self.path_field.text().strip()

    @property
    def stage(self) -> str:
        return self._stage

    @property
    def is_valid(self) -> bool:
        return bool(self.path)

    def retranslate(self, *_args: object) -> None:
        self.setWindowTitle(tr("detail.add_project_title"))
        self.heading_label.setText(tr("detail.add_project_title"))
        self.subtitle_label.setText(tr("detail.add_project_subtitle"))
        self.path_label.setText(tr("detail.add_project_path"))
        self.path_field.setPlaceholderText(tr("detail.add_project_placeholder"))
        self.path_field.setAccessibleName(tr("detail.add_project_path"))
        self.path_clear_action.setToolTip(tr("create.clear_tooltip"))
        self.browse_button.setToolTip(tr("create.choose_dir_title"))
        self.browse_button.setAccessibleName(tr("create.choose_dir_title"))
        self.cancel_button.setText(tr("common.cancel"))
        self.confirm_button.setText(self._confirm_text())
        if self._server_error is not None:
            self._set_helper(self._server_error, error=True)

    def _confirm_text(self) -> str:
        if self._busy:
            return tr("detail.add_project_confirming")
        if self._stage == "preview":
            return tr("detail.add_project_confirm_step")
        return tr("detail.add_project_confirm")

    def _set_helper(self, text: str, *, error: bool) -> None:
        self.helper_label.setText(text)
        from ..ui.style import set_label_color

        set_label_color(
            self.helper_label,
            M3["error"] if error else M3["on_surface_variant"],
        )

    def _update_enabled(self) -> None:
        self.confirm_button.setEnabled(self.is_valid and not self._busy)
        if self._server_error is None:
            self._set_helper("", error=False)

    # ── events ────────────────────────────────────────────────────────────
    def _choose_directory(self) -> None:
        start = self.path or str(Path.home())
        directory = QFileDialog.getExistingDirectory(
            self, tr("detail.add_project_choose_title"), start
        )
        if directory:
            self.path_field.setText(directory)

    def _on_path_changed(self, _text: str) -> None:
        if self._stage == "preview":
            self._stage = "input"
            self.preview_label.setVisible(False)
            self.preview_label.setText("")
            self.confirm_button.setText(self._confirm_text())
        self._server_error = None
        self._update_enabled()

    def _try_submit(self) -> None:
        if self._busy:
            return
        if self._stage == "preview":
            self.confirm_requested.emit()
            return
        if not self.path:
            self._set_helper(tr("detail.add_project_path_required"), error=True)
            return
        self.plan_requested.emit(self.path)

    # ── page-driven state ─────────────────────────────────────────────────
    def set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        if busy:
            self._server_error = None
            self._set_helper(tr("detail.add_project_confirming"), error=False)
        for widget in (
            self.path_field,
            self.browse_button,
            self.cancel_button,
            self.path_clear_action,
        ):
            widget.setEnabled(not self._busy)
        self.confirm_button.setText(self._confirm_text())
        self._update_enabled()

    def show_preview(self, summary: str) -> None:
        self._busy = False
        self._server_error = None
        self._stage = "preview"
        self.preview_label.setText(summary)
        self.preview_label.setVisible(True)
        self._set_helper("", error=False)
        for widget in (
            self.path_field,
            self.browse_button,
            self.cancel_button,
            self.path_clear_action,
        ):
            widget.setEnabled(True)
        self.confirm_button.setText(self._confirm_text())
        self._update_enabled()

    def set_error(self, message: str) -> None:
        self._busy = False
        self._server_error = message
        for widget in (
            self.path_field,
            self.browse_button,
            self.cancel_button,
            self.path_clear_action,
        ):
            widget.setEnabled(True)
        self.confirm_button.setText(self._confirm_text())
        self.confirm_button.setEnabled(self.is_valid and not self._busy)
        self._set_helper(message, error=True)


__all__ = ["AddMemberDialog"]
