"""Dialog for the one-time forced 1.x -> 2.x migration (preflight → confirm → apply)."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QVBoxLayout,
    QWidget,
)

from ..i18n import language_manager, tr
from ..services.core_i18n import localize_diagnostic
from ..theme import M3
from ..ui.style import (
    apply_style,
    make_button,
    make_icon_button,
    make_label,
    make_progress,
    set_label_color,
)


def _clear_layout(layout: QVBoxLayout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.deleteLater()


class MigrationDialog(QDialog):
    plan_requested = Signal(list)
    preflight_requested = Signal()
    apply_requested = Signal()
    rollback_requested = Signal()
    cancel_requested = Signal()

    def __init__(self, parent: QWidget | None, *, project_name: str = "") -> None:
        super().__init__(parent)
        self.setObjectName("migrationDialog")
        self.setModal(True)
        self.setMinimumSize(720, 600)
        apply_style(self)
        self._project_name = project_name
        self._preflight: dict[str, Any] = {}
        self._preview: dict[str, Any] | None = None
        self._applied: dict[str, Any] | None = None
        self._manual_checks: list[tuple[str, QCheckBox]] = []
        self._busy = False
        self._busy_key = "migration_ui.loading"
        self._plan_id = ""
        self._backup_id = ""
        self.backup_id = ""
        self._status_text = ""
        self._status_error = False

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
            self.preflight_requested.emit,
            parent=self,
            object_name="migrationRefresh",
        )
        header.addWidget(self.refresh_button)
        root.addLayout(header)

        self.preflight_label = make_label("", "body_medium", parent=self, wrap=True)
        root.addWidget(self.preflight_label)
        self.diagnostics_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        root.addWidget(self.diagnostics_label)

        self.manual_title = make_label("", "title_medium", parent=self)
        root.addWidget(self.manual_title)
        self.manual_hint = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        root.addWidget(self.manual_hint)
        self._manual_host = QWidget(self)
        self._manual_layout = QVBoxLayout(self._manual_host)
        self._manual_layout.setContentsMargins(0, 0, 0, 0)
        self._manual_layout.setSpacing(4)
        root.addWidget(self._manual_host)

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
            "", "ghost", self.cancel_requested.emit, parent=self, object_name="migrationCancel"
        )
        self.cancel_button.setVisible(False)
        progress_row.addWidget(self.cancel_button)
        root.addLayout(progress_row)

        self.status_label = make_label("", "body_small", parent=self, wrap=True)
        self.status_label.setVisible(False)
        root.addWidget(self.status_label)
        root.addStretch(1)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        actions.addStretch(1)
        self.close_button = make_button(
            "", "ghost", self.accept, parent=self, object_name="migrationClose"
        )
        actions.addWidget(self.close_button)
        self.rollback_button = make_button(
            "", "danger", self.rollback_requested.emit, parent=self, object_name="migrationRollback"
        )
        self.rollback_button.setVisible(False)
        actions.addWidget(self.rollback_button)
        self.plan_button = make_button(
            "", "tonal", self._try_plan, parent=self, object_name="migrationPlan"
        )
        actions.addWidget(self.plan_button)
        self.apply_button = make_button(
            "", "primary", self.apply_requested.emit, parent=self, object_name="migrationApply"
        )
        self.apply_button.setVisible(False)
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
    def manual_items(self) -> list[dict[str, Any]]:
        items = self._preflight.get("manual_items") if isinstance(self._preflight.get("manual_items"), list) else []
        return [item for item in items if isinstance(item, dict)]

    @property
    def manual_checks(self) -> list[QCheckBox]:
        return [check for _id, check in self._manual_checks]

    @property
    def preview_ready(self) -> bool:
        return bool(self._preview and self._plan_id)

    @property
    def applied(self) -> bool:
        return bool(self._applied)

    def set_busy(self, busy: bool, message_key: str = "migration_ui.loading") -> None:
        self._busy = bool(busy)
        self._busy_key = message_key
        self.progress_bar.setVisible(self._busy)
        self.cancel_button.setVisible(self._busy)
        self.cancel_button.setEnabled(self._busy)
        self.progress_label.setText(tr(message_key) if self._busy else "")
        for check in self.manual_checks:
            check.setEnabled(not self._busy)
        self.refresh_button.setEnabled(not self._busy)
        self._update_buttons()

    def set_preflight(self, payload: dict[str, Any]) -> None:
        self._busy = False
        self._preflight = dict(payload)
        self._preview = None
        self._plan_id = ""
        self.progress_bar.setVisible(False)
        self.cancel_button.setVisible(False)
        self.progress_label.setText("")
        self.preview_label.setVisible(False)
        self.apply_button.setVisible(False)
        self.rollback_button.setVisible(False)
        ok = bool(payload.get("ok"))
        self.preflight_label.setText(
            tr("migration_ui.preflight_ok") if ok else tr("migration_ui.preflight_blocked")
        )
        diagnostics = payload.get("diagnostics") if isinstance(payload.get("diagnostics"), list) else []
        self.diagnostics_label.setText(
            "\n".join(
                f"• {localize_diagnostic(item)}"
                for item in diagnostics
                if isinstance(item, dict)
            )
        )
        _clear_layout(self._manual_layout)
        self.manual_checks.clear()
        self.manual_title.setVisible(False)
        self.manual_hint.setVisible(False)
        self.set_status("")
        self._update_buttons()

    def set_plan_required(self, payload: dict[str, Any]) -> None:
        self._busy = False
        self._preflight = dict(payload)
        self._preview = None
        self._plan_id = ""
        self.progress_bar.setVisible(False)
        self.cancel_button.setVisible(False)
        self.progress_label.setText("")
        items = payload.get("manual_items") if isinstance(payload.get("manual_items"), list) else []
        _clear_layout(self._manual_layout)
        self._manual_checks = []
        for item in items:
            if not isinstance(item, dict):
                continue
            item_id = str(item.get("id") or "")
            if not item_id:
                continue
            check = QCheckBox(
                f"{item_id}: {item.get('message') or item.get('kind') or ''}", self._manual_host
            )
            check.setObjectName("migrationManualCheck")
            check.stateChanged.connect(self._update_buttons)
            self._manual_layout.addWidget(check)
            self._manual_checks.append((item_id, check))
        has_items = bool(self._manual_checks)
        self.manual_title.setVisible(has_items)
        self.manual_hint.setVisible(has_items)
        self.preview_label.setVisible(False)
        self.apply_button.setVisible(False)
        self.set_status(tr("migration_ui.confirmations_required"), error=False)
        self._update_buttons()

    def set_preview(self, payload: dict[str, Any]) -> None:
        self._busy = False
        self._preview = dict(payload)
        self._plan_id = str(payload.get("plan_id") or "")
        self.progress_bar.setVisible(False)
        self.cancel_button.setVisible(False)
        self.progress_label.setText("")
        plan = payload.get("plan") if isinstance(payload.get("plan"), dict) else {}
        actions = plan.get("actions") if isinstance(plan.get("actions"), list) else []
        lines = [
            tr(
                "migration_ui.preview_line",
                plan_id=self._plan_id,
                from_version=str(payload.get("from_version") or "-"),
                to_version=str(payload.get("to_version") or "-"),
                actions=len(actions),
            )
        ]
        for action in actions[:12]:
            if isinstance(action, dict):
                lines.append(f"• {action.get('kind') or ''} {action.get('target') or ''}")
        if len(actions) > 12:
            lines.append(f"… (+{len(actions) - 12})")
        self.preview_label.setText("\n".join(lines))
        self.preview_label.setVisible(True)
        self.apply_button.setVisible(True)
        self.rollback_button.setVisible(False)
        self._applied = None
        self.set_status(tr("migration_ui.preview_ready"), error=False)
        self._update_buttons()

    def set_applied(self, payload: dict[str, Any]) -> None:
        self._busy = False
        self._applied = dict(payload)
        self.progress_bar.setVisible(False)
        self.cancel_button.setVisible(False)
        self.progress_label.setText("")
        self._backup_id = str(payload.get("backup_id") or "")
        self.backup_id = self._backup_id
        post = payload.get("post_check") if isinstance(payload.get("post_check"), dict) else {}
        checks = post.get("checks") if isinstance(post.get("checks"), list) else []
        lines = [tr("migration_ui.applied", backup_id=self._backup_id or "-")]
        for check in checks:
            if isinstance(check, dict):
                mark = "✓" if check.get("ok") else "✗"
                lines.append(f"{mark} {check.get('name')}: {check.get('message')}")
        self.preview_label.setText("\n".join(lines))
        self.preview_label.setVisible(True)
        self.apply_button.setVisible(False)
        self.plan_button.setVisible(False)
        self.rollback_button.setVisible(bool(self._backup_id))
        self.rollback_button.setEnabled(bool(self._backup_id))
        self.set_status(tr("migration_ui.applied_status", backup_id=self._backup_id or "-"), error=False)
        self._update_buttons()

    def set_rolled_back(self, payload: dict[str, Any]) -> None:
        self._busy = False
        self.progress_bar.setVisible(False)
        self.cancel_button.setVisible(False)
        self.progress_label.setText("")
        self._applied = None
        self.rollback_button.setVisible(False)
        self.set_status(tr("migration_ui.rolled_back"), error=False)
        self._update_buttons()

    def set_error(self, message: str) -> None:
        self._busy = False
        self.progress_bar.setVisible(False)
        self.cancel_button.setVisible(False)
        self.progress_label.setText("")
        self.set_status(message, error=True)
        self._update_buttons()

    def set_cancelled(self) -> None:
        self._busy = False
        self.progress_bar.setVisible(False)
        self.cancel_button.setVisible(False)
        self.progress_label.setText("")
        self.set_status(tr("migration_ui.cancelled"), error=False)
        self._update_buttons()

    def set_status(self, message: str, *, error: bool = False) -> None:
        self._status_text = message
        self._status_error = bool(error)
        self.status_label.setText(message)
        self.status_label.setVisible(bool(message))
        set_label_color(
            self.status_label,
            M3["error"] if error else M3["on_surface_variant"],
        )

    def _manual_ready(self) -> bool:
        return all(
            check.checkState() == Qt.CheckState.Checked
            for _id, check in self._manual_checks
        )

    def _update_buttons(self) -> None:
        preflight_ok = bool(self._preflight.get("ok", True))
        self.plan_button.setVisible(not self._applied and not self.preview_ready)
        self.plan_button.setEnabled(
            not self._busy and preflight_ok and self._manual_ready()
        )
        self.plan_button.setText(
            tr("migration_ui.plan_confirm")
            if self.manual_checks
            else tr("migration_ui.plan")
        )
        self.plan_button.setText(
            tr("migration_ui.planning")
            if self._busy and self._busy_key == "migration_ui.planning"
            else self.plan_button.text()
        )
        self.apply_button.setEnabled(
            not self._busy and self.preview_ready and not self._applied
        )
        self.apply_button.setText(
            tr("migration_ui.applying")
            if self._busy and self._busy_key == "migration_ui.applying"
            else tr("migration_ui.apply")
        )
        self.rollback_button.setEnabled(
            not self._busy and bool(self._backup_id) and self.applied
        )
        self.rollback_button.setText(
            tr("migration_ui.rolling_back")
            if self._busy and self._busy_key == "migration_ui.rolling_back"
            else tr("migration_ui.rollback")
        )
        for check in self.manual_checks:
            check.setEnabled(not self._busy)
        self.refresh_button.setEnabled(not self._busy)

    def _try_plan(self) -> None:
        if self._busy or not self._manual_ready():
            return
        self.plan_requested.emit([item_id for item_id, _check in self._manual_checks])

    def retranslate(self, *_args: object) -> None:
        self.setWindowTitle(tr("migration_ui.title"))
        self.heading_label.setText(tr("migration_ui.title"))
        subtitle = tr("migration_ui.subtitle")
        self.subtitle_label.setText(
            f"{self._project_name} · {subtitle}" if self._project_name else subtitle
        )
        self.manual_title.setText(tr("migration_ui.manual_title"))
        self.manual_hint.setText(tr("migration_ui.manual_hint"))
        self.refresh_button.setToolTip(tr("maintenance.refresh"))
        self.refresh_button.setAccessibleName(tr("maintenance.refresh"))
        self.cancel_button.setText(tr("common.cancel"))
        self.close_button.setText(tr("common.close"))
        if self._busy:
            self.progress_label.setText(tr(self._busy_key))
        self._update_buttons()


__all__ = ["MigrationDialog"]
