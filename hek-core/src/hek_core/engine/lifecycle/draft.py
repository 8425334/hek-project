"""Read-only validation and preview for pre-creation requirement drafts."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from ...contracts import validate as validate_contract
from ..workflow.profiles import PROFILE_IDS, PROFILE_RULES, normalize_profile, profile_rules
from .workspace import resolve_workspace_context

DRAFT_SCHEMA = "requirement-draft.v1"
_DRAFT_KINDS = "requirement-draft"
_WORKSPACE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")
_MAX_CHANGE_ID = 64
_MAX_DESCRIPTION = 2000
_MAX_GOAL = 1000
_MAX_SUMMARY = 4000
_MAX_MEMBERS = 32
_MAX_PATH = 1024
_DRAFT_FIELDS = (
    "change_id",
    "description",
    "goal",
    "summary",
    "profile",
    "workspace_id",
    "member_paths",
)


def _diag(
    code: str,
    message: str,
    *,
    level: str = "blocked",
    remedy: str | None = None,
    area: str = "lifecycle",
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "code": code,
        "level": level,
        "area": area,
        "message": message,
    }
    if remedy:
        item["remedy"] = remedy
    return item


def _blocked(diagnostics: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    first = diagnostics[0] if diagnostics else _diag("requirement.draft-invalid", "invalid draft")
    payload: dict[str, Any] = {
        "status": "blocked",
        "exit_code": 2,
        "ok": False,
        "error_code": first.get("code"),
        "errors": [str(item.get("message") or item.get("code")) for item in diagnostics],
        "diagnostics": diagnostics,
    }
    payload.update(extra)
    return payload


def _invalid(message: str, **extra: Any) -> dict[str, Any]:
    return _blocked([_diag("requirement.draft-invalid", message)], **extra)


def _normalized_payload(draft: object) -> tuple[dict[str, Any] | None, str | None]:
    if not isinstance(draft, dict):
        return None, "draft must be an object"
    unknown = [
        key
        for key in draft
        if key
        not in set(_DRAFT_FIELDS) | {"schema_version", "kind"}
    ]
    if unknown:
        return None, f"unknown draft fields: {', '.join(sorted(str(k) for k in unknown))}"
    schema_version = draft.get("schema_version", 1)
    if isinstance(schema_version, bool) or schema_version != 1:
        return None, "schema_version must be 1"
    kind = draft.get("kind", _DRAFT_KINDS)
    if kind != _DRAFT_KINDS:
        return None, "kind must be requirement-draft"
    payload: dict[str, Any] = {
        "schema_version": 1,
        "kind": _DRAFT_KINDS,
    }
    for field in _DRAFT_FIELDS:
        if field in draft and draft[field] is not None:
            payload[field] = draft[field]
    return payload, None


def _bounded_text(
    raw: object, field: str, *, required: bool, limit: int
) -> tuple[str | None, str | None]:
    if raw is None:
        if required:
            return None, f"{field} is required"
        return None, None
    if not isinstance(raw, str):
        return None, f"{field} must be a string"
    text = raw.strip()
    if required and not text:
        return None, f"{field} must be a non-empty string"
    if len(text) > limit:
        return None, f"{field} must be at most {limit} characters"
    return (text or None), None


def validate_requirement_draft(
    project_root: Path | str,
    draft: dict[str, Any] | object,
    *,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """Validate and preview a requirement draft without writing anything."""
    from .service import (
        LifecycleError,
        _adapter_ready,
        _derive_member_change_id,
        validate_change_id,
    )

    root = Path(project_root).resolve()
    payload, problem = _normalized_payload(draft)
    if problem is not None or payload is None:
        return _invalid(problem or "draft must be an object")

    contract_errors = validate_contract(DRAFT_SCHEMA, payload)
    if contract_errors:
        first = contract_errors[0]
        return _invalid(f"draft contract invalid: {first}")

    change_id_raw, error = _bounded_text(
        payload.get("change_id"), "change_id", required=True, limit=_MAX_CHANGE_ID
    )
    if error:
        return _invalid(error)
    try:
        rid = validate_change_id(change_id_raw)
    except LifecycleError as exc:
        return _invalid(str(exc))

    description, error = _bounded_text(
        payload.get("description"),
        "description",
        required=True,
        limit=_MAX_DESCRIPTION,
    )
    if error:
        return _invalid(error)
    summary, error = _bounded_text(
        payload.get("summary"), "summary", required=True, limit=_MAX_SUMMARY
    )
    if error:
        return _invalid(error)
    goal, error = _bounded_text(
        payload.get("goal"), "goal", required=False, limit=_MAX_GOAL
    )
    if error:
        return _invalid(error)

    raw_profile = payload.get("profile")
    selected_profile: str | None = None
    if raw_profile is not None:
        if not isinstance(raw_profile, str):
            return _invalid("profile must be one of simple, standard or strict")
        selected_profile = normalize_profile(raw_profile)
        if selected_profile is None:
            return _invalid(
                f"unknown workflow profile: {raw_profile!r} (expected one of {', '.join(PROFILE_IDS)})"
            )

    raw_workspace = payload.get("workspace_id", workspace_id)
    normalized_workspace: str | None = None
    if raw_workspace is not None:
        if not isinstance(raw_workspace, str) or not _WORKSPACE_ID_RE.match(
            raw_workspace.strip()
        ):
            return _invalid(
                "workspace_id must be 2-64 lowercase letters, digits or hyphens"
            )
        normalized_workspace = raw_workspace.strip()

    raw_members = payload.get("member_paths")
    raw_members = raw_members if isinstance(raw_members, list) else []
    if len(raw_members) > _MAX_MEMBERS:
        return _invalid(f"member_paths must have at most {_MAX_MEMBERS} items")
    member_texts: list[str] = []
    for index, item in enumerate(raw_members):
        if not isinstance(item, str) or not item.strip():
            return _invalid(f"member_paths[{index}] must be a non-empty string")
        text = item.strip()
        if len(text) > _MAX_PATH:
            return _invalid(f"member_paths[{index}] must be at most {_MAX_PATH} characters")
        member_texts.append(text)

    if selected_profile == "simple" and member_texts:
        return _blocked(
            [
                _diag(
                    "workflow.simple-multi-repo-unsupported",
                    "the simple workflow profile supports single-project requirements only",
                )
            ]
        )

    if not (root / "openspec" / "config.yaml").is_file():
        return _blocked(
            [
                _diag(
                    "project.not-initialized",
                    "openspec/config.yaml is missing; initialize the project in HEK Desktop first",
                )
            ]
        )

    adapter, adapter_diagnostics = _adapter_ready(root)
    if adapter is None:
        return _blocked(list(adapter_diagnostics or [_diag("openspec.missing", "OpenSpec CLI is not available")]))

    effective_schema = (
        str(profile_rules(selected_profile)["schema"])
        if selected_profile is not None
        else "harness-engineering"
    )
    rules = dict(PROFILE_RULES.get(selected_profile or "legacy", PROFILE_RULES["standard"]))
    requested_paths = [root]
    for raw in member_texts:
        try:
            requested_paths.append(Path(raw).resolve())
        except OSError:
            return _blocked(
                [_diag("project.root-missing", f"member project path is invalid: {raw}")]
            )
    participants: list[Path] = []
    for path in requested_paths:
        if path not in participants:
            participants.append(path)

    diagnostics: list[dict[str, Any]] = []
    preview: dict[str, Any] = {
        "schema_version": 1,
        "kind": _DRAFT_KINDS,
        "change_id": rid,
        "description": description,
        "goal": goal,
        "summary": summary,
        "profile": selected_profile,
        "suggested_profile": selected_profile,
        "workspace_id": normalized_workspace,
        "effective_schema": effective_schema,
        "profile_rules": rules,
        "mode": "single",
        "coordinator": {
            "unit_id": None,
            "change_id": rid,
            "path": str(root),
        },
        "member_changes": [],
    }

    if len(participants) == 1:
        change = root / "openspec" / "changes" / rid
        if change.exists():
            diagnostics.append(
                _diag(
                    "requirement.draft-conflict",
                    f"change already exists: openspec/changes/{rid}",
                )
            )
        if diagnostics:
            return _blocked(diagnostics, **preview)
        return {
            "status": "ok",
            "exit_code": 0,
            "ok": True,
            "errors": [],
            "diagnostics": [],
            **preview,
        }

    # Multi-repo draft preview mirrors create_requirement's membership rules.
    context = resolve_workspace_context(root, normalized_workspace)
    if not context.get("ok"):
        return _blocked(
            [
                _diag(
                    str(context.get("error_code") or "workspace.invalid"),
                    str(context.get("error") or "workspace context unavailable"),
                )
            ],
            **preview,
        )
    ws = str(context["workspace_id"])
    primary_path = Path(context["primary_path"])
    primary_unit = str(context["primary_unit_id"])
    projects_map: dict[str, Path] = dict(context["projects"])
    from ..federation.identity import load_identity, membership_for

    preview["workspace_id"] = ws
    preview["mode"] = "multi"
    preview["coordinator"] = {
        "unit_id": primary_unit,
        "change_id": rid,
        "path": str(primary_path),
    }

    for path in participants:
        if not path.is_dir():
            diagnostics.append(
                _diag("project.root-missing", f"member project directory does not exist: {path}")
            )
            continue
        try:
            identity = load_identity(path)
        except Exception as exc:  # noqa: BLE001
            diagnostics.append(
                _diag("workspace.identity-missing", f"member identity is invalid for {path}: {exc}")
            )
            continue
        if membership_for(identity, ws) is None:
            diagnostics.append(
                _diag(
                    "workspace.membership-invalid",
                    f"{path.name} is not a member of workspace {ws}",
                )
            )
            continue
        unit_id = str(identity.get("unit_id") or "").strip()
        if not unit_id:
            diagnostics.append(
                _diag(
                    "workspace.identity-missing",
                    f"member identity has no unit_id: {path}",
                )
            )
            continue
        projects_map[unit_id] = path

    implementation = [
        (unit_id, path)
        for unit_id, path in projects_map.items()
        if path in participants and path != primary_path
    ]
    if not implementation and not diagnostics:
        diagnostics.append(
            _diag(
                "requirement.members-required",
                "select at least one non-primary project for a multi-repo requirement",
            )
        )

    coord_dir = primary_path / "openspec" / "changes" / rid
    if coord_dir.exists():
        diagnostics.append(
            _diag(
                "requirement.draft-conflict",
                f"change already exists in primary: {rid}",
            )
        )
    used_ids = {rid}
    member_changes: list[dict[str, Any]] = []
    for unit_id, path in sorted(implementation, key=lambda item: item[0]):
        member_id = _derive_member_change_id(rid, unit_id, used_ids)
        if (path / "openspec" / "changes" / member_id).exists():
            diagnostics.append(
                _diag(
                    "requirement.draft-conflict",
                    f"change already exists in {path.name}: {member_id}",
                )
            )
        member_changes.append(
            {
                "unit_id": unit_id,
                "change_id": member_id,
                "path": str(path),
            }
        )
    preview["member_changes"] = member_changes
    if diagnostics:
        return _blocked(diagnostics, **preview)
    return {
        "status": "ok",
        "exit_code": 0,
        "ok": True,
        "errors": [],
        "diagnostics": [],
        **preview,
    }


__all__ = ["DRAFT_SCHEMA", "validate_requirement_draft"]
