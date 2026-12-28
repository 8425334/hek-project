"""Requirement detail work area shown on the dedicated detail page."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...i18n import language_manager, tr
from ...theme import M3
from ...services.core_i18n import localize_diagnostic
from ...ui.style import make_button, make_label, set_label_color


class RequirementDetailView(QWidget):
    validate_requested = Signal(str)
    run_gates_requested = Signal(str, str)
    archive_requested = Signal(str)
    approve_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._requirement: dict[str, Any] | None = None
        self._busy = False
        self._loading = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        self.loading_label = make_label(
            "", "body_medium", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        self.loading_label.setVisible(False)
        layout.addWidget(self.loading_label)

        self.result_label = make_label("", "body_medium", parent=self, wrap=True)
        self.result_label.setVisible(False)
        layout.addWidget(self.result_label)

        self.body = QWidget(self)
        body_layout = QVBoxLayout(self.body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(8)
        self.detail_title_label = make_label("", "title_medium", parent=self.body)
        body_layout.addWidget(self.detail_title_label)
        self.artifacts_label = make_label(
            "", "body_medium", color=M3["on_surface_variant"], parent=self.body, wrap=True
        )
        body_layout.addWidget(self.artifacts_label)
        self.tasks_label = make_label("", "body_medium", parent=self.body, wrap=True)
        body_layout.addWidget(self.tasks_label)
        self.governance_label = make_label(
            "", "body_medium", color=M3["on_surface_variant"], parent=self.body, wrap=True
        )
        body_layout.addWidget(self.governance_label)
        self.approval_label = make_label(
            "", "body_medium", color=M3["on_surface_variant"], parent=self.body, wrap=True
        )
        body_layout.addWidget(self.approval_label)

        self.phases_title = make_label("", "title_small", parent=self.body)
        body_layout.addWidget(self.phases_title)
        self.phases_list = QListWidget(self.body)
        self.phases_list.setObjectName("lifecyclePhaseList")
        self.phases_list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.phases_list.setMinimumHeight(140)
        body_layout.addWidget(self.phases_list, 1)

        actions_row = QHBoxLayout()
        actions_row.setContentsMargins(0, 0, 0, 0)
        actions_row.setSpacing(8)
        self.approve_button = make_button(
            "",
            "tonal",
            self._emit_approve,
            parent=self.body,
            object_name="lifecycleApproveButton",
        )
        self.validate_button = make_button(
            "",
            "outlined",
            self._emit_validate,
            parent=self.body,
            object_name="lifecycleValidateButton",
        )
        self.review_gates_button = make_button(
            "",
            "outlined",
            lambda: self._emit_gates("review"),
            parent=self.body,
            object_name="lifecycleReviewGatesButton",
        )
        self.archive_button = make_button(
            "",
            "outlined",
            self._emit_archive,
            parent=self.body,
            object_name="lifecycleArchiveButton",
        )
        for button in (
            self.approve_button,
            self.validate_button,
            self.review_gates_button,
            self.archive_button,
        ):
            actions_row.addWidget(button)
        actions_row.addStretch(1)
        body_layout.addLayout(actions_row)
        layout.addWidget(self.body, 1)
        self.body.setVisible(False)

        language_manager.language_changed.connect(self.retranslate)
        self.retranslate()

    # ── data access ───────────────────────────────────────────────────────
    def current_requirement_id(self) -> str:
        requirement = self._requirement
        if not isinstance(requirement, dict):
            return ""
        return str(requirement.get("requirement_id") or "")

    def current_requirement(self) -> dict[str, Any] | None:
        return dict(self._requirement) if isinstance(self._requirement, dict) else None

    # ── states ────────────────────────────────────────────────────────────
    def set_loading(self, text: str = "") -> None:
        self._loading = True
        self.loading_label.setText(text or tr("lifecycle.detail.loading"))
        self.loading_label.setVisible(True)
        self.body.setVisible(False)
        self.set_busy(True)

    def set_error(self, message: str) -> None:
        self._loading = False
        self.loading_label.setVisible(False)
        self.body.setVisible(False)
        self.set_busy(False)
        self.set_result(str(message or tr("common.unknown_error")), error=True)

    def set_requirement(self, requirement: dict[str, Any]) -> None:
        self._loading = False
        self.loading_label.setVisible(False)
        self._requirement = dict(requirement)
        self.body.setVisible(True)
        self._render_detail()

    def set_result(self, text: str, *, error: bool = False) -> None:
        self.result_label.setText(text)
        set_label_color(self.result_label, M3["error"] if error else M3["primary"])
        self.result_label.setVisible(bool(text))

    def set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        self._sync_buttons()

    # ── signals ───────────────────────────────────────────────────────────
    def _emit_validate(self) -> None:
        requirement_id = self.current_requirement_id()
        if requirement_id:
            self.validate_requested.emit(requirement_id)

    def _emit_gates(self, stage: str) -> None:
        requirement_id = self.current_requirement_id()
        if requirement_id:
            self.run_gates_requested.emit(requirement_id, stage)

    def _emit_archive(self) -> None:
        requirement_id = self.current_requirement_id()
        if requirement_id:
            self.archive_requested.emit(requirement_id)

    def _emit_approve(self) -> None:
        requirement_id = self.current_requirement_id()
        if requirement_id:
            self.approve_requested.emit(requirement_id)

    # ── rendering ─────────────────────────────────────────────────────────
    @staticmethod
    def _has_pending_approval(requirement: dict[str, Any] | None) -> bool:
        if not isinstance(requirement, dict):
            return False
        projects = requirement.get("projects") if isinstance(requirement.get("projects"), list) else []
        for project in projects:
            if not isinstance(project, dict) or project.get("status") != "active":
                continue
            approval = project.get("approval")
            if isinstance(approval, dict) and not approval.get("ok"):
                return True
        return False

    def _status_label(self, status: str) -> str:
        key = f"lifecycle.change_status.{status}"
        translated = tr(key)
        return status if translated == key else translated

    def _sync_buttons(self) -> None:
        has_requirement = bool(self.current_requirement_id())
        enabled = has_requirement and not self._busy
        for button in (
            self.validate_button,
            self.review_gates_button,
            self.archive_button,
        ):
            button.setEnabled(enabled)
        self.approve_button.setEnabled(
            enabled and self._has_pending_approval(self.current_requirement())
        )

    def _render_phases(self, phases: list[Any]) -> None:
        self.phases_list.clear()
        for phase in phases:
            if not isinstance(phase, dict):
                continue
            name = str(phase.get("phase") or "")
            status = (
                tr("lifecycle.phase_passed")
                if phase.get("ok")
                else tr("lifecycle.phase_blocked")
            )
            row = QListWidgetItem(tr("lifecycle.phase_item", phase=name, status=status))
            diagnostics = phase.get("diagnostics")
            if isinstance(diagnostics, list) and diagnostics:
                row.setToolTip(
                    "\n".join(f"• {localize_diagnostic(item)}" for item in diagnostics)
                )
            self.phases_list.addItem(row)

    def _render_detail(self) -> None:
        requirement = self._requirement
        if not isinstance(requirement, dict):
            self.detail_title_label.setText("")
            self.artifacts_label.setText("")
            self.tasks_label.setText("")
            self.governance_label.setText("")
            self.approval_label.setText("")
            self.phases_list.clear()
            self._sync_buttons()
            return
        requirement_id = str(requirement.get("requirement_id") or "")
        next_phase = requirement.get("next_phase")
        next_text = str(next_phase) if next_phase else tr("lifecycle.status_done")
        projects = (
            requirement.get("projects")
            if isinstance(requirement.get("projects"), list)
            else []
        )
        if len(projects) > 1:
            self.detail_title_label.setText(
                tr(
                    "lifecycle.requirement_detail_title",
                    requirement_id=requirement_id,
                    next=next_text,
                )
            )
            lines = [tr("lifecycle.requirement_projects", count=len(projects))]
            for project in projects:
                if not isinstance(project, dict):
                    continue
                lines.append(
                    tr(
                        "lifecycle.requirement_project_line",
                        unit_id=str(project.get("unit_id") or ""),
                        change_id=str(project.get("change_id") or ""),
                        role=str(project.get("role") or ""),
                        status=self._status_label(str(project.get("status") or "")),
                    )
                )
            self.artifacts_label.setText("\n".join(lines))
        else:
            self.detail_title_label.setText(
                tr("lifecycle.detail_title", change_id=requirement_id, next=next_text)
            )
            artifacts = (
                requirement.get("artifacts")
                if isinstance(requirement.get("artifacts"), dict)
                else {}
            )
            flags = [
                tr("lifecycle.artifact_proposal") if artifacts.get("proposal") else None,
                tr("lifecycle.artifact_design") if artifacts.get("design") else None,
                tr("lifecycle.artifact_tasks") if artifacts.get("tasks") else None,
            ]
            spec_count = (
                len(artifacts.get("specs") or [])
                if isinstance(artifacts.get("specs"), list)
                else 0
            )
            if spec_count:
                flags.append(tr("lifecycle.artifact_specs", count=spec_count))
            if artifacts.get("governance"):
                flags.append(tr("lifecycle.artifact_governance"))
            self.artifacts_label.setText(
                tr("lifecycle.detail_artifacts")
                + ": "
                + (", ".join(flag for flag in flags if flag) or tr("core.none"))
            )
        tasks = requirement.get("tasks") if isinstance(requirement.get("tasks"), dict) else {}
        self.tasks_label.setText(
            tr(
                "lifecycle.detail_tasks",
                completed=int(tasks.get("completed", 0)),
                total=int(tasks.get("total", 0)),
            )
        )
        governance_raw = requirement.get("governance_ok")
        if governance_raw is None:
            gov_status = tr("lifecycle.status_absent")
        else:
            gov_status = (
                tr("lifecycle.status_ok")
                if governance_raw
                else tr("lifecycle.status_blocked")
            )
        self.governance_label.setText(
            tr("lifecycle.detail_governance", status=gov_status)
        )
        if len(projects) > 1:
            app_status = (
                tr("lifecycle.status_ok")
                if requirement.get("approval_ok")
                else tr("lifecycle.status_pending")
            )
            self.approval_label.setText(
                tr("lifecycle.requirement_approval", status=app_status)
            )
        else:
            project = projects[0] if projects and isinstance(projects[0], dict) else {}
            approval = project.get("approval") if isinstance(project.get("approval"), dict) else None
            if approval is not None:
                app_status = (
                    tr("lifecycle.status_ok")
                    if approval.get("ok")
                    else tr("lifecycle.status_pending")
                )
                self.approval_label.setText(
                    tr(
                        "lifecycle.detail_approval",
                        scope=str(approval.get("scope") or "design"),
                        status=app_status,
                    )
                )
            else:
                self.approval_label.setText("")
        self._render_phases(
            requirement.get("phases")
            if isinstance(requirement.get("phases"), list)
            else []
        )
        self._sync_buttons()

    def retranslate(self, *_args: object) -> None:
        if self._loading:
            self.loading_label.setText(tr("lifecycle.detail.loading"))
        self.phases_title.setText(tr("lifecycle.phases_title"))
        self.approve_button.setText(tr("lifecycle.action_approve"))
        self.validate_button.setText(tr("lifecycle.action_validate"))
        self.review_gates_button.setText(tr("lifecycle.action_review_gates"))
        self.archive_button.setText(tr("lifecycle.action_archive"))
        self._render_detail()
