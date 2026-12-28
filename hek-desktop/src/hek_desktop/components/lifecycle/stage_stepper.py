"""Profile-aware horizontal stage stepper for a requirement."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ...i18n import language_manager, tr
from ...services.core_i18n import localize_diagnostic
from ...theme import M3, icon_font, make_font
from ...ui.style import make_label, repolish, set_label_color

PHASE_ORDER = ("EXPLORE", "PROPOSE", "DESIGN", "EXECUTE", "REVIEW", "SYNC", "ARCHIVE")
_STATE_ICONS = {
    "done": "check",
    "blocked": "priority_high",
    "pending": "radio_button_unchecked",
}


class StageStepper(QWidget):
    """Horizontal lifecycle stepper bounded to the active phases of a profile."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(4, 6, 4, 2)
        self._layout.setSpacing(0)
        self._phase_data: list[dict[str, Any]] = []
        self._active_phases: list[str] = list(PHASE_ORDER)
        self._next_phase: str | None = None
        self.steps: list[dict[str, str]] = []
        language_manager.language_changed.connect(self.retranslate)
        self.set_phases([])

    def set_phases(
        self,
        phases: list[Any],
        *,
        active_phases: list[str] | None = None,
        next_phase: str | None = None,
    ) -> None:
        self._phase_data = [
            dict(item)
            for item in (phases or [])
            if isinstance(item, dict) and item.get("phase")
        ]
        known = [str(item.get("phase")) for item in self._phase_data]
        self._active_phases = (
            [str(name) for name in active_phases if str(name) in PHASE_ORDER]
            if active_phases
            else (known or list(PHASE_ORDER))
        )
        self._next_phase = str(next_phase) if next_phase else None
        self._rebuild()

    def _step_state(self, name: str, ok: bool) -> str:
        if ok:
            return "done"
        if self._next_phase == name:
            return "blocked"
        if self._next_phase is None:
            return "blocked"
        return "pending"

    def _status_text(self, state: str) -> str:
        if state == "done":
            return tr("workflow.stage_passed")
        if state == "blocked":
            return tr("workflow.stage_blocked")
        return tr("workflow.stage_pending")

    def _clear(self) -> None:
        while self._layout.count():
            item = self._layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def _rebuild(self) -> None:
        self._clear()
        self.steps = []
        by_phase = {str(item.get("phase")): item for item in self._phase_data}
        previous_state: str | None = None
        for index, name in enumerate(self._active_phases):
            data = by_phase.get(name) or {}
            state = self._step_state(name, bool(data.get("ok")))
            self.steps.append({"phase": name, "state": state})
            if index > 0:
                wrap = QWidget(self)
                wrap.setFixedHeight(28)
                wrap_layout = QVBoxLayout(wrap)
                wrap_layout.setContentsMargins(0, 13, 6, 0)
                wrap_layout.setSpacing(0)
                connector = QFrame(wrap)
                connector.setObjectName("stageStepConnector")
                connector.setProperty(
                    "stepState",
                    "done" if previous_state == "done" and state == "done" else "pending",
                )
                connector.setFixedHeight(2)
                wrap_layout.addWidget(connector)
                self._layout.addWidget(wrap, 1, Qt.AlignmentFlag.AlignTop)
                self._layout.addSpacing(0)

            step = QWidget(self)
            column = QVBoxLayout(step)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(4)
            node = QLabel(_STATE_ICONS[state], step)
            node.setObjectName("stageStepNode")
            node.setProperty("stepState", state)
            node.setFont(icon_font(17))
            node.setFixedSize(28, 28)
            node.setAlignment(Qt.AlignmentFlag.AlignCenter)
            column.addWidget(node, 0, Qt.AlignmentFlag.AlignHCenter)

            label = make_label(name, "label_small", parent=step)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            set_label_color(
                label,
                M3["on_surface"]
                if state in ("done", "blocked")
                else M3["on_surface_variant"],
            )
            column.addWidget(label)
            step.setAccessibleName(self._tooltip(name, data, state))
            self._layout.addWidget(step, 0, Qt.AlignmentFlag.AlignTop)

            if index < len(self._active_phases) - 1:
                self._layout.addSpacing(2)
            previous_state = state
        self._layout.addStretch(1)

    def _tooltip(self, name: str, data: dict[str, Any], state: str) -> str:
        lines = [f"{name} · {self._status_text(state)}"]
        diagnostics = data.get("diagnostics")
        if isinstance(diagnostics, list):
            for item in diagnostics:
                lines.append(f"• {localize_diagnostic(item)}")
        return "\n".join(lines)

    def retranslate(self, *_args: object) -> None:
        self._rebuild()
