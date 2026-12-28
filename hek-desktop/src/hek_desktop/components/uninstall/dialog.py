"""HEK uninstall dialog: preview → explicit confirmation → apply → result."""

from __future__ import annotations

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
from ...services.project_service import Project
from ...services.uninstall_service import UninstallService
from ...theme import M3
from ...ui.spinner import RingSpinner
from ...ui.style import apply_style, make_button, make_label, make_notice

_PAGE_LOADING, _PAGE_PREVIEW, _PAGE_RESULT = 0, 1, 2


def _messages(items: object) -> list[str]:
    result: list[str] = []
    if not isinstance(items, list):
        return result
    for item in items:
        if isinstance(item, dict):
            text = str(item.get("message") or item.get("code") or "").strip()
        else:
            text = str(item).strip()
        if text:
            result.append(text)
    return result


class UninstallDialog(QDialog):
    completed = Signal()

    def __init__(
        self,
        parent: QWidget | None,
        project: Project,
        service: UninstallService,
    ) -> None:
        super().__init__(parent)
        self._project = project
        self._service = service
        self._seq = 0
        self._busy = False
        self._applying = False
        self._applied = False
        self._loading_key = "uninstall.loading_plan"
        self._plan_result: dict[str, object] | None = None
        self._plan_error: str | None = None
        self._result_data: dict[str, object] | None = None

        self._plan_signals = AsyncTaskSignals(self)
        self._plan_signals.finished.connect(self._on_plan_finished)
        self._plan_signals.failed.connect(self._on_plan_failed)
        self._apply_signals = AsyncTaskSignals(self)
        self._apply_signals.finished.connect(self._on_apply_finished)
        self._apply_signals.failed.connect(self._on_apply_failed)

        self.setWindowTitle(tr("uninstall.title"))
        self.setModal(True)
        self.setMinimumSize(640, 560)
        self.resize(680, 600)
        apply_style(self)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(10)

        self.title_label = make_label(tr("uninstall.title"), "headline_small", parent=self)
        self.subtitle_label = make_label(
            f"{project.name} · {project.path}",
            "body_medium",
            color=M3["on_surface_variant"],
            parent=self,
            wrap=True,
        )
        root.addWidget(self.title_label)
        root.addWidget(self.subtitle_label)

        self.warning_label = make_notice(tr("uninstall.warning"), "error", self)
        root.addWidget(self.warning_label)

        self.stack = QStackedWidget(self)
        self.stack.addWidget(self._build_loading_page())
        self.stack.addWidget(self._build_preview_page())
        self.stack.addWidget(self._build_result_page())
        root.addWidget(self.stack, 1)

        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(8)
        self.close_button = make_button(
            tr("common.cancel"), "ghost", self.reject, parent=self, object_name="uninstallClose"
        )
        buttons.addWidget(self.close_button)
        buttons.addStretch(1)
        self.apply_button = make_button(
            tr("uninstall.apply"), "danger", self._start_apply, parent=self, object_name="uninstallApply"
        )
        buttons.addWidget(self.apply_button)
        root.addLayout(buttons)

        language_manager.language_changed.connect(self.retranslate)
        self._start_plan()

    # ── public state ──────────────────────────────────────────────────────
    @property
    def applied(self) -> bool:
        return self._applied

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
            tr("uninstall.loading_plan"),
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
        layout.setSpacing(6)

        self.keep_facts_check = QCheckBox(tr("uninstall.keep_facts"), page)
        self.keep_facts_check.setChecked(True)
        self.keep_facts_check.toggled.connect(self._on_keep_facts_toggled)
        layout.addWidget(self.keep_facts_check)

        self.removals_title = make_label("", "title_small", parent=page)
        layout.addWidget(self.removals_title)
        self.removals_list = QListWidget(page)
        self.removals_list.setObjectName("uninstallRemovalsList")
        self.removals_list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.removals_list.setFixedHeight(140)
        layout.addWidget(self.removals_list)

        self.preserved_title = make_label("", "title_small", parent=page)
        layout.addWidget(self.preserved_title)
        self.preserved_list = QListWidget(page)
        self.preserved_list.setObjectName("uninstallPreservedList")
        self.preserved_list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.preserved_list.setFixedHeight(120)
        layout.addWidget(self.preserved_list)

        self.warnings_title = make_label(tr("uninstall.warnings"), "title_small", parent=page)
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

        self.confirm_check = QCheckBox(tr("uninstall.confirm"), page)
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
        self.pruned_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=page, wrap=True
        )
        self.pruned_label.setVisible(False)
        self.receipt_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=page, wrap=True
        )
        layout.addWidget(self.result_title)
        layout.addWidget(self.result_summary)
        layout.addWidget(self.pruned_label)
        layout.addWidget(self.receipt_label)
        layout.addStretch(1)
        return page

    # ── plan ──────────────────────────────────────────────────────────────
    def _start_plan(self) -> None:
        if self._busy:
            return
        self._seq += 1
        seq = self._seq
        self._busy = True
        self._plan_result = None
        self._plan_error = None
        self._loading_key = "uninstall.loading_plan"
        self._show_loading()
        keep_facts = self.keep_facts_check.isChecked()
        submit(
            seq,
            lambda: self._service.plan(self._project.path, keep_project_facts=keep_facts),
            self._plan_signals,
        )

    def _show_loading(self) -> None:
        self.spinner.start()
        self.loading_label.setText(tr(self._loading_key))
        self.stack.setCurrentIndex(_PAGE_LOADING)
        self.error_label.setVisible(False)
        self.warning_label.setVisible(True)
        self._update_buttons()

    def _on_keep_facts_toggled(self, _checked: bool) -> None:
        if self._busy:
            return
        if self.stack.currentIndex() == _PAGE_PREVIEW:
            self._start_plan()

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
            "removals": [],
            "preserved": [],
            "warnings": [],
            "errors": [self._plan_error],
        }
        self._render_preview()
        self.stack.setCurrentIndex(_PAGE_PREVIEW)
        self.error_label.setVisible(False)
        self._update_buttons()

    def _render_preview(self) -> None:
        result = self._plan_result or {}
        removals = result.get("removals") if isinstance(result.get("removals"), list) else []
        preserved = result.get("preserved") if isinstance(result.get("preserved"), list) else []
        self.removals_title.setText(tr("uninstall.removals", count=len(removals)))
        self._populate_list(self.removals_list, removals, max_height=140)
        self.preserved_title.setText(tr("uninstall.preserved", count=len(preserved)))
        self._populate_list(self.preserved_list, preserved, max_height=120)

        warnings = _messages(result.get("warnings"))
        self.warnings_title.setVisible(bool(warnings))
        self.warnings_label.setVisible(bool(warnings))
        self.warnings_label.setText("\n".join(f"• {text}" for text in warnings))

        if self._plan_error is not None:
            self.blocked_label.setText(tr("uninstall.plan_failed", error=self._plan_error))
            self.blocked_label.setVisible(True)
        elif bool(result.get("blocked")) or result.get("status") != "preview":
            errors = _messages(result.get("errors")) + _messages(
                [d for d in (result.get("diagnostics") or []) if isinstance(d, dict) and d.get("level") == "blocked"]
            )
            errors = list(dict.fromkeys(errors))
            message = tr("uninstall.blocked")
            if errors:
                message = f"{message} {'; '.join(errors)}"
            self.blocked_label.setText(message)
            self.blocked_label.setVisible(True)
        else:
            self.blocked_label.setVisible(False)

    @staticmethod
    def _populate_list(widget: QListWidget, items: list[object], *, max_height: int) -> None:
        widget.clear()
        if not items:
            widget.addItem(QListWidgetItem(tr("uninstall.none")))
        for entry in items:
            if not isinstance(entry, dict):
                continue
            target = str(entry.get("target") or "")
            reason = str(entry.get("reason") or "")
            text = f"{target}  —  {reason}" if reason else target
            item = QListWidgetItem(text)
            if reason:
                item.setToolTip(reason)
            widget.addItem(item)
        rows = max(1, widget.count())
        widget.setFixedHeight(min(max_height, max(44, rows * 24 + 10)))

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
        self._loading_key = "uninstall.loading_apply"
        self._show_loading()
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
            self._render_result()
            self.stack.setCurrentIndex(_PAGE_RESULT)
            self.warning_label.setVisible(False)
            self._update_buttons()
            self.completed.emit()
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
        self.error_label.setText(tr("uninstall.apply_failed", error=message))
        self.error_label.setVisible(True)
        self._render_preview()
        self.stack.setCurrentIndex(_PAGE_PREVIEW)
        self._update_buttons()

    @staticmethod
    def _outcome_error(outcome: object) -> str:
        if isinstance(outcome, dict):
            errors = outcome.get("errors")
            if isinstance(errors, list) and errors:
                return "; ".join(str(item) for item in errors)
            for key in ("error_code", "status"):
                if outcome.get(key):
                    return str(outcome[key])
        return tr("common.unknown_error")

    def _render_result(self) -> None:
        data = self._result_data or {}
        removed = data.get("removed") if isinstance(data.get("removed"), list) else []
        preserved = data.get("preserved") if isinstance(data.get("preserved"), list) else []
        pruned = data.get("pruned_dirs") if isinstance(data.get("pruned_dirs"), list) else []
        self.result_title.setText(tr("uninstall.done_title"))
        self.result_summary.setText(
            tr("uninstall.done_summary", removed=len(removed), preserved=len(preserved))
        )
        self.pruned_label.setVisible(bool(pruned))
        self.pruned_label.setText(tr("uninstall.done_pruned", count=len(pruned)))
        receipt = str(data.get("receipt_record") or ".hek/state/uninstall.json")
        self.receipt_label.setText(tr("uninstall.done_receipt", path=receipt))

    # ── buttons / i18n / dialog ───────────────────────────────────────────
    def _update_buttons(self, *_args: object) -> None:
        page = self.stack.currentIndex()
        self.apply_button.setVisible(page == _PAGE_PREVIEW)
        self.apply_button.setEnabled(page == _PAGE_PREVIEW and self._can_apply() and not self._busy)
        self.close_button.setEnabled(not self._applying)
        self.close_button.setText(
            tr("uninstall.close") if self._applied else tr("common.cancel")
        )
        self.keep_facts_check.setEnabled(not self._busy)

    def retranslate(self, *_args: object) -> None:
        self.setWindowTitle(tr("uninstall.title"))
        self.title_label.setText(tr("uninstall.title"))
        self.warning_label.setText(tr("uninstall.warning"))
        self.loading_label.setText(tr(self._loading_key))
        self.keep_facts_check.setText(tr("uninstall.keep_facts"))
        self.confirm_check.setText(tr("uninstall.confirm"))
        self.warnings_title.setText(tr("uninstall.warnings"))
        self.apply_button.setText(tr("uninstall.apply"))
        if self._plan_result is not None and not self._applied:
            self._render_preview()
        if self._applied and self._result_data is not None:
            self._render_result()
        self._update_buttons()

    def reject(self) -> None:  # noqa: D401 - Qt API
        if self._applying:
            return
        self._seq += 1
        self._busy = False
        super().reject()

    def closeEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        if self._applying:
            event.ignore()  # type: ignore[attr-defined]
            return
        self._seq += 1
        self._busy = False
        super().closeEvent(event)  # type: ignore[arg-type]
