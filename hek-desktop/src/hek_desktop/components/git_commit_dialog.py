"""Per-repository Git commit dialog.

Displays branch/author, changed files with checkboxes and diff preview, a
commit message field and a commit action. Hooks run normally, nothing is
pushed and ``--no-verify`` is never used (Core enforces this).
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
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

_PATH_ROLE = Qt.ItemDataRole.UserRole
_STAGED_ROLE = Qt.ItemDataRole.UserRole + 1


class GitCommitDialog(QDialog):
    refresh_requested = Signal()
    diff_requested = Signal(str, bool)
    commit_requested = Signal(list, str)
    cancel_requested = Signal()

    def __init__(
        self,
        parent: QWidget | None,
        *,
        repo_name: str,
        repo_path: str = "",
    ) -> None:
        super().__init__(parent)
        self.setObjectName("gitCommitDialog")
        self.setModal(True)
        self.setMinimumSize(760, 620)
        apply_style(self)
        self._repo_name = repo_name
        self._repo_path = repo_path
        self._payload: dict[str, Any] = {}
        self._busy = False
        self._busy_key = "git.loading"
        self._author_configured = True
        self._status_text = ""
        self._status_error = False
        self._diff_path = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 18)
        root.setSpacing(8)
        self.heading_label = make_label("", "headline_small", parent=self)
        root.addWidget(self.heading_label)
        self.repo_label = make_label("", "body_medium", color=M3["on_surface_variant"], parent=self)
        root.addWidget(self.repo_label)

        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(0, 0, 0, 0)
        meta_row.setSpacing(16)
        self.branch_label = make_label("", "body_small", parent=self)
        self.author_label = make_label("", "body_small", parent=self)
        meta_row.addWidget(self.branch_label)
        meta_row.addWidget(self.author_label, 1)
        root.addLayout(meta_row)
        self.warning_label = make_label("", "body_small", color=M3["error"], parent=self, wrap=True)
        self.warning_label.setVisible(False)
        root.addWidget(self.warning_label)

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
            "", "ghost", self.cancel_requested.emit, parent=self, object_name="gitCancelButton"
        )
        self.cancel_button.setVisible(False)
        progress_row.addWidget(self.cancel_button)
        root.addLayout(progress_row)

        files_header = QHBoxLayout()
        files_header.setContentsMargins(0, 0, 0, 0)
        files_header.setSpacing(8)
        self.files_title = make_label("", "title_medium", parent=self)
        files_header.addWidget(self.files_title)
        files_header.addStretch(1)
        self.refresh_button = make_icon_button(
            "refresh",
            "",
            self.refresh_requested.emit,
            parent=self,
            object_name="gitRefreshButton",
        )
        files_header.addWidget(self.refresh_button)
        root.addLayout(files_header)

        self.file_list = QListWidget(self)
        self.file_list.setObjectName("gitFileList")
        self.file_list.setMinimumHeight(110)
        self.file_list.itemChanged.connect(self._update_commit_enabled)
        self.file_list.currentItemChanged.connect(self._on_current_item_changed)
        root.addWidget(self.file_list, 1)
        self.empty_label = make_label("", "body_small", color=M3["on_surface_variant"], parent=self)
        self.empty_label.setVisible(False)
        root.addWidget(self.empty_label)

        self.diff_title = make_label("", "title_medium", parent=self)
        root.addWidget(self.diff_title)
        self.diff_view = QPlainTextEdit(self)
        self.diff_view.setObjectName("gitDiffView")
        self.diff_view.setReadOnly(True)
        self.diff_view.setMinimumHeight(120)
        root.addWidget(self.diff_view, 1)

        self.message_label = make_label("", "body_small", color=M3["on_surface_variant"], parent=self)
        root.addWidget(self.message_label)
        self.message_edit = QPlainTextEdit(self)
        self.message_edit.setObjectName("gitCommitMessage")
        self.message_edit.setFixedHeight(72)
        self.message_edit.textChanged.connect(self._update_commit_enabled)
        root.addWidget(self.message_edit)
        self.hint_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        root.addWidget(self.hint_label)

        self.status_label = make_label("", "body_small", parent=self, wrap=True)
        self.status_label.setVisible(False)
        root.addWidget(self.status_label)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        actions.addStretch(1)
        self.close_button = make_button(
            "", "ghost", self.accept, parent=self, object_name="gitCloseButton"
        )
        actions.addWidget(self.close_button)
        self.commit_button = make_button(
            "", "primary", self._try_commit, parent=self, object_name="gitCommitButton"
        )
        actions.addWidget(self.commit_button)
        root.addLayout(actions)

        self.retranslate()
        self._update_commit_enabled()
        language_manager.language_changed.connect(self.retranslate)

    # ── public state ──────────────────────────────────────────────────────
    @property
    def busy(self) -> bool:
        return self._busy

    @property
    def payload(self) -> dict[str, Any]:
        return dict(self._payload)

    def selected_files(self) -> list[str]:
        selected: list[str] = []
        for index in range(self.file_list.count()):
            item = self.file_list.item(index)
            if item.checkState() == Qt.CheckState.Checked:
                path = item.data(_PATH_ROLE)
                if isinstance(path, str) and path:
                    selected.append(path)
        return selected

    def message(self) -> str:
        return self.message_edit.toPlainText().strip()

    def set_busy(self, busy: bool, message_key: str = "git.loading") -> None:
        self._busy = bool(busy)
        self._busy_key = message_key
        self.progress_bar.setVisible(self._busy)
        self.cancel_button.setVisible(self._busy)
        self.cancel_button.setEnabled(self._busy)
        self.progress_label.setText(tr(message_key) if self._busy else "")
        self.refresh_button.setEnabled(not self._busy)
        self.file_list.setEnabled(not self._busy)
        self.message_edit.setEnabled(not self._busy)
        self._update_commit_enabled()

    def set_status_payload(self, payload: dict[str, Any]) -> None:
        self._busy = False
        self._payload = dict(payload)
        self.progress_bar.setVisible(False)
        self.cancel_button.setVisible(False)
        self.progress_label.setText("")
        self.refresh_button.setEnabled(True)
        self.file_list.setEnabled(True)
        self.message_edit.setEnabled(True)
        self._author_configured = bool(payload.get("author_configured", True))
        files = payload.get("files") if isinstance(payload.get("files"), list) else []
        self.file_list.blockSignals(True)
        self.file_list.clear()
        for entry in files:
            if not isinstance(entry, dict):
                continue
            path = str(entry.get("path") or "")
            if not path:
                continue
            code = str(entry.get("code") or "").strip()
            item = QListWidgetItem(f"{path}  [{code}]" if code else path)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            item.setData(_PATH_ROLE, path)
            item.setData(_STAGED_ROLE, bool(entry.get("staged")))
            self.file_list.addItem(item)
        self.file_list.blockSignals(False)
        self._diff_path = ""
        self.diff_view.setPlainText("")
        self._update_meta()
        self._update_commit_enabled()

    def set_diff_loading(self, path: str) -> None:
        self._diff_path = path
        self.diff_view.setPlainText(tr("git.diff_loading"))
        self.diff_title.setText(f"{tr('git.diff_title')}: {path}")

    def set_diff_text(self, path: str, diff_text: str) -> None:
        self._diff_path = path
        self.diff_title.setText(f"{tr('git.diff_title')}: {path}")
        self.diff_view.setPlainText(diff_text if diff_text.strip() else tr("git.no_diff"))

    def set_diff_error(self, message: str) -> None:
        self.diff_view.setPlainText(message)
        self.set_status(message, error=True)

    def set_error(self, message: str) -> None:
        self._busy = False
        self.progress_bar.setVisible(False)
        self.cancel_button.setVisible(False)
        self.progress_label.setText("")
        self.refresh_button.setEnabled(True)
        self.file_list.setEnabled(True)
        self.message_edit.setEnabled(True)
        self.set_status(message, error=True)
        self._update_commit_enabled()

    def set_cancelled(self) -> None:
        self._busy = False
        self.progress_bar.setVisible(False)
        self.cancel_button.setVisible(False)
        self.progress_label.setText("")
        self.refresh_button.setEnabled(True)
        self.file_list.setEnabled(True)
        self.message_edit.setEnabled(True)
        self.set_status(tr("git.cancelled"), error=False)
        self._update_commit_enabled()

    def set_result(self, message: str) -> None:
        self.set_status(message, error=False)

    def set_status(self, message: str, *, error: bool = False) -> None:
        self._status_text = message
        self._status_error = bool(error)
        self.status_label.setText(message)
        self.status_label.setVisible(bool(message))
        set_label_color(
            self.status_label,
            M3["error"] if error else M3["on_surface_variant"],
        )

    def _update_meta(self) -> None:
        payload = self._payload
        branch = str(payload.get("branch") or "-")
        self.branch_label.setText(tr("git.branch", branch=branch))
        author = payload.get("author") if isinstance(payload.get("author"), dict) else {}
        name = str(author.get("name") or "")
        email = str(author.get("email") or "")
        if name and email:
            self.author_label.setText(tr("git.author", name=name, email=email))
            self.author_label.setVisible(True)
            self.warning_label.setVisible(False)
        else:
            self.author_label.setVisible(False)
            self.warning_label.setText(tr("git.author_missing"))
            self.warning_label.setVisible(True)
        count = self.file_list.count()
        self.files_title.setText(tr("git.files_title", count=count))
        self.empty_label.setText(tr("git.clean"))
        self.empty_label.setVisible(count == 0)

    def _update_commit_enabled(self, *_args: object) -> None:
        can_commit = (
            not self._busy
            and self._author_configured
            and bool(self.selected_files())
            and bool(self.message())
        )
        self.commit_button.setEnabled(can_commit)

    def _on_current_item_changed(self, current: object, _previous: object) -> None:
        if self._busy or current is None:
            return
        path = current.data(_PATH_ROLE)  # type: ignore[attr-defined]
        if not isinstance(path, str) or not path:
            return
        staged = bool(current.data(_STAGED_ROLE))  # type: ignore[attr-defined]
        self.diff_requested.emit(path, staged)

    def _try_commit(self) -> None:
        if self._busy or not self.commit_button.isEnabled():
            return
        files = self.selected_files()
        message = self.message()
        if not files or not message:
            return
        self.commit_requested.emit(files, message)

    # ── i18n ──────────────────────────────────────────────────────────────
    def retranslate(self, *_args: object) -> None:
        self.setWindowTitle(tr("git.title"))
        self.heading_label.setText(tr("git.title"))
        self.repo_label.setText(tr("git.repo", name=self._repo_name))
        self.files_title.setText(tr("git.files_title", count=self.file_list.count()))
        self.empty_label.setText(tr("git.clean"))
        self.diff_title.setText(tr("git.diff_title"))
        self.diff_view.setPlaceholderText(tr("git.diff_placeholder"))
        self.message_label.setText(tr("git.message_label"))
        self.message_edit.setPlaceholderText(tr("git.message_placeholder"))
        self.hint_label.setText(tr("git.hint"))
        self.refresh_button.setToolTip(tr("maintenance.refresh"))
        self.refresh_button.setAccessibleName(tr("maintenance.refresh"))
        self.cancel_button.setText(tr("common.cancel"))
        self.close_button.setText(tr("common.close"))
        self.commit_button.setText(
            tr("git.committing") if self._busy else tr("git.commit")
        )
        if self._busy:
            self.progress_label.setText(tr(self._busy_key))
        if self._payload:
            self._update_meta()
        if self._diff_path and self._diff_path not in self.diff_view.toPlainText():
            self.diff_title.setText(f"{tr('git.diff_title')}: {self._diff_path}")


__all__ = ["GitCommitDialog"]
