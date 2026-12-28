"""Dependency-free YAML subset parser/serializer.

HEK Core must stay zero third-party dependency. Project facts (identity.yaml,
gates.yaml, approval.yaml, agent-policy.yaml, gate manifests) use a simple
YAML subset: nested mappings/lists, flow collections, quoted/plain scalars,
comments and block scalars. This module implements that subset deterministically.
"""

from __future__ import annotations

import json
import re
from typing import Any


class YamlError(ValueError):
    """Raised when YAML content cannot be parsed by the supported subset."""


_INT_RE = re.compile(r"^-?(?:0|[1-9][0-9]*)$")
_FLOAT_RE = re.compile(r"^-?(?:0|[1-9][0-9]*)\.[0-9]+(?:[eE][-+]?[0-9]+)?$")
_BOOL_TRUE = {"true", "True", "TRUE"}
_BOOL_FALSE = {"false", "False", "FALSE"}
_NULL = {"null", "Null", "NULL", "~", ""}


def _strip_comment(line: str) -> str:
    in_single = False
    in_double = False
    escaped = False
    for index, char in enumerate(line):
        if in_double:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_double = False
            continue
        if in_single:
            if char == "'":
                # YAML single quote escape is ''
                if index + 1 < len(line) and line[index + 1] == "'":
                    continue
                in_single = False
            continue
        if char == '"':
            in_double = True
        elif char == "'":
            in_single = True
        elif char == "#" and (index == 0 or line[index - 1] in " \t"):
            return line[:index]
    return line


def _split_top_level(text: str, separators: str = ",") -> list[str]:
    parts: list[str] = []
    depth = 0
    in_single = False
    in_double = False
    escaped = False
    current: list[str] = []
    for char in text:
        if in_double:
            current.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_double = False
            continue
        if in_single:
            current.append(char)
            if char == "'":
                in_single = False
            continue
        if char == '"':
            in_double = True
            current.append(char)
        elif char == "'":
            in_single = True
            current.append(char)
        elif char in "[{":
            depth += 1
            current.append(char)
        elif char in "]}":
            depth -= 1
            current.append(char)
        elif char in separators and depth == 0:
            parts.append("".join(current).strip())
            current = []
        else:
            current.append(char)
    tail = "".join(current).strip()
    if tail:
        parts.append(tail)
    return parts


def _split_key_value(text: str) -> tuple[str, str] | None:
    depth = 0
    in_single = False
    in_double = False
    escaped = False
    for index, char in enumerate(text):
        if in_double:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_double = False
            continue
        if in_single:
            if char == "'":
                in_single = False
            continue
        if char == '"':
            in_double = True
        elif char == "'":
            in_single = True
        elif char in "[{":
            depth += 1
        elif char in "]}":
            depth -= 1
        elif char == ":" and depth == 0:
            if index + 1 == len(text) or text[index + 1] in " \t":
                key = text[:index].strip()
                if not key:
                    return None
                if (key.startswith('"') and key.endswith('"')) or (key.startswith("'") and key.endswith("'")):
                    key = str(_parse_scalar(key))
                return key, text[index + 1 :].strip()
    return None


def _parse_flow_list(text: str) -> list[Any]:
    inner = text[1:-1].strip()
    if not inner:
        return []
    return [_parse_scalar(part) for part in _split_top_level(inner)]


def _parse_flow_map(text: str) -> dict[str, Any]:
    inner = text[1:-1].strip()
    result: dict[str, Any] = {}
    if not inner:
        return result
    for part in _split_top_level(inner):
        split = _split_key_value(part)
        if split is None:
            # flow map with no space after colon: a:1
            if ":" not in part:
                raise YamlError(f"invalid flow mapping entry: {part!r}")
            key, value = part.split(":", 1)
            result[str(_parse_scalar(key.strip()))] = _parse_scalar(value.strip())
        else:
            result[split[0]] = _parse_scalar(split[1])
    return result


def _parse_scalar(text: str) -> Any:
    value = text.strip()
    if value == "":
        return None
    if value.startswith('"') and value.endswith('"') and len(value) >= 2:
        try:
            return json.loads(value)
        except json.JSONDecodeError as exc:
            raise YamlError(f"invalid double-quoted string: {value!r}") from exc
    if value.startswith("'") and value.endswith("'") and len(value) >= 2:
        return value[1:-1].replace("''", "'")
    if value.startswith("[") and value.endswith("]"):
        return _parse_flow_list(value)
    if value.startswith("{") and value.endswith("}"):
        return _parse_flow_map(value)
    if value in _BOOL_TRUE:
        return True
    if value in _BOOL_FALSE:
        return False
    if value in _NULL:
        return None
    if _INT_RE.match(value):
        return int(value)
    if _FLOAT_RE.match(value):
        return float(value)
    return value


class _Line:
    __slots__ = ("indent", "text", "number")

    def __init__(self, indent: int, text: str, number: int) -> None:
        self.indent = indent
        self.text = text
        self.number = number


def _tokenize(text: str) -> list[_Line]:
    lines: list[_Line] = []
    for number, raw in enumerate(text.replace("\r\n", "\n").split("\n"), start=1):
        cleaned = _strip_comment(raw).rstrip()
        if not cleaned.strip():
            continue
        if cleaned.strip() in ("---", "..."):
            continue
        indent = len(cleaned) - len(cleaned.lstrip(" "))
        if "\t" in cleaned[:indent]:
            raise YamlError(f"tabs are not allowed for indentation (line {number})")
        lines.append(_Line(indent, cleaned.strip(), number))
    return lines


def _parse_block(lines: list[_Line], index: int, indent: int) -> tuple[Any, int]:
    if index >= len(lines):
        return None, index
    first = lines[index]
    if first.indent < indent:
        return None, index
    if first.text.startswith("- ") or first.text == "-":
        return _parse_list(lines, index, first.indent)
    if _split_key_value(first.text) is not None:
        return _parse_mapping(lines, index, first.indent)
    return _parse_scalar(first.text), index + 1


def _parse_block_scalar(lines: list[_Line], index: int, parent_indent: int, style: str) -> tuple[str, int]:
    collected: list[str] = []
    base: int | None = None
    index += 0  # current line already consumed by caller
    while index < len(lines):
        line = lines[index]
        if line.indent <= parent_indent:
            break
        if base is None:
            base = line.indent
        padding = " " * max(0, line.indent - base)
        collected.append(padding + line.text)
        index += 1
    if style.startswith(">"):
        return " ".join(collected), index
    return "\n".join(collected), index


def _scan_block_scalar_marker(value: str) -> str | None:
    if value in ("|", "|-", "|+", ">", ">-", ">+"):
        return value
    return None


def _parse_mapping(lines: list[_Line], index: int, indent: int) -> tuple[dict[str, Any], int]:
    result: dict[str, Any] = {}
    while index < len(lines):
        line = lines[index]
        if line.indent < indent:
            break
        if line.indent > indent:
            raise YamlError(f"unexpected indentation (line {line.number})")
        if line.text.startswith("- ") or line.text == "-":
            break
        split = _split_key_value(line.text)
        if split is None:
            raise YamlError(f"expected 'key: value' (line {line.number}): {line.text!r}")
        key, raw_value = split
        index += 1
        marker = _scan_block_scalar_marker(raw_value)
        if marker is not None:
            # consume raw lines (indentation matters, so re-check original lines)
            block_lines: list[str] = []
            base: int | None = None
            while index < len(lines) and lines[index].indent > indent:
                item = lines[index]
                if base is None:
                    base = item.indent
                block_lines.append(" " * max(0, item.indent - base) + item.text)
                index += 1
            result[key] = (" ".join(block_lines) if marker.startswith(">") else "\n".join(block_lines))
            continue
        if raw_value == "":
            if index < len(lines) and lines[index].indent > indent:
                nested, index = _parse_block(lines, index, lines[index].indent)
                result[key] = nested
            else:
                result[key] = None
        else:
            result[key] = _parse_scalar(raw_value)
    return result, index


def _parse_list(lines: list[_Line], index: int, indent: int) -> tuple[list[Any], int]:
    result: list[Any] = []
    while index < len(lines):
        line = lines[index]
        if line.indent < indent:
            break
        if line.indent > indent:
            raise YamlError(f"unexpected indentation in list (line {line.number})")
        if not (line.text.startswith("- ") or line.text == "-"):
            break
        rest = line.text[2:].strip() if line.text.startswith("- ") else ""
        index += 1
        if rest == "":
            if index < len(lines) and lines[index].indent > indent:
                nested, index = _parse_block(lines, index, lines[index].indent)
                result.append(nested)
            else:
                result.append(None)
            continue
        split = _split_key_value(rest)
        if split is not None:
            key, raw_value = split
            item: dict[str, Any] = {}
            if raw_value == "":
                if index < len(lines) and lines[index].indent > indent:
                    nested, index = _parse_block(lines, index, lines[index].indent)
                    item[key] = nested
                else:
                    item[key] = None
            else:
                item[key] = _parse_scalar(raw_value)
            # continuation keys belonging to this list item mapping
            if index < len(lines) and lines[index].indent > indent:
                continuation_indent = lines[index].indent
                if not (lines[index].text.startswith("- ") or lines[index].text == "-"):
                    more, index = _parse_mapping(lines, index, continuation_indent)
                    item.update(more)
            result.append(item)
        else:
            result.append(_parse_scalar(rest))
    return result, index


def parse_yaml(text: str) -> Any:
    lines = _tokenize(text)
    if not lines:
        return None
    if lines[0].indent != 0:
        raise YamlError("top-level YAML must start at column 0")
    value, index = _parse_block(lines, 0, 0)
    if index != len(lines):
        raise YamlError(f"unparsed YAML content at line {lines[index].number}")
    return value


def loads(text: str) -> Any:
    return parse_yaml(text)


_NEEDS_QUOTE = re.compile(r"[:#\[\]{},&*!|>'\"%@`]")


def _dump_scalar(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    text = str(value)
    if (
        text == ""
        or text in _BOOL_TRUE | _BOOL_FALSE | _NULL
        or _INT_RE.match(text)
        or _FLOAT_RE.match(text)
        or text[0] in "-? "
        or text[-1] == " "
        or _NEEDS_QUOTE.search(text)
        or "\n" in text
    ):
        return json.dumps(text, ensure_ascii=False)
    return text


def _dump(value: Any, indent: int, lines: list[str]) -> None:
    prefix = " " * indent
    if isinstance(value, dict):
        if not value:
            lines.append(prefix + "{}")
            return
        for key, item in value.items():
            key_text = _dump_scalar(key)
            if isinstance(item, (dict, list)) and item:
                lines.append(f"{prefix}{key_text}:")
                _dump(item, indent + 2, lines)
            elif isinstance(item, dict):
                lines.append(f"{prefix}{key_text}: {{}}")
            elif isinstance(item, list):
                lines.append(f"{prefix}{key_text}: []")
            else:
                lines.append(f"{prefix}{key_text}: {_dump_scalar(item)}")
    elif isinstance(value, list):
        if not value:
            lines.append(prefix + "[]")
            return
        for item in value:
            if isinstance(item, dict) and item:
                inner: list[str] = []
                _dump(item, indent + 2, inner)
                if inner:
                    first = inner[0]
                    lines.append(prefix + "- " + first[indent + 2 :])
                    lines.extend(inner[1:])
                else:
                    lines.append(prefix + "- {}")
            elif isinstance(item, list) and item:
                lines.append(prefix + "-")
                _dump(item, indent + 2, lines)
            elif isinstance(item, (dict, list)):
                lines.append(prefix + "- " + ("{}" if isinstance(item, dict) else "[]"))
            else:
                lines.append(prefix + "- " + _dump_scalar(item))
    else:
        lines.append(prefix + _dump_scalar(value))


def dump_yaml(value: Any) -> str:
    lines: list[str] = []
    _dump(value, 0, lines)
    return "\n".join(lines) + "\n"
