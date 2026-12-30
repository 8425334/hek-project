"""Read-only Skill draft review card.

The component renders a pending ``skill.create`` draft and exposes intent
signals for install / continue editing / cancel.  It never calls Core services
or writes files; orchestration belongs to ``WorkspaceChatController``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ...i18n import tr
from ...theme import M3, icon_font
from ...ui import metrics
from ...ui.style import make_button, make_label, make_notice, set_label_color


def _yes_no(value: object) -> str:
    return tr("workspace.chat.skill_draft_yes" if value else "workspace.chat.skill_draft_no")


def _join_list(values: object) -> str:
    if not isinstance(values, list):
        return tr("workspace.chat.skill_draft_none")
    items = [str(item) for item in values if str(item).strip()]
    return ", ".join(items) if items else tr("workspace.chat.skill_draft_none")


class SkillDraftCard(QFrame):
    """Conversation card presenting one bounded Skill draft."""

    install_requested = Signal(str, str)
    edit_requested = Signal(str, str)
    cancel_requested = Signal(str, str)

    def __init__(self, parent: QWidget | None, event: dict[str, Any]) -> None:
        super().__init__(parent)
        self._event = dict(event)
        self._files = self._normalize_files(event.get("files"))
        self._file_contents: dict[str, str] = {}
        for item in self._files:
            path = str(item.get("path") or "")
            if path:
                self._file_contents.setdefault(path, str(item.get("content") or ""))
        self._status = str(event.get("status") or "pending")
        self._error = str(event.get("error") or "")
        self._receipt_id = str(event.get("receipt_id") or "")
        self._expires_at = str(event.get("expires_at") or "")
        self._expired = self._is_expired(self._expires_at)
        self.setObjectName("card")
        self.setProperty("skillDraft", True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._build_ui()

    @staticmethod
    def _normalize_files(raw: object) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        if isinstance(raw, dict):
            for path, content in sorted(raw.items()):
                items.append(
                    {
                        "path": str(path),
                        "content": content if isinstance(content, str) else str(content),
                    }
                )
        elif isinstance(raw, list):
            for item in raw:
                if isinstance(item, dict):
                    items.append(dict(item))
        return items

    @property
    def draft_id(self) -> str:
        return str(self._event.get("draft_id") or "")

    @property
    def request_id(self) -> str:
        return str(self._event.get("request_id") or "")

    @property
    def status(self) -> str:
        return self._status

    @staticmethod
    def _is_expired(value: object) -> bool:
        if not isinstance(value, str) or not value:
            return False
        try:
            expires = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=timezone.utc
            )
        except ValueError:
            return False
        return datetime.now(timezone.utc) >= expires

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        metrics.margins(layout, 14, 10, 14, 10)
        metrics.spacing(layout, 6)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(header, 8)
        icon = QLabel("auto_fix_high", self)
        icon.setFont(icon_font(16))
        icon.setObjectName("skillDraftIcon")
        header.addWidget(icon)
        self.title_label = make_label("", "title_small", parent=self)
        header.addWidget(self.title_label, 1)
        self.status_label = make_label("", "body_small", color=M3["primary"], parent=self)
        header.addWidget(self.status_label, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(header)

        self.meta_label = make_label("", "body_small", color=M3["on_surface_variant"], parent=self, wrap=True)
        layout.addWidget(self.meta_label)
        self.description_label = make_label("", "body_small", color=M3["on_surface_variant"], parent=self, wrap=True)
        layout.addWidget(self.description_label)

        self.risk_heading = make_label("", "label_medium", parent=self)
        layout.addWidget(self.risk_heading)
        self.risk_label = make_label("", "body_small", color=M3["on_surface_variant"], parent=self, wrap=True)
        layout.addWidget(self.risk_label)
        self.approval_label = make_label("", "body_small", color=M3["on_surface_variant"], parent=self, wrap=True)
        layout.addWidget(self.approval_label)

        self.safety_heading = make_label("", "label_medium", parent=self)
        layout.addWidget(self.safety_heading)
        self.safety_host = QWidget(self)
        self.safety_layout = QVBoxLayout(self.safety_host)
        self.safety_layout.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(self.safety_layout, 4)
        layout.addWidget(self.safety_host)

        self.actions_heading = make_label("", "label_medium", parent=self)
        layout.addWidget(self.actions_heading)
        self.actions_label = make_label("", "body_small", color=M3["on_surface_variant"], parent=self, wrap=True)
        layout.addWidget(self.actions_label)

        self.scripts_heading = make_label("", "label_medium", parent=self)
        layout.addWidget(self.scripts_heading)
        self.scripts_label = make_label("", "body_small", color=M3["on_surface_variant"], parent=self, wrap=True)
        layout.addWidget(self.scripts_label)

        self.diagnostics_heading = make_label("", "label_medium", parent=self)
        layout.addWidget(self.diagnostics_heading)
        self.diagnostics_notice = make_notice("", tone="warning", parent=self)
        self.diagnostics_notice.setWordWrap(True)
        layout.addWidget(self.diagnostics_notice)

        self.files_heading = make_label("", "label_medium", parent=self)
        layout.addWidget(self.files_heading)
        self.files_toggle = make_button("", "outlined", parent=self)
        self.files_toggle.setCheckable(True)
        self.files_toggle.toggled.connect(self._on_files_toggled)
        layout.addWidget(self.files_toggle, 0, Qt.AlignmentFlag.AlignLeft)
        self.files_host = QWidget(self)
        files_layout = QHBoxLayout(self.files_host)
        files_layout.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(files_layout, 8)
        self.file_list = QListWidget(self.files_host)
        self.file_list.setObjectName("skillDraftFileList")
        metrics.fixed_width(self.file_list, 210)
        self.file_list.setMinimumHeight(metrics.px(120))
        self.file_list.currentItemChanged.connect(self._on_file_selected)
        files_layout.addWidget(self.file_list)
        preview_column = QVBoxLayout()
        preview_column.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(preview_column, 4)
        self.preview_label = make_label("", "body_small", color=M3["on_surface_variant"], parent=self.files_host)
        preview_column.addWidget(self.preview_label)
        self.preview_view = QPlainTextEdit(self.files_host)
        self.preview_view.setObjectName("skillDraftFilePreview")
        self.preview_view.setReadOnly(True)
        self.preview_view.setMinimumHeight(metrics.px(120))
        preview_column.addWidget(self.preview_view, 1)
        files_layout.addLayout(preview_column, 1)
        self.files_host.setVisible(False)
        layout.addWidget(self.files_host)
        for index, item in enumerate(self._files):
            path = str(item.get("path") or "")
            if not path:
                continue
            list_item = QListWidgetItem(path, self.file_list)
            list_item.setData(Qt.ItemDataRole.UserRole, path)
            if index == 0:
                self.file_list.setCurrentItem(list_item)

        self.result_label = make_label("", "body_small", color=M3["error"], parent=self, wrap=True)
        layout.addWidget(self.result_label)

        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 2, 0, 0)
        metrics.spacing(buttons, 8)
        buttons.addStretch(1)
        self.install_button = make_button("", "primary", parent=self)
        self.edit_button = make_button("", "outlined", parent=self)
        self.cancel_button = make_button("", "outlined", parent=self)
        self.install_button.clicked.connect(self._on_install)
        self.edit_button.clicked.connect(self._on_edit)
        self.cancel_button.clicked.connect(self._on_cancel)
        buttons.addWidget(self.install_button)
        buttons.addWidget(self.edit_button)
        buttons.addWidget(self.cancel_button)
        layout.addLayout(buttons)
        self.retranslate()

    def _on_files_toggled(self, checked: bool) -> None:
        self.files_host.setVisible(bool(checked))

    def _on_file_selected(self, current: QListWidgetItem | None, _previous: object) -> None:
        if current is None:
            return
        path = str(current.data(Qt.ItemDataRole.UserRole) or "")
        self.preview_label.setText(f"{tr('workspace.chat.skill_draft_preview')}: {path}")
        self.preview_view.setPlainText(self._file_contents.get(path, ""))

    def _on_install(self) -> None:
        if self._status not in ("pending", "failed") or self._expired:
            return
        self.install_requested.emit(self.draft_id, self.request_id)

    def _on_edit(self) -> None:
        if self._status not in ("pending", "failed") or self._expired:
            return
        self.edit_requested.emit(self.draft_id, self.request_id)

    def _on_cancel(self) -> None:
        if self._status not in ("pending", "failed", "installing"):
            return
        self.cancel_requested.emit(self.draft_id, self.request_id)

    def update_state(self, changes: dict[str, Any]) -> None:
        if isinstance(changes, dict):
            self._event.update(changes)
            if "status" in changes:
                self._status = str(changes.get("status") or "pending")
            if "error" in changes:
                self._error = str(changes.get("error") or "")
            if "receipt_id" in changes:
                self._receipt_id = str(changes.get("receipt_id") or "")
            if "expires_at" in changes:
                self._expires_at = str(changes.get("expires_at") or "")
                self._expired = self._is_expired(self._expires_at)
        self._sync_state()

    def _status_text(self) -> str:
        if self._status == "pending" and self._expired:
            return tr("workspace.chat.skill_draft_expired")
        if self._status == "installing":
            return tr("workspace.chat.skill_draft_installing")
        if self._status == "installed":
            return tr("workspace.chat.skill_draft_installed")
        if self._status == "cancelled":
            return tr("workspace.chat.skill_draft_cancelled")
        if self._status == "failed":
            return tr("workspace.chat.skill_draft_failed")
        return tr("workspace.chat.skill_draft_pending")

    def _sync_state(self) -> None:
        self.status_label.setText(self._status_text())
        editable = self._status in ("pending", "failed") and not self._expired
        self.install_button.setEnabled(editable)
        self.edit_button.setEnabled(editable)
        self.cancel_button.setEnabled(self._status in ("pending", "failed", "installing"))
        result_text = ""
        if self._status == "failed" and self._error:
            result_text = self._error
        elif self._status == "installed" and self._receipt_id:
            result_text = tr("workspace.chat.skill_draft_receipt", id=self._receipt_id)
        elif self._status == "cancelled" and self._error:
            result_text = self._error
        self.result_label.setText(result_text)
        self.result_label.setVisible(bool(result_text))
        set_label_color(self.result_label, M3["success"] if self._status == "installed" else M3["error"])

    def _clear_safety_rows(self) -> None:
        while self.safety_layout.count():
            item = self.safety_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    def _render_safety(self) -> None:
        self._clear_safety_rows()
        safety = self._event.get("safety")
        if not isinstance(safety, dict) or not safety:
            summary = self._event.get("summary")
            if isinstance(summary, dict):
                safety = summary.get("safety")
        environments = safety.get("environments") if isinstance(safety, dict) else None
        if not isinstance(environments, dict) or not environments:
            empty = make_label(
                tr("workspace.chat.skill_draft_no_safety"),
                "body_small",
                color=M3["on_surface_variant"],
                parent=self.safety_host,
                wrap=True,
            )
            self.safety_layout.addWidget(empty)
            return
        for env_id in sorted(environments):
            env = environments.get(env_id)
            if not isinstance(env, dict):
                continue
            chunk = QFrame(self.safety_host)
            chunk.setObjectName("card")
            chunk_layout = QVBoxLayout(chunk)
            metrics.margins(chunk_layout, 10, 6, 10, 6)
            metrics.spacing(chunk_layout, 2)
            header = make_label(f"{env_id} · {env.get('level', '')}", "label_medium", parent=chunk)
            chunk_layout.addWidget(header)
            flags = (
                f"{tr('workspace.chat.skill_draft_env_read_only')}: {_yes_no(env.get('read_only'))} · "
                f"{tr('workspace.chat.skill_draft_env_approval')}: {_yes_no(env.get('requires_approval'))}"
            )
            chunk_layout.addWidget(make_label(flags, "body_small", color=M3["on_surface_variant"], parent=chunk, wrap=True))
            allowed = _join_list(env.get("allowed_operations"))
            forbidden = _join_list(env.get("forbidden_operations"))
            limits = env.get("limits") if isinstance(env.get("limits"), dict) else {}
            limits_text = ", ".join(f"{key}={value}" for key, value in sorted(limits.items())) or tr(
                "workspace.chat.skill_draft_none"
            )
            targets = _join_list(env.get("target_requirements"))
            lines = [
                f"{tr('workspace.chat.skill_draft_env_allowed')}: {allowed}",
                f"{tr('workspace.chat.skill_draft_env_forbidden')}: {forbidden}",
                f"{tr('workspace.chat.skill_draft_env_limits')}: {limits_text}",
                f"{tr('workspace.chat.skill_draft_env_targets')}: {targets}",
            ]
            chunk_layout.addWidget(
                make_label("\n".join(lines), "body_small", color=M3["on_surface_variant"], parent=chunk, wrap=True)
            )
            self.safety_layout.addWidget(chunk)

    def _render_scripts(self) -> None:
        summary = self._event.get("summary") if isinstance(self._event.get("summary"), dict) else {}
        scripts = summary.get("scripts") if isinstance(summary.get("scripts"), list) else []
        safety = self._event.get("safety") if isinstance(self._event.get("safety"), dict) else {}
        safety_scripts = safety.get("scripts") if isinstance(safety.get("scripts"), list) else []
        env_by_script: dict[str, list[str]] = {}
        for item in safety_scripts:
            if not isinstance(item, dict):
                continue
            env_map = item.get("env_required") if isinstance(item.get("env_required"), dict) else {}
            names: list[str] = []
            for env_names in env_map.values():
                if not isinstance(env_names, list):
                    continue
                for name in env_names:
                    text = str(name)
                    if text and text not in names:
                        names.append(text)
            env_by_script[str(item.get("id") or "")] = names
        lines: list[str] = []
        for script in scripts:
            if not isinstance(script, dict):
                continue
            script_id = str(script.get("id") or "")
            risk = str(script.get("risk") or "read")
            risk_label = tr(
                "workspace.chat.skill_draft_risk_write" if risk == "write" else "workspace.chat.skill_draft_risk_read"
            )
            names = env_by_script.get(script_id)
            if names is None:
                raw_names = script.get("env_required") if isinstance(script.get("env_required"), list) else []
                names = [str(item) for item in raw_names]
            env_text = ", ".join(names) if names else tr("workspace.chat.skill_draft_none")
            lines.append(
                f"{script_id}: {tr('workspace.chat.skill_draft_risk')}={risk_label}; "
                f"{tr('workspace.chat.skill_draft_env_vars')}={env_text}"
            )
        self.scripts_label.setText("\n".join(lines) if lines else tr("workspace.chat.skill_draft_none"))

    def _render_risk(self) -> None:
        risk_summary = self._event.get("risk_summary")
        if not isinstance(risk_summary, dict) or not risk_summary:
            summary = self._event.get("summary")
            if isinstance(summary, dict) and isinstance(summary.get("risk_summary"), dict):
                risk_summary = summary.get("risk_summary")
        if not isinstance(risk_summary, dict) or not risk_summary:
            self.risk_heading.setVisible(False)
            self.risk_label.setVisible(False)
        else:
            self.risk_heading.setVisible(True)
            self.risk_label.setVisible(True)
            script_risks = (
                risk_summary.get("script_risks")
                if isinstance(risk_summary.get("script_risks"), dict)
                else {}
            )
            lines = [
                f"{tr('workspace.chat.skill_draft_risk_scripts')}: "
                f"{risk_summary.get('scripts_count', 0)} "
                f"({tr('workspace.chat.skill_draft_risk_read')} {script_risks.get('read', 0)}, "
                f"{tr('workspace.chat.skill_draft_risk_write')} {script_risks.get('write', 0)})",
                f"{tr('workspace.chat.skill_draft_risk_external')}: "
                f"{_yes_no(risk_summary.get('contains_external_references'))}",
                f"{tr('workspace.chat.skill_draft_risk_dependency')}: "
                f"{_yes_no(risk_summary.get('contains_dependency_download_commands'))}",
                f"{tr('workspace.chat.skill_draft_risk_env')}: "
                f"{_join_list(risk_summary.get('declared_environment_keys'))}",
                f"{tr('workspace.chat.skill_draft_risk_production')}: "
                f"{_yes_no(risk_summary.get('production_governed'))}",
                f"{tr('workspace.chat.skill_draft_risk_static')}: "
                f"{risk_summary.get('static_risk_count', 0)}",
                f"{tr('workspace.chat.skill_draft_risk_approval')}: "
                f"{_yes_no(risk_summary.get('requires_explicit_approval'))}",
            ]
            self.risk_label.setText("\n".join(lines))
        approval_reference = str(self._event.get("approval_reference") or "")
        expires_at = self._expires_at
        approval_lines: list[str] = []
        if approval_reference:
            approval_lines.append(
                tr("workspace.chat.skill_draft_approval_ref", ref=approval_reference)
            )
        if expires_at:
            approval_lines.append(
                tr("workspace.chat.skill_draft_expires", time=expires_at)
            )
        self.approval_label.setText("\n".join(approval_lines))
        self.approval_label.setVisible(bool(approval_lines))

    def retranslate(self, *_args: object) -> None:
        name = str(self._event.get("name") or "")
        version = str(self._event.get("version") or "")
        scope = str(self._event.get("scope") or "global")
        scope_label = tr(
            "workspace.chat.skill_draft_scope_project"
            if scope == "project"
            else "workspace.chat.skill_draft_scope_global"
        )
        self.title_label.setText(tr("workspace.chat.skill_draft_title"))
        self.meta_label.setText(
            f"{tr('workspace.chat.skill_draft_name')}: {name or '-'} · "
            f"{tr('workspace.chat.skill_draft_version')}: {version or '-'} · "
            f"{tr('workspace.chat.skill_draft_scope')}: {scope_label}"
        )
        description = str(self._event.get("description") or "")
        self.description_label.setText(
            f"{tr('workspace.chat.skill_draft_description')}: {description}"
            if description
            else tr("workspace.chat.skill_draft_none")
        )
        self.risk_heading.setText(tr("workspace.chat.skill_draft_risk_title"))
        self._render_risk()
        self.safety_heading.setText(tr("workspace.chat.skill_draft_safety"))
        self.actions_heading.setText(tr("workspace.chat.skill_draft_actions"))
        self.scripts_heading.setText(tr("workspace.chat.skill_draft_scripts"))
        self.diagnostics_heading.setText(tr("workspace.chat.skill_draft_diagnostics"))
        self.files_heading.setText(tr("workspace.chat.skill_draft_files"))
        self.files_toggle.setText(
            f"{tr('workspace.chat.skill_draft_files')} ({len(self._files)})"
        )
        summary = self._event.get("summary") if isinstance(self._event.get("summary"), dict) else {}
        actions = summary.get("actions") if isinstance(summary.get("actions"), list) else []
        action_names = [
            str(item.get("id") or item.get("action_id") or "")
            for item in actions
            if isinstance(item, dict)
        ]
        self.actions_label.setText(", ".join([item for item in action_names if item]) or tr("workspace.chat.skill_draft_none"))
        self._render_safety()
        self._render_scripts()
        diagnostics = self._event.get("diagnostics") if isinstance(self._event.get("diagnostics"), list) else []
        diag_lines = []
        for item in diagnostics:
            if isinstance(item, dict):
                code = str(item.get("code") or "")
                message = str(item.get("message") or code)
                diag_lines.append(f"[{code}] {message}" if code else message)
            elif str(item).strip():
                diag_lines.append(str(item))
        self.diagnostics_notice.setText("\n".join(diag_lines))
        self.diagnostics_notice.setVisible(bool(diag_lines))
        self.diagnostics_heading.setVisible(bool(diag_lines))
        self.install_button.setText(tr("workspace.chat.skill_draft_install"))
        self.edit_button.setText(tr("workspace.chat.skill_draft_edit"))
        self.cancel_button.setText(tr("workspace.chat.skill_draft_cancel"))
        if self.file_list.count():
            current = self.file_list.currentItem()
            if current is not None:
                self._on_file_selected(current, None)
        self._sync_state()


__all__ = ["SkillDraftCard"]
