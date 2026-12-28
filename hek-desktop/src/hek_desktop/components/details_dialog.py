"""Read-only details dialog for workspace / project metadata.

Metadata such as workspace path/owner/created time and project path are not
primary content on the overview/project pages; they are shown here behind an
info entry so the main pages stay focused on projects and operations.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ..i18n import language_manager, tr
from ..theme import M3
from ..ui.style import apply_style, make_button, make_label


class DetailsDialog(QDialog):
    """Modal read-only dialog with caption/value rows keyed by i18n keys."""

    def __init__(
        self,
        parent: QWidget | None,
        *,
        title_key: str,
        field_keys: list[str],
        object_name: str = "detailsDialog",
    ) -> None:
        super().__init__(parent)
        self._title_key = title_key
        self._field_keys = list(field_keys)
        self.setObjectName(object_name)
        self.setModal(True)
        self.setMinimumWidth(440)
        apply_style(self)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 20)
        root.setSpacing(12)

        self.heading_label = make_label("", "headline_small", parent=self)
        root.addWidget(self.heading_label)

        self.card = QFrame(self)
        self.card.setObjectName("card")
        rows = QVBoxLayout(self.card)
        rows.setContentsMargins(16, 14, 16, 14)
        rows.setSpacing(10)
        self._captions: dict[str, QLabel] = {}
        self._value_labels: dict[str, QLabel] = {}
        for key in self._field_keys:
            caption = make_label(
                "", "body_small", color=M3["on_surface_variant"], parent=self.card
            )
            value = make_label("-", "body_medium", parent=self.card, wrap=True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            rows.addWidget(caption)
            rows.addWidget(value)
            self._captions[key] = caption
            self._value_labels[key] = value
        root.addWidget(self.card)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        actions.addStretch(1)
        self.close_button = make_button(
            "", "ghost", self.accept, parent=self, object_name=f"{object_name}Close"
        )
        actions.addWidget(self.close_button)
        root.addLayout(actions)

        self.retranslate()
        language_manager.language_changed.connect(self.retranslate)

    # ── public state ──────────────────────────────────────────────────────
    def set_values(self, values: dict[str, str]) -> None:
        for key, label in self._value_labels.items():
            text = values.get(key)
            label.setText(str(text) if text is not None and str(text) != "" else "-")

    def value_label(self, key: str) -> QLabel:
        return self._value_labels[key]

    def value_text(self, key: str) -> str:
        return self._value_labels[key].text()

    def retranslate(self, *_args: object) -> None:
        self.setWindowTitle(tr(self._title_key))
        self.heading_label.setText(tr(self._title_key))
        self.close_button.setText(tr("common.close"))
        for key, label in self._captions.items():
            label.setText(tr(key))


__all__ = ["DetailsDialog"]
