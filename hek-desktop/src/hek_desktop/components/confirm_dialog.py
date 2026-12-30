"""Small Material 3 confirmation dialog used for destructive actions."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QCheckBox, QDialog, QFrame, QHBoxLayout, QVBoxLayout, QWidget

from ..i18n import language_manager, tr
from ..theme import M3
from ..ui import metrics
from ..ui.style import apply_style, make_button, make_label, set_label_color


class ConfirmDialog(QDialog):
    """Modal confirm dialog; texts are i18n keys and retranslate live."""

    confirmed = Signal()

    def __init__(
        self,
        parent: QWidget | None,
        *,
        title_key: str,
        message_key: str,
        message_kwargs: dict[str, object] | None = None,
        confirm_key: str,
        busy_key: str,
        danger: bool = True,
        checkbox_key: str | None = None,
        workspace_style: bool = False,
    ) -> None:
        super().__init__(parent)
        if workspace_style:
            self.setObjectName("workspaceConfirmDialog")
            self.setProperty("workspaceStyle", "true")
            # Frameless card: hide the native title bar (with its close
            # button) so only the in-card heading and actions remain.
            self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        self._title_key = title_key
        self._message_key = message_key
        self._message_kwargs = dict(message_kwargs or {})
        self._confirm_key = confirm_key
        self._busy_key = busy_key
        self._danger = danger
        self._checkbox_key = checkbox_key
        self._submitting = False
        self._server_error: str | None = None

        self.setModal(True)
        metrics.min_width(self, 420)
        apply_style(self)

        root = QVBoxLayout(self)
        metrics.margins(root, 20, 18, 20, 16)
        metrics.spacing(root, 10)

        self._heading_label = make_label(
            "", "title_medium", parent=self, object_name="confirmHeadingLabel"
        )
        root.addWidget(self._heading_label)
        self._message_label = make_label(
            "", "body_small", parent=self, object_name="confirmMessageLabel", wrap=True
        )
        root.addWidget(self._message_label)
        self.checkbox: QCheckBox | None = None
        if checkbox_key is not None:
            self.checkbox = QCheckBox(self)
            self.checkbox.setChecked(False)  # opt-in, never destructive by default
            root.addWidget(self.checkbox)
        self.helper_label = make_label(
            "", "body_small", parent=self, object_name="confirmHelperLabel", wrap=True
        )
        root.addWidget(self.helper_label)

        divider = QFrame(self)
        divider.setObjectName("confirmDivider")
        divider.setFixedHeight(1)
        root.addWidget(divider)
        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(actions, 8)
        actions.addStretch(1)
        self.cancel_button = make_button(
            "", "ghost", self.reject, parent=self, object_name="confirmCancelButton"
        )
        actions.addWidget(self.cancel_button)
        self.confirm_button = make_button(
            "", "danger" if danger else "primary", self._try_confirm, parent=self,
            object_name="confirmApplyButton",
        )
        actions.addWidget(self.confirm_button)
        root.addLayout(actions)

        self.retranslate()
        language_manager.language_changed.connect(self.retranslate)

    def retranslate(self, *_args: object) -> None:
        self.setWindowTitle(tr(self._title_key))
        self._heading_label.setText(tr(self._title_key))
        self._message_label.setText(tr(self._message_key, **self._message_kwargs))
        if self.checkbox is not None and self._checkbox_key is not None:
            self.checkbox.setText(tr(self._checkbox_key))
        self.cancel_button.setText(tr("common.cancel"))
        self.confirm_button.setText(
            tr(self._busy_key) if self._submitting else tr(self._confirm_key)
        )
        if self._server_error is not None:
            self._set_error_text(self._server_error)
        elif self._submitting:
            self._set_helper(tr(self._busy_key), error=False)
        else:
            self._set_helper("", error=False)

    @property
    def is_checked(self) -> bool:
        return bool(self.checkbox is not None and self.checkbox.isChecked())

    def set_submitting(self, submitting: bool) -> None:
        self._submitting = submitting
        self._server_error = None
        self.cancel_button.setEnabled(not submitting)
        if self.checkbox is not None:
            self.checkbox.setEnabled(not submitting)
        self.confirm_button.setText(tr(self._busy_key) if submitting else tr(self._confirm_key))
        self.confirm_button.setEnabled(not submitting)
        if submitting:
            self._set_helper(tr(self._busy_key), error=False)
        else:
            self._set_helper("", error=False)

    def set_error(self, message: str) -> None:
        self._server_error = message
        self._set_error_text(message)

    def _set_error_text(self, message: str) -> None:
        self._set_helper(message, error=True)

    def _set_helper(self, text: str, *, error: bool) -> None:
        color = M3["error"] if error else M3["on_surface_variant"]
        self.helper_label.setText(text)
        set_label_color(self.helper_label, color)

    def _try_confirm(self) -> None:
        if self._submitting:
            return
        self.confirmed.emit()

    def showEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)  # type: ignore[arg-type]
        QTimer.singleShot(0, self.cancel_button.setFocus)

    def reject(self) -> None:  # noqa: D401 - Qt API
        if self._submitting:
            return
        super().reject()

    def closeEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        if self._submitting:
            event.ignore()  # type: ignore[attr-defined]
            return
        super().closeEvent(event)  # type: ignore[arg-type]
