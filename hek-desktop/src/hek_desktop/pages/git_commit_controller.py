"""Controller for the per-repository Git commit dialog.

Owns async status/diff/commit calls through :class:`GitService` with monotonic
sequence tokens (stale results are discarded, cancel bumps sequences).
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QWidget

from ..async_task import AsyncTaskSignals, submit
from ..components.git_commit_dialog import GitCommitDialog
from ..i18n import tr
from ..services.core_i18n import localize_diagnostic
from ..services.git_service import GitService


class GitCommitController(QObject):
    def __init__(
        self,
        parent_widget: QWidget,
        service: GitService | None = None,
    ) -> None:
        super().__init__(parent_widget)
        self._parent = parent_widget
        self._service = service or GitService()
        self._dialog: GitCommitDialog | None = None
        self._root = ""
        self._status_seq = 0
        self._diff_seq = 0
        self._commit_seq = 0
        self._pending_success = ""

        self._status_signals = AsyncTaskSignals(self)
        self._status_signals.finished.connect(self._on_status_finished)
        self._status_signals.failed.connect(self._on_status_failed)
        self._diff_signals = AsyncTaskSignals(self)
        self._diff_signals.finished.connect(self._on_diff_finished)
        self._diff_signals.failed.connect(self._on_diff_failed)
        self._commit_signals = AsyncTaskSignals(self)
        self._commit_signals.finished.connect(self._on_commit_finished)
        self._commit_signals.failed.connect(self._on_commit_failed)

    @property
    def dialog(self) -> GitCommitDialog | None:
        return self._dialog

    @property
    def root(self) -> str:
        return self._root

    @staticmethod
    def _errors(payload: object) -> str:
        if not isinstance(payload, dict):
            return tr("common.unknown_error")
        messages: list[str] = []
        errors = payload.get("errors")
        if isinstance(errors, list):
            messages.extend(str(item) for item in errors if item)
        diagnostics = payload.get("diagnostics")
        if isinstance(diagnostics, list):
            for item in diagnostics:
                if isinstance(item, dict) and item.get("level", "blocked") != "info":
                    text = localize_diagnostic(item)
                    if text:
                        messages.append(text)
        if not messages and payload.get("message"):
            messages.append(str(payload["message"]))
        unique = list(dict.fromkeys(message for message in messages if message))
        return "; ".join(unique) or tr("common.unknown_error")

    # ── dialog lifecycle ──────────────────────────────────────────────────
    def open(self, project_root: str, name: str = "") -> None:
        if self._dialog is not None:
            self._dialog.raise_()
            self._dialog.activateWindow()
            return
        root = str(project_root)
        dialog = GitCommitDialog(
            self._parent,
            repo_name=name or Path(root).name,
            repo_path=root,
        )
        dialog.refresh_requested.connect(self.refresh)
        dialog.diff_requested.connect(self.load_diff)
        dialog.commit_requested.connect(self.commit)
        dialog.cancel_requested.connect(self.cancel)
        dialog.finished.connect(lambda _result, d=dialog: self._on_dialog_closed(d))
        self._root = root
        self._pending_success = ""
        self._dialog = dialog
        dialog.open()
        self.refresh()

    def close(self) -> None:
        dialog = self._dialog
        self._dialog = None
        self._root = ""
        self._pending_success = ""
        self._status_seq += 1
        self._diff_seq += 1
        self._commit_seq += 1
        if dialog is None:
            return
        try:
            dialog.blockSignals(True)
            dialog.reject()
            dialog.blockSignals(False)
            dialog.deleteLater()
        except RuntimeError:
            pass

    def _on_dialog_closed(self, dialog: GitCommitDialog) -> None:
        if self._dialog is dialog:
            self._dialog = None
            self._root = ""
            self._pending_success = ""
        self._status_seq += 1
        self._diff_seq += 1
        self._commit_seq += 1
        dialog.deleteLater()

    # ── status ────────────────────────────────────────────────────────────
    def refresh(self) -> None:
        dialog = self._dialog
        if dialog is None or not self._root:
            return
        dialog.set_busy(True, "git.loading")
        self._status_seq += 1
        seq = self._status_seq
        root = self._root
        submit(seq, lambda: self._service.status(root), self._status_signals)

    def _on_status_finished(self, seq: int, payload: object) -> None:
        if seq != self._status_seq or self._dialog is None:
            return
        dialog = self._dialog
        if not isinstance(payload, dict):
            dialog.set_busy(False)
            dialog.set_error(tr("detail.invalid_data"))
            return
        if str(payload.get("status") or "") != "ok":
            dialog.set_busy(False)
            dialog.set_error(self._errors(payload))
            return
        dialog.set_status_payload(payload)
        if self._pending_success:
            message = self._pending_success
            self._pending_success = ""
            dialog.set_result(message)

    def _on_status_failed(self, seq: int, error: object) -> None:
        if seq != self._status_seq or self._dialog is None:
            return
        self._dialog.set_busy(False)
        self._dialog.set_error(str(error) or tr("common.unknown_error"))

    # ── diff ──────────────────────────────────────────────────────────────
    def load_diff(self, path: str, staged: bool = False) -> None:
        dialog = self._dialog
        if dialog is None or not self._root:
            return
        self._diff_seq += 1
        seq = self._diff_seq
        root = self._root
        dialog.set_diff_loading(path)
        submit(
            seq,
            lambda: self._service.diff(root, [path], staged=bool(staged)),
            self._diff_signals,
        )

    def _on_diff_finished(self, seq: int, payload: object) -> None:
        if seq != self._diff_seq or self._dialog is None:
            return
        dialog = self._dialog
        if not isinstance(payload, dict):
            dialog.set_diff_error(tr("detail.invalid_data"))
            return
        if str(payload.get("status") or "") != "ok":
            dialog.set_diff_error(self._errors(payload))
            return
        files = payload.get("files") if isinstance(payload.get("files"), list) else []
        path = str(files[0]) if files else ""
        dialog.set_diff_text(path, str(payload.get("diff") or ""))

    def _on_diff_failed(self, seq: int, error: object) -> None:
        if seq != self._diff_seq or self._dialog is None:
            return
        self._dialog.set_diff_error(str(error) or tr("common.unknown_error"))

    # ── commit ────────────────────────────────────────────────────────────
    def commit(self, files: list, message: str) -> None:
        dialog = self._dialog
        if dialog is None or not self._root:
            return
        dialog.set_busy(True, "git.committing")
        self._commit_seq += 1
        seq = self._commit_seq
        root = self._root
        selected = [str(item) for item in files if item]
        submit(
            seq,
            lambda: self._service.commit(root, selected, str(message)),
            self._commit_signals,
        )

    def _on_commit_finished(self, seq: int, payload: object) -> None:
        if seq != self._commit_seq or self._dialog is None:
            return
        dialog = self._dialog
        if not isinstance(payload, dict):
            dialog.set_busy(False)
            dialog.set_error(tr("detail.invalid_data"))
            return
        if str(payload.get("status") or "") == "ok":
            sha = str(payload.get("commit") or "")[:7]
            self._pending_success = (
                tr("git.committed", sha=sha) if sha else tr("git.commit_done")
            )
            dialog.message_edit.blockSignals(True)
            dialog.message_edit.clear()
            dialog.message_edit.blockSignals(False)
            self.refresh()
            return
        dialog.set_busy(False)
        message = self._errors(payload)
        if payload.get("hook_failure"):
            message = f"{tr('git.hook_failed')}: {message}"
        dialog.set_error(message)

    def _on_commit_failed(self, seq: int, error: object) -> None:
        if seq != self._commit_seq or self._dialog is None:
            return
        self._dialog.set_busy(False)
        self._dialog.set_error(str(error) or tr("common.unknown_error"))

    # ── cancel ────────────────────────────────────────────────────────────
    def cancel(self) -> None:
        if self._dialog is None:
            return
        self._status_seq += 1
        self._diff_seq += 1
        self._commit_seq += 1
        self._pending_success = ""
        self._dialog.set_cancelled()


__all__ = ["GitCommitController"]
