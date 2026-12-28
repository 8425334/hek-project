"""Card showing one workspace member repository on the board."""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ...i18n import tr
from ...theme import M3
from ...ui.style import make_label

_STATUS_KEYS = {
    "ok": "board.status_ok",
    "version-behind": "board.status_version_behind",
    "not-onboarded": "board.status_not_onboarded",
    "path-missing": "board.status_path_missing",
    "remote": "board.status_remote",
}


class BoardUnitCard(QFrame):
    def __init__(self, unit: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.unit = dict(unit)
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(4)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        self.name_label = make_label(str(unit.get("unit_id") or ""), "title_medium", parent=self)
        header.addWidget(self.name_label)
        self.primary_label = make_label("", "label_medium", parent=self)
        header.addWidget(self.primary_label)
        header.addStretch(1)
        self.status_label = make_label("", "label_medium", parent=self)
        header.addWidget(self.status_label)
        layout.addLayout(header)

        self.path_label = make_label(
            str(unit.get("path") or ""), "body_small", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        layout.addWidget(self.path_label)
        self.kit_label = make_label("", "body_small", parent=self)
        layout.addWidget(self.kit_label)
        self.git_label = make_label("", "body_small", parent=self)
        layout.addWidget(self.git_label)
        self.gates_label = make_label("", "body_small", parent=self)
        layout.addWidget(self.gates_label)
        self.approvals_label = make_label("", "body_small", parent=self)
        layout.addWidget(self.approvals_label)
        self.brief_label = make_label("", "body_small", parent=self)
        layout.addWidget(self.brief_label)
        self.changes_label = make_label("", "body_small", color=M3["on_surface_variant"], parent=self, wrap=True)
        layout.addWidget(self.changes_label)
        self.retranslate()

    @property
    def change_lines(self) -> list[str]:
        changes = self.unit.get("changes")
        items = [item for item in changes if isinstance(item, dict)] if isinstance(changes, list) else []
        if not items:
            return [tr("board.no_changes")]
        lines: list[str] = []
        for change in items:
            tasks = change.get("tasks") if isinstance(change.get("tasks"), dict) else {}
            gates = change.get("gates") if isinstance(change.get("gates"), dict) else None
            gates_text = str(gates.get("summary") or tr("board.gates_not_run")) if gates else tr("board.gates_not_run")
            lines.append(
                tr(
                    "board.change_line",
                    change_id=str(change.get("change_id") or ""),
                    role=str(change.get("role") or "-"),
                    done=int(tasks.get("done") or 0),
                    total=int(tasks.get("total") or 0),
                    approval=str(change.get("approval_status") or "-"),
                    gates=gates_text,
                )
            )
        return lines

    def retranslate(self, *_args: object) -> None:
        unit = self.unit
        primary = bool(unit.get("primary"))
        self.primary_label.setText(tr("board.unit_primary") if primary else "")
        self.primary_label.setVisible(primary)
        status = str(unit.get("status") or "")
        self.status_label.setText(tr(_STATUS_KEYS.get(status, "")) if status in _STATUS_KEYS else status)
        version = unit.get("kit_version")
        self.kit_label.setText(tr("board.kit", version=version) if version else "")
        self.kit_label.setVisible(bool(version))

        git = unit.get("git") if isinstance(unit.get("git"), dict) else None
        if git:
            pending = int(git.get("pending_count") or 0)
            branch = str(git.get("branch") or "-")
            self.git_label.setText(
                tr("board.git_clean", branch=branch)
                if pending == 0
                else tr("board.git", branch=branch, pending=pending)
            )
        else:
            self.git_label.setText(tr("board.git_unavailable"))

        gates = unit.get("gate_config") if isinstance(unit.get("gate_config"), dict) else None
        if gates is None:
            self.gates_label.setText(tr("board.gates_none"))
        elif gates.get("blocked"):
            self.gates_label.setText(tr("board.gates_blocked"))
        else:
            self.gates_label.setText(
                tr(
                    "board.gates",
                    preset=str(gates.get("preset") or "-"),
                    count=int(gates.get("enabled_total") or 0),
                )
            )

        approvals = unit.get("approvals") if isinstance(unit.get("approvals"), list) else []
        self.approvals_label.setText(tr("board.approvals_count", count=len(approvals)))

        brief = unit.get("brief") if isinstance(unit.get("brief"), dict) else None
        if brief is None:
            self.brief_label.setText("")
        else:
            state = "missing" if brief.get("missing") else ("stale" if brief.get("stale") else "ok")
            key = {
                "ok": "board.brief_ok",
                "stale": "board.brief_stale",
                "missing": "board.brief_missing",
            }[state]
            self.brief_label.setText(tr("board.brief", state=tr(key)))

        self.changes_label.setText("\n".join(self.change_lines))


__all__ = ["BoardUnitCard"]
