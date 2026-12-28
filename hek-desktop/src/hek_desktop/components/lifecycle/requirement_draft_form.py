"""Editable requirement draft form used by the pre-creation page."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from ...i18n import language_manager, tr
from ...theme import M3
from ...ui.style import add_clear_action, make_label, set_label_color
from .workflow_profile_selector import PROFILE_SCHEMAS, WorkflowProfileSelector

_CHANGE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
DEFAULT_SCHEMA = "harness-engineering"


def normalize_change_id(raw: str) -> str:
    return re.sub(r"[^a-z0-9._-]+", "-", (raw or "").strip().lower()).strip("-.")


def is_valid_change_id(value: str) -> bool:
    text = (value or "").strip()
    return bool(
        text
        and _CHANGE_ID_RE.match(text)
        and ".." not in text
        and text != "archive"
        and not text.endswith(".")
    )


def _norm(path: str) -> str:
    try:
        return os.path.normcase(str(Path(path).resolve()))
    except OSError:
        return os.path.normcase(str(path))


class RequirementDraftForm(QWidget):
    changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._projects: list[tuple[str, str]] = []
        self._loading = False
        self._busy = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self.form_title = make_label("", "title_small", parent=self)
        self.form_hint = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        layout.addWidget(self.form_title)
        layout.addWidget(self.form_hint)

        self.name_caption = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self
        )
        layout.addWidget(self.name_caption)
        self.name_field = QLineEdit(self)
        self.name_field.setObjectName("draftChangeIdInput")
        self.name_clear_action = add_clear_action(
            self.name_field, tr("create.clear_tooltip")
        )
        layout.addWidget(self.name_field)

        self.description_caption = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self
        )
        layout.addWidget(self.description_caption)
        self.description_field = QPlainTextEdit(self)
        self.description_field.setObjectName("draftDescriptionInput")
        self.description_field.setFixedHeight(76)
        layout.addWidget(self.description_field)

        self.goal_caption = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self
        )
        layout.addWidget(self.goal_caption)
        self.goal_field = QLineEdit(self)
        self.goal_field.setObjectName("draftGoalInput")
        layout.addWidget(self.goal_field)

        self.summary_caption = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self
        )
        layout.addWidget(self.summary_caption)
        self.summary_field = QPlainTextEdit(self)
        self.summary_field.setObjectName("draftSummaryInput")
        self.summary_field.setFixedHeight(64)
        layout.addWidget(self.summary_field)

        self.profile_caption = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self
        )
        layout.addWidget(self.profile_caption)
        self.profile_selector = WorkflowProfileSelector(self)
        layout.addWidget(self.profile_selector)

        self.members_caption = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self
        )
        self.members_hint = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        self.member_list = QListWidget(self)
        self.member_list.setObjectName("lifecycleMemberList")
        self.member_list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.member_list.setFixedHeight(min(140, max(44, 64)))
        layout.addWidget(self.members_caption)
        layout.addWidget(self.members_hint)
        layout.addWidget(self.member_list)

        self.helper_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        layout.addWidget(self.helper_label)

        self.name_field.textChanged.connect(self._on_changed)
        self.description_field.textChanged.connect(self._on_changed)
        self.goal_field.textChanged.connect(self._on_changed)
        self.summary_field.textChanged.connect(self._on_changed)
        self.profile_selector.profile_changed.connect(self._on_profile_changed)
        self.member_list.itemChanged.connect(self._on_changed)
        language_manager.language_changed.connect(self.retranslate)
        self.retranslate()

    # ── values ────────────────────────────────────────────────────────────
    @property
    def change_id(self) -> str:
        return normalize_change_id(self.name_field.text())

    @property
    def description(self) -> str:
        return self.description_field.toPlainText().strip()

    @property
    def goal(self) -> str | None:
        text = self.goal_field.text().strip()
        return text or None

    @property
    def summary(self) -> str:
        return self.summary_field.toPlainText().strip()

    @property
    def selected_profile(self) -> str:
        return self.profile_selector.selected_profile

    def selected_member_projects(self) -> list[str]:
        if self.selected_profile == "simple":
            return []
        selected: list[str] = []
        for index in range(self.member_list.count()):
            item = self.member_list.item(index)
            if item is None or item.checkState() != Qt.CheckState.Checked:
                continue
            path = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(path, str) and path:
                selected.append(path)
        return selected

    def draft_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "change_id": self.change_id,
            "description": self.description,
            "summary": self.summary or self.description,
            "profile": self.selected_profile,
        }
        if self.goal:
            payload["goal"] = self.goal
        members = self.selected_member_projects()
        if members:
            payload["member_paths"] = members
        return payload

    def is_valid(self) -> bool:
        return is_valid_change_id(self.change_id)

    def set_members(self, projects: list[tuple[str, str]]) -> None:
        self._projects = list(projects or [])
        self._loading = True
        try:
            self.member_list.clear()
            for path, name in self._projects:
                item = QListWidgetItem(name)
                item.setData(Qt.ItemDataRole.UserRole, path)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Unchecked)
                self.member_list.addItem(item)
            self.member_list.setFixedHeight(
                min(140, max(44, len(self._projects) * 28 + 8))
            )
        finally:
            self._loading = False
        show_members = bool(self._projects)
        for widget in (self.members_caption, self.members_hint, self.member_list):
            widget.setVisible(show_members)
        self._refresh_profile_controls()
        self._update_helper()
        self._refresh_enabled()

    def set_values(self, values: dict[str, Any]) -> None:
        self._loading = True
        try:
            if "change_id" in values:
                self.name_field.setText(str(values.get("change_id") or ""))
            if "description" in values:
                self.description_field.setPlainText(str(values.get("description") or ""))
            if "goal" in values:
                self.goal_field.setText(str(values.get("goal") or ""))
            if "summary" in values:
                self.summary_field.setPlainText(str(values.get("summary") or ""))
            if "profile" in values:
                profile = values.get("profile")
                if isinstance(profile, str) and profile in PROFILE_SCHEMAS:
                    self.profile_selector.set_selected_profile(profile, emit=False)
            if "member_paths" in values:
                raw_paths = values.get("member_paths")
                wanted = {
                    _norm(path)
                    for path in (raw_paths if isinstance(raw_paths, list) else [])
                    if isinstance(path, str) and path.strip()
                }
                for index in range(self.member_list.count()):
                    item = self.member_list.item(index)
                    if item is None:
                        continue
                    path = str(item.data(Qt.ItemDataRole.UserRole) or "")
                    item.setCheckState(
                        Qt.CheckState.Checked
                        if _norm(path) in wanted
                        else Qt.CheckState.Unchecked
                    )
        finally:
            self._loading = False
        self._refresh_profile_controls()
        self._update_helper()
        self._on_changed()

    def set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        self._refresh_enabled()

    def _refresh_enabled(self) -> None:
        enabled = not self._busy
        for widget in (
            self.name_field,
            self.description_field,
            self.goal_field,
            self.summary_field,
            self.profile_selector,
            self.member_list,
        ):
            widget.setEnabled(enabled)
        if self.selected_profile == "simple":
            self.member_list.setEnabled(False)

    def _refresh_profile_controls(self) -> None:
        simple = self.selected_profile == "simple"
        if simple:
            self._loading = True
            try:
                for index in range(self.member_list.count()):
                    item = self.member_list.item(index)
                    if item is not None:
                        item.setCheckState(Qt.CheckState.Unchecked)
            finally:
                self._loading = False
        self.member_list.setEnabled(not simple and not self._busy)
        if simple:
            self.members_hint.setText(tr("workflow.create.simple_members_hint"))
        else:
            self.members_hint.setText(tr("lifecycle.create.members_hint"))

    def _on_profile_changed(self, _profile: str) -> None:
        self._refresh_profile_controls()
        self._update_helper()
        self._on_changed()

    def _on_changed(self, *_args: object) -> None:
        if self._loading:
            return
        self._update_helper()
        self.changed.emit()

    def _update_helper(self) -> None:
        raw = self.name_field.text().strip()
        if not raw:
            text = tr("lifecycle.create.helper")
            color = M3["on_surface_variant"]
        elif not self.is_valid():
            text = tr("lifecycle.create.name_invalid")
            color = M3["error"]
        else:
            schema = PROFILE_SCHEMAS.get(self.selected_profile, DEFAULT_SCHEMA)
            text = tr("lifecycle.create.schema", schema=schema)
            color = M3["on_surface_variant"]
        self.helper_label.setText(text)
        set_label_color(self.helper_label, color)

    def retranslate(self, *_args: object) -> None:
        self.form_title.setText(tr("lifecycle.draft.form_title"))
        self.form_hint.setText(tr("lifecycle.draft.form_hint"))
        self.name_caption.setText(tr("lifecycle.create.name_label"))
        self.name_field.setPlaceholderText(tr("lifecycle.create.name_placeholder"))
        self.name_field.setAccessibleName(tr("lifecycle.create.name_label"))
        self.description_caption.setText(tr("lifecycle.create.description_label"))
        self.description_field.setPlaceholderText(
            tr("lifecycle.create.description_placeholder")
        )
        self.description_field.setAccessibleName(tr("lifecycle.create.description_label"))
        self.goal_caption.setText(tr("lifecycle.draft.goal_label"))
        self.goal_field.setPlaceholderText(tr("lifecycle.draft.goal_placeholder"))
        self.goal_field.setAccessibleName(tr("lifecycle.draft.goal_label"))
        self.summary_caption.setText(tr("lifecycle.draft.summary_label"))
        self.summary_field.setPlaceholderText(tr("lifecycle.draft.summary_placeholder"))
        self.summary_field.setAccessibleName(tr("lifecycle.draft.summary_label"))
        self.profile_caption.setText(tr("workflow.create.profile_label"))
        self.profile_selector.retranslate()
        self.members_caption.setText(tr("lifecycle.create.members_label"))
        self.members_hint.setText(
            tr("workflow.create.simple_members_hint")
            if self.selected_profile == "simple"
            else tr("lifecycle.create.members_hint")
        )
        self._update_helper()


__all__ = [
    "DEFAULT_SCHEMA",
    "RequirementDraftForm",
    "is_valid_change_id",
    "normalize_change_id",
]
