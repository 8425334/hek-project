"""Skills Creator drafts, validation and transactional creation."""

from __future__ import annotations

import json
import os
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ...kernel.apply import bind_plan
from ...kernel.operation import Action, Plan
from ...kernel.paths import is_path_link
from ...kernel.plan_store import apply_stored_plan, load_plan_record, save_plan
from . import risk, service, static_safety, store

CREATE_APPLY_OPERATION = "skill.create.apply"
DEFAULT_APPROVAL_TTL_SECONDS = 3600


def _utc_after(seconds: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=int(seconds))).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def _is_expired_value(value: object) -> bool:
    if not isinstance(value, str) or not value:
        return False
    try:
        expires = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return False
    return datetime.now(timezone.utc) >= expires


def new_approval_reference() -> str:
    return "approval-" + secrets.token_urlsafe(24)


def _first_blocked(diagnostics: list[dict[str, Any]]) -> dict[str, Any]:
    for item in diagnostics:
        if isinstance(item, dict):
            return item
    return store.diag("skill.draft-invalid", "skill draft operation blocked")


def _blocked_plan(
    diagnostics: list[dict[str, Any]],
    *,
    default_code: str = "skill.draft-invalid",
    **extra: Any,
) -> dict[str, Any]:
    first = _first_blocked(diagnostics)
    code = str(first.get("code") or default_code)
    message = str(first.get("message") or "skill draft operation blocked")
    return {
        "status": "blocked",
        "exit_code": 2,
        "ok": False,
        "blocked": True,
        "plan_id": None,
        "error_code": code,
        "errors": [message],
        "diagnostics": diagnostics or [first],
        **extra,
    }


def _scope_context(scope: str, project_root: Path | str | None) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    return service._scope_context(scope, project_root)


def _normalize_files(files: Any) -> tuple[dict[str, bytes] | None, list[dict[str, Any]]]:
    if not isinstance(files, dict) or not files:
        return None, [store.diag("skill.draft-invalid", "draft files must be a non-empty object")]
    if len(files) > store.MAX_DRAFT_FILES:
        return None, [store.diag("skill.pack-too-many-files", f"draft has more than {store.MAX_DRAFT_FILES} files")]
    normalized: dict[str, bytes] = {}
    total = 0
    for relative, content in files.items():
        if not isinstance(relative, str) or not relative:
            return None, [store.diag("skill.path-invalid", "draft file paths must be non-empty strings")]
        if isinstance(content, bytes):
            raw = content
        elif isinstance(content, str):
            raw = content.encode("utf-8")
        else:
            return None, [store.diag("skill.draft-invalid", f"draft file content must be text: {relative}", file=relative)]
        if len(raw) > store.MAX_DRAFT_FILE_BYTES:
            return None, [store.diag("skill.pack-too-large", f"draft file exceeds {store.MAX_DRAFT_FILE_BYTES} bytes: {relative}", file=relative)]
        total += len(raw)
        if total > store.MAX_DRAFT_TOTAL_BYTES:
            return None, [store.diag("skill.pack-too-large", f"draft exceeds {store.MAX_DRAFT_TOTAL_BYTES} bytes of content")]
        normalized[relative] = raw
    return normalized, []


def _safety_summary(manifest: dict[str, Any]) -> dict[str, Any]:
    safety = manifest.get("safety") if isinstance(manifest.get("safety"), dict) else {}
    if not safety:
        return {}
    return {
        "environments": {
            env_id: {
                "level": env.get("level", ""),
                "read_only": bool(env.get("read_only")),
                "requires_approval": bool(env.get("requires_approval")),
                "allowed_operations": list(env.get("allowed_operations") or []),
                "forbidden_operations": list(env.get("forbidden_operations") or []),
                "limits": dict(env.get("limits") or {}),
                "target_requirements": list(env.get("target_requirements") or []),
            }
            for env_id, env in (safety.get("environments") or {}).items()
            if isinstance(env, dict)
        },
        "actions": [dict(item) for item in safety.get("actions") or [] if isinstance(item, dict)],
        "scripts": [dict(item) for item in safety.get("scripts") or [] if isinstance(item, dict)],
    }


def _validate_draft_files(
    scope: str,
    project_root: Path | str | None,
    files: Any,
) -> tuple[dict[str, Any] | None, dict[str, bytes] | None, list[dict[str, Any]]]:
    ctx, scope_diagnostics = _scope_context(scope, project_root)
    if ctx is None or any(item.get("level") == "blocked" for item in scope_diagnostics):
        return None, None, scope_diagnostics or [store.diag("skill.scope-invalid", "invalid skill scope")]
    raw_files, file_diagnostics = _normalize_files(files)
    if file_diagnostics:
        return None, None, file_diagnostics
    assert raw_files is not None
    manifest, manifest_diagnostics = store.validate_pack(raw_files)
    if manifest is None:
        return None, None, manifest_diagnostics
    static_diagnostics = static_safety.analyze_draft(manifest, raw_files)
    if static_diagnostics:
        return None, None, static_diagnostics
    name = str(manifest.get("name") or "")
    state = ctx["state"]
    state_skills = state.get("skills") if isinstance(state.get("skills"), dict) else {}
    pack_dir = Path(ctx["root"]) / ctx["plugins_prefix"] / name
    if name in state_skills or pack_dir.exists():
        return None, None, [
            store.diag(
                "skill.name-conflict",
                f"skill already exists in the {ctx['scope']} scope: {name}",
                remedy="choose a different skill name or remove the existing skill first",
            )
        ]
    return manifest, raw_files, []


def validate_skill_draft(
    *,
    scope: str = "global",
    project_root: Path | str | None = None,
    files: Any = None,
) -> dict[str, Any]:
    manifest, raw_files, diagnostics = _validate_draft_files(scope, project_root, files)
    if diagnostics or manifest is None or raw_files is None:
        first = _first_blocked(diagnostics)
        return store.blocked(
            str(first.get("code") or "skill.draft-invalid"),
            str(first.get("message") or "invalid skill draft"),
            diagnostics=diagnostics,
            data={"diagnostics": diagnostics},
        )
    preview = service._preview_summary(
        manifest,
        raw_files,
        scope=str(scope or "global").strip().lower(),
        update=False,
    )
    preview["safety"] = _safety_summary(manifest)
    risk_summary = risk.build_risk_summary(
        manifest, raw_files, source_type="draft", diagnostics=diagnostics
    )
    return store.ok(
        valid=True,
        name=manifest["name"],
        version=manifest["version"],
        description=manifest["description"],
        content_digest=risk_summary["content_digest"],
        risk_summary=risk_summary,
        files=[
            {"path": relative, "bytes": len(raw_files[relative])}
            for relative in sorted(raw_files)
        ],
        scripts=preview.get("scripts") or [],
        actions=preview.get("actions") or [],
        env_required=preview.get("env_required") or [],
        safety=_safety_summary(manifest),
        safety_summary=_safety_summary(manifest),
    )


def _draft_record(
    *,
    scope: str,
    project_root: str,
    files: dict[str, str],
    manifest: dict[str, Any],
    session_id: str = "",
    conversation_id: str = "",
    request_id: str = "",
    risk_summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    summary = risk_summary if isinstance(risk_summary, dict) else {}
    return {
        "schema_version": 1,
        "draft_id": f"draft-{uuid.uuid4().hex[:16]}",
        "status": "pending",
        "scope": scope,
        "project_root": project_root,
        "session_id": str(session_id or ""),
        "conversation_id": str(conversation_id or ""),
        "request_id": str(request_id or ""),
        "request_root": "",
        "approval_reference": new_approval_reference(),
        "content_digest": str(summary.get("content_digest") or manifest.get("digest") or ""),
        "risk_summary": summary,
        "expires_at": _utc_after(DEFAULT_APPROVAL_TTL_SECONDS),
        "name": str(manifest["name"]),
        "version": str(manifest["version"]),
        "description": str(manifest["description"]),
        "files": files,
        "safety_policy": _safety_summary(manifest),
        "summary": {
            "name": str(manifest["name"]),
            "version": str(manifest["version"]),
            "description": str(manifest["description"]),
            "scope": scope,
            "scripts": [
                {
                    "id": script["id"],
                    "risk": script.get("risk", "read"),
                    "env_required": list(script.get("env_required") or []),
                    "timeout_seconds": script.get("timeout_seconds", 60),
                }
                for script in manifest.get("scripts") or []
            ],
            "actions": [
                {
                    "id": f"{manifest['name']}.{action['id']}",
                    "action_id": action["id"],
                    "kind": action.get("kind", "prompt"),
                    "icon": action.get("icon"),
                    "order": action.get("order", 100),
                }
                for action in manifest.get("actions") or []
            ],
            "env_required": sorted(
                {
                    env_name
                    for script in manifest.get("scripts") or []
                    for env_name in (script.get("env_required") or [])
                }
            ),
            "safety": _safety_summary(manifest),
        },
        "created_at": store.now_iso(),
        "updated_at": store.now_iso(),
        "installed_at": None,
    }


def _cleanup_old_drafts() -> None:
    root = store.global_drafts_dir()
    if not root.is_dir():
        return
    try:
        paths = sorted(
            (path for path in root.glob("draft-*.json") if path.is_file() and not is_path_link(path)),
            key=lambda path: path.stat().st_mtime,
        )
    except OSError:
        return
    for path in paths[: max(0, len(paths) - store.MAX_DRAFT_COUNT)]:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def _write_draft(payload: dict[str, Any]) -> Path:
    path = store.draft_path(str(payload["draft_id"]))
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if len(data.encode("utf-8")) > store.MAX_DRAFT_JSON_BYTES:
        raise ValueError("draft payload is too large")
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(data, encoding="utf-8")
    try:
        os.chmod(temp, 0o600)
    except OSError:
        pass
    os.replace(temp, path)
    return path


def load_draft(draft_id: str) -> dict[str, Any] | None:
    try:
        path = store.draft_path(str(draft_id or ""))
    except ValueError:
        return None
    if not path.is_file() or is_path_link(path):
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict) or payload.get("draft_id") != draft_id:
        return None
    return payload


def cancel_draft(draft_id: str) -> bool:
    draft = load_draft(draft_id)
    if draft is None:
        return False
    draft["status"] = "cancelled"
    draft["updated_at"] = store.now_iso()
    try:
        _write_draft(draft)
    except (OSError, ValueError):
        return False
    return True


def bind_draft_request(
    draft_id: str,
    request_id: str,
    *,
    session_id: str = "",
    request_root: str = "",
) -> bool:
    draft = load_draft(draft_id)
    if draft is None:
        return False
    draft["request_id"] = str(request_id or "")
    draft["request_root"] = str(request_root or "")
    if session_id:
        draft["session_id"] = str(session_id)
    draft["updated_at"] = store.now_iso()
    try:
        _write_draft(draft)
    except (OSError, ValueError):
        return False
    return True


def delete_draft(draft_id: str) -> bool:
    try:
        path = store.draft_path(str(draft_id or ""))
    except ValueError:
        return False
    try:
        path.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def create_draft(
    *,
    scope: str = "global",
    project_root: Path | str | None = None,
    files: Any = None,
    summary: dict[str, Any] | None = None,
    session_id: str = "",
    conversation_id: str = "",
    request_id: str = "",
) -> dict[str, Any]:
    manifest, raw_files, diagnostics = _validate_draft_files(scope, project_root, files)
    if diagnostics or manifest is None or raw_files is None:
        first = _first_blocked(diagnostics)
        return store.blocked(
            str(first.get("code") or "skill.draft-invalid"),
            str(first.get("message") or "invalid skill draft"),
            diagnostics=diagnostics,
            data={"diagnostics": diagnostics},
        )
    ctx, _scope_diagnostics = _scope_context(scope, project_root)
    assert ctx is not None
    project_root_text = str(ctx["root"]) if ctx["scope"] == "project" else ""
    text_files = {
        relative: raw_files[relative].decode("utf-8")
        for relative in sorted(raw_files)
    }
    risk_summary = risk.build_risk_summary(manifest, raw_files, source_type="draft")
    draft = _draft_record(
        scope=ctx["scope"],
        project_root=project_root_text,
        files=text_files,
        manifest=manifest,
        session_id=session_id,
        conversation_id=conversation_id,
        request_id=request_id,
        risk_summary=risk_summary,
    )
    if isinstance(summary, dict) and summary:
        draft["summary"]["request_summary"] = {
            str(key): str(value)[:500]
            for key, value in summary.items()
            if isinstance(value, (str, int, float, bool))
        }
    try:
        _write_draft(draft)
        _cleanup_old_drafts()
    except (OSError, ValueError) as exc:
        return store.blocked("skill.draft-invalid", f"cannot store skill draft: {exc}")
    preview = service._preview_summary(
        manifest,
        raw_files,
        scope=ctx["scope"],
        update=False,
    )
    preview["safety"] = _safety_summary(manifest)
    return store.ok(
        draft_id=draft["draft_id"],
        scope=ctx["scope"],
        name=draft["name"],
        version=draft["version"],
        description=draft["description"],
        summary=draft["summary"],
        preview=preview,
        approval_reference=draft["approval_reference"],
        content_digest=draft["content_digest"],
        risk_summary=draft["risk_summary"],
        expires_at=draft["expires_at"],
        requires_explicit_approval=bool(
            draft["risk_summary"].get("requires_explicit_approval")
        ),
        safety=_safety_summary(manifest),
        safety_summary=_safety_summary(manifest),
        files=[
            {"path": relative, "bytes": len(raw_files[relative])}
            for relative in sorted(raw_files)
        ],
        validation={"ok": True, "diagnostics": []},
    )


def _require_draft_binding(
    draft: dict[str, Any],
    *,
    session_id: str = "",
    approval_reference: str = "",
) -> list[dict[str, Any]]:
    if draft.get("status") != "pending":
        return [store.diag("skill.draft-not-found", f"skill draft is not pending: {draft.get('draft_id')}")]
    draft_expires = draft.get("expires_at")
    if _is_expired_value(draft_expires):
        return [
            store.diag(
                "skill.draft-not-found",
                f"skill draft has expired: {draft.get('draft_id')}",
            )
        ]
    bound_session = str(draft.get("session_id") or "")
    if bound_session and session_id and bound_session != session_id:
        return [store.diag("skill.approval-invalid", "skill draft belongs to a different Desktop session")]
    request_id = str(draft.get("request_id") or "")
    if request_id:
        request_root = str(draft.get("request_root") or "")
        if not request_root:
            return [
                store.diag(
                    "skill.draft-not-found",
                    f"skill draft confirmation request cannot be verified: {request_id}",
                )
            ]
        try:
            from .. import desktop_requests

            record = desktop_requests.get_request(request_root, request_id)
        except Exception:  # noqa: BLE001
            return [
                store.diag(
                    "skill.draft-not-found",
                    f"skill draft confirmation request was not found: {request_id}",
                )
            ]
        status = str(record.get("status") or "")
        if status != "pending":
            return [
                store.diag(
                    "skill.draft-not-found",
                    f"skill draft confirmation request is {status or 'unavailable'}: {request_id}",
                )
            ]
        request_session = str(record.get("session_id") or "")
        if request_session and session_id and request_session != session_id:
            return [
                store.diag(
                    "skill.approval-invalid",
                    "skill draft confirmation request belongs to a different Desktop session",
                )
            ]
        params = record.get("params") if isinstance(record.get("params"), dict) else {}
        req_reference = str(
            record.get("approval_reference") or params.get("approval_reference") or ""
        )
        req_digest = str(
            record.get("content_digest") or params.get("content_digest") or ""
        )
        if req_reference:
            draft_reference = str(draft.get("approval_reference") or "")
            if draft_reference and draft_reference != req_reference:
                return [
                    store.diag(
                        "skill.approval-invalid",
                        "skill draft approval reference does not match the pending request",
                    )
                ]
            if not approval_reference:
                return [
                    store.diag(
                        "skill.approval-invalid",
                        "approval_reference is required for this skill draft",
                    )
                ]
            if approval_reference != req_reference:
                return [
                    store.diag(
                        "skill.approval-invalid",
                        "approval_reference does not match the pending request",
                    )
                ]
        if req_digest:
            draft_digest = str(draft.get("content_digest") or "")
            if draft_digest and draft_digest != req_digest:
                return [
                    store.diag(
                        "skill.approval-invalid",
                        "skill draft content digest does not match the pending request",
                    )
                ]
    return []


def skill_create_plan(
    draft_id: str,
    *,
    scope: str | None = None,
    project_root: Path | str | None = None,
    session_id: str = "",
    approval_reference: str = "",
) -> dict[str, Any]:
    draft = load_draft(draft_id)
    if draft is None:
        return _blocked_plan([store.diag("skill.draft-not-found", f"skill draft not found: {draft_id}")])
    binding_diagnostics = _require_draft_binding(
        draft, session_id=session_id, approval_reference=approval_reference
    )
    if binding_diagnostics:
        return _blocked_plan(binding_diagnostics)
    selected_scope = str(scope or draft.get("scope") or "global").strip().lower()
    if selected_scope != str(draft.get("scope") or "global"):
        return _blocked_plan([store.diag("skill.scope-invalid", f"draft scope {draft.get('scope')!r} does not match requested scope {selected_scope!r}")])
    draft_root = str(draft.get("project_root") or "") or None
    selected_root = project_root if selected_scope == "project" else None
    if selected_scope == "project" and selected_root and draft_root:
        try:
            if os.path.normcase(str(Path(selected_root).resolve())) != os.path.normcase(str(Path(draft_root).resolve())):
                return _blocked_plan([store.diag("skill.scope-invalid", "draft project root does not match the requested project")])
        except OSError:
            pass
    if selected_scope == "project" and not draft_root and selected_root:
        draft_root = str(selected_root)
    files = draft.get("files")
    manifest, raw_files, diagnostics = _validate_draft_files(selected_scope, draft_root, files)
    if diagnostics or manifest is None or raw_files is None:
        return _blocked_plan(diagnostics or [store.diag("skill.draft-invalid", "invalid skill draft")], scope=selected_scope)
    computed_digest = str(manifest.get("digest") or "")
    stored_digest = str(draft.get("content_digest") or "")
    if stored_digest and computed_digest != stored_digest:
        return _blocked_plan(
            [
                store.diag(
                    "plan.changed",
                    "skill draft content changed after proposal; request a new review",
                )
            ],
            scope=selected_scope,
        )
    risk_summary = risk.build_risk_summary(manifest, raw_files, source_type="draft")
    ctx, scope_diagnostics = _scope_context(selected_scope, draft_root)
    if ctx is None or any(item.get("level") == "blocked" for item in scope_diagnostics):
        return _blocked_plan(scope_diagnostics or [store.diag("skill.scope-invalid", "invalid skill scope")], scope=selected_scope)
    name = str(manifest["name"])
    prefix = f"{ctx['plugins_prefix']}/{name}"
    actions: list[Action] = []
    for relative in sorted(raw_files):
        actions.append(
            Action(
                kind="create",
                target=f"{prefix}/{relative}",
                reason=f"install generated skill {name} file {relative}",
                content=raw_files[relative].decode("utf-8"),
            )
        )
    state = ctx["state"]
    state_skills = state.get("skills") if isinstance(state.get("skills"), dict) else {}
    entry = {
        "version": manifest["version"],
        "digest": manifest["digest"],
        "files": dict(manifest["files"]),
        "enabled": True,
        "installed_at": store.now_iso(),
        "updated_at": store.now_iso(),
    }
    new_state = {
        "schema_version": 1,
        "skills": {**state_skills, name: entry},
        "disabled_actions": list(state.get("disabled_actions") or []),
    }
    actions.append(service._state_action(ctx, new_state, f"record skill {name} state ({ctx['scope']})"))
    env_required: list[str] = []
    for script in manifest.get("scripts") or []:
        for env_name in script.get("env_required") or []:
            if env_name not in env_required:
                env_required.append(env_name)
    _values, missing_env = store.resolve_env_values(name, env_required)
    plan = Plan(
        schema_version=1,
        status="preview",
        project_root=str(ctx["root"]),
        tier=2,
        actions=actions,
        warnings=(
            [store.diag("skill.env-missing", f"missing required environment variable(s) for {name}: {', '.join(missing_env)}", level="warning")]
            if missing_env
            else []
        ),
        errors=[],
    )
    bind_plan(plan, Path(ctx["root"]))
    preview = service._preview_summary(
        manifest,
        raw_files,
        scope=ctx["scope"],
        update=False,
        missing_env=missing_env,
    )
    preview["safety"] = _safety_summary(manifest)
    preview["risk_summary"] = risk_summary
    effective_reference = str(
        draft.get("approval_reference") or approval_reference or ""
    )
    extra = {
        "operation_kind": "create",
        "scope": ctx["scope"],
        "project_root": str(ctx["root"]) if ctx["scope"] == "project" else "",
        "draft_id": str(draft["draft_id"]),
        "request_id": str(draft.get("request_id") or ""),
        "session_id": str(draft.get("session_id") or ""),
        "approval_reference": effective_reference,
        "content_digest": computed_digest,
        "risk_summary": risk_summary,
        "preview": preview,
    }
    save_plan(Path(ctx["root"]), plan, operation=CREATE_APPLY_OPERATION, extra=extra)
    return {
        "status": "preview",
        "exit_code": 0,
        "ok": True,
        "blocked": False,
        "operation": "skill.create.plan",
        "scope": ctx["scope"],
        "plan_id": plan.plan_id,
        "draft_id": str(draft["draft_id"]),
        "approval_reference": effective_reference,
        "content_digest": computed_digest,
        "risk_summary": risk_summary,
        "expires_at": str(draft.get("expires_at") or ""),
        "plan": plan.to_dict(),
        "preview": preview,
        "diagnostics": list(plan.warnings),
    }


def skill_create_apply(
    plan_id: str,
    *,
    confirm: bool = False,
    scope: str | None = None,
    project_root: Path | str | None = None,
    session_id: str = "",
    draft_id: str = "",
    approval_reference: str = "",
) -> dict[str, Any]:
    if confirm is not True:
        return store.blocked("operation.confirm-required", "apply requires explicit confirmation (confirm=true)")
    plan_record = None
    for candidate_root in {
        str(Path(project_root).resolve()) if project_root else "",
        str(store.global_plan_root()),
    }:
        if not candidate_root:
            continue
        try:
            plan_record = load_plan_record(Path(candidate_root), str(plan_id or ""))
        except Exception:  # noqa: BLE001
            plan_record = None
        if plan_record is not None:
            break
    if plan_record is None:
        return store.blocked("operation.not-found", f"skill create plan not found: {plan_id}")
    extra = plan_record.get("extra") if isinstance(plan_record.get("extra"), dict) else {}
    if plan_record.get("operation") != CREATE_APPLY_OPERATION:
        return store.blocked("operation.not-found", f"skill create plan not found: {plan_id}")
    expected_scope = str(extra.get("scope") or "global")
    if scope and str(scope).strip().lower() != expected_scope:
        return store.blocked("skill.scope-invalid", f"plan belongs to scope {expected_scope}, not {scope}")
    if draft_id and str(extra.get("draft_id") or "") != draft_id:
        return store.blocked("skill.draft-invalid", "plan does not match the requested draft")
    bound_draft_id = str(extra.get("draft_id") or "")
    draft = load_draft(bound_draft_id)
    if draft is None:
        return store.blocked("skill.draft-not-found", f"skill draft not found: {bound_draft_id}")
    binding_diagnostics = _require_draft_binding(
        draft, session_id=session_id, approval_reference=approval_reference
    )
    if binding_diagnostics:
        return _blocked_plan(binding_diagnostics)
    if draft.get("status") != "pending":
        return store.blocked("skill.draft-not-found", f"skill draft is not pending: {bound_draft_id}")
    plan_reference = str(extra.get("approval_reference") or "")
    if plan_reference:
        draft_reference = str(draft.get("approval_reference") or "")
        if draft_reference and draft_reference != plan_reference:
            return store.blocked(
                "skill.approval-invalid",
                "plan approval reference no longer matches the skill draft",
            )
        if approval_reference and approval_reference != plan_reference:
            return store.blocked(
                "skill.approval-invalid",
                "approval_reference does not match the skill create plan",
            )
    plan_digest = str(extra.get("content_digest") or "")
    draft_digest = str(draft.get("content_digest") or "")
    if plan_digest and draft_digest and plan_digest != draft_digest:
        return store.blocked(
            "plan.changed",
            "skill draft content changed after planning; create a new plan",
        )
    ctx, scope_diagnostics = _scope_context(
        expected_scope,
        extra.get("project_root") or project_root,
    )
    if ctx is None or any(item.get("level") == "blocked" for item in scope_diagnostics):
        return _blocked_plan(scope_diagnostics or [store.diag("skill.scope-invalid", "invalid skill scope")], scope=expected_scope)
    root = Path(ctx["root"])
    result = apply_stored_plan(root, str(plan_id or ""), operation=CREATE_APPLY_OPERATION)
    response = service._apply_result("skill.create.apply", result)
    if not response.get("ok"):
        service._cleanup_empty_pack_dir(ctx, str(draft.get("name") or ""))
        return response
    draft["status"] = "installed"
    draft["installed_at"] = store.now_iso()
    draft["updated_at"] = store.now_iso()
    draft["plan_id"] = str(plan_id or "")
    receipt = response.get("receipt") if isinstance(response.get("receipt"), dict) else {}
    receipt_id = str(response.get("receipt_id") or receipt.get("receipt_id") or Path(str(receipt.get("receipt_path") or "")).stem or "")
    if receipt_id:
        draft["receipt_id"] = receipt_id
    try:
        _write_draft(draft)
    except (OSError, ValueError):
        pass
    request_id = str(draft.get("request_id") or "")
    if request_id:
        try:
            from .. import desktop_requests

            request_root = str(draft.get("request_root") or "") or str(root)
            desktop_requests.decide_request(
                request_root,
                request_id,
                "approved",
                result={
                    "draft_id": draft["draft_id"],
                    "plan_id": str(plan_id or ""),
                    "receipt_id": receipt_id,
                    "name": draft.get("name"),
                    "scope": expected_scope,
                    "approval_reference": str(draft.get("approval_reference") or ""),
                    "content_digest": str(draft.get("content_digest") or ""),
                    "risk_summary": draft.get("risk_summary") or {},
                    "result_source": "user",
                },
                actor="desktop-gui",
            )
        except Exception:  # noqa: BLE001 - request may already be decided
            pass
    response["draft_id"] = draft["draft_id"]
    if receipt_id:
        response["receipt_id"] = receipt_id
    response["draft_status"] = "installed"
    response["preview"] = extra.get("preview")
    response["scope"] = expected_scope
    response["approval_reference"] = str(draft.get("approval_reference") or "")
    response["content_digest"] = str(draft.get("content_digest") or "")
    response["risk_summary"] = draft.get("risk_summary") or extra.get("risk_summary") or {}
    return response


__all__ = [
    "CREATE_APPLY_OPERATION",
    "bind_draft_request",
    "cancel_draft",
    "create_draft",
    "delete_draft",
    "load_draft",
    "new_approval_reference",
    "skill_create_apply",
    "skill_create_plan",
    "validate_skill_draft",
]
