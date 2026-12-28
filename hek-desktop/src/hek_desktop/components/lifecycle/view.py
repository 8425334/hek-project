"""Unified requirement list/detail view with intent signals only.

Single-project changes and multi-repo requirements share one structure
(``requirement_id`` + ``projects``); the view renders both identically and
emits requirement ids for Validate / Run review gates / Archive / Approve.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...i18n import language_manager, tr
from ...services.core_i18n import localize_diagnostic
from ...theme import M3
from ...ui.style import make_button, make_label, set_label_color

PHASES: tuple[str, ...] = (
    "EXPLORE",
    "PROPOSE",
    "DESIGN",
    "EXECUTE",
    "REVIEW",
    "SYNC",
    "ARCHIVE",
)


class LifecycleView(QWidget):
    refresh_requested = Signal()
    create_requested = Signal()
    filter_toggled = Signal(bool)
    validate_requested = Signal(str)
    run_gates_requested = Signal(str, str)
    archive_requested = Signal(str)
    approve_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._overview: dict[str, Any] = {}
        self._requirements: list[dict[str, Any]] = []
        self._by_id: dict[str, dict[str, Any]] = {}
        self._selected_id = ""
        self._busy = False
        self._loading = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(0, 0, 0, 0)
        toolbar.setSpacing(8)
        self.summary_label = make_label("", "title_small", parent=self)
        toolbar.addWidget(self.summary_label, 0, Qt.AlignmentFlag.AlignVCenter)
        toolbar.addStretch(1)
        self.filter_button = make_button(
            "",
            "outlined",
            None,
            parent=self,
            object_name="lifecycleFilterButton",
        )
        self.filter_button.setCheckable(True)
        self.filter_button.toggled.connect(self._on_filter_toggled)
        self.refresh_button = make_button(
            "",
            "outlined",
            self.refresh_requested.emit,
            parent=self,
            object_name="lifecycleRefreshButton",
        )
        self.create_button = make_button(
            "",
            "primary",
            self.create_requested.emit,
            parent=self,
            object_name="lifecycleNewChangeButton",
        )
        toolbar.addWidget(self.filter_button)
        toolbar.addWidget(self.refresh_button)
        toolbar.addWidget(self.create_button)
        layout.addLayout(toolbar)

        self.loading_label = make_label(
            "", "body_medium", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        self.loading_label.setVisible(False)
        layout.addWidget(self.loading_label)

        self.result_label = make_label("", "body_medium", parent=self, wrap=True)
        self.result_label.setVisible(False)
        layout.addWidget(self.result_label)

        self.empty_label = make_label(
            "", "body_medium", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        self.empty_label.setVisible(False)
        layout.addWidget(self.empty_label)

        self.body = QWidget(self)
        body_layout = QHBoxLayout(self.body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(12)

        self.change_list = QListWidget(self.body)
        self.change_list.setObjectName("lifecycleChangeList")
        self.change_list.setMinimumWidth(240)
        self.change_list.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self.change_list.currentItemChanged.connect(self._on_selection_changed)
        body_layout.addWidget(self.change_list, 1)

        detail = QWidget(self.body)
        detail_layout = QVBoxLayout(detail)
        detail_layout.setContentsMargins(12, 0, 0, 0)
        detail_layout.setSpacing(8)
        self.detail_title_label = make_label("", "title_medium", parent=detail)
        detail_layout.addWidget(self.detail_title_label)
        self.artifacts_label = make_label(
            "", "body_medium", color=M3["on_surface_variant"], parent=detail, wrap=True
        )
        detail_layout.addWidget(self.artifacts_label)
        self.tasks_label = make_label("", "body_medium", parent=detail, wrap=True)
        detail_layout.addWidget(self.tasks_label)
        self.governance_label = make_label(
            "", "body_medium", color=M3["on_surface_variant"], parent=detail, wrap=True
        )
        detail_layout.addWidget(self.governance_label)
        self.approval_label = make_label(
            "", "body_medium", color=M3["on_surface_variant"], parent=detail, wrap=True
        )
        detail_layout.addWidget(self.approval_label)

        self.phases_title = make_label("", "title_small", parent=detail)
        detail_layout.addWidget(self.phases_title)
        self.phases_list = QListWidget(detail)
        self.phases_list.setObjectName("lifecyclePhaseList")
        self.phases_list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.phases_list.setMinimumHeight(140)
        detail_layout.addWidget(self.phases_list, 1)

        actions_row = QHBoxLayout()
        actions_row.setContentsMargins(0, 0, 0, 0)
        actions_row.setSpacing(8)
        self.approve_button = make_button(
            "",
            "tonal",
            self._emit_approve,
            parent=detail,
            object_name="lifecycleApproveButton",
        )
        self.validate_button = make_button(
            "",
            "outlined",
            self._emit_validate,
            parent=detail,
            object_name="lifecycleValidateButton",
        )
        self.review_gates_button = make_button(
            "",
            "outlined",
            lambda: self._emit_gates("review"),
            parent=detail,
            object_name="lifecycleReviewGatesButton",
        )
        self.archive_button = make_button(
            "",
            "outlined",
            self._emit_archive,
            parent=detail,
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
        detail_layout.addLayout(actions_row)

        body_layout.addWidget(detail, 3)
        layout.addWidget(self.body, 1)

        language_manager.language_changed.connect(self.retranslate)
        self.retranslate()

    # ── data access ───────────────────────────────────────────────────────
    @property
    def requirements(self) -> list[dict[str, Any]]:
        return list(self._requirements)

    def current_requirement_id(self) -> str:
        item = self.change_list.currentItem()
        if item is not None:
            value = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(value, str) and value:
                return value
        return self._selected_id

    def current_requirement(self) -> dict[str, Any] | None:
        return self._by_id.get(self.current_requirement_id())

    def select_requirement(self, requirement_id: str) -> None:
        for index in range(self.change_list.count()):
            item = self.change_list.item(index)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == requirement_id:
                self.change_list.setCurrentItem(item)
                return

    # ── states ────────────────────────────────────────────────────────────
    def set_loading(self, text: str = "") -> None:
        self._loading = True
        self.loading_label.setText(text or tr("lifecycle.loading"))
        self.loading_label.setVisible(True)
        self.change_list.setVisible(False)
        self.body.setVisible(False)
        self.empty_label.setVisible(False)
        self.set_busy(True)

    def set_error(self, message: str) -> None:
        self._loading = False
        self.loading_label.setVisible(False)
        self.empty_label.setVisible(False)
        self.body.setVisible(False)
        self.set_busy(False)
        self.set_result(str(message or tr("common.unknown_error")), error=True)

    def set_data(self, overview: dict[str, Any], *, select: str | None = None) -> None:
        self._loading = False
        self.loading_label.setVisible(False)
        self._overview = dict(overview or {})
        raw = self._overview.get("requirements")
        self._requirements = (
            [
                dict(item)
                for item in raw
                if isinstance(item, dict) and item.get("requirement_id")
            ]
            if isinstance(raw, list)
            else []
        )
        self._by_id = {
            str(item["requirement_id"]): item for item in self._requirements
        }
        wanted = select if select is not None else (self._selected_id or "")
        self.change_list.blockSignals(True)
        self.change_list.clear()
        for item in self._requirements:
            row = QListWidgetItem()
            row.setData(Qt.ItemDataRole.UserRole, str(item["requirement_id"]))
            self.change_list.addItem(row)
        self.change_list.blockSignals(False)
        if not self._requirements:
            self._selected_id = ""
            self.change_list.setVisible(False)
            self.body.setVisible(False)
            self.empty_label.setVisible(True)
        else:
            self.change_list.setVisible(True)
            self.body.setVisible(True)
            self.empty_label.setVisible(False)
            target = wanted if wanted in self._by_id else str(self._requirements[0]["requirement_id"])
            self.select_requirement(target)
        self._render_all()

    def set_result(self, text: str, *, error: bool = False) -> None:
        self.result_label.setText(text)
        set_label_color(self.result_label, M3["error"] if error else M3["primary"])
        self.result_label.setVisible(bool(text))

    def set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        has_items = bool(self._requirements)
        self.refresh_button.setEnabled(not self._busy)
        self.create_button.setEnabled(not self._busy)
        self.filter_button.setEnabled(not self._busy)
        self.change_list.setEnabled(not self._busy)
        has_selection = bool(self.current_requirement_id())
        self._sync_buttons(has_items and has_selection)

    def _sync_buttons(self, has_selection: bool | None = None) -> None:
        if has_selection is None:
            has_selection = bool(self.current_requirement_id()) and bool(self._requirements)
        enabled = has_selection and not self._busy
        for button in (
            self.validate_button,
            self.review_gates_button,
            self.archive_button,
        ):
            button.setEnabled(enabled)
        requirement = self.current_requirement()
        self.approve_button.setEnabled(enabled and self._has_pending_approval(requirement))

    # ── signals ───────────────────────────────────────────────────────────
    def _on_filter_toggled(self, checked: bool) -> None:
        self._update_filter_text(checked)
        self.filter_toggled.emit(bool(checked))

    def _update_filter_text(self, checked: bool) -> None:
        self.filter_button.setText(
            tr("lifecycle.filter_only_project")
            if checked
            else tr("lifecycle.filter_show_all")
        )

    def _on_selection_changed(self, *_args: object) -> None:
        requirement_id = self.current_requirement_id()
        self._selected_id = requirement_id
        self._render_detail()
        self._sync_buttons()
        _ = requirement_id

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

    def _render_all(self) -> None:
        for index in range(self.change_list.count()):
            item = self.change_list.item(index)
            if item is None:
                continue
            requirement_id = str(item.data(Qt.ItemDataRole.UserRole) or "")
            requirement = self._by_id.get(requirement_id) or {}
            next_phase = requirement.get("next_phase")
            next_text = str(next_phase) if next_phase else tr("lifecycle.status_done")
            tasks = (
                requirement.get("tasks")
                if isinstance(requirement.get("tasks"), dict)
                else {}
            )
            projects = (
                requirement.get("projects")
                if isinstance(requirement.get("projects"), list)
                else []
            )
            if len(projects) > 1:
                item.setText(
                    tr(
                        "lifecycle.requirement_item_text",
                        requirement_id=requirement_id,
                        projects=len(projects),
                        next=next_text,
                        completed=int(tasks.get("completed", 0)),
                        total=int(tasks.get("total", 0)),
                    )
                )
            else:
                item.setText(
                    tr(
                        "lifecycle.item_text",
                        change_id=requirement_id,
                        next=next_text,
                        completed=int(tasks.get("completed", 0)),
                        total=int(tasks.get("total", 0)),
                    )
                )
        self._render_detail()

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
        requirement = self.current_requirement()
        if not isinstance(requirement, dict):
            self.detail_title_label.setText("")
            self.artifacts_label.setText("")
            self.tasks_label.setText("")
            self.governance_label.setText("")
            self.approval_label.setText("")
            self.phases_list.clear()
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
            self.loading_label.setText(tr("lifecycle.loading"))
        count = int(
            self._overview.get("count", len(self._requirements)) or 0
        )
        self.summary_label.setText(tr("lifecycle.summary", count=count))
        self._update_filter_text(self.filter_button.isChecked())
        self.refresh_button.setText(tr("lifecycle.refresh"))
        self.create_button.setText(tr("lifecycle.new_change"))
        self.empty_label.setText(
            tr("lifecycle.empty_title") + " — " + tr("lifecycle.empty_hint")
        )
        self.phases_title.setText(tr("lifecycle.phases_title"))
        self.approve_button.setText(tr("lifecycle.action_approve"))
        self.validate_button.setText(tr("lifecycle.action_validate"))
        self.review_gates_button.setText(tr("lifecycle.action_review_gates"))
        self.archive_button.setText(tr("lifecycle.action_archive"))
        self._render_all()
