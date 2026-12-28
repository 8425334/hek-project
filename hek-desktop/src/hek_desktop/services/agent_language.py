"""Agent working-language preference.

The GUI language (``i18n``) and the language used by coding agents launched
from the Desktop are independent: users may run the UI in English while asking
agents to work in Simplified Chinese, or vice versa. The preference is stored
in ``QSettings`` under ``KEY_AGENT_LANGUAGE`` and injected into every guided
agent prompt (onboarding, upgrade/reinstall).
"""

from __future__ import annotations

from ..i18n import current_language, normalize_language

KEY_AGENT_LANGUAGE = "agent_language"
AGENT_LANGUAGE_AUTO = "auto"
DEFAULT_AGENT_LANGUAGE = AGENT_LANGUAGE_AUTO

# "auto" follows the active GUI language; explicit codes force a language.
AGENT_LANGUAGES: tuple[str, ...] = (AGENT_LANGUAGE_AUTO, "en", "zh-CN")

_INSTRUCTION_NAMES: dict[str, str] = {
    "en": "English",
    "zh-CN": "Simplified Chinese (简体中文)",
}

_state: str = DEFAULT_AGENT_LANGUAGE


def normalize_agent_language(code: str | None) -> str:
    value = str(code or "").strip()
    return value if value in AGENT_LANGUAGES else DEFAULT_AGENT_LANGUAGE


def current_agent_language() -> str:
    return _state


def set_agent_language(code: str | None) -> None:
    global _state
    _state = normalize_agent_language(code)


def normalize_workspace_language(value: object) -> str:
    """Normalize a workspace-level override ('' means inherit global)."""
    normalized = str(value or "").strip()
    return normalized if normalized in AGENT_LANGUAGES else ""


def resolve_agent_language(ui_language: str | None = None) -> str:
    """Return the concrete language code used by agents (global setting)."""
    if _state != AGENT_LANGUAGE_AUTO:
        return _state
    return normalize_language(ui_language or current_language())


def resolve_effective_agent_language(
    workspace_language: str | None = None,
    ui_language: str | None = None,
) -> str:
    """Resolve workspace override first, then fall back to the global setting."""
    override = normalize_workspace_language(workspace_language)
    value = override or _state
    if value == AGENT_LANGUAGE_AUTO:
        return normalize_language(ui_language or current_language())
    return value


def agent_language_instruction(
    ui_language: str | None = None,
    *,
    workspace_language: str | None = None,
) -> str:
    """Prompt fragment instructing the agent which language to interact in."""
    code = resolve_effective_agent_language(workspace_language, ui_language)
    name = _INSTRUCTION_NAMES.get(code) or _INSTRUCTION_NAMES["en"]
    return (
        f"Communication language: {name}. "
        f"Reply and write all user-facing explanations, questions, and summaries in {name}; "
        "keep code, file paths, commands, and identifiers unchanged."
    )


def append_agent_language_instruction(
    prompt: str, *, workspace_language: str | None = None
) -> str:
    """Append the instruction once, replacing any previous language line."""
    lines = [
        line
        for line in (prompt or "").splitlines()
        if not line.startswith("Communication language: ")
    ]
    text = "\n".join(lines).strip()
    instruction = agent_language_instruction(workspace_language=workspace_language)
    if not instruction:
        return text
    return f"{text}\n{instruction}" if text else instruction


__all__ = [
    "AGENT_LANGUAGE_AUTO",
    "AGENT_LANGUAGES",
    "DEFAULT_AGENT_LANGUAGE",
    "KEY_AGENT_LANGUAGE",
    "agent_language_instruction",
    "append_agent_language_instruction",
    "current_agent_language",
    "normalize_agent_language",
    "normalize_workspace_language",
    "resolve_agent_language",
    "resolve_effective_agent_language",
    "set_agent_language",
]
