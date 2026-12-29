"""Step 5 of onboarding: completed and verified."""

from __future__ import annotations

from PySide6.QtWidgets import QListWidget, QListWidgetItem, QVBoxLayout, QWidget

from ...i18n import tr
from ...services.core_i18n import localize_check_message, localize_check_name
from ...theme import M3
from ...ui import metrics
from ...ui.style import make_label
from ..output_log import OutputLogPanel

_CHECK_STATUS_KEYS = {
    "passed": "onboarding.done.check_passed",
    "warning": "onboarding.done.check_warning",
    "failed": "onboarding.done.check_failed",
}


class CompleteStep(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._check_result: dict[str, object] = {}
        self.output_panel: OutputLogPanel | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(layout, 8)

        self.title_label = make_label(tr("onboarding.done.title"), "title_large", parent=self)
        self.summary_label = make_label(
            tr("onboarding.done.summary"),
            "body_medium",
            color=M3["on_surface_variant"],
            parent=self,
            wrap=True,
        )
        layout.addWidget(self.title_label)
        layout.addWidget(self.summary_label)

        self.checks_title = make_label(tr("onboarding.done.checks"), "title_small", parent=self)
        layout.addWidget(self.checks_title)
        self.checks_list = QListWidget(self)
        self.checks_list.setObjectName("onboardingCheckList")
        metrics.fixed_height(self.checks_list, 190)
        self.checks_list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        layout.addWidget(self.checks_list)

        self.placeholders_label = make_label(
            tr("onboarding.done.placeholders"),
            "body_small",
            color=M3["warning"],
            parent=self,
            wrap=True,
        )
        self.placeholders_label.setVisible(False)
        layout.addWidget(self.placeholders_label)

        self.output_title = make_label(
            tr("onboarding.done.agent_output"), "title_small", parent=self
        )
        self.output_title.setVisible(False)
        layout.addWidget(self.output_title)
        self.output_host = QWidget(self)
        self._output_layout = QVBoxLayout(self.output_host)
        self._output_layout.setContentsMargins(0, 0, 0, 0)
        self._output_layout.setSpacing(0)
        self.output_host.setVisible(False)
        layout.addWidget(self.output_host, 1)

    def set_result(self, apply_result: dict[str, object], check_result: dict[str, object] | None) -> None:
        self._check_result = dict(check_result or {})
        self._render()

    def set_output_panel(self, panel: OutputLogPanel | None) -> None:
        self.output_panel = panel
        if panel is None:
            self.output_title.setVisible(False)
            self.output_host.setVisible(False)
            return
        panel.set_expand_visible(False)
        metrics.min_height(panel, 240)
        self._output_layout.addWidget(panel)
        panel.show()
        self.output_title.setVisible(True)
        self.output_host.setVisible(True)

    def _render(self) -> None:
        self.title_label.setText(tr("onboarding.done.title"))
        self.summary_label.setText(tr("onboarding.done.summary"))
        self.checks_title.setText(tr("onboarding.done.checks"))
        self.placeholders_label.setText(tr("onboarding.done.placeholders"))
        self.output_title.setText(tr("onboarding.done.agent_output"))
        self.checks_list.clear()
        checks = self._check_result.get("checks") or []
        for check in checks if isinstance(checks, list) else []:
            if not isinstance(check, dict):
                continue
            raw_name = str(check.get("name") or "")
            name = localize_check_name(raw_name)
            status = str(check.get("status") or "")
            status_text = tr(_CHECK_STATUS_KEYS[status]) if status in _CHECK_STATUS_KEYS else status
            message = localize_check_message(raw_name, check.get("message") or "")
            text = f"{name} · {status_text}"
            if message:
                text += f" — {message}"
            item = QListWidgetItem(text)
            item.setToolTip(message)
            self.checks_list.addItem(item)
        rows = max(1, self.checks_list.count())
        self.checks_list.setFixedHeight(
            min(metrics.px(190), max(metrics.px(44), rows * metrics.px(26) + metrics.px(10)))
        )
        placeholders = self._check_result.get("placeholders") or []
        self.placeholders_label.setVisible(bool(placeholders))

    def retranslate(self, *_args: object) -> None:
        self._render()
