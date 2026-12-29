"""Step 3 of onboarding: review the generated plan, warnings and errors."""

from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QListWidget, QListWidgetItem, QVBoxLayout, QWidget

from ...i18n import tr
from ...services.core_i18n import (
    localize_action_kind,
    localize_action_reason,
    localize_core_text,
    localize_diagnostic,
    localize_warning,
)
from ...theme import M3
from ...ui import metrics
from ...ui.spinner import RingSpinner
from ...ui.style import make_label, make_notice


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


class ReviewStep(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._plan_result: dict[str, object] | None = None
        self._error_message: str | None = None
        self._loading_key = "onboarding.planning"
        self.can_apply = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(layout, 8)

        self._loading_host = QWidget(self)
        loading_row = QHBoxLayout(self._loading_host)
        metrics.margins(loading_row, 0, 12, 0, 0)
        metrics.spacing(loading_row, 8)
        self.spinner = RingSpinner(18, 2.5, self._loading_host)
        self.loading_label = make_label(
            tr("onboarding.planning"),
            "body_medium",
            color=M3["on_surface_variant"],
            parent=self._loading_host,
        )
        loading_row.addWidget(self.spinner)
        loading_row.addWidget(self.loading_label)
        loading_row.addStretch(1)
        layout.addWidget(self._loading_host)

        self._content = QWidget(self)
        content_layout = QVBoxLayout(self._content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(content_layout, 6)

        self.actions_title = make_label("", "title_small", parent=self._content)
        content_layout.addWidget(self.actions_title)
        self.actions_list = QListWidget(self._content)
        self.actions_list.setObjectName("onboardingActionList")
        metrics.fixed_height(self.actions_list, 170)
        self.actions_list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        content_layout.addWidget(self.actions_list)

        self.warnings_title = make_label(
            tr("onboarding.review.warnings"), "title_small", parent=self._content
        )
        self.warnings_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self._content, wrap=True
        )
        content_layout.addWidget(self.warnings_title)
        content_layout.addWidget(self.warnings_label)

        self.errors_title = make_label(
            tr("onboarding.review.errors"), "title_small", parent=self._content
        )
        self.errors_label = make_label(
            "", "body_small", color=M3["error"], parent=self._content, wrap=True
        )
        content_layout.addWidget(self.errors_title)
        content_layout.addWidget(self.errors_label)
        layout.addWidget(self._content)

        self.blocked_label = make_notice("", "error", self)
        self.blocked_label.setVisible(False)
        layout.addWidget(self.blocked_label)
        layout.addStretch(1)

    # ── states ────────────────────────────────────────────────────────────
    def set_loading(self, loading_key: str = "onboarding.planning") -> None:
        self._loading_key = loading_key
        self._error_message = None
        self.can_apply = False
        self._loading_host.setVisible(True)
        self.loading_label.setText(tr(loading_key))
        self.spinner.start()
        self._content.setVisible(False)
        self.blocked_label.setVisible(False)

    def set_plan(self, result: dict[str, object]) -> None:
        self._plan_result = dict(result)
        self._error_message = None
        self.spinner.stop()
        self._loading_host.setVisible(False)
        self._content.setVisible(True)
        self._render_plan()

    def set_plan_error(self, message: str) -> None:
        self._plan_result = None
        self._error_message = message
        self.spinner.stop()
        self._loading_host.setVisible(False)
        self._content.setVisible(False)
        self.can_apply = False
        self.blocked_label.setText(tr("onboarding.error", error=message))
        self.blocked_label.setVisible(True)

    def set_apply_error(self, message: str) -> None:
        self._error_message = message
        self.spinner.stop()
        self._loading_host.setVisible(False)
        self._content.setVisible(True)
        self.blocked_label.setText(tr("onboarding.apply_failed", error=message))
        self.blocked_label.setVisible(True)

    # ── rendering ─────────────────────────────────────────────────────────
    def _render_plan(self) -> None:
        result = self._plan_result or {}
        plan = result.get("plan") if isinstance(result.get("plan"), dict) else {}
        actions = plan.get("actions") if isinstance(plan, dict) else []
        actions = actions if isinstance(actions, list) else []
        self.actions_title.setText(tr("onboarding.review.actions", count=len(actions)))
        self.actions_list.clear()
        if not actions:
            self.actions_list.addItem(QListWidgetItem(tr("onboarding.review.empty")))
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
        self.actions_list.setFixedHeight(
            min(metrics.px(170), max(metrics.px(44), rows * metrics.px(26) + metrics.px(10)))
        )

        warnings = _localized(result.get("warnings"), localize_warning) or _localized(
            plan.get("warnings") if isinstance(plan, dict) else None, localize_warning
        )
        self.warnings_title.setVisible(bool(warnings))
        self.warnings_label.setVisible(bool(warnings))
        self.warnings_label.setText("\n".join(f"• {text}" for text in warnings))

        errors = _localized(result.get("errors"), localize_core_text) or _localized(
            plan.get("errors") if isinstance(plan, dict) else None, localize_core_text
        )
        errors += _localized(
            [d for d in (result.get("diagnostics") or []) if isinstance(d, dict) and d.get("level") == "blocked"],
            localize_diagnostic,
        )
        # De-duplicate preserving order.
        errors = list(dict.fromkeys(errors))
        self.errors_title.setVisible(bool(errors))
        self.errors_label.setVisible(bool(errors))
        self.errors_label.setText("\n".join(f"• {text}" for text in errors))

        blocked = bool(result.get("blocked")) or result.get("status") == "blocked"
        self.can_apply = result.get("status") == "preview" and not blocked
        if blocked:
            self.blocked_label.setText(tr("onboarding.review.blocked"))
            self.blocked_label.setVisible(True)
        elif self._error_message is None:
            self.blocked_label.setVisible(False)

    def retranslate(self, *_args: object) -> None:
        self.loading_label.setText(tr(self._loading_key))
        self.warnings_title.setText(tr("onboarding.review.warnings"))
        self.errors_title.setText(tr("onboarding.review.errors"))
        self.blocked_label.setText(
            tr("onboarding.review.blocked") if self._plan_result is not None else self.blocked_label.text()
        )
        if self._plan_result is not None:
            self._error_message = None
            self._render_plan()
        elif self._error_message is not None and self.blocked_label.isVisible():
            # re-apply the current error text with translated prefix
            pass
