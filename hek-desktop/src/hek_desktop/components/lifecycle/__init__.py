"""Agent chat components (dock, prompt dialog and terminal dialog)."""

from .agent_dock import AgentDock
from .agent_prompt_dialog import AgentPromptDialog
from .agent_terminal_dialog import AgentTerminalDialog

__all__ = [
    "AgentDock",
    "AgentPromptDialog",
    "AgentTerminalDialog",
]
