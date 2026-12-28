"""Desktop-side execution of MCP-originated Desktop confirmation requests.

The Core module ``hek_core.engine.desktop_requests`` owns the durable queue;
this service lets Desktop pages list pending requests, preview approvals and
execute approved GUI-only operations with the desktop-gui channel (onboarding
apply, approval decisions).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


class DesktopRequestServiceError(RuntimeError):
    """HEK Core desktop request support is unavailable."""


class DesktopRequestService:
    def __init__(
        self,
        *,
        requests: Any | None = None,
        approval: Any | None = None,
        normalize: Any | None = None,
    ) -> None:
        self._requests_core = requests
        self._approval_core = approval
        self._normalize_core = normalize

    # ── core module loaders ───────────────────────────────────────────────
    def _requests(self) -> Any:
        if self._requests_core is not None:
            return self._requests_core
        try:
            from hek_core.engine import desktop_requests  # type: ignore[import-not-found]
        except Exception as exc:  # noqa: BLE001
            raise DesktopRequestServiceError(
                f"HEK Core desktop request queue is not available: {exc}"
            ) from exc
        self._requests_core = desktop_requests
        return desktop_requests

    def _approval(self) -> Any:
        if self._approval_core is not None:
            return self._approval_core
        try:
            from hek_core.engine.approval import center as approval  # type: ignore[import-not-found]
        except Exception as exc:  # noqa: BLE001
            raise DesktopRequestServiceError(
                f"HEK Core approval engine is not available: {exc}"
            ) from exc
        self._approval_core = approval
        return approval

    def _normalize(self) -> Any:
        if self._normalize_core is not None:
            return self._normalize_core
        try:
            from hek_core.engine.agent_management import plan as normalize  # type: ignore[import-not-found]
        except Exception as exc:  # noqa: BLE001
            raise DesktopRequestServiceError(
                f"HEK Core agent normalization engine is not available: {exc}"
            ) from exc
        self._normalize_core = normalize
        return normalize

    def approve_local(
        self,
        project_root: str | Path,
        *,
        scope: str,
        change_id: str,
        approver_id: str,
        requester: str = "desktop-user",
        subject_id: str | None = None,
        digest: str | None = None,
    ) -> dict[str, Any]:
        """Approve a subject directly from the Desktop UI (no MCP request)."""
        root = Path(project_root)
        approval = self._approval()
        if not approver_id:
            return {
                "status": "blocked",
                "error_code": "approval.approver-required",
                "errors": ["an approver must be selected"],
            }
        try:
            preview = approval.preview_approval(
                root,
                scope=scope,
                subject_id=subject_id or change_id,
                requester=requester,
                change_id=change_id,
                digest=digest,
            )
        except Exception as exc:  # noqa: BLE001
            return {
                "status": "blocked",
                "error_code": str(getattr(exc, "code", "approval.invalid")),
                "errors": [str(getattr(exc, "message", str(exc)) or "approval preview failed")],
                "diagnostics": list(getattr(exc, "diagnostics", []) or []),
            }
        candidates = preview.get("candidates") if isinstance(preview.get("candidates"), list) else []
        eligible = {
            str(item.get("id")) for item in candidates if isinstance(item, dict) and item.get("id")
        }
        if approver_id not in eligible:
            return {
                "status": "blocked",
                "error_code": "approval.approver-ineligible",
                "errors": [f"approver {approver_id!r} is not eligible for scope {scope}"],
            }
        try:
            approved = approval.approve_subject(
                root,
                scope=scope,
                subject_id=change_id,
                approver_id=approver_id,
                requester=requester,
                channel="desktop-gui",
                change_id=change_id,
                expected_digest=str(preview.get("digest") or ""),
                digest=digest,
            )
        except Exception as exc:  # noqa: BLE001
            return {
                "status": "blocked",
                "error_code": str(getattr(exc, "code", "approval.invalid")),
                "errors": [str(getattr(exc, "message", str(exc)) or "approval failed")],
                "diagnostics": list(getattr(exc, "diagnostics", []) or []),
            }
        return {
            "status": "ok",
            "exit_code": 0,
            "scope": scope,
            "change_id": change_id,
            "approver_id": approver_id,
            "approval": approved,
        }

    # ── session API ───────────────────────────────────────────────────────
    def create_session(
        self,
        project_root: str | Path,
        *,
        kind: str = "terminal",
        workspace_id: str | None = None,
    ) -> dict[str, Any]:
        try:
            record = self._requests().create_desktop_session(
                Path(project_root), kind=kind, workspace_id=workspace_id
            )
            return dict(record) if isinstance(record, dict) else {}
        except Exception as exc:  # noqa: BLE001 - surface as domain error
            return {"status": "error", "error_code": getattr(exc, "code", "desktop.session-failed"), "errors": [str(exc)]}

    def end_session(self, session_id: str) -> bool:
        if not session_id:
            return False
        try:
            return bool(self._requests().end_desktop_session(session_id))
        except Exception:  # noqa: BLE001 - cleanup is best-effort
            return False

    # ── queue API ─────────────────────────────────────────────────────────
    def list_pending(self, project_root: str | Path) -> list[dict[str, Any]]:
        try:
            items = self._requests().list_requests(Path(project_root), status="pending")
        except Exception:  # noqa: BLE001 - request lookup is best-effort
            return []
        return [dict(item) for item in items if isinstance(item, dict)]

    def list_user_prompts(
        self,
        project_root: str | Path,
        *,
        session_id: str = "",
        status: str = "pending",
    ) -> list[dict[str, Any]]:
        kwargs: dict[str, Any] = {"status": status}
        if session_id:
            kwargs["session_id"] = session_id
        try:
            items = self._requests().list_requests(Path(project_root), **kwargs)
        except Exception:  # noqa: BLE001 - request lookup is best-effort
            return []
        return [
            dict(item)
            for item in items
            if isinstance(item, dict) and item.get("operation") == "user.prompt"
        ]

    def list_requirement_drafts(
        self,
        project_root: str | Path,
        *,
        session_id: str = "",
        status: str = "pending",
    ) -> list[dict[str, Any]]:
        kwargs: dict[str, Any] = {"status": status}
        if session_id:
            kwargs["session_id"] = session_id
        try:
            items = self._requests().list_requests(Path(project_root), **kwargs)
        except Exception:  # noqa: BLE001 - request lookup is best-effort
            return []
        return [
            dict(item)
            for item in items
            if isinstance(item, dict) and item.get("operation") == "requirement.draft"
        ]

    def answer_user_prompt(
        self,
        project_root: str | Path,
        request_id: str,
        result: dict[str, Any],
    ) -> dict[str, Any]:
        return self.decide(
            project_root,
            request_id,
            "answered",
            result=dict(result or {}),
        )

    def cancel_user_prompt(
        self,
        project_root: str | Path,
        request_id: str,
        *,
        error: str = "cancelled by user in HEK Desktop",
    ) -> dict[str, Any]:
        return self.decide(project_root, request_id, "cancelled", error=error)

    def expire_user_prompt(
        self,
        project_root: str | Path,
        request_id: str,
        *,
        error: str = "prompt expired before user answered",
    ) -> dict[str, Any]:
        return self.decide(project_root, request_id, "expired", error=error)

    def reject(self, project_root: str | Path, request_id: str) -> dict[str, Any]:
        try:
            return dict(
                self._requests().decide_request(
                    Path(project_root),
                    request_id,
                    "rejected",
                    error="rejected by user in HEK Desktop",
                    actor="desktop-gui",
                )
            )
        except Exception as exc:  # noqa: BLE001 - rejection is best-effort
            return {"status": "error", "errors": [str(exc)]}

    def decide(
        self,
        project_root: str | Path,
        request_id: str,
        status: str,
        *,
        result: Any = None,
        error: str | None = None,
    ) -> dict[str, Any]:
        try:
            return dict(
                self._requests().decide_request(
                    Path(project_root),
                    request_id,
                    status,
                    result=result,
                    error=error,
                    actor="desktop-gui",
                )
            )
        except Exception as exc:  # noqa: BLE001 - request may already be decided
            return {"status": "error", "errors": [str(exc)]}

    def preview_approval(self, project_root: str | Path, request: dict[str, Any]) -> dict[str, Any]:
        params = request.get("params") if isinstance(request.get("params"), dict) else {}
        scope = str(params.get("scope") or "")
        change_id = params.get("change_id")
        subject_id = str(params.get("subject_id") or change_id or "")
        requester = str(params.get("requester") or request.get("requester") or "mcp-agent")
        digest = params.get("digest") or None
        try:
            preview = self._approval().preview_approval(
                Path(project_root),
                scope=scope,
                subject_id=subject_id,
                requester=requester,
                change_id=str(change_id) if change_id else None,
                digest=str(digest) if digest else None,
            )
        except Exception as exc:  # noqa: BLE001 - surface preview diagnostics
            code = getattr(exc, "code", "approval.invalid")
            message = getattr(exc, "message", str(exc)) or "approval preview failed"
            diagnostics = list(getattr(exc, "diagnostics", []) or [])
            return {
                "status": "blocked",
                "error_code": str(code),
                "errors": [str(message)],
                "diagnostics": diagnostics,
            }
        return {"status": "ok", "preview": preview}

    # ── execution ─────────────────────────────────────────────────────────
    def _fail(
        self,
        root: Path,
        request_id: str,
        code: str,
        errors: list[str],
        *,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        messages = [str(item) for item in errors if str(item).strip()] or [code]
        try:
            self._requests().decide_request(
                root,
                request_id,
                "failed",
                error="; ".join(messages),
                actor="desktop-gui",
            )
        except Exception:  # noqa: BLE001 - request may already be decided
            pass
        payload: dict[str, Any] = {
            "status": "blocked",
            "exit_code": 2,
            "error_code": code,
            "errors": messages,
            "diagnostics": [
                {"code": code, "level": "blocked", "area": "desktop-request", "message": "; ".join(messages)}
            ],
        }
        if extra:
            payload.update(extra)
        return payload

    def execute(
        self,
        project_root: str | Path,
        request: dict[str, Any],
        *,
        approver_id: str | None = None,
    ) -> dict[str, Any]:
        root = Path(project_root)
        request_id = str(request.get("request_id") or "")
        operation = str(request.get("operation") or "")
        if operation == "approval.apply":
            return self._execute_approval(root, request_id, request, approver_id=approver_id)
        if operation == "agent.normalize":
            return self._execute_agent_normalize(root, request_id, request)
        if operation == "onboarding.install":
            return self._fail(
                root,
                request_id,
                "request.requires-wizard",
                ["onboarding requests must be confirmed through the onboarding wizard"],
            )
        return self._fail(root, request_id, "request.operation-invalid", [f"unsupported operation: {operation}"])

    def _execute_agent_normalize(
        self,
        root: Path,
        request_id: str,
        request: dict[str, Any],
    ) -> dict[str, Any]:
        params = request.get("params") if isinstance(request.get("params"), dict) else {}
        agents = params.get("agents") if isinstance(params.get("agents"), list) else None
        fingerprint = params.get("fingerprint") if isinstance(params.get("fingerprint"), str) else None
        try:
            normalize = self._normalize()
        except Exception as exc:  # noqa: BLE001
            return self._fail(root, request_id, "agent.normalize-failed", [str(exc)])
        try:
            planned = normalize.plan_normalize(
                root,
                agents,
                expected_fingerprint=fingerprint,
            )
        except Exception as exc:  # noqa: BLE001
            return self._fail(root, request_id, "agent.normalize-failed", [str(exc)])
        if str(planned.get("status") or "") == "blocked":
            code = str(planned.get("error_code") or "agent.normalize-failed")
            raw_errors = planned.get("errors")
            errors = [str(item) for item in raw_errors] if isinstance(raw_errors, list) else [code]
            return self._fail(
                root,
                request_id,
                code,
                errors or [code],
                extra={
                    "diagnostics": planned.get("diagnostics") or [],
                    "fingerprint": planned.get("fingerprint"),
                },
            )
        if planned.get("up_to_date") or not planned.get("plan_id"):
            result: dict[str, Any] = {
                "status": "ok",
                "exit_code": 0,
                "up_to_date": True,
                "plan_id": None,
                "agents": list(planned.get("agents") or agents or []),
                "fingerprint": planned.get("fingerprint"),
            }
            try:
                self._requests().decide_request(
                    root,
                    request_id,
                    "approved",
                    result={
                        "status": "ok",
                        "up_to_date": True,
                        "plan_id": None,
                        "agents": result["agents"],
                        "fingerprint": result.get("fingerprint"),
                    },
                    actor="desktop-gui",
                )
            except Exception:  # noqa: BLE001
                pass
            return result
        plan_id = str(planned.get("plan_id"))
        try:
            applied = normalize.apply_normalize(root, plan_id, confirm=True)
        except Exception as exc:  # noqa: BLE001
            return self._fail(
                root,
                request_id,
                "agent.normalize-failed",
                [str(exc)],
                extra={"plan_id": plan_id},
            )
        if str(applied.get("status") or "") != "ok":
            code = str(applied.get("error_code") or "agent.normalize-failed")
            raw_errors = applied.get("errors")
            errors = [str(item) for item in raw_errors] if isinstance(raw_errors, list) else [code]
            return self._fail(
                root,
                request_id,
                code,
                errors or [code],
                extra={
                    "plan_id": plan_id,
                    "rolled_back": bool(applied.get("rolled_back")),
                    "diagnostics": applied.get("diagnostics") or [],
                },
            )
        applied_agents = applied.get("agents") or planned.get("agents") or agents or []
        result = {
            "status": "ok",
            "exit_code": 0,
            "plan_id": plan_id,
            "receipt_id": applied.get("receipt_id"),
            "agents": list(applied_agents),
            "fingerprint": applied.get("fingerprint") or planned.get("fingerprint"),
        }
        try:
            self._requests().decide_request(
                root,
                request_id,
                "approved",
                result={
                    "status": "ok",
                    "plan_id": plan_id,
                    "receipt_id": result.get("receipt_id"),
                    "agents": result["agents"],
                    "fingerprint": result.get("fingerprint"),
                },
                actor="desktop-gui",
            )
        except Exception:  # noqa: BLE001
            pass
        return result

    def _execute_approval(
        self,
        root: Path,
        request_id: str,
        request: dict[str, Any],
        *,
        approver_id: str | None,
    ) -> dict[str, Any]:
        approval = self._approval()
        params = request.get("params") if isinstance(request.get("params"), dict) else {}
        scope = str(params.get("scope") or "")
        change_id = params.get("change_id")
        subject_id = str(params.get("subject_id") or change_id or "")
        requester = str(params.get("requester") or request.get("requester") or "mcp-agent")
        reason = params.get("reason")
        digest = params.get("digest") or None
        if not approver_id:
            return self._fail(root, request_id, "approval.approver-required", ["an approver must be selected"])
        try:
            preview = approval.preview_approval(
                root,
                scope=scope,
                subject_id=subject_id,
                requester=requester,
                change_id=str(change_id) if change_id else None,
                digest=str(digest) if digest else None,
            )
        except Exception as exc:  # noqa: BLE001
            code = str(getattr(exc, "code", "approval.invalid"))
            message = str(getattr(exc, "message", str(exc)) or "approval preview failed")
            return self._fail(root, request_id, code, [message])
        candidates = preview.get("candidates") if isinstance(preview.get("candidates"), list) else []
        eligible_ids = {
            str(item.get("id")) for item in candidates if isinstance(item, dict) and item.get("id")
        }
        if approver_id not in eligible_ids:
            return self._fail(
                root,
                request_id,
                "approval.approver-ineligible",
                [f"approver {approver_id!r} is not eligible for scope {scope}"],
            )
        extra: dict[str, Any] = {"reason": reason} if reason else {}
        try:
            approved = approval.approve_subject(
                root,
                scope=scope,
                subject_id=subject_id,
                approver_id=approver_id,
                requester=requester,
                channel="desktop-gui",
                change_id=str(change_id) if change_id else None,
                expected_digest=str(preview.get("digest") or ""),
                digest=str(digest) if digest else None,
                subject_extra=extra or None,
            )
        except Exception as exc:  # noqa: BLE001
            code = str(getattr(exc, "code", "approval.invalid"))
            message = str(getattr(exc, "message", str(exc)) or "approval failed")
            return self._fail(root, request_id, code, [message])
        result: dict[str, Any] = {
            "status": "ok",
            "exit_code": 0,
            "scope": scope,
            "subject_id": subject_id,
            "change_id": change_id,
            "approver_id": approver_id,
            "approval": approved,
        }
        try:
            self._requests().decide_request(
                root, request_id, "approved", result=result, actor="desktop-gui"
            )
        except Exception:  # noqa: BLE001
            pass
        return result
