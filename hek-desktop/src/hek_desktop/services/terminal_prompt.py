"""Detect when an agent CLI is waiting for user permission/confirmation.

The onboarding wizard runs agent CLIs inside a hidden PTY. Interactive
permission prompts (file edits, shell commands, workspace trust, [y/N], ...)
block the process until answered, so the terminal must be surfaced instead of
leaving the wizard spinning forever.
"""

from __future__ import annotations

import re

_PERMISSION_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"do you want to (?:proceed|allow|make|create|edit|write|run|execute|delete|overwrite|trust|apply)",
        r"would you like to (?:proceed|allow|run|execute|make|approve)",
        r"yes,\s*(?:allow|proceed|and don'?t ask)",
        r"yes,\s*allow (?:once|always|all)",
        r"allow (?:once|always|for this session|all edits|this command|this tool)",
        r"allow this (?:tool|command|action|edit|file|change)",
        r"allow execution of",
        r"approve (?:this|the) (?:command|tool|action|edit|request|plan)",
        r"waiting for (?:your )?(?:confirmation|approval|permission|input)",
        r"(?:permission|approval) (?:required|needed|requested)",
        r"requires? (?:your )?(?:approval|permission|confirmation)",
        r"trust the files in this folder",
        r"press (?:enter|y) to (?:confirm|continue|allow|approve|proceed)",
        r"\[y/n\]|\(y/n\)",
        r"yes, and don'?t ask again",
        r"no, and tell (?:claude|the agent|codex)",
        r"\bpermission\b[^\n]*\b(?:allow|deny|grant)\b",
        r"是否允许|需要你的确认|确认权限|等待确认",
    )
)


_IDLE_HINT_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"shift\+tab to cycle",
        r"accept edits on",
        r"\? for shortcuts",
        r"tab to cycle",
        r"enter to send",
        r"ctrl\+[a-z][^\n]*(?:commands|shortcuts|help)",
    )
)
_IDLE_PROMPT_LINE = re.compile(r"^\s*[>›❯⟩](?:\s.*)?$")
_IDLE_MENU_LINE = re.compile(r"^\s*[>›❯⟩]\s+\d+[.)]")
_WORKING_LINE = re.compile(
    r"\besc to interrupt\b|\bctrl\+c to interrupt\b|\bctrl\+c to cancel\b|\bctrl\+c to stop\b",
    re.IGNORECASE,
)

# How long an idle-looking screen must stay unchanged before the wizard treats
# an interactive agent's turn as finished. A shorter window mistakes startup
# screens or brief pauses for a completed turn and terminates the agent early.
IDLE_CONFIRM_DELAY_MS = 1200


def recent_screen_text(screen_text: str, lines: int = 10) -> str:
    non_empty = [line.strip() for line in (screen_text or "").splitlines() if line.strip()]
    return "\n".join(non_empty[-lines:])


def is_permission_prompt(screen_text: str) -> bool:
    """Return True when the terminal's current screen looks like a yes/no or approval prompt."""
    tail = recent_screen_text(screen_text)
    if not tail:
        return False
    return any(pattern.search(tail) for pattern in _PERMISSION_PATTERNS)


def is_agent_working(screen_text: str) -> bool:
    """Return True when the screen shows an in-progress turn/command indicator."""
    tail = recent_screen_text(screen_text, lines=12)
    if not tail:
        return False
    return bool(_WORKING_LINE.search(tail))


def is_agent_idle_prompt(screen_text: str) -> bool:
    """Return True when an interactive agent finished its turn at an input prompt.

    Claude Code (and similar TUIs) stay alive at their ``>`` input box after
    completing a turn instead of exiting. The wizard uses this signal to run
    ``hek check`` without waiting for the process to terminate.
    """
    if is_permission_prompt(screen_text):
        return False
    lines = [
        line.strip()
        for line in (screen_text or "").splitlines()
        if line.strip()
    ][-12:]
    if not lines:
        return False
    tail = "\n".join(lines)
    if _WORKING_LINE.search(tail):
        return False
    has_hint = any(pattern.search(tail) for pattern in _IDLE_HINT_PATTERNS)
    has_prompt = any(
        _IDLE_PROMPT_LINE.match(line) and not _IDLE_MENU_LINE.match(line)
        for line in lines
    )
    if has_hint and has_prompt:
        return True
    # Fallback for agents without a hint footer: a bare prompt on the last line.
    return bool(re.match(r"^[>›❯⟩]\s*$", lines[-1]))
