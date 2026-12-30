"""Async controller for the Skills and extensions settings section."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QFileDialog, QWidget

from ..async_task import AsyncTaskSignals, submit
from ..components.confirm_dialog import ConfirmDialog
from ..components.settings.skills_section import SkillsSettingsSection
from ..components.skills.skill_update_dialog import SkillUpdateDialog
from ..i18n import current_language, tr
from ..services.skills_service import SkillsService


def _error_text(payload: object) -> str:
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
    if payload is not None:
        text = str(payload)
        if text:
            return text
    return tr("common.unknown_error")


class SkillsController(QObject):
    """Owns async Skill management flows for ``SkillsSettingsSection``."""

    skills_changed = Signal()
    create_skill_requested = Signal(str, str)

    def __init__(
        self,
        parent: QObject,
        section: SkillsSettingsSection,
        service: SkillsService | None = None,
        *,
        project_root: str = "",
    ) -> None:
        super().__init__(parent)
        self._parent_widget = parent if isinstance(parent, QWidget) else None
        self._section = section
        self._service = service or SkillsService()
        self._project_root = str(project_root or "")
        self._section.set_project_root(self._project_root)
        self._load_seq = 0
        self._plan_seq = 0
        self._apply_seq = 0
        self._confirm_dialog: ConfirmDialog | None = None
        self._update_dialog: SkillUpdateDialog | None = None
        self._update_plan_id = ""
        self._update_skill = ""
        self._update_scope = "global"
        self._update_project_root = ""
        self._update_read_seq = 0
        self._update_plan_seq = 0
        self._update_apply_seq = 0
        self._update_plan_meta: dict[int, dict[str, str]] = {}
        self._update_read_signals = AsyncTaskSignals(self)
        self._update_read_signals.finished.connect(self._on_update_read_finished)
        self._update_read_signals.failed.connect(self._on_update_read_failed)
        self._update_plan_signals = AsyncTaskSignals(self)
        self._update_plan_signals.finished.connect(self._on_update_plan_finished)
        self._update_plan_signals.failed.connect(self._on_update_plan_failed)
        self._update_apply_signals = AsyncTaskSignals(self)
        self._update_apply_signals.finished.connect(self._on_update_apply_finished)
        self._update_apply_signals.failed.connect(self._on_update_apply_failed)
        self._load_signals = AsyncTaskSignals(self)
        self._load_signals.finished.connect(self._on_load_finished)
        self._load_signals.failed.connect(self._on_load_failed)
        self._plan_signals = AsyncTaskSignals(self)
        self._plan_signals.finished.connect(self._on_plan_finished)
        self._plan_signals.failed.connect(self._on_plan_failed)
        self._apply_signals = AsyncTaskSignals(self)
        self._apply_signals.finished.connect(self._on_apply_finished)
        self._apply_signals.failed.connect(self._on_apply_failed)
        self._plan_meta: dict[int, tuple[str, str]] = {}
        self._apply_info_key: dict[int, str] = {}
        self._section.refresh_requested.connect(self.load)
        self._section.create_skill_requested.connect(self._on_create_skill_requested)
        self._section.skill_env_save_requested.connect(self.save_skill_env)
        self._section.skill_env_toggle_requested.connect(self.save_skill_env)
        self._section.skill_update_requested.connect(self.open_update_dialog)
        self._section.import_file_requested.connect(
            lambda scope: self._choose_import_source(scope, directory=False)
        )
        self._section.import_directory_requested.connect(
            lambda scope: self._choose_import_source(scope, directory=True)
        )
        self._section.import_apply_requested.connect(self.apply_import)
        self._section.remove_requested.connect(self.confirm_remove)
        self._section.skill_enabled_requested.connect(self.set_skill_enabled)
        self._section.action_enabled_requested.connect(self.set_action_enabled)

    @property
    def section(self) -> SkillsSettingsSection:
        return self._section

    @property
    def project_root(self) -> str:
        return self._project_root

    def set_project_root(self, root: str) -> None:
        self._project_root = str(root or "")
        self._section.set_project_root(self._project_root)

    def cancel(self) -> None:
        self._load_seq += 1
        self._plan_seq += 1
        self._apply_seq += 1
        self._update_read_seq += 1
        self._update_plan_seq += 1
        self._update_apply_seq += 1
        self._update_plan_meta.clear()
        self._plan_meta.clear()
        self._apply_info_key.clear()
        self._close_confirm()
        self._close_update_dialog()
        self._section.close_preview()

    # ── load ──────────────────────────────────────────────────────────────
    def load(self) -> None:
        self._load_seq += 1
        seq = self._load_seq
        root = self._project_root
        locale = current_language()
        service = self._service
        self._section.set_loading(True)

        def work() -> dict[str, Any]:
            return service.list_skills(root, include_disabled=True, locale=locale)

        submit(seq, work, self._load_signals)

    def _on_load_finished(self, seq: int, payload: object) -> None:
        if seq != self._load_seq:
            return
        self._section.set_loading(False)
        if not isinstance(payload, dict) or payload.get("status") != "ok":
            self._section.show_error(_error_text(payload))
            return
        if not self._section.error_notice.isVisible():
            self._section.clear_error()
        self._section.set_result(payload)

    def _on_load_failed(self, seq: int, error: object) -> None:
        if seq != self._load_seq:
            return
        self._section.set_loading(False)
        self._section.show_error(_error_text(error))

    # ── create skill entry ────────────────────────────────────────────────
    def _on_create_skill_requested(self, scope: str) -> None:
        scope_value = str(scope or "global").strip().lower()
        if scope_value not in ("global", "project"):
            scope_value = "global"
        project_root = self._project_root if scope_value == "project" else ""
        if scope_value == "project" and not project_root:
            self._section.show_error(tr("settings.skills_create_needs_project"))
            return
        self._section.clear_error()
        self.create_skill_requested.emit(scope_value, project_root)

    # ── environment variables ─────────────────────────────────────────────
    def save_skill_env(self, skill: str, values: dict[str, Any]) -> None:
        skill_name = str(skill or "")
        raw = dict(values or {})
        structured = any(
            key in raw for key in ("set", "remove", "disable", "enable")
        )
        if structured:
            updates: dict[str, Any] = {}
            set_entries = raw.get("set")
            if isinstance(set_entries, list):
                cleaned_set = [
                    dict(item)
                    for item in set_entries
                    if isinstance(item, dict)
                    and str(item.get("env_key") or "").strip()
                    and str(item.get("value") or "").strip()
                ]
                if cleaned_set:
                    updates["set"] = cleaned_set
            for key in ("remove", "disable", "enable"):
                if isinstance(raw.get(key), list) and raw.get(key):
                    updates[key] = list(raw.get(key) or [])
            if not updates:
                self._section.show_info(tr("settings.skills_env_no_changes"))
                return
        else:
            updates = {
                str(key): str(value)
                for key, value in raw.items()
                if str(key) and str(value).strip()
            }
            if not updates:
                self._section.show_info(tr("settings.skills_env_no_changes"))
                return
        if not skill_name:
            self._section.show_info(tr("settings.skills_env_no_changes"))
            return
        service = self._service
        self._section.clear_error()

        def work() -> dict[str, Any]:
            return service.save_env(skill_name, updates)

        self._submit_apply(work, "settings.skills_env_saved")

    # ── update existing skill ─────────────────────────────────────────────
    def open_update_dialog(self, skill: str, scope: str, base_revision: str) -> None:
        if not str(skill or "").strip() or not str(base_revision or "").strip():
            return
        self._close_update_dialog()
        dialog = SkillUpdateDialog(
            self._parent_widget,
            skill=skill,
            scope=scope,
            base_revision=base_revision,
        )
        dialog.preview_requested.connect(self._on_update_preview_requested)
        dialog.confirm_requested.connect(self._on_update_confirm_requested)
        dialog.browse_requested.connect(self._on_update_browse_requested)
        dialog.finished.connect(
            lambda _result, d=dialog: self._on_update_dialog_finished(d)
        )
        self._update_dialog = dialog
        self._update_skill = str(skill)
        self._update_scope = str(scope or "global")
        self._update_project_root = (
            self._project_root if self._update_scope == "project" else ""
        )
        self._update_plan_id = ""
        self._update_plan_meta.clear()
        self._update_read_seq += 1
        seq = self._update_read_seq
        service = self._service
        root = self._project_root if self._update_scope == "project" else ""
        skill_name = str(skill)
        self._update_read_signals_meta = getattr(self, "_update_read_signals_meta", {})
        self._update_read_signals_meta[seq] = skill_name

        def work() -> dict[str, Any]:
            return service.read_skill_file(root, skill_name, "SKILL.md")

        submit(seq, work, self._update_read_signals)
        dialog.open()

    def _on_update_read_finished(self, seq: int, payload: object) -> None:
        meta = getattr(self, "_update_read_signals_meta", {})
        skill_name = meta.pop(seq, "")
        dialog = self._update_dialog
        if (
            seq != self._update_read_seq
            or dialog is None
            or skill_name != self._update_skill
        ):
            return
        if isinstance(payload, dict) and payload.get("status") == "ok":
            dialog.set_edit_content(str(payload.get("content") or ""))

    def _on_update_read_failed(self, seq: int, _error: object) -> None:
        getattr(self, "_update_read_signals_meta", {}).pop(seq, None)

    def _on_update_browse_requested(self, kind: str) -> None:
        dialog = self._update_dialog
        if dialog is None:
            return
        if kind == "folder":
            path = QFileDialog.getExistingDirectory(
                self._parent_widget, tr("skill_update.browse_folder")
            )
        else:
            path, _selected = QFileDialog.getOpenFileName(
                self._parent_widget,
                tr("skill_update.browse_file"),
                "",
                "Skill pack (*.zip)",
            )
        if path:
            dialog.set_source_path(path)

    def _on_update_preview_requested(self, payload: object) -> None:
        dialog = self._update_dialog
        if dialog is None or not isinstance(payload, dict):
            return
        mode = str(payload.get("mode") or "edit")
        source = str(payload.get("source") or "")
        edit = payload.get("edit") if isinstance(payload.get("edit"), dict) else None
        if mode == "replace" and not source:
            dialog.set_plan(
                {"status": "blocked", "error_code": "skill.update-invalid", "errors": [tr("skill_update.source")]}
            )
            return
        self._update_plan_seq += 1
        seq = self._update_plan_seq
        skill_name = self._update_skill
        scope = self._update_scope
        project_root = self._update_project_root
        base_revision = dialog.base_revision
        locale = current_language()
        service = self._service
        self._update_plan_meta[seq] = {
            "skill": skill_name,
            "scope": scope,
            "project_root": project_root,
            "base_revision": base_revision,
        }

        def work() -> dict[str, Any]:
            return service.update_plan(
                skill_name,
                base_revision,
                mode=mode,
                scope=scope,
                project_root=project_root,
                source=source if mode == "replace" else "",
                edit=edit if mode == "edit" and isinstance(edit, dict) else None,
                locale=locale,
            )

        submit(seq, work, self._update_plan_signals)

    def _on_update_plan_finished(self, seq: int, payload: object) -> None:
        meta = self._update_plan_meta.pop(seq, None)
        dialog = self._update_dialog
        if meta is None or dialog is None:
            return
        if seq != self._update_plan_seq or meta.get("skill") != self._update_skill:
            return
        if isinstance(payload, dict) and payload.get("status") == "preview":
            self._update_plan_id = str(payload.get("plan_id") or "")
            dialog.set_plan(payload)
            return
        self._update_plan_id = ""
        dialog.set_plan(payload if isinstance(payload, dict) else {"status": "blocked"})

    def _on_update_plan_failed(self, seq: int, error: object) -> None:
        self._update_plan_meta.pop(seq, None)
        dialog = self._update_dialog
        if seq != self._update_plan_seq or dialog is None:
            return
        dialog.set_plan({"status": "blocked", "errors": [str(error) or tr("common.unknown_error")]})

    def _on_update_confirm_requested(self) -> None:
        dialog = self._update_dialog
        if dialog is None or not self._update_plan_id:
            return
        self._update_apply_seq += 1
        seq = self._update_apply_seq
        plan_id = self._update_plan_id
        scope = self._update_scope
        project_root = self._update_project_root
        service = self._service

        def work() -> dict[str, Any]:
            return service.update_apply(
                plan_id,
                confirm=True,
                scope=scope,
                project_root=project_root,
            )

        submit(seq, work, self._update_apply_signals)

    def _on_update_apply_finished(self, seq: int, payload: object) -> None:
        dialog = self._update_dialog
        if seq != self._update_apply_seq or dialog is None:
            return
        if isinstance(payload, dict) and payload.get("status") == "ok":
            self._update_plan_id = ""
            self._section.clear_error()
            self._section.show_info(tr("settings.skills_updated"))
            dialog.accept()
            self.skills_changed.emit()
            self.load()
            return
        dialog.set_plan(payload if isinstance(payload, dict) else {"status": "blocked"})

    def _on_update_apply_failed(self, seq: int, error: object) -> None:
        dialog = self._update_dialog
        if seq != self._update_apply_seq or dialog is None:
            return
        dialog.set_plan({"status": "blocked", "errors": [str(error) or tr("common.unknown_error")]})

    def _on_update_dialog_finished(self, dialog: SkillUpdateDialog) -> None:
        if self._update_dialog is dialog:
            self._update_dialog = None
            self._update_plan_id = ""
        try:
            dialog.deleteLater()
        except RuntimeError:
            pass

    def _close_update_dialog(self) -> None:
        dialog = self._update_dialog
        if dialog is None:
            return
        self._update_dialog = None
        self._update_plan_id = ""
        try:
            dialog.close()
            dialog.deleteLater()
        except RuntimeError:
            pass

    # ── import ────────────────────────────────────────────────────────────
    def _choose_import_source(self, scope: str, *, directory: bool) -> None:
        if directory:
            path = QFileDialog.getExistingDirectory(
                self._parent_widget,
                tr("settings.skills_choose_folder"),
            )
        else:
            path, _selected = QFileDialog.getOpenFileName(
                self._parent_widget,
                tr("settings.skills_choose_zip"),
                "",
                "Skill pack (*.zip)",
            )
        if path:
            self.request_import_plan(path, scope)

    def request_import_plan(self, source: str, scope: str) -> None:
        scope_value = str(scope or "global")
        project_root = self._project_root if scope_value == "project" else ""
        self._plan_seq += 1
        seq = self._plan_seq
        self._plan_meta[seq] = (scope_value, project_root)
        locale = current_language()
        service = self._service
        self._section.clear_error()
        self._section.show_info(tr("settings.skills_planning"))

        def work() -> dict[str, Any]:
            return service.import_plan(
                source,
                scope_value,
                project_root=project_root,
                locale=locale,
            )

        submit(seq, work, self._plan_signals)

    def _on_plan_finished(self, seq: int, payload: object) -> None:
        meta = self._plan_meta.pop(seq, None)
        if meta is None:
            return
        if seq != self._plan_seq:
            return
        scope, project_root = meta
        self._section.show_info("")
        if not isinstance(payload, dict) or payload.get("status") != "preview":
            self._section.show_error(_error_text(payload))
            return
        self._section.show_import_preview(
            payload,
            scope=scope,
            project_root=project_root,
        )

    def _on_plan_failed(self, seq: int, error: object) -> None:
        self._plan_meta.pop(seq, None)
        if seq != self._plan_seq:
            return
        self._section.show_info("")
        self._section.show_error(_error_text(error))

    def apply_import(self, plan_id: str, scope: str, project_root: str) -> None:
        self._apply_seq += 1
        seq = self._apply_seq
        self._apply_info_key[seq] = "settings.skills_applied"
        service = self._service

        def work() -> dict[str, Any]:
            return service.import_apply(
                plan_id,
                confirm=True,
                scope=scope,
                project_root=project_root,
            )

        submit(seq, work, self._apply_signals)

    # ── enable / disable / remove ─────────────────────────────────────────
    def set_skill_enabled(self, skill: str, scope: str, enabled: bool) -> None:
        scope_value = str(scope or "global")
        project_root = self._project_root if scope_value == "project" else ""
        service = self._service

        def work() -> dict[str, Any]:
            plan = service.set_enabled_plan(
                scope=scope_value,
                skill=skill,
                enabled=bool(enabled),
                project_root=project_root,
            )
            if not isinstance(plan, dict) or plan.get("status") != "preview":
                return plan if isinstance(plan, dict) else {"status": "blocked"}
            return service.set_enabled_apply(
                str(plan.get("plan_id") or ""),
                confirm=True,
                scope=scope_value,
                project_root=project_root,
            )

        self._submit_apply(work, "settings.skills_applied")

    def set_action_enabled(self, action_id: str, enabled: bool) -> None:
        service = self._service

        def work() -> dict[str, Any]:
            plan = service.set_enabled_plan(
                scope="global",
                action_id=action_id,
                enabled=bool(enabled),
            )
            if not isinstance(plan, dict) or plan.get("status") != "preview":
                return plan if isinstance(plan, dict) else {"status": "blocked"}
            return service.set_enabled_apply(
                str(plan.get("plan_id") or ""),
                confirm=True,
                scope="global",
            )

        self._submit_apply(work, "settings.skills_applied")

    def confirm_remove(self, skill: str, scope: str) -> None:
        if self._confirm_dialog is not None:
            return
        dialog = ConfirmDialog(
            self._parent_widget,
            title_key="settings.skills_remove_title",
            message_key="settings.skills_remove_message",
            message_kwargs={"name": skill},
            confirm_key="settings.skills_remove_confirm",
            busy_key="settings.skills_remove_busy",
            danger=True,
        )
        self._confirm_dialog = dialog
        dialog.confirmed.connect(
            lambda name=skill, target_scope=scope, dlg=dialog: self._on_remove_confirmed(
                name, target_scope, dlg
            )
        )
        dialog.finished.connect(lambda _result, dlg=dialog: self._on_confirm_finished(dlg))
        dialog.open()

    def _on_remove_confirmed(self, skill: str, scope: str, dialog: ConfirmDialog) -> None:
        dialog.accept()
        self._on_confirm_finished(dialog)
        scope_value = str(scope or "global")
        project_root = self._project_root if scope_value == "project" else ""
        service = self._service

        def work() -> dict[str, Any]:
            plan = service.remove_plan(
                skill,
                scope=scope_value,
                project_root=project_root,
            )
            if not isinstance(plan, dict) or plan.get("status") != "preview":
                return plan if isinstance(plan, dict) else {"status": "blocked"}
            return service.remove_apply(
                str(plan.get("plan_id") or ""),
                confirm=True,
                scope=scope_value,
                project_root=project_root,
            )

        self._submit_apply(work, "settings.skills_removed")

    def _on_confirm_finished(self, dialog: ConfirmDialog) -> None:
        if self._confirm_dialog is dialog:
            self._confirm_dialog = None
        try:
            dialog.deleteLater()
        except RuntimeError:
            pass

    def _close_confirm(self) -> None:
        dialog = self._confirm_dialog
        if dialog is None:
            return
        self._confirm_dialog = None
        try:
            dialog.close()
            dialog.deleteLater()
        except RuntimeError:
            pass

    def _submit_apply(self, work, info_key: str) -> None:
        self._apply_seq += 1
        seq = self._apply_seq
        self._apply_info_key[seq] = info_key
        self._section.clear_error()
        submit(seq, work, self._apply_signals)

    def _on_apply_finished(self, seq: int, payload: object) -> None:
        info_key = self._apply_info_key.pop(seq, "settings.skills_applied")
        if seq != self._apply_seq:
            return
        if not isinstance(payload, dict) or payload.get("status") != "ok":
            self._section.set_loading(False)
            self._section.show_error(_error_text(payload))
            return
        self._section.clear_error()
        self._section.show_info(tr(info_key))
        self.skills_changed.emit()
        self.load()

    def _on_apply_failed(self, seq: int, error: object) -> None:
        self._apply_info_key.pop(seq, None)
        if seq != self._apply_seq:
            return
        self._section.set_loading(False)
        self._section.show_error(_error_text(error))


__all__ = ["SkillsController"]
