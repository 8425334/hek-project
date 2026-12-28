"""Detect when an agent CLI is waiting for user permission/confirmation.

The onboarding wizard runs agent CLIs inside a hidden PTY. Interactive
permission prompts (file edits, shell commands, workspace trust, [y/N], ...)
block the process until answered, so the terminal must be surfaced instead of
leaving the wizard spinning forever.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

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
_BARE_PROMPT_LINE = re.compile(r"^\s*[>›❯⟩]\s*$")
_IDLE_MENU_LINE = re.compile(r"^\s*[>›❯⟩]\s+\d+[.)]")
# Agent model/turn headers such as opencode's "> build · deepseek-v4.1-flash"
# look like a prompt line but are output, not an idle input box.
_AGENT_HEADER_LINE = re.compile(r"^\s*[>›❯⟩]\s+\S[^\n]*\s+·\s+")
_WORKING_LINE = re.compile(
    r"\besc to interrupt\b|\bctrl\+c to interrupt\b|\bctrl\+c to cancel\b|\bctrl\+c to stop\b",
    re.IGNORECASE,
)

# How long an idle-looking screen must stay unchanged before the wizard treats
# an interactive agent's turn as finished. A shorter window mistakes startup
# screens or brief pauses for a completed turn and terminates the agent early.
IDLE_CONFIRM_DELAY_MS = 1200


_FRAME_CHARS = " \t│┃║|┌┐└┘╭╮╰╯─━═"
_SELECTED_MARKERS = frozenset("›❯>●◉▸▹»→")
_MENU_OPTION_RE = re.compile(
    r"^(?P<marker>[›❯>●○◉◆◇▸▹•‣»→]?)\s*(?P<num>\d{1,2})\s*[.)]\s+(?P<rest>\S.*)$"
)
_YES_NO_OPTION_RE = re.compile(
    r"^(?P<marker>[›❯>●○◉◆◇▸▹•‣»→]?)\s*"
    r"(?P<label>(?:yes|no)(?:\s*,.*|\s*\([^)]*\)|))\s*$",
    re.IGNORECASE,
)
_KEY_HINT_RE = re.compile(r"\((y|n|esc|enter|return)\)", re.IGNORECASE)
_KEYBOARD_SUFFIX_RE = re.compile(r"\s*\((?:esc|enter|return)\)\s*$", re.IGNORECASE)
_FIELD_HINT_RE = re.compile(r"^(?:Field|Question)\s+\d+\s*/\s*\d+\s*$", re.IGNORECASE)
_PROMPT_HINT_RE = re.compile(
    r"enter to submit|esc to cancel|press (?:enter|y|n) to|\(y/n\)|\[y/n\]|"
    r"↑/↓|↑↓|use arrows|select (?:one|an option)|enter to (?:confirm|continue|select)",
    re.IGNORECASE,
)
_PERMISSION_KEYWORD_RE = re.compile(
    r"\b(?:allow|approve|approval|permission|confirm|proceed|continue|trust|execute|"
    r"run tool|run command|overwrite|delete|edit|write|apply|deny|reject|cancel|"
    r"grant|authorize|authorise)\b|是否允许|需要你的确认|确认权限|等待确认|允许",
    re.IGNORECASE,
)
_PERMISSION_OPTION_RE = re.compile(
    r"\b(?:yes|no|allow|deny|approve|reject|cancel|proceed|confirm|trust|"
    r"grant|authorize|authorise|accept|decline|abort)\b|允许|拒绝|取消|确认",
    re.IGNORECASE,
)
_INLINE_YES_NO_RE = re.compile(r"(?:\[|\()\s*y\s*/\s*n\s*(?:\]|\))", re.IGNORECASE)
_ANSI_UP = "\x1b[A"
_ANSI_DOWN = "\x1b[B"
_ANSI_ENTER = "\r"


@dataclass(frozen=True)
class TerminalPromptOption:
    """One selectable choice rendered by an interactive agent CLI."""

    id: str
    label: str
    description: str = ""
    selected: bool = False
    input_text: str = ""
    label_key: str = ""


@dataclass(frozen=True)
class TerminalPrompt:
    """Structured view of an interactive prompt currently on the agent PTY."""

    question: str
    options: tuple[TerminalPromptOption, ...]
    signature: str
    agent: str = ""
    field_hint: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "question": self.question,
            "options": [
                {
                    "id": option.id,
                    "label": option.label,
                    "description": option.description,
                    "selected": option.selected,
                    "input_text": option.input_text,
                    "label_key": option.label_key,
                }
                for option in self.options
            ],
            "signature": self.signature,
            "agent": self.agent,
            "field_hint": self.field_hint,
        }


def _clean_prompt_line(raw: str) -> str:
    """Strip terminal frame/box-drawing glyphs around a prompt line."""
    line = str(raw or "").replace("\r", "")
    line = line.strip().strip(_FRAME_CHARS)
    return line.strip()


def _menu_input(selected_index: int, target_index: int) -> str:
    delta = target_index - selected_index
    if delta > 0:
        return _ANSI_DOWN * delta + _ANSI_ENTER
    if delta < 0:
        return _ANSI_UP * (-delta) + _ANSI_ENTER
    return _ANSI_ENTER


def _split_option_rest(rest: str) -> tuple[str, str]:
    parts = re.split(r"\s{2,}", rest.strip(), maxsplit=1)
    label = parts[0].strip() if parts else rest.strip()
    description = parts[1].strip() if len(parts) > 1 else ""
    return label, description


def _clean_option_label(label: str) -> str:
    return _KEYBOARD_SUFFIX_RE.sub("", str(label or "").strip()).strip()


def _prompt_question(context: list[str]) -> str:
    for line in reversed(context):
        if _FIELD_HINT_RE.match(line):
            continue
        if "?" in line or "？" in line:
            return line
    for line in reversed(context):
        if _FIELD_HINT_RE.match(line):
            continue
        if line:
            return line
    return ""


def _parse_numbered_menu(
    lines: list[str], agent: str
) -> TerminalPrompt | None:
    if not lines:
        return None
    window = lines[-30:]
    matches: list[tuple[int, re.Match[str]]] = []
    for index, line in enumerate(window):
        match = _MENU_OPTION_RE.match(line)
        if match:
            matches.append((index, match))
    if not matches:
        return None
    last_index, last_match = matches[-1]
    # A pending prompt stays near the bottom of the viewport; old numbered
    # output higher up must not be treated as an active menu.
    if len(window) - 1 - last_index > 4:
        return None
    by_number: dict[int, tuple[int, re.Match[str]]] = {}
    for item in matches:
        number = int(item[1].group("num"))
        existing = by_number.get(number)
        if existing is None or item[0] > existing[0]:
            by_number[number] = item
    chain: list[tuple[int, int, re.Match[str]]] = []
    expected = int(last_match.group("num"))
    previous_index = last_index + 1
    while expected >= 1:
        found = by_number.get(expected)
        if found is None:
            break
        found_index, found_match = found
        if previous_index - found_index > 5:
            break
        chain.append((found_index, expected, found_match))
        previous_index = found_index
        expected -= 1
    if not chain:
        return None
    chain.sort(key=lambda item: item[0])
    first_index = chain[0][0]
    last_chain_index = chain[-1][0]
    footer = [
        line
        for line in window[last_chain_index + 1 : last_chain_index + 1 + 4]
        if line
    ]
    context = [line for line in window[max(0, first_index - 12) : first_index] if line]
    labels_raw: list[str] = []
    descriptions: list[str] = []
    for position, (option_index, _number, match) in enumerate(chain):
        label, description = _split_option_rest(match.group("rest"))
        next_index = (
            chain[position + 1][0] if position + 1 < len(chain) else len(window)
        )
        continuation: list[str] = []
        for line in window[option_index + 1 : next_index]:
            if not line:
                continue
            if _PROMPT_HINT_RE.search(line) or _FIELD_HINT_RE.match(line):
                continue
            continuation.append(line)
        if continuation:
            extra = " ".join(continuation).strip()
            description = f"{description} {extra}".strip() if description else extra
        labels_raw.append(label)
        descriptions.append(description)
    combined = " ".join(context + footer + labels_raw)
    has_question = any("?" in line or "？" in line for line in context)
    has_hint = any(_PROMPT_HINT_RE.search(line) for line in context + footer)
    has_keyword = bool(_PERMISSION_KEYWORD_RE.search(combined))
    option_permissionish = any(
        _PERMISSION_OPTION_RE.search(label) for label in labels_raw
    )
    if not option_permissionish or not (has_question or has_hint or has_keyword):
        return None
    selected_index = 0
    markers: list[str] = [match.group("marker") or "" for _i, _n, match in chain]
    for index, marker in enumerate(markers):
        if marker and marker in _SELECTED_MARKERS:
            selected_index = index
            break
    question = _prompt_question(context)
    field_hint = ""
    for line in context:
        if _FIELD_HINT_RE.match(line):
            field_hint = line
    options: list[TerminalPromptOption] = []
    for index, ((_option_index, number, _match), label, description) in enumerate(
        zip(chain, labels_raw, descriptions)
    ):
        clean_label = _clean_option_label(label)
        options.append(
            TerminalPromptOption(
                id=f"option_{number}",
                label=clean_label or label,
                description=description,
                selected=index == selected_index,
                input_text=_menu_input(selected_index, index),
            )
        )
    signature = "menu|" + "|".join(
        [agent, field_hint, question, *[option.label for option in options]]
    )
    return TerminalPrompt(
        question=question,
        options=tuple(options),
        signature=signature,
        agent=agent,
        field_hint=field_hint,
    )


def _yes_no_option_input(
    label: str,
    marker: str,
    selected_index: int,
    target_index: int,
    *,
    has_any_marker: bool,
) -> str:
    hint_match = _KEY_HINT_RE.search(label)
    hint = (hint_match.group(1).lower() if hint_match else "")
    if has_any_marker or not hint:
        return _menu_input(selected_index, target_index)
    if hint == "y" and label.lower().startswith("yes"):
        return "y"
    if hint == "n":
        return "n"
    if hint == "esc":
        return "\x1b"
    if hint == "enter" or hint == "return":
        return _ANSI_ENTER
    return _menu_input(selected_index, target_index)


def _parse_yes_no_menu(lines: list[str], agent: str) -> TerminalPrompt | None:
    if not lines:
        return None
    window = lines[-14:]
    matches: list[tuple[int, str, str]] = []
    for index, line in enumerate(window):
        match = _YES_NO_OPTION_RE.match(line)
        if match:
            matches.append(
                (index, match.group("marker") or "", match.group("label").strip())
            )
    if len(matches) < 2:
        return None
    last_index = matches[-1][0]
    if len(window) - 1 - last_index > 3:
        return None
    # Keep only the trailing contiguous yes/no block.
    block: list[tuple[int, str, str]] = [matches[-1]]
    for item in reversed(matches[:-1]):
        if block[0][0] - item[0] <= 3:
            block.append(item)
        else:
            break
    block.reverse()
    labels = [item[2] for item in block]
    has_yes = any(label.lower().startswith("yes") for label in labels)
    has_no = any(label.lower().startswith("no") for label in labels)
    if not (has_yes and has_no):
        return None
    first_index = block[0][0]
    context = [line for line in window[max(0, first_index - 10) : first_index] if line]
    combined = " ".join(context + labels)
    has_question = any("?" in line or "？" in line for line in context)
    has_hint = any(_KEY_HINT_RE.search(label) for label in labels) or any(
        _PROMPT_HINT_RE.search(line) for line in context
    )
    has_keyword = bool(_PERMISSION_KEYWORD_RE.search(combined))
    if not (has_question or has_hint or has_keyword):
        return None
    has_any_marker = any(marker in _SELECTED_MARKERS for _i, marker, _l in block)
    selected_index = 0
    for index, (_i, marker, _label) in enumerate(block):
        if marker and marker in _SELECTED_MARKERS:
            selected_index = index
            break
    question = _prompt_question(context)
    field_hint = next((line for line in context if _FIELD_HINT_RE.match(line)), "")
    options: list[TerminalPromptOption] = []
    for index, (_i, marker, label) in enumerate(block):
        clean_label = _clean_option_label(label)
        options.append(
            TerminalPromptOption(
                id=f"option_{index + 1}",
                label=clean_label or label,
                selected=index == selected_index,
                input_text=_yes_no_option_input(
                    label,
                    marker,
                    selected_index,
                    index,
                    has_any_marker=has_any_marker,
                ),
            )
        )
    signature = "yesno|" + "|".join(
        [agent, field_hint, question, *[option.label for option in options]]
    )
    return TerminalPrompt(
        question=question,
        options=tuple(options),
        signature=signature,
        agent=agent,
        field_hint=field_hint,
    )


def _parse_inline_yes_no(lines: list[str], agent: str) -> TerminalPrompt | None:
    for line in reversed(lines[-8:]):
        if not _INLINE_YES_NO_RE.search(line):
            continue
        if "?" not in line and "？" not in line and not _PERMISSION_KEYWORD_RE.search(line):
            continue
        options = (
            TerminalPromptOption(
                id="option_yes",
                label="",
                selected=True,
                input_text="y\r",
                label_key="agent_prompt.yes",
            ),
            TerminalPromptOption(
                id="option_no",
                label="",
                input_text="n\r",
                label_key="agent_prompt.no",
            ),
        )
        signature = "inline_yesno|" + "|".join([agent, line])
        return TerminalPrompt(
            question=line,
            options=options,
            signature=signature,
            agent=agent,
        )
    return None


def parse_terminal_prompt(screen_text: str, *, agent: str = "") -> TerminalPrompt | None:
    """Parse the active interactive selection prompt from terminal screen text.

    Supports numbered menus (OpenCode, Claude Code, Gemini CLI, ...), yes/no
    menus (Codex, ...) and inline ``[y/n]`` prompts. Returns ``None`` when the
    screen does not end with a recognised interactive prompt.
    """
    raw_lines = str(screen_text or "").replace("\r", "\n").splitlines()
    lines = [_clean_prompt_line(line) for line in raw_lines]
    lines = [line for line in lines if line]
    if not lines:
        return None
    for parser in (_parse_numbered_menu, _parse_yes_no_menu, _parse_inline_yes_no):
        parsed = parser(lines, agent)
        if parsed is not None:
            return parsed
    return None


def recent_screen_text(screen_text: str, lines: int = 10) -> str:
    non_empty = [line.strip() for line in (screen_text or "").splitlines() if line.strip()]
    return "\n".join(non_empty[-lines:])


def is_permission_prompt(screen_text: str) -> bool:
    """Return True when the terminal's current screen looks like a yes/no or approval prompt."""
    tail = recent_screen_text(screen_text)
    if not tail:
        return False
    if any(pattern.search(tail) for pattern in _PERMISSION_PATTERNS):
        return True
    return parse_terminal_prompt(screen_text) is not None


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
    # Only a bare prompt (an empty input box) near the bottom can be idle.
    # Output lines such as "> build · model" are agent headers, not prompts.
    prompt_index: int | None = None
    for index in range(len(lines) - 1, max(-1, len(lines) - 6), -1):
        line = lines[index]
        if (
            _BARE_PROMPT_LINE.match(line)
            and not _IDLE_MENU_LINE.match(line)
            and not _AGENT_HEADER_LINE.match(line)
        ):
            prompt_index = index
            break
    if prompt_index is None:
        return False
    has_hint = any(pattern.search(tail) for pattern in _IDLE_HINT_PATTERNS)
    if has_hint:
        return True
    # Fallback for agents without a hint footer: bare prompt on the last line.
    return prompt_index == len(lines) - 1
