"""Lazy MCP-side orchestrator: detect agent drift and queue Desktop requests.

The MCP server calls :func:`maybe_after_event` opportunistically on
``initialize`` and after eligible ``tools/call`` invocations.  Detection is
read-only, throttled per process/project root, deduplicated by drift
fingerprint and always fail-open: errors never affect MCP responses and this
module never writes project files (only the global Desktop request queue).
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Callable

from ... import KIT_VERSION
from ...kernel.versioning import compare_versions, parse_version, read_version
from ..desktop_requests import (
    cancel_request,
    create_request,
    find_operator_requests,
)
from .service import detect_drift

DEFAULT_THROTTLE_SECONDS = 300.0
OPERATION = "agent.normalize"
ORCHESTRATOR_REQUESTER = "mcp-orchestrator"
FORCE_REDETECT_TOOLS = frozenset(
    {
        "hek_project_check",
        "hek_repair_diagnose",
        "hek_repair_apply",
        "hek_agent_status",
    }
)
MAX_REQUEST_FINDINGS = 50


def _hek_version_stamp(root: Path) -> str:
    """Version context for ignoring drift: Core, installed project and Desktop versions.

    Ignoring a drift request only applies to this exact HEK version context; a
    later HEK Core/Desktop or project version update must still prompt the user.
    """
    parts = [f"core:{KIT_VERSION}"]
    try:
        installed = read_version(root / ".hek" / "VERSION")
        if installed:
            parts.append(f"project:{installed}")
    except Exception:  # noqa: BLE001 - best-effort read-only stamp
        pass
    desktop_version = str(os.environ.get("HEK_DESKTOP_VERSION") or "").strip()
    if desktop_version:
        parts.append(f"desktop:{desktop_version}")
    return "|".join(parts)


def project_eligible(root: Path | str) -> bool:
    root = Path(root)
    if not root.is_dir():
        return False
    version_file = root / ".hek" / "VERSION"
    if not version_file.is_file():
        return False
    installed = read_version(version_file)
    if installed:
        try:
            if compare_versions(parse_version(installed), parse_version(KIT_VERSION)) > 0:
                return False
        except ValueError:
            return False
    try:
        from ..onboarding.service import migration_required

        if migration_required(root) is not None:
            return False
    except Exception:  # noqa: BLE001 - eligibility is best-effort read-only
        pass
    return True


def _finding_payload(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for raw in sorted(
        findings,
        key=lambda item: (
            str(item.get("agent") or ""),
            str(item.get("category") or ""),
            str(item.get("code") or ""),
            str(item.get("target") or ""),
        ),
    ):
        if len(items) >= MAX_REQUEST_FINDINGS:
            break
        status = str(raw.get("status") or "")
        if status not in ("repairable", "manual", "info"):
            continue
        items.append(
            {
                "agent": str(raw.get("agent") or "project")[:64],
                "category": str(raw.get("category") or "config")[:40],
                "code": str(raw.get("code") or "configuration.invalid")[:80],
                "status": status,
                "target": str(raw.get("target") or "")[:512],
            }
        )
    return items


def dispatch_drift(root: Path | str) -> dict[str, Any] | None:
    """Create/supersede a Desktop confirmation request for current drift, if needed."""
    root_path = Path(root).resolve()
    if not project_eligible(root_path):
        return None
    drift = detect_drift(root_path)
    if drift.get("status") != "ok" or not drift.get("has_repairable_drift"):
        return None
    agents = [
        str(item.get("id"))
        for item in drift.get("agents") or []
        if item.get("managed") and item.get("id") in {
            "claude",
            "codex",
            "opencode",
            "cursor",
            "gemini",
        }
    ]
    if not agents:
        return None
    fingerprint = str(drift.get("fingerprint") or "")
    if not fingerprint:
        return None
    version = _hek_version_stamp(root_path)
    existing = find_operator_requests(root_path, OPERATION, fingerprint=fingerprint)
    # Terminal suppression is scoped to the HEK version that the user ignored;
    # a later HEK Core/Desktop or project version update must re-prompt.
    if any(
        str((item.get("params") or {}).get("hek_version") or "") == version
        for item in existing
        if isinstance(item.get("params"), dict)
    ):
        return None
    pending = find_operator_requests(root_path, OPERATION, status="pending")
    for item in pending:
        params = item.get("params") if isinstance(item.get("params"), dict) else {}
        if str(params.get("fingerprint") or "") == fingerprint and str(params.get("hek_version") or "") == version:
            return None
        try:
            cancel_request(root_path, str(item.get("request_id") or ""), actor=ORCHESTRATOR_REQUESTER)
        except Exception:  # noqa: BLE001 - best-effort supersede
            continue
    findings = _finding_payload(list(drift.get("findings") or []))
    if not findings:
        return None
    return create_request(
        root_path,
        OPERATION,
        {"agents": agents, "fingerprint": fingerprint, "findings": findings, "hek_version": version},
        requester=ORCHESTRATOR_REQUESTER,
    )


class DriftOrchestrator:
    def __init__(
        self,
        *,
        interval: float = DEFAULT_THROTTLE_SECONDS,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.interval = float(interval)
        self.clock = clock or time.monotonic
        self._last_check: dict[str, float] = {}

    def reset(self) -> None:
        self._last_check.clear()

    def maybe_dispatch(self, root: Path | str, *, force: bool = False) -> dict[str, Any] | None:
        try:
            root_path = Path(root).resolve()
            if not project_eligible(root_path):
                return None
            key = os.path.normcase(str(root_path))
            now = float(self.clock())
            last = self._last_check.get(key)
            if not force and last is not None and (now - last) < self.interval:
                return None
            self._last_check[key] = now
            return dispatch_drift(root_path)
        except Exception:  # noqa: BLE001 - orchestrator must fail open
            return None

    def after_tool_call(self, tool_name: str, arguments: dict[str, Any] | None) -> dict[str, Any] | None:
        try:
            args = arguments if isinstance(arguments, dict) else {}
            root_value: str | None = None
            for key in ("path", "project_root", "root", "repo"):
                value = args.get(key)
                if isinstance(value, str) and value.strip():
                    root_value = value.strip()
                    break
            if root_value is None:
                return None
            force = tool_name in FORCE_REDETECT_TOOLS
            return self.maybe_dispatch(root_value, force=force)
        except Exception:  # noqa: BLE001 - orchestrator must fail open
            return None


_DEFAULT_ORCHESTRATOR = DriftOrchestrator()


def maybe_after_event(kind: str, tool_name: str | None = None, arguments: dict[str, Any] | None = None) -> dict[str, Any] | None:
    try:
        if kind == "initialize":
            return _DEFAULT_ORCHESTRATOR.maybe_dispatch(Path.cwd(), force=True)
        if kind == "tools/call" and tool_name:
            return _DEFAULT_ORCHESTRATOR.after_tool_call(tool_name, arguments)
    except Exception:  # noqa: BLE001 - fail open
        return None
    return None


def reset_default_orchestrator() -> None:
    _DEFAULT_ORCHESTRATOR.reset()


def configure_default_orchestrator(*, interval: float | None = None, clock: Callable[[], float] | None = None) -> None:
    if interval is not None:
        _DEFAULT_ORCHESTRATOR.interval = float(interval)
    if clock is not None:
        _DEFAULT_ORCHESTRATOR.clock = clock


__all__ = [
    "DEFAULT_THROTTLE_SECONDS",
    "DriftOrchestrator",
    "FORCE_REDETECT_TOOLS",
    "ORCHESTRATOR_REQUESTER",
    "configure_default_orchestrator",
    "dispatch_drift",
    "maybe_after_event",
    "project_eligible",
    "reset_default_orchestrator",
]
