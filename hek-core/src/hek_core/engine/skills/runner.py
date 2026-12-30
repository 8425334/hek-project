"""Controlled Skill script runner.

Scripts declared in a Skill manifest are executed as Python subprocesses without
a shell, with arguments passed through a temporary JSON file, cwd fixed to the
project root, a bounded timeout/output cap, a minimal environment containing only
declared credentials, redaction of injected secret values, write-risk
confirmation through the existing Desktop ``user.prompt`` confirm queue and
metadata-only Skill audit events.  No pack code is imported into the process.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from ...adapters.storage.jsonio import write_json
from ...contracts import validate_against_schema
from ...kernel.operation import operation_lock
from ...kernel.paths import ensure_safe_target, is_path_link
from ...kernel.process import python_executable, run_command
from ...kernel.redact import redact_text
from . import catalog, env_config, store
from .store import diag

_BASE_ENV_KEYS = (
    "PATH",
    "SYSTEMROOT",
    "WINDIR",
    "HOME",
    "USERPROFILE",
    "TEMP",
    "TMP",
    "LANG",
    "LC_ALL",
)
MAX_OUTPUT_CHARS = 65536
APPROVAL_TITLE_MAX = 200
APPROVAL_MESSAGE_MAX = 2000


def _blocked(
    code: str,
    message: str,
    *,
    data: dict[str, Any] | None = None,
    diagnostics: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "status": "blocked",
        "exit_code": 2,
        "ok": False,
        "error_code": code,
        "errors": [message],
        "diagnostics": diagnostics if diagnostics is not None else [diag(code, message)],
        "data": data if data is not None else {"diagnostics": diagnostics or [diag(code, message)]},
    }


def _ok(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": "ok",
        "exit_code": 0,
        "ok": True,
        "error_code": None,
        "errors": [],
        "diagnostics": [],
        "data": data,
    }


def _pending(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": "pending",
        "exit_code": 0,
        "ok": True,
        "error_code": None,
        "errors": [],
        "diagnostics": [],
        "data": data,
    }


def _record_dir(record: dict[str, Any]) -> Path:
    path = record.get("path")
    if path:
        return Path(path).resolve()
    if record.get("source") == "builtin" and not record.get("legacy"):
        return store.builtin_pack_dir(str(record["name"])).resolve()
    return Path(".").resolve()


def _script_fingerprint(
    skill: str,
    script_id: str,
    script_digest: str,
    arguments: dict[str, Any],
    *,
    environment: str = "",
) -> str:
    payload = json.dumps(
        {
            "skill": skill,
            "script": script_id,
            "script_digest": script_digest,
            "arguments": arguments,
            "environment": str(environment or ""),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _audit(
    root: Path,
    event: str,
    *,
    skill: str,
    version: str,
    script_id: str,
    detail: dict[str, Any],
    actor: str = "",
) -> None:
    from .. import skill_audit

    try:
        skill_audit.record_skill_event(
            root,
            event,
            skill=skill,
            version=version,
            actor=actor or "mcp-agent",
            detail={"script": script_id, **detail},
        )
    except Exception:  # noqa: BLE001 - audit must not break script results
        pass


def _approval_path(request_id: str) -> Path:
    return store.global_approvals_dir() / f"{request_id}.json"


def _valid_request_id(value: str) -> bool:
    if not isinstance(value, str) or not value or len(value) > 128:
        return False
    return all(char.isalnum() or char in "-._" for char in value)


def _arguments_summary(arguments: dict[str, Any], secrets: list[str]) -> str:
    try:
        rendered = json.dumps(arguments, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError):
        rendered = "{}"
    rendered = redact_text(rendered, extra_secrets=secrets)
    if len(rendered) > APPROVAL_MESSAGE_MAX:
        rendered = rendered[: APPROVAL_MESSAGE_MAX - 1].rstrip() + "…"
    return rendered


def _load_script(
    root: Path,
    skill: str,
    script_id: str,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, dict[str, Any] | None]:
    """Return (record, script, error_result)."""
    records, _diagnostics, _disabled_actions = catalog.resolve_records(root, include_disabled=True)
    record = records.get(skill)
    if record is None:
        return None, None, _blocked("skill.not-found", f"unknown skill: {skill}")
    if record.get("enabled") is False:
        return None, None, _blocked("skill.disabled", f"skill is disabled: {skill}")
    manifest = record["manifest"]
    script = next(
        (item for item in manifest.get("scripts") or [] if item.get("id") == script_id),
        None,
    )
    if script is None:
        return None, None, _blocked(
            "skill.script-unknown",
            f"unknown script '{script_id}' for skill '{skill}'",
            data={
                "skill": skill,
                "script": script_id,
                "available_scripts": [item.get("id") for item in manifest.get("scripts") or []],
            },
        )
    if script.get("runtime", "python") != "python":
        return None, None, _blocked(
            "skill.runtime-unsupported",
            f"unsupported script runtime: {script.get('runtime')!r}",
            data={"skill": skill, "script": script_id, "runtime": script.get("runtime")},
        )
    return record, script, None


def _create_approval(
    root: Path,
    record: dict[str, Any],
    script: dict[str, Any],
    *,
    arguments: dict[str, Any],
    resolved_env: dict[str, str],
    script_digest: str,
    args_fingerprint: str,
    requester: str,
    environment: str = "",
    approval_reason: str = "",
) -> dict[str, Any]:
    from .. import desktop_requests

    skill = str(record["name"])
    script_id = str(script["id"])
    session_id = os.environ.get("HEK_DESKTOP_SESSION_ID") or ""
    session_token = os.environ.get("HEK_DESKTOP_SESSION_TOKEN") or ""
    secrets = list(resolved_env.values())
    if approval_reason:
        title = f"{approval_reason}: {skill}/{script_id}"
    else:
        title = f"Run write-risk skill script: {skill}/{script_id}"
    if environment:
        title = f"{title} [{environment}]"
    if len(title) > APPROVAL_TITLE_MAX:
        title = title[:APPROVAL_TITLE_MAX]
    message = f"Arguments: {_arguments_summary(arguments, secrets)}"
    params = {
        "kind": "confirm",
        "title": title[:APPROVAL_TITLE_MAX],
        "message": message[:APPROVAL_MESSAGE_MAX],
        "timeout_seconds": 600,
    }
    try:
        request = desktop_requests.create_request(
            root,
            "user.prompt",
            params,
            requester="hek-skill-run",
            session_id=session_id or None,
            session_token=session_token or None,
        )
    except desktop_requests.RequestError as exc:
        return _blocked(str(exc.code), exc.message)
    except Exception as exc:  # noqa: BLE001 - fail closed on channel errors
        return _blocked("desktop.channel-unavailable", str(exc) or "Desktop session channel is unavailable")
    request_id = str(request.get("request_id") or "")
    if not request_id:
        return _blocked("desktop.channel-unavailable", "Desktop session channel did not return a request id")
    approval_record = {
        "schema_version": 1,
        "request_id": request_id,
        "skill": skill,
        "version": str(record["manifest"].get("version") or ""),
        "script": script_id,
        "script_digest": script_digest,
        "args_fingerprint": args_fingerprint,
        "session_id": str(request.get("session_id") or session_id),
        "project_root": str(root),
        "requester": requester,
        "environment": str(environment or ""),
        "created_at": store.now_iso(),
        "consumed_at": None,
    }
    try:
        write_json(_approval_path(request_id), approval_record)
    except OSError as exc:
        try:
            desktop_requests.cancel_request(root, request_id, actor="hek-skill-run")
        except Exception:  # noqa: BLE001
            pass
        return _blocked("operation.error", f"failed to store skill approval record: {exc}")
    return _pending(
        {
            "status": "pending",
            "request_id": request_id,
            "requires_approval": True,
            "skill": skill,
            "script": script_id,
            "poll": "hek_desktop_request_status",
            "environment": str(environment or ""),
            "message": "User confirmation required in HEK Desktop; poll request status and retry with approval_request_id.",
        }
    )


def _denied(
    root: Path,
    *,
    skill: str,
    version: str,
    script_id: str,
    message: str,
    code: str,
    approval_request_id: str = "",
    requester: str = "",
) -> dict[str, Any]:
    _audit(
        root,
        "run-denied",
        skill=skill,
        version=version,
        script_id=script_id,
        actor=requester,
        detail={
            "ok": False,
            "error_code": code,
            "approval_request_id": approval_request_id,
        },
    )
    return _blocked(
        code,
        message,
        data={
            "skill": skill,
            "script": script_id,
            "approval_request_id": approval_request_id,
        },
    )


def _verify_approval(
    root: Path,
    approval_request_id: str,
    *,
    skill: str,
    version: str,
    script_id: str,
    script_digest: str,
    args_fingerprint: str,
    requester: str,
    environment: str = "",
) -> tuple[dict[str, Any] | None, str, str]:
    """Verify and consume an approval.

    Returns ``(error_result_or_None, code, message)`` where ``code`` is empty on
    success, ``skill.denied`` for a denied/cancelled/expired request, or
    ``skill.approval-invalid`` for invalid/reused approvals.
    """
    from .. import desktop_requests

    if not _valid_request_id(approval_request_id):
        return (
            _denied(
                root,
                skill=skill,
                version=version,
                script_id=script_id,
                message="invalid approval_request_id",
                code="skill.approval-invalid",
                approval_request_id=str(approval_request_id),
                requester=requester,
            ),
            "skill.approval-invalid",
            "invalid approval_request_id",
        )
    try:
        with operation_lock(root):
            path = _approval_path(approval_request_id)
            if not path.is_file() or is_path_link(path):
                return (
                    _denied(
                        root,
                        skill=skill,
                        version=version,
                        script_id=script_id,
                        message="approval record not found",
                        code="skill.approval-invalid",
                        approval_request_id=approval_request_id,
                        requester=requester,
                    ),
                    "skill.approval-invalid",
                    "approval record not found",
                )
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                record = None
            if not isinstance(record, dict) or record.get("consumed_at"):
                return (
                    _denied(
                        root,
                        skill=skill,
                        version=version,
                        script_id=script_id,
                        message="approval record is missing, corrupt, or already consumed",
                        code="skill.approval-invalid",
                        approval_request_id=approval_request_id,
                        requester=requester,
                    ),
                    "skill.approval-invalid",
                    "approval record is missing, corrupt, or already consumed",
                )
            current_session = os.environ.get("HEK_DESKTOP_SESSION_ID") or ""
            if (
                record.get("skill") != skill
                or record.get("script") != script_id
                or record.get("script_digest") != script_digest
                or record.get("args_fingerprint") != args_fingerprint
                or str(record.get("environment") or "") != str(environment or "")
                or record.get("session_id") != current_session
                or not current_session
                or os.path.normcase(str(record.get("project_root") or "")) != os.path.normcase(str(root))
            ):
                return (
                    _denied(
                        root,
                        skill=skill,
                        version=version,
                        script_id=script_id,
                        message="approval does not match the current session, project, skill, script, or arguments",
                        code="skill.approval-invalid",
                        approval_request_id=approval_request_id,
                        requester=requester,
                    ),
                    "skill.approval-invalid",
                    "approval does not match the current request",
                )
            try:
                request_record = desktop_requests.get_request(root, approval_request_id)
            except desktop_requests.RequestError:
                return (
                    _denied(
                        root,
                        skill=skill,
                        version=version,
                        script_id=script_id,
                        message="approval request not found",
                        code="skill.approval-invalid",
                        approval_request_id=approval_request_id,
                        requester=requester,
                    ),
                    "skill.approval-invalid",
                    "approval request not found",
                )
            if request_record.get("operation") != "user.prompt" or request_record.get("session_id") != current_session:
                return (
                    _denied(
                        root,
                        skill=skill,
                        version=version,
                        script_id=script_id,
                        message="approval request does not belong to this Desktop session",
                        code="skill.approval-invalid",
                        approval_request_id=approval_request_id,
                        requester=requester,
                    ),
                    "skill.approval-invalid",
                    "approval request does not belong to this Desktop session",
                )
            status = str(request_record.get("status") or "")
            result = request_record.get("result")
            confirmed = (
                status == "answered"
                and isinstance(result, dict)
                and result.get("kind") == "confirm"
                and result.get("confirmed") is True
            )
            if confirmed:
                record["consumed_at"] = store.now_iso()
                write_json(path, record)
                return None, "", ""
            if status in ("cancelled", "expired") or (
                status == "answered" and isinstance(result, dict) and result.get("kind") == "confirm" and result.get("confirmed") is False
            ):
                record["consumed_at"] = store.now_iso()
                try:
                    write_json(path, record)
                except OSError:
                    pass
                message = "user denied the write-risk skill script request" if status == "answered" else f"approval request {status}"
                return (
                    _denied(
                        root,
                        skill=skill,
                        version=version,
                        script_id=script_id,
                        message=message,
                        code="skill.denied",
                        approval_request_id=approval_request_id,
                        requester=requester,
                    ),
                    "skill.denied",
                    message,
                )
            return (
                _denied(
                    root,
                    skill=skill,
                    version=version,
                    script_id=script_id,
                    message=f"approval request is not confirmed (status: {status or 'unknown'})",
                    code="skill.approval-invalid",
                    approval_request_id=approval_request_id,
                    requester=requester,
                ),
                "skill.approval-invalid",
                "approval request is not confirmed",
            )
    except OSError as exc:
        return (
            _blocked("operation.conflict", f"another HEK write is running or approval lock failed: {exc}"),
            "operation.conflict",
            str(exc),
        )


def run_skill_script(
    root: Path | str,
    skill: str,
    script: str,
    arguments: dict[str, Any] | None = None,
    *,
    approval_request_id: str | None = None,
    requester: str | None = None,
    global_root: Path | str | None = None,
) -> dict[str, Any]:
    """Validate and execute a declared Skill script under the controlled runner."""
    del global_root  # global scope resolution uses HEK_GLOBAL_DIR
    root_path = store.validate_project_root(root)
    if root_path is None:
        return _blocked("project.root-missing", f"project directory does not exist: {root!r}")
    root_path = root_path.resolve()
    skill_name = str(skill or "").strip()
    script_id = str(script or "").strip()
    actor = str(requester or "mcp-agent")
    if not skill_name:
        return _blocked("skill.not-found", "skill is required")
    if not script_id:
        return _blocked("skill.script-unknown", "script is required")
    record, script_data, error = _load_script(root_path, skill_name, script_id)
    if error is not None:
        return error
    assert record is not None and script_data is not None
    manifest = record["manifest"]
    version = str(manifest.get("version") or "")
    args = {} if arguments is None else arguments
    if not isinstance(args, dict):
        return _blocked(
            "skill.args-invalid",
            "arguments must be an object",
            data={"skill": skill_name, "script": script_id},
        )
    safety = manifest.get("safety") if isinstance(manifest.get("safety"), dict) else None
    selected_environment = ""
    selected_policy: dict[str, Any] = {}
    effective_timeout = int(script_data.get("timeout_seconds") or 60)
    max_output_chars = MAX_OUTPUT_CHARS
    env_names = list(script_data.get("env_required") or [])
    requires_approval = False
    if safety:
        env_value = args.get("env")
        if not isinstance(env_value, str) or not env_value.strip():
            return _blocked(
                "skill.environment-invalid",
                f"skill {skill_name!r} requires an explicit 'env' argument",
                data={"skill": skill_name, "script": script_id, "available_environments": sorted((safety.get("environments") or {}).keys())},
            )
        selected_environment = env_value.strip()
        environments = safety.get("environments") if isinstance(safety.get("environments"), dict) else {}
        selected_policy = environments.get(selected_environment) if isinstance(environments.get(selected_environment), dict) else {}
        if not selected_policy:
            return _blocked(
                "skill.environment-invalid",
                f"unknown environment {selected_environment!r} for skill {skill_name!r}",
                data={"skill": skill_name, "script": script_id, "available_environments": sorted(environments.keys())},
            )
        script_policies = [
            item for item in safety.get("scripts") or []
            if isinstance(item, dict) and item.get("id") == script_id
        ]
        if not script_policies:
            return _blocked(
                "skill.safety-denied",
                f"script {script_id!r} is not permitted by the safety policy",
                data={"skill": skill_name, "script": script_id, "environment": selected_environment},
            )
        if script_policies:
            script_policy = script_policies[0]
            allowed_envs = [str(item) for item in script_policy.get("environments") or []]
            if selected_environment not in allowed_envs:
                return _blocked(
                    "skill.safety-denied",
                    f"script {script_id!r} is not permitted in environment {selected_environment!r}",
                    data={"skill": skill_name, "script": script_id, "environment": selected_environment},
                )
            env_required_map = script_policy.get("env_required") if isinstance(script_policy.get("env_required"), dict) else {}
            if selected_environment in env_required_map:
                env_names = [str(item) for item in env_required_map.get(selected_environment) or []]
            else:
                env_names = []
            if script_policy.get("requires_approval"):
                requires_approval = True
        risk = str(script_data.get("risk") or "read")
        if selected_policy.get("read_only") and risk == "write":
            return _blocked(
                "skill.safety-denied",
                f"write-risk script {script_id!r} is not allowed in read-only environment {selected_environment!r}",
                data={"skill": skill_name, "script": script_id, "environment": selected_environment},
            )
        requires_approval = requires_approval or bool(selected_policy.get("requires_approval"))
        limits = selected_policy.get("limits") if isinstance(selected_policy.get("limits"), dict) else {}
        try:
            policy_timeout = int(limits.get("timeout_seconds") or 0)
        except (TypeError, ValueError):
            policy_timeout = 0
        if policy_timeout > 0:
            effective_timeout = min(effective_timeout, policy_timeout)
        try:
            policy_output = int(limits.get("max_output_chars") or 0)
        except (TypeError, ValueError):
            policy_output = 0
        if policy_output > 0:
            max_output_chars = min(MAX_OUTPUT_CHARS, policy_output)
    schema_errors = validate_against_schema(script_data.get("args_schema") or {"type": "object"}, args)
    if schema_errors:
        diagnostics = [diag("skill.args-invalid", message) for message in schema_errors]
        return _blocked(
            "skill.args-invalid",
            "arguments do not satisfy args_schema: " + "; ".join(schema_errors),
            data={"skill": skill_name, "script": script_id, "diagnostics": diagnostics},
            diagnostics=diagnostics,
        )
    resolved_env, env_statuses = env_config.resolve_skill_env(
        skill_name, selected_environment, env_names
    )
    for status_value, code in (
        ("invalid", "skill.credential-invalid"),
        ("conflict", "skill.credential-conflict"),
        ("disabled", "skill.credential-disabled"),
    ):
        problem_names = [
            name for name in env_names if env_statuses.get(name) == status_value
        ]
        if problem_names:
            diagnostics = [
                diag(code, f"credential {status_value} for environment variable: {name}")
                for name in problem_names
            ]
            return _blocked(
                code,
                f"credential {status_value} for {skill_name}/{script_id}: {', '.join(problem_names)}",
                data={
                    "skill": skill_name,
                    "script": script_id,
                    "environment": selected_environment,
                    "env_status": env_statuses,
                    "problem_env": problem_names,
                    "diagnostics": diagnostics,
                },
                diagnostics=diagnostics,
            )
    missing_env = [
        name for name in env_names if env_statuses.get(name) == "missing"
    ]
    if missing_env:
        diagnostics = [
            diag("skill.env-missing", f"missing required environment variable: {name}")
            for name in missing_env
        ]
        return _blocked(
            "skill.env-missing",
            f"missing required environment variable(s) for {skill_name}/{script_id}: {', '.join(missing_env)}",
            data={
                "skill": skill_name,
                "script": script_id,
                "environment": selected_environment,
                "missing_env": missing_env,
                "env_status": env_statuses,
                "diagnostics": diagnostics,
            },
            diagnostics=diagnostics,
        )
    script_path_rel = str(script_data.get("path") or "")
    script_digest = str((manifest.get("files") or {}).get(script_path_rel) or "")
    args_fingerprint = _script_fingerprint(
        skill_name,
        script_id,
        script_digest,
        args,
        environment=selected_environment,
    )
    risk = str(script_data.get("risk") or "read")
    approval_reason = ""
    if requires_approval:
        approval_reason = "Confirm skill script execution" if selected_environment else "Run write-risk skill script"
    if risk == "write" or requires_approval:
        if approval_request_id is None:
            return _create_approval(
                root_path,
                record,
                script_data,
                arguments=args,
                resolved_env=resolved_env,
                script_digest=script_digest,
                args_fingerprint=args_fingerprint,
                requester=actor,
                environment=selected_environment,
                approval_reason=approval_reason,
            )
        error_result, _code, _message = _verify_approval(
            root_path,
            str(approval_request_id),
            skill=skill_name,
            version=version,
            script_id=script_id,
            script_digest=script_digest,
            args_fingerprint=args_fingerprint,
            requester=actor,
            environment=selected_environment,
        )
        if error_result is not None:
            return error_result

    try:
        pack_dir = _record_dir(record)
        script_path = ensure_safe_target(pack_dir, pack_dir / script_path_rel)
    except Exception as exc:  # noqa: BLE001
        return _blocked("skill.script-unknown", f"cannot resolve script path: {exc}")
    if not script_path.is_file() or is_path_link(script_path):
        return _blocked("skill.script-unknown", f"script file is missing: {script_path_rel}")

    args_fd, args_path_text = tempfile.mkstemp(prefix="hek-skill-args-", suffix=".json")
    args_path = Path(args_path_text)
    try:
        with os.fdopen(args_fd, "w", encoding="utf-8") as handle:
            json.dump(args, handle, ensure_ascii=False, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        env: dict[str, str] = {
            key: os.environ[key] for key in _BASE_ENV_KEYS if key in os.environ
        }
        env["PYTHONIOENCODING"] = "utf-8"
        env.update(resolved_env)
        timeout = effective_timeout
        result = run_command(
            [python_executable(), str(script_path), str(args_path)],
            cwd=root_path,
            env=env,
            timeout=timeout,
            max_output=max_output_chars,
            redact=False,
        )
    finally:
        try:
            args_path.unlink()
        except OSError:
            pass

    env_config.touch_skill_credentials(
        skill_name, selected_environment, env_names
    )
    secret_values = [value for value in resolved_env.values() if isinstance(value, str) and len(value) >= 4]
    raw_stdout = result.stdout or ""
    raw_stderr = result.stderr or ""
    stdout = redact_text(raw_stdout, extra_secrets=secret_values)
    stderr = redact_text(raw_stderr, extra_secrets=secret_values)
    redacted = stdout != raw_stdout or stderr != raw_stderr
    data: dict[str, Any] = {
        "skill": skill_name,
        "script": script_id,
        "version": version,
        "exit_code": int(result.returncode),
        "stdout": stdout,
        "stderr": stderr,
        "duration_ms": int(result.duration_ms),
        "truncated": bool(result.truncated),
        "redacted": bool(redacted),
    }
    audit_detail: dict[str, Any] = {
        "exit_code": int(result.returncode),
        "duration_ms": int(result.duration_ms),
        "truncated": bool(result.truncated),
        "redacted": bool(redacted),
    }
    if selected_environment:
        audit_detail["environment"] = selected_environment
        audit_detail["policy_read_only"] = bool(selected_policy.get("read_only"))
        audit_detail["policy_requires_approval"] = bool(
            selected_policy.get("requires_approval")
        )
        data["environment"] = selected_environment
        data["safety_policy"] = {
            "read_only": bool(selected_policy.get("read_only")),
            "requires_approval": bool(selected_policy.get("requires_approval")),
            "limits": dict(selected_policy.get("limits") or {}),
        }
    if approval_request_id is not None:
        audit_detail["approval_request_id"] = str(approval_request_id)
    if result.timed_out:
        _audit(
            root_path,
            "run-failed",
            skill=skill_name,
            version=version,
            script_id=script_id,
            actor=actor,
            detail={**audit_detail, "ok": False, "error_code": "skill.timeout"},
        )
        return _blocked(
            "skill.timeout",
            f"skill script timed out after {timeout} seconds: {skill_name}/{script_id}",
            data=data,
        )
    if not result.ok:
        _audit(
            root_path,
            "run-failed",
            skill=skill_name,
            version=version,
            script_id=script_id,
            actor=actor,
            detail={**audit_detail, "ok": False, "error_code": "skill.script-failed"},
        )
        return _blocked(
            "skill.script-failed",
            f"skill script failed with exit code {result.returncode}: {skill_name}/{script_id}",
            data=data,
        )
    _audit(
        root_path,
        "run",
        skill=skill_name,
        version=version,
        script_id=script_id,
        actor=actor,
        detail={**audit_detail, "ok": True},
    )
    return _ok(data)


__all__ = ["run_skill_script"]
