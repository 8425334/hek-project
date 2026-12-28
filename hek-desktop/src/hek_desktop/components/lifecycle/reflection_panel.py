"""Reflection status card for Standard / Strict requirements."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ...i18n import language_manager, tr
from ...services.core_i18n import localize_diagnostic
from ...theme import M3, icon_font
from ...ui.style import make_label, repolish, set_label_color

_STAGE_FILES = {
    "design": "requirement-reflection.json",
    "review": "review-reflection.json",
}
_STATUS_TONES = {
    "ok": "success",
    "missing": "warning",
    "invalid": "danger",
    "stale": "danger",
    "pending": "neutral",
}
_STATUS_ICONS = {
    "ok": "check_circle",
    "missing": "radio_button_unchecked",
    "invalid": "error",
    "stale": "schedule",
    "pending": "radio_button_unchecked",
}


def _status_key(status: str) -> str:
    return f"workflow.reflection.{status}"


class _ReflectionRow(QWidget):
    def __init__(self, stage: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.stage = stage
        self._status = "pending"
        self._path = ""
        self._diagnostics: list[str] = []
        self.setObjectName("reflectionRow")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(8)
        self.icon = QLabel("radio_button_unchecked", self)
        self.icon.setFont(icon_font(18))
        self.icon.setFixedWidth(20)
        top.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignVCenter)
        self.title_label = make_label("", "label_large", parent=self)
        top.addWidget(self.title_label)
        top.addStretch(1)
        self.status_chip = make_label("", "label_medium", parent=self)
        self.status_chip.setObjectName("statusTag")
        top.addWidget(self.status_chip, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(top)

        self.path_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self
        )
        self.path_label.setContentsMargins(28, 0, 0, 0)
        layout.addWidget(self.path_label)
        self.detail_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        self.detail_label.setContentsMargins(28, 0, 0, 0)
        layout.addWidget(self.detail_label)

    def set_state(
        self,
        *,
        requirement_id: str,
        state: dict[str, Any] | None,
    ) -> None:
        data = state if isinstance(state, dict) else {}
        status = str(data.get("status") or ("ok" if data.get("ok") else "pending"))
        if status not in _STATUS_TONES:
            status = "pending"
        self._status = status
        self._path = str(
            data.get("path")
            or f"openspec/changes/{requirement_id or '<change>'}/{_STAGE_FILES[self.stage]}"
        )
        diagnostics: list[str] = []
        raw = data.get("diagnostics")
        if isinstance(raw, list):
            diagnostics = [localize_diagnostic(item) for item in raw if isinstance(item, dict)]
        self._diagnostics = diagnostics
        self._apply()

    def _apply(self) -> None:
        self.title_label.setText(tr(f"workflow.reflection.{self.stage}"))
        self.status_chip.setText(tr(_status_key(self._status)))
        self.status_chip.setProperty("statusTagTone", _STATUS_TONES[self._status])
        repolish(self.status_chip)
        self.icon.setText(_STATUS_ICONS[self._status])
        set_label_color(
            self.icon,
            M3["success"]
            if self._status == "ok"
            else (
                M3["error"]
                if self._status in ("invalid", "stale")
                else M3["on_surface_variant"]
            ),
        )
        self.path_label.setText(self._path)
        detail_lines = list(self._diagnostics)
        if not detail_lines and self._status == "missing":
            detail_lines = [tr("workflow.reflection.missing_hint")]
        self.detail_label.setText("\n".join(detail_lines))
        self.detail_label.setVisible(bool(detail_lines))

    def retranslate(self) -> None:
        self._apply()


class ReflectionPanel(QFrame):
    """Card displaying design/review reflection status and artifact paths."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self._requirement_id = ""
        self._reflections: dict[str, Any] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(4)
        self.title_label = make_label("", "title_medium", parent=self)
        layout.addWidget(self.title_label)
        self.hint_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        layout.addWidget(self.hint_label)
        layout.addSpacing(4)
        self.design_row = _ReflectionRow("design", self)
        self.review_row = _ReflectionRow("review", self)
        layout.addWidget(self.design_row)
        layout.addSpacing(4)
        layout.addWidget(self.review_row)
        language_manager.language_changed.connect(self.retranslate)
        self.retranslate()

    def set_reflections(
        self,
        requirement_id: str,
        reflections: dict[str, Any] | None,
        *,
        profile: str,
        phases: list[Any] | None = None,
        next_phase: str | None = None,
    ) -> None:
        self._requirement_id = str(requirement_id or "")
        self._reflections = dict(reflections or {})
        if not self._reflections and profile in ("standard", "strict"):
            self._reflections = self._derive(phases or [], next_phase)
        self._render()

    @staticmethod
    def _derive(phases: list[Any], next_phase: str | None) -> dict[str, Any]:
        by_phase = {
            str(item.get("phase")): item
            for item in phases
            if isinstance(item, dict) and item.get("phase")
        }
        result: dict[str, Any] = {}
        for stage, phase in (("design", "DESIGN"), ("review", "REVIEW")):
            data = by_phase.get(phase) or {}
            diagnostics = [
                item
                for item in (data.get("diagnostics") or [])
                if isinstance(item, dict)
                and str(item.get("code") or "").startswith("reflection.")
            ]
            if data.get("ok"):
                result[stage] = {"ok": True, "status": "ok", "diagnostics": []}
            elif diagnostics:
                code = str(diagnostics[0].get("code") or "")
                status = code.split(".", 1)[1] if "." in code else "invalid"
                result[stage] = {
                    "ok": False,
                    "status": status if status in ("missing", "invalid", "stale") else "missing",
                    "diagnostics": diagnostics,
                }
            elif next_phase == phase:
                result[stage] = {"ok": False, "status": "missing", "diagnostics": diagnostics}
            else:
                result[stage] = {"ok": False, "status": "pending", "diagnostics": diagnostics}
        return result

    def _render(self) -> None:
        self.design_row.set_state(
            requirement_id=self._requirement_id,
            state=self._reflections.get("design"),
        )
        self.review_row.set_state(
            requirement_id=self._requirement_id,
            state=self._reflections.get("review"),
        )

    def retranslate(self, *_args: object) -> None:
        self.title_label.setText(tr("workflow.reflection.title"))
        self.hint_label.setText(tr("workflow.reflection.hint"))
        self.design_row.retranslate()
        self.review_row.retranslate()
