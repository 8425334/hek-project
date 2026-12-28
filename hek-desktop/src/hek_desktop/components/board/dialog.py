"""Workspace board dialog: plan, members, contracts, diagnostics and session."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ...i18n import language_manager, tr
from ...services.core_i18n import localize_diagnostic
from ...theme import M3
from ...ui.style import (
    apply_style,
    make_button,
    make_icon_button,
    make_label,
    make_progress,
    set_label_color,
)
from ...ui.time_format import format_display_time
from .unit_card import BoardUnitCard

_HEALTH_KEYS = {
    "ok": "board.health_ok",
    "degraded": "board.health_degraded",
    "blocked": "board.health_blocked",
}


def _clear_layout(layout: QVBoxLayout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.deleteLater()


class WorkspaceBoardDialog(QDialog):
    refresh_requested = Signal()
    page_requested = Signal(int)
    cancel_requested = Signal()

    def __init__(self, parent: QWidget | None = None, *, workspace_name: str = "") -> None:
        super().__init__(parent)
        self.setObjectName("workspaceBoardDialog")
        self.setModal(True)
        self.setMinimumSize(820, 660)
        apply_style(self)
        self._workspace_name = workspace_name
        self._data: dict[str, Any] = {}
        self._session: dict[str, Any] = {}
        self._busy = False
        self._busy_key = "board.loading"
        self._status_text = ""
        self._status_error = False
        self._unit_cards: list[BoardUnitCard] = []
        self._diagnostic_texts: list[str] = []
        self._contract_texts: list[str] = []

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
        self.subtitle_label = make_label("", "body_small", color=M3["on_surface_variant"], parent=self)
        titles.addWidget(self.subtitle_label)
        header.addLayout(titles, 1)
        self.refresh_button = make_icon_button(
            "refresh",
            "",
            self.refresh_requested.emit,
            parent=self,
            object_name="boardRefreshButton",
        )
        header.addWidget(self.refresh_button)
        root.addLayout(header)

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
            "", "ghost", self.cancel_requested.emit, parent=self, object_name="boardCancelButton"
        )
        self.cancel_button.setVisible(False)
        progress_row.addWidget(self.cancel_button)
        root.addLayout(progress_row)

        self.status_label = make_label("", "body_small", parent=self, wrap=True)
        self.status_label.setVisible(False)
        root.addWidget(self.status_label)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        container = QWidget(scroll)
        body = QVBoxLayout(container)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(12)

        self.diagnostics_title = make_label("", "title_medium", parent=container)
        body.addWidget(self.diagnostics_title)
        self._diagnostics_host = QWidget(container)
        self._diagnostics_layout = QVBoxLayout(self._diagnostics_host)
        self._diagnostics_layout.setContentsMargins(0, 0, 0, 0)
        self._diagnostics_layout.setSpacing(4)
        body.addWidget(self._diagnostics_host)
        self.empty_diagnostics_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=container
        )
        body.addWidget(self.empty_diagnostics_label)

        self.plan_title = make_label("", "title_medium", parent=container)
        body.addWidget(self.plan_title)
        self.coordinator_label = make_label("", "body_medium", parent=container, wrap=True)
        body.addWidget(self.coordinator_label)
        self.coordinator_meta_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=container, wrap=True
        )
        body.addWidget(self.coordinator_meta_label)
        self.changes_total_label = make_label("", "body_small", parent=container)
        body.addWidget(self.changes_total_label)
        page_row = QHBoxLayout()
        page_row.setContentsMargins(0, 0, 0, 0)
        page_row.setSpacing(8)
        self.prev_button = make_button(
            "", "ghost", lambda: self._emit_page(-1), parent=container, object_name="boardPrevButton"
        )
        page_row.addWidget(self.prev_button)
        self.next_button = make_button(
            "", "ghost", lambda: self._emit_page(1), parent=container, object_name="boardNextButton"
        )
        page_row.addWidget(self.next_button)
        self.page_label = make_label("", "body_small", color=M3["on_surface_variant"], parent=container)
        page_row.addWidget(self.page_label)
        page_row.addStretch(1)
        body.addLayout(page_row)

        self.members_title = make_label("", "title_medium", parent=container)
        body.addWidget(self.members_title)
        self._members_host = QWidget(container)
        self._members_layout = QVBoxLayout(self._members_host)
        self._members_layout.setContentsMargins(0, 0, 0, 0)
        self._members_layout.setSpacing(8)
        body.addWidget(self._members_host)

        self.contracts_title = make_label("", "title_medium", parent=container)
        body.addWidget(self.contracts_title)
        self._contracts_host = QWidget(container)
        self._contracts_layout = QVBoxLayout(self._contracts_host)
        self._contracts_layout.setContentsMargins(0, 0, 0, 0)
        self._contracts_layout.setSpacing(2)
        body.addWidget(self._contracts_host)

        self.session_title = make_label("", "title_medium", parent=container)
        body.addWidget(self.session_title)
        self.session_status_label = make_label("", "body_medium", parent=container, wrap=True)
        body.addWidget(self.session_status_label)
        self.session_primary_label = make_label("", "body_small", parent=container, wrap=True)
        body.addWidget(self.session_primary_label)
        self.session_writable_label = make_label("", "body_small", parent=container, wrap=True)
        body.addWidget(self.session_writable_label)
        self.session_env_label = make_label("", "body_small", color=M3["on_surface_variant"], parent=container, wrap=True)
        body.addWidget(self.session_env_label)
        session_actions = QHBoxLayout()
        session_actions.setContentsMargins(0, 0, 0, 0)
        self.copy_session_button = make_button(
            "", "tonal", self._copy_session, parent=container, object_name="boardCopySessionButton"
        )
        session_actions.addWidget(self.copy_session_button)
        session_actions.addStretch(1)
        body.addLayout(session_actions)
        self._session_actions_layout = session_actions
        body.addStretch(1)
        scroll.setWidget(container)
        root.addWidget(scroll, 1)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        actions.addStretch(1)
        self.close_button = make_button(
            "", "ghost", self.accept, parent=self, object_name="boardCloseButton"
        )
        actions.addWidget(self.close_button)
        root.addLayout(actions)

        self.retranslate()
        language_manager.language_changed.connect(self.retranslate)

    # ── public state ──────────────────────────────────────────────────────
    @property
    def busy(self) -> bool:
        return self._busy

    @property
    def unit_cards(self) -> list[BoardUnitCard]:
        return list(self._unit_cards)

    @property
    def diagnostic_texts(self) -> list[str]:
        return list(self._diagnostic_texts)

    @property
    def contract_texts(self) -> list[str]:
        return list(self._contract_texts)

    @property
    def page(self) -> int:
        pagination = self._data.get("pagination") if isinstance(self._data.get("pagination"), dict) else {}
        return int(pagination.get("page") or 1)

    def set_busy(self, busy: bool, message_key: str = "board.loading") -> None:
        self._busy = bool(busy)
        self._busy_key = message_key
        self.progress_bar.setVisible(self._busy)
        self.cancel_button.setVisible(self._busy)
        self.cancel_button.setEnabled(self._busy)
        self.progress_label.setText(tr(message_key) if self._busy else "")
        self.refresh_button.setEnabled(not self._busy)
        if self._busy:
            self.set_status("")

    def set_cancelled(self) -> None:
        self._busy = False
        self.progress_bar.setVisible(False)
        self.cancel_button.setVisible(False)
        self.progress_label.setText("")
        self.refresh_button.setEnabled(True)
        self.set_status(tr("board.cancelled"), error=False)

    def set_error(self, message: str) -> None:
        self._busy = False
        self.progress_bar.setVisible(False)
        self.cancel_button.setVisible(False)
        self.progress_label.setText("")
        self.refresh_button.setEnabled(True)
        self.set_status(message, error=True)

    def set_status(self, message: str, *, error: bool = False) -> None:
        self._status_text = message
        self._status_error = bool(error)
        self.status_label.setText(message)
        self.status_label.setVisible(bool(message))
        set_label_color(
            self.status_label,
            M3["error"] if error else M3["on_surface_variant"],
        )

    def set_data(self, data: dict[str, Any], session: dict[str, Any] | None = None) -> None:
        self._data = dict(data)
        self._session = dict(session or {})
        self._busy = False
        self.progress_bar.setVisible(False)
        self.cancel_button.setVisible(False)
        self.progress_label.setText("")
        self.refresh_button.setEnabled(True)
        self.set_status("")
        self._render()

    # ── rendering ─────────────────────────────────────────────────────────
    def _emit_page(self, delta: int) -> None:
        if self._busy or not self._data:
            return
        target = max(1, self.page + delta)
        if target == self.page:
            return
        self.page_requested.emit(target)

    def _render(self) -> None:
        data = self._data
        if not data:
            return
        health = str(data.get("health") or "")
        health_text = tr(_HEALTH_KEYS.get(health, "")) if health in _HEALTH_KEYS else health
        cached = bool(data.get("cached"))
        self.subtitle_label.setText(
            f"{data.get('name') or self._workspace_name} · "
            + tr("board.health", status=health_text)
            + " · "
            + tr(
                "board.generated",
                time=format_display_time(data.get("generated_at")),
                cache=tr("board.cached_yes") if cached else tr("board.cached_no"),
            )
        )

        _clear_layout(self._diagnostics_layout)
        diagnostics = data.get("diagnostics") if isinstance(data.get("diagnostics"), list) else []
        diagnostics = [item for item in diagnostics if isinstance(item, dict)]
        self._diagnostic_texts = []
        for item in diagnostics:
            text = localize_diagnostic(item) or str(item.get("message") or item.get("code") or "")
            self._diagnostic_texts.append(text)
            label = make_label(
                text,
                "body_small",
                parent=self._diagnostics_host,
                wrap=True,
            )
            self._diagnostics_layout.addWidget(label)
        self.empty_diagnostics_label.setVisible(not diagnostics)

        coordinator = data.get("coordinator_change") if isinstance(data.get("coordinator_change"), dict) else None
        if coordinator:
            self.coordinator_label.setText(
                tr("board.coordinator", change_id=str(coordinator.get("change_id") or ""))
            )
            tasks = coordinator.get("tasks") if isinstance(coordinator.get("tasks"), dict) else {}
            gates = coordinator.get("gates") if isinstance(coordinator.get("gates"), dict) else None
            self.coordinator_meta_label.setText(
                tr(
                    "board.coordinator_meta",
                    done=int(tasks.get("done") or 0),
                    total=int(tasks.get("total") or 0),
                    approval=str(coordinator.get("approval_status") or "-"),
                    gates=str(gates.get("summary") or tr("board.gates_not_run")) if gates else tr("board.gates_not_run"),
                )
            )
            self.coordinator_meta_label.setVisible(True)
        else:
            self.coordinator_label.setText(tr("board.no_coordinator"))
            self.coordinator_meta_label.setVisible(False)
        pagination = data.get("pagination") if isinstance(data.get("pagination"), dict) else {}
        total_changes = data.get("changes_total")
        if total_changes is None:
            total_changes = pagination.get("total_changes")
        self.changes_total_label.setText(
            tr("board.changes_total", total=int(total_changes or 0))
        )
        page = int(pagination.get("page") or 1)
        page_size = int(pagination.get("page_size") or 50)
        self.page_label.setText(tr("board.page", page=page, size=page_size))
        self.prev_button.setEnabled(page > 1 and not self._busy)
        self.next_button.setEnabled(bool(pagination.get("has_more")) and not self._busy)

        _clear_layout(self._members_layout)
        self._unit_cards = []
        units = data.get("units") if isinstance(data.get("units"), list) else []
        for unit in units:
            if not isinstance(unit, dict):
                continue
            card = BoardUnitCard(unit, self._members_host)
            self._members_layout.addWidget(card)
            self._unit_cards.append(card)

        _clear_layout(self._contracts_layout)
        contracts = data.get("contracts") if isinstance(data.get("contracts"), list) else []
        edges = data.get("contract_edges") if isinstance(data.get("contract_edges"), list) else []
        contract_labels: list[str] = []
        for contract in contracts:
            if not isinstance(contract, dict):
                continue
            consumers = contract.get("consumers") if isinstance(contract.get("consumers"), list) else []
            contract_labels.append(
                tr(
                    "board.contract_line",
                    contract=str(contract.get("contract") or ""),
                    provider=str(contract.get("provider") or "-"),
                    consumers=", ".join(str(item) for item in consumers) or "-",
                )
            )
        for edge in edges:
            if not isinstance(edge, dict):
                continue
            contract_labels.append(
                tr(
                    "board.edge_line",
                    provider=str(edge.get("provider") or "-"),
                    consumer=str(edge.get("consumer") or "-"),
                    contract=str(edge.get("contract") or ""),
                )
            )
        if not contract_labels:
            contract_labels.append(tr("board.no_contracts"))
        self._contract_texts = list(contract_labels)
        for line in contract_labels:
            label = make_label(line, "body_small", parent=self._contracts_host, wrap=True)
            self._contracts_layout.addWidget(label)

        sessions = data.get("sessions") if isinstance(data.get("sessions"), dict) else {}
        session = self._session if self._session else {}
        launchable = bool(session.get("allowed", sessions.get("launchable")))
        if launchable:
            self.session_status_label.setText(tr("board.session_launchable"))
            self.session_status_label.setVisible(True)
        else:
            message = str(session.get("message") or "")
            self.session_status_label.setText(
                f"{tr('board.session_blocked')}: {message}" if message else tr("board.session_blocked")
            )
            self.session_status_label.setVisible(True)
        primary_unit = session.get("primary_unit_id") or sessions.get("primary_unit_id") or "-"
        primary_path = session.get("primary_path") or sessions.get("primary_path") or "-"
        self.session_primary_label.setText(
            tr("board.session_primary", unit=str(primary_unit), path=str(primary_path))
        )
        writable = session.get("writable_units") or sessions.get("writable_units") or []
        self.session_writable_label.setText(
            tr("board.session_writable", units=", ".join(str(item) for item in writable) or "-")
        )
        env = session.get("env") if isinstance(session.get("env"), dict) else {}
        env_keys = list(env.keys()) if env else list(sessions.get("env_keys") or [])
        self.session_env_label.setText(
            tr("board.session_env_keys", keys=", ".join(str(item) for item in env_keys) or "-")
        )
        self.copy_session_button.setEnabled(bool(env or launchable))
        self.copy_session_button.setVisible(True)

    def _copy_session(self) -> None:
        session = self._session
        env = session.get("env") if isinstance(session.get("env"), dict) else {}
        lines = [f"{key}={value}" for key, value in env.items()]
        prompt = str(session.get("prompt") or "")
        if prompt:
            lines.append("")
            lines.append(prompt)
        text = "\n".join(lines).strip()
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None and text:
            clipboard.setText(text)
        self.set_status(tr("board.session_copied"), error=False)

    # ── i18n ──────────────────────────────────────────────────────────────
    def retranslate(self, *_args: object) -> None:
        self.setWindowTitle(tr("board.title"))
        self.heading_label.setText(tr("board.title"))
        self.refresh_button.setToolTip(tr("maintenance.refresh"))
        self.refresh_button.setAccessibleName(tr("maintenance.refresh"))
        self.cancel_button.setText(tr("common.cancel"))
        self.close_button.setText(tr("common.close"))
        self.diagnostics_title.setText(tr("board.diagnostics_title"))
        self.empty_diagnostics_label.setText(tr("board.no_diagnostics"))
        self.plan_title.setText(tr("board.plan_title"))
        self.members_title.setText(tr("board.members_title"))
        self.contracts_title.setText(tr("board.contracts_title"))
        self.session_title.setText(tr("board.session_title"))
        self.prev_button.setText(tr("board.prev"))
        self.next_button.setText(tr("board.next"))
        self.copy_session_button.setText(tr("board.copy_session"))
        if self._busy:
            self.progress_label.setText(tr(self._busy_key))
        if not self._data and self._workspace_name:
            self.subtitle_label.setText(self._workspace_name)
        if self._data:
            self._render()
        else:
            self.empty_diagnostics_label.setText(tr("board.no_diagnostics"))


__all__ = ["WorkspaceBoardDialog"]
