"""HEK onboarding wizard dialog for a workspace (single- or multi-repo).

Three steps: Configure (detection summary + configuration) -> Review ->
Integrate (running view switching to the Done view on success).
Entering Integrate applies the plan(s) and starts the selected agent CLI
automatically. Any integration failure, or closing the window during
integration, rolls the project(s) back to the pre-onboarding backup.
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QDialog, QHBoxLayout, QStackedWidget, QVBoxLayout, QWidget

from ...async_task import AsyncTaskSignals, submit
from ...i18n import language_manager, tr
from ...services.core_i18n import (
    localize_check_message,
    localize_check_name,
    localize_core_text,
    localize_diagnostic,
)
from ...services.agent_cli import AGENT_SPECS, agent_argv
from ...services.agent_language import agent_language_instruction
from ...services.desktop_request_service import DesktopRequestService
from ...services.onboarding_service import OnboardingService
from ...services.project_service import Project
from ...services.workspace_service import Workspace
from ...theme import M3
from ...ui.style import apply_style, make_button, make_label
from ..desktop_requests import PromptHost
from ..terminal.widget import SessionFactory
from .agent_monitor import AgentRunMonitor
from .complete_step import CompleteStep
from .configure_step import ConfigureStep
from .inspect_step import InspectStep
from .integrating_step import IntegratingStep
from .review_step import ReviewStep
from .stepper import OnboardingStepper

_PAGE_CONFIGURE, _PAGE_REVIEW, _PAGE_RESULT = 0, 1, 2


def _sanitize_unit_id(name: str) -> str:
    cleaned = re.sub(r"[^a-z0-9-]+", "-", (name or "").strip().lower()).strip("-")
    if not cleaned:
        return "unit"
    if len(cleaned) < 2:
        cleaned += "1"
    return cleaned[:64]


def blocked_state_diagnostic(project_name: str, state: str) -> dict[str, object]:
    """Build a localizable blocked diagnostic for a project state that needs manual action."""
    return {
        "code": "onboarding.blocked-state",
        "level": "blocked",
        "area": "onboarding",
        "project": project_name,
        "state": state,
        "message": f"{project_name}: {state}",
    }


class OnboardingWizard(QDialog):
    completed = Signal()

    def __init__(
        self,
        parent: QWidget | None,
        workspace: Workspace,
        project: Project,
        service: OnboardingService,
        terminal_session_factory: SessionFactory | None = None,
        *,
        projects: list[Project] | None = None,
        initial_agent: str | None = None,
        initial_tier: int | None = None,
        initial_primary: bool | None = None,
        initial_unit_id: str | None = None,
        desktop_request_service: Any | None = None,
    ) -> None:
        super().__init__(parent)
        self._workspace = workspace
        self._project = project
        self._projects: list[Project] = list(projects) if projects else [project]
        self._initial_primary = initial_primary
        self._initial_unit_id = initial_unit_id
        self._primary_path = project.path
        self._applied_entries: list[tuple[str, str]] = []
        self._service = service
        self._terminal_session_factory = terminal_session_factory
        self._desktop_request_service = desktop_request_service
        self._prompt_host: PromptHost | None = None
        self._prompt_session_id = ""
        self._seq = 0
        self._recheck_seq = 0
        self._rollback_seq = 0
        self._step = _PAGE_CONFIGURE
        self._detect_data: dict[str, object] | None = None
        self._plan_data: dict[str, object] | None = None
        self._can_advance = False
        self._busy_plan = False
        self._busy_apply = False
        self._retrying_integration = False
        self._handoff: dict[str, object] = {}
        self._plan_params: dict[str, object] = {}
        self._apply_outcome: dict[str, object] | None = None
        self._apply_backup_id = ""
        self._pending_retry_reasons: list[str] = []
        self._files_applied = False
        self._rolled_back = False
        self._integration_complete = False
        self._agent_phase = "idle"
        self._agent_failure_reasons: list[str] = []
        self._failure_check_payload: dict[str, object] | None = None
        self._agent_id = ""
        self._agent_label = ""
        self._agent_argv: list[str] = []
        self._close_requested = False
        self._close_allowed = False

        self._detect_signals = AsyncTaskSignals(self)
        self._detect_signals.finished.connect(self._on_detect_finished)
        self._detect_signals.failed.connect(self._on_detect_failed)
        self._plan_signals = AsyncTaskSignals(self)
        self._plan_signals.finished.connect(self._on_plan_finished)
        self._plan_signals.failed.connect(self._on_plan_failed)
        self._apply_signals = AsyncTaskSignals(self)
        self._apply_signals.finished.connect(self._on_apply_finished)
        self._apply_signals.failed.connect(self._on_apply_failed)
        self._recheck_signals = AsyncTaskSignals(self)
        self._recheck_signals.finished.connect(self._on_recheck_finished)
        self._recheck_signals.failed.connect(self._on_recheck_failed)
        self._rollback_signals = AsyncTaskSignals(self)
        self._rollback_signals.finished.connect(self._on_rollback_finished)
        self._rollback_signals.failed.connect(self._on_rollback_failed)
        self._check_trigger = "state"
        self._pending_check_payload: dict[str, object] | None = None
        self._last_progress_state = ""

        self.setWindowTitle(tr("onboarding.title"))
        self.setModal(True)
        self.setMinimumSize(780, 680)
        self.resize(820, 720)
        apply_style(self)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)

        self.title_label = make_label(tr("onboarding.title"), "headline_small", parent=self)
        self.subtitle_label = make_label(
            f"{project.name} · {workspace.name}",
            "body_medium",
            color=M3["on_surface_variant"],
            parent=self,
            wrap=True,
        )
        root.addWidget(self.title_label)
        root.addWidget(self.subtitle_label)

        self.stepper = OnboardingStepper(self)
        root.addWidget(self.stepper)

        self.inspect_step = InspectStep(self)
        self.configure_step = ConfigureStep(
            self._service.list_agents(),
            workspace.workspace_id,
            initial_unit_id or _sanitize_unit_id(project.name),
            self,
            projects=[(p.path, p.name) for p in self._projects],
            default_primary=project.path,
            initial_agent=initial_agent,
            initial_tier=initial_tier,
        )
        self.review_step = ReviewStep(self)
        self.integrating_step = IntegratingStep(
            self, terminal_session_factory=self._terminal_session_factory
        )
        self.complete_step = CompleteStep(self)
        self._configure_page = QWidget(self)
        configure_layout = QVBoxLayout(self._configure_page)
        configure_layout.setContentsMargins(0, 0, 0, 0)
        configure_layout.setSpacing(8)
        configure_layout.addWidget(self.inspect_step)
        configure_layout.addWidget(self.configure_step, 1)
        self._result_stack = QStackedWidget(self)
        self._result_stack.addWidget(self.integrating_step)
        self._result_stack.addWidget(self.complete_step)
        self.stack = QStackedWidget(self)
        for page in (self._configure_page, self.review_step, self._result_stack):
            self.stack.addWidget(page)
        root.addWidget(self.stack, 1)

        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(8)
        self.cancel_button = make_button(
            tr("common.cancel"), "ghost", self.reject, parent=self, object_name="onboardingCancel"
        )
        buttons.addWidget(self.cancel_button)
        buttons.addStretch(1)
        self.back_button = make_button(
            tr("onboarding.back"), "outlined", self._go_back, parent=self, object_name="onboardingBack"
        )
        self.next_button = make_button(
            tr("onboarding.next"), "primary", self._go_next, parent=self, object_name="onboardingNext"
        )
        self.apply_button = make_button(
            tr("onboarding.apply"), "primary", self._start_apply, parent=self, object_name="onboardingApply"
        )
        self.finish_button = make_button(
            tr("onboarding.finish"), "primary", self._finish, parent=self, object_name="onboardingFinish"
        )
        for button in (self.back_button, self.next_button, self.apply_button, self.finish_button):
            buttons.addWidget(button)
        root.addLayout(buttons)

        self._terminal_panel = self.integrating_step.terminal_panel
        self._monitor = AgentRunMonitor(
            self,
            self._terminal_panel,
            self._fetch_agent_state,
            self._agent_root,
        )
        self._monitor.state_updated.connect(self._on_monitor_state)
        self._monitor.check_requested.connect(self._on_monitor_check)
        self._monitor.permission_changed.connect(self._on_permission_changed)
        self._monitor.finish_settled.connect(self._finish_success)
        self._monitor.terminal_finished.connect(self._on_agent_process_finished)
        self._terminal_expanded = False
        self._pre_expand_geometry = None
        self._pre_expand_maximized = False
        language_manager.language_changed.connect(self.retranslate)
        self.integrating_step.retry_requested.connect(self._retry_integration)
        self.integrating_step.expand_changed.connect(self._on_terminal_expand_changed)
        self._go_step(_PAGE_CONFIGURE)
        self._start_detect()

    # ── public state ──────────────────────────────────────────────────────
    @property
    def applied(self) -> bool:
        """True only once integration is complete and verified."""
        return self._integration_complete

    @property
    def current_step(self) -> int:
        return self._step

    # ── navigation ────────────────────────────────────────────────────────
    def _go_step(self, index: int) -> None:
        if index != _PAGE_RESULT and self._terminal_expanded:
            self._on_terminal_expand_changed(False)
        self._step = index
        self.stack.setCurrentIndex(index)
        self.stepper.set_current(index)
        self._update_buttons()

    def _on_terminal_expand_changed(self, expanded: bool) -> None:
        expanded = bool(expanded)
        if (
            expanded == self._terminal_expanded
            and self.integrating_step.expanded == expanded
        ):
            return
        self._terminal_expanded = expanded
        self.integrating_step.set_terminal_expanded(expanded)
        self.title_label.setVisible(not expanded)
        self.subtitle_label.setVisible(not expanded)
        self.stepper.setVisible(not expanded)
        if expanded:
            self._pre_expand_geometry = self.geometry()
            self._pre_expand_maximized = self.isMaximized()
            self.showMaximized()
        else:
            if self._pre_expand_maximized:
                self.showMaximized()
            else:
                self.showNormal()
                if (
                    self._pre_expand_geometry is not None
                    and self._pre_expand_geometry.isValid()
                ):
                    self.setGeometry(self._pre_expand_geometry)
            self._pre_expand_geometry = None
        self._update_buttons()

    def _update_buttons(self) -> None:
        step = self._step
        busy = self._busy_plan or self._busy_apply or self._agent_phase in (
            "applying",
            "retrying",
            "rolling_back",
        )
        done = step == _PAGE_RESULT and self._integration_complete
        self.cancel_button.setVisible(not done)
        self.cancel_button.setEnabled(
            not self._close_requested and self._agent_phase != "rolling_back"
        )
        self.back_button.setVisible(step == _PAGE_REVIEW)
        self.back_button.setEnabled(not busy)
        self.next_button.setVisible(step == _PAGE_CONFIGURE)
        self.next_button.setEnabled(
            self._can_advance and not busy if step == _PAGE_CONFIGURE else not busy
        )
        self.apply_button.setVisible(step == _PAGE_REVIEW)
        self.apply_button.setEnabled(
            step == _PAGE_REVIEW and self.review_step.can_apply and not busy
        )
        self.finish_button.setVisible(done)
        self.finish_button.setEnabled(done)

    def _go_next(self) -> None:
        if self._step == _PAGE_CONFIGURE and self._can_advance:
            self._go_step(_PAGE_REVIEW)
            self._start_plan()

    def _go_back(self) -> None:
        if self._step == _PAGE_REVIEW and not (self._busy_plan or self._busy_apply):
            self._seq += 1
            self._busy_plan = False
            self._plan_data = None
            self._go_step(_PAGE_CONFIGURE)

    def _finish(self) -> None:
        if self._integration_complete:
            self._dispose_terminal()
            self.accept()

    # ── detect ────────────────────────────────────────────────────────────
    def _start_detect(self) -> None:
        self._seq += 1
        seq = self._seq
        self._detect_data = None
        self._can_advance = False
        self.inspect_step.set_loading()
        self._update_buttons()
        submit(seq, self._detect_projects, self._detect_signals)

    def _detect_projects(self) -> dict[str, object]:
        results: list[tuple[Project, dict[str, object]]] = []
        for project in self._projects:
            data = self._service.detect(project.path)
            results.append((project, dict(data) if isinstance(data, dict) else {}))
        lines: list[str] = []
        states: list[str] = []
        stacks: list[object] = []
        recommended: list[str] = []
        diagnostics: list[object] = []
        blocked_states = {"legacy", "relayout", "downgrade", "invalid"}
        for project, data in results:
            state = str(data.get("state") or data.get("status") or "")
            states.append(state)
            lines.append(f"{project.name} · {state} · {project.path}")
            stacks_block = data.get("stacks") if isinstance(data.get("stacks"), dict) else {}
            for item in stacks_block.get("detected") or []:
                if item not in stacks:
                    stacks.append(item)
            for item in data.get("recommended_actions") or []:
                text = str(item)
                if text not in recommended:
                    recommended.append(text)
            project_diags = [
                item for item in (data.get("diagnostics") or []) if isinstance(item, dict)
            ]
            if state in blocked_states and not any(
                item.get("level") == "blocked" for item in project_diags
            ):
                project_diags.append(blocked_state_diagnostic(project.name, state))
            for item in project_diags:
                copy = dict(item)
                copy["message"] = f"{project.name}: {item.get('message', '')}"
                diagnostics.append(copy)
        if any(state in blocked_states for state in states):
            combined_state = "blocked"
        elif all(state == "current" for state in states) and states:
            combined_state = "current"
        elif any(state == "fresh" for state in states):
            combined_state = "fresh"
        else:
            combined_state = "partial"
        first = results[0][1] if results else {}
        if len(results) == 1:
            project, data = results[0]
            single = dict(data)
            single.setdefault("project_root", project.path)
            single.setdefault("state", states[0] if states else "")
            single.setdefault("status", states[0] if states else "")
            if states and states[0] in blocked_states:
                project_diags = [
                    item for item in (single.get("diagnostics") or []) if isinstance(item, dict)
                ]
                if not any(item.get("level") == "blocked" for item in project_diags):
                    project_diags.append(blocked_state_diagnostic(project.name, states[0]))
                    single["diagnostics"] = project_diags
            return single
        return {
            "project_root": "\n".join(lines),
            "state": combined_state,
            "status": combined_state,
            "stacks": {"detected": stacks},
            "prerequisites": first.get("prerequisites") or {},
            "recommended_actions": recommended,
            "diagnostics": diagnostics,
            "projects": [
                {"name": p.name, "path": p.path, "state": d.get("state") or d.get("status")}
                for p, d in results
            ],
        }

    def _on_detect_finished(self, seq: int, payload: object) -> None:
        if seq != self._seq:
            return
        if not isinstance(payload, dict):
            self._on_detect_failed(seq, RuntimeError(tr("detail.invalid_data")))
            return
        self._detect_data = dict(payload)
        self.inspect_step.set_data(self._detect_data)
        self._can_advance = self.inspect_step.can_proceed
        self._update_buttons()

    def _on_detect_failed(self, seq: int, error: object) -> None:
        if seq != self._seq:
            return
        self._can_advance = False
        self.inspect_step.set_error(str(error) or tr("common.unknown_error"))
        self._update_buttons()

    # ── plan ──────────────────────────────────────────────────────────────
    def _start_plan(self) -> None:
        self._seq += 1
        seq = self._seq
        self._busy_plan = True
        self._plan_data = None
        self.review_step.set_loading("onboarding.planning")
        self._update_buttons()
        entries, meta, primary = self._project_params()
        self._plan_params = meta
        self._primary_path = primary.path
        submit(seq, lambda entries=entries: self._plan_all(entries), self._plan_signals)

    def _project_params(self) -> tuple[list[dict[str, object]], dict[str, object], Project]:
        base = dict(self.configure_step.values())
        if len(self._projects) == 1:
            project = self._projects[0]
            primary = (
                self._initial_primary
                if self._initial_primary is not None
                else True
            )
            entry = {
                "project": project,
                "path": project.path,
                "name": project.name,
                "params": {**base, "primary": primary},
            }
            return [entry], dict(base), project
        primary_path = self.configure_step.primary_project() or self._project.path
        primary = next((p for p in self._projects if p.path == primary_path), self._projects[0])
        used: set[str] = set()
        entries: list[dict[str, object]] = []
        for project in self._projects:
            unit_id = _sanitize_unit_id(project.name)
            if unit_id in used:
                suffix = 2
                while f"{unit_id}-{suffix}" in used:
                    suffix += 1
                unit_id = f"{unit_id}-{suffix}"
            used.add(unit_id)
            entries.append(
                {
                    "project": project,
                    "path": project.path,
                    "name": project.name,
                    "params": {
                        **base,
                        "unit_id": unit_id,
                        "primary": project.path == primary.path,
                    },
                }
            )
        primary_unit = next(
            str(entry["params"]["unit_id"])  # type: ignore[index]
            for entry in entries
            if entry["path"] == primary.path
        )
        meta: dict[str, object] = {
            **base,
            "primary_project": primary.path,
            "unit_id": primary_unit,
            "projects": [p.path for p in self._projects],
        }
        return entries, meta, primary

    def _plan_all(self, entries: list[dict[str, object]]) -> dict[str, object]:
        single = len(entries) == 1
        actions: list[object] = []
        warnings: list[object] = []
        errors: list[str] = []
        diagnostics: list[object] = []
        planned: list[dict[str, object]] = []
        blocked = False
        for entry in entries:
            name = str(entry["name"])
            path = str(entry["path"])
            params = dict(entry["params"])  # type: ignore[arg-type]
            try:
                result = self._service.plan(path, params)
            except Exception as exc:  # noqa: BLE001
                result = {"status": "blocked", "blocked": True, "errors": [str(exc)]}
            if not isinstance(result, dict):
                result = {
                    "status": "blocked",
                    "blocked": True,
                    "errors": [tr("detail.invalid_data")],
                }
            plan_id = str(result.get("plan_id") or "")
            planned.append(
                {"path": path, "name": name, "params": params, "plan_id": plan_id}
            )
            if result.get("status") != "preview" or result.get("blocked") or not plan_id:
                blocked = True
            plan_obj = result.get("plan") if isinstance(result.get("plan"), dict) else {}
            for action in plan_obj.get("actions") or []:  # type: ignore[union-attr]
                if isinstance(action, dict):
                    item = dict(action)
                    if not single:
                        item["target"] = f"{name}/{action.get('target', '')}"
                    actions.append(item)
            for warning in result.get("warnings") or []:
                if isinstance(warning, dict):
                    item = dict(warning)
                    if not single:
                        item["message"] = f"{name}: {warning.get('message', '')}"
                    warnings.append(item)
                elif warning:
                    warnings.append(
                        {"message": str(warning) if single else f"{name}: {warning}"}
                    )
            for error in result.get("errors") or []:
                errors.append(str(error) if single else f"{name}: {error}")
            for diag in result.get("diagnostics") or []:
                if isinstance(diag, dict):
                    item = dict(diag)
                    if not single:
                        item["message"] = f"{name}: {diag.get('message', '')}"
                    diagnostics.append(item)
        return {
            "status": "preview" if not blocked else "blocked",
            "blocked": blocked,
            "plan_id": planned[0]["plan_id"] if planned else "",
            "plan": {"actions": actions, "warnings": warnings, "errors": errors},
            "warnings": warnings,
            "errors": errors,
            "diagnostics": diagnostics,
            "projects": planned,
            "mode": "onboarding" if single else "workspace",
        }

    def _on_plan_finished(self, seq: int, payload: object) -> None:
        if seq != self._seq:
            return
        self._busy_plan = False
        if self._retrying_integration:
            self._retrying_integration = False
            has_plans = (
                isinstance(payload, dict)
                and bool(payload.get("plan_id"))
                and bool(payload.get("projects"))
                and all(
                    isinstance(item, dict) and item.get("plan_id")
                    for item in (payload.get("projects") or [])
                )
            )
            if (
                has_plans
                and isinstance(payload, dict)
                and payload.get("status") == "preview"
                and not payload.get("blocked")
            ):
                self._plan_data = dict(payload)
                self._start_apply_with_plan(
                    str(payload.get("plan_id") or ""), self._pending_retry_reasons
                )
            else:
                self._agent_phase = "failure"
                self._agent_failure_reasons = self._plan_failure_reasons(payload)
                self._refresh_integrating_ui()
            return
        if not isinstance(payload, dict):
            self.review_step.set_plan_error(tr("detail.invalid_data"))
            self._update_buttons()
            return
        self._plan_data = dict(payload)
        self.review_step.set_plan(self._plan_data)
        self._update_buttons()

    def _on_plan_failed(self, seq: int, error: object) -> None:
        if seq != self._seq:
            return
        self._busy_plan = False
        message = str(error) or tr("common.unknown_error")
        if self._retrying_integration:
            self._retrying_integration = False
            self._agent_phase = "failure"
            self._agent_failure_reasons = [localize_core_text(message)]
            self._refresh_integrating_ui()
            return
        self.review_step.set_plan_error(message)
        self._update_buttons()

    @staticmethod
    def _plan_failure_reasons(payload: object) -> list[str]:
        reasons: list[str] = []
        if isinstance(payload, dict):
            for item in payload.get("errors") or []:
                reasons.append(localize_core_text(str(item)))
            for item in payload.get("diagnostics") or []:
                if isinstance(item, dict) and item.get("level") == "blocked":
                    reasons.append(localize_diagnostic(item))
        reasons = [reason for reason in dict.fromkeys(reasons) if reason]
        return reasons or [tr("common.unknown_error")]

    # ── apply / integrating ───────────────────────────────────────────────
    def _start_apply(self) -> None:
        if self._busy_apply or self._busy_plan or not self.review_step.can_apply:
            return
        plan_id = str((self._plan_data or {}).get("plan_id") or "")
        entries = self._entries_for_apply()
        if not entries or any(not item.get("plan_id") for item in entries):
            self.review_step.set_apply_error(tr("detail.invalid_data"))
            return
        self._result_stack.setCurrentWidget(self.integrating_step)
        self._go_step(_PAGE_RESULT)
        self._start_apply_with_plan(plan_id)

    def _entries_for_apply(self) -> list[dict[str, object]]:
        raw = (self._plan_data or {}).get("projects")
        return [
            dict(item)
            for item in (raw if isinstance(raw, list) else [])
            if isinstance(item, dict) and item.get("path") and item.get("plan_id")
        ]

    def _start_apply_with_plan(
        self, plan_id: str, retry_reasons: list[str] | None = None
    ) -> None:
        self._seq += 1
        seq = self._seq
        self._pending_retry_reasons = list(retry_reasons or [])
        self._monitor.stop()
        self._last_progress_state = ""
        self._busy_apply = True
        self._files_applied = False
        self._rolled_back = False
        self._integration_complete = False
        self._apply_outcome = None
        self._apply_backup_id = ""
        self._applied_entries = []
        self._failure_check_payload = None
        self._pending_check_payload = None
        self._agent_failure_reasons = []
        self._agent_phase = "applying"
        self._dispose_terminal()
        self._refresh_integrating_ui()
        submit(seq, lambda: self._apply_and_check(plan_id), self._apply_signals)

    def _apply_and_check(
        self, plan_id: str
    ) -> tuple[dict[str, object], dict[str, object] | None, dict[str, object] | None]:
        _ = plan_id
        return self._apply_all_and_check()

    def _apply_all_and_check(
        self,
    ) -> tuple[dict[str, object], dict[str, object] | None, dict[str, object] | None]:
        entries = self._entries_for_apply()
        if not entries:
            return {"status": "error", "errors": [tr("detail.invalid_data")]}, None, None
        applied: list[dict[str, object]] = []
        primary_entry = next(
            (item for item in entries if str(item.get("path")) == self._primary_path),
            entries[0],
        )
        for entry in entries:
            path = str(entry["path"])
            name = str(entry.get("name") or Path(path).name)
            try:
                outcome = self._service.apply(path, str(entry["plan_id"]))
            except Exception as exc:  # noqa: BLE001
                outcome = {"status": "error", "errors": [str(exc)]}
            if not isinstance(outcome, dict) or outcome.get("status") != "ok":
                for item in reversed(applied):
                    backup = str(item.get("backup_id") or "")
                    if backup:
                        try:
                            self._service.rollback(str(item["path"]), backup)
                        except Exception:  # noqa: BLE001
                            pass
                return {
                    "status": "error",
                    "error_code": "onboarding.workspace-apply-failed",
                    "errors": [f"{name}: {self._outcome_error(outcome)}"],
                }, None, None
            applied.append(
                {
                    "path": path,
                    "name": name,
                    "plan_id": str(entry["plan_id"]),
                    "backup_id": str(outcome.get("backup_id") or ""),
                }
            )
        check = self._check_projects()
        try:
            handoff = self._service.handoff(
                self._primary_path, str(primary_entry["plan_id"])
            )
        except Exception:  # noqa: BLE001
            handoff = {}
        return (
            {"status": "ok", "projects": applied},
            check,
            handoff if isinstance(handoff, dict) else {},
        )

    def _check_projects(self) -> dict[str, object]:
        entries = self._entries_for_apply()
        if not entries:
            return self._service.check(self._project.path)
        single = len(entries) == 1
        ok = True
        checks: list[object] = []
        placeholders: list[str] = []
        diagnostics: list[object] = []
        for entry in entries:
            path = str(entry["path"])
            name = str(entry.get("name") or Path(path).name)
            try:
                result = self._service.check(path)
            except Exception as exc:  # noqa: BLE001
                ok = False
                diagnostics.append(
                    {
                        "code": "onboarding.check-error",
                        "level": "blocked",
                        "area": "onboarding",
                        "message": f"{name}: {exc}",
                    }
                )
                continue
            if not isinstance(result, dict):
                ok = False
                continue
            ok = ok and bool(result.get("ok"))
            for item in result.get("checks") or []:
                if isinstance(item, dict):
                    copy = dict(item)
                    if not single:
                        copy["message"] = f"{name}: {item.get('message', '')}"
                    checks.append(copy)
            for item in result.get("placeholders") or []:
                placeholders.append(str(item) if single else f"{name}: {item}")
            for item in result.get("diagnostics") or []:
                if isinstance(item, dict):
                    copy = dict(item)
                    if not single:
                        copy["message"] = f"{name}: {item.get('message', '')}"
                    diagnostics.append(copy)
        return {
            "ok": ok,
            "exit_code": 0 if ok else 2,
            "checks": checks,
            "placeholders": placeholders,
            "diagnostics": diagnostics,
        }

    def _on_apply_finished(self, seq: int, payload: object) -> None:
        if seq != self._seq:
            return
        self._busy_apply = False
        if not (isinstance(payload, tuple) and len(payload) == 3):
            self._integration_failed([tr("detail.invalid_data")])
            return
        outcome, _check, handoff = payload
        if isinstance(outcome, dict) and outcome.get("status") == "ok":
            self._apply_outcome = dict(outcome)
            self._applied_entries = [
                (str(item.get("path") or ""), str(item.get("backup_id") or ""))
                for item in outcome.get("projects") or []
                if isinstance(item, dict) and item.get("path")
            ]
            self._apply_backup_id = (
                self._applied_entries[0][1] if self._applied_entries else ""
            )
            self._handoff = handoff if isinstance(handoff, dict) else {}
            self._files_applied = True
            self._rolled_back = False
            if self._close_requested:
                self._start_rollback()
                return
            self._start_agent_session()
            return
        self._integration_failed([self._outcome_error(outcome)])

    def _on_apply_failed(self, seq: int, error: object) -> None:
        if seq != self._seq:
            return
        self._busy_apply = False
        self._integration_failed([str(error) or tr("common.unknown_error")])

    # ── automatic agent session ───────────────────────────────────────────
    def _prompt_text(self, extra_reasons: list[str] | None = None) -> str:
        prompt = self._handoff.get("prompt")
        base = (
            prompt.strip()
            if isinstance(prompt, str) and prompt.strip()
            else tr("onboarding.agent_prompt_fallback")
        )
        params = self._plan_params or self.configure_step.values()
        primary = next(
            (p for p in self._projects if p.path == self._primary_path),
            self._project,
        )
        context = tr(
            "onboarding.agent_prompt_context",
            project=primary.name,
            path=primary.path,
            workspace_id=params.get("workspace_id", ""),
            unit_id=params.get("unit_id", ""),
            tier=params.get("tier", 2),
            agent=self.configure_step.agent_combo.currentData() or "",
        )
        guide = str(
            self._handoff.get("guide")
            or "~/.hek-desktop/guides/agent-onboarding.md"
        )
        engineering_skill_resource = str(
            self._handoff.get("engineering_skill_resource")
            or "hek://skill/engineering"
        )
        rules = tr(
            "onboarding.agent_prompt_rules",
            guide=guide,
            engineering_skill_resource=engineering_skill_resource,
        )
        parts = [
            context,
            rules,
            base,
            agent_language_instruction(
                workspace_language=getattr(self._workspace, "agent_language", "")
            ),
        ]
        if len(self._projects) > 1:
            parts.append(
                tr(
                    "onboarding.agent_prompt_multi_repo",
                    workspace_id=params.get("workspace_id", ""),
                    primary=primary.name,
                    primary_path=primary.path,
                    repositories=", ".join(p.path for p in self._projects),
                )
            )
        if extra_reasons:
            parts.append(
                tr(
                    "onboarding.agent_retry_prompt",
                    reasons="; ".join(extra_reasons),
                )
            )
        return " ".join(" ".join(parts).splitlines())

    def _start_agent_session(self, reasons: list[str] | None = None) -> None:
        self._agent_id = str(self.configure_step.agent_combo.currentData() or "")
        self._agent_label = self.configure_step.agent_combo.currentText()
        self._agent_argv = []
        spec = AGENT_SPECS.get(self._agent_id)
        if spec is None:
            self._integration_failed([tr("onboarding.agent_no_cli")])
            return
        command = spec[0]
        if not shutil.which(command):
            self._integration_failed([tr("onboarding.agent_cli_missing", command=command)])
            return
        extra_reasons = reasons if reasons is not None else self._pending_retry_reasons
        self._pending_retry_reasons = []
        prompt = self._prompt_text(extra_reasons)
        agent_root = self._agent_root()
        argv = agent_argv(self._agent_id, prompt, agent_root)
        if not argv:
            self._integration_failed([tr("onboarding.agent_no_cli")])
            return
        self._agent_argv = list(argv)
        self._dispose_terminal()
        multi = len(self._projects) > 1
        title_project = self._workspace.name if multi else self._project.name
        subtitle = self._workspace.path if multi else self._project.path
        terminal_env = self._start_prompt_session(agent_root)
        started = self._terminal_panel.start(
            self._agent_argv,
            agent_root,
            env=terminal_env,
            title=f"{self._agent_label} · {title_project}",
            subtitle=subtitle,
        )
        if not started:
            self._end_prompt_session()
            self._integration_failed([tr("onboarding.agent_start_failed")])
            return
        self._agent_phase = "running"
        self._agent_failure_reasons = []
        self._last_progress_state = ""
        self._refresh_integrating_ui()
        self._monitor.start()

    def _request_service_obj(self) -> Any:
        if self._desktop_request_service is None:
            self._desktop_request_service = DesktopRequestService()
        return self._desktop_request_service

    def _start_prompt_session(self, root: str) -> dict[str, str] | None:
        self._end_prompt_session()
        service = self._request_service_obj()
        try:
            record = service.create_session(
                root,
                kind="onboarding",
                workspace_id=getattr(self._workspace, "workspace_id", None),
            )
        except Exception:  # noqa: BLE001 - prompt channel is optional best-effort
            record = {}
        session_id = str(record.get("session_id") or "") if isinstance(record, dict) else ""
        session_env = record.get("env") if isinstance(record, dict) and isinstance(record.get("env"), dict) else {}
        if not session_id:
            return None
        self._prompt_session_id = session_id
        self._prompt_host = PromptHost(
            self, service, session_id=session_id, project_root=root
        )
        self._prompt_host.start()
        merged = dict(os.environ)
        merged.update({str(key): str(value) for key, value in session_env.items()})
        return merged

    def _end_prompt_session(self) -> None:
        host = self._prompt_host
        self._prompt_host = None
        if host is not None:
            try:
                host.stop()
            except Exception:  # noqa: BLE001 - cleanup is best-effort
                pass
        session_id = self._prompt_session_id
        self._prompt_session_id = ""
        if session_id:
            try:
                self._request_service_obj().end_session(session_id)
            except Exception:  # noqa: BLE001 - cleanup is best-effort
                pass

    def _dispose_terminal(self) -> None:
        self._monitor.stop()
        self._end_prompt_session()
        try:
            self._terminal_panel.stop()
        except RuntimeError:
            pass

    # ── monitoring / check / rollback ─────────────────────────────────────
    def _refresh_integrating_ui(self) -> None:
        phase = self._agent_phase
        if phase in (
            "applying",
            "retrying",
            "running",
            "checking",
            "finishing",
            "rolling_back",
        ):
            text_key = {
                "applying": "onboarding.applying",
                "retrying": "onboarding.planning",
                "running": "onboarding.agent_running",
                "checking": "onboarding.agent_checking",
                "finishing": "onboarding.agent_finishing",
                "rolling_back": "onboarding.rolling_back",
            }[phase]
            text = tr(text_key)
            state_value = self._agent_state_value()
            if phase == "running" and state_value in (
                "pending",
                "inspecting",
                "configuring",
                "verifying",
            ):
                text = f"{text} · {tr('onboarding.agent_state_label', state=state_value)}"
            self.integrating_step.set_busy(text)
        elif phase == "failure":
            self.integrating_step.set_failure(
                tr("onboarding.agent_failed"), self._agent_failure_reasons
            )
        elif phase == "waiting":
            self.integrating_step.set_waiting(tr("onboarding.agent_waiting_permission"))
        self._update_buttons()

    def _agent_state_value(self) -> str | None:
        return self._monitor.state_value()

    def _agent_root(self) -> str | None:
        return self._primary_path or self._project.path

    def _fetch_agent_state(self) -> dict[str, object] | None:
        try:
            info = self._service.agent_state(self._agent_root() or self._project.path)
        except Exception:  # noqa: BLE001 - state read is best-effort
            info = None
        return dict(info) if isinstance(info, dict) else None

    def _latest_agent_state(self) -> dict[str, object] | None:
        return self._monitor.fetch_state()

    def _stale_ready_state(self, info: dict[str, object]) -> bool:
        return self._monitor.stale_ready(info)

    def _on_project_events(self, events: list[dict]) -> None:
        self._monitor.refresh_from_events(events)

    def _on_monitor_state(self, state: str, _info: object) -> None:
        if self._agent_phase != "running":
            return
        if state and state != self._last_progress_state:
            self._last_progress_state = state
            self._refresh_integrating_ui()

    def _on_monitor_check(self, _trigger: str) -> None:
        if self._agent_phase in ("running", "waiting"):
            self._begin_check(trigger="state")

    def _on_permission_changed(self, active: bool) -> None:
        if self._agent_phase not in ("running", "waiting"):
            return
        if active:
            if self._agent_phase == "running":
                self._agent_phase = "waiting"
                self._refresh_integrating_ui()
                try:
                    self._terminal_panel.terminal.setFocus()
                except RuntimeError:
                    pass
        elif self._agent_phase == "waiting":
            self._agent_phase = "running"
            self._refresh_integrating_ui()

    def _begin_check(self, *, trigger: str = "state") -> None:
        if self._agent_phase not in ("running", "waiting"):
            return
        self._check_trigger = trigger
        self._monitor.pause_idle()
        self._agent_phase = "checking"
        self._refresh_integrating_ui()
        self._recheck_seq += 1
        seq = self._recheck_seq
        submit(seq, self._check_projects, self._recheck_signals)

    def _on_agent_process_finished(self) -> None:
        if self._agent_phase == "finishing":
            self._finish_success()
            return
        if self._agent_phase not in ("running", "waiting"):
            return
        self._begin_check(trigger="exit")

    def _begin_finishing(self, payload: dict[str, object]) -> None:
        self._pending_check_payload = payload
        self._agent_phase = "finishing"
        self._refresh_integrating_ui()
        self._monitor.begin_finishing()

    def _finish_success(self) -> None:
        if self._agent_phase != "finishing" or self._close_requested:
            return
        payload = self._pending_check_payload or {}
        self._integration_complete = True
        self._agent_phase = "success"
        self._agent_failure_reasons = []
        self._failure_check_payload = None
        self._pending_check_payload = None
        self._dispose_terminal()
        if self._terminal_expanded:
            self._on_terminal_expand_changed(False)
        self.integrating_step.set_success(tr("onboarding.agent_success"))
        self.complete_step.set_result(self._apply_outcome or {}, payload)
        self.complete_step.set_terminal_panel(self._terminal_panel)
        self._result_stack.setCurrentWidget(self.complete_step)
        self._go_step(_PAGE_RESULT)
        self.completed.emit()

    def _resume_agent_monitoring(self) -> None:
        if self._close_requested:
            return
        self._last_progress_state = ""
        self._agent_phase = "running"
        self._refresh_integrating_ui()
        self._monitor.refresh_state()

    def _on_recheck_finished(self, seq: int, payload: object) -> None:
        if seq != self._recheck_seq:
            return
        if self._agent_phase != "checking" or self._close_requested:
            return
        if not isinstance(payload, dict):
            self._integration_failed([tr("detail.invalid_data")])
            return
        state_info = self._latest_agent_state()
        state_known = bool(
            isinstance(state_info, dict)
            and state_info.get("present")
            and state_info.get("valid")
        )
        reported = str(state_info.get("state") or "") if state_known else ""
        if reported in ("failed", "blocked"):
            message = str(state_info.get("message") or "").strip() if isinstance(state_info, dict) else ""
            reasons = [
                message or tr("onboarding.agent_state_failed_reason", state=reported)
            ]
            self._integration_failed(reasons)
            return
        if payload.get("ok"):
            if state_known and reported == "ready":
                # Only the agent's state-machine `ready` plus a clean check
                # counts as verified; then wait for the agent to finish its
                # current turn/summary before terminating the terminal.
                self._begin_finishing(dict(payload))
                return
            if self._check_trigger == "exit":
                # The process ended before the agent marked the state `ready`.
                self._integration_failed([tr("onboarding.agent_exited_without_ready")])
                return
            # State moved away from `ready` (or is temporarily unreadable)
            # while checking: not final yet, keep watching the state machine.
            self._resume_agent_monitoring()
            return
        self._failure_check_payload = dict(payload)
        self._integration_failed(self._failure_reasons(payload))

    def _on_recheck_failed(self, seq: int, error: object) -> None:
        if seq != self._recheck_seq:
            return
        if self._agent_phase != "checking" or self._close_requested:
            return
        self._integration_failed(
            [
                tr(
                    "onboarding.agent_recheck_failed",
                    error=str(error) or tr("common.unknown_error"),
                )
            ]
        )

    def _integration_failed(self, reasons: list[str]) -> None:
        self._agent_failure_reasons = list(dict.fromkeys(reasons)) or [tr("common.unknown_error")]
        if self._close_requested:
            if self._files_applied and not self._rolled_back:
                self._start_rollback()
            else:
                self._finalize_close()
            return
        if self._files_applied and not self._rolled_back:
            self._start_rollback()
        else:
            self._agent_phase = "failure"
            self._refresh_integrating_ui()

    def _start_rollback(self) -> None:
        if self._agent_phase == "rolling_back":
            return
        self._agent_phase = "rolling_back"
        self._recheck_seq += 1
        self._dispose_terminal()
        self._refresh_integrating_ui()
        entries = list(self._applied_entries)
        if not entries and self._apply_backup_id:
            entries = [(self._project.path, self._apply_backup_id)]
        if not entries:
            self._after_rollback([])
            return
        self._rollback_seq += 1
        seq = self._rollback_seq
        submit(seq, lambda entries=entries: self._rollback_all(entries), self._rollback_signals)

    def _rollback_all(self, entries: list[tuple[str, str]]) -> dict[str, object]:
        if len(entries) == 1:
            path, backup_id = entries[0]
            try:
                return self._service.rollback(path, backup_id)
            except Exception as exc:  # noqa: BLE001
                return {
                    "results": [
                        {"target": path, "status": "error", "message": str(exc)}
                    ]
                }
        results: list[object] = []
        for path, backup_id in reversed(entries):
            try:
                outcome = self._service.rollback(path, backup_id)
            except Exception as exc:  # noqa: BLE001
                outcome = {
                    "results": [
                        {"target": path, "status": "error", "message": str(exc)}
                    ]
                }
            if isinstance(outcome, dict) and isinstance(outcome.get("results"), list):
                results.extend(outcome["results"])
            elif not isinstance(outcome, dict):
                results.append(
                    {
                        "target": path,
                        "status": "error",
                        "message": tr("common.unknown_error"),
                    }
                )
        return {"results": results}

    def _on_rollback_finished(self, seq: int, payload: object) -> None:
        if seq != self._rollback_seq:
            return
        errors: list[str] = []
        if isinstance(payload, dict):
            for item in payload.get("results") or []:
                if isinstance(item, dict) and item.get("status") == "error":
                    errors.append(
                        tr(
                            "onboarding.rollback_failed",
                            error=item.get("message") or item.get("target") or "",
                        )
                    )
        else:
            errors.append(tr("onboarding.rollback_failed", error=tr("common.unknown_error")))
        self._after_rollback(errors)

    def _on_rollback_failed(self, seq: int, error: object) -> None:
        if seq != self._rollback_seq:
            return
        self._after_rollback(
            [
                tr(
                    "onboarding.rollback_failed",
                    error=str(error) or tr("common.unknown_error"),
                )
            ]
        )

    def _after_rollback(self, errors: list[str]) -> None:
        self._files_applied = False
        self._rolled_back = True
        self._integration_complete = False
        self._apply_outcome = None
        self._applied_entries = []
        self._apply_backup_id = ""
        if self._close_requested and not errors:
            self._finalize_close()
            return
        # If rollback failed while closing, keep the window open and report it.
        self._close_requested = False
        reasons = list(self._agent_failure_reasons)
        reasons.extend(errors)
        self._agent_failure_reasons = list(dict.fromkeys(reasons)) or [tr("common.unknown_error")]
        self._agent_phase = "failure"
        self._refresh_integrating_ui()

    def _retry_integration(self) -> None:
        if self._agent_phase != "failure" or self._busy_apply or self._close_requested:
            return
        reasons = list(self._agent_failure_reasons)
        self._pending_retry_reasons = reasons
        self._dispose_terminal()
        self._apply_outcome = None
        self._apply_backup_id = ""
        self._applied_entries = []
        self._files_applied = False
        self._rolled_back = False
        self._integration_complete = False
        self._agent_failure_reasons = []
        self._failure_check_payload = None
        self._retrying_integration = True
        self._agent_phase = "retrying"
        self._refresh_integrating_ui()
        self._seq += 1
        seq = self._seq
        entries, meta, primary = self._project_params()
        self._plan_params = meta
        self._primary_path = primary.path
        submit(seq, lambda entries=entries: self._plan_all(entries), self._plan_signals)

    def _failure_reasons(self, check: dict[str, object]) -> list[str]:
        reasons: list[str] = []
        checks = check.get("checks") if isinstance(check.get("checks"), list) else []
        for item in checks:
            if not isinstance(item, dict) or item.get("status") != "failed":
                continue
            raw_name = str(item.get("name") or "")
            message = localize_check_message(raw_name, item.get("message") or "")
            name = localize_check_name(raw_name)
            reasons.append(f"{name}: {message}")
        placeholders = (
            check.get("placeholders") if isinstance(check.get("placeholders"), list) else []
        )
        for entry in placeholders[:8]:
            reasons.append(str(entry))
        if not reasons:
            diagnostics = (
                check.get("diagnostics") if isinstance(check.get("diagnostics"), list) else []
            )
            for item in diagnostics:
                if isinstance(item, dict) and item.get("level") == "blocked":
                    reasons.append(localize_diagnostic(item))
        if not reasons:
            reasons.append(tr("common.unknown_error"))
        return list(dict.fromkeys(reasons))

    @staticmethod
    def _outcome_error(outcome: object) -> str:
        if isinstance(outcome, dict):
            errors = outcome.get("errors")
            if isinstance(errors, list) and errors:
                return "; ".join(localize_core_text(str(item)) for item in errors)
            for key in ("error_code", "status"):
                if outcome.get(key):
                    return str(outcome[key])
        return tr("common.unknown_error")

    # ── closing / i18n ────────────────────────────────────────────────────
    def _handle_close(self) -> bool:
        """Return True when the dialog may close now; otherwise start rollback."""
        if self._close_allowed:
            return True
        if self._close_requested:
            return False
        if self._agent_phase == "rolling_back":
            self._close_requested = True
            return False
        if self._busy_apply:
            self._close_requested = True
            self._dispose_terminal()
            return False
        if self._files_applied and not self._rolled_back and not self._integration_complete:
            self._close_requested = True
            self._start_rollback()
            return False
        # Nothing applied (or already rolled back / completed): close cleanly.
        self._seq += 1
        self._recheck_seq += 1
        self._rollback_seq += 1
        self._retrying_integration = False
        self._busy_plan = False
        self._dispose_terminal()
        return True

    def _finalize_close(self) -> None:
        self._close_allowed = True
        self._seq += 1
        self._recheck_seq += 1
        self._rollback_seq += 1
        self._dispose_terminal()
        self.reject()

    def retranslate(self, *_args: object) -> None:
        self.setWindowTitle(tr("onboarding.title"))
        self.title_label.setText(tr("onboarding.title"))
        self.stepper.retranslate()
        self.inspect_step.retranslate()
        self.configure_step.retranslate()
        self.review_step.retranslate()
        self.integrating_step.retranslate()
        self.complete_step.retranslate()
        if self._agent_phase == "failure":
            if self._failure_check_payload is not None:
                self._agent_failure_reasons = self._failure_reasons(self._failure_check_payload)
            self._refresh_integrating_ui()
        elif self._agent_phase == "success":
            self.integrating_step.set_success(tr("onboarding.agent_success"))
        else:
            self._refresh_integrating_ui()
        self.cancel_button.setText(tr("common.cancel"))
        self.back_button.setText(tr("onboarding.back"))
        self.next_button.setText(tr("onboarding.next"))
        self.apply_button.setText(tr("onboarding.apply"))
        self.finish_button.setText(tr("onboarding.finish"))
        self._update_buttons()

    def reject(self) -> None:  # noqa: D401 - Qt API
        if not self._handle_close():
            return
        self._close_allowed = True
        super().reject()

    def closeEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        if not self._handle_close():
            event.ignore()  # type: ignore[attr-defined]
            return
        self._close_allowed = True
        super().closeEvent(event)  # type: ignore[arg-type]
