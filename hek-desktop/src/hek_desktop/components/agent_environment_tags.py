"""Bottom-right compact AGENT environment tags (Claude Code, Codex, ...)."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtWidgets import QHBoxLayout, QWidget

from ..async_task import AsyncTaskSignals, submit
from ..i18n import language_manager
from ..services.environment_service import (
    OPTIONAL_AGENT_TOOLS,
    REQUIRED_RUNTIME_KEYS,
    ToolInfo,
    probe_agents,
)
from .tag import LoadingTag, ToolTag, clear_layout, tag_text

class AgentEnvironmentTags(QWidget):
    """Compact AGENT environment tags shown at the bottom-right of the home page."""

    def __init__(
        self,
        parent: QWidget | None = None,
        agent_probe: Callable[[], list[ToolInfo]] | None = None,
    ) -> None:
        super().__init__(parent)
        self._probe = agent_probe or probe_agents
        self._refresh_seq = 0
        self._detecting = False
        self._agents: list[ToolInfo] = []
        self._tag_labels: list[QWidget] = []

        self._signals = AsyncTaskSignals(self)
        self._signals.finished.connect(self._on_finished)
        self._signals.failed.connect(self._on_failed)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self._tags_host = QWidget(self)
        self._tags_layout = QHBoxLayout(self._tags_host)
        self._tags_layout.setContentsMargins(0, 0, 0, 0)
        self._tags_layout.setSpacing(6)
        layout.addWidget(self._tags_host)

        language_manager.language_changed.connect(self.retranslate)
        self.refresh()

    # ── public state ──────────────────────────────────────────────────────
    @property
    def detecting(self) -> bool:
        return self._detecting

    @property
    def tools(self) -> list[ToolInfo]:
        return list(self._agents)

    @property
    def tag_labels(self) -> list[QWidget]:
        return list(self._tag_labels)

    @property
    def tags(self) -> list[str]:
        texts: list[str] = []
        for index in range(self._tags_layout.count()):
            widget = self._tags_layout.itemAt(index).widget()
            if widget is not None:
                text = tag_text(widget)
                if text:
                    texts.append(text)
        return texts

    @property
    def tag_widgets(self) -> list[QWidget]:
        widgets: list[QWidget] = []
        for index in range(self._tags_layout.count()):
            widget = self._tags_layout.itemAt(index).widget()
            if widget is not None:
                widgets.append(widget)
        return widgets

    # ── actions / results ─────────────────────────────────────────────────
    def refresh(self) -> None:
        self._refresh_seq += 1
        seq = self._refresh_seq
        self._detecting = True
        clear_layout(self._tags_layout)
        self._tag_labels = []
        for key, name, _command in OPTIONAL_AGENT_TOOLS:
            self._tags_layout.addWidget(LoadingTag(key, name, self._tags_host))
        self._tags_host.setVisible(True)
        submit(seq, self._probe, self._signals)

    def cancel(self) -> None:
        self._refresh_seq += 1
        self._detecting = False

    def _on_finished(self, seq: int, payload: object) -> None:
        if seq != self._refresh_seq:
            return
        self._detecting = False
        self._agents = [
            tool
            for tool in (list(payload) if isinstance(payload, list) else [])
            if tool.key not in REQUIRED_RUNTIME_KEYS and tool.version
        ]
        clear_layout(self._tags_layout)
        self._tag_labels = []
        for tool in self._agents:
            tooltip = f"{tool.name} {tool.version}"
            if tool.path:
                tooltip = f"{tooltip}\n{tool.path}"
            tag = ToolTag(
                tool.key,
                tool.name,
                str(tool.version),
                self._tags_host,
                tooltip=tooltip,
            )
            self._tags_layout.addWidget(tag)
            self._tag_labels.append(tag)
        self._tags_host.setVisible(bool(self._agents))

    def _on_failed(self, seq: int, _error: object) -> None:
        if seq != self._refresh_seq:
            return
        self._detecting = False
        clear_layout(self._tags_layout)
        self._agents = []
        self._tag_labels = []
        self._tags_host.setVisible(False)

    def retranslate(self, *_args: object) -> None:
        """Agent tags contain only product names and versions (no translatable text)."""
