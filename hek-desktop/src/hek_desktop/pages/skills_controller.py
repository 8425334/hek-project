"""Async controller for the Skills and extensions settings section."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QFileDialog, QWidget

from ..async_task import AsyncTaskSignals, submit
from ..components.confirm_dialog import ConfirmDialog
from ..components.settings.skills_section import SkillsSettingsSection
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
        self._plan_meta.clear()
        self._apply_info_key.clear()
        self._close_confirm()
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
        updates = {
            str(key): str(value)
            for key, value in (values or {}).items()
            if str(key) and str(value).strip()
        }
        if not skill_name or not updates:
            self._section.show_info(tr("settings.skills_env_no_changes"))
            return
        service = self._service
        self._section.clear_error()

        def work() -> dict[str, Any]:
            return service.save_env(skill_name, updates)

        self._submit_apply(work, "settings.skills_env_saved")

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
