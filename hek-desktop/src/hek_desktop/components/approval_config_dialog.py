"""Dialog for editing approval.yaml through Core plan → confirm → apply."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QDialog, QHBoxLayout, QPlainTextEdit, QVBoxLayout, QWidget

from ..i18n import language_manager, tr
from ..theme import M3
from ..ui.style import (
    apply_style,
    make_button,
    make_icon_button,
    make_label,
    make_progress,
    set_label_color,
)


class ApprovalConfigDialog(QDialog):
    plan_requested = Signal(str)
    apply_requested = Signal()
    refresh_requested = Signal()
    cancel_requested = Signal()

    def __init__(self, parent: QWidget | None, *, project_name: str = "") -> None:
        super().__init__(parent)
        self.setObjectName("approvalConfigDialog")
        self.setModal(True)
        self.setMinimumSize(700, 620)
        apply_style(self)
        self._project_name = project_name
        self._loaded: dict[str, Any] = {}
        self._preview: dict[str, Any] | None = None
        self._busy = False
        self._busy_key = "approval_config.loading"
        self._status_text = ""
        self._status_error = False
        self._loading_text = False

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 18)
        root.setSpacing(8)
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        titles = QVBoxLayout()
        titles.setContentsMargins(0, 0, 0, 0)
        titles.setSpacing(2)
        self.heading_label = make_label("", "headline_small", parent=self)
        titles.addWidget(self.heading_label)
        self.subtitle_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        titles.addWidget(self.subtitle_label)
        header.addLayout(titles, 1)
        self.refresh_button = make_icon_button(
            "refresh",
            "",
            self.refresh_requested.emit,
            parent=self,
            object_name="approvalConfigRefresh",
        )
        header.addWidget(self.refresh_button)
        root.addLayout(header)

        self.current_label = make_label("", "body_small", parent=self, wrap=True)
        root.addWidget(self.current_label)

        editor_row = QHBoxLayout()
        editor_row.setContentsMargins(0, 0, 0, 0)
        editor_row.setSpacing(8)
        self.editor_label = make_label("", "body_small", color=M3["on_surface_variant"], parent=self)
        editor_row.addWidget(self.editor_label)
        editor_row.addStretch(1)
        root.addLayout(editor_row)
        self.editor = QPlainTextEdit(self)
        self.editor.setObjectName("approvalConfigEditor")
        self.editor.setMinimumHeight(280)
        self.editor.textChanged.connect(self._on_edited)
        root.addWidget(self.editor, 1)

        self.preview_label = make_label("", "body_small", parent=self, wrap=True)
        self.preview_label.setVisible(False)
        root.addWidget(self.preview_label)

        progress_row = QHBoxLayout()
        progress_row.setContentsMargins(0, 0, 0, 0)
        progress_row.setSpacing(8)
        self.progress_bar = make_progress(self)
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setVisible(False)
        progress_row.addWidget(self.progress_bar, 1)
        self.progress_label = make_label("", "body_small", parent=self)
        progress_row.addWidget(self.progress_label)
        self.cancel_button = make_button(
            "", "ghost", self.cancel_requested.emit, parent=self, object_name="approvalConfigCancel"
        )
        self.cancel_button.setVisible(False)
        progress_row.addWidget(self.cancel_button)
        root.addLayout(progress_row)

        self.status_label = make_label("", "body_small", parent=self, wrap=True)
        self.status_label.setVisible(False)
        root.addWidget(self.status_label)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        actions.addStretch(1)
        self.close_button = make_button(
            "", "ghost", self.accept, parent=self, object_name="approvalConfigClose"
        )
        actions.addWidget(self.close_button)
        self.plan_button = make_button(
            "", "tonal", self._try_plan, parent=self, object_name="approvalConfigPlan"
        )
        actions.addWidget(self.plan_button)
        self.apply_button = make_button(
            "", "primary", self._try_apply, parent=self, object_name="approvalConfigApply"
        )
        actions.addWidget(self.apply_button)
        root.addLayout(actions)

        self.retranslate()
        self._update_buttons()
        language_manager.language_changed.connect(self.retranslate)

    # ── public state ──────────────────────────────────────────────────────
    @property
    def busy(self) -> bool:
        return self._busy

    @property
    def preview_ready(self) -> bool:
        return bool(self._preview and not self._preview.get("unchanged"))

    def current_text(self) -> str:
        return self.editor.toPlainText()

    def set_busy(self, busy: bool, message_key: str = "approval_config.loading") -> None:
        self._busy = bool(busy)
        self._busy_key = message_key
        self.progress_bar.setVisible(self._busy)
        self.cancel_button.setVisible(self._busy)
        self.cancel_button.setEnabled(self._busy)
        self.progress_label.setText(tr(message_key) if self._busy else "")
        for widget in (
            self.editor,
            self.refresh_button,
            self.close_button,
            self.plan_button,
            self.apply_button,
        ):
            widget.setEnabled(not self._busy)
        if self._busy:
            self.set_status("")
        self._update_buttons()

    def set_loaded(
        self,
        payload: dict[str, Any],
        *,
        status_text: str | None = None,
        error: bool = False,
    ) -> None:
        self._busy = False
        self._loaded = dict(payload)
        self._preview = None
        self.progress_bar.setVisible(False)
        self.cancel_button.setVisible(False)
        self.progress_label.setText("")
        self.preview_label.setVisible(False)
        self.preview_label.setText("")
        text = str(payload.get("raw") or "")
        self._loading_text = True
        self.editor.setPlainText(text)
        self._loading_text = False
        self._apply_enabled_state()
        if status_text:
            self.set_status(status_text, error=error)
        else:
            self.set_status("")
        self._update_current_label()
        self._update_buttons()

    def set_preview(self, payload: dict[str, Any]) -> None:
        self._busy = False
        self._preview = dict(payload)
        self.progress_bar.setVisible(False)
        self.cancel_button.setVisible(False)
        self.progress_label.setText("")
        self.editor.setEnabled(True)
        self.close_button.setEnabled(True)
        self.refresh_button.setEnabled(True)
        self.plan_button.setEnabled(True)
        self._update_preview_text()
        self.preview_label.setVisible(True)
        self.set_status("")
        self._update_buttons()

    def set_error(self, message: str) -> None:
        self._busy = False
        self.progress_bar.setVisible(False)
        self.cancel_button.setVisible(False)
        self.progress_label.setText("")
        self.editor.setEnabled(True)
        self.close_button.setEnabled(True)
        self.refresh_button.setEnabled(True)
        self.plan_button.setEnabled(True)
        self.set_status(message, error=True)
        self._update_buttons()

    def set_cancelled(self) -> None:
        self.set_error("")
        self.set_status(tr("approval_config.cancelled"), error=False)

    def set_status(self, message: str, *, error: bool = False) -> None:
        self._status_text = message
        self._status_error = bool(error)
        self.status_label.setText(message)
        self.status_label.setVisible(bool(message))
        set_label_color(
            self.status_label,
            M3["error"] if error else M3["on_surface_variant"],
        )

    def _on_edited(self) -> None:
        if self._loading_text:
            return
        if self._preview is not None:
            self._preview = None
            self.preview_label.setVisible(False)
            self.preview_label.setText("")
        self._update_buttons()

    def _update_buttons(self) -> None:
        self.plan_button.setEnabled(not self._busy and bool(self.current_text().strip()))
        self.apply_button.setEnabled(not self._busy and self.preview_ready)
        self.apply_button.setText(
            tr("approval_config.applying")
            if self._busy and self._busy_key == "approval_config.applying"
            else tr("approval_config.apply")
        )
        self.plan_button.setText(
            tr("approval_config.planning")
            if self._busy and self._busy_key == "approval_config.planning"
            else tr("approval_config.plan")
        )

    def _apply_enabled_state(self) -> None:
        self.editor.setEnabled(not self._busy)
        self.refresh_button.setEnabled(not self._busy)
        self.close_button.setEnabled(not self._busy)
        self.plan_button.setEnabled(not self._busy and bool(self.current_text().strip()))
        self.apply_button.setEnabled(not self._busy and self.preview_ready)

    def _try_plan(self) -> None:
        if self._busy or not self.current_text().strip():
            return
        self.plan_requested.emit(self.current_text())

    def _try_apply(self) -> None:
        if self._busy or not self.preview_ready:
            return
        self.apply_requested.emit()

    def _update_current_label(self) -> None:
        payload = self._loaded
        if not payload:
            self.current_label.setText("")
            return
        status = str(payload.get("status") or "")
        if status == "invalid" or not payload.get("valid", False):
            errors = payload.get("errors") if isinstance(payload.get("errors"), list) else []
            self.current_label.setText(
                tr("approval_config.invalid", errors="; ".join(str(item) for item in errors) or "-")
            )
        elif payload.get("missing"):
            self.current_label.setText(tr("approval_config.missing"))
        else:
            self.current_label.setText(
                tr("approval_config.valid", digest=str(payload.get("digest") or "-"))
            )

    def _update_preview_text(self) -> None:
        payload = self._preview or {}
        if payload.get("unchanged"):
            self.preview_label.setText(tr("approval_config.preview_unchanged"))
            return
        actions = payload.get("actions") if isinstance(payload.get("actions"), list) else []
        action = actions[0] if actions and isinstance(actions[0], dict) else {}
        text = tr(
            "approval_config.preview",
            plan_id=str(payload.get("plan_id") or "-"),
            kind=str(action.get("kind") or "-"),
            target=str(action.get("target") or "-"),
            digest=str(payload.get("digest") or "-"),
        )
        warnings = payload.get("warnings") if isinstance(payload.get("warnings"), list) else []
        warning_texts = [
            str(item.get("message") or "") if isinstance(item, dict) else str(item)
            for item in warnings
        ]
        warning_texts = [item for item in warning_texts if item]
        if warning_texts:
            text = f"{text}\n{tr('approval_config.warnings', warnings='; '.join(warning_texts))}"
        self.preview_label.setText(text)

    def retranslate(self, *_args: object) -> None:
        self.setWindowTitle(tr("approval_config.title"))
        self.heading_label.setText(tr("approval_config.title"))
        subtitle = tr("approval_config.subtitle")
        self.subtitle_label.setText(
            f"{self._project_name} · {subtitle}" if self._project_name else subtitle
        )
        self.refresh_button.setToolTip(tr("maintenance.refresh"))
        self.refresh_button.setAccessibleName(tr("maintenance.refresh"))
        self.editor_label.setText(tr("approval_config.editor_label"))
        self.cancel_button.setText(tr("common.cancel"))
        self.close_button.setText(tr("common.close"))
        self._update_buttons()
        if self._busy:
            self.progress_label.setText(tr(self._busy_key))
        if self._loaded:
            self._update_current_label()
        if self._preview is not None:
            self._update_preview_text()


__all__ = ["ApprovalConfigDialog"]
