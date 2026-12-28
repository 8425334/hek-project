"""Confirmation dialog for one-way workflow profile upgrades."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from ...i18n import language_manager, tr
from ...theme import M3, icon_font
from ...ui.style import (
    apply_style,
    make_button,
    make_label,
    make_notice,
    set_label_color,
)
from .profile_badge import ProfileBadge, normalize_profile

NEXT_PROFILE = {"simple": "standard", "standard": "strict"}


def next_profile_for(profile: str) -> str | None:
    return NEXT_PROFILE.get(normalize_profile(profile))


class UpgradeProfileDialog(QDialog):
    """Modal confirmation showing what a profile upgrade adds."""

    confirm_requested = Signal(str)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        requirement_id: str = "",
        current_profile: str = "simple",
        target_profile: str | None = None,
    ) -> None:
        super().__init__(parent)
        self._requirement_id = str(requirement_id or "")
        self._current = normalize_profile(current_profile)
        target = target_profile or next_profile_for(self._current) or ""
        self._target = normalize_profile(target) if target else self._current
        self._submitting = False
        self._server_error: str | None = None

        self.setModal(True)
        self.setMinimumWidth(480)
        apply_style(self)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 20)
        root.setSpacing(10)

        self.title_label = make_label("", "headline_small", parent=self)
        root.addWidget(self.title_label)
        self.subtitle_label = make_label(
            "", "body_medium", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        root.addWidget(self.subtitle_label)

        transition = QFrame(self)
        transition.setObjectName("card")
        transition_layout = QHBoxLayout(transition)
        transition_layout.setContentsMargins(14, 10, 14, 10)
        transition_layout.setSpacing(10)
        self.current_badge = ProfileBadge(self._current, transition)
        transition_layout.addWidget(self.current_badge)
        self.arrow_label = QLabel("arrow_forward", transition)
        self.arrow_label.setFont(icon_font(18))
        set_label_color(self.arrow_label, M3["on_surface_variant"])
        transition_layout.addWidget(self.arrow_label)
        self.target_badge = ProfileBadge(self._target, transition)
        transition_layout.addWidget(self.target_badge)
        transition_layout.addStretch(1)
        root.addWidget(transition)

        self.added_title = make_label("", "title_small", parent=self)
        root.addWidget(self.added_title)
        self.added_card = QFrame(self)
        self.added_card.setObjectName("card")
        added_layout = QVBoxLayout(self.added_card)
        added_layout.setContentsMargins(14, 10, 14, 10)
        added_layout.setSpacing(6)
        self._added_rows: list[tuple[QLabel, QLabel]] = []
        for _ in range(4):
            row_widget = QWidget(self.added_card)
            row = QHBoxLayout(row_widget)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(8)
            icon = QLabel("add_circle", row_widget)
            icon.setFont(icon_font(16))
            icon.setFixedWidth(18)
            set_label_color(icon, M3["primary"])
            text = make_label("", "body_small", parent=row_widget, wrap=True)
            row.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)
            row.addWidget(text, 1)
            added_layout.addWidget(row_widget)
            self._added_rows.append((icon, text))
        root.addWidget(self.added_card)

        self.warning_label = make_notice("", "error", self)
        root.addWidget(self.warning_label)

        self.helper_label = make_label("", "body_small", parent=self, wrap=True)
        root.addWidget(self.helper_label)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 4, 0, 0)
        actions.setSpacing(8)
        actions.addStretch(1)
        self.cancel_button = make_button(
            "",
            "ghost",
            self.reject,
            parent=self,
            object_name="workflowUpgradeCancel",
        )
        self.confirm_button = make_button(
            "",
            "primary",
            self._try_confirm,
            parent=self,
            object_name="workflowUpgradeConfirm",
        )
        actions.addWidget(self.cancel_button)
        actions.addWidget(self.confirm_button)
        root.addLayout(actions)

        language_manager.language_changed.connect(self.retranslate)
        self.retranslate()

    @property
    def target_profile(self) -> str:
        return self._target

    @property
    def current_profile(self) -> str:
        return self._current

    def _added_keys(self) -> list[str]:
        if self._current == "simple" and self._target == "standard":
            return [
                "workflow.upgrade.added_standard_artifacts",
                "workflow.upgrade.added_standard_gates",
                "workflow.upgrade.added_standard_reflection",
            ]
        if self._current == "standard" and self._target == "strict":
            return ["workflow.upgrade.added_strict_approval"]
        return []

    def _render(self) -> None:
        self.title_label.setText(tr("workflow.upgrade.title"))
        self.subtitle_label.setText(
            tr(
                "workflow.upgrade.subtitle",
                requirement_id=self._requirement_id,
                current=tr(f"workflow.profile.{self._current}_chip"),
                target=tr(f"workflow.profile.{self._target}_chip"),
            )
        )
        self.added_title.setText(tr("workflow.upgrade.added_title"))
        keys = self._added_keys()
        for index, (icon, text) in enumerate(self._added_rows):
            widget = text.parentWidget()
            if index < len(keys):
                icon.setText("add_circle")
                text.setText(tr(keys[index]))
                if widget is not None:
                    widget.setVisible(True)
            elif widget is not None:
                widget.setVisible(False)
        self.warning_label.setText(tr("workflow.upgrade.warning"))
        self.warning_label.setVisible(self._current in NEXT_PROFILE)
        self.cancel_button.setText(tr("common.cancel"))
        self.confirm_button.setText(
            tr("workflow.upgrade.busy")
            if self._submitting
            else tr("workflow.upgrade.confirm")
        )
        if self._server_error is not None:
            self._set_helper(self._server_error, error=True)
        elif not self._added_keys():
            self._set_helper(tr("workflow.upgrade.unavailable"), error=True)
        else:
            self._set_helper("", error=False)
        self.confirm_button.setEnabled(not self._submitting and self._current in NEXT_PROFILE)

    def _set_helper(self, text: str, *, error: bool) -> None:
        self.helper_label.setText(text)
        set_label_color(self.helper_label, M3["error"] if error else M3["on_surface_variant"])

    def _try_confirm(self) -> None:
        if self._submitting or self._current not in NEXT_PROFILE:
            return
        self._server_error = None
        self.confirm_requested.emit(self._target)

    def set_busy(self, busy: bool) -> None:
        self._submitting = bool(busy)
        self._server_error = None
        self.cancel_button.setEnabled(not busy)
        self.confirm_button.setEnabled(not busy and self._current in NEXT_PROFILE)
        self.confirm_button.setText(
            tr("workflow.upgrade.busy")
            if busy
            else tr("workflow.upgrade.confirm")
        )
        if busy:
            self._set_helper(tr("workflow.upgrade.busy"), error=False)
        else:
            self._render()

    def set_error(self, message: str) -> None:
        self._submitting = False
        self._server_error = str(message or tr("common.unknown_error"))
        self._render()

    def reject(self) -> None:  # noqa: D401 - Qt API
        if self._submitting:
            return
        super().reject()

    def closeEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        if self._submitting:
            event.ignore()  # type: ignore[attr-defined]
            return
        super().closeEvent(event)  # type: ignore[arg-type]

    def retranslate(self, *_args: object) -> None:
        self.setWindowTitle(tr("workflow.upgrade.title"))
        self._render()
