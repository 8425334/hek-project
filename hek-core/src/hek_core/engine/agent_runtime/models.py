"""Typed models for the structured HEK agent runtime.

These models replace terminal screen scraping with explicit protocol objects:
drivers emit structured events, ask the Desktop for tool permissions through
typed requests, and return a typed turn result.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class PermissionOption(BaseModel):
    """One selectable outcome of a tool permission request."""

    id: str
    label: str
    description: str = ""
    kind: str = ""  # allow_once | allow_always | reject_once | reject_always


class PermissionRequest(BaseModel):
    """Structured tool permission request originating from an agent driver."""

    tool_name: str = ""
    title: str = ""
    message: str = ""
    input: dict[str, Any] = Field(default_factory=dict)
    options: list[PermissionOption] = Field(default_factory=list)
    agent: str = ""


class PermissionDecision(BaseModel):
    """Decision returned to a driver for one permission request."""

    option_id: str = "deny"
    allowed: bool = False
    message: str = ""


class PromptOption(BaseModel):
    """One selectable option of a structured user prompt."""

    id: str
    label: str
    description: str = ""
    default: bool = False


class PromptField(BaseModel):
    """One field of a structured form prompt (ACP elicitation form schema)."""

    id: str
    type: str = "text"  # text | textarea | boolean | single | multi | integer | number
    label: str = ""
    description: str = ""
    required: bool = False
    options: list[PromptOption] = Field(default_factory=list)
    default: Any = None
    placeholder: str = ""
    min_value: float | None = None
    max_value: float | None = None
    min_length: int | None = None
    max_length: int | None = None
    min_selected: int = 0
    max_selected: int = 0


class UserPromptRequest(BaseModel):
    """Structured user question originating from an agent driver."""

    kind: str = "confirm"  # confirm | single | multi | text | form
    title: str = ""
    message: str = ""
    options: list[PromptOption] = Field(default_factory=list)
    min_selected: int = 0
    max_selected: int = 0
    fields: list[PromptField] = Field(default_factory=list)
    placeholder: str = ""
    default: str = ""
    max_length: int = 4000
    timeout_seconds: int = 600
    agent: str = ""


class UserPromptDecision(BaseModel):
    """Answer returned to a driver for one structured user prompt."""

    status: str = "answered"  # answered | cancelled | expired | failed
    result: dict[str, Any] = Field(default_factory=dict)
    error: str = ""


class AgentEvent(BaseModel):
    """One structured event emitted while an agent turn is running."""

    type: str  # message | tool | status | error | result
    text: str = ""
    name: str = ""
    data: dict[str, Any] = Field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump()


class TurnRequest(BaseModel):
    """Inputs for one structured agent turn."""

    root: str
    agent_id: str
    prompt: str
    session_id: str = ""
    session_env: dict[str, str] = Field(default_factory=dict)
    resume_session: str = ""
    model: str = ""
    permission_mode: str = "approve-reads"


class TurnResult(BaseModel):
    """Final outcome of one structured agent turn."""

    text: str = ""
    is_error: bool = False
    error: str = ""
    session_id: str = ""
    stop_reason: str = ""


def default_permission_options(*, allow_always: bool = True) -> list[PermissionOption]:
    """Return the standard Desktop permission choices."""

    options = [
        PermissionOption(
            id="allow_once",
            label="Allow once",
            description="Run this tool call once.",
            kind="allow_once",
        )
    ]
    if allow_always:
        options.append(
            PermissionOption(
                id="allow_always",
                label="Always allow",
                description="Allow this tool for the rest of the session.",
                kind="allow_always",
            )
        )
    options.append(
        PermissionOption(
            id="deny",
            label="Deny",
            description="Block this tool call.",
            kind="reject_once",
        )
    )
    return options


AGENT_PERMISSION_MODES = ("approve-all", "approve-reads", "deny-all")


def normalize_permission_mode(value: Any) -> str:
    """Normalize an acpx-compatible agent permission mode."""

    text = str(value or "").strip().lower().replace("_", "-")
    if text.startswith("--"):
        text = text[2:]
    if text in AGENT_PERMISSION_MODES:
        return text
    return "approve-reads"


def permission_decision_allows(option_id: str, options: list[PermissionOption]) -> bool:
    """Return whether a selected option id represents an allow decision."""

    option = next((item for item in options if item.id == option_id), None)
    if option is not None:
        if option.kind:
            return option.kind.startswith("allow")
        if option.id in ("allow_once", "allow_always", "allow", "approve"):
            return True
        if option.id in ("deny", "reject", "cancel", "reject_once", "reject_always"):
            return False
    return option_id in ("allow_once", "allow_always", "allow", "approve")


__all__ = [
    "AGENT_PERMISSION_MODES",
    "AgentEvent",
    "PermissionDecision",
    "PermissionOption",
    "PermissionRequest",
    "PromptField",
    "PromptOption",
    "TurnRequest",
    "TurnResult",
    "UserPromptDecision",
    "UserPromptRequest",
    "default_permission_options",
    "normalize_permission_mode",
    "permission_decision_allows",
]
