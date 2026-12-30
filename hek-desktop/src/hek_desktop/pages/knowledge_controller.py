"""Async controller for the reusable knowledge settings section."""

from __future__ import annotations

import os
from typing import Any

from PySide6.QtCore import QObject, QUrl
from PySide6.QtGui import QDesktopServices

from ..async_task import AsyncTaskSignals, submit
from ..components.confirm_dialog import ConfirmDialog
from ..components.settings.knowledge_editor_dialog import KnowledgeEditorDialog
from ..components.settings.knowledge_section import KnowledgeSettingsSection
from ..i18n import tr
from ..services.knowledge_service import KnowledgeService


class KnowledgeController(QObject):
    """Loads/saves knowledge entries for one scope (global or project)."""

    def __init__(
        self,
        parent: QObject,
        section: KnowledgeSettingsSection,
        service: KnowledgeService | None = None,
        *,
        scope: str = "global",
        project_root: str = "",
    ) -> None:
        super().__init__(parent)
        self._section = section
        self._service = service or KnowledgeService()
        self._scope = str(scope or "global")
        self._project_root = str(project_root or "")
        self._list_seq = 0
        self._detail_seq = 0
        self._save_seq = 0
        self._detail_payload: dict[str, Any] | None = None
        self._pending_select_id = ""
        self._editor_dialog: KnowledgeEditorDialog | None = None
        self._confirm_dialog: ConfirmDialog | None = None
        self._list_signals = AsyncTaskSignals(self)
        self._list_signals.finished.connect(self._on_list_finished)
        self._list_signals.failed.connect(self._on_list_failed)
        self._detail_signals = AsyncTaskSignals(self)
        self._detail_signals.finished.connect(self._on_detail_finished)
        self._detail_signals.failed.connect(self._on_detail_failed)
        self._save_signals = AsyncTaskSignals(self)
        self._save_signals.finished.connect(self._on_save_finished)
        self._save_signals.failed.connect(self._on_save_failed)
        self._section.refresh_requested.connect(self.load)
        self._section.entry_selected.connect(self.load_entry)
        self._section.link_activated.connect(self._open_link)
        self._section.create_requested.connect(self.open_create_dialog)
        self._section.edit_requested.connect(self.open_edit_dialog)

    @property
    def section(self) -> KnowledgeSettingsSection:
        return self._section

    @property
    def scope(self) -> str:
        return self._scope

    @property
    def project_root(self) -> str:
        return self._project_root

    @property
    def editor_dialog(self) -> KnowledgeEditorDialog | None:
        return self._editor_dialog

    def set_scope(self, scope: str, project_root: str = "") -> None:
        """Switch target scope; workspace/project knowledge uses project_root."""
        self.cancel()
        self._scope = str(scope or "global")
        self._project_root = str(project_root or "")
        self.load()

    def cancel(self) -> None:
        self._list_seq += 1
        self._detail_seq += 1
        self._save_seq += 1
        self._pending_select_id = ""
        self._close_confirm()
        self._close_editor()

    def load(self) -> None:
        self._list_seq += 1
        seq = self._list_seq
        self._detail_seq += 1
        self._detail_payload = None
        scope = self._scope
        root = self._project_root
        service = self._service
        self._section.set_loading(True)
        try:
            self._section.set_source_path(
                service.source_path(scope=scope, project_root=root)
            )
        except Exception:  # noqa: BLE001 - path display is best-effort
            self._section.set_source_path("")

        def work() -> dict[str, Any]:
            return service.list_entries(
                scope=scope, project_root=root, status=None
            )

        submit(seq, work, self._list_signals)

    def _on_list_finished(self, seq: int, payload: object) -> None:
        if seq != self._list_seq:
            return
        if not isinstance(payload, dict) or not payload.get("ok"):
            self._section.set_entries_error(self._error_text(payload))
            return
        entries = payload.get("entries")
        entry_list = entries if isinstance(entries, list) else []
        self._section.set_entries(entry_list)
        pending = self._pending_select_id
        self._pending_select_id = ""
        if pending and any(
            isinstance(item, dict) and str(item.get("id") or "") == pending
            for item in entry_list
        ):
            self._section.select_entry(pending)

    def _on_list_failed(self, seq: int, error: object) -> None:
        if seq != self._list_seq:
            return
        self._section.set_entries_error(
            str(error) or tr("common.unknown_error")
        )

    def load_entry(self, entry_id: str) -> None:
        value = str(entry_id or "").strip()
        if not value:
            return
        self._detail_seq += 1
        seq = self._detail_seq
        scope = self._scope
        root = self._project_root
        service = self._service
        self._detail_payload = None
        self._section.set_detail_loading(value)

        def work() -> dict[str, Any]:
            return service.get_entry(value, scope=scope, project_root=root)

        submit(seq, work, self._detail_signals)

    def _on_detail_finished(self, seq: int, payload: object) -> None:
        if seq != self._detail_seq:
            return
        if not isinstance(payload, dict) or not payload.get("ok"):
            self._detail_payload = None
            self._section.set_detail_error(self._error_text(payload))
            return
        self._detail_payload = dict(payload)
        self._section.set_entry_detail(payload)

    def _on_detail_failed(self, seq: int, error: object) -> None:
        if seq != self._detail_seq:
            return
        self._detail_payload = None
        self._section.set_detail_error(str(error) or tr("common.unknown_error"))

    # ── create / edit ─────────────────────────────────────────────────────
    def _store_path(self) -> str:
        try:
            return self._service.source_path(
                scope=self._scope, project_root=self._project_root
            )
        except Exception:  # noqa: BLE001
            return ""

    def _open_editor(
        self,
        *,
        entry: dict[str, Any] | None = None,
        content: str = "",
    ) -> KnowledgeEditorDialog:
        self._close_editor()
        parent = self._section.window()
        dialog = KnowledgeEditorDialog(
            parent,
            scope=self._scope,
            target_path=self._store_path(),
        )
        if entry is not None:
            dialog.load_entry(
                entry,
                content,
                scope=self._scope,
                target_path=self._store_path(),
            )
        dialog.save_requested.connect(self._on_editor_save_requested)
        dialog.finished.connect(
            lambda _result, d=dialog: self._on_editor_finished(d)
        )
        self._editor_dialog = dialog
        dialog.open()
        return dialog

    def open_create_dialog(self) -> None:
        self._open_editor()

    def open_edit_dialog(self) -> None:
        payload = self._detail_payload
        if not isinstance(payload, dict):
            return
        entry = payload.get("entry")
        if not isinstance(entry, dict):
            return
        self._open_editor(
            entry=dict(entry), content=str(payload.get("content") or "")
        )

    def _on_editor_finished(self, dialog: KnowledgeEditorDialog) -> None:
        if self._editor_dialog is dialog:
            self._editor_dialog = None
        self._close_confirm()
        try:
            dialog.deleteLater()
        except RuntimeError:
            pass

    def _close_editor(self) -> None:
        dialog = self._editor_dialog
        self._editor_dialog = None
        if dialog is not None:
            try:
                dialog.reject()
            except RuntimeError:
                pass

    def _close_confirm(self) -> None:
        dialog = self._confirm_dialog
        self._confirm_dialog = None
        if dialog is not None:
            try:
                dialog.reject()
                dialog.deleteLater()
            except RuntimeError:
                pass

    def _on_editor_save_requested(self, payload: object) -> None:
        editor = self._editor_dialog
        if editor is None or not isinstance(payload, dict):
            return
        entry_id = str(payload.get("id") or "").strip()
        if not entry_id:
            return
        store = self._store_path()
        target = os.path.join(store, f"{entry_id}.md") if store else entry_id
        confirm = ConfirmDialog(
            editor,
            title_key="settings.knowledge_confirm_title",
            message_key="settings.knowledge_confirm_message",
            message_kwargs={"id": entry_id, "path": target},
            confirm_key="settings.knowledge_confirm_save",
            busy_key="settings.knowledge_saving",
            danger=False,
        )
        self._confirm_dialog = confirm
        confirm.confirmed.connect(
            lambda p=dict(payload), c=confirm: self._perform_save(p, c)
        )
        confirm.finished.connect(
            lambda _result, c=confirm: self._on_confirm_finished(c)
        )
        confirm.open()

    def _on_confirm_finished(self, dialog: ConfirmDialog) -> None:
        if self._confirm_dialog is dialog:
            self._confirm_dialog = None
        try:
            dialog.deleteLater()
        except RuntimeError:
            pass

    def _perform_save(
        self, payload: dict[str, Any], confirm: ConfirmDialog
    ) -> None:
        editor = self._editor_dialog
        if editor is None:
            return
        if self._confirm_dialog is confirm:
            self._confirm_dialog = None
        try:
            confirm.accept()
            confirm.deleteLater()
        except RuntimeError:
            pass
        self._save_seq += 1
        seq = self._save_seq
        scope = self._scope
        root = self._project_root
        service = self._service
        editing = bool(payload.get("editing"))
        editor.set_saving(True)

        def work() -> dict[str, Any]:
            return service.save_entry(
                scope=scope,
                project_root=root,
                entry_id=str(payload.get("id") or ""),
                title=str(payload.get("title") or ""),
                kind=str(payload.get("kind") or ""),
                status=str(payload.get("status") or ""),
                content=str(payload.get("content") or ""),
                tags=list(payload.get("tags") or []),
                paths=list(payload.get("paths") or []),
                source=str(payload.get("source") or ""),
                overwrite=editing,
                confirm=True,
            )

        submit(seq, work, self._save_signals)

    def _on_save_finished(self, seq: int, payload: object) -> None:
        if seq != self._save_seq:
            return
        editor = self._editor_dialog
        if isinstance(payload, dict) and payload.get("ok"):
            entry = payload.get("entry") if isinstance(payload.get("entry"), dict) else {}
            saved_id = str(entry.get("id") or "")
            if editor is not None:
                self._editor_dialog = None
                try:
                    editor.accept()
                except RuntimeError:
                    pass
            self._pending_select_id = saved_id
            self.load()
            return
        message = self._error_text(payload)
        if editor is not None:
            editor.set_saving(False)
            editor.set_error(message)

    def _on_save_failed(self, seq: int, error: object) -> None:
        if seq != self._save_seq:
            return
        editor = self._editor_dialog
        if editor is not None:
            editor.set_saving(False)
            editor.set_error(str(error) or tr("common.unknown_error"))

    # ── links / helpers ───────────────────────────────────────────────────
    def _open_link(self, href: str) -> None:
        raw = str(href or "").strip()
        if raw.lower().startswith(("http://", "https://", "mailto:")):
            QDesktopServices.openUrl(QUrl(raw))

    @staticmethod
    def _error_text(payload: object) -> str:
        if isinstance(payload, dict):
            errors = payload.get("errors")
            if isinstance(errors, list):
                parts = [str(item) for item in errors if str(item).strip()]
                if parts:
                    return "; ".join(parts)
            diagnostics = payload.get("diagnostics")
            if isinstance(diagnostics, list):
                parts = [
                    str(item.get("message") or "")
                    for item in diagnostics
                    if isinstance(item, dict) and str(item.get("message") or "").strip()
                ]
                if parts:
                    return "; ".join(parts)
            code = str(payload.get("error_code") or "").strip()
            if code:
                return code
        text = str(payload or "").strip()
        return text or tr("common.unknown_error")


__all__ = ["KnowledgeController"]
