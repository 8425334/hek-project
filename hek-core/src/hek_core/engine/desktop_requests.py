"""Durable pending-request queue bridging HEK MCP agents to the Desktop GUI.

Operations that are Desktop-GUI-only (HEK onboarding apply, requirement
drafts) cannot be executed directly from MCP. Instead the agent creates a
sanitized, permission-scoped request here; the Desktop GUI polls pending
requests for the current project, shows a confirmation dialog, executes the
operation with the desktop channel and writes the result back. The agent can
poll the request status with ``hek_desktop_request_status``.

Records live under the global HEK directory (``<global>/requests/<project>``)
so creating a request never writes into an uninitialized project.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ..adapters.agents import find_agent
from ..config import global_dir
from ..kernel.versioning import utc_now

REQUEST_SCHEMA_VERSION = 1
SESSION_SCHEMA_VERSION = 1
REQUEST_ID_RE = re.compile(r"^req-[a-z0-9-]{8,80}$")
SESSION_ID_RE = re.compile(r"^ds-[a-z0-9-]{8,96}$")
OPTION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_WORKSPACE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")
_UNIT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")
_CHANGE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
MAX_FACTS_BYTES = 8192
MAX_REASON = 500
MAX_REQUEST_FILES = 200
MAX_PROMPT_TITLE = 200
MAX_PROMPT_MESSAGE = 2000
MAX_PROMPT_OPTIONS = 50
MAX_OPTION_LABEL = 200
MAX_OPTION_DESCRIPTION = 500
USER_PROMPT_DEFAULT_TIMEOUT_SECONDS = 600
USER_PROMPT_MIN_TIMEOUT_SECONDS = 10
USER_PROMPT_MAX_TIMEOUT_SECONDS = 3600
SKILL_CREATE_DEFAULT_TIMEOUT_SECONDS = 3600

OPERATIONS = (
    "onboarding.install",
    "user.prompt",
    "agent.permission",
    "requirement.draft",
    "agent.normalize",
    "skill.create",
)
AGENT_NORMALIZE_CATEGORIES = (
    "root_entry",
    "platform_skills",
    "openspec_schema",
    "mcp",
    "hooks",
    "legacy_skill",
    "config",
    "agent",
)
AGENT_NORMALIZE_STATUSES = ("repairable", "manual", "info")
MAX_AGENT_NORMALIZE_FINDINGS = 50
_FINGERPRINT_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_HEK_VERSION_STAMP_RE = re.compile(r"^[A-Za-z0-9._|:-]{1,256}$")
_AGENT_CODE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
_AGENT_CATEGORY_RE = re.compile(r"^[a-z][a-z_]{0,39}$")
USER_PROMPT_KINDS = ("confirm", "single", "multi", "text", "form")
PROMPT_FIELD_TYPES = ("text", "textarea", "boolean", "single", "multi", "integer", "number")
MAX_PROMPT_FIELDS = 20
MAX_PROMPT_TEXT_LENGTH = 4000
MAX_PROMPT_FIELD_OPTIONS = 50
PERMISSION_OPTION_KINDS = ("", "allow_once", "allow_always", "reject_once", "reject_always")
MAX_PERMISSION_TOOL_INPUT_BYTES = 16384
MAX_PERMISSION_TOOL_NAME = 200
SESSION_BOUND_PROMPT_OPERATIONS = ("user.prompt", "agent.permission")
DRAFT_PROFILES = ("simple", "standard", "strict")
MAX_DRAFT_DESCRIPTION = 2000
MAX_DRAFT_SUMMARY = 4000
MAX_DRAFT_GOAL = 1000
MAX_DRAFT_MEMBERS = 32
MAX_DRAFT_PATH = 1024


class RequestError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _norm_root(root: Path | str) -> Path:
    return Path(root).resolve()


def root_key(root: Path) -> str:
    normalized = os.path.normcase(str(_norm_root(root)))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


def requests_dir(root: Path | str) -> Path:
    return global_dir() / "requests" / root_key(_norm_root(root))


def _request_path(root: Path | str, request_id: str) -> Path:
    if not isinstance(request_id, str) or not REQUEST_ID_RE.match(request_id):
        raise RequestError("request.id-invalid", f"invalid request id: {request_id!r}")
    return requests_dir(root) / f"{request_id}.json"


def _write_record(root: Path | str, record: dict[str, Any]) -> Path:
    path = _request_path(root, str(record["request_id"]))
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + ".tmp")
        temp.write_text(
            json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.replace(temp, path)
    except OSError as exc:
        raise RequestError("request.write-failed", f"cannot write request: {exc}") from exc
    return path


def _read_record(path: Path) -> dict[str, Any] | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    if payload.get("schema_version") != REQUEST_SCHEMA_VERSION:
        return None
    request_id = payload.get("request_id")
    if not isinstance(request_id, str) or not REQUEST_ID_RE.match(request_id):
        return None
    if path.stem != request_id:
        return None
    if payload.get("operation") not in OPERATIONS:
        return None
    return payload


def _clean_project_facts(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise RequestError("request.params-invalid", "project_facts must be an object")
    try:
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError) as exc:
        raise RequestError("request.params-invalid", f"project_facts is not JSON-serializable: {exc}") from exc
    if len(encoded.encode("utf-8")) > MAX_FACTS_BYTES:
        raise RequestError("request.params-invalid", "project_facts is too large")
    return json.loads(encoded)


def _default_unit_id(root: Path) -> str:
    cleaned = re.sub(r"[^a-z0-9-]+", "-", root.name.strip().lower()).strip("-")
    if not cleaned:
        cleaned = "unit"
    if len(cleaned) < 2:
        cleaned = cleaned + "1"
    return cleaned[:64]


def _validate_onboarding_install(root: Path, params: dict[str, Any]) -> dict[str, Any]:
    allowed = {"agent", "tier", "unit_id", "workspace_id", "primary", "project_facts"}
    unknown = sorted(set(params) - allowed)
    if unknown:
        raise RequestError("request.params-invalid", f"unknown parameter(s): {', '.join(unknown)}")
    agent = params.get("agent")
    if not isinstance(agent, str) or not agent.strip():
        raise RequestError("request.params-invalid", "agent is required")
    agent = agent.strip()
    if find_agent(agent) is None:
        raise RequestError("request.params-invalid", f"unsupported agent: {agent}")
    tier = params.get("tier", 2)
    if isinstance(tier, bool) or tier not in (1, 2):
        raise RequestError("request.params-invalid", "tier must be 1 or 2")
    workspace_id = params.get("workspace_id")
    if not isinstance(workspace_id, str) or not _WORKSPACE_ID_RE.match(workspace_id.strip()):
        raise RequestError(
            "request.params-invalid",
            "workspace_id is required (2-64 lowercase letters, digits or hyphens)",
        )
    workspace_id = workspace_id.strip()
    raw_unit = params.get("unit_id")
    unit_id = _default_unit_id(root) if raw_unit is None else str(raw_unit).strip()
    if not _UNIT_ID_RE.match(unit_id):
        raise RequestError(
            "request.params-invalid",
            "unit_id must be 2-64 lowercase letters, digits or hyphens",
        )
    primary = params.get("primary", True)
    if not isinstance(primary, bool):
        raise RequestError("request.params-invalid", "primary must be a boolean")
    facts = _clean_project_facts(params.get("project_facts"))
    return {
        "agent": agent,
        "tier": int(tier),
        "unit_id": unit_id,
        "workspace_id": workspace_id,
        "primary": primary,
        "project_facts": facts,
    }


def _bounded_text(value: Any, field: str, limit: int, *, required: bool) -> str | None:
    if value is None:
        if required:
            raise RequestError("request.params-invalid", f"{field} is required")
        return None
    if not isinstance(value, str):
        raise RequestError("request.params-invalid", f"{field} must be a string")
    text = value.strip()
    if required and not text:
        raise RequestError("request.params-invalid", f"{field} must be a non-empty string")
    if len(text) > limit:
        raise RequestError("request.params-invalid", f"{field} must be at most {limit} characters")
    return text or None


def _validate_user_prompt_options(params: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    raw_options = params.get("options")
    if not isinstance(raw_options, list) or not raw_options:
        raise RequestError("request.params-invalid", "options must be a non-empty list")
    if len(raw_options) > MAX_PROMPT_OPTIONS:
        raise RequestError(
            "request.params-invalid",
            f"options must contain at most {MAX_PROMPT_OPTIONS} items",
        )
    options: list[dict[str, Any]] = []
    seen: set[str] = set()
    default_ids: list[str] = []
    for index, item in enumerate(raw_options):
        if not isinstance(item, dict):
            raise RequestError("request.params-invalid", f"options[{index}] must be an object")
        unknown = sorted(set(item) - {"id", "label", "description", "default"})
        if unknown:
            raise RequestError(
                "request.params-invalid",
                f"options[{index}] has unknown field(s): {', '.join(unknown)}",
            )
        option_id = item.get("id")
        if not isinstance(option_id, str) or not OPTION_ID_RE.match(option_id):
            raise RequestError(
                "request.params-invalid",
                f"options[{index}].id must match {OPTION_ID_RE.pattern}",
            )
        if option_id in seen:
            raise RequestError("request.params-invalid", f"duplicate option id: {option_id}")
        label = _bounded_text(item.get("label"), f"options[{index}].label", MAX_OPTION_LABEL, required=True)
        description = _bounded_text(
            item.get("description"),
            f"options[{index}].description",
            MAX_OPTION_DESCRIPTION,
            required=False,
        )
        default = item.get("default", False)
        if not isinstance(default, bool):
            raise RequestError("request.params-invalid", f"options[{index}].default must be a boolean")
        if default:
            default_ids.append(option_id)
        seen.add(option_id)
        options.append(
            {
                "id": option_id,
                "label": str(label),
                "description": description,
                "default": default,
            }
        )
    if kind == "single" and len(default_ids) > 1:
        raise RequestError(
            "request.params-invalid",
            "single prompt allows at most one default option",
        )
    if "min_selected" in params or "max_selected" in params:
        if kind != "multi":
            raise RequestError(
                "request.params-invalid",
                "min_selected and max_selected only apply to multi prompts",
            )
    return options


def _validate_prompt_form_fields(raw_fields: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_fields, list) or not raw_fields:
        raise RequestError("request.params-invalid", "fields must be a non-empty list")
    if len(raw_fields) > MAX_PROMPT_FIELDS:
        raise RequestError(
            "request.params-invalid",
            f"fields must contain at most {MAX_PROMPT_FIELDS} items",
        )
    allowed = {
        "id",
        "type",
        "label",
        "description",
        "required",
        "options",
        "default",
        "placeholder",
        "min_value",
        "max_value",
        "min_length",
        "max_length",
        "min_selected",
        "max_selected",
    }
    fields: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(raw_fields):
        if not isinstance(item, dict):
            raise RequestError("request.params-invalid", f"fields[{index}] must be an object")
        unknown = sorted(set(item) - allowed)
        if unknown:
            raise RequestError(
                "request.params-invalid",
                f"fields[{index}] has unknown field(s): {', '.join(unknown)}",
            )
        field_id = item.get("id")
        if not isinstance(field_id, str) or not OPTION_ID_RE.match(field_id):
            raise RequestError(
                "request.params-invalid",
                f"fields[{index}].id must match {OPTION_ID_RE.pattern}",
            )
        if field_id in seen:
            raise RequestError("request.params-invalid", f"duplicate field id: {field_id}")
        seen.add(field_id)
        field_type = item.get("type")
        if not isinstance(field_type, str) or field_type not in PROMPT_FIELD_TYPES:
            raise RequestError(
                "request.params-invalid",
                f"fields[{index}].type must be one of: {', '.join(PROMPT_FIELD_TYPES)}",
            )
        label = _bounded_text(
            item.get("label"), f"fields[{index}].label", MAX_OPTION_LABEL, required=True
        )
        description = _bounded_text(
            item.get("description"),
            f"fields[{index}].description",
            MAX_OPTION_DESCRIPTION,
            required=False,
        )
        required = item.get("required", False)
        if not isinstance(required, bool):
            raise RequestError("request.params-invalid", f"fields[{index}].required must be a boolean")
        placeholder = _bounded_text(
            item.get("placeholder"),
            f"fields[{index}].placeholder",
            MAX_OPTION_LABEL,
            required=False,
        )
        cleaned_field: dict[str, Any] = {
            "id": field_id,
            "type": field_type,
            "label": str(label),
            "required": required,
        }
        if description:
            cleaned_field["description"] = description
        if placeholder:
            cleaned_field["placeholder"] = placeholder
        default = item.get("default")
        if field_type in ("single", "multi"):
            kind_for_options = "multi" if field_type == "multi" else "single"
            options = _validate_user_prompt_options(
                {"options": item.get("options")}, kind_for_options
            )
            cleaned_field["options"] = options
            option_ids = {option["id"] for option in options}
            if field_type == "single":
                if default is not None:
                    if not isinstance(default, str) or default not in option_ids:
                        raise RequestError(
                            "request.params-invalid",
                            f"fields[{index}].default must be a valid option id",
                        )
                    cleaned_field["default"] = default
            else:
                count = len(options)
                min_selected = item.get("min_selected", 0)
                max_selected = item.get("max_selected", count)
                for name, value in (("min_selected", min_selected), ("max_selected", max_selected)):
                    if isinstance(value, bool) or not isinstance(value, int):
                        raise RequestError(
                            "request.params-invalid",
                            f"fields[{index}].{name} must be an integer",
                        )
                if min_selected < 0 or max_selected > count or min_selected > max_selected:
                    raise RequestError(
                        "request.params-invalid",
                        f"fields[{index}].min_selected/max_selected are invalid",
                    )
                if default is not None:
                    if (
                        not isinstance(default, list)
                        or any(not isinstance(value, str) for value in default)
                        or any(value not in option_ids for value in default)
                        or len(set(default)) != len(default)
                    ):
                        raise RequestError(
                            "request.params-invalid",
                            f"fields[{index}].default must be a list of valid option ids",
                        )
                    if len(default) > max_selected:
                        raise RequestError(
                            "request.params-invalid",
                            f"fields[{index}].default exceeds max_selected",
                        )
                    cleaned_field["default"] = list(default)
                cleaned_field["min_selected"] = min_selected
                cleaned_field["max_selected"] = max_selected
        elif field_type in ("text", "textarea"):
            min_length = item.get("min_length", 0)
            max_length = item.get("max_length", MAX_PROMPT_TEXT_LENGTH)
            for name, value in (("min_length", min_length), ("max_length", max_length)):
                if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                    raise RequestError(
                        "request.params-invalid",
                        f"fields[{index}].{name} must be a non-negative integer",
                    )
            if min_length > max_length or max_length > MAX_PROMPT_TEXT_LENGTH:
                raise RequestError(
                    "request.params-invalid",
                    f"fields[{index}].min_length/max_length are invalid",
                )
            if default is not None:
                if not isinstance(default, str):
                    raise RequestError(
                        "request.params-invalid",
                        f"fields[{index}].default must be a string",
                    )
                if not (min_length <= len(default) <= max_length):
                    raise RequestError(
                        "request.params-invalid",
                        f"fields[{index}].default length is out of bounds",
                    )
                cleaned_field["default"] = default
            cleaned_field["min_length"] = min_length
            cleaned_field["max_length"] = max_length
        elif field_type == "boolean":
            if default is not None:
                if not isinstance(default, bool):
                    raise RequestError(
                        "request.params-invalid",
                        f"fields[{index}].default must be a boolean",
                    )
                cleaned_field["default"] = default
        else:
            min_value = item.get("min_value")
            max_value = item.get("max_value")
            for name, value in (("min_value", min_value), ("max_value", max_value)):
                if value is not None and (
                    isinstance(value, bool) or not isinstance(value, (int, float))
                ):
                    raise RequestError(
                        "request.params-invalid",
                        f"fields[{index}].{name} must be a number",
                    )
            if min_value is not None and max_value is not None and min_value > max_value:
                raise RequestError(
                    "request.params-invalid",
                    f"fields[{index}].min_value/max_value are invalid",
                )
            if default is not None:
                if field_type == "integer":
                    valid_default = isinstance(default, int) and not isinstance(default, bool)
                else:
                    valid_default = isinstance(default, (int, float)) and not isinstance(default, bool)
                if not valid_default:
                    raise RequestError(
                        "request.params-invalid",
                        f"fields[{index}].default has an invalid type",
                    )
                if min_value is not None and default < min_value:
                    raise RequestError(
                        "request.params-invalid",
                        f"fields[{index}].default is below min_value",
                    )
                if max_value is not None and default > max_value:
                    raise RequestError(
                        "request.params-invalid",
                        f"fields[{index}].default is above max_value",
                    )
                cleaned_field["default"] = default
            if min_value is not None:
                cleaned_field["min_value"] = min_value
            if max_value is not None:
                cleaned_field["max_value"] = max_value
        fields.append(cleaned_field)
    return fields


def _validate_user_prompt(root: Path, params: dict[str, Any]) -> dict[str, Any]:
    kind = params.get("kind")
    if not isinstance(kind, str) or kind not in USER_PROMPT_KINDS:
        raise RequestError(
            "request.params-invalid",
            f"kind must be one of: {', '.join(USER_PROMPT_KINDS)}",
        )
    allowed = {"kind", "title", "message", "timeout_seconds"}
    if kind in ("single", "multi"):
        allowed.update({"options", "min_selected", "max_selected", "allow_custom"})
    elif kind == "text":
        allowed.update({"placeholder", "default", "max_length"})
    elif kind == "form":
        allowed.update({"fields"})
    unknown = sorted(set(params) - allowed)
    if unknown:
        raise RequestError("request.params-invalid", f"unknown parameter(s): {', '.join(unknown)}")
    title = _bounded_text(params.get("title"), "title", MAX_PROMPT_TITLE, required=True)
    message = _bounded_text(params.get("message"), "message", MAX_PROMPT_MESSAGE, required=False)
    timeout_seconds = params.get("timeout_seconds", USER_PROMPT_DEFAULT_TIMEOUT_SECONDS)
    if (
        isinstance(timeout_seconds, bool)
        or not isinstance(timeout_seconds, int)
        or not (USER_PROMPT_MIN_TIMEOUT_SECONDS <= timeout_seconds <= USER_PROMPT_MAX_TIMEOUT_SECONDS)
    ):
        raise RequestError(
            "request.params-invalid",
            f"timeout_seconds must be an integer between {USER_PROMPT_MIN_TIMEOUT_SECONDS} and {USER_PROMPT_MAX_TIMEOUT_SECONDS}",
        )
    cleaned: dict[str, Any] = {
        "kind": kind,
        "title": str(title),
        "message": message,
        "timeout_seconds": timeout_seconds,
    }
    if kind == "confirm":
        return cleaned
    if kind == "text":
        placeholder = _bounded_text(
            params.get("placeholder"), "placeholder", MAX_OPTION_LABEL, required=False
        )
        default = _bounded_text(
            params.get("default"), "default", MAX_PROMPT_TEXT_LENGTH, required=False
        )
        max_length = params.get("max_length", MAX_PROMPT_TEXT_LENGTH)
        if (
            isinstance(max_length, bool)
            or not isinstance(max_length, int)
            or not (1 <= max_length <= MAX_PROMPT_TEXT_LENGTH)
        ):
            raise RequestError(
                "request.params-invalid",
                f"max_length must be an integer between 1 and {MAX_PROMPT_TEXT_LENGTH}",
            )
        if default is not None and len(default) > max_length:
            raise RequestError("request.params-invalid", "default exceeds max_length")
        cleaned["placeholder"] = placeholder
        cleaned["default"] = default
        cleaned["max_length"] = max_length
        return cleaned
    if kind == "form":
        cleaned["fields"] = _validate_prompt_form_fields(params.get("fields"))
        return cleaned
    options = _validate_user_prompt_options(params, kind)
    cleaned["options"] = options
    allow_custom = params.get("allow_custom", True)
    if not isinstance(allow_custom, bool):
        raise RequestError("request.params-invalid", "allow_custom must be a boolean")
    cleaned["allow_custom"] = allow_custom
    if kind == "multi":
        count = len(options)
        min_selected = params.get("min_selected", 0)
        max_selected = params.get("max_selected", count)
        for name, value in (("min_selected", min_selected), ("max_selected", max_selected)):
            if isinstance(value, bool) or not isinstance(value, int):
                raise RequestError("request.params-invalid", f"{name} must be an integer")
        if min_selected < 0 or max_selected > count or min_selected > max_selected:
            raise RequestError(
                "request.params-invalid",
                "min_selected/max_selected must satisfy 0 <= min_selected <= max_selected <= options.length",
            )
        defaults = sum(1 for option in options if option.get("default"))
        if defaults > max_selected:
            raise RequestError(
                "request.params-invalid",
                "default selections exceed max_selected",
            )
        cleaned["min_selected"] = min_selected
        cleaned["max_selected"] = max_selected
    return cleaned


def _validate_agent_permission(root: Path, params: dict[str, Any]) -> dict[str, Any]:
    del root
    allowed = {
        "tool_name",
        "tool_input",
        "title",
        "message",
        "options",
        "timeout_seconds",
    }
    unknown = sorted(set(params) - allowed)
    if unknown:
        raise RequestError(
            "request.params-invalid", f"unknown parameter(s): {', '.join(unknown)}"
        )
    title = _bounded_text(params.get("title"), "title", MAX_PROMPT_TITLE, required=True)
    message = _bounded_text(
        params.get("message"), "message", MAX_PROMPT_MESSAGE, required=False
    )
    tool_name_raw = params.get("tool_name")
    tool_name = ""
    if tool_name_raw is not None:
        tool_name = _bounded_text(
            tool_name_raw, "tool_name", MAX_PERMISSION_TOOL_NAME, required=False
        ) or ""
    raw_input = params.get("tool_input")
    tool_input: dict[str, Any] = {}
    if raw_input is not None:
        if not isinstance(raw_input, dict):
            raise RequestError("request.params-invalid", "tool_input must be an object")
        try:
            encoded = json.dumps(raw_input, ensure_ascii=False, sort_keys=True)
        except (TypeError, ValueError) as exc:
            raise RequestError(
                "request.params-invalid", f"tool_input is not JSON-serializable: {exc}"
            ) from exc
        if len(encoded.encode("utf-8")) > MAX_PERMISSION_TOOL_INPUT_BYTES:
            raise RequestError("request.params-invalid", "tool_input is too large")
        tool_input = json.loads(encoded)
    raw_options = params.get("options")
    if not isinstance(raw_options, list) or not raw_options:
        raise RequestError("request.params-invalid", "options must be a non-empty list")
    if len(raw_options) > 12:
        raise RequestError("request.params-invalid", "options must contain at most 12 items")
    options: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(raw_options):
        if not isinstance(item, dict):
            raise RequestError("request.params-invalid", f"options[{index}] must be an object")
        unknown_option = sorted(set(item) - {"id", "label", "description", "kind"})
        if unknown_option:
            raise RequestError(
                "request.params-invalid",
                f"options[{index}] has unknown field(s): {', '.join(unknown_option)}",
            )
        option_id = item.get("id")
        if not isinstance(option_id, str) or not OPTION_ID_RE.match(option_id):
            raise RequestError(
                "request.params-invalid",
                f"options[{index}].id must match {OPTION_ID_RE.pattern}",
            )
        if option_id in seen:
            raise RequestError("request.params-invalid", f"duplicate option id: {option_id}")
        label = _bounded_text(
            item.get("label"), f"options[{index}].label", MAX_OPTION_LABEL, required=True
        )
        description = _bounded_text(
            item.get("description"),
            f"options[{index}].description",
            MAX_OPTION_DESCRIPTION,
            required=False,
        )
        kind = item.get("kind", "")
        if not isinstance(kind, str) or kind not in PERMISSION_OPTION_KINDS:
            raise RequestError("request.params-invalid", f"options[{index}].kind is invalid")
        seen.add(option_id)
        cleaned_option: dict[str, Any] = {
            "id": option_id,
            "label": str(label),
            "description": description,
        }
        if kind:
            cleaned_option["kind"] = kind
        options.append(cleaned_option)
    timeout_seconds = params.get("timeout_seconds", USER_PROMPT_DEFAULT_TIMEOUT_SECONDS)
    if (
        isinstance(timeout_seconds, bool)
        or not isinstance(timeout_seconds, int)
        or not (
            USER_PROMPT_MIN_TIMEOUT_SECONDS
            <= timeout_seconds
            <= USER_PROMPT_MAX_TIMEOUT_SECONDS
        )
    ):
        raise RequestError(
            "request.params-invalid",
            f"timeout_seconds must be an integer between {USER_PROMPT_MIN_TIMEOUT_SECONDS} and {USER_PROMPT_MAX_TIMEOUT_SECONDS}",
        )
    return {
        "title": str(title),
        "message": message,
        "tool_name": tool_name,
        "tool_input": tool_input,
        "options": options,
        "timeout_seconds": timeout_seconds,
    }


def _validate_requirement_draft(root: Path, params: dict[str, Any]) -> dict[str, Any]:
    from ..contracts import validate as validate_contract

    allowed = {
        "change_id",
        "description",
        "goal",
        "summary",
        "profile",
        "workspace_id",
        "member_paths",
    }
    unknown = sorted(str(key) for key in params if key not in allowed)
    if unknown:
        raise RequestError(
            "request.params-invalid",
            f"unknown requirement draft fields: {', '.join(unknown)}",
        )
    change_id = _bounded_text(params.get("change_id"), "change_id", 64, required=True)
    assert change_id is not None
    if (
        not _CHANGE_ID_RE.match(change_id)
        or ".." in change_id
        or change_id == "archive"
        or change_id.endswith(".")
    ):
        raise RequestError("request.params-invalid", "invalid change_id")
    description = _bounded_text(
        params.get("description"), "description", MAX_DRAFT_DESCRIPTION, required=True
    )
    summary = _bounded_text(
        params.get("summary"), "summary", MAX_DRAFT_SUMMARY, required=True
    )
    goal = _bounded_text(params.get("goal"), "goal", MAX_DRAFT_GOAL, required=False)
    profile = params.get("profile")
    if profile is not None:
        if not isinstance(profile, str) or profile.strip() not in DRAFT_PROFILES:
            raise RequestError(
                "request.params-invalid",
                "profile must be one of simple, standard or strict",
            )
        profile = profile.strip()
    workspace_id = params.get("workspace_id")
    if workspace_id is not None:
        if not isinstance(workspace_id, str) or not _WORKSPACE_ID_RE.match(workspace_id.strip()):
            raise RequestError(
                "request.params-invalid",
                "workspace_id must be 2-64 lowercase letters, digits or hyphens",
            )
        workspace_id = workspace_id.strip()
    raw_members = params.get("member_paths")
    members: list[str] = []
    if raw_members is not None:
        if not isinstance(raw_members, list) or len(raw_members) > MAX_DRAFT_MEMBERS:
            raise RequestError(
                "request.params-invalid",
                f"member_paths must be a list with at most {MAX_DRAFT_MEMBERS} items",
            )
        for index, item in enumerate(raw_members):
            if not isinstance(item, str) or not item.strip():
                raise RequestError(
                    "request.params-invalid",
                    f"member_paths[{index}] must be a non-empty string",
                )
            text = item.strip()
            if len(text) > MAX_DRAFT_PATH:
                raise RequestError(
                    "request.params-invalid",
                    f"member_paths[{index}] must be at most {MAX_DRAFT_PATH} characters",
                )
            members.append(text)
    cleaned: dict[str, Any] = {
        "change_id": change_id,
        "description": description,
        "summary": summary,
    }
    if goal is not None:
        cleaned["goal"] = goal
    if profile is not None:
        cleaned["profile"] = profile
    if workspace_id is not None:
        cleaned["workspace_id"] = workspace_id
    if members:
        cleaned["member_paths"] = members
    payload = {"schema_version": 1, "kind": "requirement-draft", **cleaned}
    errors = validate_contract("requirement-draft.v1", payload)
    if errors:
        raise RequestError("request.params-invalid", f"requirement draft invalid: {errors[0]}")
    return cleaned


def _validate_agent_normalize(root: Path, params: dict[str, Any]) -> dict[str, Any]:
    allowed = {"agents", "fingerprint", "findings", "hek_version"}
    unknown = sorted(set(params) - allowed)
    if unknown:
        raise RequestError("request.params-invalid", f"unknown parameter(s): {', '.join(unknown)}")
    raw_agents = params.get("agents")
    if not isinstance(raw_agents, list) or not raw_agents:
        raise RequestError("request.params-invalid", "agents must be a non-empty list")
    agents: list[str] = []
    for raw in raw_agents:
        if not isinstance(raw, str) or not raw.strip():
            raise RequestError("request.params-invalid", "agents must be non-empty strings")
        spec = find_agent(raw.strip())
        if spec is None or not spec.managed:
            raise RequestError("request.params-invalid", f"unsupported agent: {raw}")
        if spec.id not in agents:
            agents.append(spec.id)
    fingerprint = params.get("fingerprint")
    if not isinstance(fingerprint, str) or not _FINGERPRINT_RE.match(fingerprint):
        raise RequestError("request.params-invalid", "fingerprint must be a sha256 digest")
    raw_findings = params.get("findings")
    if not isinstance(raw_findings, list):
        raise RequestError("request.params-invalid", "findings must be a list")
    if len(raw_findings) > MAX_AGENT_NORMALIZE_FINDINGS:
        raise RequestError(
            "request.params-invalid",
            f"findings must contain at most {MAX_AGENT_NORMALIZE_FINDINGS} items",
        )
    findings: list[dict[str, Any]] = []
    for item in raw_findings:
        if not isinstance(item, dict):
            raise RequestError("request.params-invalid", "findings items must be objects")
        unknown_item = sorted(set(item) - {"agent", "category", "code", "status", "target"})
        if unknown_item:
            raise RequestError("request.params-invalid", f"unknown finding field(s): {', '.join(unknown_item)}")
        agent_value = item.get("agent")
        if not isinstance(agent_value, str):
            raise RequestError("request.params-invalid", "finding agent must be a string")
        agent_value = agent_value.strip()
        if len(agent_value) > 64 or any(ord(ch) < 32 for ch in agent_value):
            raise RequestError("request.params-invalid", "finding agent is invalid")
        category = item.get("category")
        if not isinstance(category, str) or not _AGENT_CATEGORY_RE.match(category):
            raise RequestError("request.params-invalid", "finding category is invalid")
        if category not in AGENT_NORMALIZE_CATEGORIES:
            raise RequestError("request.params-invalid", f"unsupported finding category: {category}")
        code = item.get("code")
        if not isinstance(code, str) or not _AGENT_CODE_RE.match(code):
            raise RequestError("request.params-invalid", "finding code is invalid")
        status = item.get("status")
        if status not in AGENT_NORMALIZE_STATUSES:
            raise RequestError("request.params-invalid", "finding status is invalid")
        target = item.get("target", "")
        if not isinstance(target, str):
            raise RequestError("request.params-invalid", "finding target must be a string")
        if len(target) > 512 or any(ord(ch) < 32 for ch in target):
            raise RequestError("request.params-invalid", "finding target is invalid")
        findings.append(
            {
                "agent": agent_value,
                "category": category,
                "code": code,
                "status": status,
                "target": target,
            }
        )
    cleaned: dict[str, Any] = {"agents": agents, "fingerprint": fingerprint, "findings": findings}
    if "hek_version" in params:
        version = params.get("hek_version")
        if not isinstance(version, str) or (version and not _HEK_VERSION_STAMP_RE.fullmatch(version)):
            raise RequestError("request.params-invalid", "hek_version must be a bounded version stamp")
        cleaned["hek_version"] = version.strip()
    return cleaned


def _validate_agent_normalize_result(result: Any) -> None:
    if not isinstance(result, dict):
        raise RequestError("request.params-invalid", "agent.normalize result must be an object")
    up_to_date = result.get("up_to_date") is True
    plan_id = result.get("plan_id")
    if not up_to_date and (not isinstance(plan_id, str) or not plan_id.strip()):
        raise RequestError("request.params-invalid", "agent.normalize result requires plan_id")
    if plan_id is not None and (not isinstance(plan_id, str) or len(plan_id) > 256):
        raise RequestError("request.params-invalid", "plan_id must be a string")
    receipt_id = result.get("receipt_id")
    if receipt_id is not None and (not isinstance(receipt_id, str) or len(receipt_id) > 256):
        raise RequestError("request.params-invalid", "receipt_id must be a string")
    agents = result.get("agents")
    if agents is not None:
        if not isinstance(agents, list):
            raise RequestError("request.params-invalid", "agents must be a list")
        for raw in agents:
            spec = find_agent(raw) if isinstance(raw, str) else None
            if spec is None or not spec.managed:
                raise RequestError("request.params-invalid", f"unsupported agent: {raw}")


_SKILL_DRAFT_ID_RE = re.compile(r"^draft-[A-Za-z0-9_-]{8,80}$")
_SKILL_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_SKILL_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")
_APPROVAL_REFERENCE_RE = re.compile(r"^approval-[A-Za-z0-9_-]{16,80}$")
_CONTENT_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_MAX_SKILL_DRAFT_FILES = 200


def _validate_skill_create(root: Path, params: dict[str, Any]) -> dict[str, Any]:
    draft_id = str(params.get("draft_id") or "").strip()
    if not _SKILL_DRAFT_ID_RE.match(draft_id):
        raise RequestError("request.params-invalid", "skill.create requires a valid draft_id")
    scope = str(params.get("scope") or "").strip().lower()
    if scope not in ("global", "project"):
        raise RequestError("request.params-invalid", "skill.create scope must be global or project")
    project_root = params.get("project_root")
    if project_root is not None:
        if not isinstance(project_root, str) or len(project_root) > MAX_DRAFT_PATH:
            raise RequestError("request.params-invalid", "skill.create project_root is invalid")
        project_root = project_root.strip()
    if scope == "project":
        if not project_root:
            raise RequestError("request.params-invalid", "project-scoped skill.create requires project_root")
        try:
            resolved = _norm_root(project_root)
        except OSError as exc:
            raise RequestError("request.params-invalid", f"invalid project_root: {exc}") from exc
        if not resolved.is_dir():
            raise RequestError("project.root-missing", f"project directory does not exist: {project_root}")
        project_root = str(resolved)
    name = str(params.get("name") or "").strip()
    if not _SKILL_NAME_RE.match(name):
        raise RequestError("request.params-invalid", "skill.create requires a valid skill name")
    version = str(params.get("version") or "").strip()
    if not _SKILL_VERSION_RE.match(version):
        raise RequestError("request.params-invalid", "skill.create requires a valid SemVer version")
    description = params.get("description")
    if not isinstance(description, str) or not description.strip() or len(description) > 500:
        raise RequestError("request.params-invalid", "skill.create description must be 1-500 characters")
    raw_files = params.get("files")
    if not isinstance(raw_files, list) or len(raw_files) > _MAX_SKILL_DRAFT_FILES:
        raise RequestError("request.params-invalid", "skill.create files must be a bounded list")
    files: list[dict[str, Any]] = []
    total = 0
    for item in raw_files:
        if not isinstance(item, dict):
            raise RequestError("request.params-invalid", "skill.create file entries must be objects")
        path = str(item.get("path") or "").strip()
        if not path or len(path) > 200 or "\\" in path or path.startswith("/") or ".." in path.split("/"):
            raise RequestError("request.params-invalid", f"skill.create file path is invalid: {path!r}")
        size = item.get("bytes")
        if isinstance(size, bool) or not isinstance(size, int) or size < 0 or size > 512 * 1024:
            raise RequestError("request.params-invalid", f"skill.create file size is invalid: {path!r}")
        total += size
        if total > 2 * 1024 * 1024:
            raise RequestError("request.params-invalid", "skill.create draft files exceed size limit")
        digest = item.get("sha256")
        entry: dict[str, Any] = {"path": path, "bytes": size}
        if isinstance(digest, str) and digest:
            entry["sha256"] = digest[:128]
        files.append(entry)
    summary = params.get("summary")
    if summary is not None and not isinstance(summary, dict):
        raise RequestError("request.params-invalid", "skill.create summary must be an object")
    safety = params.get("safety")
    if safety is not None and not isinstance(safety, dict):
        raise RequestError("request.params-invalid", "skill.create safety must be an object")
    diagnostics = params.get("diagnostics")
    if diagnostics is not None and not isinstance(diagnostics, list):
        raise RequestError("request.params-invalid", "skill.create diagnostics must be a list")
    cleaned: dict[str, Any] = {
        "draft_id": draft_id,
        "scope": scope,
        "name": name,
        "version": version,
        "description": description,
        "files": files,
        "summary": summary or {},
        "safety": safety or {},
        "diagnostics": list(diagnostics or [])[:50],
    }
    if project_root:
        cleaned["project_root"] = project_root
    approval_reference = params.get("approval_reference")
    content_digest = params.get("content_digest")
    risk_summary = params.get("risk_summary")
    trust_fields = (approval_reference, content_digest, risk_summary)
    if any(item is not None for item in trust_fields):
        if not all(item is not None for item in trust_fields):
            raise RequestError(
                "request.params-invalid",
                "skill.create requires approval_reference, content_digest and risk_summary together",
            )
        if not isinstance(approval_reference, str) or not _APPROVAL_REFERENCE_RE.match(approval_reference):
            raise RequestError("request.params-invalid", "skill.create approval_reference is invalid")
        if not isinstance(content_digest, str) or not _CONTENT_DIGEST_RE.match(content_digest):
            raise RequestError("request.params-invalid", "skill.create content_digest is invalid")
        if not isinstance(risk_summary, dict):
            raise RequestError("request.params-invalid", "skill.create risk_summary must be an object")
        try:
            from ..contracts import load_schema, validate_against_schema

            schema = load_schema("skill-risk.v1")
            schema_errors = validate_against_schema(schema, risk_summary)
        except Exception as exc:  # noqa: BLE001
            raise RequestError("request.params-invalid", f"skill risk contract unavailable: {exc}") from exc
        if schema_errors:
            raise RequestError(
                "request.params-invalid",
                "skill.create risk_summary invalid: " + "; ".join(schema_errors[:5]),
            )
        if str(risk_summary.get("content_digest") or "") != content_digest:
            raise RequestError(
                "request.params-invalid",
                "skill.create content_digest does not match risk_summary",
            )
        cleaned["approval_reference"] = approval_reference
        cleaned["content_digest"] = content_digest
        cleaned["risk_summary"] = risk_summary
    expires_at = params.get("expires_at")
    if expires_at is not None:
        if not isinstance(expires_at, str) or len(expires_at) != 20:
            raise RequestError("request.params-invalid", "skill.create expires_at is invalid")
        try:
            datetime.strptime(expires_at, "%Y-%m-%dT%H:%M:%SZ")
        except ValueError as exc:
            raise RequestError("request.params-invalid", "skill.create expires_at is invalid") from exc
        cleaned["expires_at"] = expires_at
    return cleaned


def _validate_params(root: Path, operation: str, params: Any) -> dict[str, Any]:
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise RequestError("request.params-invalid", "params must be an object")
    if operation == "onboarding.install":
        return _validate_onboarding_install(root, params)
    if operation == "user.prompt":
        return _validate_user_prompt(root, params)
    if operation == "agent.permission":
        return _validate_agent_permission(root, params)
    if operation == "requirement.draft":
        return _validate_requirement_draft(root, params)
    if operation == "agent.normalize":
        return _validate_agent_normalize(root, params)
    if operation == "skill.create":
        return _validate_skill_create(root, params)
    raise RequestError("request.operation-invalid", f"unsupported operation: {operation}")


def _utc_after(seconds: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=int(seconds))).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def _is_expired(record: dict[str, Any]) -> bool:
    value = record.get("expires_at")
    if not isinstance(value, str) or not value:
        return False
    try:
        expires = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return False
    return datetime.now(timezone.utc) >= expires


def sessions_dir() -> Path:
    return global_dir() / "desktop-sessions"


def _session_path(session_id: str) -> Path:
    if not isinstance(session_id, str) or not SESSION_ID_RE.match(session_id):
        raise RequestError("desktop.channel-unavailable", "no active HEK Desktop session")
    return sessions_dir() / f"{session_id}.json"


def _read_session(session_id: str) -> dict[str, Any] | None:
    try:
        path = _session_path(session_id)
    except RequestError:
        return None
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    if payload.get("schema_version") != SESSION_SCHEMA_VERSION:
        return None
    if payload.get("session_id") != session_id:
        return None
    token = payload.get("token")
    project_root = payload.get("project_root")
    if not isinstance(token, str) or not token:
        return None
    if not isinstance(project_root, str) or not project_root:
        return None
    return payload


def create_desktop_session(
    root: Path | str,
    *,
    kind: str = "terminal",
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """Register a short-lived Desktop terminal session for user prompt gating."""
    root_path = _norm_root(root)
    if not root_path.is_dir():
        raise RequestError("project.root-missing", f"project directory does not exist: {root_path}")
    session_id = f"ds-{int(time.time() * 1000)}-{secrets.token_hex(4)}"
    token = secrets.token_urlsafe(24)
    now = utc_now()
    record: dict[str, Any] = {
        "schema_version": SESSION_SCHEMA_VERSION,
        "session_id": session_id,
        "token": token,
        "project_root": str(root_path),
        "workspace_id": workspace_id,
        "kind": str(kind or "terminal"),
        "created_at": now,
    }
    path = _session_path(session_id)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + ".tmp")
        temp.write_text(
            json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.replace(temp, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except OSError as exc:
        raise RequestError("desktop.session-failed", f"cannot create desktop session: {exc}") from exc
    return {
        **record,
        "env": {
            "HEK_DESKTOP_SESSION_ID": session_id,
            "HEK_DESKTOP_SESSION_TOKEN": token,
        },
    }


def validate_desktop_session(
    root: Path | str,
    session_id: str | None,
    session_token: str | None,
) -> dict[str, Any]:
    """Validate active Desktop session and root binding; fail closed when absent."""
    if not isinstance(session_id, str) or not session_id or not isinstance(session_token, str) or not session_token:
        raise RequestError(
            "desktop.channel-unavailable",
            "HEK Desktop user prompt channel is unavailable (manual CLI sessions are disabled by default)",
        )
    record = _read_session(session_id)
    if record is None:
        raise RequestError(
            "desktop.channel-unavailable",
            "HEK Desktop session is not active",
        )
    if not secrets.compare_digest(str(record.get("token") or ""), session_token):
        raise RequestError(
            "desktop.channel-unavailable",
            "HEK Desktop session token is invalid",
        )
    if os.path.normcase(str(_norm_root(record["project_root"]))) != os.path.normcase(
        str(_norm_root(root))
    ):
        raise RequestError(
            "desktop.channel-unavailable",
            "HEK Desktop session does not match the requested project root",
        )
    return record


def end_desktop_session(session_id: str, *, error: str = "desktop session ended") -> bool:
    """Remove a Desktop session and cancel its pending user prompts."""
    record = _read_session(session_id)
    if record is None:
        return False
    try:
        path = _session_path(session_id)
        path.unlink(missing_ok=True)
    except (OSError, RequestError):
        pass
    root_value = record.get("project_root")
    if isinstance(root_value, str) and root_value:
        root_path = _norm_root(root_value)
        if root_path.is_dir():
            try:
                for item in list_requests(root_path, status="pending", session_id=session_id):
                    if item.get("operation") not in (
                        "user.prompt",
                        "agent.permission",
                        "requirement.draft",
                        "skill.create",
                    ):
                        continue
                    try:
                        decide_request(
                            root_path,
                            str(item.get("request_id") or ""),
                            "cancelled",
                            error=error,
                            actor="desktop-session",
                        )
                    except RequestError:
                        continue
            except RequestError:
                pass
    return True


def create_request(
    root: Path | str,
    operation: str,
    params: dict[str, Any] | None = None,
    *,
    requester: str | None = None,
    session_id: str | None = None,
    session_token: str | None = None,
) -> dict[str, Any]:
    """Create a pending Desktop-confirmation request (never executes anything)."""
    root_path = _norm_root(root)
    if not root_path.is_dir():
        raise RequestError("project.root-missing", f"project directory does not exist: {root_path}")
    if operation not in OPERATIONS:
        raise RequestError("request.operation-invalid", f"unsupported operation: {operation}")
    cleaned = _validate_params(root_path, operation, params or {})
    session: dict[str, Any] | None = None
    if operation == "user.prompt":
        session = validate_desktop_session(root_path, session_id, session_token)
        pending = [
            item
            for item in list_requests(root_path, status="pending")
            if item.get("operation") == "user.prompt"
            and item.get("session_id") == session.get("session_id")
        ]
        if pending:
            raise RequestError(
                "desktop.prompt-busy",
                "this Desktop session already has a pending user prompt",
            )
    elif operation == "agent.permission":
        session = validate_desktop_session(root_path, session_id, session_token)
        pending = [
            item
            for item in list_requests(root_path, status="pending")
            if item.get("operation") == "agent.permission"
            and item.get("session_id") == session.get("session_id")
        ]
        if pending:
            raise RequestError(
                "desktop.permission-busy",
                "this Desktop session already has a pending permission request",
            )
    elif operation == "requirement.draft":
        session = validate_desktop_session(root_path, session_id, session_token)
        pending = [
            item
            for item in list_requests(root_path, status="pending")
            if item.get("operation") == "requirement.draft"
            and item.get("session_id") == session.get("session_id")
        ]
        if pending:
            raise RequestError(
                "desktop.draft-busy",
                "this Desktop session already has a pending requirement draft",
            )
    elif operation == "skill.create":
        session = validate_desktop_session(root_path, session_id, session_token)
        # A newer proposal for the same session/scope/name supersedes older pending requests.
        current_session = str(session.get("session_id") or session_id or "")
        scope_value = str(cleaned.get("scope") or "")
        name_value = str(cleaned.get("name") or "")
        for existing_item in list_requests(
            root_path, status="pending", session_id=current_session, operation="skill.create"
        ):
            existing_params = (
                existing_item.get("params")
                if isinstance(existing_item.get("params"), dict)
                else {}
            )
            if (
                str(existing_params.get("scope") or "") == scope_value
                and str(existing_params.get("name") or "") == name_value
            ):
                try:
                    decide_request(
                        root_path,
                        str(existing_item.get("request_id") or ""),
                        "cancelled",
                        error="superseded by a newer skill proposal",
                        actor="system",
                    )
                except RequestError:
                    pass
    request_id = f"req-{int(time.time() * 1000)}-{secrets.token_hex(4)}"
    now = utc_now()
    record: dict[str, Any] = {
        "schema_version": REQUEST_SCHEMA_VERSION,
        "request_id": request_id,
        "operation": operation,
        "status": "pending",
        "project_root": str(root_path),
        "requester": str(requester or "mcp-agent"),
        "params": cleaned,
        "created_at": now,
        "updated_at": now,
        "decided_at": None,
        "decided_by": None,
        "result": None,
        "error": None,
    }
    if operation == "skill.create":
        for key in ("approval_reference", "content_digest", "risk_summary"):
            if key in cleaned:
                record[key] = cleaned[key]
    if operation in SESSION_BOUND_PROMPT_OPERATIONS and session is not None:
        record["session_id"] = str(session.get("session_id") or session_id or "")
        record["expires_at"] = _utc_after(
            int(cleaned.get("timeout_seconds") or USER_PROMPT_DEFAULT_TIMEOUT_SECONDS)
        )
    elif operation == "requirement.draft" and session is not None:
        record["session_id"] = str(session.get("session_id") or session_id or "")
    elif operation == "skill.create" and session is not None:
        record["session_id"] = str(session.get("session_id") or session_id or "")
        record["expires_at"] = str(
            cleaned.get("expires_at")
            or _utc_after(SKILL_CREATE_DEFAULT_TIMEOUT_SECONDS)
        )
    path_dir = requests_dir(root_path)
    if path_dir.is_dir():
        existing = sorted(path_dir.glob("req-*.json"))
        if len(existing) >= MAX_REQUEST_FILES:
            for old in existing[: len(existing) - MAX_REQUEST_FILES + 1]:
                try:
                    old.unlink()
                except OSError:
                    pass
    _write_record(root_path, record)
    from .events import emit_event

    emit_event(
        root_path,
        "desktop_request",
        {
            "action": "created",
            "request_id": request_id,
            "operation": operation,
            "status": "pending",
            "requester": record["requester"],
        },
    )
    return record


def list_requests(
    root: Path | str,
    *,
    status: str | None = None,
    session_id: str | None = None,
    operation: str | None = None,
) -> list[dict[str, Any]]:
    root_path = _norm_root(root)
    directory = requests_dir(root_path)
    if not directory.is_dir():
        return []
    expected_root = os.path.normcase(str(root_path))
    items: list[dict[str, Any]] = []
    for path in sorted(directory.glob("req-*.json")):
        record = _read_record(path)
        if record is None:
            continue
        recorded_root = record.get("project_root")
        if not isinstance(recorded_root, str):
            continue
        if os.path.normcase(str(_norm_root(recorded_root))) != expected_root:
            continue
        if operation is not None and record.get("operation") != operation:
            continue
        if (
            record.get("status") == "pending"
            and (
                record.get("operation") in SESSION_BOUND_PROMPT_OPERATIONS
                or record.get("operation") == "skill.create"
            )
            and _is_expired(record)
        ):
            try:
                record = _transition(
                    root_path,
                    str(record["request_id"]),
                    allowed_from=("pending",),
                    target="expired",
                    error="request expired before user decided",
                    actor="system",
                )
                _cancel_skill_draft_for_request(record)
            except RequestError:
                record = _read_record(path) or record
        if status is not None and record.get("status") != status:
            continue
        if session_id is not None and record.get("session_id") != session_id:
            continue
        items.append(record)
    items.sort(key=lambda item: (str(item.get("created_at") or ""), str(item.get("request_id") or "")))
    return items


def find_operator_requests(
    root: Path | str,
    operation: str = "agent.normalize",
    *,
    fingerprint: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List requests for an operation, optionally filtered by drift fingerprint/status."""
    items = list_requests(root, status=status, operation=operation)
    if fingerprint is None:
        return items
    matched: list[dict[str, Any]] = []
    for item in items:
        params = item.get("params") if isinstance(item.get("params"), dict) else {}
        if str(params.get("fingerprint") or "") == fingerprint:
            matched.append(item)
    return matched


def _load_request(root: Path | str, request_id: str) -> dict[str, Any]:
    path = _request_path(_norm_root(root), request_id)
    record = _read_record(path) if path.is_file() else None
    if record is None:
        raise RequestError("request.not-found", f"request not found: {request_id}")
    return record


def get_request(root: Path | str, request_id: str) -> dict[str, Any]:
    root_path = _norm_root(root)
    record = _load_request(root_path, request_id)
    if (
        record.get("status") == "pending"
        and (
            record.get("operation") in SESSION_BOUND_PROMPT_OPERATIONS
            or record.get("operation") == "skill.create"
        )
        and _is_expired(record)
    ):
        try:
            record = _transition(
                root_path,
                request_id,
                allowed_from=("pending",),
                target="expired",
                error="request expired before user decided",
                actor="system",
            )
            _cancel_skill_draft_for_request(record)
        except RequestError:
            record = _load_request(root_path, request_id)
    return record


def _cancel_skill_draft_for_request(record: dict[str, Any]) -> None:
    if record.get("operation") != "skill.create":
        return
    params = record.get("params") if isinstance(record.get("params"), dict) else {}
    draft_id = str(params.get("draft_id") or "")
    if not draft_id:
        return
    try:
        from .skills import creator as skill_creator

        skill_creator.cancel_draft(draft_id)
    except Exception:  # noqa: BLE001 - draft cleanup is best-effort
        pass


def _transition(
    root: Path | str,
    request_id: str,
    *,
    allowed_from: tuple[str, ...],
    target: str,
    result: Any = None,
    error: str | None = None,
    actor: str | None = None,
) -> dict[str, Any]:
    root_path = _norm_root(root)
    record = _load_request(root_path, request_id)
    current = str(record.get("status") or "")
    if current not in allowed_from:
        raise RequestError(
            "request.not-pending",
            f"request {request_id} is already {current}",
        )
    now = utc_now()
    record["status"] = target
    record["updated_at"] = now
    record["decided_at"] = now
    record["decided_by"] = actor
    record["result"] = result
    record["error"] = error
    _write_record(root_path, record)
    from .events import emit_event

    emit_event(
        root_path,
        "desktop_request",
        {
            "action": "decided",
            "request_id": request_id,
            "operation": record.get("operation"),
            "status": target,
            "error": error,
        },
    )
    return record


def _validate_requirement_draft_result(result: Any) -> None:
    if not isinstance(result, dict):
        raise RequestError(
            "request.result-invalid",
            "approved requirement.draft requires a creation result object",
        )
    requirement_id = result.get("requirement_id")
    change_id = result.get("change_id")
    if not (
        (isinstance(requirement_id, str) and requirement_id.strip())
        or (isinstance(change_id, str) and change_id.strip())
    ):
        raise RequestError(
            "request.result-invalid",
            "approved requirement.draft result must include requirement_id or change_id",
        )


def _validate_form_result(params: dict[str, Any], result: dict[str, Any]) -> None:
    values = result.get("values")
    if not isinstance(values, dict):
        raise RequestError("request.result-invalid", "form prompt result requires values object")
    fields = [item for item in (params.get("fields") or []) if isinstance(item, dict)]
    by_id = {str(item.get("id")): item for item in fields if item.get("id")}
    unknown = sorted(set(values) - set(by_id))
    if unknown:
        raise RequestError(
            "request.result-invalid",
            f"form result contains unknown field(s): {', '.join(str(item) for item in unknown)}",
        )
    for field in fields:
        field_id = str(field.get("id") or "")
        field_type = str(field.get("type") or "")
        required = bool(field.get("required"))
        if field_id not in values or values.get(field_id) is None:
            if required:
                raise RequestError("request.result-invalid", f"form field is required: {field_id}")
            continue
        value = values[field_id]
        if field_type == "boolean":
            if not isinstance(value, bool):
                raise RequestError("request.result-invalid", f"field {field_id} must be a boolean")
        elif field_type in ("text", "textarea"):
            if not isinstance(value, str):
                raise RequestError("request.result-invalid", f"field {field_id} must be a string")
            if required and not value.strip():
                raise RequestError("request.result-invalid", f"field {field_id} is required")
            min_length = int(field.get("min_length") or 0)
            max_length = int(field.get("max_length") or MAX_PROMPT_TEXT_LENGTH)
            if not (min_length <= len(value) <= max_length):
                raise RequestError(
                    "request.result-invalid",
                    f"field {field_id} length must be between {min_length} and {max_length}",
                )
        elif field_type == "integer":
            if isinstance(value, bool) or not isinstance(value, int):
                raise RequestError("request.result-invalid", f"field {field_id} must be an integer")
            _validate_form_number_bounds(field, field_id, value)
        elif field_type == "number":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise RequestError("request.result-invalid", f"field {field_id} must be a number")
            _validate_form_number_bounds(field, field_id, value)
        elif field_type == "single":
            valid_ids = {
                str(item.get("id"))
                for item in (field.get("options") or [])
                if isinstance(item, dict) and item.get("id")
            }
            if not isinstance(value, str) or value not in valid_ids:
                raise RequestError("request.result-invalid", f"field {field_id} has invalid option")
        elif field_type == "multi":
            valid_ids = {
                str(item.get("id"))
                for item in (field.get("options") or [])
                if isinstance(item, dict) and item.get("id")
            }
            if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
                raise RequestError("request.result-invalid", f"field {field_id} must be a list of option ids")
            if any(item not in valid_ids for item in value) or len(set(value)) != len(value):
                raise RequestError("request.result-invalid", f"field {field_id} has invalid options")
            if required and not value:
                raise RequestError("request.result-invalid", f"field {field_id} is required")
            min_selected = int(field.get("min_selected") or 0)
            max_selected = int(field.get("max_selected") or len(valid_ids))
            if not (min_selected <= len(value) <= max_selected):
                raise RequestError(
                    "request.result-invalid",
                    f"field {field_id} selection count must be between {min_selected} and {max_selected}",
                )


def _validate_form_number_bounds(field: dict[str, Any], field_id: str, value: int | float) -> None:
    minimum = field.get("min_value")
    maximum = field.get("max_value")
    if minimum is not None and value < minimum:
        raise RequestError("request.result-invalid", f"field {field_id} is below min_value")
    if maximum is not None and value > maximum:
        raise RequestError("request.result-invalid", f"field {field_id} is above max_value")


def _validate_user_prompt_result(record: dict[str, Any], result: Any) -> None:
    params = record.get("params") if isinstance(record.get("params"), dict) else {}
    kind = str(params.get("kind") or "")
    if not isinstance(result, dict):
        raise RequestError("request.result-invalid", "user.prompt answer requires a result object")
    if result.get("kind") != kind:
        raise RequestError("request.result-invalid", "result kind does not match prompt kind")
    if kind == "confirm":
        if result.get("confirmed") is not True:
            raise RequestError("request.result-invalid", "confirm prompt result requires confirmed=true")
        return
    if kind == "text":
        text = result.get("text")
        if not isinstance(text, str) or not text.strip():
            raise RequestError("request.result-invalid", "text prompt result requires non-empty text")
        max_length = int(params.get("max_length") or MAX_PROMPT_TEXT_LENGTH)
        if len(text) > max_length:
            raise RequestError("request.result-invalid", "text prompt result exceeds max_length")
        return
    if kind == "form":
        _validate_form_result(params, result)
        return
    custom_raw = result.get("custom")
    custom = ""
    if custom_raw is not None:
        if not isinstance(custom_raw, str):
            raise RequestError("request.result-invalid", "custom must be a string")
        custom = custom_raw.strip()
        if not custom or len(custom) > MAX_PROMPT_TEXT_LENGTH:
            raise RequestError("request.result-invalid", "custom must be 1..max prompt text length")
        if params.get("allow_custom", True) is False:
            raise RequestError("request.result-invalid", "custom input is disabled for this prompt")
    selected = result.get("selected")
    if not isinstance(selected, list) or any(not isinstance(item, str) for item in selected):
        raise RequestError("request.result-invalid", "selected must be a list of option ids")
    valid_ids = {
        str(item.get("id"))
        for item in (params.get("options") if isinstance(params.get("options"), list) else [])
        if isinstance(item, dict) and item.get("id")
    }
    if any(item not in valid_ids for item in selected) or len(set(selected)) != len(selected):
        raise RequestError("request.result-invalid", "selected contains unknown or duplicate option ids")
    if kind == "single":
        if len(selected) > 1:
            raise RequestError("request.result-invalid", "single prompt accepts at most one selected option")
        if len(selected) != 1 and not custom:
            raise RequestError("request.result-invalid", "single prompt requires one selected option or custom input")
        return
    min_selected = int(params.get("min_selected", 0) or 0)
    max_selected = int(params.get("max_selected", len(valid_ids)) or len(valid_ids))
    if len(selected) > max_selected:
        raise RequestError(
            "request.result-invalid",
            f"selected count must be between {min_selected} and {max_selected}",
        )
    if not custom and not (min_selected <= len(selected) <= max_selected):
        raise RequestError(
            "request.result-invalid",
            f"selected count must be between {min_selected} and {max_selected}",
        )


def _validate_agent_permission_result(record: dict[str, Any], result: Any) -> None:
    params = record.get("params") if isinstance(record.get("params"), dict) else {}
    if not isinstance(result, dict) or result.get("kind") != "permission":
        raise RequestError(
            "request.result-invalid",
            "agent.permission answer requires a permission result object",
        )
    selected = result.get("selected")
    if not isinstance(selected, list) or len(selected) != 1 or not isinstance(selected[0], str):
        raise RequestError(
            "request.result-invalid",
            "permission result requires exactly one selected option id",
        )
    valid_ids = {
        str(item.get("id"))
        for item in (params.get("options") if isinstance(params.get("options"), list) else [])
        if isinstance(item, dict) and item.get("id")
    }
    if selected[0] not in valid_ids:
        raise RequestError(
            "request.result-invalid",
            "selected contains an unknown permission option id",
        )


def decide_request(
    root: Path | str,
    request_id: str,
    status: str,
    *,
    result: Any = None,
    error: str | None = None,
    actor: str = "desktop-gui",
) -> dict[str, Any]:
    """Record the Desktop decision/result for a pending request."""
    root_path = _norm_root(root)
    record = get_request(root_path, request_id)
    operation = str(record.get("operation") or "")
    if operation in ("user.prompt", "agent.permission"):
        allowed_statuses = ("answered", "cancelled", "expired", "failed")
    elif operation in ("requirement.draft", "skill.create"):
        allowed_statuses = ("approved", "rejected", "failed", "cancelled")
    else:
        allowed_statuses = ("approved", "rejected", "failed")
    if status not in allowed_statuses:
        raise RequestError(
            "request.status-invalid",
            f"invalid decision status for {operation}: {status}",
        )
    if record.get("status") == "expired":
        raise RequestError("request.expired", f"request {request_id} has expired")
    if operation == "user.prompt" and status == "answered":
        _validate_user_prompt_result(record, result)
    if operation == "agent.permission" and status == "answered":
        _validate_agent_permission_result(record, result)
    if operation == "requirement.draft" and status == "approved":
        _validate_requirement_draft_result(result)
    if operation == "agent.normalize" and status == "approved":
        _validate_agent_normalize_result(result)
    if operation == "skill.create" and status == "approved":
        approval_reference = str(
            record.get("approval_reference")
            or (record.get("params") or {}).get("approval_reference")
            or ""
        )
        if approval_reference:
            if not isinstance(result, dict):
                raise RequestError(
                    "request.result-invalid",
                    "approved skill.create requires a result object",
                )
            if str(result.get("approval_reference") or "") != approval_reference:
                raise RequestError(
                    "request.result-invalid",
                    "approved skill.create result approval_reference does not match",
                )
            source = str(result.get("result_source") or "")
            if source != "user" or str(actor or "") == "system":
                raise RequestError(
                    "request.result-invalid",
                    "skill.create approval requires an explicit user decision",
                )
    updated = _transition(
        root_path,
        request_id,
        allowed_from=("pending",),
        target=status,
        result=result,
        error=error,
        actor=actor,
    )
    if operation == "skill.create" and status in ("rejected", "cancelled", "failed", "expired"):
        _cancel_skill_draft_for_request(updated)
    return updated


def cancel_request(root: Path | str, request_id: str, *, actor: str = "mcp-agent") -> dict[str, Any]:
    """Cancel a pending request from the requesting agent side."""
    root_path = _norm_root(root)
    record = get_request(root_path, request_id)
    if record.get("status") == "expired":
        raise RequestError("request.expired", f"request {request_id} has expired")
    return _transition(
        root_path,
        request_id,
        allowed_from=("pending",),
        target="cancelled",
        error="cancelled by requester",
        actor=actor,
    )


__all__ = [
    "OPERATIONS",
    "REQUEST_SCHEMA_VERSION",
    "SESSION_SCHEMA_VERSION",
    "USER_PROMPT_KINDS",
    "RequestError",
    "cancel_request",
    "create_desktop_session",
    "create_request",
    "decide_request",
    "end_desktop_session",
    "find_operator_requests",
    "get_request",
    "list_requests",
    "requests_dir",
    "root_key",
    "sessions_dir",
    "validate_desktop_session",
]
