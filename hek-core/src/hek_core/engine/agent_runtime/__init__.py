"""Structured agent runtime: typed drivers, events, permissions and runner."""

from .acp_driver import AcpDriver
from .base import AgentDriver, DriverUnavailable, EventEmitter, PermissionCallback
from .broker import (
    DEFAULT_PERMISSION_POLL_SECONDS,
    DEFAULT_PERMISSION_TIMEOUT_SECONDS,
    DEFAULT_PROMPT_TIMEOUT_SECONDS,
    DesktopPermissionBroker,
    DesktopUserPromptBroker,
)
from .claude import ClaudeSdkDriver
from .drivers import command_available, driver_for, driver_info
from .models import (
    AGENT_PERMISSION_MODES,
    AgentEvent,
    PermissionDecision,
    PermissionOption,
    PermissionRequest,
    PromptField,
    PromptOption,
    TurnRequest,
    TurnResult,
    UserPromptDecision,
    UserPromptRequest,
    default_permission_options,
    normalize_permission_mode,
    permission_decision_allows,
)
from .runner import AgentTurnRunner

__all__ = [
    "AGENT_PERMISSION_MODES",
    "AcpDriver",
    "AgentDriver",
    "AgentEvent",
    "AgentTurnRunner",
    "ClaudeSdkDriver",
    "DEFAULT_PERMISSION_POLL_SECONDS",
    "DEFAULT_PERMISSION_TIMEOUT_SECONDS",
    "DEFAULT_PROMPT_TIMEOUT_SECONDS",
    "DesktopPermissionBroker",
    "DesktopUserPromptBroker",
    "DriverUnavailable",
    "EventEmitter",
    "PermissionCallback",
    "PermissionDecision",
    "PermissionOption",
    "PermissionRequest",
    "PromptField",
    "PromptOption",
    "TurnRequest",
    "TurnResult",
    "UserPromptDecision",
    "UserPromptRequest",
    "command_available",
    "default_permission_options",
    "driver_for",
    "driver_info",
    "normalize_permission_mode",
    "permission_decision_allows",
]
