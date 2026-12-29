"""Driver protocol shared by structured agent runtime adapters."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from typing import Any

from .models import (
    AgentEvent,
    PermissionDecision,
    PermissionRequest,
    TurnRequest,
    TurnResult,
    UserPromptDecision,
    UserPromptRequest,
)

EventEmitter = Callable[[AgentEvent], None]
PermissionCallback = Callable[[PermissionRequest], Awaitable[PermissionDecision]]
UserPromptCallback = Callable[[UserPromptRequest], Awaitable[UserPromptDecision]]


class DriverUnavailable(RuntimeError):
    """The structured driver backend or agent executable is unavailable."""


class AgentDriver(ABC):
    """Adapter that runs one structured agent turn without terminal scraping."""

    id: str = ""

    def available(self) -> bool:
        return True

    def info(self) -> dict[str, Any]:
        return {"driver": self.id, "available": self.available()}

    @abstractmethod
    async def run(
        self,
        request: TurnRequest,
        *,
        emit: EventEmitter,
        request_permission: PermissionCallback,
        request_user_prompt: UserPromptCallback | None = None,
    ) -> TurnResult:
        """Run one turn and return its structured result."""


__all__ = [
    "AgentDriver",
    "DriverUnavailable",
    "EventEmitter",
    "PermissionCallback",
    "UserPromptCallback",
]
