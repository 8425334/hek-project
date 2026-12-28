"""HEK upgrade / reinstall dialog: preview → confirmation → apply → agent verification → result."""

from __future__ import annotations

import os
import shutil
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ...async_task import AsyncTaskSignals, submit
from ...i18n import language_manager, tr
from ...services.agent_cli import AGENT_SPECS, agent_argv, agent_label
from ...services.agent_language import append_agent_language_instruction
from ...services.desktop_request_service import DesktopRequestService
from ...services.core_i18n import (
    localize_action_kind,
    localize_action_reason,
    localize_check_message,
    localize_check_name,
    localize_core_text,
    localize_diagnostic,
    localize_warning,
)
from ...services.project_service import Project
from ...services.upgrade_service import UpgradeService
from ...theme import M3
from ...ui.spinner import RingSpinner
from ...ui.style import apply_style, make_button, make_label, make_notice, set_label_color
from ..desktop_requests import PromptHost
from ..onboarding.agent_monitor import AgentRunMonitor
from ..terminal.panel import TerminalPanel
from ..terminal.widget import SessionFactory

_PAGE_LOADING, _PAGE_PREVIEW, _PAGE_RESULT, _PAGE_AGENT = 0, 1, 2, 3

_TITLE_KEYS = {
    "upgrade": "upgrade.title_upgrade",
    "reinstall": "upgrade.title_reinstall",
}
_LOADING_PLAN_KEYS = {
    "upgrade": "upgrade.loading_plan_upgrade",
    "reinstall": "upgrade.loading_plan_reinstall",
}
_NOTE_KEYS = {
    "upgrade": "upgrade.note_upgrade",
    "reinstall": "upgrade.note_reinstall",
}
_APPLY_KEYS = {
    "upgrade": "upgrade.apply_upgrade",
    "reinstall": "upgrade.apply_reinstall",
}
_DONE_TITLE_KEYS = {
    "upgrade": "upgrade.done_title_upgrade",
    "reinstall": "upgrade.done_title_reinstall",
}


def _localized(items: object, localizer: object) -> list[str]:
    result: list[str] = []
    if not isinstance(items, list):
        return result
    for item in items:
        text = localizer(item) if callable(localizer) else str(item)  # type: ignore[operator]
        text = str(text or "").strip()
        if text and text not in result:
            result.append(text)
    return result


class UpgradeDialog(QDialog):
    completed = Signal()

    def __init__(
        self,
        parent: QWidget | None,
        project: Project,
        service: UpgradeService,
        *,
        mode: str = "upgrade",
        terminal_session_factory: SessionFactory | None = None,
        workspace_language: str = "",
        desktop_request_service: Any | None = None,
        workspace_id: str = "",
    ) -> None:
        super().__init__(parent)
        self._project = project
        self._service = service
        self._terminal_session_factory = terminal_session_factory
        self._workspace_language = str(workspace_language or "")
        self._desktop_request_service = desktop_request_service
        self._workspace_id = str(workspace_id or "")
        self._prompt_host: PromptHost | None = None
        self._prompt_session_id = ""
        self.mode = mode if mode in ("upgrade", "reinstall") else "upgrade"
        self._seq = 0
        self._check_seq = 0
        self._busy = False
        self._applying = False
        self._applied = False
        self._plan_result: dict[str, object] | None = None
        self._plan_error: str | None = None
        self._result_data: dict[str, object] | None = None
        self._previous_version = str(project.hek_version or "")
        self._agent_phase = "idle"
        self._agent_state: dict[str, object] | None = None
        self._agent_failure_reasons: list[str] = []
        self._failure_check_payload: dict[str, object] | None = None
        self._check_trigger = "state"
        self._agent_state_baseline: tuple[str, str, str] | None = None
        self._pre_expand_geometry = None
        self._pre_expand_maximized = False

        self._plan_signals = AsyncTaskSignals(self)
        self._plan_signals.finished.connect(self._on_plan_finished)
        self._plan_signals.failed.connect(self._on_plan_failed)
        self._apply_signals = AsyncTaskSignals(self)
        self._apply_signals.finished.connect(self._on_apply_finished)
        self._apply_signals.failed.connect(self._on_apply_failed)
        self._check_signals = AsyncTaskSignals(self)
        self._check_signals.finished.connect(self._on_check_finished)
        self._check_signals.failed.connect(self._on_check_failed)
        self._last_progress_state = ""

        self.setWindowTitle(tr(_TITLE_KEYS[self.mode]))
        self.setModal(True)
        self.setMinimumSize(640, 560)
        self.resize(680, 600)
        apply_style(self)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(10)

        self.title_label = make_label(tr(_TITLE_KEYS[self.mode]), "headline_small", parent=self)
        self.subtitle_label = make_label(
            f"{project.name} · {project.path}",
            "body_medium",
            color=M3["on_surface_variant"],
            parent=self,
            wrap=True,
        )
        root.addWidget(self.title_label)
        root.addWidget(self.subtitle_label)

        self.stack = QStackedWidget(self)
        self.stack.addWidget(self._build_loading_page())
        self.stack.addWidget(self._build_preview_page())
        self.stack.addWidget(self._build_result_page())
        self.stack.addWidget(self._build_agent_page())
        root.addWidget(self.stack, 1)

        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(8)
        self.close_button = make_button(
            tr("common.cancel"), "ghost", self.reject, parent=self, object_name="upgradeClose"
        )
        buttons.addWidget(self.close_button)
        buttons.addStretch(1)
        self.apply_button = make_button(
            tr(_APPLY_KEYS[self.mode]),
            "primary",
            self._start_apply,
            parent=self,
            object_name="upgradeApply",
        )
        buttons.addWidget(self.apply_button)
        root.addLayout(buttons)

        self._monitor = AgentRunMonitor(
            self,
            self.terminal_panel,
            self._fetch_agent_state,
            lambda: self._project.path,
            idle_fallback=True,
        )
        self._monitor.state_updated.connect(self._on_monitor_state)
        self._monitor.check_requested.connect(self._on_monitor_check)
        self._monitor.permission_changed.connect(self._on_permission_changed)
        self._monitor.finish_settled.connect(self._agent_success)
        self._monitor.terminal_finished.connect(self._on_agent_process_finished)
        self.terminal_panel.expand_toggled.connect(self._on_terminal_expand_toggled)
        language_manager.language_changed.connect(self.retranslate)
        self._start_plan()

    # ── public state ──────────────────────────────────────────────────────
    @property
    def applied(self) -> bool:
        return self._applied

    @property
    def agent_phase(self) -> str:
        return self._agent_phase

    @property
    def plan_result(self) -> dict[str, object] | None:
        return dict(self._plan_result) if self._plan_result is not None else None

    # ── pages ─────────────────────────────────────────────────────────────
    def _build_loading_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        layout.addStretch(1)
        self.spinner = RingSpinner(20, 2.5, page)
        self.loading_label = make_label(
            tr(_LOADING_PLAN_KEYS[self.mode]),
            "body_medium",
            color=M3["on_surface_variant"],
            parent=page,
            align=Qt.AlignmentFlag.AlignCenter,
        )
        layout.addWidget(self.spinner, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self.loading_label, 0)
        layout.addStretch(1)
        return page

    def _build_preview_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self.version_label = make_label("", "title_small", parent=page)
        self.note_label = make_notice(tr(_NOTE_KEYS[self.mode]), "info", page)
        layout.addWidget(self.version_label)
        layout.addWidget(self.note_label)

        self.actions_title = make_label("", "title_small", parent=page)
        layout.addWidget(self.actions_title)
        self.actions_list = QListWidget(page)
        self.actions_list.setObjectName("upgradeActionList")
        self.actions_list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.actions_list.setFixedHeight(170)
        layout.addWidget(self.actions_list)

        self.warnings_title = make_label(tr("upgrade.warnings"), "title_small", parent=page)
        self.warnings_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=page, wrap=True
        )
        self.warnings_title.setVisible(False)
        self.warnings_label.setVisible(False)
        layout.addWidget(self.warnings_title)
        layout.addWidget(self.warnings_label)

        self.blocked_label = make_notice("", "error", page)
        self.blocked_label.setVisible(False)
        layout.addWidget(self.blocked_label)

        self.confirm_check = QCheckBox(tr("upgrade.confirm"), page)
        self.confirm_check.toggled.connect(self._update_buttons)
        layout.addWidget(self.confirm_check)

        self.error_label = make_label("", "body_small", color=M3["error"], parent=page, wrap=True)
        self.error_label.setVisible(False)
        layout.addWidget(self.error_label)
        layout.addStretch(1)
        return page

    def _build_result_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.result_title = make_label("", "headline_small", parent=page)
        self.result_summary = make_label(
            "", "body_medium", color=M3["on_surface_variant"], parent=page, wrap=True
        )
        self.agent_note_label = make_label(
            "", "body_small", color=M3["warning"], parent=page, wrap=True
        )
        self.agent_note_label.setVisible(False)
        self.receipt_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=page, wrap=True
        )
        self.result_terminal_title = make_label(
            tr("upgrade.done.terminal_logs"), "title_small", parent=page
        )
        self.result_terminal_title.setVisible(False)
        self.result_terminal_host = QWidget(page)
        self._result_terminal_layout = QVBoxLayout(self.result_terminal_host)
        self._result_terminal_layout.setContentsMargins(0, 0, 0, 0)
        self._result_terminal_layout.setSpacing(0)
        self.result_terminal_host.setVisible(False)
        layout.addWidget(self.result_title)
        layout.addWidget(self.result_summary)
        layout.addWidget(self.agent_note_label)
        layout.addWidget(self.receipt_label)
        layout.addWidget(self.result_terminal_title)
        layout.addWidget(self.result_terminal_host, 1)
        return page

    def _build_agent_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self.agent_spinner = RingSpinner(20, 2.5, page)
        self.agent_status_label = make_label(
            tr("upgrade.agent_running"), "body_medium", parent=page, wrap=True
        )
        status_row = QHBoxLayout()
        status_row.setContentsMargins(0, 0, 0, 0)
        status_row.setSpacing(8)
        status_row.addWidget(self.agent_spinner, 0, Qt.AlignmentFlag.AlignVCenter)
        status_row.addWidget(self.agent_status_label, 1, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(status_row)

        self.terminal_panel = TerminalPanel(
            page,
            session_factory=self._terminal_session_factory,
            show_header=True,
        )
        self.terminal_panel.setMinimumHeight(260)
        layout.addWidget(self.terminal_panel, 1)

        self.agent_failure_label = make_label(
            "", "body_small", color=M3["error"], parent=page, wrap=True
        )
        self.agent_failure_label.setVisible(False)
        layout.addWidget(self.agent_failure_label)

        self.retry_button = make_button(
            tr("common.retry"),
            "outlined",
            self._retry_agent,
            parent=page,
            object_name="upgradeRetryAgent",
        )
        self.retry_button.setVisible(False)
        layout.addWidget(self.retry_button, 0, Qt.AlignmentFlag.AlignLeft)
        return page

    def _on_terminal_expand_toggled(self, expanded: bool) -> None:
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

    # ── plan ──────────────────────────────────────────────────────────────
    def _start_plan(self) -> None:
        if self._busy:
            return
        self._seq += 1
        seq = self._seq
        self._busy = True
        self._plan_result = None
        self._plan_error = None
        self._show_loading(_LOADING_PLAN_KEYS[self.mode])
        submit(
            seq,
            lambda: self._service.plan(self._project.path, self.mode),
            self._plan_signals,
        )

    def _show_loading(self, label_key: str) -> None:
        self.spinner.start()
        self.loading_label.setText(tr(label_key))
        self.stack.setCurrentIndex(_PAGE_LOADING)
        self.error_label.setVisible(False)
        self._update_buttons()

    def _on_plan_finished(self, seq: int, payload: object) -> None:
        if seq != self._seq:
            return
        self._busy = False
        self.spinner.stop()
        self._plan_error = None
        self._plan_result = (
            dict(payload)
            if isinstance(payload, dict)
            else {"status": "blocked", "blocked": True, "errors": [tr("detail.invalid_data")]}
        )
        if self._plan_result.get("installed_version"):
            self._previous_version = str(self._plan_result.get("installed_version"))
        self._render_preview()
        self.stack.setCurrentIndex(_PAGE_PREVIEW)
        self.error_label.setVisible(False)
        self._update_buttons()

    def _on_plan_failed(self, seq: int, error: object) -> None:
        if seq != self._seq:
            return
        self._busy = False
        self.spinner.stop()
        self._plan_error = str(error) or tr("common.unknown_error")
        self._plan_result = {
            "status": "blocked",
            "blocked": True,
            "plan": {"actions": []},
            "warnings": [],
            "errors": [self._plan_error],
            "diagnostics": [],
        }
        self._render_preview()
        self.stack.setCurrentIndex(_PAGE_PREVIEW)
        self.error_label.setVisible(False)
        self._update_buttons()

    def _render_preview(self) -> None:
        result = self._plan_result or {}
        plan = result.get("plan") if isinstance(result.get("plan"), dict) else {}
        actions = plan.get("actions") if isinstance(plan, dict) else []
        actions = actions if isinstance(actions, list) else []
        installed = str(result.get("installed_version") or self._project.hek_version or "")
        latest = str(result.get("kit_version") or self._service.current_version() or installed)
        if self.mode == "upgrade":
            self.version_label.setText(
                tr("upgrade.version_upgrade", installed=installed or "-", latest=latest or "-")
            )
        else:
            self.version_label.setText(tr("upgrade.version_reinstall", latest=latest or "-"))

        self.actions_title.setText(tr("upgrade.actions_title", count=len(actions)))
        self.actions_list.clear()
        if not actions:
            self.actions_list.addItem(QListWidgetItem(tr("upgrade.none")))
        for action in actions:
            if not isinstance(action, dict):
                continue
            kind = localize_action_kind(action.get("kind") or "")
            target = str(action.get("target") or "")
            item = QListWidgetItem(f"{kind}  {target}")
            reason = localize_action_reason(action.get("reason") or "")
            if reason:
                item.setToolTip(reason)
            self.actions_list.addItem(item)
        rows = max(1, self.actions_list.count())
        self.actions_list.setFixedHeight(min(170, max(44, rows * 26 + 10)))

        warnings = _localized(result.get("warnings"), localize_warning) or _localized(
            plan.get("warnings") if isinstance(plan, dict) else None, localize_warning
        )
        self.warnings_title.setVisible(bool(warnings))
        self.warnings_label.setVisible(bool(warnings))
        self.warnings_label.setText("\n".join(f"• {text}" for text in warnings))

        errors = _localized(result.get("errors"), localize_core_text) + _localized(
            [
                d
                for d in (result.get("diagnostics") or [])
                if isinstance(d, dict) and d.get("level") == "blocked"
            ],
            localize_diagnostic,
        )
        errors = list(dict.fromkeys(errors))
        if self._plan_error is not None:
            self.blocked_label.setText(tr("upgrade.plan_failed", error=self._plan_error))
            self.blocked_label.setVisible(True)
        elif bool(result.get("blocked")) or result.get("status") != "preview":
            message = tr("upgrade.blocked")
            if errors:
                message = f"{message} {'; '.join(errors)}"
            self.blocked_label.setText(message)
            self.blocked_label.setVisible(True)
        else:
            self.blocked_label.setVisible(False)

    def _can_apply(self) -> bool:
        if self._plan_error is not None or not self._plan_result:
            return False
        plan = self._plan_result
        return (
            plan.get("status") == "preview"
            and not plan.get("blocked")
            and bool(plan.get("plan_id"))
            and self.confirm_check.isChecked()
        )

    # ── apply ─────────────────────────────────────────────────────────────
    def _start_apply(self) -> None:
        if self._busy or not self._can_apply():
            return
        plan_id = str((self._plan_result or {}).get("plan_id") or "")
        self._seq += 1
        seq = self._seq
        self._busy = True
        self._applying = True
        self._show_loading("upgrade.loading_apply")
        submit(seq, lambda: self._service.apply(self._project.path, plan_id), self._apply_signals)

    def _on_apply_finished(self, seq: int, payload: object) -> None:
        if seq != self._seq:
            return
        self._busy = False
        self._applying = False
        self.spinner.stop()
        if isinstance(payload, dict) and payload.get("status") == "ok":
            self._applied = True
            self._result_data = dict(payload)
            self._start_agent_guidance()
            return
        self._restore_preview_with_error(self._outcome_error(payload))

    def _on_apply_failed(self, seq: int, error: object) -> None:
        if seq != self._seq:
            return
        self._busy = False
        self._applying = False
        self.spinner.stop()
        self._restore_preview_with_error(str(error) or tr("common.unknown_error"))

    def _restore_preview_with_error(self, message: str) -> None:
        self.error_label.setText(tr("upgrade.apply_failed", error=message))
        self.error_label.setVisible(True)
        self._render_preview()
        self.stack.setCurrentIndex(_PAGE_PREVIEW)
        self._update_buttons()

    # ── agent verification ────────────────────────────────────────────────
    def _agent_state_value(self) -> str | None:
        return self._monitor.state_value()

    def _fetch_agent_state(self) -> dict[str, object] | None:
        try:
            info = self._service.agent_state(self._project.path)
        except Exception:  # noqa: BLE001 - state read is best-effort
            info = None
        return dict(info) if isinstance(info, dict) else None

    def _latest_agent_state(self) -> dict[str, object] | None:
        return self._monitor.fetch_state()

    def _set_agent_status(self, text: str, color: str) -> None:
        self.agent_status_label.setText(text)
        set_label_color(self.agent_status_label, color)

    def _set_agent_spinner(self, running: bool) -> None:
        self.agent_spinner.setVisible(running)
        if running:
            self.agent_spinner.start()
        else:
            self.agent_spinner.stop()

    def _start_agent_guidance(self, reasons: list[str] | None = None) -> None:
        agent_id = str((self._plan_result or {}).get("agent") or "")
        spec = AGENT_SPECS.get(agent_id)
        if spec is None:
            self._finish_without_agent()
            return
        command, _kind = spec
        if not shutil.which(command):
            self._agent_failed([tr("onboarding.agent_cli_missing", command=command)])
            return
        plan_id = str((self._plan_result or {}).get("plan_id") or "")
        try:
            handoff = self._service.handoff(
                self._project.path,
                plan_id,
                mode=self.mode,
                previous_version=self._previous_version or None,
                reasons=reasons,
            )
        except TypeError:
            try:
                handoff = self._service.handoff(self._project.path, plan_id)
            except Exception:  # noqa: BLE001
                handoff = {}
        except Exception:  # noqa: BLE001
            handoff = {}
        prompt = str((handoff or {}).get("prompt") or "").strip()
        if not prompt:
            prompt = tr("onboarding.agent_prompt_fallback")
        prompt = append_agent_language_instruction(
            prompt, workspace_language=self._workspace_language
        )
        argv = agent_argv(agent_id, prompt, self._project.path)
        if argv is None:
            self._finish_without_agent()
            return
        self._dispose_terminal()
        terminal_env = self._start_prompt_session(self._project.path)
        started = self.terminal_panel.start(
            argv,
            self._project.path,
            env=terminal_env,
            title=f"{agent_label(agent_id)} · {self._project.name}",
            subtitle=self._project.path,
        )
        if not started:
            self._end_prompt_session()
            self._agent_failed([tr("onboarding.agent_start_failed")])
            return
        self._agent_phase = "running"
        self._last_progress_state = ""
        self._agent_failure_reasons = []
        self._failure_check_payload = None
        self.agent_failure_label.setVisible(False)
        self.retry_button.setVisible(False)
        self._set_agent_status(tr("upgrade.agent_running"), M3["primary"])
        self._set_agent_spinner(True)
        self.stack.setCurrentIndex(_PAGE_AGENT)
        if self.width() < 860:
            self.resize(860, 720)
        self._monitor.start()
        self._update_buttons()

    def _finish_without_agent(self) -> None:
        self._dispose_terminal()
        self._agent_phase = "success"
        self._render_result()
        self.agent_note_label.setText(tr("upgrade.agent_not_configured"))
        self.agent_note_label.setVisible(True)
        self.stack.setCurrentIndex(_PAGE_RESULT)
        self.completed.emit()
        self._update_buttons()

    def _state_tracked(self) -> bool:
        return self._monitor.state_tracked()

    def _stale_ready_state(self, info: dict[str, object]) -> bool:
        return self._monitor.stale_ready(info)

    def _on_project_events(self, events: list[dict]) -> None:
        self._monitor.refresh_from_events(events)

    def _on_monitor_state(self, _state: str, _info: object) -> None:
        if self._agent_phase != "running":
            return
        self._last_progress_state = _state

    def _on_monitor_check(self, trigger: str) -> None:
        if self._agent_phase in ("running", "waiting", "incomplete"):
            self._begin_check(trigger=trigger)

    def _on_permission_changed(self, active: bool) -> None:
        if self._agent_phase not in ("running", "waiting", "incomplete"):
            return
        if active:
            if self._agent_phase in ("running", "incomplete"):
                self._monitor.pause_idle()
                self._agent_phase = "waiting"
                self._set_agent_spinner(False)
                self._set_agent_status(tr("onboarding.agent_waiting_permission"), M3["warning"])
                try:
                    self.terminal_panel.terminal.setFocus()
                except RuntimeError:
                    pass
        elif self._agent_phase in ("waiting", "incomplete"):
            self._agent_phase = "running"
            self._agent_failure_reasons = []
            self._failure_check_payload = None
            self.agent_failure_label.setVisible(False)
            self._set_agent_spinner(True)
            self._set_agent_status(tr("upgrade.agent_running"), M3["primary"])
            self._update_buttons()

    def _on_agent_process_finished(self) -> None:
        if self._agent_phase == "finishing":
            self._agent_success()
            return
        if self._agent_phase not in ("running", "waiting", "incomplete"):
            return
        info = self._latest_agent_state()
        state = self._agent_state_value()
        if state in ("failed", "blocked"):
            message = str(info.get("message") or "").strip() if isinstance(info, dict) else ""
            self._agent_failed([
                message or tr("onboarding.agent_state_failed_reason", state=state)
            ])
            return
        if state == "ready":
            self._begin_check(trigger="state")
            return
        if isinstance(info, dict) and info.get("present") and info.get("valid"):
            self._agent_failed([tr("upgrade.agent_exited_without_ready")])
            return
        self._begin_check(trigger="exit")

    def _begin_check(self, *, trigger: str = "state") -> None:
        if self._agent_phase not in ("running", "waiting", "incomplete"):
            return
        self._check_trigger = trigger
        self._monitor.pause_idle()
        self._agent_phase = "checking"
        self._set_agent_spinner(True)
        self._set_agent_status(tr("upgrade.agent_checking"), M3["primary"])
        self._check_seq += 1
        seq = self._check_seq
        submit(seq, lambda: self._service.check(self._project.path), self._check_signals)

    def _terminal_alive(self) -> bool:
        try:
            return bool(self.terminal_panel.terminal.running)
        except RuntimeError:
            return False

    def _mark_incomplete(
        self, payload: dict[str, object] | None, reasons: list[str]
    ) -> None:
        """Verification is not clean yet but the agent is still running."""
        self._failure_check_payload = dict(payload) if payload is not None else None
        self._agent_failure_reasons = list(reasons) or [tr("common.unknown_error")]
        self._agent_phase = "incomplete"
        self._set_agent_spinner(True)
        self._set_agent_status(tr("upgrade.agent_incomplete"), M3["warning"])
        self.agent_failure_label.setText(
            "\n".join(f"• {reason}" for reason in self._agent_failure_reasons)
        )
        self.agent_failure_label.setVisible(True)
        self.retry_button.setVisible(False)
        self.stack.setCurrentIndex(_PAGE_AGENT)
        self._update_buttons()

    def _on_check_finished(self, seq: int, payload: object) -> None:
        if seq != self._check_seq or self._agent_phase != "checking":
            return
        if not isinstance(payload, dict):
            self._agent_failed([tr("detail.invalid_data")])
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
            self._agent_failed(reasons)
            return
        if payload.get("ok"):
            if state_known and reported != "ready":
                if self._check_trigger == "exit":
                    self._agent_failed([tr("upgrade.agent_exited_without_ready")])
                    return
                # State machine still in progress; wait for `ready`.
                self._agent_phase = "running"
                self._set_agent_spinner(True)
                self._set_agent_status(tr("upgrade.agent_running"), M3["primary"])
                self._update_buttons()
                return
            if state_known and reported == "ready":
                # Verified via the state machine; wait for the agent to finish
                # its current turn/summary before stopping the terminal.
                self._begin_finishing()
                return
            if self._terminal_alive():
                # Idle-triggered verification can succeed while the agent is
                # still streaming its final summary; settle on a stable screen
                # before stopping the terminal so output is not truncated.
                self._begin_finishing()
                return
            self._agent_success()
            return
        reasons = self._failure_reasons(payload)
        if not state_known and self._terminal_alive():
            self._mark_incomplete(dict(payload), reasons)
            return
        self._agent_failed(reasons)

    def _on_check_failed(self, seq: int, error: object) -> None:
        if seq != self._check_seq or self._agent_phase != "checking":
            return
        reasons = [
            tr(
                "onboarding.agent_recheck_failed",
                error=str(error) or tr("common.unknown_error"),
            )
        ]
        if not self._state_tracked() and self._terminal_alive():
            self._mark_incomplete(None, reasons)
            return
        self._agent_failed(reasons)

    def _begin_finishing(self) -> None:
        self._agent_phase = "finishing"
        self._set_agent_spinner(True)
        self._set_agent_status(tr("upgrade.agent_finishing"), M3["primary"])
        self._monitor.begin_finishing()
        self._update_buttons()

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
        placeholders = check.get("placeholders") if isinstance(check.get("placeholders"), list) else []
        for entry in placeholders[:8]:
            reasons.append(str(entry))
        if not reasons:
            diagnostics = check.get("diagnostics") if isinstance(check.get("diagnostics"), list) else []
            for item in diagnostics:
                if isinstance(item, dict) and item.get("level") == "blocked":
                    reasons.append(localize_diagnostic(item))
        if not reasons:
            reasons.append(tr("common.unknown_error"))
        return list(dict.fromkeys(reasons))

    def _attach_terminal_to_result(self) -> None:
        self.terminal_panel.set_expand_visible(True)
        self.terminal_panel.setMinimumHeight(240)
        self._result_terminal_layout.addWidget(self.terminal_panel)
        self.terminal_panel.show()
        self.result_terminal_title.setVisible(True)
        self.result_terminal_host.setVisible(True)

    def _agent_success(self) -> None:
        self._agent_phase = "success"
        self._agent_failure_reasons = []
        self._failure_check_payload = None
        self._dispose_terminal()
        self._attach_terminal_to_result()
        self._render_result()
        self.agent_note_label.setVisible(False)
        self.stack.setCurrentIndex(_PAGE_RESULT)
        self.completed.emit()
        self._update_buttons()

    def _agent_failed(self, reasons: list[str]) -> None:
        self._dispose_terminal()
        self._agent_phase = "failure"
        self._agent_failure_reasons = list(dict.fromkeys(reasons)) or [tr("common.unknown_error")]
        self._set_agent_spinner(False)
        self._set_agent_status(tr("upgrade.agent_failed"), M3["error"])
        self.agent_failure_label.setText(
            "\n".join(f"• {reason}" for reason in self._agent_failure_reasons)
        )
        self.agent_failure_label.setVisible(True)
        self.retry_button.setVisible(True)
        self.stack.setCurrentIndex(_PAGE_AGENT)
        self._update_buttons()

    def _retry_agent(self) -> None:
        if self._agent_phase != "failure" or self._applying:
            return
        reasons = list(self._agent_failure_reasons)
        self._agent_failure_reasons = []
        self._start_agent_guidance(reasons=reasons)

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
                kind=str(self.mode or "upgrade"),
                workspace_id=self._workspace_id or None,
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
            self.terminal_panel.stop()
        except RuntimeError:
            pass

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

    def _render_result(self) -> None:
        data = self._result_data or {}
        result = self._plan_result or {}
        version = str(result.get("kit_version") or self._service.current_version() or "")
        self.result_title.setText(tr(_DONE_TITLE_KEYS[self.mode]))
        self.result_summary.setText(tr("upgrade.done_summary", version=version or "-"))
        receipt = data.get("receipt")
        receipt_path = ""
        if isinstance(receipt, dict):
            receipt_path = str(receipt.get("receipt_path") or "")
        if not receipt_path:
            receipt_path = str(data.get("receipt_path") or "")
        self.receipt_label.setVisible(bool(receipt_path))
        if receipt_path:
            self.receipt_label.setText(tr("upgrade.done_receipt", path=receipt_path))

    # ── buttons / i18n / dialog ───────────────────────────────────────────
    def _update_buttons(self, *_args: object) -> None:
        page = self.stack.currentIndex()
        self.apply_button.setVisible(page == _PAGE_PREVIEW)
        self.apply_button.setEnabled(page == _PAGE_PREVIEW and self._can_apply() and not self._busy)
        agent_busy = self._agent_phase in ("running", "waiting", "checking", "finishing")
        self.close_button.setEnabled(not self._applying and not agent_busy)
        self.close_button.setText(
            tr("upgrade.close") if page == _PAGE_RESULT else tr("common.cancel")
        )
        self.confirm_check.setEnabled(not self._busy and not self._applied)

    def retranslate(self, *_args: object) -> None:
        self.setWindowTitle(tr(_TITLE_KEYS[self.mode]))
        self.title_label.setText(tr(_TITLE_KEYS[self.mode]))
        self.note_label.setText(tr(_NOTE_KEYS[self.mode]))
        self.result_terminal_title.setText(tr("upgrade.done.terminal_logs"))
        self.warnings_title.setText(tr("upgrade.warnings"))
        self.confirm_check.setText(tr("upgrade.confirm"))
        self.apply_button.setText(tr(_APPLY_KEYS[self.mode]))
        if self.stack.currentIndex() == _PAGE_LOADING:
            self.loading_label.setText(tr(_LOADING_PLAN_KEYS[self.mode]))
        if self._plan_result is not None and not self._applied:
            self._render_preview()
        if self._agent_phase == "running":
            self._set_agent_status(tr("upgrade.agent_running"), M3["primary"])
        elif self._agent_phase == "checking":
            self._set_agent_status(tr("upgrade.agent_checking"), M3["primary"])
        elif self._agent_phase == "waiting":
            self._set_agent_status(tr("onboarding.agent_waiting_permission"), M3["warning"])
        elif self._agent_phase == "incomplete":
            if self._failure_check_payload is not None:
                self._agent_failure_reasons = self._failure_reasons(self._failure_check_payload)
                self.agent_failure_label.setText(
                    "\n".join(f"• {reason}" for reason in self._agent_failure_reasons)
                )
            self._set_agent_status(tr("upgrade.agent_incomplete"), M3["warning"])
        elif self._agent_phase == "finishing":
            self._set_agent_status(tr("upgrade.agent_finishing"), M3["primary"])
        elif self._agent_phase == "failure":
            self._set_agent_status(tr("upgrade.agent_failed"), M3["error"])
        if self._result_data is not None and self.stack.currentIndex() == _PAGE_RESULT:
            self._render_result()
        self._update_buttons()

    def reject(self) -> None:  # noqa: D401 - Qt API
        if self._applying:
            return
        self._seq += 1
        self._check_seq += 1
        self._busy = False
        self._dispose_terminal()
        super().reject()

    def closeEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        if self._applying:
            event.ignore()  # type: ignore[attr-defined]
            return
        self._seq += 1
        self._check_seq += 1
        self._busy = False
        self._dispose_terminal()
        super().closeEvent(event)  # type: ignore[arg-type]
