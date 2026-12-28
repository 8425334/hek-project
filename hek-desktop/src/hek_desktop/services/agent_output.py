"""Extract the final agent reply from rendered terminal transcript text.

Agent CLIs (OpenCode, Claude Code, Codex, ...) run inside a PTY and their final
answer arrives as rendered screen text mixed with TUI chrome (prompt boxes,
key hints, tool call lines, status spinners). The agent collaboration feed
needs a clean assistant message, so this module strips that chrome and keeps
the trailing answer block.
"""

from __future__ import annotations

import re

_FRAME_CHARS = " \t│┃║"
_BORDER_RE = re.compile(r"^[─━═╭╮╰╯┌┐└┘┬┴├┤┼\s]+$")
_BARE_PROMPT_RE = re.compile(r"^[>›❯⟩]\s*$")
_AGENT_HEADER_RE = re.compile(r"^[>›❯⟩]\s+\S[^\n]*\s+·\s+")
_MENU_OPTION_RE = re.compile(r"^[›❯>●○◉◆◇▸▹•‣»→]\s*\d{1,2}\s*[.)]\s+")
_FIELD_HINT_RE = re.compile(r"^(?:Field|Question)\s+\d+\s*/\s*\d+\s*$", re.IGNORECASE)
_HINT_RE = re.compile(
    r"shift\+tab|accept edits|\?\s*for shortcuts|tab to cycle|enter to send|"
    r"esc to interrupt|ctrl\+c (?:to|again)|enter to submit|esc to cancel|"
    r"\(y/n\)|\[y/n\]|↑/↓|press (?:enter|y|n) to|awaiting (?:input|confirmation)|"
    r"waiting for (?:your )?(?:confirmation|approval|input)",
    re.IGNORECASE,
)
_SPINNER_LINE_RE = re.compile(r"^[✻✽✳✢⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏]\s+")
_STATUS_LINE_RE = re.compile(
    r"^(?:Thinking|Working|Running|Cooked|Baked|Brewed|Sautéed|Churned|"
    r"Worked for|Done in|Took|用时|正在)\b",
    re.IGNORECASE,
)
_STATUS_DETAIL_RE = re.compile(
    r"(?:…|\.\.\.|for\s+\d|\d+(?:\.\d+)?\s*(?:ms|s)\b|\(\d)", re.IGNORECASE
)
_TOOL_LINE_RE = re.compile(
    r"^(?:[●▸▹▶•]\s*)?(?:Calling\b|Read\b|Bash\b|Write\b|Edit\b|MultiEdit\b|"
    r"NotebookEdit\b|Glob\b|Grep\b|LS\b|WebFetch\b|WebSearch\b|TodoWrite\b|"
    r"Task\b|Skill\b|MCP\b|Ran\b|Executed\b|Working\b|Explored\b|"
    r"Listed\b|Searched\b|Tool\b)",
)
_TOOL_PREFIX_RE = re.compile(r"^[●▸▹▶•]")
_TOOL_OUTPUT_RE = re.compile(r"^[⎿└├]")
_PROMPT_ECHO_RE = re.compile(r"^(?:\[HEK requirement\b|User request:)")
_ASSISTANT_BULLET_RE = re.compile(r"^●\s+")


def _clean_line(raw: str) -> str:
    line = str(raw or "").replace("\r", "").replace("\t", "    ")
    line = line.rstrip()
    stripped = line.strip()
    if not stripped:
        return ""
    if _BORDER_RE.match(stripped):
        return ""
    if stripped.startswith("│") or stripped.startswith("┃"):
        stripped = stripped[1:].lstrip()
    if stripped.endswith(("│", "┃")):
        stripped = stripped[:-1].rstrip()
    stripped = stripped.strip(_FRAME_CHARS)
    if not stripped or _BORDER_RE.match(stripped):
        return ""
    return stripped


def _is_chrome_line(line: str) -> bool:
    if not line:
        return False
    if _BARE_PROMPT_RE.match(line):
        return True
    if _AGENT_HEADER_RE.match(line):
        return True
    if _HINT_RE.search(line):
        return True
    if _FIELD_HINT_RE.match(line):
        return True
    if _SPINNER_LINE_RE.match(line):
        return True
    if (
        _STATUS_LINE_RE.match(line)
        and len(line) <= 80
        and _STATUS_DETAIL_RE.search(line)
    ):
        return True
    if line in ("┃", "│", "╰─", "╭─"):
        return True
    return False


def _is_boundary_line(line: str) -> bool:
    if not line:
        return False
    if _MENU_OPTION_RE.match(line):
        return True
    if _TOOL_OUTPUT_RE.match(line):
        return True
    if _PROMPT_ECHO_RE.match(line):
        return True
    if _TOOL_LINE_RE.match(line) and _TOOL_PREFIX_RE.match(line):
        return True
    if line.startswith(("▸ Calling", "Calling ")):
        return True
    return False


def extract_final_answer(transcript: str, *, max_lines: int = 120) -> str:
    """Return the last clean assistant answer block from terminal transcript."""
    lines = [_clean_line(line) for line in str(transcript or "").splitlines()]
    collected: list[str] = []
    started = False
    for line in reversed(lines):
        if not started:
            if not line or _is_chrome_line(line):
                continue
            if _is_boundary_line(line):
                break
            started = True
            collected.append(line)
            continue
        if _is_boundary_line(line) or _is_chrome_line(line):
            break
        collected.append(line)
        if len(collected) >= max_lines:
            break
    collected.reverse()
    while collected and not collected[0]:
        collected.pop(0)
    while collected and not collected[-1]:
        collected.pop()
    cleaned: list[str] = []
    for line in collected:
        cleaned.append(_ASSISTANT_BULLET_RE.sub("", line))
    # Collapse runs of blank lines but keep paragraph breaks.
    result: list[str] = []
    for line in cleaned:
        if not line and result and not result[-1]:
            continue
        result.append(line)
    return "\n".join(result).strip()


__all__ = ["extract_final_answer"]
