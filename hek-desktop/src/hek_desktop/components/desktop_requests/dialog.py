"""Dialog asking the user to confirm an MCP-originated Desktop-only request."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QDialog, QHBoxLayout, QVBoxLayout, QWidget

from ...i18n import language_manager, tr
from ...theme import M3
from ...ui.style import (
    apply_style,
    make_button,
    make_label,
    set_label_color,
)
from ...ui.widgets import MaterialComboBox


class RequestDialog(QDialog):
    confirm_requested = Signal()
    configure_approvers_requested = Signal()

    _CONFIG_ERROR_CODES = frozenset(
        {"approval.config-missing", "approval.config-invalid"}
    )

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._request: dict[str, Any] = {}
        self._preview: dict[str, Any] | None = None
        self._busy = False
        self._error: str | None = None
        self._config_required = False
        self.setModal(True)
        self.setMinimumWidth(520)
        apply_style(self)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 20)
        root.setSpacing(10)

        self.title_label = make_label("", "headline_small", parent=self)
        self.subtitle_label = make_label(
            "", "body_medium", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        root.addWidget(self.title_label)
        root.addWidget(self.subtitle_label)

        self.detail_label = make_label("", "body_medium", parent=self, wrap=True)
        root.addWidget(self.detail_label)

        self.preview_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        self.preview_label.setVisible(False)
        root.addWidget(self.preview_label)

        self.approver_caption = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self
        )
        self.approver_combo = MaterialComboBox(self)
        self.approver_combo.setObjectName("desktopRequestApproverCombo")
        self.approver_caption.setVisible(False)
        self.approver_combo.setVisible(False)
        root.addWidget(self.approver_caption)
        root.addWidget(self.approver_combo)

        self.helper_label = make_label("", "body_small", parent=self, wrap=True)
        root.addWidget(self.helper_label)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        self.configure_button = make_button(
            "",
            "tonal",
            self.configure_approvers_requested.emit,
            parent=self,
            object_name="desktopRequestConfigureApprovers",
        )
        self.configure_button.setVisible(False)
        actions.addWidget(self.configure_button)
        actions.addStretch(1)
        self.decline_button = make_button(
            "", "ghost", self.reject, parent=self, object_name="desktopRequestDecline"
        )
        self.confirm_button = make_button(
            "",
            "primary",
            self.confirm_requested.emit,
            parent=self,
            object_name="desktopRequestConfirm",
        )
        actions.addWidget(self.decline_button)
        actions.addWidget(self.confirm_button)
        root.addLayout(actions)

        language_manager.language_changed.connect(self.retranslate)
        self.retranslate()

    # ── public API ────────────────────────────────────────────────────────
    @property
    def request(self) -> dict[str, Any]:
        return dict(self._request)

    @property
    def operation(self) -> str:
        return str(self._request.get("operation") or "")

    def set_request(self, request: dict[str, Any]) -> None:
        self._request = dict(request or {})
        self._preview = None
        self._error = None
        self._config_required = False
        self._render()

    def set_preview(self, preview: dict[str, Any] | None) -> None:
        self._preview = dict(preview) if isinstance(preview, dict) else None
        self._error = None
        candidates = (
            self._preview.get("candidates")
            if isinstance(self._preview, dict)
            and isinstance(self._preview.get("candidates"), list)
            else []
        )
        self._config_required = self.operation == "approval.apply" and not any(
            isinstance(item, dict) and item.get("id") for item in candidates
        )
        self._render()

    def set_preview_error(self, message: str, *, error_code: str = "") -> None:
        self._preview = None
        text = str(message or tr("common.unknown_error"))
        self._error = text
        code = str(error_code or "")
        lowered = text.lower()
        message_requires_config = (
            "approval.yaml is not configured" in lowered
            or "approval.yaml is missing" in lowered
            or "approval.yaml invalid" in lowered
        )
        self._config_required = self.operation == "approval.apply" and (
            code in self._CONFIG_ERROR_CODES or message_requires_config
        )
        self._render()

    def selected_approver_id(self) -> str:
        data = self.approver_combo.currentData()
        return str(data) if isinstance(data, str) and data else ""

    def set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        if busy:
            self._error = None
        self._render()

    def set_error(self, message: str, *, error_code: str = "") -> None:
        self._busy = False
        self._error = str(message or tr("common.unknown_error"))
        if (
            self.operation == "approval.apply"
            and str(error_code or "") in self._CONFIG_ERROR_CODES
        ):
            self._config_required = True
        self._render()

    # ── rendering ─────────────────────────────────────────────────────────
    def _detail_text(self) -> str:
        request = self._request
        params = request.get("params") if isinstance(request.get("params"), dict) else {}
        if self.operation == "agent.normalize":
            raw_agents = params.get("agents") if isinstance(params.get("agents"), list) else []
            agents = ", ".join(str(item) for item in raw_agents if item) or "-"
            lines = [
                tr(
                    "desktop_request.agent_normalize_summary",
                    agents=agents,
                    requester=request.get("requester") or params.get("requester") or "-",
                )
            ]
            raw_findings = params.get("findings") if isinstance(params.get("findings"), list) else []
            displayed = 0
            for item in raw_findings:
                if not isinstance(item, dict):
                    continue
                lines.append(
                    tr(
                        "desktop_request.agent_normalize_finding",
                        agent=str(item.get("agent") or "-"),
                        category=str(item.get("category") or "-"),
                        status=str(item.get("status") or "-"),
                        target=str(item.get("target") or "-"),
                    )
                )
                displayed += 1
                if displayed >= 50:
                    break
            if displayed == 0:
                lines.append(tr("desktop_request.agent_normalize_no_findings"))
            return "\n".join(lines)
        if self.operation == "onboarding.install":
            lines = [
                tr(
                    "desktop_request.install_summary",
                    agent=params.get("agent") or "-",
                    tier=params.get("tier", 2),
                    unit_id=params.get("unit_id") or "-",
                    workspace_id=params.get("workspace_id") or "-",
                )
            ]
            facts = params.get("project_facts") if isinstance(params.get("project_facts"), dict) else {}
            if facts.get("name") or facts.get("owner"):
                lines.append(
                    tr(
                        "desktop_request.install_facts",
                        name=facts.get("name") or "-",
                        owner=facts.get("owner") or "-",
                    )
                )
            return "\n".join(lines)
        lines = [
            tr(
                "desktop_request.approval_summary",
                scope=params.get("scope") or "-",
                change_id=params.get("change_id") or params.get("subject_id") or "-",
                requester=params.get("requester") or "-",
            )
        ]
        if params.get("reason"):
            lines.append(tr("desktop_request.reason", reason=str(params.get("reason"))))
        return "\n".join(lines)

    def _render(self) -> None:
        is_approval = self.operation == "approval.apply"
        is_agent_normalize = self.operation == "agent.normalize"
        if is_agent_normalize:
            title_key = "desktop_request.title_agent_normalize"
            subtitle_key = "desktop_request.subtitle_agent_normalize"
        elif is_approval:
            title_key = "desktop_request.title_approval"
            subtitle_key = "desktop_request.subtitle_approval"
        else:
            title_key = "desktop_request.title_install"
            subtitle_key = "desktop_request.subtitle_install"
        self.setWindowTitle(tr(title_key))
        self.title_label.setText(self.windowTitle())
        self.subtitle_label.setText(tr(subtitle_key))
        self.detail_label.setText(self._detail_text())
        self.preview_label.setVisible(is_approval)
        self.approver_caption.setVisible(is_approval)
        self.approver_combo.setVisible(is_approval)
        self.approver_caption.setText(tr("desktop_request.approver"))
        if is_approval:
            current = self.approver_combo.currentData()
            self.approver_combo.blockSignals(True)
            self.approver_combo.clear()
            candidates = []
            if isinstance(self._preview, dict) and isinstance(self._preview.get("candidates"), list):
                candidates = [
                    item
                    for item in self._preview.get("candidates") or []
                    if isinstance(item, dict) and item.get("id")
                ]
            for candidate in candidates:
                label = str(candidate.get("name") or candidate.get("id"))
                self.approver_combo.addItem(f"{label} ({candidate.get('id')})", str(candidate.get("id")))
            if isinstance(current, str) and current:
                idx = self.approver_combo.findData(current)
                if idx >= 0:
                    self.approver_combo.setCurrentIndex(idx)
            self.approver_combo.blockSignals(False)
            if isinstance(self._preview, dict):
                digest = str(self._preview.get("digest") or "")
                mode = str(self._preview.get("approval_mode") or "single")
                self.preview_label.setText(
                    tr("desktop_request.digest", digest=digest, mode=mode)
                )
            else:
                self.preview_label.setText(tr("desktop_request.preview_pending"))
        else:
            self.preview_label.setText("")
        self.configure_button.setText(tr("desktop_request.configure_approvers"))
        self.configure_button.setVisible(is_approval and self._config_required)
        self.configure_button.setEnabled(not self._busy)
        self.decline_button.setText(tr("desktop_request.decline"))
        self.confirm_button.setText(
            tr("desktop_request.processing") if self._busy else tr("desktop_request.confirm")
        )
        self.decline_button.setEnabled(not self._busy)
        self.approver_combo.setEnabled(not self._busy)
        ready = bool(self._request) and not self._busy and self._error is None
        if is_approval:
            ready = ready and self.approver_combo.count() > 0
        self.confirm_button.setEnabled(ready)
        helper_error = False
        if self._error is not None:
            helper_text = self._error
            helper_error = True
        elif self._busy:
            helper_text = tr("desktop_request.processing")
        elif is_approval and self._preview is not None and self.approver_combo.count() == 0:
            helper_text = tr("desktop_request.no_approvers")
            helper_error = True
        else:
            helper_text = tr("desktop_request.helper")
        self.helper_label.setText(helper_text)
        set_label_color(self.helper_label, M3["error"] if helper_error else M3["on_surface_variant"])

    def retranslate(self, *_args: object) -> None:
        self._render()

    # ── dialog behaviour ──────────────────────────────────────────────────
    def showEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)  # type: ignore[arg-type]
        QTimer.singleShot(0, self.confirm_button.setFocus)

    def reject(self) -> None:  # noqa: D401 - Qt API
        if self._busy:
            return
        super().reject()

    def closeEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        if self._busy:
            event.ignore()  # type: ignore[attr-defined]
            return
        super().closeEvent(event)  # type: ignore[arg-type]
