"""Desktop-side execution of MCP-originated Desktop confirmation requests.

The Core module ``hek_core.engine.desktop_requests`` owns the durable queue;
this service lets Desktop pages list pending requests and execute approved
GUI-only operations with the desktop-gui channel (onboarding apply, agent
normalization).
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
        normalize: Any | None = None,
    ) -> None:
        self._requests_core = requests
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
            if not isinstance(record, dict):
                return {}
            result = dict(record)
            from .. import __version__ as desktop_version

            env = dict(result.get("env") or {})
            env["HEK_DESKTOP_VERSION"] = desktop_version
            result["env"] = env
            return result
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

    def list_agent_permissions(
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
            if isinstance(item, dict) and item.get("operation") == "agent.permission"
        ]

    def cancel_legacy_requirement_drafts(self, project_root: str | Path) -> int:
        """Cancel obsolete queued ``requirement.draft`` requests.

        Requirements are now created directly from the Agent chat after the
        user confirms summary/profile there; old queued drafts would otherwise
        block the requesting agent forever because Desktop no longer has a
        requirement management page to consume them.
        """
        root = Path(project_root)
        try:
            items = self._requests().list_requests(root, status="pending")
        except Exception:  # noqa: BLE001 - cleanup is best-effort
            return 0
        cancelled = 0
        for item in items:
            if not isinstance(item, dict):
                continue
            if str(item.get("operation") or "") != "requirement.draft":
                continue
            request_id = str(item.get("request_id") or "")
            if not request_id:
                continue
            try:
                self._requests().decide_request(
                    root,
                    request_id,
                    "cancelled",
                    error="requirement creation moved to Agent chat confirmation",
                    actor="desktop-gui",
                )
                cancelled += 1
            except Exception:  # noqa: BLE001 - request may already be decided
                pass
        return cancelled

    def list_skill_requests(
        self,
        project_root: str | Path,
        *,
        session_id: str = "",
        status: str = "pending",
    ) -> list[dict[str, Any]]:
        kwargs: dict[str, Any] = {"status": status, "operation": "skill.create"}
        if session_id:
            kwargs["session_id"] = session_id
        try:
            items = self._requests().list_requests(Path(project_root), **kwargs)
        except Exception:  # noqa: BLE001 - request lookup is best-effort
            return []
        return [dict(item) for item in items if isinstance(item, dict)]

    def cancel_skill_request(
        self,
        project_root: str | Path,
        request_id: str,
        *,
        error: str = "skill draft cancelled by user in HEK Desktop",
    ) -> dict[str, Any]:
        return self.decide(project_root, request_id, "cancelled", error=error)

    def reject_skill_request(
        self,
        project_root: str | Path,
        request_id: str,
        *,
        error: str = "skill draft released for editing in HEK Desktop",
    ) -> dict[str, Any]:
        return self.decide(project_root, request_id, "cancelled", error=error)

    def list_session_prompts(
        self,
        project_root: str | Path,
        *,
        session_id: str = "",
        status: str = "pending",
    ) -> list[dict[str, Any]]:
        """List both user.prompt and agent.permission requests for a session."""
        items = self.list_user_prompts(
            project_root, session_id=session_id, status=status
        ) + self.list_agent_permissions(
            project_root, session_id=session_id, status=status
        )
        items.sort(
            key=lambda item: (
                str(item.get("created_at") or ""),
                str(item.get("request_id") or ""),
            )
        )
        return items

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

    def answer_agent_permission(
        self,
        project_root: str | Path,
        request_id: str,
        result: dict[str, Any] | str,
    ) -> dict[str, Any]:
        if isinstance(result, str):
            normalized: dict[str, Any] = {
                "kind": "permission",
                "selected": [result],
            }
        elif isinstance(result, dict) and result.get("kind") == "permission":
            normalized = dict(result)
        elif isinstance(result, dict) and isinstance(result.get("selected"), list):
            normalized = {
                "kind": "permission",
                "selected": [str(item) for item in result.get("selected") or []],
            }
        elif isinstance(result, dict) and isinstance(result.get("option_id"), str):
            normalized = {
                "kind": "permission",
                "selected": [str(result["option_id"])],
            }
        else:
            return {
                "status": "error",
                "error_code": "request.result-invalid",
                "errors": ["invalid permission result"],
            }
        return self.decide(project_root, request_id, "answered", result=normalized)

    def cancel_agent_permission(
        self,
        project_root: str | Path,
        request_id: str,
        *,
        error: str = "permission cancelled by user in HEK Desktop",
    ) -> dict[str, Any]:
        return self.decide(project_root, request_id, "cancelled", error=error)

    def expire_agent_permission(
        self,
        project_root: str | Path,
        request_id: str,
        *,
        error: str = "permission expired before user answered",
    ) -> dict[str, Any]:
        return self.decide(project_root, request_id, "expired", error=error)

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
    ) -> dict[str, Any]:
        root = Path(project_root)
        request_id = str(request.get("request_id") or "")
        operation = str(request.get("operation") or "")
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
