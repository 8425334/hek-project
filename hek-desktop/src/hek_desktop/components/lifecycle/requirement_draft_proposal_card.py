"""Card showing an agent-proposed requirement draft for user review."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from ...i18n import language_manager, tr
from ...theme import M3
from ...ui.style import make_button, make_label


class RequirementDraftProposalCard(QFrame):
    apply_requested = Signal(object)
    dismiss_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("draftProposalCard")
        self._request: dict[str, Any] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)
        self.title_label = make_label("", "title_small", parent=self)
        layout.addWidget(self.title_label)
        self.body_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        layout.addWidget(self.body_label)
        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(6)
        self.apply_button = make_button(
            "",
            "primary",
            self._emit_apply,
            parent=self,
            object_name="draftProposalApply",
        )
        self.apply_button.setProperty("compact", "true")
        self.dismiss_button = make_button(
            "",
            "ghost",
            self._emit_dismiss,
            parent=self,
            object_name="draftProposalDismiss",
        )
        self.dismiss_button.setProperty("compact", "true")
        actions.addWidget(self.apply_button)
        actions.addWidget(self.dismiss_button)
        actions.addStretch(1)
        layout.addLayout(actions)
        self.setVisible(False)
        language_manager.language_changed.connect(self.retranslate)
        self.retranslate()

    @property
    def request_id(self) -> str:
        return str(self._request.get("request_id") or "")

    @property
    def params(self) -> dict[str, Any]:
        params = self._request.get("params")
        return dict(params) if isinstance(params, dict) else {}

    @property
    def visible_proposal(self) -> bool:
        return bool(self._request) and not self.isHidden()

    def set_proposal(self, request: dict[str, Any]) -> None:
        self._request = dict(request or {})
        self._render_body()
        self.setVisible(bool(self._request))

    def clear(self) -> None:
        self._request = {}
        self.body_label.setText("")
        self.setVisible(False)

    def _emit_apply(self) -> None:
        if self._request:
            self.apply_requested.emit(dict(self._request))

    def _emit_dismiss(self) -> None:
        self.dismiss_requested.emit(self.request_id)

    def _render_body(self) -> None:
        params = self.params
        lines: list[str] = []
        summary = str(params.get("summary") or "").strip()
        if summary:
            lines.append(summary)
        lines.append(f"change_id: {params.get('change_id') or '-'}")
        if params.get("description"):
            lines.append(f"description: {params.get('description')}")
        if params.get("goal"):
            lines.append(f"goal: {params.get('goal')}")
        if params.get("profile"):
            lines.append(f"profile: {params.get('profile')}")
        members = params.get("member_paths")
        if isinstance(members, list) and members:
            names = [str(item) for item in members if str(item or "").strip()]
            if names:
                lines.append("members: " + ", ".join(names))
        self.body_label.setText("\n".join(lines))

    def retranslate(self, *_args: object) -> None:
        self.title_label.setText(tr("lifecycle.draft.proposal_title"))
        self.apply_button.setText(tr("lifecycle.draft.proposal_apply"))
        self.dismiss_button.setText(tr("lifecycle.draft.proposal_dismiss"))
        if self._request:
            self._render_body()


__all__ = ["RequirementDraftProposalCard"]
