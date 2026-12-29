"""Structured agent runtime: typed drivers, events, permissions and runner."""

from .acp_driver import AcpDriver
from .base import AgentDriver, DriverUnavailable, EventEmitter, PermissionCallback
from .broker import (
    DEFAULT_PERMISSION_POLL_SECONDS,
    DEFAULT_PERMISSION_TIMEOUT_SECONDS,
    DesktopPermissionBroker,
)
from .claude import ClaudeSdkDriver
from .drivers import command_available, driver_for, driver_info
from .models import (
    AgentEvent,
    PermissionDecision,
    PermissionOption,
    PermissionRequest,
    TurnRequest,
    TurnResult,
    default_permission_options,
    permission_decision_allows,
)
from .runner import AgentTurnRunner

__all__ = [
    "AcpDriver",
    "AgentDriver",
    "AgentEvent",
    "AgentTurnRunner",
    "ClaudeSdkDriver",
    "DEFAULT_PERMISSION_POLL_SECONDS",
    "DEFAULT_PERMISSION_TIMEOUT_SECONDS",
    "DesktopPermissionBroker",
    "DriverUnavailable",
    "EventEmitter",
    "PermissionCallback",
    "PermissionDecision",
    "PermissionOption",
    "PermissionRequest",
    "TurnRequest",
    "TurnResult",
    "command_available",
    "default_permission_options",
    "driver_for",
    "driver_info",
    "permission_decision_allows",
]
