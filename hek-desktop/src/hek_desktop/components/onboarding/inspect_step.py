"""Step 1 of onboarding: read-only project inspection."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from ...i18n import tr
from ...services.core_i18n import (
    localize_diagnostic,
    localize_domain,
    localize_recommended,
)
from ...theme import M3
from ...ui import metrics
from ...ui.spinner import RingSpinner
from ...ui.style import make_label, make_notice, set_chip_tone

_STATE_TONES: dict[str, str] = {
    "fresh": "info",
    "partial": "warning",
    "upgrade": "warning",
    "legacy": "warning",
    "relayout": "warning",
    "current": "success",
    "blocked": "danger",
    "downgrade": "danger",
    "invalid": "danger",
}
_PROCEEDABLE_STATES = ("fresh", "partial")


class InspectStep(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._data: dict[str, object] | None = None
        self._error: str | None = None
        self.can_proceed = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(layout, 10)

        # Loading row
        self._loading_host = QWidget(self)
        loading_row = QHBoxLayout(self._loading_host)
        metrics.margins(loading_row, 0, 12, 0, 0)
        metrics.spacing(loading_row, 8)
        self.spinner = RingSpinner(18, 2.5, self._loading_host)
        self.loading_label = make_label(
            tr("onboarding.detecting"),
            "body_medium",
            color=M3["on_surface_variant"],
            parent=self._loading_host,
        )
        loading_row.addWidget(self.spinner)
        loading_row.addWidget(self.loading_label)
        loading_row.addStretch(1)
        layout.addWidget(self._loading_host)

        # Content
        self._content = QWidget(self)
        content_layout = QVBoxLayout(self._content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(content_layout, 10)
        self._target_caption = make_label("", "body_small", color=M3["on_surface_variant"], parent=self._content)
        self.target_label = make_label("", "body_medium", parent=self._content, wrap=True)
        content_layout.addWidget(self._target_caption)
        content_layout.addWidget(self.target_label)

        self._state_caption = make_label("", "body_small", color=M3["on_surface_variant"], parent=self._content)
        self.state_label = make_label("", "label_medium", parent=self._content)
        content_layout.addWidget(self._state_caption)
        content_layout.addWidget(self.state_label, 0, Qt.AlignmentFlag.AlignLeft)

        self._stacks_caption = make_label("", "body_small", color=M3["on_surface_variant"], parent=self._content)
        self.stacks_label = make_label("", "body_small", color=M3["on_surface_variant"], parent=self._content, wrap=True)
        content_layout.addWidget(self._stacks_caption)
        content_layout.addWidget(self.stacks_label)

        self._prereq_caption = make_label("", "body_small", color=M3["on_surface_variant"], parent=self._content)
        self.prereq_label = make_label("", "body_small", color=M3["on_surface_variant"], parent=self._content, wrap=True)
        content_layout.addWidget(self._prereq_caption)
        content_layout.addWidget(self.prereq_label)

        self._recommended_caption = make_label("", "body_small", color=M3["on_surface_variant"], parent=self._content)
        self.recommended_label = make_label("", "body_small", color=M3["on_surface_variant"], parent=self._content, wrap=True)
        content_layout.addWidget(self._recommended_caption)
        content_layout.addWidget(self.recommended_label)
        layout.addWidget(self._content)

        self.blocked_label = make_notice("", "error", self)
        self.blocked_label.setVisible(False)
        layout.addWidget(self.blocked_label)
        layout.addStretch(1)

        self.retranslate()

    # ── states ────────────────────────────────────────────────────────────
    def set_loading(self) -> None:
        self._data = None
        self._error = None
        self.can_proceed = False
        self.blocked_label.setVisible(False)
        self._content.setVisible(False)
        self._loading_host.setVisible(True)
        self.spinner.start()

    def set_data(self, data: dict[str, object]) -> None:
        self._data = dict(data)
        self._error = None
        self.spinner.stop()
        self._loading_host.setVisible(False)
        self._content.setVisible(True)
        self._render()

    def set_error(self, message: str) -> None:
        self._error = message
        self.spinner.stop()
        self._loading_host.setVisible(False)
        self._content.setVisible(False)
        self.can_proceed = False
        self.blocked_label.setText(tr("onboarding.error", error=message))
        self.blocked_label.setVisible(True)

    # ── rendering ─────────────────────────────────────────────────────────
    def _state_text(self, state: str) -> str:
        key = f"onboarding.state.{state}"
        translated = tr(key)
        return state if translated == key else translated

    def _render(self) -> None:
        data = self._data or {}
        state = str(data.get("state") or data.get("status") or "")
        diagnostics = [item for item in (data.get("diagnostics") or []) if isinstance(item, dict)]
        blocked_diagnostics = [item for item in diagnostics if item.get("level") == "blocked"]

        self.target_label.setText(str(data.get("project_root") or "-"))
        state_text = self._state_text(state) if state else "-"
        self.state_label.setText(state_text)
        set_chip_tone(self.state_label, _STATE_TONES.get(state, "neutral"))

        stacks = (data.get("stacks") or {}).get("detected") or []  # type: ignore[union-attr]
        stack_names: list[str] = []
        for item in stacks if isinstance(stacks, list) else []:
            if isinstance(item, dict):
                domain = localize_domain(item.get("domain", ""))
                stack_names.append(f"{domain} · {item.get('stack', '')}")
        self.stacks_label.setText(", ".join(stack_names) if stack_names else tr("onboarding.stacks_none"))

        prerequisites = data.get("prerequisites") or {}
        parts: list[str] = []
        if isinstance(prerequisites, dict):
            for name in ("git", "node", "openspec"):
                item = prerequisites.get(name)
                if not isinstance(item, dict):
                    continue
                available = bool(item.get("available", item.get("ok", False)))
                status = tr("onboarding.prereq_ok") if available else tr("onboarding.prereq_missing")
                version = item.get("version")
                label = f"{name} {version}" if version else name
                parts.append(f"{label}: {status}")
        self.prereq_label.setText("  ·  ".join(parts) if parts else "-")

        recommended = data.get("recommended_actions") or []
        self.recommended_label.setText(
            ", ".join(localize_recommended(item) for item in recommended) if recommended else "-"
        )

        self.can_proceed = state in _PROCEEDABLE_STATES and not blocked_diagnostics
        if not self.can_proceed:
            reasons = [localize_diagnostic(item) for item in blocked_diagnostics]
            if not reasons:
                reasons = [msg for msg in [state_text] if msg and msg != "-"]
            reason = "; ".join(reason for reason in reasons if reason) or "-"
            self.blocked_label.setText(tr("onboarding.inspect_blocked", reason=reason))
            self.blocked_label.setVisible(True)
        else:
            self.blocked_label.setVisible(False)

    def retranslate(self, *_args: object) -> None:
        self._target_caption.setText(tr("onboarding.target"))
        self._state_caption.setText(tr("onboarding.state"))
        self._stacks_caption.setText(tr("onboarding.stacks"))
        self._prereq_caption.setText(tr("onboarding.prerequisites"))
        self._recommended_caption.setText(tr("onboarding.recommended"))
        self.loading_label.setText(tr("onboarding.detecting"))
        if self._error is not None:
            self.blocked_label.setText(tr("onboarding.error", error=self._error))
        elif self._data is not None:
            self._render()
