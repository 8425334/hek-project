"""Small dialog for creating a workspace: name, id, owner, working directory."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from ..i18n import language_manager, tr
from ..services.workspace_service import (
    NAME_MAX_LENGTH,
    WORKSPACE_ID_PATTERN,
    default_owner,
    new_workspace_id,
)
from ..theme import M3
from ..ui.style import (
    add_clear_action,
    apply_style,
    make_button,
    make_icon_button,
    make_label,
    repolish,
    set_label_color,
)


def _is_directory(raw: str) -> bool:
    if not raw:
        return False
    try:
        return Path(raw).expanduser().is_dir()
    except (OSError, ValueError):
        return False


class WorkspaceCreateDialog(QDialog):
    submit_requested = Signal(str, str, str, str)

    def __init__(
        self,
        parent: QWidget | None,
        existing_names: Iterable[str] = (),
        *,
        existing_ids: Iterable[str] = (),
        runtime_ready: bool = True,
        missing_runtime: Iterable[str] = (),
    ) -> None:
        super().__init__(parent)
        self._existing = {
            name.strip().casefold() for name in existing_names if name and name.strip()
        }
        self._existing_ids = {wid.strip() for wid in existing_ids if wid and wid.strip()}
        self._runtime_ready = bool(runtime_ready)
        self._missing_runtime = [name for name in missing_runtime if name]
        self._submitting = False
        self._valid = False
        self._server_error: str | None = None

        self.setWindowTitle(tr("create.title"))
        self.setModal(True)
        self.setMinimumWidth(540)
        apply_style(self)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 20)
        root.setSpacing(10)

        self._heading_label = make_label(tr("create.title"), "headline_small", parent=self)
        root.addWidget(self._heading_label)
        self._subtitle_label = make_label(
            tr("create.subtitle"),
            "body_medium",
            color=M3["on_surface_variant"],
            parent=self,
            wrap=True,
        )
        root.addWidget(self._subtitle_label)

        self._name_label = make_label(
            tr("create.field_name"), "body_small", color=M3["on_surface_variant"], parent=self
        )
        root.addSpacing(4)
        root.addWidget(self._name_label)
        self.name_field = QLineEdit(self)
        self.name_field.setPlaceholderText(tr("create.placeholder"))
        self.name_field.setAccessibleName(tr("create.field_name"))
        self.name_field.textChanged.connect(self._validate)
        self.name_field.returnPressed.connect(self._try_submit)
        self.name_clear_action = add_clear_action(self.name_field, tr("create.clear_tooltip"))
        root.addWidget(self.name_field)

        # Workspace ID (auto-generated, editable) + Owner (defaults to OS user).
        self._workspace_id_label = make_label(
            tr("create.field_workspace_id"),
            "body_small",
            color=M3["on_surface_variant"],
            parent=self,
        )
        self.workspace_id_field = QLineEdit(self)
        self.workspace_id_field.setText(new_workspace_id(self._existing_ids))
        self.workspace_id_field.setAccessibleName(tr("create.field_workspace_id"))
        self.workspace_id_field.textChanged.connect(self._validate)
        self.workspace_id_field.returnPressed.connect(self._try_submit)
        self.workspace_id_clear_action = add_clear_action(
            self.workspace_id_field, tr("create.clear_tooltip")
        )
        id_column = QVBoxLayout()
        id_column.setContentsMargins(0, 0, 0, 0)
        id_column.setSpacing(4)
        id_column.addWidget(self._workspace_id_label)
        id_column.addWidget(self.workspace_id_field)

        self._owner_label = make_label(
            tr("create.field_owner"),
            "body_small",
            color=M3["on_surface_variant"],
            parent=self,
        )
        self.owner_field = QLineEdit(self)
        self.owner_field.setText(default_owner())
        self.owner_field.setAccessibleName(tr("create.field_owner"))
        self.owner_field.textChanged.connect(self._validate)
        self.owner_field.returnPressed.connect(self._try_submit)
        self.owner_clear_action = add_clear_action(
            self.owner_field, tr("create.clear_tooltip")
        )
        owner_column = QVBoxLayout()
        owner_column.setContentsMargins(0, 0, 0, 0)
        owner_column.setSpacing(4)
        owner_column.addWidget(self._owner_label)
        owner_column.addWidget(self.owner_field)

        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(0, 0, 0, 0)
        meta_row.setSpacing(12)
        meta_row.addLayout(id_column, 1)
        meta_row.addLayout(owner_column, 1)
        root.addSpacing(4)
        root.addLayout(meta_row)

        self._path_label = make_label(
            tr("create.field_path"), "body_small", color=M3["on_surface_variant"], parent=self
        )
        root.addSpacing(4)
        root.addWidget(self._path_label)
        path_row = QHBoxLayout()
        path_row.setContentsMargins(0, 0, 0, 0)
        path_row.setSpacing(8)
        self.path_field = QLineEdit(self)
        self.path_field.setPlaceholderText(tr("create.path_placeholder"))
        self.path_field.setAccessibleName(tr("create.field_path"))
        self.path_field.textChanged.connect(self._validate)
        self.path_field.returnPressed.connect(self._try_submit)
        self.path_clear_action = add_clear_action(self.path_field, tr("create.clear_tooltip"))
        path_row.addWidget(self.path_field, 1)
        self.browse_button = make_icon_button(
            "folder_open",
            tr("create.choose_dir_title"),
            self._choose_directory,
            parent=self,
            object_name="createWorkspaceBrowse",
        )
        path_row.addWidget(self.browse_button)
        root.addLayout(path_row)

        self.helper_label = make_label("", "body_small", parent=self, wrap=True)
        root.addWidget(self.helper_label)

        root.addSpacing(8)
        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        actions.addStretch(1)
        self.cancel_button = make_button(
            tr("common.cancel"), "ghost", self.reject, parent=self, object_name="createWorkspaceCancel"
        )
        actions.addWidget(self.cancel_button)
        self.confirm_button = make_button(
            tr("common.create"), "primary", self._try_submit, parent=self, object_name="createWorkspaceConfirm"
        )
        self.confirm_button.setDefault(True)
        actions.addWidget(self.confirm_button)
        root.addLayout(actions)

        self._validate()
        language_manager.language_changed.connect(self.retranslate)

    # ── i18n ──────────────────────────────────────────────────────────────
    def retranslate(self, *_args: object) -> None:
        self.setWindowTitle(tr("create.title"))
        self._heading_label.setText(tr("create.title"))
        self._subtitle_label.setText(tr("create.subtitle"))
        self._name_label.setText(tr("create.field_name"))
        self.name_field.setPlaceholderText(tr("create.placeholder"))
        self.name_field.setAccessibleName(tr("create.field_name"))
        self._workspace_id_label.setText(tr("create.field_workspace_id"))
        self.workspace_id_field.setAccessibleName(tr("create.field_workspace_id"))
        self._owner_label.setText(tr("create.field_owner"))
        self.owner_field.setAccessibleName(tr("create.field_owner"))
        self._path_label.setText(tr("create.field_path"))
        self.path_field.setPlaceholderText(tr("create.path_placeholder"))
        self.path_field.setAccessibleName(tr("create.field_path"))
        self.browse_button.setToolTip(tr("create.choose_dir_title"))
        self.browse_button.setAccessibleName(tr("create.choose_dir_title"))
        for action in (
            self.name_clear_action,
            self.workspace_id_clear_action,
            self.owner_clear_action,
            self.path_clear_action,
        ):
            action.setToolTip(tr("create.clear_tooltip"))
        self.cancel_button.setText(tr("common.cancel"))
        self.confirm_button.setText(tr("common.creating") if self._submitting else tr("common.create"))
        if self._submitting:
            self._set_helper(tr("create.helper_submitting"), error=False)
        elif self._server_error is not None:
            self._set_helper(self._server_error, error=True)
        else:
            self._validate()

    # ── public helpers ────────────────────────────────────────────────────
    def set_submitting(self, submitting: bool) -> None:
        self._submitting = submitting
        self._server_error = None
        for widget in (
            self.name_field,
            self.workspace_id_field,
            self.owner_field,
            self.path_field,
            self.browse_button,
            self.cancel_button,
        ):
            widget.setEnabled(not submitting)
        self.confirm_button.setText(tr("common.creating") if submitting else tr("common.create"))
        if submitting:
            self._set_helper(tr("create.helper_submitting"), error=False)
            self.confirm_button.setEnabled(False)
        else:
            self._validate()

    def set_error(self, message: str) -> None:
        self._server_error = message
        self._set_invalid(self.name_field, True)
        self._set_helper(message, error=True)
        self.confirm_button.setEnabled(self._valid and not self._submitting)

    @property
    def is_valid(self) -> bool:
        return self._valid

    # ── actions ───────────────────────────────────────────────────────────
    def _choose_directory(self) -> None:
        current = self.path_field.text().strip()
        start = current if _is_directory(current) else str(Path.home())
        directory = QFileDialog.getExistingDirectory(self, tr("create.choose_dir_title"), start)
        if directory:
            self.path_field.setText(directory)

    # ── validation ────────────────────────────────────────────────────────
    def _validate(self, *_args: object) -> None:
        if self._submitting:
            return
        raw_name = self.name_field.text()
        normalized = raw_name.strip()
        self._server_error = None

        name_error = ""
        if not raw_name:
            pass
        elif not normalized:
            name_error = tr("create.error_empty")
        elif len(normalized) > NAME_MAX_LENGTH:
            name_error = tr("create.error_too_long", max=NAME_MAX_LENGTH, current=len(normalized))
        elif normalized.casefold() in self._existing:
            name_error = tr("create.error_duplicate")

        raw_id = self.workspace_id_field.text().strip()
        if not raw_id:
            id_error = tr("create.error_id_empty")
        elif not WORKSPACE_ID_PATTERN.fullmatch(raw_id):
            id_error = tr("create.error_id_invalid")
        elif raw_id in self._existing_ids:
            id_error = tr("create.error_id_duplicate")
        else:
            id_error = ""

        raw_owner = self.owner_field.text().strip()
        owner_error = "" if raw_owner else tr("create.error_owner_empty")

        raw_path = self.path_field.text().strip()
        if not raw_path:
            path_error = tr("create.error_path_empty")
        elif not _is_directory(raw_path):
            path_error = tr("error.path_invalid", path=raw_path)
        else:
            path_error = ""

        env_ready = self._runtime_ready
        self._valid = (
            bool(raw_name)
            and not name_error
            and not id_error
            and not owner_error
            and not path_error
            and env_ready
        )
        highlight_others = bool(raw_name) and not name_error
        self._set_invalid(self.name_field, bool(name_error))
        self._set_invalid(self.workspace_id_field, bool(id_error) and highlight_others)
        self._set_invalid(self.owner_field, bool(owner_error) and highlight_others)
        self._set_invalid(self.path_field, bool(path_error) and highlight_others)

        if name_error:
            helper, is_error = name_error, True
        elif not raw_name:
            helper, is_error = tr("create.helper_default"), False
        elif id_error:
            helper, is_error = id_error, True
        elif owner_error:
            helper, is_error = owner_error, True
        elif path_error:
            helper, is_error = path_error, True
        elif not env_ready:
            helper = tr("create.env_required", tools=", ".join(self._missing_runtime))
            is_error = True
        else:
            helper, is_error = tr("create.helper_ready"), False
        self._set_helper(helper, error=is_error)
        self.confirm_button.setEnabled(self._valid and not self._submitting)

    def _set_helper(self, text: str, *, error: bool) -> None:
        color = M3["error"] if error else M3["on_surface_variant"]
        self.helper_label.setText(text)
        set_label_color(self.helper_label, color)

    @staticmethod
    def _set_invalid(field: QLineEdit, invalid: bool) -> None:
        field.setProperty("invalid", invalid)
        repolish(field)

    def _try_submit(self) -> None:
        if self._submitting or not self._valid:
            return
        self.submit_requested.emit(
            self.name_field.text().strip(),
            self.path_field.text().strip(),
            self.workspace_id_field.text().strip(),
            self.owner_field.text().strip(),
        )

    # ── Qt overrides ──────────────────────────────────────────────────────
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
