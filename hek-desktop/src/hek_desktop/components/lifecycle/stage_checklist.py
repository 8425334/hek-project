"""Detailed per-phase check list for the requirement detail workspace."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ...i18n import language_manager, tr
from ...services.core_i18n import localize_diagnostic
from ...theme import M3, icon_font
from ...ui.style import make_label, repolish, set_label_color

_ICONS = {
    "done": "check_circle",
    "blocked": "error",
    "pending": "radio_button_unchecked",
}
_TONES = {"done": "success", "blocked": "danger", "pending": "neutral"}


class StageChecklist(QWidget):
    """Vertical list of active phase rows with status and diagnostics."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(10)
        self._phase_data: list[dict[str, Any]] = []
        self._active_phases: list[str] = []
        self._next_phase: str | None = None
        self.rows: list[str] = []
        language_manager.language_changed.connect(self.retranslate)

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
            [str(name) for name in active_phases]
            if active_phases
            else known
        )
        self._next_phase = str(next_phase) if next_phase else None
        self._rebuild()

    def _clear(self) -> None:
        while self._layout.count():
            item = self._layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def _state(self, name: str, ok: bool) -> str:
        if ok:
            return "done"
        if self._next_phase in (None, name):
            return "blocked"
        return "pending"

    def _status_text(self, state: str) -> str:
        if state == "done":
            return tr("workflow.stage_passed")
        if state == "blocked":
            return tr("workflow.stage_blocked")
        return tr("workflow.stage_pending")

    def _rebuild(self) -> None:
        self._clear()
        self.rows = []
        by_phase = {str(item.get("phase")): item for item in self._phase_data}
        for name in self._active_phases:
            data = by_phase.get(name) or {}
            state = self._state(name, bool(data.get("ok")))
            if state != "blocked":
                continue
            row_widget = QWidget(self)
            row = QVBoxLayout(row_widget)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(2)

            line = QHBoxLayout()
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(8)
            icon = QLabel(_ICONS[state], row_widget)
            icon.setFont(icon_font(18))
            icon.setFixedWidth(20)
            set_label_color(
                icon,
                M3["success"]
                if state == "done"
                else (M3["error"] if state == "blocked" else M3["on_surface_variant"]),
            )
            line.addWidget(icon, 0, Qt.AlignmentFlag.AlignVCenter)
            name_label = make_label(name, "label_large", parent=row_widget)
            line.addWidget(name_label)
            line.addStretch(1)
            chip = make_label(self._status_text(state), "label_medium", parent=row_widget)
            chip.setObjectName("statusTag")
            chip.setProperty("statusTagTone", _TONES[state])
            repolish(chip)
            line.addWidget(chip)
            row.addLayout(line)

            diagnostics = data.get("diagnostics")
            if isinstance(diagnostics, list) and diagnostics:
                lines = [
                    f"• {localize_diagnostic(item)}"
                    for item in diagnostics
                    if isinstance(item, dict)
                ]
                if lines:
                    detail = make_label(
                        "\n".join(lines),
                        "body_small",
                        color=M3["error"] if state == "blocked" else M3["on_surface_variant"],
                        parent=row_widget,
                        wrap=True,
                    )
                    detail.setContentsMargins(28, 0, 0, 0)
                    row.addWidget(detail)
            self._layout.addWidget(row_widget)
            self.rows.append(name)
        self.setVisible(bool(self.rows))

    @property
    def has_blocked(self) -> bool:
        return bool(self.rows)

    def retranslate(self, *_args: object) -> None:
        self._rebuild()
