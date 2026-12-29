"""Dialog asking the user to confirm an MCP-originated Desktop-only request."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QDialog, QHBoxLayout, QVBoxLayout, QWidget

from ...i18n import language_manager, tr
from ...theme import M3
from ...ui import metrics
from ...ui.style import (
    apply_style,
    make_button,
    make_label,
    set_label_color,
)


class RequestDialog(QDialog):
    confirm_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._request: dict[str, Any] = {}
        self._busy = False
        self._error: str | None = None
        self.setModal(True)
        metrics.min_width(self, 520)
        apply_style(self)

        root = QVBoxLayout(self)
        metrics.margins(root, 24, 24, 24, 20)
        metrics.spacing(root, 10)

        self.title_label = make_label("", "headline_small", parent=self)
        self.subtitle_label = make_label(
            "", "body_medium", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        root.addWidget(self.title_label)
        root.addWidget(self.subtitle_label)

        self.detail_label = make_label("", "body_medium", parent=self, wrap=True)
        root.addWidget(self.detail_label)

        self.helper_label = make_label("", "body_small", parent=self, wrap=True)
        root.addWidget(self.helper_label)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(actions, 8)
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
        self._error = None
        self._render()

    def set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        if busy:
            self._error = None
        self._render()

    def set_error(self, message: str, *, error_code: str = "") -> None:
        self._busy = False
        self._error = str(message or tr("common.unknown_error"))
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
        return str(request.get("operation") or "")

    def _render(self) -> None:
        is_agent_normalize = self.operation == "agent.normalize"
        if is_agent_normalize:
            title_key = "desktop_request.title_agent_normalize"
            subtitle_key = "desktop_request.subtitle_agent_normalize"
        else:
            title_key = "desktop_request.title_install"
            subtitle_key = "desktop_request.subtitle_install"
        self.setWindowTitle(tr(title_key))
        self.title_label.setText(self.windowTitle())
        self.subtitle_label.setText(tr(subtitle_key))
        self.detail_label.setText(self._detail_text())
        self.decline_button.setText(
            tr("desktop_request.ignore") if is_agent_normalize else tr("desktop_request.decline")
        )
        self.confirm_button.setText(
            tr("desktop_request.processing") if self._busy else tr("desktop_request.confirm")
        )
        self.decline_button.setEnabled(not self._busy)
        ready = bool(self._request) and not self._busy and self._error is None
        self.confirm_button.setEnabled(ready)
        helper_error = False
        if self._error is not None:
            helper_text = self._error
            helper_error = True
        elif self._busy:
            helper_text = tr("desktop_request.processing")
        elif is_agent_normalize:
            helper_text = tr("desktop_request.helper_agent_normalize")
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
