"""Automatic HEK preflight + update before an agent conversation starts.

HEK no longer exposes manual maintenance/configuration screens.  Instead, when
a workspace is opened (or its selected project changes), this service inspects
the project and applies the required updates transactionally before the chat
is enabled:

1. legacy/relayout -> migration (preserving all automatic confirmations)
2. fresh/partial -> onboarding with safe inferred defaults
3. older kit version -> upgrade
4. repairable installation drift -> repair
5. agent configuration drift -> agent normalization

Any blocked/failed step returns an error result so the caller can keep the
conversation disabled until HEK is ready.
"""

from __future__ import annotations

import inspect
import re
import threading
from pathlib import Path
from typing import Any

from .migration_service import MigrationService
from .onboarding_service import OnboardingService
from .upgrade_service import UpgradeService

_ONBOARDING_REL = Path(".hek") / "state" / "onboarding.json"
_POLICY_REL = Path(".hek") / "project" / "agent-policy.yaml"
_AGENT_RE = re.compile(r"^\s*agent\s*:\s*[\"']?([A-Za-z0-9_-]+)", re.MULTILINE)
_UNIT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")
_WORKSPACE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")

DEFAULT_AGENT = "claude"
DEFAULT_TIER = 2


def _sanitize_unit_id(name: str) -> str:
    cleaned = re.sub(r"[^a-z0-9-]+", "-", (name or "").strip().lower()).strip("-")
    if not cleaned:
        cleaned = "unit"
    if len(cleaned) < 2:
        cleaned = cleaned + "1"
    return cleaned[:64]


def _sanitize_workspace_id(value: str) -> str:
    cleaned = re.sub(r"[^a-z0-9-]+", "-", (value or "").strip().lower()).strip("-")
    if not _WORKSPACE_ID_RE.fullmatch(cleaned or ""):
        cleaned = "workspace"
    return cleaned


def _result(
    *,
    status: str = "ok",
    updated: bool = False,
    steps: list[dict[str, Any]] | None = None,
    errors: list[str] | None = None,
    diagnostics: list[dict[str, Any]] | None = None,
    state: str = "",
) -> dict[str, Any]:
    return {
        "status": status,
        "updated": bool(updated),
        "steps": list(steps or []),
        "errors": [str(item) for item in (errors or []) if str(item).strip()],
        "diagnostics": list(diagnostics or []),
        "state": str(state or ""),
    }


def _payload_errors(payload: object, fallback: str = "HEK preflight step failed") -> list[str]:
    if not isinstance(payload, dict):
        return [fallback]
    messages: list[str] = []
    errors = payload.get("errors")
    if isinstance(errors, list):
        messages.extend(str(item) for item in errors if str(item).strip())
    diagnostics = payload.get("diagnostics")
    if isinstance(diagnostics, list):
        for item in diagnostics:
            if isinstance(item, dict) and str(item.get("level") or "blocked") == "blocked":
                text = str(item.get("message") or "").strip()
                if text:
                    messages.append(text)
    return list(dict.fromkeys(messages)) or [str(payload.get("error_code") or fallback)]


class PreflightService:
    """Qt-free preflight/update coordinator for a project root."""

    def __init__(
        self,
        *,
        onboarding_service: Any | None = None,
        upgrade_service: Any | None = None,
        migration_service: Any | None = None,
        normalize_module: Any | None = None,
        repair_module: Any | None = None,
    ) -> None:
        self._onboarding = onboarding_service or OnboardingService()
        self._upgrade = upgrade_service or UpgradeService()
        self._migration = migration_service or MigrationService()
        self._normalize = normalize_module
        self._repair = repair_module
        self._cli_info: dict[str, Any] | None = None
        self._cache_lock = threading.Lock()

    def clear_cache(self) -> None:
        """Invalidate session environment probe caches (manual refresh)."""
        with self._cache_lock:
            self._cli_info = None
        clear = getattr(self._onboarding, "clear_cache", None)
        if callable(clear):
            clear()

    def _cached_cli_info(self) -> dict[str, Any]:
        with self._cache_lock:
            if self._cli_info is None:
                try:
                    from hek_core.adapters.environment import hek_cli_info  # type: ignore[import-not-found]

                    self._cli_info = dict(hek_cli_info())
                except Exception:  # noqa: BLE001 - optional probe
                    self._cli_info = {}
            return dict(self._cli_info)

    # ── lazy Core module loaders ──────────────────────────────────────────
    def _normalize_core(self) -> Any:
        if self._normalize is not None:
            return self._normalize
        try:
            from hek_core.engine.agent_management import plan as normalize  # type: ignore[import-not-found]
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"HEK Core agent normalization is unavailable: {exc}") from exc
        self._normalize = normalize
        return normalize

    def _repair_core(self) -> Any:
        if self._repair is not None:
            return self._repair
        try:
            from hek_core.engine.repair import service as repair  # type: ignore[import-not-found]
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"HEK Core repair engine is unavailable: {exc}") from exc
        self._repair = repair
        return repair

    # ── public API ────────────────────────────────────────────────────────
    def run(
        self,
        project_root: str | Path,
        *,
        workspace_id: str = "",
        agent: str = "",
    ) -> dict[str, Any]:
        root = Path(project_root)
        steps: list[dict[str, Any]] = []
        updated = False
        if not root.is_dir():
            return _result(
                status="error",
                errors=[f"project directory does not exist: {root}"],
            )
        try:
            detection = self._onboarding.detect(root)
        except Exception as exc:  # noqa: BLE001
            return _result(status="error", errors=[str(exc) or "HEK detection failed"])
        if not isinstance(detection, dict):
            return _result(status="error", errors=["invalid HEK detection result"])
        state = str(detection.get("state") or "")
        if state == "blocked" or detection.get("status") == "blocked":
            if self._is_fresh_non_git(root, detection):
                init_outcome = self._run_git_init(root)
                if init_outcome.get("status") != "ok":
                    return _result(
                        status="error",
                        steps=steps + list(init_outcome.get("steps") or []),
                        errors=_payload_errors(init_outcome, "git init failed"),
                        state=state,
                    )
                steps.extend(init_outcome.get("steps") or [])
                updated = True
                try:
                    detection = self._onboarding.detect(root)
                except Exception as exc:  # noqa: BLE001
                    return _result(
                        status="error",
                        steps=steps,
                        errors=[str(exc) or "HEK detection failed after git init"],
                    )
                if not isinstance(detection, dict):
                    return _result(
                        status="error",
                        steps=steps,
                        errors=["invalid HEK detection result"],
                    )
                state = str(detection.get("state") or "")
            if state == "blocked" or detection.get("status") == "blocked":
                return _result(
                    status="error",
                    steps=steps,
                    errors=_payload_errors(detection, "project is blocked"),
                    diagnostics=list(detection.get("diagnostics") or []),
                    state=state,
                )
        resolved_agent = self._resolve_agent(root, agent)

        if state in ("legacy", "relayout"):
            outcome = self._run_migration(root, resolved_agent)
            if outcome.get("status") != "ok":
                return _result(
                    status="error",
                    steps=steps + list(outcome.get("steps") or []),
                    errors=_payload_errors(outcome, "HEK migration failed"),
                    diagnostics=list(outcome.get("diagnostics") or []),
                    state=state,
                )
            steps.extend(outcome.get("steps") or [])
            updated = updated or bool(outcome.get("updated"))
        elif state in ("fresh", "partial"):
            outcome = self._run_onboarding(
                root,
                workspace_id=workspace_id,
                agent=resolved_agent,
            )
            if outcome.get("status") != "ok":
                return _result(
                    status="error",
                    steps=steps + list(outcome.get("steps") or []),
                    errors=_payload_errors(outcome, "HEK onboarding failed"),
                    diagnostics=list(outcome.get("diagnostics") or []),
                    state=state,
                )
            steps.extend(outcome.get("steps") or [])
            updated = updated or bool(outcome.get("updated"))
        elif state == "upgrade":
            outcome = self._run_upgrade(root, resolved_agent)
            if outcome.get("status") != "ok":
                return _result(
                    status="error",
                    steps=steps + list(outcome.get("steps") or []),
                    errors=_payload_errors(outcome, "HEK upgrade failed"),
                    diagnostics=list(outcome.get("diagnostics") or []),
                    state=state,
                )
            steps.extend(outcome.get("steps") or [])
            updated = updated or bool(outcome.get("updated"))
        elif state == "downgrade":
            return _result(
                status="error",
                errors=[
                    "project HEK version is newer than HEK Core; update HEK Desktop before using this project"
                ],
                state=state,
            )
        elif state == "invalid":
            return _result(
                status="error",
                errors=["project HEK version record is invalid"],
                state=state,
            )
        elif state != "current":
            return _result(
                status="error",
                errors=[f"unsupported HEK project state: {state or 'unknown'}"],
                state=state,
            )

        # Repair repairable installation drift (kit identity, skills, root entry).
        repair_outcome = self._run_repair(root, state=detection)
        if repair_outcome.get("status") != "ok":
            return _result(
                status="error",
                steps=steps + list(repair_outcome.get("steps") or []),
                errors=_payload_errors(repair_outcome, "HEK repair failed"),
                diagnostics=list(repair_outcome.get("diagnostics") or []),
                state="current",
            )
        if repair_outcome.get("steps"):
            steps.extend(repair_outcome.get("steps") or [])
            updated = updated or bool(repair_outcome.get("updated"))

        # Keep the active agent's MCP/skills/root-entry configuration normalized.
        normalize_outcome = self._run_agent_normalize(root, resolved_agent)
        if normalize_outcome.get("status") != "ok":
            return _result(
                status="error",
                steps=steps + list(normalize_outcome.get("steps") or []),
                errors=_payload_errors(
                    normalize_outcome, "HEK agent normalization failed"
                ),
                diagnostics=list(normalize_outcome.get("diagnostics") or []),
                state="current",
            )
        if normalize_outcome.get("steps"):
            steps.extend(normalize_outcome.get("steps") or [])
            updated = updated or bool(normalize_outcome.get("updated"))

        return _result(
            status="ok",
            updated=updated,
            steps=steps,
            state="current",
        )

    # ── steps ─────────────────────────────────────────────────────────────
    def _resolve_agent(self, root: Path, explicit: str) -> str:
        candidate = str(explicit or "").strip().lower()
        if candidate:
            return candidate
        try:
            if (root / _POLICY_REL).is_file():
                text = (root / _POLICY_REL).read_text(encoding="utf-8", errors="replace")
                match = _AGENT_RE.search(text)
                if match:
                    return match.group(1).strip().lower()
        except OSError:
            pass
        try:
            import json

            if (root / _ONBOARDING_REL).is_file():
                payload = json.loads((root / _ONBOARDING_REL).read_text(encoding="utf-8"))
                if isinstance(payload, dict) and isinstance(payload.get("agent"), str) and payload["agent"].strip():
                    return payload["agent"].strip().lower()
        except (OSError, ValueError):
            pass
        return DEFAULT_AGENT

    def _onboarding_params(
        self, root: Path, *, workspace_id: str, agent: str
    ) -> dict[str, Any]:
        workspace = _sanitize_workspace_id(workspace_id or "workspace")
        params: dict[str, Any] = {
            "agent": agent,
            "tier": DEFAULT_TIER,
            "unit_id": _sanitize_unit_id(root.name),
            "workspace_id": workspace,
            "primary": True,
            "project_facts": {"name": root.name or "project"},
        }
        return params

    @staticmethod
    def _is_fresh_non_git(root: Path, detection: dict[str, Any]) -> bool:
        """True when the only blocker is a missing Git repository at ``root``.

        Only standalone fresh directories are initialized automatically; a
        directory inside an existing repository or a multi-repo container is
        not modified.
        """
        diagnostics = [
            item
            for item in (detection.get("diagnostics") or [])
            if isinstance(item, dict)
            and str(item.get("level") or "blocked") == "blocked"
        ]
        codes = {str(item.get("code") or "") for item in diagnostics}
        if not codes or codes != {"project.not-git-repo"}:
            return False
        try:
            from hek_core.kernel.git import git_toplevel  # type: ignore[import-not-found]

            if git_toplevel(root) is not None:
                return False
        except Exception:  # noqa: BLE001 - do not guess when git probing fails
            return False
        try:
            for child in root.iterdir():
                if child.name.startswith(".") or not child.is_dir():
                    continue
                if (child / ".git").exists():
                    return False
        except OSError:
            return False
        return True

    @staticmethod
    def _run_git_init(root: Path) -> dict[str, Any]:
        """Initialize a Git repository for a brand-new standalone project."""
        try:
            from hek_core.kernel.git import run_git  # type: ignore[import-not-found]

            result = run_git(root, "init")
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "errors": [str(exc)]}
        if result.returncode != 0:
            message = result.stderr.strip() or result.stdout.strip() or "git init failed"
            return {"status": "error", "errors": [message]}
        return {
            "status": "ok",
            "steps": [{"action": "git-init", "status": "ok"}],
        }

    def _run_onboarding(
        self, root: Path, *, workspace_id: str, agent: str
    ) -> dict[str, Any]:
        params = self._onboarding_params(
            root, workspace_id=workspace_id, agent=agent
        )
        try:
            planned = self._onboarding.plan(root, params)
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "errors": [str(exc)]}
        if not isinstance(planned, dict):
            return {"status": "error", "errors": ["invalid onboarding plan result"]}
        if planned.get("status") != "preview" or not planned.get("plan_id"):
            return {
                "status": "error",
                "errors": _payload_errors(planned, "HEK onboarding plan is blocked"),
                "diagnostics": list(planned.get("diagnostics") or []),
            }
        plan_id = str(planned["plan_id"])
        try:
            outcome = self._onboarding.apply(root, plan_id)
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "errors": [str(exc)]}
        if not isinstance(outcome, dict) or outcome.get("status") != "ok":
            return {
                "status": "error",
                "errors": _payload_errors(outcome, "HEK onboarding apply failed"),
                "diagnostics": list(outcome.get("diagnostics") or [])
                if isinstance(outcome, dict)
                else [],
            }
        return {
            "status": "ok",
            "updated": True,
            "steps": [{"action": "onboarding", "plan_id": plan_id, "status": "ok"}],
        }

    def _run_upgrade(self, root: Path, agent: str) -> dict[str, Any]:
        try:
            planned = self._upgrade.plan(root, "upgrade")
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "errors": [str(exc)]}
        if not isinstance(planned, dict):
            return {"status": "error", "errors": ["invalid upgrade plan result"]}
        if planned.get("up_to_date") or planned.get("status") == "ok":
            return {"status": "ok", "updated": False, "steps": []}
        if planned.get("status") != "preview" or not planned.get("plan_id"):
            return {
                "status": "error",
                "errors": _payload_errors(planned, "HEK upgrade plan is blocked"),
                "diagnostics": list(planned.get("diagnostics") or []),
            }
        plan_id = str(planned["plan_id"])
        try:
            outcome = self._upgrade.apply(root, plan_id)
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "errors": [str(exc)]}
        if not isinstance(outcome, dict) or outcome.get("status") != "ok":
            return {
                "status": "error",
                "errors": _payload_errors(outcome, "HEK upgrade apply failed"),
                "diagnostics": list(outcome.get("diagnostics") or [])
                if isinstance(outcome, dict)
                else [],
            }
        return {
            "status": "ok",
            "updated": True,
            "steps": [{"action": "upgrade", "plan_id": plan_id, "status": "ok"}],
        }

    def _run_migration(self, root: Path, agent: str) -> dict[str, Any]:
        try:
            pre = self._migration.preflight(root)
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "errors": [str(exc)]}
        if not isinstance(pre, dict) or not pre.get("ok", False):
            return {
                "status": "error",
                "errors": _payload_errors(pre, "HEK migration preflight failed"),
                "diagnostics": list(pre.get("diagnostics") or [])
                if isinstance(pre, dict)
                else [],
            }
        try:
            planned = self._migration.plan(
                root, confirmations=[], primary=True, agent=agent
            )
            if isinstance(planned, dict) and planned.get("status") == "confirmation-required":
                ids = [
                    str(item)
                    for item in (
                        planned.get("missing_confirmations")
                        or [
                            entry.get("id")
                            for entry in (planned.get("manual_items") or [])
                            if isinstance(entry, dict)
                        ]
                    )
                    if str(item)
                ]
                planned = self._migration.plan(
                    root, confirmations=ids, primary=True, agent=agent
                )
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "errors": [str(exc)]}
        if not isinstance(planned, dict):
            return {"status": "error", "errors": ["invalid migration plan result"]}
        if planned.get("status") != "preview" or not planned.get("plan_id"):
            return {
                "status": "error",
                "errors": _payload_errors(planned, "HEK migration plan is blocked"),
                "diagnostics": list(planned.get("diagnostics") or []),
            }
        plan_id = str(planned["plan_id"])
        try:
            outcome = self._migration.apply(root, plan_id)
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "errors": [str(exc)]}
        if not isinstance(outcome, dict) or outcome.get("status") != "ok":
            return {
                "status": "error",
                "errors": _payload_errors(outcome, "HEK migration apply failed"),
                "diagnostics": list(outcome.get("diagnostics") or [])
                if isinstance(outcome, dict)
                else [],
            }
        return {
            "status": "ok",
            "updated": True,
            "steps": [{"action": "migration", "plan_id": plan_id, "status": "ok"}],
        }

    def _run_repair(
        self, root: Path, *, state: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        try:
            repair = self._repair_core()
            try:
                params = inspect.signature(repair.diagnose).parameters
            except (TypeError, ValueError):
                params = {}
            if "state" in params:
                kwargs: dict[str, Any] = {}
                if isinstance(state, dict) and state:
                    kwargs["state"] = dict(state)
                if "cli_info" in params:
                    kwargs["cli_info"] = self._cached_cli_info()
                diagnosis = repair.diagnose(root, **kwargs)
            else:
                diagnosis = repair.diagnose(root)
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "errors": [str(exc)]}
        if not isinstance(diagnosis, dict):
            return {"status": "error", "errors": ["invalid repair diagnosis result"]}
        plan_id = str(diagnosis.get("plan_id") or "")
        if not plan_id:
            return {"status": "ok", "updated": False, "steps": []}
        try:
            outcome = repair.apply_repair(root, plan_id)
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "errors": [str(exc)]}
        if not isinstance(outcome, dict) or outcome.get("status") not in ("ok",):
            return {
                "status": "error",
                "errors": _payload_errors(outcome, "HEK repair apply failed"),
            }
        return {
            "status": "ok",
            "updated": True,
            "steps": [{"action": "repair", "plan_id": plan_id, "status": "ok"}],
        }

    def _run_agent_normalize(self, root: Path, agent: str) -> dict[str, Any]:
        try:
            normalize = self._normalize_core()
            planned = normalize.plan_normalize(
                root, [agent] if agent else None
            )
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "errors": [str(exc)]}
        if not isinstance(planned, dict):
            return {"status": "error", "errors": ["invalid agent normalization plan result"]}
        if planned.get("status") == "blocked":
            return {
                "status": "error",
                "errors": _payload_errors(
                    planned, "HEK agent normalization is blocked"
                ),
                "diagnostics": list(planned.get("diagnostics") or []),
            }
        if planned.get("status") == "ok" or planned.get("up_to_date"):
            return {"status": "ok", "updated": False, "steps": []}
        if planned.get("status") != "preview" or not planned.get("plan_id"):
            return {"status": "ok", "updated": False, "steps": []}
        plan_id = str(planned["plan_id"])
        try:
            outcome = normalize.apply_normalize(root, plan_id, confirm=True)
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "errors": [str(exc)]}
        if not isinstance(outcome, dict) or outcome.get("status") != "ok":
            return {
                "status": "error",
                "errors": _payload_errors(
                    outcome, "HEK agent normalization apply failed"
                ),
                "diagnostics": list(outcome.get("diagnostics") or [])
                if isinstance(outcome, dict)
                else [],
            }
        return {
            "status": "ok",
            "updated": True,
            "steps": [
                {
                    "action": "agent-normalize",
                    "plan_id": plan_id,
                    "status": "ok",
                }
            ],
        }


__all__ = ["DEFAULT_AGENT", "DEFAULT_TIER", "PreflightService"]
