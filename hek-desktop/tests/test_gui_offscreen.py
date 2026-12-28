"""Offscreen tests for the V2 desktop shell, pages and boundaries."""

from __future__ import annotations

import inspect
import os
import platform
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QSettings, Qt
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover - CI without Qt
    QApplication = None  # type: ignore[assignment]

from hek_desktop.services.environment_service import ToolInfo
from hek_desktop.services.workspace_service import (
    WorkspaceError,
    WorkspaceNotFound,
    WorkspaceService,
)


def _wait(predicate, timeout: float = 3.0) -> bool:
    """Pump the Qt event loop until predicate is true or timeout elapses."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.005)
    QApplication.processEvents()
    return bool(predicate())


class SpyService(WorkspaceService):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.calls: list[tuple] = []

    def list_workspaces(self):
        self.calls.append(("list",))
        return super().list_workspaces()

    def get_workspace(self, workspace_id: str):
        self.calls.append(("get", workspace_id))
        return super().get_workspace(workspace_id)


class FlakyListService(WorkspaceService):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.fail = True
        self.list_calls = 0

    def list_workspaces(self):
        self.list_calls += 1
        if self.fail:
            raise WorkspaceError("磁盘读取失败")
        return super().list_workspaces()


class GatedCreateService(WorkspaceService):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.gate = threading.Event()
        self.started = threading.Event()

    def create_workspace(self, name: str, path: str, *, workspace_id: str = "", owner: str = ""):
        self.started.set()
        self.gate.wait(3.0)
        return super().create_workspace(
            name, path, workspace_id=workspace_id, owner=owner
        )


class FakeOnboardingService:
    """Deterministic stand-in for the HEK Core onboarding engine."""

    def __init__(
        self,
        *,
        detect_result: dict | None = None,
        plan_status: str = "preview",
        apply_status: str = "ok",
        rollback_status: str = "ok",
    ) -> None:
        self.detect_result = detect_result
        self.plan_status = plan_status
        self.apply_status = apply_status
        self.rollback_status = rollback_status
        self.calls: list[tuple] = []
        self.params: dict | None = None
        self.checks_clean = False
        self.check_calls = 0
        self.rollback_calls = 0
        self.agent_state_result: dict = {
            "present": False,
            "valid": True,
            "state": None,
            "allowed_next": ["pending"],
            "message": "",
            "errors": [],
        }

    def list_agents(self):
        return [("claude", "Claude Code"), ("codex", "Codex")]

    def detect(self, root):
        self.calls.append(("detect", str(root)))
        if self.detect_result is not None:
            return dict(self.detect_result)
        return {
            "project_root": str(root),
            "state": "fresh",
            "status": "fresh",
            "stacks": {"detected": [{"domain": "backend", "stack": "python"}]},
            "prerequisites": {
                "git": {"available": True},
                "node": {"available": True, "version": "24.0.0"},
                "openspec": {"available": True, "version": "1.12.0"},
            },
            "recommended_actions": ["initialize"],
            "diagnostics": [],
        }

    def plan(self, root, params):
        self.calls.append(("plan", str(root), dict(params)))
        self.params = dict(params)
        if self.plan_status == "blocked":
            return {
                "status": "blocked",
                "blocked": True,
                "plan_id": "plan-blocked",
                "plan": {"actions": [], "errors": ["not a git repository"]},
                "warnings": [],
                "errors": ["not a git repository"],
                "diagnostics": [{"level": "blocked", "message": "not a git repository"}],
            }
        return {
            "status": "preview",
            "blocked": False,
            "plan_id": "plan-123",
            "plan": {
                "actions": [
                    {"kind": "create", "target": ".hek/project/identity.yaml", "reason": "installed asset"},
                    {"kind": "create", "target": ".hek/VERSION", "reason": "installed asset"},
                ],
                "warnings": [],
                "errors": [],
            },
            "warnings": [{"code": "onboarding.preserved", "message": "project facts preserved: none"}],
            "errors": [],
            "diagnostics": [],
        }

    def handoff(self, root, plan_id=None):
        self.calls.append(("handoff", str(root), plan_id))
        return {"prompt": "Fill placeholders and call hek_project_check."}

    def apply(self, root, plan_id):
        self.calls.append(("apply", str(root), plan_id))
        if self.apply_status != "ok":
            return {"status": "error", "errors": ["disk full"], "error_code": "apply.failed"}
        hek_dir = Path(root) / ".hek"
        hek_dir.mkdir(exist_ok=True)
        (hek_dir / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        return {
            "status": "ok",
            "plan_id": plan_id,
            "backup_id": "backup-1",
            "errors": [],
        }

    def rollback(self, root, backup_id):
        self.calls.append(("rollback", str(root), backup_id))
        self.rollback_calls += 1
        if self.rollback_status != "ok":
            return {
                "backup_id": backup_id,
                "results": [
                    {
                        "target": ".hek/VERSION",
                        "action": "removed",
                        "status": "error",
                        "message": "disk locked",
                    }
                ],
            }
        version = Path(root) / ".hek" / "VERSION"
        if version.exists():
            version.unlink()
        return {
            "backup_id": backup_id,
            "results": [
                {"target": ".hek/VERSION", "action": "removed", "status": "ok"}
            ],
        }

    def agent_state(self, root):
        self.calls.append(("agent_state", str(root)))
        return dict(self.agent_state_result)

    def check(self, root):
        self.calls.append(("check", str(root)))
        self.check_calls += 1
        if self.checks_clean:
            return {
                "ok": True,
                "checks": [
                    {"name": "kit-identity", "status": "passed", "message": "installed version 2.0.0"},
                    {"name": "placeholders", "status": "passed", "message": "all placeholders filled"},
                ],
                "placeholders": [],
            }
        return {
            "ok": False,
            "checks": [
                {"name": "kit-identity", "status": "passed", "message": "installed version 2.0.0"},
                {"name": "placeholders", "status": "failed", "message": "1 placeholder"},
            ],
            "placeholders": ["{{project_name}}"],
        }


class FakePtySession:
    """In-memory PTY session stand-in for terminal widget tests."""

    def __init__(
        self,
        argv: list[str],
        cwd: str,
        cols: int,
        rows: int,
        env: dict | None = None,
        *,
        initial: bytes = b"",
    ) -> None:
        import queue

        self.argv = list(argv)
        self.cwd = cwd
        self.cols = cols
        self.rows = rows
        self.env = env
        self.written = bytearray()
        self.terminated = False
        self.closed = False
        self._queue: "queue.Queue[bytes]" = queue.Queue()
        if initial:
            self._queue.put(initial)

    def read(self, size: int = 4096) -> bytes:
        import queue

        if self.closed:
            return b""
        try:
            return self._queue.get(timeout=0.05)
        except queue.Empty:
            return b""

    def write(self, data: bytes) -> None:
        self.written.extend(data)

    def push(self, data: bytes | str) -> None:
        payload = data.encode("utf-8") if isinstance(data, str) else bytes(data)
        self._queue.put(payload)

    def resize(self, cols: int, rows: int) -> None:
        self.cols, self.rows = cols, rows

    def terminate(self) -> None:
        self.terminated = True

    def close(self) -> None:
        self.closed = True

    @property
    def is_alive(self) -> bool:
        return not self.closed


class FakeSessionFactory:
    def __init__(self, initial: bytes = b"") -> None:
        self.initial = initial
        self.created: list[FakePtySession] = []

    def __call__(self, argv, cwd, cols, rows, env=None):
        session = FakePtySession(argv, cwd, cols, rows, env, initial=self.initial)
        self.created.append(session)
        return session


class FakeUninstallService:
    """Deterministic stand-in for the HEK Core uninstall engine."""

    def __init__(self, *, plan_status: str = "preview", apply_status: str = "ok") -> None:
        self.plan_status = plan_status
        self.apply_status = apply_status
        self.calls: list[tuple] = []
        self.keep_args: list[bool] = []

    def plan(self, root, *, keep_project_facts: bool = True):
        self.calls.append(("plan", str(root), keep_project_facts))
        self.keep_args.append(keep_project_facts)
        if self.plan_status == "blocked":
            return {
                "status": "blocked",
                "blocked": True,
                "plan_id": None,
                "removals": [],
                "preserved": [],
                "warnings": [],
                "errors": ["not a Git repository"],
                "diagnostics": [{"level": "blocked", "message": "not a Git repository"}],
            }
        removals = [
            {"target": ".hek/VERSION", "reason": "receipt recorded"},
            {"target": ".hek/kit/README.md", "reason": "receipt recorded"},
        ]
        if keep_project_facts:
            preserved = [
                {"target": ".hek/project/identity.yaml", "reason": "project fact (keep_project_facts)"}
            ]
        else:
            preserved = [
                {"target": ".hek/project/identity.yaml", "reason": "modified after install"}
            ]
            removals.append(
                {"target": ".hek/project/identity.yaml", "reason": "receipt recorded"}
            )
        return {
            "status": "preview",
            "blocked": False,
            "plan_id": "uninstall-plan-1",
            "removals": removals,
            "preserved": preserved,
            "warnings": [{"code": "uninstall.no-receipt", "message": "no installation receipt"}],
            "errors": [],
            "diagnostics": [],
        }

    def handoff(self, root, plan_id=None):
        self.calls.append(("handoff", str(root), plan_id))
        return {"prompt": "Fill placeholders and call hek_project_check."}

    def apply(self, root, plan_id):
        self.calls.append(("apply", str(root), plan_id))
        if self.apply_status != "ok":
            return {"status": "error", "errors": ["permission denied"], "error_code": "apply.failed"}
        version = Path(root) / ".hek" / "VERSION"
        if version.exists():
            version.unlink()
        return {
            "status": "ok",
            "plan_id": plan_id,
            "removed": [".hek/VERSION", ".hek/kit/README.md"],
            "preserved": [".hek/project/identity.yaml"],
            "pruned_dirs": [".hek/kit"],
            "receipt_record": ".hek/state/uninstall.json",
            "errors": [],
        }


class FakeUpgradeService:
    """Deterministic stand-in for the HEK Core upgrade/reinstall engine."""

    def __init__(
        self,
        *,
        current: str = "2.0.2",
        upgrade_available_flag: bool | None = True,
        plan_status: str = "preview",
        apply_status: str = "ok",
        checks_clean: bool = True,
    ) -> None:
        self.current = current
        self.upgrade_available_flag = upgrade_available_flag
        self.plan_status = plan_status
        self.apply_status = apply_status
        self.checks_clean = checks_clean
        self.calls: list[tuple] = []
        self.handoff_calls: list[dict] = []
        self.check_calls = 0
        self.agent_state_result: dict = {
            "present": False,
            "valid": True,
            "state": None,
            "allowed_next": ["pending"],
            "message": "",
            "errors": [],
        }

    def current_version(self) -> str:
        return self.current

    def upgrade_available(self, project) -> bool:
        if self.upgrade_available_flag is not None:
            return bool(self.upgrade_available_flag)
        return str(getattr(project, "hek_version", "") or "") < self.current

    def plan(self, root, mode="upgrade"):
        self.calls.append(("plan", str(root), mode))
        if self.plan_status == "blocked":
            return {
                "status": "blocked",
                "exit_code": 2,
                "blocked": True,
                "mode": mode,
                "plan_id": None,
                "plan": {"actions": [], "warnings": [], "errors": ["cannot upgrade"]},
                "warnings": [],
                "errors": ["cannot upgrade"],
                "diagnostics": [{"level": "blocked", "code": "upgrade.blocked", "message": "cannot upgrade"}],
                "installed_version": "2.0.0",
                "kit_version": self.current,
                "agent": "claude",
            }
        return {
            "status": "preview",
            "exit_code": 0,
            "blocked": False,
            "mode": mode,
            "plan_id": f"{mode}-plan-1",
            "plan": {
                "actions": [
                    {"kind": "sync", "target": ".hek/VERSION", "reason": "HEK installation state refresh"},
                    {"kind": "sync", "target": ".hek/state/kit-identity.json", "reason": "HEK installation state refresh"},
                ],
                "warnings": [],
                "errors": [],
            },
            "warnings": [{"code": "onboarding.preserved", "message": "project facts preserved: none"}],
            "errors": [],
            "diagnostics": [],
            "installed_version": "2.0.0",
            "kit_version": self.current,
            "state": "upgrade",
            "agent": "claude",
        }

    def apply(self, root, plan_id):
        self.calls.append(("apply", str(root), plan_id))
        if self.apply_status != "ok":
            return {"status": "error", "errors": ["disk full"], "error_code": "apply.failed"}
        version = Path(root) / ".hek" / "VERSION"
        version.parent.mkdir(parents=True, exist_ok=True)
        version.write_text(self.current + "\n", encoding="utf-8")
        self.upgrade_available_flag = False
        return {
            "status": "ok",
            "plan_id": plan_id,
            "errors": [],
            "backup_id": "backup-upgrade-1",
            "receipt": {"receipt_path": ".hek/state/receipts/upgrade.json"},
        }


    def handoff(self, root, plan_id=None, *, mode="upgrade", previous_version=None, reasons=None):
        self.calls.append(("handoff", str(root), plan_id, mode))
        self.handoff_calls.append(
            {
                "root": str(root),
                "plan_id": plan_id,
                "mode": mode,
                "previous_version": previous_version,
                "reasons": list(reasons or []),
            }
        )
        prompt = f"Verify HEK {mode} from {previous_version} and call hek_project_check."
        if reasons:
            prompt += " Fix: " + "; ".join(reasons)
        return {"prompt": prompt, "guide": "guide.md", "engineering_skill_resource": "hek://skill/engineering"}

    def check(self, root):
        self.calls.append(("check", str(root)))
        self.check_calls += 1
        if self.checks_clean:
            return {
                "ok": True,
                "checks": [{"name": "placeholders", "status": "passed", "message": "ok"}],
                "placeholders": [],
                "diagnostics": [],
            }
        return {
            "ok": False,
            "checks": [{"name": "placeholders", "status": "failed", "message": "1 placeholder"}],
            "placeholders": ["{{project_name}}"],
            "diagnostics": [],
        }

    def agent_state(self, root):
        self.calls.append(("agent_state", str(root)))
        return dict(self.agent_state_result)



def _fake_requirement(
    requirement_id: str,
    *,
    next_phase: str | None = "EXECUTE",
    projects: list[dict] | None = None,
    local: bool = False,
    profile: str | None = None,
) -> dict:
    rows = [dict(item) for item in (projects or [])]
    if not rows:
        if local:
            rows = [
                {"unit_id": "api", "project_name": "api", "project_path": "", "primary": True}
            ]
        else:
            rows = [
                {"unit_id": "api", "project_name": "api", "project_path": "api", "primary": True},
                {"unit_id": "web", "project_name": "web", "project_path": "web", "primary": False},
            ]
    project_summaries = []
    for index, row in enumerate(rows):
        is_primary = bool(row.get("primary", index == 0))
        unit_id = str(row.get("unit_id") or "unit")
        single_local = local and len(rows) == 1
        change_id = requirement_id if is_primary else f"{requirement_id}-{unit_id}"
        project_summaries.append(
            {
                "unit_id": unit_id,
                "project_name": str(row.get("project_name") or unit_id),
                "project_path": str(row.get("project_path") or ""),
                "change_id": change_id,
                "role": "local" if single_local else ("coordinator" if is_primary else "provider"),
                "status": "active",
                "is_primary": is_primary,
                "tasks": {"total": 2, "completed": 1, "pending": 1},
                "approval": {
                    "scope": "design" if single_local else ("coordinator" if is_primary else "design"),
                    "ok": False,
                },
                "governance": {"ok": True},
            }
        )
    phases = []
    for name in ("EXPLORE", "PROPOSE", "DESIGN", "EXECUTE", "REVIEW", "SYNC", "ARCHIVE"):
        ok = next_phase is None or name != next_phase
        diagnostics = (
            []
            if ok
            else [
                {
                    "code": "approval.required",
                    "level": "blocked",
                    "message": f"{project_summaries[0]['unit_id']}: approval required",
                }
            ]
        )
        phases.append({"phase": name, "ok": ok, "results": [], "diagnostics": diagnostics})
    result = {
        "requirement_id": requirement_id,
        "primary_unit_id": project_summaries[0]["unit_id"] if project_summaries else "api",
        "workspace_id": "ws-life",
        "coordinator": project_summaries[0] if project_summaries else None,
        "members": project_summaries[1:],
        "projects": project_summaries,
        "tasks": {
            "total": 2 * len(project_summaries),
            "completed": len(project_summaries),
            "pending": len(project_summaries),
        },
        "phases": phases,
        "next_phase": next_phase,
        "governance_ok": True,
        "approval_ok": False,
        "ok": next_phase is None,
    }
    if local:
        result["local"] = True
        result["artifacts"] = {
            "proposal": True,
            "design": True,
            "tasks": True,
            "specs": ["specs/capability-a/spec.md"],
            "governance": True,
        }
    else:
        result["local"] = False
    if profile:
        active = {
            "simple": ["PROPOSE", "EXECUTE", "ARCHIVE"],
            "standard": ["EXPLORE", "PROPOSE", "DESIGN", "EXECUTE", "REVIEW", "SYNC", "ARCHIVE"],
            "strict": ["EXPLORE", "PROPOSE", "DESIGN", "EXECUTE", "REVIEW", "SYNC", "ARCHIVE"],
        }.get(profile, ["EXPLORE", "PROPOSE", "DESIGN", "EXECUTE", "REVIEW", "SYNC", "ARCHIVE"])
        result["workflow"] = {
            "profile": profile,
            "active_phases": active,
            "min_gate_tier": None if profile == "simple" else "normal",
            "reflection_stages": [] if profile == "simple" else ["design", "review"],
            "approval_required": profile == "strict",
            "legacy": False,
        }
        result["reflections"] = {
            "design": {
                "required": profile != "simple",
                "ok": profile == "simple",
                "status": "not_required" if profile == "simple" else "missing",
                "path": None,
                "diagnostics": [],
            },
            "review": {
                "required": profile != "simple",
                "ok": profile == "simple",
                "status": "not_required" if profile == "simple" else "missing",
                "path": None,
                "diagnostics": [],
            },
        }
    return result


class FakeLifecycleService:
    """Deterministic stand-in for the unified Core requirement lifecycle service."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.create_status = "ok"
        self.validate_status = "ok"
        self.validate_draft_result: dict | None = None
        self.last_create_goal = None
        self.gates_status = "ok"
        self.archive_status = "ok"
        self.upgrade_status = "ok"
        self.workspace_projects: list[dict] = []
        self.requirements: list[dict] = []
        self._upgrade_requirement_id = ""
        self._upgrade_target = ""

    def _normalize(self, root, requirement: dict) -> dict:
        copy = dict(requirement)
        projects = []
        for project in copy.get("projects") or []:
            if not isinstance(project, dict):
                continue
            item = dict(project)
            if not item.get("project_path"):
                item["project_path"] = str(root)
            projects.append(item)
        copy["projects"] = projects
        copy["coordinator"] = next(
            (item for item in projects if item.get("is_primary")), None
        )
        copy["members"] = [item for item in projects if not item.get("is_primary")]
        copy["requirement_id"] = str(requirement.get("requirement_id") or "")
        return copy

    def requirement_overview(self, root, *, workspace_id=None):
        self.calls.append(("requirement_overview", str(root)))
        return {
            "status": "ok",
            "exit_code": 0,
            "multi_repo": bool(self.workspace_projects),
            "workspace_id": "ws-life",
            "primary_unit_id": "api",
            "projects": [dict(item) for item in self.workspace_projects],
            "requirements": [
                self._normalize(root, item) for item in self.requirements
            ],
            "linked_change_ids": [],
        }

    def validate_requirement_draft(self, root, draft, *, workspace_id=None):
        self.calls.append(
            (
                "validate_requirement_draft",
                str(root),
                dict(draft),
                workspace_id,
            )
        )
        if self.validate_draft_result is not None:
            return dict(self.validate_draft_result)
        change_id = str(draft.get("change_id") or "")
        members = [
            str(item) for item in (draft.get("member_paths") or []) if str(item or "")
        ]
        profile = draft.get("profile")
        return {
            "status": "ok",
            "exit_code": 0,
            "ok": True,
            "change_id": change_id,
            "mode": "multi" if members else "single",
            "effective_schema": (
                "harness-quick" if profile == "simple" else "harness-engineering"
            ),
            "profile": profile,
            "coordinator": {"change_id": change_id},
            "member_changes": [
                {
                    "unit_id": Path(path).name,
                    "change_id": f"{change_id}-{Path(path).name}",
                    "path": path,
                }
                for path in members
            ],
            "diagnostics": [],
            "errors": [],
        }

    def create_requirement(
        self,
        root,
        change_id,
        member_paths,
        *,
        schema="harness-engineering",
        description=None,
        goal=None,
        workspace_id=None,
        profile=None,
    ):
        self.last_create_goal = goal
        self.calls.append(
            (
                "create_requirement",
                str(root),
                change_id,
                list(member_paths),
                schema,
                description,
                profile,
            )
        )
        if self.create_status != "ok":
            return {
                "status": "blocked",
                "errors": ["change already exists"],
                "error_code": "spec.exists",
            }
        if member_paths:
            members = []
            for path in member_paths:
                name = Path(path).name
                unit = next(
                    (
                        str(item.get("unit_id"))
                        for item in self.workspace_projects
                        if Path(str(item.get("project_path") or "")).resolve()
                        == Path(path).resolve()
                    ),
                    name,
                )
                members.append(
                    {
                        "unit_id": unit,
                        "project_name": name,
                        "project_path": str(path),
                        "primary": False,
                    }
                )
            projects = [
                {
                    "unit_id": "api",
                    "project_name": Path(str(root)).name,
                    "project_path": str(root),
                    "primary": True,
                },
                *members,
            ]
            self.requirements.append(
                _fake_requirement(change_id, projects=projects, profile=profile)
            )
        else:
            self.requirements.append(
                _fake_requirement(
                    change_id, local=True, next_phase="EXPLORE", profile=profile
                )
            )
        return {
            "status": "ok",
            "requirement_id": change_id,
            "change_id": change_id,
        }

    def validate_requirement(self, root, requirement_id, *, workspace_id=None):
        self.calls.append(("validate_requirement", str(root), requirement_id))
        if self.validate_status == "ok":
            return {
                "status": "ok",
                "ok": True,
                "requirement_id": requirement_id,
                "change_id": requirement_id,
                "errors": [],
            }
        return {
            "status": "blocked",
            "ok": False,
            "requirement_id": requirement_id,
            "change_id": requirement_id,
            "errors": ["web: validation failed"],
            "diagnostics": [
                {
                    "code": "spec.invalid",
                    "level": "blocked",
                    "message": "web: validation failed",
                }
            ],
        }

    def check_requirement_phase(self, root, requirement_id, phase, *, tier=None, workspace_id=None):
        self.calls.append(("check_requirement_phase", str(root), requirement_id, phase))
        if self.validate_status == "ok":
            return {
                "status": "ok",
                "ok": True,
                "requirement_id": requirement_id,
                "change_id": requirement_id,
                "phase": phase,
                "diagnostics": [],
            }
        return {
            "status": "blocked",
            "ok": False,
            "requirement_id": requirement_id,
            "change_id": requirement_id,
            "phase": phase,
            "errors": ["api: approval required"],
            "diagnostics": [
                {
                    "code": "approval.required",
                    "level": "blocked",
                    "message": "api: approval required",
                }
            ],
        }

    def run_requirement_gates(self, root, requirement_id, *, stage="review", tier="normal", workspace_id=None):
        self.calls.append(
            ("run_requirement_gates", str(root), requirement_id, stage)
        )
        if self.gates_status == "ok":
            return {
                "status": "ok",
                "ok": True,
                "requirement_id": requirement_id,
                "change_id": requirement_id,
                "stage": stage,
                "results": [],
            }
        return {
            "status": "blocked",
            "ok": False,
            "requirement_id": requirement_id,
            "change_id": requirement_id,
            "stage": stage,
            "errors": ["web: hard gate failed"],
            "diagnostics": [
                {
                    "code": "gates.hard-gate-failed",
                    "level": "blocked",
                    "message": "web: hard gate failed",
                }
            ],
        }

    def plan_workflow_upgrade(
        self, root, requirement_id, target_profile, *, workspace_id=None
    ):
        self.calls.append(
            (
                "plan_workflow_upgrade",
                str(root),
                requirement_id,
                target_profile,
            )
        )
        if self.upgrade_status != "ok":
            return {
                "status": "blocked",
                "exit_code": 2,
                "error_code": "workflow.upgrade-invalid-transition",
                "errors": ["upgrade blocked"],
                "diagnostics": [
                    {
                        "code": "workflow.upgrade-invalid-transition",
                        "level": "blocked",
                        "message": "upgrade blocked",
                    }
                ],
            }
        self._upgrade_requirement_id = requirement_id
        self._upgrade_target = target_profile
        current = next(
            (
                str((item.get("workflow") or {}).get("profile") or "legacy")
                for item in self.requirements
                if item.get("requirement_id") == requirement_id
            ),
            "standard",
        )
        return {
            "status": "preview",
            "exit_code": 0,
            "blocked": False,
            "plan_id": f"plan-{requirement_id}",
            "requirement_id": requirement_id,
            "from_profile": current,
            "target_profile": target_profile,
            "added_requirements": ["approval.design"] if target_profile == "strict" else ["gates.review-sync"],
        }

    def apply_workflow_upgrade(self, root, plan_id):
        self.calls.append(("apply_workflow_upgrade", str(root), plan_id))
        if self.upgrade_status != "ok":
            return {
                "status": "blocked",
                "exit_code": 2,
                "errors": ["apply failed"],
                "diagnostics": [
                    {
                        "code": "workflow.upgrade-failed",
                        "level": "blocked",
                        "message": "apply failed",
                    }
                ],
            }
        target = self._upgrade_target or "standard"
        for index, item in enumerate(self.requirements):
            if item.get("requirement_id") == self._upgrade_requirement_id:
                workflow = dict(item.get("workflow") or {})
                workflow["profile"] = target
                workflow["approval_required"] = target == "strict"
                workflow["active_phases"] = (
                    ["PROPOSE", "EXECUTE", "ARCHIVE"]
                    if target == "simple"
                    else ["EXPLORE", "PROPOSE", "DESIGN", "EXECUTE", "REVIEW", "SYNC", "ARCHIVE"]
                )
                item = dict(item)
                item["workflow"] = workflow
                item["reflections"] = {
                    "design": {
                        "required": target != "simple",
                        "ok": target == "simple",
                        "status": "not_required" if target == "simple" else "missing",
                        "path": None,
                        "diagnostics": [],
                    },
                    "review": {
                        "required": target != "simple",
                        "ok": target == "simple",
                        "status": "not_required" if target == "simple" else "missing",
                        "path": None,
                        "diagnostics": [],
                    },
                }
                self.requirements[index] = item
        return {
            "status": "ok",
            "exit_code": 0,
            "plan_id": plan_id,
            "requirement_id": self._upgrade_requirement_id,
            "target_profile": target,
        }

    def archive_requirement(self, root, requirement_id, *, confirm=True, workspace_id=None):
        self.calls.append(
            ("archive_requirement", str(root), requirement_id, bool(confirm))
        )
        if self.archive_status != "ok":
            return {
                "status": "blocked",
                "requirement_id": requirement_id,
                "change_id": requirement_id,
                "errors": ["web: ARCHIVE phase check failed"],
                "diagnostics": [
                    {
                        "code": "lifecycle.phase-blocked",
                        "level": "blocked",
                        "message": "web: ARCHIVE phase check failed",
                    }
                ],
            }
        self.requirements = [
            item
            for item in self.requirements
            if item.get("requirement_id") != requirement_id
        ]
        return {
            "status": "ok",
            "requirement_id": requirement_id,
            "change_id": requirement_id,
            "archived": True,
        }


def _desktop_request(operation: str, request_id: str, params: dict, *, requester: str = "agent") -> dict:
    return {
        "schema_version": 1,
        "request_id": request_id,
        "operation": operation,
        "status": "pending",
        "params": params,
        "requester": requester,
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-01T00:00:00Z",
        "decided_at": None,
        "decided_by": None,
        "result": None,
        "error": None,
    }


class FakeDesktopRequestService:
    """Deterministic stand-in for the Desktop request queue/executor."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.pending: list[dict] = []
        self.user_prompts: list[dict] = []
        self.requirement_drafts: list[dict] = []
        self.sessions: dict[str, dict] = {}
        self._session_seq = 0
        self.preview_result: dict = {
            "status": "ok",
            "preview": {
                "scope": "design",
                "digest": "sha256:abc123",
                "approval_mode": "single",
                "candidates": [
                    {"id": "alice", "name": "Alice Zhang"},
                    {"id": "bob", "name": "Bob Li"},
                ],
            },
        }
        self.execute_result: dict = {"status": "ok"}
        self.reject_result: dict = {"status": "rejected"}

    def queue(self, request: dict) -> None:
        self.pending.append(dict(request))

    def _drop(self, request_id: str) -> None:
        self.pending = [item for item in self.pending if item.get("request_id") != request_id]

    def list_pending(self, root):
        self.calls.append(("list", str(root)))
        return [
            dict(item)
            for item in self.pending
            if item.get("status", "pending") == "pending"
        ]

    def preview_approval(self, root, request):
        self.calls.append(("preview", str(root), request.get("request_id")))
        return dict(self.preview_result)

    def execute(self, root, request, *, approver_id=None):
        self.calls.append(
            ("execute", str(root), request.get("request_id"), approver_id)
        )
        self._drop(str(request.get("request_id") or ""))
        return dict(self.execute_result)

    def reject(self, root, request_id):
        self.calls.append(("reject", str(root), request_id))
        self._drop(str(request_id))
        return dict(self.reject_result)

    def decide(self, project_root, request_id, status, *, result=None, error=None):
        self.calls.append(
            ("decide", str(project_root), request_id, status, result, error)
        )
        for item in self.requirement_drafts:
            if item.get("request_id") == request_id and item.get("status") == "pending":
                item["status"] = status
                item["result"] = result
                item["error"] = error
                item["decided_by"] = "desktop-gui"
        self._drop(str(request_id))
        return {"status": status, "request_id": request_id}

    def approve_local(self, root, *, scope, change_id, approver_id, requester="desktop-user"):
        self.calls.append(
            ("approve_local", str(root), scope, change_id, approver_id, requester)
        )
        if self.execute_result.get("status") != "ok":
            return dict(self.execute_result)
        return {
            "status": "ok",
            "scope": scope,
            "change_id": change_id,
            "approver_id": approver_id,
        }

    # ── Desktop user prompt session host APIs ─────────────────────────────
    @staticmethod
    def _norm_root(root) -> str:
        return os.path.normcase(str(Path(str(root)).resolve()))

    def create_session(self, project_root, *, kind="terminal", workspace_id=None):
        self._session_seq += 1
        session_id = f"ds-fake-{self._session_seq}"
        token = f"tok-{self._session_seq}"
        record = {
            "schema_version": 1,
            "session_id": session_id,
            "token": token,
            "project_root": str(project_root),
            "workspace_id": workspace_id,
            "kind": kind,
            "created_at": "2026-01-01T00:00:00Z",
            "env": {
                "HEK_DESKTOP_SESSION_ID": session_id,
                "HEK_DESKTOP_SESSION_TOKEN": token,
            },
        }
        self.sessions[session_id] = record
        self.calls.append(("create_session", self._norm_root(project_root), kind))
        return dict(record)

    def end_session(self, session_id):
        record = self.sessions.pop(str(session_id), None)
        if record is None:
            return False
        self.calls.append(("end_session", str(session_id)))
        for prompt in self.user_prompts:
            if (
                prompt.get("session_id") == session_id
                and prompt.get("status") == "pending"
            ):
                prompt["status"] = "cancelled"
                prompt["error"] = "desktop session ended"
        for draft in self.requirement_drafts:
            if (
                draft.get("session_id") == session_id
                and draft.get("status") == "pending"
            ):
                draft["status"] = "cancelled"
                draft["error"] = "desktop session ended"
        return True

    def list_user_prompts(self, project_root, *, session_id="", status="pending"):
        target = self._norm_root(project_root)
        return [
            dict(item)
            for item in self.user_prompts
            if self._norm_root(item.get("project_root") or "") == target
            and (not session_id or item.get("session_id") == session_id)
            and (status is None or item.get("status") == status)
        ]

    def list_requirement_drafts(self, project_root, *, session_id="", status="pending"):
        target = self._norm_root(project_root)
        return [
            dict(item)
            for item in self.requirement_drafts
            if self._norm_root(item.get("project_root") or "") == target
            and (not session_id or item.get("session_id") == session_id)
            and (status is None or item.get("status") == status)
        ]

    def queue_requirement_draft(self, request: dict) -> dict:
        entry = dict(request)
        entry.setdefault("operation", "requirement.draft")
        entry.setdefault("status", "pending")
        entry.setdefault("project_root", "")
        entry.setdefault("decided_by", None)
        entry.setdefault("error", None)
        entry.setdefault("result", None)
        self.requirement_drafts.append(entry)
        return entry

    def queue_user_prompt(self, request: dict) -> dict:
        entry = dict(request)
        entry.setdefault("operation", "user.prompt")
        entry.setdefault("status", "pending")
        entry.setdefault("project_root", "")
        entry.setdefault("decided_by", None)
        entry.setdefault("error", None)
        entry.setdefault("result", None)
        self.user_prompts.append(entry)
        return entry

    def _find_prompt(self, request_id: str) -> dict | None:
        for item in self.user_prompts:
            if item.get("request_id") == request_id:
                return item
        return None

    def answer_user_prompt(self, project_root, request_id, result):
        prompt = self._find_prompt(str(request_id))
        if prompt is None or prompt.get("status") != "pending":
            return {"status": "error", "error_code": "request.not-pending", "errors": ["not pending"]}
        prompt["status"] = "answered"
        prompt["result"] = dict(result or {})
        prompt["decided_by"] = "desktop-gui"
        self.calls.append(
            ("answer_user_prompt", self._norm_root(project_root), str(request_id), dict(result or {}))
        )
        return dict(prompt)

    def cancel_user_prompt(self, project_root, request_id, *, error="cancelled by user in HEK Desktop"):
        prompt = self._find_prompt(str(request_id))
        if prompt is None or prompt.get("status") != "pending":
            return {"status": "error", "error_code": "request.not-pending", "errors": ["not pending"]}
        prompt["status"] = "cancelled"
        prompt["error"] = error
        prompt["decided_by"] = "desktop-gui"
        self.calls.append(("cancel_user_prompt", self._norm_root(project_root), str(request_id)))
        return dict(prompt)

    def expire_user_prompt(self, project_root, request_id, *, error="prompt expired before user answered"):
        prompt = self._find_prompt(str(request_id))
        if prompt is None or prompt.get("status") != "pending":
            return {"status": "error", "error_code": "request.not-pending", "errors": ["not pending"]}
        prompt["status"] = "expired"
        prompt["error"] = error
        prompt["decided_by"] = "system"
        self.calls.append(("expire_user_prompt", self._norm_root(project_root), str(request_id)))
        return dict(prompt)


class FailingDeleteService(WorkspaceService):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.fail = True

    def delete_workspace(self, workspace_id: str, *, delete_directory: bool = False):
        if self.fail:
            raise WorkspaceError("disk locked")
        return super().delete_workspace(workspace_id, delete_directory=delete_directory)


class ControlledDetailService(WorkspaceService):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.blocked_ids: set[str] = set()
        self.gates: dict[str, threading.Event] = {}
        self.started: dict[str, threading.Event] = {}

    def block(self, workspace_id: str) -> threading.Event:
        self.blocked_ids.add(workspace_id)
        self.gates[workspace_id] = threading.Event()
        self.started[workspace_id] = threading.Event()
        return self.gates[workspace_id]

    def get_workspace(self, workspace_id: str):
        if workspace_id in self.blocked_ids:
            self.started[workspace_id].set()
            self.gates[workspace_id].wait(3.0)
        return super().get_workspace(workspace_id)


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class V2DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from hek_desktop.i18n import set_language
        from hek_desktop.services.agent_language import set_agent_language
        from hek_desktop.theme import set_theme

        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        set_theme("light")
        self.addCleanup(set_theme, "light")
        set_language("en")
        self.addCleanup(set_language, "en")
        set_agent_language("auto")
        self.addCleanup(set_agent_language, "auto")
        self.fake_tools = [
            ToolInfo("python", "Python", "3.11.8"),
            ToolInfo("node", "Node.js", "22.11.0"),
            ToolInfo("openspec", "OpenSpec", "1.12.0"),
            ToolInfo("core", "HEK Core", "2.0.0"),
            ToolInfo("claude", "Claude Code", "2.0.14"),
            ToolInfo("codex", "Codex", "0.42.0"),
        ]
        tools_patch = patch(
            "hek_desktop.components.runtime_environment_tags.probe_tools",
            side_effect=lambda: list(self.fake_tools),
        )
        tools_patch.start()
        self.addCleanup(tools_patch.stop)
        agents_patch = patch(
            "hek_desktop.components.agent_environment_tags.probe_agents",
            side_effect=lambda: [
                tool
                for tool in self.fake_tools
                if tool.key not in ("python", "node", "openspec") and tool.version
            ],
        )
        agents_patch.start()
        self.addCleanup(agents_patch.stop)
        self.tmp_path = Path(self._tmp.name)
        self.store_path = self.tmp_path / "workspaces.json"
        self.settings_path = self.tmp_path / "settings.ini"
        self.service = SpyService(self.store_path)
        self.settings = QSettings(str(self.settings_path), QSettings.Format.IniFormat)

    def _cleanup_window(self, window) -> None:
        from PySide6.QtCore import QCoreApplication, QEvent

        try:
            window.close()
            window.deleteLater()
        except RuntimeError:
            pass
        QCoreApplication.sendPostedEvents(None, int(QEvent.Type.DeferredDelete))
        QApplication.processEvents()

    def _make_window(
        self,
        service: WorkspaceService | None = None,
        settings: QSettings | None = None,
        onboarding_service: object | None = None,
        uninstall_service: object | None = None,
        terminal_session_factory: object | None = None,
        upgrade_service: object | None = None,
        lifecycle_service: object | None = None,
        desktop_request_service: object | None = None,
        workspace_binding_service: object | None = None,
        membership_service: object | None = None,
        maintenance_service: object | None = None,
        git_service: object | None = None,
        board_service: object | None = None,
        approval_config_service: object | None = None,
        migration_service: object | None = None,
        gates_service: object | None = None,
        requirement_draft_store: object | None = None,
    ):
        from hek_desktop.services.requirement_draft_store import RequirementDraftStore
        from hek_desktop.windows.main_window import MainWindow

        if requirement_draft_store is None:
            requirement_draft_store = RequirementDraftStore(
                self.tmp_path / "requirement-drafts"
            )
        window = MainWindow(
            workspace_service=service or self.service,
            settings=settings or self.settings,
            onboarding_service=onboarding_service,
            uninstall_service=uninstall_service,
            terminal_session_factory=terminal_session_factory,
            upgrade_service=upgrade_service,
            lifecycle_service=lifecycle_service,
            desktop_request_service=desktop_request_service,
            workspace_binding_service=workspace_binding_service,
            membership_service=membership_service,
            maintenance_service=maintenance_service,
            git_service=git_service,
            board_service=board_service,
            approval_config_service=approval_config_service,
            migration_service=migration_service,
            gates_service=gates_service,
            requirement_draft_store=requirement_draft_store,
        )
        window.show()
        self.addCleanup(self._cleanup_window, window)
        return window

    def _row_for(self, list_page, workspace_id: str):
        from PySide6.QtCore import Qt

        for row_index in range(list_page.list_widget.count()):
            item = list_page.list_widget.item(row_index)
            if item.data(Qt.ItemDataRole.UserRole) == workspace_id:
                return list_page.list_widget.itemWidget(item)
        raise AssertionError(f"row not found: {workspace_id}")

    # ── home (workspace page) ─────────────────────────────────────────────
    def test_home_is_workspace_page_with_settings_icon(self) -> None:
        from hek_desktop.navigation import PageKey

        window = self._make_window()
        self.assertEqual(window.navigator.current, PageKey.WORKSPACE_LIST)
        self.assertEqual(window.stack.count(), 6)

        page = window.workspace_list_page
        # Linear glyph keeps the title-bar icons visually consistent (line style).
        self.assertEqual(page.settings_button.text(), "tune")
        self.assertEqual(page.settings_button.toolTip(), "Settings")
        self.assertEqual(page.settings_button.font().family(), "Material Icons")
        self.assertEqual(page.settings_button.font().pixelSize(), 18)
        self.assertTrue(page.settings_button.isEnabled())
        # Add and Settings icons live in the custom window title bar.
        title_bar = window._title_bar
        self.assertEqual(page.header._layout.indexOf(page.settings_button), -1)
        self.assertEqual(page.header._layout.indexOf(page.new_button), -1)
        self.assertEqual(title_bar.title_bar_actions(), [page.new_button, page.settings_button])
        self.assertIs(page.new_button.parentWidget(), title_bar)
        self.assertIs(page.settings_button.parentWidget(), title_bar)
        self.assertGreaterEqual(title_bar._actions_layout.indexOf(page.new_button), 0)
        self.assertGreaterEqual(title_bar._actions_layout.indexOf(page.settings_button), 0)
        self.assertIs(window.menuWidget(), title_bar)
        self.assertFalse(title_bar.title_label.isVisible())
        self.assertEqual(window.windowTitle(), "")
        # Window controls replace the native caption.
        self.assertEqual(title_bar.minimize_button.toolTip(), "Minimize")
        self.assertEqual(title_bar.maximize_button.toolTip(), "Maximize")
        self.assertEqual(title_bar.close_button.toolTip(), "Close")
        self.assertEqual(title_bar.close_button.property("titleBarControl"), "close")
        # Title-bar glyphs are one size smaller than page-header icons (22px) and
        # share the same linear Material Icons style.
        for button in (
            page.new_button,
            page.settings_button,
            title_bar.minimize_button,
            title_bar.maximize_button,
            title_bar.close_button,
        ):
            self.assertEqual(button.font().family(), "Material Icons")
            self.assertEqual(button.font().pixelSize(), 18)
        # Bottom status bar only carries environment tags.
        bottom_bar = page.layout().itemAt(2).layout()
        self.assertEqual(bottom_bar.indexOf(page.new_button), -1)
        self.assertEqual(bottom_bar.indexOf(page.settings_button), -1)
        self.assertEqual(page.layout().count(), 3)
        self.assertTrue(_wait(lambda: page.state == "empty"))
        self.assertTrue(_wait(lambda: page.runtime_tags.runtime_ready))
        self.assertEqual(self.service.calls, [("list",)])
        # Runtime environment detection now lives at the bottom-left as tags.
        runtime = page.runtime_tags
        self.assertEqual(
            runtime.tags,
            ["Python 3.11.8", "Node.js 22.11.0", "OpenSpec 1.12.0", "HEK Core 2.0.0"],
        )
        self.assertEqual(runtime.install_buttons, {})
        # Header "new" is an icon and stays hidden while there are no workspaces.
        self.assertEqual(page.new_button.text(), "add")
        self.assertEqual(page.new_button.toolTip(), "New Workspace")
        self.assertEqual(page.new_button.font().family(), "Material Icons")
        self.assertFalse(page.new_button.isVisible())
        self.assertFalse(page.new_button.isEnabled())
        self.assertTrue(page.empty_create_button.isEnabled())

    def test_theme_fonts_registered(self) -> None:
        from PySide6.QtGui import QFontDatabase

        window = self._make_window()
        families = QFontDatabase.families()
        self.assertIn("MiSans", families)
        self.assertIn("Material Icons", families)
        # Home page omits the software name from the window title bar.
        self.assertEqual(window.windowTitle(), "")
        self.assertEqual(window.workspace_list_page.title_label.font().family(), "MiSans")

    # ── workspace list ────────────────────────────────────────────────────
    def test_list_empty_state_and_load_request(self) -> None:
        from hek_desktop.navigation import PageKey

        window = self._make_window()
        page = window.workspace_list_page
        self.assertEqual(page.state, "loading")
        self.assertFalse(page.new_button.isEnabled())
        self.assertFalse(page.new_button.isVisible())
        self.assertTrue(_wait(lambda: page.state == "empty"))
        self.assertTrue(_wait(lambda: page.runtime_tags.runtime_ready))
        self.assertEqual(self.service.calls, [("list",)])
        self.assertFalse(page.new_button.isVisible())
        self.assertFalse(page.new_button.isEnabled())
        self.assertTrue(page.empty_create_button.isEnabled())

    def test_list_error_state_and_retry_without_modal(self) -> None:
        from hek_desktop.navigation import PageKey

        service = FlakyListService(self.store_path)
        window = self._make_window(service=service)
        page = window.workspace_list_page
        self.assertTrue(_wait(lambda: page.state == "error"))
        self.assertIn("磁盘读取失败", page.error_label.text())
        self.assertEqual(service.list_calls, 1)

        service.fail = False
        page.retry_button.click()
        self.assertTrue(_wait(lambda: page.state == "empty"))
        self.assertEqual(service.list_calls, 2)

    def test_list_ready_enter_switches_and_double_click(self) -> None:
        from hek_desktop.navigation import PageKey
        from hek_desktop.windows.main_window import KEY_LAST_WORKSPACE

        workspace = self.service.create_workspace("Demo", str(self.tmp_path), owner="alice")
        window = self._make_window()
        page = window.workspace_list_page
        self.assertTrue(_wait(lambda: page.state == "ready"))
        self.assertTrue(_wait(lambda: page.runtime_tags.runtime_ready))
        self.assertEqual(page.list_widget.count(), 1)
        # With workspaces present, the header "new" icon is shown.
        self.assertTrue(page.new_button.isVisible())
        self.assertTrue(page.new_button.isEnabled())

        row = self._row_for(page, workspace.workspace_id)
        # Home rows display the owner, workspace ID and path.
        self.assertEqual(row.owner_label.text(), "Owner: alice")
        self.assertEqual(row.id_label.text(), workspace.workspace_id)
        self.assertEqual(row.path_label.text(), workspace.path)
        self.assertEqual(row.icon_label.text(), "folder_open")
        row.enter_button.click()
        self.assertEqual(window.navigator.current, PageKey.WORKSPACE_OVERVIEW)
        # Entering a workspace from the list writes last_workspace_id immediately.
        self.assertEqual(self.settings.value(KEY_LAST_WORKSPACE), workspace.workspace_id)

        detail = window.workspace_overview_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        self.assertEqual(detail.title_label.text(), "Demo")
        # Switch is an icon button with a hover tooltip like the other icon buttons.
        self.assertEqual(detail.switch_button.text(), "swap_horiz")
        self.assertEqual(detail.switch_button.font().family(), "Material Icons")
        self.assertEqual(detail.switch_button.toolTip(), "Switch Workspace")
        self.assertEqual(detail.switch_button.accessibleName(), "Switch Workspace")

        detail.switch_button.click()
        self.assertEqual(window.navigator.current, PageKey.WORKSPACE_LIST)
        self.assertTrue(_wait(lambda: page.state == "ready"))

        item = page.list_widget.item(0)
        page.list_widget.itemDoubleClicked.emit(item)
        self.assertEqual(window.navigator.current, PageKey.WORKSPACE_OVERVIEW)
        self.assertTrue(_wait(lambda: detail.state == "ready"))

    def test_list_rows_shrink_when_window_is_resized_down(self) -> None:
        root = self.tmp_path / "resize_ws"
        root.mkdir()
        for name in ("alpha", "beta"):
            (root / name / ".git").mkdir(parents=True)
        workspace = self.service.create_workspace("Resize", str(root))

        window = self._make_window()
        page = window.workspace_list_page
        self.assertTrue(_wait(lambda: page.state == "ready"))
        row = page.list_widget.itemWidget(page.list_widget.item(0))

        window.resize(1600, 900)
        self.assertTrue(_wait(lambda: row.width() > 1200))
        window.resize(960, 640)
        self.assertTrue(
            _wait(lambda: row.width() <= page.list_widget.viewport().width())
        )
        self.assertEqual(row.width(), page.list_widget.visualItemRect(page.list_widget.item(0)).width())

        self._row_for(page, workspace.workspace_id).enter_button.click()
        detail = window.workspace_overview_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        project_row = detail.project_rows[0]

        window.resize(1600, 900)
        self.assertTrue(_wait(lambda: project_row.width() > 1200))
        window.resize(960, 640)
        self.assertTrue(
            _wait(
                lambda: project_row.width()
                <= detail.project_list.viewport().width()
            )
        )
        self.assertEqual(
            project_row.width(),
            detail.project_list.visualItemRect(detail.project_list.item(0)).width(),
        )

    # ── create ────────────────────────────────────────────────────────────
    def test_create_dialog_validation_and_submit_disables_buttons(self) -> None:
        from hek_desktop.navigation import PageKey
        from hek_desktop.windows.main_window import KEY_LAST_WORKSPACE

        self.service.create_workspace("Existing", str(self.tmp_path))
        service = GatedCreateService(self.store_path)
        window = self._make_window(service=service)
        page = window.workspace_list_page
        self.assertTrue(_wait(lambda: page.state == "ready"))
        self.assertTrue(_wait(lambda: page.runtime_tags.runtime_ready))

        page.new_button.click()
        dialog = page._create_dialog
        self.assertIsNotNone(dialog)
        self.assertEqual(dialog.name_field.text(), "")
        self.assertFalse(dialog.confirm_button.isEnabled())

        # Immediate duplicate check (case-insensitive).
        dialog.name_field.setText("existing")
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.assertIn("already exists", dialog.helper_label.text())

        # 1–30 character bounds.
        dialog.name_field.setText("   ")
        self.assertFalse(dialog.confirm_button.isEnabled())
        dialog.name_field.setText("x" * 31)
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.assertIn("30", dialog.helper_label.text())
        dialog.name_field.setText("x" * 30)
        # Name alone is not enough: a valid working directory is required.
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.assertIn("working directory", dialog.helper_label.text().lower())
        self.assertEqual(dialog.browse_button.text(), "folder_open")
        self.assertEqual(dialog.browse_button.toolTip(), "Select Working Directory")

        dialog.path_field.setText(str(self.tmp_path / "missing-dir"))
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.assertIn("not a folder", dialog.helper_label.text())

        dialog.path_field.setText(str(self.tmp_path))
        self.assertTrue(dialog.confirm_button.isEnabled())

        dialog.name_field.setText("  团队工作区  ")
        self.assertTrue(dialog.confirm_button.isEnabled())
        dialog.confirm_button.click()
        self.assertTrue(service.started.wait(2.0))
        _wait(lambda: False, timeout=0.05)
        # While submitting, all actions/input are disabled.
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.assertFalse(dialog.cancel_button.isEnabled())
        self.assertFalse(dialog.name_field.isEnabled())
        self.assertFalse(dialog.path_field.isEnabled())
        self.assertFalse(dialog.browse_button.isEnabled())
        self.assertEqual(dialog.confirm_button.text(), "Creating…")

        service.gate.set()
        self.assertTrue(_wait(lambda: window.navigator.current == PageKey.WORKSPACE_OVERVIEW))
        detail = window.workspace_overview_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        self.assertEqual(detail.title_label.text(), "团队工作区")
        expected_path = str(self.tmp_path.resolve())
        detail.info_button.click()
        details = detail._details_dialog
        self.assertIsNotNone(details)
        self.assertEqual(details.value_text("detail.field_path"), expected_path)
        self.assertEqual(details.value_text("detail.field_name"), "团队工作区")
        details.close_button.click()
        self.assertTrue(_wait(lambda: detail._details_dialog is None))
        saved = self.service.list_workspaces()
        self.assertEqual([item.name for item in saved], ["Existing", "团队工作区"])
        self.assertEqual(saved[1].path, expected_path)
        self.assertEqual(self.settings.value(KEY_LAST_WORKSPACE), saved[1].workspace_id)

    # ── delete ────────────────────────────────────────────────────────────
    def test_delete_workspace_via_row_icon_requires_confirmation(self) -> None:
        from hek_desktop.services.workspace_service import WorkspaceNotFound

        work_dir = self.tmp_path / "proj"
        work_dir.mkdir()
        first = self.service.create_workspace("First", str(work_dir))
        second = self.service.create_workspace("Second", str(self.tmp_path))
        window = self._make_window()
        page = window.workspace_list_page
        self.assertTrue(_wait(lambda: page.state == "ready"))
        self.assertEqual(page.list_widget.count(), 2)

        row = self._row_for(page, first.workspace_id)
        self.assertEqual(row.delete_button.text(), "delete")
        self.assertEqual(row.delete_button.toolTip(), "Delete Workspace")
        self.assertEqual(row.delete_button.font().family(), "Material Icons")

        # Cancel keeps the workspace.
        row.delete_button.click()
        dialog = page._delete_dialog
        self.assertIsNotNone(dialog)
        self.assertEqual(dialog.windowTitle(), "Delete Workspace")
        self.assertIn("First", dialog._message_label.text())
        self.assertEqual(dialog.confirm_button.text(), "Delete")
        # Deleting the working directory is opt-in and unchecked by default.
        self.assertIsNotNone(dialog.checkbox)
        self.assertFalse(dialog.checkbox.isChecked())
        self.assertIn("delete the working directory", dialog.checkbox.text())
        dialog.cancel_button.click()
        _wait(lambda: False, timeout=0.05)
        self.assertIsNone(page._delete_dialog)
        self.assertEqual(len(self.service.list_workspaces()), 2)

        # Confirm removes only the workspace record; files stay untouched.
        row.delete_button.click()
        dialog = page._delete_dialog
        dialog.confirm_button.click()
        self.assertTrue(_wait(lambda: page.state == "ready" and page.list_widget.count() == 1))
        self.assertIsNone(page._delete_dialog)
        self.assertEqual(
            [item.workspace_id for item in self.service.list_workspaces()],
            [second.workspace_id],
        )
        self.assertTrue(work_dir.is_dir())
        with self.assertRaises(WorkspaceNotFound):
            self.service.get_workspace(first.workspace_id)

    def test_delete_with_directory_checkbox_removes_files(self) -> None:
        work_dir = self.tmp_path / "remove-me"
        nested = work_dir / "sub"
        nested.mkdir(parents=True)
        (nested / "file.txt").write_text("data", encoding="utf-8")
        workspace = self.service.create_workspace("Removable", str(work_dir))
        window = self._make_window()
        page = window.workspace_list_page
        self.assertTrue(_wait(lambda: page.state == "ready"))

        self._row_for(page, workspace.workspace_id).delete_button.click()
        dialog = page._delete_dialog
        self.assertFalse(dialog.checkbox.isChecked())
        dialog.checkbox.setChecked(True)
        dialog.confirm_button.click()
        self.assertTrue(_wait(lambda: page.state == "empty"))
        self.assertIsNone(page._delete_dialog)
        self.assertFalse(work_dir.exists())
        self.assertEqual(self.service.list_workspaces(), [])

    def test_delete_directory_refuses_protected_location(self) -> None:
        from hek_desktop.services.workspace_service import WorkspaceValidationError

        # The store lives inside tmp_path, so deleting tmp_path itself is refused.
        workspace = self.service.create_workspace("Protected", str(self.tmp_path))
        with self.assertRaises(WorkspaceValidationError):
            self.service.delete_workspace(workspace.workspace_id, delete_directory=True)
        self.assertTrue(self.tmp_path.is_dir())
        self.assertEqual(len(self.service.list_workspaces()), 1)

    def test_delete_failure_keeps_dialog_open_with_error(self) -> None:
        service = FailingDeleteService(self.store_path)
        workspace = service.create_workspace("Keep", str(self.tmp_path))
        window = self._make_window(service=service)
        page = window.workspace_list_page
        self.assertTrue(_wait(lambda: page.state == "ready"))

        self._row_for(page, workspace.workspace_id).delete_button.click()
        dialog = page._delete_dialog
        self.assertIsNotNone(dialog)
        dialog.confirm_button.click()
        self.assertTrue(_wait(lambda: "disk locked" in dialog.helper_label.text()))
        self.assertIs(page._delete_dialog, dialog)
        self.assertIn("Failed to delete workspace", dialog.helper_label.text())
        self.assertTrue(dialog.confirm_button.isEnabled())
        self.assertEqual(len(service.list_workspaces()), 1)

        service.fail = False
        dialog.confirm_button.click()
        self.assertTrue(_wait(lambda: page.state == "empty"))
        self.assertIsNone(page._delete_dialog)

    def test_create_workspace_stores_explicit_id_and_owner(self) -> None:
        from hek_desktop.services.workspace_service import (
            WorkspaceExistsError,
            WorkspaceService,
            WorkspaceValidationError,
            default_owner,
        )

        workspace = self.service.create_workspace(
            "Team", str(self.tmp_path), workspace_id="team-alpha", owner="alice"
        )
        self.assertEqual(workspace.workspace_id, "team-alpha")
        self.assertEqual(workspace.owner, "alice")
        reloaded = WorkspaceService(self.store_path).get_workspace("team-alpha")
        self.assertEqual(reloaded.owner, "alice")

        auto = self.service.create_workspace("Auto", str(self.tmp_path))
        self.assertRegex(auto.workspace_id, r"^ws-[0-9a-f]{10}$")
        self.assertEqual(auto.owner, default_owner())

        with self.assertRaises(WorkspaceValidationError):
            self.service.create_workspace("Bad", str(self.tmp_path), workspace_id="Bad ID")
        with self.assertRaises(WorkspaceExistsError):
            self.service.create_workspace("Dup", str(self.tmp_path), workspace_id="team-alpha")

    def test_create_dialog_workspace_id_owner_and_clear_actions(self) -> None:
        from hek_desktop.navigation import PageKey
        from hek_desktop.services.workspace_service import (
            WORKSPACE_ID_PATTERN,
            default_owner,
        )

        existing = self.service.create_workspace(
            "Existing", str(self.tmp_path), workspace_id="existing-id", owner="bob"
        )
        window = self._make_window()
        page = window.workspace_list_page
        self.assertTrue(
            _wait(lambda: page.state == "ready" and page.runtime_tags.runtime_ready)
        )
        page.new_button.click()
        dialog = page._create_dialog
        self.assertIsNotNone(dialog)

        # Workspace ID is auto-generated and valid; owner defaults to OS user.
        generated_id = dialog.workspace_id_field.text()
        self.assertTrue(WORKSPACE_ID_PATTERN.fullmatch(generated_id))
        self.assertNotEqual(generated_id, existing.workspace_id)
        self.assertEqual(dialog.owner_field.text(), default_owner())

        # Clear actions exist and follow field content.
        self.assertEqual(dialog.name_clear_action.toolTip(), "Clear")
        self.assertFalse(dialog.name_clear_action.isVisible())
        dialog.name_field.setText("New Workspace")
        self.assertTrue(dialog.name_clear_action.isVisible())
        dialog.path_field.setText(str(self.tmp_path))
        self.assertTrue(dialog.path_clear_action.isVisible())

        # Clearing the owner blocks creation.
        dialog.owner_clear_action.trigger()
        self.assertEqual(dialog.owner_field.text(), "")
        self.assertFalse(dialog.owner_clear_action.isVisible())
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.assertIn("Owner cannot be empty", dialog.helper_label.text())
        dialog.owner_field.setText("alice")
        self.assertTrue(dialog.confirm_button.isEnabled())

        # Workspace ID validation: duplicate, invalid format, empty.
        dialog.workspace_id_field.setText("existing-id")
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.assertIn("already in use", dialog.helper_label.text())
        dialog.workspace_id_field.setText("Bad ID!")
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.assertIn("lowercase", dialog.helper_label.text())
        dialog.workspace_id_clear_action.trigger()
        self.assertEqual(dialog.workspace_id_field.text(), "")
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.assertIn("cannot be empty", dialog.helper_label.text())
        dialog.workspace_id_field.setText("team-alpha")
        self.assertTrue(dialog.confirm_button.isEnabled())

        dialog.confirm_button.click()
        self.assertTrue(_wait(lambda: window.navigator.current == PageKey.WORKSPACE_OVERVIEW))
        detail = window.workspace_overview_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        saved = [item for item in self.service.list_workspaces() if item.name == "New Workspace"]
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0].workspace_id, "team-alpha")
        self.assertEqual(saved[0].owner, "alice")
        detail.info_button.click()
        details = detail._details_dialog
        self.assertIsNotNone(details)
        self.assertEqual(details.value_text("detail.field_owner"), "alice")
        details.close_button.click()
        self.assertTrue(_wait(lambda: detail._details_dialog is None))

    # ── detail ────────────────────────────────────────────────────────────
    def test_detail_discards_stale_responses(self) -> None:
        from hek_desktop.navigation import PageKey

        service = ControlledDetailService(self.store_path)
        ws_a = service.create_workspace("Alpha", str(self.tmp_path))
        ws_b = service.create_workspace("Beta", str(self.tmp_path))
        gate = service.block(ws_a.workspace_id)

        window = self._make_window(service=service)
        page = window.workspace_list_page
        self.assertTrue(_wait(lambda: page.state == "ready"))

        self._row_for(page, ws_a.workspace_id).enter_button.click()
        self.assertTrue(service.started[ws_a.workspace_id].wait(2.0))
        detail = window.workspace_overview_page
        self.assertEqual(window.navigator.current, PageKey.WORKSPACE_OVERVIEW)
        self.assertEqual(detail.state, "loading")

        # Leave the detail page while A is still in flight; request_seq is bumped.
        detail.switch_button.click()
        self.assertEqual(window.navigator.current, PageKey.WORKSPACE_LIST)
        self.assertTrue(_wait(lambda: page.state == "ready"))

        self._row_for(page, ws_b.workspace_id).enter_button.click()
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        self.assertEqual(detail.title_label.text(), "Beta")

        # Late response for A must be discarded.
        gate.set()
        _wait(lambda: False, timeout=0.25)
        self.assertEqual(detail.title_label.text(), "Beta")
        self.assertEqual(detail.workspace.workspace_id, ws_b.workspace_id)
        self.assertEqual(window.navigator.current, PageKey.WORKSPACE_OVERVIEW)

    def test_detail_missing_workspace_redirects_to_list_with_status(self) -> None:
        from hek_desktop.navigation import PageKey

        window = self._make_window()
        window.navigator.go(PageKey.WORKSPACE_OVERVIEW, workspace_id="ws-missing")
        page = window.workspace_overview_page
        self.assertEqual(page.state, "loading")
        self.assertTrue(_wait(lambda: window.navigator.current == PageKey.WORKSPACE_LIST))
        self.assertIn("does not exist", window.statusBar().currentMessage())
        self.assertTrue(_wait(lambda: window.workspace_list_page.state == "empty"))

    def test_detail_unexpected_error_stays_with_retry(self) -> None:
        from hek_desktop.navigation import PageKey

        class BrokenDetailService(WorkspaceService):
            def __init__(self, path: Path) -> None:
                super().__init__(path)
                self.fail = True

            def get_workspace(self, workspace_id: str):
                if self.fail:
                    raise WorkspaceError("读取失败")
                return super().get_workspace(workspace_id)

        service = BrokenDetailService(self.store_path)
        workspace = service.create_workspace("Gamma", str(self.tmp_path))
        window = self._make_window(service=service)
        window.navigator.go(PageKey.WORKSPACE_OVERVIEW, workspace_id=workspace.workspace_id)
        detail = window.workspace_overview_page
        self.assertTrue(_wait(lambda: detail.state == "error"))
        self.assertIn("读取失败", detail.error_label.text())
        service.fail = False
        detail.retry_button.click()
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        self.assertEqual(detail.title_label.text(), "Gamma")

    # ── projects under workspace ──────────────────────────────────────────
    def test_scan_projects_detects_direct_git_repos_and_version(self) -> None:
        from hek_desktop.services.project_service import scan_projects

        root = self.tmp_path / "ws"
        root.mkdir()
        alpha = root / "alpha"
        (alpha / ".git").mkdir(parents=True)
        (alpha / ".hek").mkdir()
        (alpha / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        (root / "beta" / ".git").mkdir(parents=True)
        (root / "plain").mkdir()
        # Nested repositories are not listed separately (federation invariant I4).
        (alpha / "nested" / ".git").mkdir(parents=True)

        projects = scan_projects(str(root))
        self.assertEqual([p.name for p in projects], ["alpha", "beta"])
        self.assertEqual(projects[0].relative_path, "alpha")
        self.assertEqual(projects[0].hek_version, "2.0.0")
        self.assertIsNone(projects[1].hek_version)
        self.assertEqual(Path(projects[0].path).name, "alpha")
        self.assertEqual(scan_projects(str(self.tmp_path / "missing")), [])

    def test_scan_projects_supports_single_repo_workspace_root(self) -> None:
        from hek_desktop.services.project_service import scan_projects

        root = self.tmp_path / "single"
        (root / ".git").mkdir(parents=True)
        projects = scan_projects(str(root))
        self.assertEqual(len(projects), 1)
        self.assertEqual(projects[0].name, "single")
        self.assertEqual(projects[0].relative_path, ".")
        self.assertEqual(projects[0].display_path, projects[0].path)

    def test_stale_version_marker_after_uninstall_is_not_installed(self) -> None:
        import json
        import os

        from hek_desktop.services.project_service import scan_projects

        root = self.tmp_path / "stale-uninstall"
        (root / ".git").mkdir(parents=True)
        state = root / ".hek" / "state"
        state.mkdir(parents=True)
        version_file = root / ".hek" / "VERSION"
        version_file.write_text("2.0.0\n", encoding="utf-8")
        record = state / "uninstall.json"
        record.write_text(json.dumps({"status": "uninstalled"}), encoding="utf-8")
        base = time.time()
        os.utime(version_file, (base - 10, base - 10))
        os.utime(record, (base, base))
        self.assertIsNone(scan_projects(str(root))[0].hek_version)

        # Re-onboarding writes a fresh version marker newer than the record.
        os.utime(version_file, (base + 10, base + 10))
        self.assertEqual(scan_projects(str(root))[0].hek_version, "2.0.0")

        # A non-uninstalled record does not hide the marker.
        record.write_text(json.dumps({"status": "installed"}), encoding="utf-8")
        os.utime(version_file, (base - 10, base - 10))
        os.utime(record, (base, base))
        self.assertEqual(scan_projects(str(root))[0].hek_version, "2.0.0")

    def test_project_with_stale_version_after_uninstall_shows_uninitialized(self) -> None:
        import json
        import os

        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "stale-ui"
        (root / ".git").mkdir(parents=True)
        state = root / ".hek" / "state"
        state.mkdir(parents=True)
        version_file = root / ".hek" / "VERSION"
        version_file.write_text("2.0.0\n", encoding="utf-8")
        record = state / "uninstall.json"
        record.write_text(json.dumps({"status": "uninstalled"}), encoding="utf-8")
        base = time.time()
        os.utime(version_file, (base - 10, base - 10))
        os.utime(record, (base, base))
        workspace = self.service.create_workspace("StaleUI", str(root))

        window = self._make_window()
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        self.assertEqual(detail.hek_value.text(), "Not initialized")
        self.assertTrue(detail.action_bar.onboarding_button.isVisible())
        self.assertFalse(detail.action_bar.uninstall_action.isVisible())

    def test_detail_displays_projects_and_refreshes(self) -> None:
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "ws"
        root.mkdir()
        backend = root / "backend"
        (backend / ".git").mkdir(parents=True)
        (backend / ".hek").mkdir()
        (backend / ".hek" / "VERSION").write_text("2.0.0", encoding="utf-8")
        frontend = root / "frontend"
        frontend.mkdir()
        # Worktrees/submodules use a .git file instead of a directory.
        (frontend / ".git").write_text("gitdir: ../.git/modules/frontend", encoding="utf-8")
        workspace = self.service.create_workspace("Multi", str(root))

        window = self._make_window()
        window.navigator.go(PageKey.WORKSPACE_OVERVIEW, workspace_id=workspace.workspace_id)
        detail = window.workspace_overview_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))

        self.assertEqual(detail.projects_title.text(), "Project overview (2)")
        self.assertEqual(detail.projects_stack.currentIndex(), 1)
        self.assertEqual(detail.project_list.count(), 2)
        self.assertEqual([p.name for p in detail.projects], ["backend", "frontend"])
        rows = detail.project_rows
        for row in rows:
            self.assertFalse(hasattr(row, "status_label"))
        self.assertEqual(detail.projects_summary_label.text(), "1 of 2 projects connected")
        # With an uninitialized project present, only one-click onboard is offered.
        onboard = detail.projects_section.onboard_all_button
        hint = detail.projects_section.upgrade_hint_button
        self.assertTrue(onboard.isVisible())
        self.assertFalse(hint.isVisible())

        # Refresh picks up a repository added afterwards.
        (root / "tools" / ".git").mkdir(parents=True)
        detail.refresh_projects_button.click()
        self.assertTrue(
            _wait(lambda: detail.state == "ready" and detail.project_list.count() == 3)
        )
        self.assertEqual(
            [p.name for p in detail.projects], ["backend", "frontend", "tools"]
        )

    def test_detail_empty_projects_state_and_i18n(self) -> None:
        from hek_desktop.i18n import set_language
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "empty_ws"
        root.mkdir()
        workspace = self.service.create_workspace("Empty", str(root))
        window = self._make_window()
        window.navigator.go(PageKey.WORKSPACE_OVERVIEW, workspace_id=workspace.workspace_id)
        detail = window.workspace_overview_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))

        self.assertEqual(detail.projects_title.text(), "Project overview (0)")
        self.assertEqual(detail.projects_stack.currentIndex(), 0)
        self.assertEqual(detail.projects_empty_title.text(), "No projects found")
        self.assertEqual(detail.refresh_projects_button.toolTip(), "Refresh Projects")

        set_language("zh-CN")
        self.assertEqual(detail.projects_title.text(), "项目概况（0）")
        self.assertEqual(detail.projects_empty_title.text(), "未找到工程")
        self.assertEqual(detail.refresh_projects_button.toolTip(), "刷新工程")

    # ── environment / tool versions ───────────────────────────────────────
    def test_environment_service_parses_and_probes_versions(self) -> None:
        from hek_desktop.services import environment_service as env

        self.assertEqual(env.parse_version_output("v22.11.0\n"), "22.11.0")
        self.assertEqual(env.parse_version_output("claude 2.0.14 (Claude Code)"), "2.0.14")
        self.assertEqual(env.parse_version_output("OpenSpec 1.12.0"), "1.12.0")
        self.assertIsNone(env.parse_version_output("no version here"))

        versions = {
            "node": "v22.11.0",
            "openspec": "1.12.0",
            "claude": "2.0.14",
            "codex": None,
        }

        def fake_which(command):
            return f"/usr/bin/{command}" if command in versions else None

        def fake_run(_command, _path):
            value = versions.get(_command)
            return env.parse_version_output(value) if value else None

        with (
            patch.object(env.shutil, "which", side_effect=fake_which),
            patch.object(env, "_run_version", side_effect=fake_run),
            patch.object(env, "probe_core_version", return_value="2.0.0"),
        ):
            tools = env.probe_tools()
        self.assertEqual(
            [tool.name for tool in tools],
            ["Python", "Node.js", "OpenSpec", "HEK Core", "Claude Code"],
        )
        by_key = {tool.key: tool for tool in tools}
        self.assertEqual(by_key["python"].version, platform.python_version())
        self.assertEqual(by_key["node"].version, "22.11.0")
        self.assertEqual(by_key["openspec"].version, "1.12.0")
        self.assertEqual(by_key["core"].version, "2.0.0")
        self.assertEqual(by_key["claude"].version, "2.0.14")
        self.assertNotIn("codex", by_key)

        with (
            patch.object(env.shutil, "which", return_value=None),
            patch.object(env, "probe_core_version", return_value="2.0.0"),
        ):
            bare = env.probe_tools()
        self.assertEqual(
            [tool.key for tool in bare], ["python", "node", "openspec", "core"]
        )
        self.assertIsNone(bare[1].version)
        self.assertIsNone(bare[2].version)
        self.assertEqual(bare[3].version, "2.0.0")

    def test_ring_spinner_starts_and_stops(self) -> None:
        from hek_desktop.ui.spinner import RingSpinner

        spinner = RingSpinner(18, 2.5)
        self.addCleanup(spinner.close)
        self.assertFalse(spinner.spinning)
        self.assertTrue(spinner.isHidden())
        spinner.start()
        self.assertTrue(spinner.spinning)
        self.assertFalse(spinner.isHidden())
        spinner.stop()
        self.assertFalse(spinner.spinning)
        self.assertTrue(spinner.isHidden())

    def test_runtime_detection_on_home_shows_ring_spinner_while_loading(self) -> None:
        gate = threading.Event()
        started = threading.Event()

        def gated_probe():
            started.set()
            gate.wait(3.0)
            return list(self.fake_tools)

        with patch(
            "hek_desktop.components.runtime_environment_tags.probe_tools", side_effect=gated_probe
        ):
            window = self._make_window()
            page = window.workspace_list_page
            panel = page.runtime_tags
            self.assertTrue(started.wait(2.0))
            self.assertTrue(panel.detecting)
            # While loading, env names stay visible with an inline spinner each.
            self.assertEqual(panel.tags, ["Python", "Node.js", "OpenSpec", "HEK Core"])
            self.assertTrue(panel._tags_host.isVisible())
            loading_widgets = panel.tag_widgets
            self.assertEqual(len(loading_widgets), 4)
            for widget in loading_widgets:
                self.assertTrue(widget.spinner.spinning)
                self.assertFalse(widget.spinner.isHidden())
                self.assertFalse(widget.icon_label.pixmap().isNull())
                self.assertEqual(widget.toolTip(), widget.text())
            self.assertFalse(page.empty_create_button.isEnabled())

            gate.set()
            self.assertTrue(_wait(lambda: page.state == "empty" and panel.runtime_ready))
            self.assertEqual(
                panel.tags,
                ["Python 3.11.8", "Node.js 22.11.0", "OpenSpec 1.12.0", "HEK Core 2.0.0"],
            )
            for widget in panel.tag_widgets:
                self.assertFalse(hasattr(widget, "spinner"))
            self.assertTrue(page.empty_create_button.isEnabled())

    def test_agent_tags_show_names_with_spinners_while_loading(self) -> None:
        gate = threading.Event()
        started = threading.Event()

        def gated_probe():
            started.set()
            gate.wait(3.0)
            return [tool for tool in self.fake_tools if tool.key in ("claude", "codex")]

        with patch(
            "hek_desktop.components.agent_environment_tags.probe_agents",
            side_effect=gated_probe,
        ):
            window = self._make_window()
            page = window.workspace_list_page
            tags = page.agent_tags
            self.assertTrue(started.wait(2.0))
            self.assertTrue(tags.detecting)
            self.assertEqual(
                tags.tags,
                ["Claude Code", "Codex", "OpenCode", "Cursor", "Gemini CLI"],
            )
            self.assertTrue(tags._tags_host.isVisible())
            loading_widgets = tags.tag_widgets
            self.assertEqual(len(loading_widgets), 5)
            for widget in loading_widgets:
                self.assertTrue(widget.spinner.spinning)
                self.assertFalse(widget.spinner.isHidden())

            gate.set()
            self.assertTrue(_wait(lambda: not tags.detecting))
            self.assertEqual(tags.tags, ["Claude Code 2.0.14", "Codex 0.42.0"])
            for widget, expected_name, expected_version in zip(
                tags.tag_widgets, ("Claude Code", "Codex"), ("2.0.14", "0.42.0")
            ):
                self.assertFalse(hasattr(widget, "spinner"))
                self.assertEqual(widget.text_label.text(), expected_version)
                self.assertIn(expected_name, widget.toolTip())
                self.assertFalse(widget.icon_label.pixmap().isNull())

    def test_install_tool_builds_package_manager_commands(self) -> None:
        from hek_desktop.services import environment_service as env

        fake_completed = type(
            "Completed", (), {"returncode": 0, "stdout": "", "stderr": ""}
        )()
        with (
            patch.object(
                env.shutil,
                "which",
                side_effect=lambda command: "/usr/bin/npm" if command == "npm" else None,
            ),
            patch.object(env.subprocess, "run", return_value=fake_completed) as run_mock,
            patch.object(env, "_refresh_windows_path"),
        ):
            result = env.install_tool("openspec")
        self.assertTrue(result.ok)
        args = run_mock.call_args[0][0]
        self.assertIn("install", args)
        self.assertIn("-g", args)
        self.assertIn(env.OPENSPEC_PACKAGE, args)

        with patch.object(env.shutil, "which", return_value=None):
            missing = env.install_tool("node")
        self.assertFalse(missing.ok)
        self.assertTrue(missing.message)

    def test_home_runtime_forced_install_gates_creation_and_dialog_has_agents(self) -> None:
        from hek_desktop.i18n import set_language
        from hek_desktop.services.environment_service import InstallResult

        self.fake_tools = [
            ToolInfo("python", "Python", "3.11.8"),
            ToolInfo("node", "Node.js", "22.11.0"),
            ToolInfo("openspec", "OpenSpec", None),
            ToolInfo("core", "HEK Core", "2.0.0"),
            ToolInfo("claude", "Claude Code", "2.0.14"),
            ToolInfo("codex", "Codex", "0.42.0"),
        ]
        install_calls: list[str] = []

        def fake_install(key: str) -> InstallResult:
            install_calls.append(key)
            if len(install_calls) == 1:
                return InstallResult(False, "network down")
            self.fake_tools = [
                ToolInfo("python", "Python", "3.11.8"),
                ToolInfo("node", "Node.js", "22.11.0"),
                ToolInfo("openspec", "OpenSpec", "1.12.0"),
                ToolInfo("core", "HEK Core", "2.0.0"),
                ToolInfo("claude", "Claude Code", "2.0.14"),
                ToolInfo("codex", "Codex", "0.42.0"),
            ]
            return InstallResult(True)

        with patch(
            "hek_desktop.components.runtime_environment_tags.install_tool", side_effect=fake_install
        ):
            window = self._make_window()
            page = window.workspace_list_page
            panel = page.runtime_tags
            self.assertTrue(_wait(lambda: page.state == "empty" and not panel.detecting))
            self.assertEqual(panel.refresh_button.toolTip(), "Refresh Environment")
            self.assertEqual(
                panel.tags,
                ["Python 3.11.8", "Node.js 22.11.0", "OpenSpec Not installed", "HEK Core 2.0.0"],
            )
            self.assertNotIn("python", panel.install_buttons)
            self.assertNotIn("node", panel.install_buttons)
            install_button = panel.install_buttons["openspec"]
            self.assertEqual(install_button.toolTip(), "Install OpenSpec")

            # Missing runtime is mandatory: workspace creation is blocked.
            self.assertFalse(panel.runtime_ready)
            self.assertFalse(page.empty_create_button.isEnabled())
            page._open_create_dialog()
            self.assertIsNone(page._create_dialog)
            self.assertIn("OpenSpec", window.statusBar().currentMessage())

            # First install attempt fails -> error shown, still blocked.
            install_button.click()
            self.assertTrue(
                _wait(lambda: not panel.installing and panel.error_label.isVisible())
            )
            self.assertIn("network down", panel.error_label.text())
            self.assertFalse(page.empty_create_button.isEnabled())
            self.assertEqual(install_calls, ["openspec"])

            # Second attempt succeeds -> auto re-detect -> creation unblocked.
            panel.install_buttons["openspec"].click()
            self.assertTrue(_wait(lambda: not panel.detecting and panel.runtime_ready))
            self.assertEqual(install_calls, ["openspec", "openspec"])
            self.assertEqual(
                panel.tags,
                ["Python 3.11.8", "Node.js 22.11.0", "OpenSpec 1.12.0", "HEK Core 2.0.0"],
            )
            self.assertNotIn("openspec", panel.install_buttons)
            self.assertTrue(page.empty_create_button.isEnabled())

            # AGENT environment lives on the home page as compact tags (no label).
            agent_tags = page.agent_tags
            self.assertTrue(_wait(lambda: not agent_tags.detecting))
            self.assertEqual(agent_tags.tags, ["Claude Code 2.0.14", "Codex 0.42.0"])
            self.assertTrue(agent_tags._tags_host.isVisible())

            # New Workspace dialog no longer shows any environment section.
            page.empty_create_button.click()
            dialog = page._create_dialog
            self.assertIsNotNone(dialog)
            self.assertFalse(hasattr(dialog, "agent_panel"))
            self.assertFalse(hasattr(dialog, "environment_panel"))
            self.assertFalse(hasattr(dialog, "runtime_panel"))

            dialog.name_field.setText("My Workspace")
            dialog.path_field.setText(str(self.tmp_path))
            self.assertTrue(dialog.confirm_button.isEnabled())

            set_language("zh-CN")
            self.assertEqual(panel.refresh_button.toolTip(), "刷新环境")
            dialog.reject()

    def test_home_status_bar_icons_are_compact_consistent_material_glyphs(self) -> None:
        from PySide6.QtCore import QSize
        from hek_desktop.components.tag import TAG_ICON_SIZE, LoadingTag, ToolTag
        from hek_desktop.components.tool_icons import tool_icon, tool_icon_path
        from hek_desktop.services.environment_service import CORE_TOOLS, OPTIONAL_AGENT_TOOLS

        for key, _name, _command in (*CORE_TOOLS, *OPTIONAL_AGENT_TOOLS):
            self.assertIsNotNone(tool_icon_path(key), key)
            self.assertFalse(tool_icon(key).isNull(), key)

        self.fake_tools = [
            ToolInfo("python", "Python", "3.11.8"),
            ToolInfo("node", "Node.js", "22.11.0"),
            ToolInfo("openspec", "OpenSpec", None),
            ToolInfo("core", "HEK Core", "2.0.0"),
        ]
        window = self._make_window()
        page = window.workspace_list_page
        panel = page.runtime_tags
        self.assertTrue(_wait(lambda: page.state == "empty" and not panel.detecting))

        # Refresh glyph: Material Icons family like the title-bar actions, one size smaller.
        refresh = panel.refresh_button
        self.assertEqual(refresh.text(), "refresh")
        self.assertEqual(refresh.font().family(), "Material Icons")
        self.assertEqual(refresh.font().pixelSize(), 18)
        self.assertEqual(refresh.size(), QSize(28, 28))

        # Detected tools show brand icons plus version only; the name lives in tooltip/accessibility.
        tool_tags = [widget for widget in panel.tag_widgets if isinstance(widget, ToolTag)]
        self.assertEqual(len(tool_tags), 3)
        for tag, expected_name, expected_version in zip(
            tool_tags,
            ("Python", "Node.js", "HEK Core"),
            ("3.11.8", "22.11.0", "2.0.0"),
        ):
            self.assertEqual(tag.text_label.text(), expected_version)
            self.assertNotIn(expected_name, tag.text_label.text())
            self.assertIn(expected_name, tag.toolTip())
            self.assertEqual(tag.accessibleName(), f"{expected_name} {expected_version}")
            self.assertFalse(tag.icon_label.pixmap().isNull())
            self.assertEqual(tag.icon_label.size(), QSize(TAG_ICON_SIZE, TAG_ICON_SIZE))
            self.assertIsNotNone(tool_icon_path(tag.tool_key))

        # Missing installable tool: brand icon + status text, name only in tooltip.
        button = panel.install_buttons["openspec"]
        self.assertEqual(button.text(), "Not installed")
        self.assertEqual(button.iconSize(), QSize(TAG_ICON_SIZE, TAG_ICON_SIZE))
        self.assertFalse(button.icon().isNull())
        self.assertIsNotNone(tool_icon_path("openspec"))

        # Agent tags and loading tags use brand icons too.
        agent_tags = page.agent_tags
        self.assertTrue(_wait(lambda: not agent_tags.detecting))
        loading = LoadingTag("gemini", "Gemini CLI")
        self.addCleanup(loading.deleteLater)
        self.addCleanup(loading.stop)
        self.assertFalse(loading.icon_label.pixmap().isNull())
        self.assertEqual(loading.text(), "Gemini CLI")
        self.assertIsNotNone(tool_icon_path("gemini"))

    def test_new_workspace_blocked_while_runtime_missing_with_existing_workspaces(self) -> None:
        self.service.create_workspace("Existing", str(self.tmp_path))
        self.fake_tools = [
            ToolInfo("python", "Python", "3.11.8"),
            ToolInfo("node", "Node.js", "22.11.0"),
            ToolInfo("openspec", "OpenSpec", None),
            ToolInfo("core", "HEK Core", "2.0.0"),
        ]
        window = self._make_window()
        page = window.workspace_list_page
        self.assertTrue(
            _wait(lambda: page.state == "ready" and not page.runtime_tags.detecting)
        )
        self.assertTrue(_wait(lambda: not page.agent_tags.detecting))
        self.assertEqual(page.agent_tags.tags, [])
        self.assertFalse(page.agent_tags._tags_host.isVisible())
        self.assertTrue(page.new_button.isVisible())
        self.assertFalse(page.new_button.isEnabled())
        page._open_create_dialog()
        self.assertIsNone(page._create_dialog)

    def test_create_dialog_blocks_when_runtime_not_ready(self) -> None:
        from hek_desktop.components.workspace_create_dialog import WorkspaceCreateDialog

        window = self._make_window()
        self.assertTrue(_wait(lambda: window.workspace_list_page.runtime_tags.runtime_ready))
        dialog = WorkspaceCreateDialog(
            window, runtime_ready=False, missing_runtime=["Node.js", "OpenSpec"]
        )
        self.addCleanup(dialog.deleteLater)
        dialog.name_field.setText("Blocked")
        dialog.path_field.setText(str(self.tmp_path))
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.assertIn("Required runtime missing", dialog.helper_label.text())
        self.assertIn("Node.js", dialog.helper_label.text())
        self.assertIn("OpenSpec", dialog.helper_label.text())
        dialog.reject()

    # ── project detail & single-project routing ───────────────────────────
    def test_single_project_workspace_opens_workspace_overview(self) -> None:
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "single_ws"
        root.mkdir()
        app_dir = root / "app"
        (app_dir / ".git").mkdir(parents=True)
        (app_dir / ".hek").mkdir()
        (app_dir / ".hek" / "VERSION").write_text("2.0.0", encoding="utf-8")
        workspace = self.service.create_workspace("Single", str(root))

        window = self._make_window()
        list_page = window.workspace_list_page
        self.assertTrue(_wait(lambda: list_page.state == "ready"))
        self._row_for(list_page, workspace.workspace_id).enter_button.click()

        overview = window.workspace_overview_page
        self.assertTrue(
            _wait(
                lambda: window.navigator.current == PageKey.WORKSPACE_OVERVIEW
                and overview.state == "ready"
            )
        )
        # A single-repo workspace uses the same overview page as a multi-repo
        # workspace: one project row, no auto-forwarding.
        self.assertEqual(overview.title_label.text(), "Single")
        self.assertEqual(overview.project_list.count(), 1)
        self.assertEqual([p.name for p in overview.projects], ["app"])
        self.assertTrue(overview.switch_button.isVisible())

        overview.project_rows[0].open_button.click()
        project_page = window.project_detail_page
        self.assertTrue(
            _wait(
                lambda: window.navigator.current == PageKey.PROJECT_DETAIL
                and project_page.state == "ready"
            )
        )
        self.assertEqual(project_page.title_label.text(), "app")
        self.assertEqual(project_page.subtitle_label.text(), "Single")
        self.assertEqual(project_page.hek_value.text(), "HEK 2.0.0")
        self.assertTrue(project_page.back_button.isVisible())
        self.assertTrue(project_page.info_button.isVisible())
        self.assertTrue(project_page.switch_button.isVisible())
        project_page.info_button.click()
        details = project_page._details_dialog
        self.assertIsNotNone(details)
        self.assertEqual(details.value_text("detail.field_path"), str(app_dir.resolve()))
        self.assertEqual(details.value_text("project.field_workspace"), "Single")
        self.assertEqual(details.value_text("project.field_hek"), "HEK 2.0.0")
        details.close_button.click()
        self.assertTrue(_wait(lambda: project_page._details_dialog is None))

        project_page.back_button.click()
        self.assertTrue(
            _wait(
                lambda: window.navigator.current == PageKey.WORKSPACE_OVERVIEW
                and overview.state == "ready"
            )
        )
        overview.switch_button.click()
        self.assertEqual(window.navigator.current, PageKey.WORKSPACE_LIST)

    def test_single_repo_root_workspace_opens_workspace_overview(self) -> None:
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "root_repo"
        (root / ".git").mkdir(parents=True)
        workspace = self.service.create_workspace("RootRepo", str(root))

        window = self._make_window()
        list_page = window.workspace_list_page
        self.assertTrue(_wait(lambda: list_page.state == "ready"))
        self._row_for(list_page, workspace.workspace_id).enter_button.click()

        overview = window.workspace_overview_page
        self.assertTrue(
            _wait(
                lambda: window.navigator.current == PageKey.WORKSPACE_OVERVIEW
                and overview.state == "ready"
            )
        )
        self.assertEqual(overview.title_label.text(), "RootRepo")
        self.assertEqual(overview.project_list.count(), 1)
        self.assertEqual([p.name for p in overview.projects], ["root_repo"])

        overview.project_rows[0].open_button.click()
        project_page = window.project_detail_page
        self.assertTrue(
            _wait(
                lambda: window.navigator.current == PageKey.PROJECT_DETAIL
                and project_page.state == "ready"
            )
        )
        self.assertEqual(project_page.title_label.text(), "root_repo")
        self.assertEqual(project_page.hek_value.text(), "Not initialized")
        self.assertTrue(project_page.back_button.isVisible())
        project_page.info_button.click()
        details = project_page._details_dialog
        self.assertIsNotNone(details)
        self.assertEqual(details.value_text("detail.field_path"), str(root.resolve()))
        self.assertEqual(details.value_text("project.field_hek"), "Not initialized")
        details.close_button.click()
        self.assertTrue(_wait(lambda: project_page._details_dialog is None))

    def test_multi_project_row_opens_project_and_back_returns_to_list_view(self) -> None:
        from hek_desktop.i18n import set_language
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "multi_ws"
        root.mkdir()
        for name in ("alpha", "beta"):
            (root / name / ".git").mkdir(parents=True)
        workspace = self.service.create_workspace("Multi", str(root))

        window = self._make_window()
        list_page = window.workspace_list_page
        self.assertTrue(_wait(lambda: list_page.state == "ready"))
        self._row_for(list_page, workspace.workspace_id).enter_button.click()
        detail = window.workspace_overview_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        self.assertEqual(window.navigator.current, PageKey.WORKSPACE_OVERVIEW)

        row = detail.project_rows[0]
        self.assertEqual(row.open_button.text(), "chevron_right")
        self.assertEqual(row.open_button.toolTip(), "Open Project")
        row.open_button.click()

        project_page = window.project_detail_page
        self.assertTrue(
            _wait(
                lambda: window.navigator.current == PageKey.PROJECT_DETAIL
                and project_page.state == "ready"
            )
        )
        self.assertEqual(project_page.title_label.text(), "alpha")
        self.assertTrue(project_page.back_button.isVisible())
        self.assertEqual(project_page.back_button.toolTip(), "Back to Workspace")

        set_language("zh-CN")
        self.assertEqual(project_page.back_button.toolTip(), "返回工作区")
        self.assertEqual(detail.project_rows[0].open_button.toolTip(), "打开工程")

        project_page.back_button.click()
        self.assertTrue(
            _wait(
                lambda: window.navigator.current == PageKey.WORKSPACE_OVERVIEW
                and detail.state == "ready"
            )
        )
        # Returning from a project shows the workspace list without auto-forwarding.
        self.assertEqual(detail.project_list.count(), 2)

    def test_missing_project_redirects_to_workspace_list_with_status(self) -> None:
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "stale_ws"
        root.mkdir()
        (root / "app" / ".git").mkdir(parents=True)
        workspace = self.service.create_workspace("Stale", str(root))

        window = self._make_window()
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root / "gone"),
        )
        self.assertTrue(_wait(lambda: window.navigator.current == PageKey.WORKSPACE_LIST))
        self.assertIn("no longer exists", window.statusBar().currentMessage())
        self.assertTrue(_wait(lambda: window.workspace_list_page.state == "ready"))

    def test_startup_does_not_auto_enter_single_project_workspace(self) -> None:
        from hek_desktop.navigation import PageKey
        from hek_desktop.windows.main_window import KEY_LAST_WORKSPACE

        root = self.tmp_path / "restored_single"
        root.mkdir()
        (root / "svc" / ".git").mkdir(parents=True)
        workspace = self.service.create_workspace("RestoredSingle", str(root))
        self.settings.setValue(KEY_LAST_WORKSPACE, workspace.workspace_id)
        self.settings.sync()

        window = self._make_window()
        list_page = window.workspace_list_page
        self.assertEqual(window.navigator.current, PageKey.WORKSPACE_LIST)
        self.assertTrue(_wait(lambda: list_page.state == "ready"))
        self.assertEqual(list_page.list_widget.count(), 1)

    # ── HEK onboarding guide (single-repo workspace project) ──────────────
    def test_onboarding_entry_only_for_uninitialized_single_repo_project(self) -> None:
        from hek_desktop.navigation import PageKey

        single_root = self.tmp_path / "single_repo"
        (single_root / ".git").mkdir(parents=True)
        ws_single = self.service.create_workspace(
            "Single", str(single_root), workspace_id="ws-single", owner="alice"
        )
        multi_root = self.tmp_path / "multi_repo"
        for name in ("alpha", "beta"):
            (multi_root / name / ".git").mkdir(parents=True)
        ws_multi = self.service.create_workspace("Multi", str(multi_root))
        init_root = self.tmp_path / "init_repo"
        (init_root / ".git").mkdir(parents=True)
        (init_root / ".hek").mkdir()
        (init_root / ".hek" / "VERSION").write_text("2.0.0", encoding="utf-8")
        ws_init = self.service.create_workspace("Initialized", str(init_root))

        window = self._make_window(onboarding_service=FakeOnboardingService())
        detail = window.project_detail_page

        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=ws_single.workspace_id,
            project_path=str(single_root),
        )
        self.assertTrue(_wait(lambda: detail.state == "ready" and detail.project is not None))
        self.assertTrue(detail.action_bar.onboarding_button.isVisible())
        self.assertFalse(detail.action_bar.uninstall_action.isVisible())
        self.assertEqual(detail.action_bar.onboarding_button.text(), "Connect")

        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=ws_multi.workspace_id,
            project_path=str(multi_root / "alpha"),
        )
        self.assertTrue(
            _wait(
                lambda: detail.state == "ready"
                and detail.project is not None
                and detail.project.name == "alpha"
            )
        )
        # Multi-repo uninitialized projects also expose the single workspace
        # onboarding entry (one wizard applies all repositories).
        self.assertTrue(detail.action_bar.onboarding_button.isVisible())

        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=ws_init.workspace_id,
            project_path=str(init_root),
        )
        self.assertTrue(
            _wait(
                lambda: detail.state == "ready"
                and detail.project is not None
                and detail.project.name == "init_repo"
            )
        )
        self.assertFalse(detail.action_bar.onboarding_button.isVisible())
        self.assertTrue(detail.action_bar.uninstall_action.isVisible())
        self.assertEqual(detail.action_bar.uninstall_action.text(), "Uninstall")
        self.assertEqual(detail.hek_value.text(), "HEK 2.0.0")

    def test_onboarding_wizard_flow_applies_and_refreshes_project(self) -> None:
        from hek_desktop.i18n import set_language
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "guide-repo"
        (root / ".git").mkdir(parents=True)
        workspace = self.service.create_workspace(
            "Guide", str(root), workspace_id="ws-guide", owner="alice"
        )
        fake = FakeOnboardingService()
        factory = FakeSessionFactory(initial=b"agent ready\r\n")
        window = self._make_window(
            onboarding_service=fake, terminal_session_factory=factory
        )
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        self.assertTrue(detail.action_bar.onboarding_button.isVisible())

        detail.action_bar.onboarding_button.click()
        wizard = detail._wizard
        self.assertIsNotNone(wizard)
        # Step 1: detection
        self.assertTrue(_wait(lambda: wizard.current_step == 0 and wizard.next_button.isEnabled()))
        inspect = wizard.inspect_step
        self.assertEqual(inspect.target_label.text(), str(root.resolve()))
        self.assertEqual(inspect.state_label.text(), "Fresh (not connected)")
        self.assertIn("backend · python", inspect.stacks_label.text())
        self.assertIn("node 24.0.0: available", inspect.prereq_label.text())
        self.assertEqual(inspect.recommended_label.text(), "initialize")
        self.assertFalse(inspect.blocked_label.isVisible())

        # Configure fields are on the first step alongside detection.
        configure = wizard.configure_step
        self.assertEqual(configure.agent_combo.currentData(), "claude")
        self.assertEqual(configure.tier_combo.currentData(), 2)
        self.assertEqual(configure.unit_field.text(), "guide-repo")
        self.assertEqual(configure.workspace_field.text(), "ws-guide")
        self.assertTrue(configure.workspace_field.isReadOnly())
        configure.agent_combo.setCurrentIndex(configure.agent_combo.findData("codex"))
        configure.tier_combo.setCurrentIndex(configure.tier_combo.findData(1))
        configure.unit_field.setText("guide-app")

        # Step 2: plan review
        wizard.next_button.click()
        self.assertTrue(
            _wait(
                lambda: wizard.current_step == 1
                and wizard.review_step._plan_result is not None
                and wizard.apply_button.isEnabled()
            )
        )
        self.assertEqual(
            fake.params,
            {
                "tier": 1,
                "agent": "codex",
                "unit_id": "guide-app",
                "workspace_id": "ws-guide",
                "primary": True,
            },
        )
        review = wizard.review_step
        self.assertEqual(review.actions_title.text(), "Planned actions (2)")
        self.assertEqual(review.actions_list.count(), 2)
        self.assertIn("CREATE", review.actions_list.item(0).text())
        self.assertIn(".hek/project/identity.yaml", review.actions_list.item(0).text())
        self.assertIn("project facts preserved", review.warnings_label.text())
        self.assertFalse(review.errors_label.isVisible())

        # Apply -> step 3 (Integrate): agent terminal is embedded inline.
        with patch(
            "hek_desktop.components.onboarding.wizard.shutil.which",
            return_value="/fake/codex",
        ):
            wizard.apply_button.click()
            self.assertTrue(
                _wait(
                    lambda: wizard.current_step == 2
                    and wizard._agent_phase == "running"
                )
            )
        integrating = wizard.integrating_step
        self.assertFalse(wizard.applied)
        self.assertEqual(integrating.title_label.text(), "Integrating HEK")
        self.assertIn(("apply", str(root.resolve()), "plan-123"), fake.calls)
        self.assertIn(("check", str(root.resolve())), fake.calls)
        self.assertIn(("handoff", str(root.resolve()), "plan-123"), fake.calls)

        # Automatic agent session: inline embedded terminal, no popup dialog.
        self.assertTrue(integrating.spinner.spinning)
        self.assertEqual(integrating.status_label.text(), "Agent is integrating HEK automatically…")
        self.assertFalse(integrating.retry_button.isVisible())
        self.assertFalse(wizard.finish_button.isVisible())
        self.assertFalse(wizard.finish_button.isEnabled())
        terminal_panel = integrating.terminal_panel
        terminal = terminal_panel.terminal
        self.assertTrue(terminal.isVisible())
        self.assertEqual(terminal_panel.title_label.text(), "Codex · guide-repo")
        self.assertEqual(terminal_panel.subtitle_label.text(), str(root.resolve()))
        expand_button = terminal_panel.expand_button
        self.assertTrue(expand_button.isVisible())
        self.assertEqual(expand_button.text(), "fullscreen")
        self.assertEqual(expand_button.toolTip(), "Expand terminal")
        expand_button.click()
        self.assertTrue(integrating.expanded)
        self.assertTrue(terminal_panel.expanded)
        self.assertTrue(integrating.title_label.isHidden())
        self.assertTrue(wizard.title_label.isHidden())
        self.assertTrue(wizard.subtitle_label.isHidden())
        self.assertTrue(wizard.stepper.isHidden())
        self.assertEqual(expand_button.text(), "fullscreen_exit")
        self.assertEqual(expand_button.toolTip(), "Restore terminal")
        expand_button.click()
        self.assertFalse(integrating.expanded)
        self.assertFalse(terminal_panel.expanded)
        self.assertFalse(integrating.title_label.isHidden())
        self.assertFalse(wizard.title_label.isHidden())
        self.assertFalse(wizard.subtitle_label.isHidden())
        self.assertFalse(wizard.stepper.isHidden())
        self.assertEqual(expand_button.text(), "fullscreen")
        self.assertEqual(expand_button.toolTip(), "Expand terminal")
        self.assertTrue(
            _wait(
                lambda: len(factory.created) == 1
                and "agent ready" in terminal.screen_text()
            )
        )
        session = factory.created[0]
        self.assertEqual(session.argv[0], "codex")
        prompt = session.argv[1]
        self.assertIn("workspace_id=ws-guide", prompt)
        self.assertIn("unit_id=guide-app", prompt)
        self.assertIn("tier=1", prompt)
        self.assertIn("agent=codex", prompt)
        self.assertIn("hek_project_check", prompt)
        self.assertIn("schema_version 2", prompt)
        self.assertIn("hek_onboarding_state_begin", prompt)
        self.assertNotIn("hek onboarding-state", prompt)
        self.assertIn("~/.hek-desktop/guides/agent-onboarding.md", prompt)
        self.assertIn("hek://skill/engineering", prompt)
        self.assertIn("hek_skill_read", prompt)
        self.assertIn("engineering Skill", prompt)
        self.assertNotIn("~/.hek-desktop/skills/engineering", prompt)
        self.assertNotIn(".claude/skills/engineering", prompt)
        self.assertIn("never edit `.hek/state/agent-onboarding.json` manually", prompt)
        self.assertIn("Fill placeholders and call hek_project_check.", prompt)
        self.assertEqual(session.cwd, str(root.resolve()))

        # Expanded terminal auto-restores when leaving the Integrating step.
        expand_button.click()
        self.assertTrue(integrating.expanded)
        self.assertTrue(wizard.title_label.isHidden())

        # Monitor the agent session: the agent binds completion through the
        # onboarding state machine; only `ready` triggers HEK check and a clean
        # check advances to the Done view on the Integrate step.
        fake.checks_clean = True
        fake.agent_state_result = {
            "present": True,
            "valid": True,
            "state": "ready",
            "message": "hek check passed",
            "allowed_next": ["verifying"],
        }
        wizard._on_project_events([{"type": "onboarding.state"}])
        self.assertTrue(
            _wait(
                lambda: fake.check_calls == 2
                and wizard._agent_phase == "success"
                and wizard.current_step == 2
                and wizard.applied
            )
        )
        self.assertEqual(fake.rollback_calls, 0)
        self.assertFalse(integrating.expanded)
        self.assertFalse(terminal_panel.expanded)
        self.assertFalse(wizard.title_label.isHidden())
        self.assertFalse(wizard.stepper.isHidden())
        self.assertEqual(expand_button.text(), "fullscreen")
        self.assertEqual(
            integrating.status_label.text(),
            "HEK integration completed and verified by check.",
        )
        self.assertFalse(integrating.spinner.spinning)
        self.assertTrue(wizard.finish_button.isVisible())
        self.assertTrue(wizard.finish_button.isEnabled())
        complete = wizard.complete_step
        self.assertEqual(complete.title_label.text(), "Project connected to HEK")
        self.assertEqual(complete.checks_list.count(), 2)
        self.assertIn("Kit identity", complete.checks_list.item(0).text())
        self.assertIn("installed version 2.0.0", complete.checks_list.item(0).text())
        self.assertIn("passed", complete.checks_list.item(0).text())
        self.assertIn("Placeholders", complete.checks_list.item(1).text())
        self.assertIn("passed", complete.checks_list.item(1).text())
        self.assertFalse(complete.placeholders_label.isVisible())
        # The retained agent terminal log is shown on the Done step.
        self.assertIsNotNone(complete.terminal_panel)
        self.assertTrue(complete.terminal_panel.isVisible())
        self.assertTrue(complete.terminal_title.isVisible())
        self.assertEqual(complete.terminal_title.text(), "Agent logs")
        self.assertIn("agent ready", complete.terminal_panel.terminal.screen_text())
        self.assertFalse(complete.terminal_panel.expand_button.isVisible())

        set_language("zh-CN")
        self.assertEqual(complete.title_label.text(), "工程已接入 HEK")
        self.assertEqual(complete.terminal_title.text(), "Agent 运行日志")
        self.assertEqual(integrating.title_label.text(), "正在接入 HEK")
        self.assertEqual(terminal_panel.title_label.text(), "Codex · guide-repo")
        self.assertEqual(expand_button.toolTip(), "放大终端")
        self.assertEqual(wizard.finish_button.text(), "完成")
        self.assertIn("Kit 身份", complete.checks_list.item(0).text())
        self.assertIn("已安装版本 2.0.0", complete.checks_list.item(0).text())
        self.assertIn("占位符", complete.checks_list.item(1).text())
        self.assertEqual(integrating.status_label.text(), "HEK 接入已完成并通过 check 校验。")
        wizard.finish_button.click()

        # Project page reloads after apply and hides the onboarding entry.
        self.assertTrue(
            _wait(
                lambda: detail.state == "ready"
                and detail.hek_value.text() == "HEK 2.0.0"
                and not detail.action_bar.onboarding_button.isVisible()
            )
        )


    def _multi_repo_workspace(self, name: str):
        multi_root = self.tmp_path / name
        for repo_name in ("repo-a", "repo-b"):
            (multi_root / repo_name / ".git").mkdir(parents=True)
        workspace = self.service.create_workspace(name, str(multi_root))
        return multi_root, workspace

    def test_multi_repo_onboarding_runs_one_wizard_and_one_agent_session(self) -> None:
        from hek_desktop.navigation import PageKey

        multi_root, workspace = self._multi_repo_workspace("multi-onboard")
        repo_a = multi_root / "repo-a"
        repo_b = multi_root / "repo-b"
        fake = FakeOnboardingService()
        factory = FakeSessionFactory(initial=b"agent start\r\n")
        window = self._make_window(
            onboarding_service=fake, terminal_session_factory=factory
        )
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(repo_a),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        self.assertTrue(detail.action_bar.onboarding_button.isVisible())
        detail.action_bar.onboarding_button.click()
        wizard = detail._wizard
        self.assertIsNotNone(wizard)
        self.assertTrue(
            _wait(lambda: wizard.current_step == 0 and wizard.next_button.isEnabled())
        )
        inspect = wizard.inspect_step
        self.assertIn("repo-a", inspect.target_label.text())
        self.assertIn("repo-b", inspect.target_label.text())
        self.assertEqual(inspect.state_label.text(), "Fresh (not connected)")

        configure = wizard.configure_step
        self.assertTrue(configure.primary_combo.isVisible())
        self.assertEqual(configure.primary_combo.count(), 2)
        configure.primary_combo.setCurrentIndex(configure.primary_combo.findData(str(repo_b.resolve())))
        self.assertEqual(configure.primary_project(), str(repo_b.resolve()))
        wizard.next_button.click()
        self.assertTrue(
            _wait(
                lambda: wizard.current_step == 1
                and wizard.review_step._plan_result is not None
                and wizard.apply_button.isEnabled()
            )
        )
        plan_calls = [call for call in fake.calls if call[0] == "plan"]
        self.assertEqual(len(plan_calls), 2)
        by_root = {call[1]: call[2] for call in plan_calls}
        self.assertTrue(by_root[str(repo_a.resolve())]["primary"] is False)
        self.assertTrue(by_root[str(repo_b.resolve())]["primary"] is True)
        self.assertEqual(by_root[str(repo_a.resolve())]["workspace_id"], workspace.workspace_id)
        self.assertEqual(by_root[str(repo_b.resolve())]["workspace_id"], workspace.workspace_id)
        review = wizard.review_step
        self.assertEqual(review.actions_list.count(), 4)
        action_texts = [review.actions_list.item(i).text() for i in range(4)]
        self.assertTrue(any("repo-a/" in text for text in action_texts))
        self.assertTrue(any("repo-b/" in text for text in action_texts))

        with patch(
            "hek_desktop.components.onboarding.wizard.shutil.which",
            return_value="/fake/claude",
        ):
            wizard.apply_button.click()
            self.assertTrue(
                _wait(
                    lambda: wizard.current_step == 2
                    and wizard._agent_phase == "running"
                    and len(factory.created) == 1
                )
            )
        # Exactly one agent session runs for the whole workspace, rooted at the
        # primary repository; both repositories were applied.
        self.assertEqual(len(factory.created), 1)
        session = factory.created[0]
        self.assertEqual(Path(session.cwd).resolve(), repo_b.resolve())
        prompt = session.argv[1]
        self.assertIn("multi-repository workspace", prompt)
        self.assertIn(str(repo_a.resolve()), prompt)
        self.assertIn(str(repo_b.resolve()), prompt)
        self.assertIn("repo-b", prompt)
        apply_calls = [call for call in fake.calls if call[0] == "apply"]
        self.assertEqual(
            {call[1] for call in apply_calls},
            {str(repo_a.resolve()), str(repo_b.resolve())},
        )
        self.assertTrue((repo_a / ".hek" / "VERSION").exists())
        self.assertTrue((repo_b / ".hek" / "VERSION").exists())
        self.assertIn(("handoff", str(repo_b.resolve()), "plan-123"), fake.calls)

        fake.checks_clean = True
        fake.agent_state_result = {
            "present": True,
            "valid": True,
            "state": "ready",
            "message": "hek check passed",
            "allowed_next": ["verifying"],
        }
        wizard._on_project_events([{"type": "onboarding.state"}])
        self.assertTrue(
            _wait(
                lambda: fake.check_calls == 4
                and wizard._agent_phase == "success"
                and wizard.current_step == 2
                and wizard.applied
            )
        )
        # State machine is polled against the primary repository only.
        state_calls = [call[1] for call in fake.calls if call[0] == "agent_state"]
        self.assertIn(str(repo_b.resolve()), state_calls)
        self.assertNotIn(str(repo_a.resolve()), state_calls)
        complete = wizard.complete_step
        self.assertEqual(complete.checks_list.count(), 4)
        listed = "\n".join(
            complete.checks_list.item(i).text() for i in range(complete.checks_list.count())
        )
        self.assertIn("repo-a", listed)
        self.assertIn("repo-b", listed)
        self.assertEqual(fake.rollback_calls, 0)
        wizard.finish_button.click()
        self.assertTrue(_wait(lambda: detail._wizard is None))

    def test_workspace_overview_upgrade_hint_replaces_row_version_and_guides_upgrade(self) -> None:
        from hek_desktop.i18n import set_language, tr
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "upgrade-hint-ws"
        old_repo = root / "old"
        (old_repo / ".git").mkdir(parents=True)
        (old_repo / ".hek").mkdir()
        (old_repo / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        current_repo = root / "current"
        (current_repo / ".git").mkdir(parents=True)
        (current_repo / ".hek").mkdir()
        (current_repo / ".hek" / "VERSION").write_text("2.0.2\n", encoding="utf-8")
        workspace = self.service.create_workspace("upgrade-hint-ws", str(root))
        fake = FakeUpgradeService(current="2.0.2", upgrade_available_flag=None)
        window = self._make_window(
            upgrade_service=fake,
            terminal_session_factory=FakeSessionFactory(initial=b"agent ready\r\n"),
        )
        window.navigator.go(
            PageKey.WORKSPACE_OVERVIEW, workspace_id=workspace.workspace_id
        )
        overview = window.workspace_overview_page
        self.assertTrue(_wait(lambda: overview.state == "ready"))
        section = overview.projects_section
        for row in overview.project_rows:
            self.assertFalse(hasattr(row, "status_label"))
        self.assertEqual(section.summary_label.text(), "2 of 2 projects connected")
        self.assertFalse(section.onboard_all_button.isVisible())

        hint = section.upgrade_hint_button
        self.assertTrue(hint.isVisible())
        self.assertTrue(hint.isEnabled())
        self.assertEqual(hint.text(), "Update all")
        self.assertEqual(hint.property("upgradeHintTone"), "warning")
        self.assertIn("2.0.0", hint.toolTip())
        self.assertIn("2.0.2", hint.toolTip())
        layout = section.header._layout
        self.assertEqual(layout.indexOf(hint), layout.indexOf(section.onboard_all_button) + 1)

        set_language("zh-CN")
        self.assertEqual(overview.projects_summary_label.text(), "2/2 个工程已接入")
        self.assertEqual(hint.text(), tr("detail.upgrade_all"))
        self.assertEqual(hint.text(), "一键更新")
        self.assertIn("2.0.2", hint.toolTip())
        set_language("en")

        hint.click()
        dialog = overview._upgrade_dialog
        self.assertIsNotNone(dialog)
        self.assertTrue(_wait(lambda: dialog.plan_result is not None and not dialog._busy))
        self.assertEqual(dialog.mode, "upgrade")
        self.assertEqual(dialog._project.path, str(old_repo.resolve()))
        self.assertIn(("plan", str(old_repo.resolve()), "upgrade"), fake.calls)
        dialog.reject()
        self.assertTrue(_wait(lambda: overview._upgrade_dialog is None))

    def test_workspace_overview_upgrade_hint_shows_up_to_date_and_hides_without_initialized(self) -> None:
        from hek_desktop.navigation import PageKey

        current_root = self.tmp_path / "up-to-date-ws"
        repo = current_root / "repo"
        (repo / ".git").mkdir(parents=True)
        (repo / ".hek").mkdir()
        (repo / ".hek" / "VERSION").write_text("2.0.2\n", encoding="utf-8")
        workspace = self.service.create_workspace("up-to-date-ws", str(current_root))
        window = self._make_window(
            upgrade_service=FakeUpgradeService(current="2.0.2", upgrade_available_flag=None)
        )
        window.navigator.go(
            PageKey.WORKSPACE_OVERVIEW, workspace_id=workspace.workspace_id
        )
        overview = window.workspace_overview_page
        self.assertTrue(_wait(lambda: overview.state == "ready"))
        hint = overview.projects_section.upgrade_hint_button
        self.assertFalse(hint.isVisible())
        self.assertFalse(overview.projects_section.onboard_all_button.isVisible())
        self.assertEqual(overview.projects_summary_label.text(), "1 of 1 projects connected")

        empty_root = self.tmp_path / "fresh-only-ws"
        (empty_root / "fresh" / ".git").mkdir(parents=True)
        fresh_workspace = self.service.create_workspace("fresh-only-ws", str(empty_root))
        window.navigator.go(
            PageKey.WORKSPACE_OVERVIEW, workspace_id=fresh_workspace.workspace_id
        )
        self.assertTrue(_wait(lambda: overview.state == "ready"))
        self.assertFalse(overview.projects_section.upgrade_hint_button.isVisible())
        self.assertTrue(overview.projects_section.onboard_all_button.isVisible())
        self.assertEqual(overview.projects_summary_label.text(), "0 of 1 projects connected")

    def test_workspace_overview_onboard_all_merges_any_number_of_repos(self) -> None:
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "multi-onboard-all"
        names = ("repo-a", "repo-b", "repo-c")
        for name in names:
            (root / name / ".git").mkdir(parents=True)
        workspace = self.service.create_workspace("multi-onboard-all", str(root))
        fake = FakeOnboardingService()
        factory = FakeSessionFactory(initial=b"agent start\r\n")
        window = self._make_window(
            onboarding_service=fake, terminal_session_factory=factory
        )
        window.navigator.go(
            PageKey.WORKSPACE_OVERVIEW, workspace_id=workspace.workspace_id
        )
        overview = window.workspace_overview_page
        self.assertTrue(_wait(lambda: overview.state == "ready"))
        button = overview.projects_section.onboard_all_button
        self.assertTrue(button.isVisible())
        self.assertEqual(button.text(), "Onboard all")
        button.click()
        wizard = overview._onboard_wizard
        self.assertIsNotNone(wizard)
        self.assertTrue(
            _wait(lambda: wizard.current_step == 0 and wizard.next_button.isEnabled())
        )
        inspect = wizard.inspect_step
        for name in names:
            self.assertIn(name, inspect.target_label.text())
        self.assertEqual(inspect.state_label.text(), "Fresh (not connected)")
        configure = wizard.configure_step
        self.assertEqual(configure.primary_combo.count(), 3)
        wizard.next_button.click()
        self.assertTrue(
            _wait(
                lambda: wizard.current_step == 1
                and wizard.review_step._plan_result is not None
                and wizard.apply_button.isEnabled()
            )
        )
        plan_calls = [call for call in fake.calls if call[0] == "plan"]
        self.assertEqual(len(plan_calls), 3)
        by_root = {call[1]: call[2] for call in plan_calls}
        primaries = [call[1] for call in plan_calls if call[2].get("primary") is True]
        self.assertEqual(len(primaries), 1)
        for name in names:
            path = str((root / name).resolve())
            self.assertIn(path, by_root)
            self.assertEqual(by_root[path]["workspace_id"], workspace.workspace_id)
        with patch(
            "hek_desktop.components.onboarding.wizard.shutil.which",
            return_value="/fake/claude",
        ):
            wizard.apply_button.click()
            self.assertTrue(
                _wait(
                    lambda: wizard.current_step == 2
                    and wizard._agent_phase == "running"
                    and len(factory.created) == 1
                )
            )
        apply_calls = [call for call in fake.calls if call[0] == "apply"]
        self.assertEqual(
            {call[1] for call in apply_calls},
            {str((root / name).resolve()) for name in names},
        )
        prompt = factory.created[0].argv[1]
        self.assertIn("multi-repository workspace", prompt)
        for name in names:
            self.assertIn(name, prompt)
        wizard.close()
        self.assertTrue(_wait(lambda: overview._onboard_wizard is None))

    def test_multi_repo_onboarding_close_rolls_back_all_repositories(self) -> None:
        from hek_desktop.navigation import PageKey

        multi_root, workspace = self._multi_repo_workspace("multi-onboard-close")
        repo_a = multi_root / "repo-a"
        repo_b = multi_root / "repo-b"
        fake = FakeOnboardingService()
        factory = FakeSessionFactory(initial=b"agent running\r\n")
        window = self._make_window(
            onboarding_service=fake, terminal_session_factory=factory
        )
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(repo_a),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        detail.action_bar.onboarding_button.click()
        wizard = detail._wizard
        self.assertTrue(_wait(lambda: wizard.next_button.isEnabled()))
        wizard.next_button.click()
        self.assertTrue(_wait(lambda: wizard.apply_button.isEnabled()))
        with patch(
            "hek_desktop.components.onboarding.wizard.shutil.which",
            return_value="/fake/claude",
        ):
            wizard.apply_button.click()
            self.assertTrue(
                _wait(
                    lambda: wizard.current_step == 2
                    and wizard._agent_phase == "running"
                    and len(factory.created) == 1
                )
            )
        self.assertTrue((repo_a / ".hek" / "VERSION").exists())
        self.assertTrue((repo_b / ".hek" / "VERSION").exists())
        wizard.close()
        self.assertTrue(
            _wait(lambda: fake.rollback_calls == 2 and detail._wizard is None)
        )
        self.assertFalse((repo_a / ".hek" / "VERSION").exists())
        self.assertFalse((repo_b / ".hek" / "VERSION").exists())
        rollback_calls = [call for call in fake.calls if call[0] == "rollback"]
        self.assertEqual(
            {call[1] for call in rollback_calls},
            {str(repo_a.resolve()), str(repo_b.resolve())},
        )

    def test_multi_repo_onboarding_partial_apply_failure_rolls_back(self) -> None:
        from hek_desktop.navigation import PageKey

        class FailSecondApply(FakeOnboardingService):
            def apply(self, root, plan_id):
                if Path(root).name == "repo-b":
                    self.calls.append(("apply", str(root), plan_id))
                    return {
                        "status": "error",
                        "errors": ["disk full"],
                        "error_code": "apply.failed",
                    }
                return super().apply(root, plan_id)

        multi_root, workspace = self._multi_repo_workspace("multi-onboard-fail")
        repo_a = multi_root / "repo-a"
        repo_b = multi_root / "repo-b"
        fake = FailSecondApply()
        factory = FakeSessionFactory(initial=b"agent running\r\n")
        window = self._make_window(
            onboarding_service=fake, terminal_session_factory=factory
        )
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(repo_a),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        detail.action_bar.onboarding_button.click()
        wizard = detail._wizard
        self.assertTrue(_wait(lambda: wizard.next_button.isEnabled()))
        wizard.next_button.click()
        self.assertTrue(_wait(lambda: wizard.apply_button.isEnabled()))
        with patch(
            "hek_desktop.components.onboarding.wizard.shutil.which",
            return_value="/fake/claude",
        ):
            wizard.apply_button.click()
            self.assertTrue(
                _wait(
                    lambda: wizard.current_step == 2
                    and wizard._agent_phase == "failure"
                )
            )
        self.assertFalse(wizard.applied)
        self.assertIn("repo-b: disk full", wizard.integrating_step.failure_reasons_label.text())
        self.assertTrue(wizard.integrating_step.retry_button.isVisible())
        self.assertFalse((repo_a / ".hek" / "VERSION").exists())
        self.assertFalse((repo_b / ".hek" / "VERSION").exists())
        rollback_calls = [call for call in fake.calls if call[0] == "rollback"]
        self.assertEqual([call[1] for call in rollback_calls], [str(repo_a.resolve())])
        self.assertEqual(len(factory.created), 0)

    def test_onboarding_agent_check_failure_shows_reasons_and_retry(self) -> None:
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "agent-retry-repo"
        (root / ".git").mkdir(parents=True)
        workspace = self.service.create_workspace("AgentRetry", str(root))
        fake = FakeOnboardingService()
        factory = FakeSessionFactory(initial=b"agent output\r\n")
        window = self._make_window(
            onboarding_service=fake, terminal_session_factory=factory
        )
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        detail.action_bar.onboarding_button.click()
        wizard = detail._wizard
        self.assertTrue(_wait(lambda: wizard.next_button.isEnabled()))
        wizard.next_button.click()
        self.assertTrue(_wait(lambda: wizard.apply_button.isEnabled()))
        with patch(
            "hek_desktop.components.onboarding.wizard.shutil.which",
            return_value="/fake/claude",
        ):
            wizard.apply_button.click()
            self.assertTrue(
                _wait(
                    lambda: wizard.current_step == 2
                    and wizard._agent_phase == "running"
                )
            )
        integrating = wizard.integrating_step
        terminal = integrating.terminal
        self.assertTrue(_wait(lambda: len(factory.created) == 1))

        # Agent ends without completing integration -> check fails with reasons,
        # and the applied changes are rolled back automatically.
        terminal._on_session_ended()
        self.assertTrue(
            _wait(
                lambda: fake.check_calls == 2
                and fake.rollback_calls == 1
                and wizard._agent_phase == "failure"
            )
        )
        self.assertIn(("rollback", str(root.resolve()), "backup-1"), fake.calls)
        self.assertFalse((root / ".hek" / "VERSION").exists())
        self.assertFalse(wizard.applied)
        self.assertEqual(wizard.current_step, 2)
        self.assertEqual(
            integrating.status_label.text(),
            "HEK integration failed. Changes were rolled back automatically. "
            "Review the reasons and retry.",
        )
        self.assertFalse(integrating.spinner.spinning)
        self.assertTrue(integrating.failure_reasons_label.isVisible())
        reasons = integrating.failure_reasons_label.text()
        self.assertIn("Placeholders", reasons)
        self.assertIn("{{project_name}}", reasons)
        self.assertTrue(integrating.retry_button.isVisible())
        self.assertTrue(integrating.retry_button.isEnabled())
        self.assertFalse(wizard.finish_button.isVisible())
        self.assertFalse(wizard.finish_button.isEnabled())
        self.assertFalse(terminal.running)
        self.assertTrue(factory.created[0].terminated or factory.created[0].closed)

        # Retry re-applies the plan and launches a fresh agent session with reasons.
        with patch(
            "hek_desktop.components.onboarding.wizard.shutil.which",
            return_value="/fake/claude",
        ):
            integrating.retry_button.click()
            self.assertTrue(
                _wait(
                    lambda: len(factory.created) == 2
                    and wizard._agent_phase == "running"
                )
            )
        self.assertEqual(wizard.current_step, 2)
        self.assertTrue((root / ".hek" / "VERSION").exists())
        apply_calls = [call for call in fake.calls if call[0] == "apply"]
        self.assertEqual(len(apply_calls), 2)
        second_session = factory.created[1]
        self.assertIn("previous integration check failed", second_session.argv[1])
        self.assertIn("Placeholders", second_session.argv[1])
        self.assertTrue(factory.created[1] is not factory.created[0])
        self.assertTrue(terminal.running)
        self.assertEqual(terminal.argv[0], "claude")
        self.assertIn("previous integration check failed", terminal.argv[1])
        self.assertTrue(integrating.spinner.spinning)
        self.assertFalse(integrating.retry_button.isVisible())

        fake.checks_clean = True
        fake.agent_state_result = {
            "present": True,
            "valid": True,
            "state": "ready",
            "message": "hek check passed",
            "allowed_next": ["verifying"],
        }
        wizard._on_project_events([{"type": "onboarding.state"}])
        self.assertTrue(
            _wait(
                lambda: fake.check_calls == 4
                and wizard._agent_phase == "success"
                and wizard.current_step == 2
                and wizard.applied
            )
        )
        self.assertEqual(fake.rollback_calls, 1)
        self.assertEqual(
            integrating.status_label.text(),
            "HEK integration completed and verified by check.",
        )
        self.assertFalse(integrating.retry_button.isVisible())
        self.assertTrue(wizard.finish_button.isEnabled())
        wizard.reject()
        self.assertTrue(_wait(lambda: detail._wizard is None))
        self.assertEqual(fake.rollback_calls, 1)

    def test_onboarding_close_during_integration_rolls_back(self) -> None:
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "close-rollback-repo"
        (root / ".git").mkdir(parents=True)
        workspace = self.service.create_workspace("CloseRollback", str(root))
        fake = FakeOnboardingService()
        factory = FakeSessionFactory(initial=b"agent running\r\n")
        window = self._make_window(
            onboarding_service=fake, terminal_session_factory=factory
        )
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        detail.action_bar.onboarding_button.click()
        wizard = detail._wizard
        self.assertTrue(_wait(lambda: wizard.next_button.isEnabled()))
        wizard.next_button.click()
        self.assertTrue(_wait(lambda: wizard.apply_button.isEnabled()))
        with patch(
            "hek_desktop.components.onboarding.wizard.shutil.which",
            return_value="/fake/claude",
        ):
            wizard.apply_button.click()
            self.assertTrue(
                _wait(
                    lambda: wizard.current_step == 2
                    and wizard._agent_phase == "running"
                    and len(factory.created) == 1
                )
            )
        self.assertTrue((root / ".hek" / "VERSION").exists())
        self.assertTrue(wizard.integrating_step.terminal.isVisible())
        self.assertFalse(wizard.applied)

        # Closing the window during integration rolls back and only then closes.
        wizard.close()
        self.assertTrue(
            _wait(
                lambda: fake.rollback_calls == 1 and detail._wizard is None
            )
        )
        self.assertIn(("rollback", str(root.resolve()), "backup-1"), fake.calls)
        self.assertFalse((root / ".hek" / "VERSION").exists())
        self.assertEqual(fake.check_calls, 1)
        self.assertTrue(factory.created[0].terminated or factory.created[0].closed)
        self.assertTrue(detail.action_bar.onboarding_button.isVisible())

    def test_onboarding_permission_prompt_surfaces_terminal_and_resumes(self) -> None:
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "permission-repo"
        (root / ".git").mkdir(parents=True)
        workspace = self.service.create_workspace("Permission", str(root))
        fake = FakeOnboardingService()
        factory = FakeSessionFactory(initial=b"agent start\r\n")
        window = self._make_window(
            onboarding_service=fake, terminal_session_factory=factory
        )
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        detail.action_bar.onboarding_button.click()
        wizard = detail._wizard
        self.assertTrue(_wait(lambda: wizard.next_button.isEnabled()))
        wizard.next_button.click()
        self.assertTrue(_wait(lambda: wizard.apply_button.isEnabled()))
        with patch(
            "hek_desktop.components.onboarding.wizard.shutil.which",
            return_value="/fake/claude",
        ):
            wizard.apply_button.click()
            self.assertTrue(
                _wait(
                    lambda: wizard.current_step == 2
                    and wizard._agent_phase == "running"
                    and len(factory.created) == 1
                )
            )
        integrating = wizard.integrating_step
        terminal = integrating.terminal
        self.assertTrue(terminal.isVisible())
        session = factory.created[0]

        # Permission prompt -> inline terminal shows waiting status for approval.
        session.push("Do you want to proceed?\r\n❯ 1. Yes\r\n  2. No\r\n")
        self.assertTrue(
            _wait(
                lambda: wizard._agent_phase == "waiting"
                and "Do you want to proceed?" in terminal.screen_text()
            )
        )
        self.assertEqual(
            integrating.status_label.text(),
            "Agent needs your confirmation to continue. "
            "Approve the action in the terminal.",
        )
        self.assertFalse(integrating.spinner.spinning)
        self.assertTrue(terminal.isVisible())
        self.assertFalse(integrating.retry_button.isVisible())

        # After the user approves, the prompt disappears and the agent resumes.
        session.push("\x1b[2J\x1b[Hworking on placeholders...\r\n")
        self.assertTrue(_wait(lambda: wizard._agent_phase == "running"))
        self.assertEqual(
            integrating.status_label.text(), "Agent is integrating HEK automatically…"
        )
        self.assertTrue(integrating.spinner.spinning)

        fake.checks_clean = True
        fake.agent_state_result = {
            "present": True,
            "valid": True,
            "state": "ready",
            "message": "hek check passed",
            "allowed_next": ["verifying"],
        }
        wizard._on_project_events([{"type": "onboarding.state"}])
        self.assertTrue(
            _wait(
                lambda: fake.check_calls == 2
                and wizard._agent_phase == "success"
                and wizard.current_step == 2
                and wizard.applied
            )
        )
        self.assertEqual(fake.rollback_calls, 0)
        wizard.reject()
        self.assertTrue(_wait(lambda: detail._wizard is None))

    def _start_onboarding_running(self, root_name: str, fake: FakeOnboardingService, factory: FakeSessionFactory):
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / root_name
        (root / ".git").mkdir(parents=True)
        workspace = self.service.create_workspace(root_name, str(root))
        window = self._make_window(
            onboarding_service=fake, terminal_session_factory=factory
        )
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        detail.action_bar.onboarding_button.click()
        wizard = detail._wizard
        self.assertTrue(_wait(lambda: wizard.next_button.isEnabled()))
        wizard.next_button.click()
        self.assertTrue(_wait(lambda: wizard.apply_button.isEnabled()))
        with patch(
            "hek_desktop.components.onboarding.wizard.shutil.which",
            return_value="/fake/claude",
        ):
            wizard.apply_button.click()
            self.assertTrue(
                _wait(
                    lambda: wizard.current_step == 2
                    and wizard._agent_phase == "running"
                    and len(factory.created) == 1
                )
            )
        return root, window, detail, wizard

    def _pump(self, seconds: float) -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            QApplication.processEvents()
            time.sleep(0.01)

    def test_onboarding_idle_prompt_waits_for_state_machine_ready(self) -> None:
        fake = FakeOnboardingService()
        fake.checks_clean = True
        factory = FakeSessionFactory(initial=b"agent start\r\n")
        _root, _window, detail, wizard = self._start_onboarding_running(
            "idle-prompt-repo", fake, factory
        )
        terminal = wizard.integrating_step.terminal
        session = factory.created[0]

        # Claude Code stays alive at its input prompt after finishing a turn,
        # but screen text never decides completion: only the state machine
        # reaching `ready` may complete onboarding.
        session.push(
            "● Done. All checks passed.\r\n"
            ">\r\n"
            "────────────────────────────────\r\n"
            "  ⏵⏵ accept edits on (shift+tab to cycle)\r\n"
        )
        self._pump(1.8)
        self.assertEqual(fake.check_calls, 1)
        self.assertEqual(fake.rollback_calls, 0)
        self.assertFalse(wizard.applied)
        self.assertEqual(wizard.current_step, 2)
        self.assertEqual(wizard._agent_phase, "running")
        self.assertTrue(terminal.running)
        self.assertFalse(session.terminated or session.closed)

        # The agent reports `ready` through the state machine -> verification.
        fake.agent_state_result = {
            "present": True,
            "valid": True,
            "state": "ready",
            "message": "hek check passed",
            "allowed_next": ["verifying"],
        }
        wizard._on_project_events([{"type": "onboarding.state"}])
        self.assertTrue(
            _wait(
                lambda: fake.check_calls == 2
                and wizard._agent_phase == "success"
                and wizard.current_step == 2
                and wizard.applied
            )
        )
        self.assertEqual(fake.rollback_calls, 0)
        self.assertFalse(terminal.running)
        self.assertTrue(session.terminated or session.closed)
        wizard.finish_button.click()
        self.assertTrue(_wait(lambda: detail._wizard is None))

    def test_onboarding_idle_prompt_does_not_exit_before_ready(self) -> None:
        fake = FakeOnboardingService()
        factory = FakeSessionFactory(initial=b"agent start\r\n")
        _root, _window, detail, wizard = self._start_onboarding_running(
            "idle-incomplete-repo", fake, factory
        )
        integrating = wizard.integrating_step
        terminal = integrating.terminal
        session = factory.created[0]

        # The agent shows its startup input box while checks are still failing.
        # Neither the idle screen nor a failed check may roll back or terminate
        # the agent before it reports `ready`.
        session.push(
            "Welcome to Claude Code\r\n"
            ">\r\n"
            "────────────────────────────────\r\n"
            "  ? for shortcuts  ⏵⏵ accept edits on (shift+tab to cycle)\r\n"
        )
        self._pump(1.8)
        self.assertEqual(fake.check_calls, 1)
        self.assertEqual(fake.rollback_calls, 0)
        self.assertFalse(wizard.applied)
        self.assertEqual(wizard.current_step, 2)
        self.assertEqual(wizard._agent_phase, "running")
        self.assertTrue(terminal.running)
        self.assertFalse(session.terminated or session.closed)
        self.assertTrue(integrating.spinner.spinning)
        self.assertFalse(integrating.retry_button.isVisible())
        self.assertIn("Agent is integrating HEK automatically", integrating.status_label.text())

        # The agent finishes its work and marks the state machine ready.
        fake.checks_clean = True
        session.push("\x1b[2J\x1b[HWorking on placeholders...\r\n")
        fake.agent_state_result = {
            "present": True,
            "valid": True,
            "state": "ready",
            "message": "hek check passed",
            "allowed_next": ["verifying"],
        }
        wizard._on_project_events([{"type": "onboarding.state"}])
        self.assertTrue(
            _wait(
                lambda: fake.check_calls == 2
                and wizard._agent_phase == "success"
                and wizard.current_step == 2
                and wizard.applied
            )
        )
        self.assertEqual(fake.rollback_calls, 0)
        wizard.finish_button.click()
        self.assertTrue(_wait(lambda: detail._wizard is None))

    def test_onboarding_verified_waits_for_agent_to_finish_turn(self) -> None:
        fake = FakeOnboardingService()
        fake.checks_clean = True
        factory = FakeSessionFactory(initial=b"agent start\r\n")
        _root, _window, detail, wizard = self._start_onboarding_running(
            "finishing-turn-repo", fake, factory
        )
        integrating = wizard.integrating_step
        terminal = integrating.terminal
        session = factory.created[0]

        fake.agent_state_result = {
            "present": True,
            "valid": True,
            "state": "ready",
            "message": "hek check passed",
            "allowed_next": ["verifying"],
        }
        wizard._on_project_events([{"type": "onboarding.state"}])
        # `ready` + clean check only verifies; the agent is still running its
        # trailing commands/summary, so the UI must wait instead of stopping it.
        self.assertTrue(
            _wait(
                lambda: fake.check_calls == 2
                and wizard._agent_phase == "finishing"
            )
        )
        self.assertFalse(wizard.applied)
        self.assertEqual(wizard.current_step, 2)
        self.assertTrue(terminal.running)
        self.assertEqual(
            integrating.status_label.text(),
            "HEK integration verified. Waiting for the agent to finish…",
        )

        session.push("● Running final checks… (esc to interrupt)\r\n")
        self._pump(1.5)
        self.assertEqual(wizard._agent_phase, "finishing")
        self.assertFalse(wizard.applied)
        self.assertTrue(terminal.running)
        self.assertFalse(session.terminated or session.closed)

        # The agent finishes its turn: now the wizard completes and stops it.
        session.push(
            "\x1b[2J\x1b[H● Summary: all done.\r\n"
            ">\r\n"
            "────────────────────────────────\r\n"
            "  ⏵⏵ accept edits on (shift+tab to cycle)\r\n"
        )
        self.assertTrue(
            _wait(
                lambda: wizard._agent_phase == "success"
                and wizard.current_step == 2
                and wizard.applied
            )
        )
        self.assertEqual(fake.rollback_calls, 0)
        self.assertFalse(terminal.running)
        self.assertTrue(session.terminated or session.closed)
        wizard.finish_button.click()
        self.assertTrue(_wait(lambda: detail._wizard is None))

    def test_onboarding_exit_without_ready_state_does_not_complete(self) -> None:
        fake = FakeOnboardingService()
        fake.checks_clean = True
        factory = FakeSessionFactory(initial=b"agent start\r\n")
        _root, _window, detail, wizard = self._start_onboarding_running(
            "exit-without-ready-repo", fake, factory
        )
        integrating = wizard.integrating_step
        terminal = integrating.terminal
        terminal._on_session_ended()
        self.assertTrue(
            _wait(
                lambda: fake.check_calls == 2
                and fake.rollback_calls == 1
                and wizard._agent_phase == "failure"
            )
        )
        # A clean check alone is not completion when the agent never reported
        # `ready` through the state machine.
        self.assertFalse(wizard.applied)
        self.assertEqual(wizard.current_step, 2)
        self.assertIn(
            "Agent exited before marking the onboarding state ready.",
            integrating.failure_reasons_label.text(),
        )
        self.assertTrue(integrating.retry_button.isVisible())

        # Retry: the new agent session reports ready -> clean check -> Done.
        with patch(
            "hek_desktop.components.onboarding.wizard.shutil.which",
            return_value="/fake/claude",
        ):
            integrating.retry_button.click()
            self.assertTrue(
                _wait(
                    lambda: wizard._agent_phase == "running"
                    and len(factory.created) == 2
                )
            )
        fake.agent_state_result = {
            "present": True,
            "valid": True,
            "state": "ready",
            "message": "hek check passed",
            "allowed_next": ["verifying"],
        }
        wizard._on_project_events([{"type": "onboarding.state"}])
        self.assertTrue(
            _wait(
                lambda: wizard._agent_phase == "success"
                and wizard.current_step == 2
                and wizard.applied
            )
        )
        wizard.finish_button.click()
        self.assertTrue(_wait(lambda: detail._wizard is None))

    def test_terminal_prompt_ignores_working_indicators(self) -> None:
        from hek_desktop.services.terminal_prompt import (
            is_agent_idle_prompt,
            is_permission_prompt,
        )

        self.assertTrue(
            is_agent_idle_prompt(
                "● Done. All checks passed.\r\n"
                ">\r\n"
                "  ⏵⏵ accept edits on (shift+tab to cycle)\r\n"
            )
        )
        self.assertFalse(
            is_agent_idle_prompt(
                "✻ Working on it… (esc to interrupt)\r\n"
                ">\r\n"
                "  ? for shortcuts  ⏵⏵ accept edits on (shift+tab to cycle)\r\n"
            )
        )
        self.assertFalse(
            is_agent_idle_prompt(
                "● Running command (Ctrl+C to cancel)\r\n"
                ">\r\n"
                "  ? for shortcuts\r\n"
            )
        )
        # opencode prints turn headers that start with ">" but are output, not
        # an idle input prompt; they must never trigger early termination.
        self.assertFalse(
            is_agent_idle_prompt(
                "> build · deepseek-v4.1-flash\r\n"
                "I'll start by reading the snapshot.\r\n"
                "? for shortcuts\r\n"
            )
        )
        self.assertTrue(is_permission_prompt("Do you want to proceed?\r\n❯ 1. Yes"))

    def test_agent_dock_keeps_scroll_when_user_scrolls_up_during_stream(self) -> None:
        from hek_desktop.components.lifecycle import AgentDock

        dock = AgentDock()
        dock.resize(360, 260)
        dock.show()
        dock.set_messages(
            [{"type": "activity", "text": f"history {index}"} for index in range(30)]
        )
        dock.start_agent_output("Claude Code")
        dock.set_agent_output("\n".join(f"stream line {index}" for index in range(60)))
        bar = dock.scroll.verticalScrollBar()
        self.assertTrue(_wait(lambda: bar.maximum() > 0))
        self.assertTrue(_wait(lambda: dock._feed_stick_bottom))
        QApplication.processEvents()
        self.assertEqual(bar.value(), bar.maximum())

        # User scrolls up while the agent is still streaming: subsequent
        # output updates must not force the viewport back to the bottom.
        scroll_up_target = max(10, bar.maximum() // 2)
        bar.setValue(scroll_up_target)
        QApplication.processEvents()
        self.assertFalse(dock._feed_stick_bottom)
        for step in range(4):
            dock.set_agent_output(
                "\n".join(
                    f"stream line {index} step {step}" for index in range(80)
                )
            )
            QApplication.processEvents()
        self.assertLess(bar.value(), bar.maximum())
        self.assertFalse(dock._feed_stick_bottom)

        # Scrolling back to the bottom re-enables streaming auto-follow.
        bar.setValue(bar.maximum())
        QApplication.processEvents()
        self.assertTrue(dock._feed_stick_bottom)
        dock.set_agent_output(
            "\n".join(f"stream line {index} final" for index in range(100))
        )
        self.assertTrue(_wait(lambda: bar.value() == bar.maximum()))
        self.assertTrue(dock._feed_stick_bottom)
        dock.close()

    def test_agent_dock_stream_output_collapses_to_one_line_and_expands(self) -> None:
        from hek_desktop.components.lifecycle import AgentDock

        dock = AgentDock()
        dock.resize(360, 300)
        dock.show()
        dock.set_messages([])
        dock.start_agent_output("Claude Code")
        dock.set_agent_output("first line\nsecond line\nthird line")
        QApplication.processEvents()
        event = dock._stream_event
        self.assertIsNotNone(event)
        assert event is not None
        self.assertTrue(event["collapsed"])
        label = dock._stream_label
        toggle = dock._stream_toggle_button
        self.assertIsNotNone(label)
        self.assertIsNotNone(toggle)
        assert label is not None and toggle is not None
        self.assertEqual(label.text(), "third line")
        self.assertNotIn("\n", label.text())
        self.assertFalse(label.wordWrap())
        self.assertEqual(toggle.text(), "expand_more")
        self.assertEqual(toggle.toolTip(), "Expand agent output")

        # Collapsed output keeps streaming as a single-line preview without a
        # manual height clamp that would clip the padded label text.
        dock.set_agent_output("first line\nsecond line\nfourth line")
        self.assertEqual(label.text(), "fourth line")
        self.assertGreater(label.maximumHeight(), 22)
        self.assertGreaterEqual(
            label.sizeHint().height(), label.fontMetrics().lineSpacing()
        )
        self.assertGreaterEqual(label.height(), label.sizeHint().height())

        # Expanding reveals the complete output as before.
        toggle.click()
        QApplication.processEvents()
        self.assertFalse(event["collapsed"])
        self.assertIn("first line", label.text())
        self.assertIn("second line", label.text())
        self.assertIn("fourth line", label.text())
        self.assertTrue(label.wordWrap())
        self.assertEqual(toggle.text(), "expand_less")
        self.assertEqual(toggle.toolTip(), "Collapse agent output")

        # Collapse again shows only the latest output line.
        toggle.click()
        QApplication.processEvents()
        self.assertTrue(event["collapsed"])
        self.assertEqual(label.text(), "fourth line")
        self.assertGreater(label.maximumHeight(), 22)
        dock.close()

    def test_terminal_prompt_parses_multi_agent_choices(self) -> None:
        from hek_desktop.services.terminal_prompt import parse_terminal_prompt

        opencode = parse_terminal_prompt(
            '  Field 1/1\r\n'
            '  Allow the hek MCP server to run tool "hek_skill_read"?\r\n'
            '  › 1. Allow                   Run the tool and continue\r\n'
            '    2. Allow for this session  Remember this choice for this session\r\n'
            '    3. Always allow            Remember this choice for future calls\r\n'
            '    4. Cancel                  Cancel this tool call\r\n'
            '  enter to submit | esc to cancel\r\n',
            agent="opencode",
        )
        self.assertIsNotNone(opencode)
        assert opencode is not None
        self.assertIn("hek_skill_read", opencode.question)
        self.assertEqual(opencode.field_hint, "Field 1/1")
        self.assertEqual(
            [option.label for option in opencode.options],
            ["Allow", "Allow for this session", "Always allow", "Cancel"],
        )
        self.assertEqual(opencode.options[0].input_text, "\r")
        self.assertEqual(
            opencode.options[3].input_text, "\x1b[B\x1b[B\x1b[B\r"
        )

        claude = parse_terminal_prompt(
            "╭────────────────────────────────────────╮\r\n"
            "│ Do you want to proceed?                │\r\n"
            "│ ❯ 1. Yes                               │\r\n"
            "│   2. Yes, and don't ask again for ls   │\r\n"
            "│   3. No, and tell Claude what to do    │\r\n"
            "│      differently (esc)                 │\r\n"
            "╰────────────────────────────────────────╯\r\n",
            agent="claude",
        )
        self.assertIsNotNone(claude)
        assert claude is not None
        self.assertEqual(claude.question, "Do you want to proceed?")
        self.assertEqual(claude.options[0].label, "Yes")
        self.assertTrue(claude.options[0].selected)
        self.assertTrue(claude.options[1].label.startswith("Yes, and don't ask again"))
        self.assertTrue(claude.options[2].label.startswith("No, and tell Claude"))
        self.assertEqual(claude.options[2].input_text, "\x1b[B\x1b[B\r")

        codex = parse_terminal_prompt(
            "Would you like to run the following command?\r\n"
            "$ ls -la\r\n"
            "Yes, proceed (y)\r\n"
            "No, and tell Codex what to do differently (esc)\r\n",
            agent="codex",
        )
        self.assertIsNotNone(codex)
        assert codex is not None
        self.assertEqual(codex.question, "Would you like to run the following command?")
        self.assertEqual([option.input_text for option in codex.options], ["y", "\x1b"])

        inline = parse_terminal_prompt(
            "Are you sure you want to continue? [y/N]", agent="gemini"
        )
        self.assertIsNotNone(inline)
        assert inline is not None
        self.assertEqual([option.label_key for option in inline.options], [
            "agent_prompt.yes",
            "agent_prompt.no",
        ])
        self.assertEqual([option.input_text for option in inline.options], ["y\r", "n\r"])

        # Ordinary numbered prose must not be mistaken for an interactive menu.
        self.assertIsNone(
            parse_terminal_prompt(
                "Which option should I use?\r\n1. Run tests\r\n2. Build docs\r\n",
                agent="claude",
            )
        )

    def test_agent_output_extracts_final_answer_across_cli_chrome(self) -> None:
        from hek_desktop.services.agent_output import extract_final_answer

        claude = extract_final_answer(
            "● I'll inspect the repository.\n"
            "● Read(README.md)\n"
            "  ⎿ Read 20 lines\n"
            "● 这里是最终回答。\n"
            "  第一点\n"
            "\n"
            "  第二段\n"
            ">\n"
            "  ? for shortcuts  ⏵⏵ accept edits on (shift+tab to cycle)\n"
        )
        self.assertIn("这里是最终回答。", claude)
        self.assertIn("第一点", claude)
        self.assertIn("第二段", claude)
        self.assertNotIn("Read(README.md)", claude)
        self.assertNotIn("shortcuts", claude)

        opencode = extract_final_answer(
            "  Field 1/1\n"
            "  Allow the hek MCP server to run tool?\n"
            "  › 1. Allow   Run the tool\n"
            "  enter to submit | esc to cancel\n"
            "  Done: tests passed.\n"
            "  - item one\n"
            "  ┃\n"
            "  > build · deepseek-v4.1-flash\n"
            "  ? for shortcuts\n"
        )
        self.assertEqual(opencode, "Done: tests passed.\n- item one")

        codex = extract_final_answer(
            "• Ran ls -la\n"
            "  └ total 12\n"
            "  Final answer line one\n"
            "  line two\n"
            "? for shortcuts\n"
        )
        self.assertEqual(codex, "Final answer line one\nline two")

    def test_requirement_agent_prompt_dialog_answers_pty_for_opencode(self) -> None:
        from unittest.mock import patch

        from hek_desktop.navigation import PageKey

        fake = FakeLifecycleService()
        fake.requirements = [
            _fake_requirement("prompt-req", local=True, profile="standard", next_phase="REVIEW")
        ]
        root = self.tmp_path / "agent-prompt-dialog"
        (root / ".git").mkdir(parents=True)
        (root / ".hek" / "project").mkdir(parents=True)
        (root / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        (root / ".hek" / "project" / "agent-policy.yaml").write_text(
            "schema_version: 1\nagent: opencode\n", encoding="utf-8"
        )
        workspace = self.service.create_workspace("AgentPrompt", str(root))
        requests = FakeDesktopRequestService()
        factory = FakeSessionFactory(initial=b"agent ready\r\n")
        window = self._make_window(
            lifecycle_service=fake,
            desktop_request_service=requests,
            terminal_session_factory=factory,
        )
        window.navigator.go(
            PageKey.WORKSPACE_OVERVIEW, workspace_id=workspace.workspace_id
        )
        overview = window.workspace_overview_page
        self.assertTrue(_wait(lambda: overview.state == "ready"))
        self.assertTrue(
            _wait(lambda: overview._lifecycle_controller.state == "ready")
        )
        page = self._open_requirement_detail(window, overview, "prompt-req")
        dock = page.agent_dock
        controller = page._controller
        self.assertEqual(dock.agent_name, "OpenCode")
        with patch(
            "hek_desktop.pages.lifecycle_controller.shutil.which",
            return_value="/fake/opencode",
        ):
            dock.set_draft("请继续")
            dock.send_button.click()
            self.assertTrue(_wait(lambda: len(factory.created) == 1))
        session = factory.created[0]
        self.assertEqual(session.argv[:2], ["opencode", "run"])
        session_id = controller._agent_session_id
        self.assertTrue(session_id)

        opencode_screen = (
            '  Field 1/1\r\n'
            '  Allow the hek MCP server to run tool "hek_skill_read"?\r\n'
            '  › 1. Allow                   Run the tool and continue\r\n'
            '    2. Allow for this session  Remember this choice\r\n'
            '    3. Always allow            Remember for future calls\r\n'
            '    4. Cancel                  Cancel this tool call\r\n'
            '  enter to submit | esc to cancel\r\n'
        )
        session.push(opencode_screen)
        self.assertTrue(
            _wait(
                lambda: controller._agent_prompt_dialog is not None
                and controller._agent_prompt_dialog.isVisible()
            )
        )
        dialog = controller._agent_prompt_dialog
        assert dialog is not None
        self.assertEqual(dock.status, "waiting")
        self.assertIn("hek_skill_read", dialog.title_label.text())
        self.assertEqual(len(dialog.option_buttons), 4)
        self.assertEqual(dialog.windowTitle(), "Agent needs your confirmation")
        # Choosing the third option moves the menu cursor twice and confirms.
        dialog.option_buttons[2].click()
        self.assertTrue(_wait(lambda: controller._agent_prompt_dialog is None))
        self.assertEqual(bytes(session.written), b"\x1b[B\x1b[B\r")
        self.assertEqual(dock.status, "running")
        self.assertTrue(
            any(
                item.get("text") == "Answered agent confirmation"
                and item.get("detail") == "Always allow"
                for item in dock.events
            )
        )
        # The same still-visible prompt must not immediately re-open the dialog.
        session.push("\r\n")
        self.assertTrue(
            _wait(lambda: controller._agent_prompt_dialog is None)
        )

        # After the prompt disappears, a new prompt opens a fresh dialog.
        session.push("\x1b[2J\x1b[Hworking...\r\n")
        self.assertTrue(
            _wait(lambda: controller._agent_terminal_prompt is None)
        )
        session.push(
            "Would you like to run the following command?\r\n"
            "$ ls -la\r\n"
            "Yes, proceed (y)\r\n"
            "No, and tell Codex what to do differently (esc)\r\n"
        )
        self.assertTrue(
            _wait(
                lambda: controller._agent_prompt_dialog is not None
                and controller._agent_prompt_dialog.isVisible()
            )
        )
        dialog = controller._agent_prompt_dialog
        assert dialog is not None
        self.assertEqual(len(dialog.option_buttons), 2)
        dialog.terminal_button.click()
        self.assertTrue(_wait(lambda: controller._agent_prompt_dialog is None))
        self.assertIsNotNone(controller._agent_terminal_dialog)
        self.assertTrue(controller._agent_terminal_dialog.isVisible())

        controller._stop_agent()
        self.assertTrue(_wait(lambda: session.terminated or session.closed))
        controller.stop()

    def test_onboarding_agent_state_machine_ready_and_progress(self) -> None:
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "state-gui-repo"
        (root / ".git").mkdir(parents=True)
        workspace = self.service.create_workspace("StateGui", str(root))
        fake = FakeOnboardingService()
        fake.checks_clean = True
        fake.agent_state_result = {
            "present": True,
            "valid": True,
            "state": "configuring",
            "message": "filling placeholders",
            "allowed_next": ["verifying", "inspecting", "blocked", "failed"],
        }
        factory = FakeSessionFactory(initial=b"agent start\r\n")
        window = self._make_window(
            onboarding_service=fake, terminal_session_factory=factory
        )
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        detail.action_bar.onboarding_button.click()
        wizard = detail._wizard
        self.assertTrue(_wait(lambda: wizard.next_button.isEnabled()))
        wizard.next_button.click()
        self.assertTrue(_wait(lambda: wizard.apply_button.isEnabled()))
        with patch(
            "hek_desktop.components.onboarding.wizard.shutil.which",
            return_value="/fake/claude",
        ):
            wizard.apply_button.click()
            self.assertTrue(
                _wait(
                    lambda: wizard.current_step == 2
                    and wizard._agent_phase == "running"
                    and len(factory.created) == 1
                )
            )
        integrating = wizard.integrating_step
        # GUI reads the progress state from .hek/state/agent-onboarding.json.
        self.assertTrue(
            _wait(
                lambda: "state: configuring" in integrating.status_label.text()
            )
        )
        self.assertIn(
            "Agent is integrating HEK automatically…", integrating.status_label.text()
        )

        # Agent marks ready -> GUI immediately verifies with check and completes.
        fake.agent_state_result = {
            "present": True,
            "valid": True,
            "state": "ready",
            "message": "hek check passed",
            "allowed_next": ["verifying"],
        }
        wizard._on_project_events([{"type": "onboarding.state"}])
        self.assertTrue(
            _wait(
                lambda: fake.check_calls == 2
                and wizard._agent_phase == "success"
                and wizard.current_step == 2
                and wizard.applied
            )
        )
        self.assertEqual(fake.rollback_calls, 0)
        self.assertFalse(integrating.terminal.running)
        session = factory.created[0]
        self.assertTrue(session.terminated or session.closed)
        wizard.reject()
        self.assertTrue(_wait(lambda: detail._wizard is None))

    def test_onboarding_agent_state_blocked_triggers_rollback_and_reason(self) -> None:
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "blocked-state-gui-repo"
        (root / ".git").mkdir(parents=True)
        workspace = self.service.create_workspace("BlockedState", str(root))
        fake = FakeOnboardingService()
        fake.checks_clean = True
        fake.agent_state_result = {
            "present": True,
            "valid": True,
            "state": "blocked",
            "message": "needs user network permission",
            "allowed_next": ["inspecting", "configuring", "verifying"],
        }
        factory = FakeSessionFactory(initial=b"agent start\r\n")
        window = self._make_window(
            onboarding_service=fake, terminal_session_factory=factory
        )
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        detail.action_bar.onboarding_button.click()
        wizard = detail._wizard
        self.assertTrue(_wait(lambda: wizard.next_button.isEnabled()))
        wizard.next_button.click()
        self.assertTrue(_wait(lambda: wizard.apply_button.isEnabled()))
        with patch(
            "hek_desktop.components.onboarding.wizard.shutil.which",
            return_value="/fake/claude",
        ):
            wizard.apply_button.click()
            self.assertTrue(
                _wait(
                    lambda: wizard.current_step == 2
                    and wizard._agent_phase
                    in ("running", "checking", "rolling_back", "failure")
                )
            )
        # Blocked state fails the integration and rolls back applied changes.
        self.assertTrue(
            _wait(
                lambda: fake.rollback_calls == 1
                and wizard._agent_phase == "failure"
                and wizard.current_step == 2
            )
        )
        integrating = wizard.integrating_step
        self.assertFalse(wizard.applied)
        self.assertIn(
            "needs user network permission",
            integrating.failure_reasons_label.text(),
        )
        self.assertTrue(integrating.retry_button.isVisible())
        self.assertTrue(factory.created[0].terminated or factory.created[0].closed)
        wizard.reject()
        self.assertTrue(_wait(lambda: detail._wizard is None))

    def test_core_check_localization_covers_skills_and_agent_state(self) -> None:
        from hek_desktop.i18n import set_language
        from hek_desktop.services.core_i18n import (
            localize_check_message,
            localize_check_name,
            localize_diagnostic,
        )

        blocked_state = {"code": "onboarding.blocked-state", "project": "repo-a", "state": "legacy"}
        self.assertEqual(
            localize_diagnostic(blocked_state),
            "repo-a: Legacy format (migrate or uninstall it first)",
        )
        self.assertEqual(localize_check_name("skills"), "Engineering skill")
        self.assertEqual(localize_check_name("skill-copies"), "Legacy Skill copies")
        self.assertEqual(localize_check_name("platform-skills"), "OpenSpec platform Skills")
        self.assertEqual(
            localize_check_message("skills", "engineering Skill 2.1.0 hosted by HEK Core (11 files)"),
            "engineering Skill 2.1.0 hosted by HEK Core (11 files)",
        )
        self.assertEqual(
            localize_check_message("skills", "engineering Skill assets missing from Core"),
            "engineering Skill assets missing from Core",
        )
        self.assertEqual(
            localize_check_message("skill-copies", "no legacy engineering Skill copies"),
            "no legacy engineering Skill copies",
        )
        self.assertEqual(
            localize_check_message(
                "platform-skills", "OpenSpec Skills ready in .claude/skills (8 files)"
            ),
            "OpenSpec Skills ready in .claude/skills (8 files)",
        )
        self.assertEqual(
            localize_check_message(
                "agent-onboarding", "agent state ready (valid state machine transitions)"
            ),
            "agent state ready (valid state machine transitions)",
        )
        set_language("zh-CN")
        self.assertEqual(
            localize_diagnostic(blocked_state),
            "repo-a：旧版格式（需先迁移或卸载）",
        )
        self.assertEqual(localize_check_name("skills"), "工程 Skill")
        self.assertEqual(localize_check_name("skill-copies"), "遗留 Skill 副本")
        self.assertEqual(localize_check_name("agent-onboarding"), "Agent 接入状态")
        self.assertEqual(
            localize_check_message("skills", "engineering Skill 2.1.0 hosted by HEK Core (11 files)"),
            "engineering Skill 2.1.0 由 HEK Core 托管（11 个文件）",
        )
        self.assertEqual(
            localize_check_message("skill-copies", "no legacy engineering Skill copies"),
            "无遗留 engineering Skill 副本",
        )
        self.assertEqual(
            localize_check_message(
                "skill-copies", "legacy engineering Skill copies present: .claude/skills/engineering"
            ),
            "存在遗留 engineering Skill 副本：.claude/skills/engineering",
        )
        self.assertEqual(
            localize_check_message(
                "agent-onboarding", "agent state ready (valid state machine transitions)"
            ),
            "Agent 状态 ready（状态机迁移合法）",
        )

    def test_onboarding_rollback_failure_is_reported(self) -> None:
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "rollback-fail-repo"
        (root / ".git").mkdir(parents=True)
        workspace = self.service.create_workspace("RollbackFail", str(root))
        fake = FakeOnboardingService(rollback_status="error")
        factory = FakeSessionFactory(initial=b"agent running\r\n")
        window = self._make_window(
            onboarding_service=fake, terminal_session_factory=factory
        )
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        detail.action_bar.onboarding_button.click()
        wizard = detail._wizard
        self.assertTrue(_wait(lambda: wizard.next_button.isEnabled()))
        wizard.next_button.click()
        self.assertTrue(_wait(lambda: wizard.apply_button.isEnabled()))
        with patch(
            "hek_desktop.components.onboarding.wizard.shutil.which",
            return_value="/fake/claude",
        ):
            wizard.apply_button.click()
            self.assertTrue(
                _wait(
                    lambda: wizard.current_step == 2
                    and wizard._agent_phase == "running"
                )
            )
        wizard.integrating_step.terminal._on_session_ended()
        self.assertTrue(
            _wait(
                lambda: fake.check_calls == 2
                and fake.rollback_calls == 1
                and wizard._agent_phase == "failure"
            )
        )
        integrating = wizard.integrating_step
        self.assertIn(
            "Automatic rollback failed: disk locked",
            integrating.failure_reasons_label.text(),
        )
        self.assertTrue(integrating.retry_button.isVisible())
        self.assertFalse(wizard.applied)
        wizard.reject()
        self.assertTrue(_wait(lambda: detail._wizard is None))

    def test_onboarding_wizard_blocks_detection_and_plan_errors(self) -> None:
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "blocked-repo"
        (root / ".git").mkdir(parents=True)
        workspace = self.service.create_workspace("Blocked", str(root))

        blocked_detect = FakeOnboardingService(
            detect_result={
                "project_root": str(root),
                "state": "blocked",
                "status": "blocked",
                "stacks": {"detected": []},
                "prerequisites": {},
                "recommended_actions": [],
                "diagnostics": [{"level": "blocked", "message": "not a git repository"}],
            }
        )
        window = self._make_window(onboarding_service=blocked_detect)
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        detail.action_bar.onboarding_button.click()
        wizard = detail._wizard
        self.assertTrue(_wait(lambda: wizard.inspect_step._data is not None))
        self.assertFalse(wizard.next_button.isEnabled())
        self.assertTrue(wizard.inspect_step.blocked_label.isVisible())
        self.assertIn("not a git repository", wizard.inspect_step.blocked_label.text().lower())
        wizard.reject()
        self.assertTrue(_wait(lambda: detail._wizard is None))

        blocked_plan = FakeOnboardingService(plan_status="blocked")
        window2 = self._make_window(onboarding_service=blocked_plan)
        window2.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail2 = window2.project_detail_page
        self.assertTrue(_wait(lambda: detail2.state == "ready"))
        detail2.action_bar.onboarding_button.click()
        wizard2 = detail2._wizard
        self.assertTrue(_wait(lambda: wizard2.next_button.isEnabled()))
        wizard2.next_button.click()
        self.assertTrue(_wait(lambda: wizard2.review_step._plan_result is not None))
        self.assertFalse(wizard2.apply_button.isEnabled())
        self.assertTrue(wizard2.review_step.blocked_label.isVisible())
        self.assertIn("blocked", wizard2.review_step.blocked_label.text())
        self.assertIn("not a git repository", wizard2.review_step.errors_label.text().lower())
        wizard2.reject()

    def test_onboarding_service_uses_real_core_engine(self) -> None:
        import shutil
        import subprocess

        if shutil.which("git") is None:
            self.skipTest("git is not available")
        try:
            import hek_core  # noqa: F401
        except ImportError:
            self.skipTest("HEK Core is not available")
        from hek_desktop.services.onboarding_service import OnboardingService

        root = self.tmp_path / "core-repo"
        root.mkdir()
        subprocess.run(["git", "-C", str(root), "init"], capture_output=True, check=False)
        subprocess.run(
            ["git", "-C", str(root), "config", "user.email", "tester@example.com"],
            capture_output=True,
            check=False,
        )
        subprocess.run(
            ["git", "-C", str(root), "config", "user.name", "Tester"],
            capture_output=True,
            check=False,
        )
        (root / "README.md").write_text("# Demo\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(root), "add", "."], capture_output=True, check=False)
        subprocess.run(
            ["git", "-C", str(root), "commit", "-m", "init"], capture_output=True, check=False
        )

        service = OnboardingService()
        detected = service.detect(root)
        self.assertEqual(detected.get("state"), "fresh")
        planned = service.plan(
            root,
            {
                "tier": 2,
                "agent": "claude",
                "workspace_id": "ws-core",
                "unit_id": "core-repo",
                "primary": True,
            },
        )
        self.assertEqual(planned.get("status"), "preview", planned.get("errors"))
        self.assertTrue(planned.get("plan_id"))
        outcome = service.apply(root, str(planned["plan_id"]))
        self.assertEqual(outcome.get("status"), "ok", outcome.get("errors"))
        self.assertTrue((root / ".hek" / "VERSION").is_file())
        # Official kit assets are served from Core instead of copied into .hek/kit.
        self.assertFalse((root / ".hek" / "kit").exists())
        check = service.check(root)
        self.assertIsInstance(check.get("checks"), list)

        # Real Core uninstall plan/apply keeps project facts by default.
        from hek_desktop.services.uninstall_service import UninstallService

        uninstall = UninstallService()
        uninstall_plan = uninstall.plan(root)
        self.assertEqual(uninstall_plan.get("status"), "preview", uninstall_plan.get("errors"))
        self.assertTrue(uninstall_plan.get("plan_id"))
        removed_targets = [item["target"] for item in uninstall_plan.get("removals", [])]
        self.assertIn(".hek/VERSION", removed_targets)
        preserved_targets = [item["target"] for item in uninstall_plan.get("preserved", [])]
        self.assertIn(".hek/project/identity.yaml", preserved_targets)
        uninstall_outcome = uninstall.apply(root, str(uninstall_plan["plan_id"]))
        self.assertEqual(uninstall_outcome.get("status"), "ok", uninstall_outcome.get("errors"))
        self.assertFalse((root / ".hek" / "VERSION").exists())
        self.assertTrue((root / ".hek" / "project" / "identity.yaml").is_file())
        self.assertTrue((root / ".hek" / "state" / "uninstall.json").is_file())

    def test_reonboarding_upgrades_leftover_legacy_identity(self) -> None:
        import subprocess

        from hek_desktop.services.onboarding_service import OnboardingService

        root = self.tmp_path / "legacy-identity-repo"
        root.mkdir()
        subprocess.run(["git", "-C", str(root), "init"], capture_output=True, check=False)
        subprocess.run(
            ["git", "-C", str(root), "config", "user.email", "tester@example.com"],
            capture_output=True,
            check=False,
        )
        subprocess.run(
            ["git", "-C", str(root), "config", "user.name", "Tester"],
            capture_output=True,
            check=False,
        )
        hek_dir = root / ".hek" / "project"
        hek_dir.mkdir(parents=True)
        (hek_dir / "identity.yaml").write_text(
            "schema_version: 1\n"
            "kind: harness-unit\n"
            "workspace_id: ws-old\n"
            "unit_id: legacy-unit\n"
            "unit_kind: library\n"
            "publishes: []\n"
            "consumes: []\n",
            encoding="utf-8",
        )
        (root / "README.md").write_text("# Legacy\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(root), "add", "."], capture_output=True, check=False)
        subprocess.run(
            ["git", "-C", str(root), "commit", "-m", "init"], capture_output=True, check=False
        )

        service = OnboardingService()
        detected = service.detect(root)
        self.assertEqual(detected.get("state"), "partial")
        self.assertEqual(detected.get("legacy_files"), [".hek/project/identity.yaml"])
        planned = service.plan(
            root,
            {
                "tier": 2,
                "agent": "claude",
                "workspace_id": "ws-reonboard",
                "unit_id": "legacy-unit",
                "primary": True,
            },
        )
        self.assertEqual(planned.get("status"), "preview", planned.get("errors"))
        identity_actions = [
            action
            for action in planned.get("plan", {}).get("actions", [])
            if action.get("target") == ".hek/project/identity.yaml"
        ]
        self.assertEqual(len(identity_actions), 1)
        self.assertEqual(identity_actions[0].get("kind"), "sync")
        self.assertIn("v1 -> v2", identity_actions[0].get("reason", ""))
        outcome = service.apply(root, str(planned["plan_id"]))
        self.assertEqual(outcome.get("status"), "ok", outcome.get("errors"))
        identity = (root / ".hek" / "project" / "identity.yaml").read_text(encoding="utf-8")
        self.assertIn("schema_version: 2", identity)
        self.assertIn("ws-reonboard", identity)
        self.assertIn("unit_id: legacy-unit", identity)
        self.assertEqual(service.detect(root).get("state"), "current")

    def test_uninstall_dialog_preview_confirm_apply_and_refresh(self) -> None:
        from hek_desktop.i18n import set_language
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "uninstall-repo"
        (root / ".git").mkdir(parents=True)
        (root / ".hek").mkdir()
        (root / ".hek" / "VERSION").write_text("2.0.0", encoding="utf-8")
        workspace = self.service.create_workspace("Uninstall", str(root))
        fake = FakeUninstallService()
        window = self._make_window(uninstall_service=fake)
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        self.assertTrue(detail.action_bar.uninstall_action.isVisible())
        self.assertFalse(detail.action_bar.onboarding_button.isVisible())

        detail.action_bar.uninstall_action.trigger()
        dialog = detail._uninstall_dialog
        self.assertIsNotNone(dialog)
        self.assertTrue(
            _wait(lambda: dialog.plan_result is not None and not dialog._busy)
        )
        self.assertEqual(fake.keep_args, [True])
        self.assertEqual(dialog.removals_title.text(), "Files to remove (2)")
        self.assertEqual(dialog.preserved_title.text(), "Files to preserve (1)")
        self.assertIn(".hek/VERSION", dialog.removals_list.item(0).text())
        self.assertIn("identity.yaml", dialog.preserved_list.item(0).text())
        self.assertIn("no installation receipt", dialog.warnings_label.text())
        self.assertFalse(dialog.apply_button.isEnabled())
        self.assertEqual(dialog.close_button.text(), "Cancel")

        # Explicit confirmation is required.
        dialog.confirm_check.setChecked(True)
        self.assertTrue(dialog.apply_button.isEnabled())

        # Toggling "keep project facts" regenerates the preview plan.
        dialog.keep_facts_check.setChecked(False)
        self.assertTrue(
            _wait(lambda: len(fake.keep_args) == 2 and not dialog._busy and dialog._plan_result is not None)
        )
        self.assertEqual(fake.keep_args[-1], False)
        self.assertEqual(dialog.removals_title.text(), "Files to remove (3)")
        self.assertTrue(dialog.apply_button.isEnabled())
        dialog.keep_facts_check.setChecked(True)
        self.assertTrue(
            _wait(lambda: len(fake.keep_args) == 3 and not dialog._busy and dialog._plan_result is not None)
        )
        self.assertEqual(dialog.removals_title.text(), "Files to remove (2)")

        dialog.apply_button.click()
        self.assertTrue(_wait(lambda: dialog.applied))
        self.assertIn(("apply", str(root.resolve()), "uninstall-plan-1"), fake.calls)
        self.assertEqual(dialog.result_title.text(), "HEK has been uninstalled")
        self.assertIn("Removed 2 file(s), preserved 1 file(s).", dialog.result_summary.text())
        self.assertTrue(dialog.pruned_label.isVisible())
        self.assertIn(".hek/state/uninstall.json", dialog.receipt_label.text())
        self.assertFalse(dialog.apply_button.isVisible())
        self.assertEqual(dialog.close_button.text(), "Close")

        set_language("zh-CN")
        self.assertEqual(dialog.result_title.text(), "HEK 已卸载")
        self.assertEqual(dialog.close_button.text(), "关闭")
        set_language("en")
        dialog.close_button.click()

        # Page reloads after uninstall: project is uninitialized again.
        self.assertTrue(
            _wait(
                lambda: detail.state == "ready"
                and detail.hek_value.text() == "Not initialized"
                and detail.action_bar.onboarding_button.isVisible()
                and not detail.action_bar.uninstall_action.isVisible()
            )
        )

    def test_uninstall_dialog_blocks_blocked_plan_and_apply_error(self) -> None:
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "uninstall-blocked"
        (root / ".git").mkdir(parents=True)
        (root / ".hek").mkdir()
        (root / ".hek" / "VERSION").write_text("2.0.0", encoding="utf-8")
        workspace = self.service.create_workspace("UninstallBlocked", str(root))

        blocked = FakeUninstallService(plan_status="blocked")
        window = self._make_window(uninstall_service=blocked)
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        detail.action_bar.uninstall_action.trigger()
        dialog = detail._uninstall_dialog
        self.assertTrue(_wait(lambda: dialog.plan_result is not None and not dialog._busy))
        dialog.confirm_check.setChecked(True)
        self.assertFalse(dialog.apply_button.isEnabled())
        self.assertTrue(dialog.blocked_label.isVisible())
        self.assertIn("blocked", dialog.blocked_label.text().lower())
        self.assertIn("not a Git repository", dialog.blocked_label.text())
        dialog.reject()
        self.assertTrue(_wait(lambda: detail._uninstall_dialog is None))

        failing = FakeUninstallService(apply_status="error")
        window2 = self._make_window(uninstall_service=failing)
        window2.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail2 = window2.project_detail_page
        self.assertTrue(_wait(lambda: detail2.state == "ready"))
        detail2.action_bar.uninstall_action.trigger()
        dialog2 = detail2._uninstall_dialog
        self.assertTrue(_wait(lambda: dialog2.plan_result is not None and not dialog2._busy))
        dialog2.confirm_check.setChecked(True)
        dialog2.apply_button.click()
        self.assertTrue(
            _wait(lambda: not dialog2._busy and dialog2.error_label.isVisible())
        )
        self.assertIn("Uninstall failed", dialog2.error_label.text())
        self.assertIn("permission denied", dialog2.error_label.text())
        self.assertEqual(dialog2.stack.currentIndex(), 1)
        self.assertTrue(detail2.action_bar.uninstall_action.isVisible())
        dialog2.reject()
        self.assertTrue(_wait(lambda: detail2._uninstall_dialog is None))

    def test_hek_status_tag_shows_up_to_date_and_localizes(self) -> None:
        from hek_desktop.i18n import set_language
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "hek-status-current"
        (root / ".git").mkdir(parents=True)
        (root / ".hek").mkdir()
        (root / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        workspace = self.service.create_workspace("StatusCurrent", str(root))
        fake = FakeUpgradeService(current="2.0.0", upgrade_available_flag=False)
        window = self._make_window(upgrade_service=fake)
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        self.assertEqual(detail.hek_value.text(), "HEK 2.0.0")
        self.assertTrue(detail.hek_tag.isVisible())
        self.assertEqual(detail.hek_tag.text(), "Up to date")
        self.assertEqual(detail.hek_tag.property("statusTagTone"), "success")
        self.assertIn("2.0.0", detail.hek_tag.toolTip())
        self.assertIn(detail.hek_value.property("chipTone"), ("", None))
        self.assertFalse(detail.action_bar.upgrade_action.isVisible())

        set_language("zh-CN")
        self.assertEqual(detail.hek_tag.text(), "已是最新")
        self.assertEqual(detail.hek_value.text(), "HEK 2.0.0")
        set_language("en")

        # Uninitialized project: plain status text, no update tag.
        fresh = self.tmp_path / "hek-status-fresh"
        (fresh / ".git").mkdir(parents=True)
        workspace2 = self.service.create_workspace("StatusFresh", str(fresh))
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace2.workspace_id,
            project_path=str(fresh),
        )
        self.assertTrue(
            _wait(
                lambda: detail.state == "ready"
                and detail.hek_value.text() == "Not initialized"
            )
        )
        self.assertFalse(detail.hek_tag.isVisible())
        self.assertEqual(detail.hek_tag.text(), "")
        self.assertIn(detail.hek_value.property("chipTone"), ("", None))

    def test_upgrade_and_reinstall_flow(self) -> None:
        from hek_desktop.i18n import set_language
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "upgrade-ui-repo"
        (root / ".git").mkdir(parents=True)
        (root / ".hek").mkdir()
        (root / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        workspace = self.service.create_workspace("UpgradeUI", str(root))
        fake = FakeUpgradeService(current="2.0.2", upgrade_available_flag=True)
        factory = FakeSessionFactory(initial=b"agent ready\r\n")
        window = self._make_window(
            upgrade_service=fake, terminal_session_factory=factory
        )
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        self.assertEqual(detail.hek_value.text(), "HEK 2.0.0")
        # HEK status shows the update hint as an unfilled outline tag, while
        # the status value itself carries no chip background.
        self.assertTrue(detail.hek_tag.isVisible())
        self.assertEqual(detail.hek_tag.text(), "Update available · 2.0.2")
        self.assertEqual(detail.hek_tag.property("statusTagTone"), "warning")
        self.assertIn("2.0.0", detail.hek_tag.toolTip())
        self.assertIn("2.0.2", detail.hek_tag.toolTip())
        self.assertIn(detail.hek_value.property("chipTone"), ("", None))
        self.assertTrue(detail.action_bar.upgrade_action.isVisible())
        self.assertEqual(detail.action_bar.upgrade_action.text(), "Upgrade 2.0.2")
        self.assertTrue(detail.action_bar.manage_button.isVisible())
        self.assertEqual(detail.action_bar.manage_button.font().pixelSize(), 13)
        self.assertIn("2.0.0", detail.action_bar.upgrade_action.toolTip())
        self.assertIn("2.0.2", detail.action_bar.upgrade_action.toolTip())
        self.assertTrue(detail.action_bar.reinstall_action.isVisible())
        self.assertTrue(detail.action_bar.uninstall_action.isVisible())
        self.assertFalse(detail.action_bar.onboarding_button.isVisible())

        # Manage HEK is a real popup menu: clicking the button opens it with
        # visible, themed actions (QMenu styling is part of the app QSS).
        from PySide6.QtCore import Qt as QtCoreQt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication as QtApplication

        self.assertIn("QMenu", QtApplication.instance().styleSheet())
        self.assertIn("statusTag", QtApplication.instance().styleSheet())
        menu = detail.action_bar.manage_menu
        # Let the offscreen window finish exposing before synthesizing clicks.
        self._pump(0.2)
        QTest.mouseClick(
            detail.action_bar.manage_button, QtCoreQt.MouseButton.LeftButton
        )
        self.assertTrue(_wait(lambda: menu.isVisible()))
        self.assertGreater(menu.actionGeometry(detail.action_bar.reinstall_action).height(), 0)
        self.assertGreater(menu.actionGeometry(detail.action_bar.uninstall_action).height(), 0)
        menu.close()
        self.assertTrue(_wait(lambda: not menu.isVisible()))

        # Upgrade: preview requires confirmation, then applies and reports result.
        detail.action_bar.upgrade_action.trigger()
        dialog = detail._upgrade_dialog
        self.assertIsNotNone(dialog)
        self.assertTrue(_wait(lambda: dialog.plan_result is not None and not dialog._busy))
        self.assertEqual(dialog.windowTitle(), "Upgrade HEK")
        self.assertEqual(dialog.version_label.text(), "HEK 2.0.0 → 2.0.2")
        self.assertEqual(dialog.actions_title.text(), "Planned changes (2)")
        self.assertIn(".hek/VERSION", dialog.actions_list.item(0).text())
        self.assertIn("project facts preserved", dialog.warnings_label.text())
        self.assertFalse(dialog.apply_button.isEnabled())
        dialog.confirm_check.setChecked(True)
        self.assertTrue(dialog.apply_button.isEnabled())

        # Applying automatically launches the guided verification agent inline.
        with patch(
            "hek_desktop.components.upgrade.dialog.shutil.which",
            return_value="/fake/claude",
        ):
            dialog.apply_button.click()
            self.assertTrue(
                _wait(
                    lambda: dialog.applied
                    and dialog.agent_phase == "running"
                    and len(factory.created) == 1
                )
            )
        self.assertEqual(dialog.stack.currentIndex(), 3)
        self.assertTrue(dialog.terminal_panel.terminal.isVisible())
        self.assertEqual(dialog.agent_status_label.text(), "Agent is verifying the HEK update…")
        self.assertEqual(fake.handoff_calls[0]["mode"], "upgrade")
        self.assertEqual(fake.handoff_calls[0]["previous_version"], "2.0.0")
        self.assertEqual(factory.created[0].argv[0], "claude")
        self.assertIn("Verify HEK upgrade from 2.0.0", factory.created[0].argv[1])
        self.assertEqual(dialog.terminal_panel.title_label.text(), "Claude Code · upgrade-ui-repo")

        dialog.terminal_panel.terminal._on_session_ended()
        self.assertTrue(
            _wait(
                lambda: fake.check_calls == 1
                and dialog.stack.currentIndex() == 2
                and dialog.result_title.text() == "HEK upgrade completed"
            )
        )
        self.assertIn("HEK is now at version 2.0.2.", dialog.result_summary.text())
        self.assertIn(".hek/state/receipts/upgrade.json", dialog.receipt_label.text())
        self.assertEqual(dialog.close_button.text(), "Close")
        # Terminal logs remain visible on the result page after completion.
        self.assertTrue(dialog.result_terminal_host.isVisible())
        self.assertTrue(dialog.result_terminal_title.isVisible())
        self.assertEqual(dialog.result_terminal_title.text(), "Agent logs")
        self.assertTrue(dialog.terminal_panel.isVisible())
        self.assertIn("agent ready", dialog.terminal_panel.terminal.screen_text())
        self.assertTrue(dialog.terminal_panel.expand_button.isVisible())
        set_language("zh-CN")
        self.assertEqual(dialog.result_title.text(), "HEK 升级完成")
        self.assertEqual(dialog.result_terminal_title.text(), "Agent 运行日志")
        self.assertEqual(dialog.close_button.text(), "关闭")
        set_language("en")
        dialog.close_button.click()
        self.assertTrue(
            _wait(
                lambda: detail._upgrade_dialog is None
                and detail.state == "ready"
                and detail.hek_value.text() == "HEK 2.0.2"
            )
        )
        self.assertFalse(detail.action_bar.upgrade_action.isVisible())
        self.assertTrue(detail.action_bar.reinstall_action.isVisible())

        # Reinstall uses the same component in reinstall mode with agent guidance.
        detail.action_bar.reinstall_action.trigger()
        dialog2 = detail._upgrade_dialog
        self.assertIsNotNone(dialog2)
        self.assertTrue(_wait(lambda: dialog2.plan_result is not None and not dialog2._busy))
        self.assertEqual(dialog2.windowTitle(), "Reinstall HEK")
        self.assertEqual(dialog2.version_label.text(), "HEK 2.0.2 (reapply current version)")
        dialog2.confirm_check.setChecked(True)
        with patch(
            "hek_desktop.components.upgrade.dialog.shutil.which",
            return_value="/fake/claude",
        ):
            dialog2.apply_button.click()
            self.assertTrue(
                _wait(
                    lambda: dialog2.agent_phase == "running"
                    and len(factory.created) == 2
                )
            )
        self.assertEqual(fake.handoff_calls[-1]["mode"], "reinstall")
        dialog2.terminal_panel.terminal._on_session_ended()
        self.assertTrue(
            _wait(
                lambda: fake.check_calls == 2
                and dialog2.stack.currentIndex() == 2
                and dialog2.result_title.text() == "HEK reinstall completed"
            )
        )
        dialog2.close_button.click()
        self.assertTrue(_wait(lambda: detail._upgrade_dialog is None and detail.state == "ready"))
        self.assertIn(("plan", str(root.resolve()), "upgrade"), fake.calls)
        self.assertIn(("apply", str(root.resolve()), "upgrade-plan-1"), fake.calls)
        self.assertIn(("plan", str(root.resolve()), "reinstall"), fake.calls)
        self.assertIn(("apply", str(root.resolve()), "reinstall-plan-1"), fake.calls)

    def test_upgrade_dialog_blocked_and_apply_error(self) -> None:
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "upgrade-blocked-repo"
        (root / ".git").mkdir(parents=True)
        (root / ".hek").mkdir()
        (root / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        workspace = self.service.create_workspace("UpgradeBlocked", str(root))

        blocked = FakeUpgradeService(plan_status="blocked")
        window = self._make_window(upgrade_service=blocked)
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        detail.action_bar.upgrade_action.trigger()
        dialog = detail._upgrade_dialog
        self.assertTrue(_wait(lambda: dialog.plan_result is not None and not dialog._busy))
        dialog.confirm_check.setChecked(True)
        self.assertFalse(dialog.apply_button.isEnabled())
        self.assertTrue(dialog.blocked_label.isVisible())
        self.assertIn("cannot upgrade", dialog.blocked_label.text())
        dialog.reject()
        self.assertTrue(_wait(lambda: detail._upgrade_dialog is None))

        failing = FakeUpgradeService(apply_status="error")
        window2 = self._make_window(upgrade_service=failing)
        window2.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail2 = window2.project_detail_page
        self.assertTrue(_wait(lambda: detail2.state == "ready"))
        detail2.action_bar.reinstall_action.trigger()
        dialog2 = detail2._upgrade_dialog
        self.assertTrue(_wait(lambda: dialog2.plan_result is not None and not dialog2._busy))
        dialog2.confirm_check.setChecked(True)
        dialog2.apply_button.click()
        self.assertTrue(_wait(lambda: not dialog2._busy and dialog2.error_label.isVisible()))
        self.assertIn("Apply failed", dialog2.error_label.text())
        self.assertIn("disk full", dialog2.error_label.text())
        self.assertEqual(dialog2.stack.currentIndex(), 1)
        dialog2.reject()
        self.assertTrue(_wait(lambda: detail2._upgrade_dialog is None))

    def test_upgrade_agent_verification_failure_shows_reasons_and_retry(self) -> None:
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "upgrade-agent-retry"
        (root / ".git").mkdir(parents=True)
        (root / ".hek").mkdir()
        (root / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        workspace = self.service.create_workspace("UpgradeRetry", str(root))
        fake = FakeUpgradeService(current="2.0.2", checks_clean=False)
        factory = FakeSessionFactory(initial=b"agent output\r\n")
        window = self._make_window(
            upgrade_service=fake, terminal_session_factory=factory
        )
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        detail.action_bar.upgrade_action.trigger()
        dialog = detail._upgrade_dialog
        self.assertTrue(_wait(lambda: dialog.plan_result is not None and not dialog._busy))
        dialog.confirm_check.setChecked(True)
        with patch(
            "hek_desktop.components.upgrade.dialog.shutil.which",
            return_value="/fake/claude",
        ):
            dialog.apply_button.click()
            self.assertTrue(
                _wait(
                    lambda: dialog.agent_phase == "running"
                    and len(factory.created) == 1
                )
            )
        dialog.terminal_panel.terminal._on_session_ended()
        self.assertTrue(
            _wait(
                lambda: fake.check_calls == 1 and dialog.agent_phase == "failure"
            )
        )
        self.assertTrue(dialog.agent_failure_label.isVisible())
        self.assertIn("Placeholders", dialog.agent_failure_label.text())
        self.assertIn("{{project_name}}", dialog.agent_failure_label.text())
        self.assertTrue(dialog.retry_button.isVisible())
        self.assertEqual(
            dialog.agent_status_label.text(),
            "HEK update verification failed. Review the reasons and retry.",
        )

        fake.checks_clean = True
        with patch(
            "hek_desktop.components.upgrade.dialog.shutil.which",
            return_value="/fake/claude",
        ):
            dialog.retry_button.click()
            self.assertTrue(
                _wait(
                    lambda: len(factory.created) == 2 and dialog.agent_phase == "running"
                )
            )
        self.assertIn("Placeholders", factory.created[1].argv[1])
        self.assertEqual(fake.handoff_calls[-1]["reasons"], [
            "Placeholders: 1 placeholder",
            "{{project_name}}",
        ])
        self.assertFalse(dialog.retry_button.isVisible())
        dialog.terminal_panel.terminal._on_session_ended()
        self.assertTrue(
            _wait(
                lambda: fake.check_calls == 2
                and dialog.stack.currentIndex() == 2
                and dialog.result_title.text() == "HEK upgrade completed"
            )
        )
        dialog.close_button.click()
        self.assertTrue(_wait(lambda: detail._upgrade_dialog is None and detail.state == "ready"))

    def test_upgrade_opencode_turn_headers_do_not_trigger_early_exit(self) -> None:
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "upgrade-opencode-headers"
        (root / ".git").mkdir(parents=True)
        (root / ".hek").mkdir()
        (root / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        workspace = self.service.create_workspace("UpgradeOpenCode", str(root))
        fake = FakeUpgradeService(current="2.0.2", checks_clean=True)
        factory = FakeSessionFactory(initial=b"agent start\r\n")
        window = self._make_window(
            upgrade_service=fake, terminal_session_factory=factory
        )
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        detail.action_bar.upgrade_action.trigger()
        dialog = detail._upgrade_dialog
        self.assertTrue(_wait(lambda: dialog.plan_result is not None and not dialog._busy))
        dialog.confirm_check.setChecked(True)
        with patch(
            "hek_desktop.components.upgrade.dialog.shutil.which",
            return_value="/fake/opencode",
        ):
            dialog.apply_button.click()
            self.assertTrue(
                _wait(
                    lambda: dialog.agent_phase == "running"
                    and len(factory.created) == 1
                )
            )
        session = factory.created[0]
        session.push(
            "> build · deepseek-v4.1-flash\r\n"
            "I'll start by reading the upgrade snapshot.\r\n"
            "⚙ execute {\"code\":\"...\"}\r\n"
            "? for shortcuts\r\n"
        )
        self._pump(1.8)
        self.assertEqual(fake.check_calls, 0)
        self.assertEqual(dialog.agent_phase, "running")
        self.assertTrue(dialog.terminal_panel.terminal.running)
        self.assertFalse(session.terminated or session.closed)

        session.push(
            "\x1b[2J\x1b[H已完成 HEK 升级后的验证。\r\n## 变更文件\r\n- .hek/VERSION\r\n"
        )
        session.close()
        self.assertTrue(
            _wait(
                lambda: fake.check_calls == 1
                and dialog.stack.currentIndex() == 2
                and dialog.result_title.text() == "HEK upgrade completed"
            )
        )
        self.assertIn("## 变更文件", dialog.terminal_panel.terminal.screen_text())
        dialog.close_button.click()
        self.assertTrue(_wait(lambda: detail._upgrade_dialog is None))

    def test_upgrade_idle_check_waits_for_streaming_output_before_stopping(self) -> None:
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "upgrade-idle-streaming"
        (root / ".git").mkdir(parents=True)
        (root / ".hek").mkdir()
        (root / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        workspace = self.service.create_workspace("UpgradeStream", str(root))
        fake = FakeUpgradeService(current="2.0.2", checks_clean=True)
        factory = FakeSessionFactory(initial=b"agent start\r\n")
        window = self._make_window(
            upgrade_service=fake, terminal_session_factory=factory
        )
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        detail.action_bar.upgrade_action.trigger()
        dialog = detail._upgrade_dialog
        self.assertTrue(_wait(lambda: dialog.plan_result is not None and not dialog._busy))
        dialog.confirm_check.setChecked(True)
        with patch(
            "hek_desktop.components.upgrade.dialog.shutil.which",
            return_value="/fake/claude",
        ):
            dialog.apply_button.click()
            self.assertTrue(
                _wait(
                    lambda: dialog.agent_phase == "running"
                    and len(factory.created) == 1
                )
            )
        session = factory.created[0]
        session.push("最终结果第一部分\r\n>\r\n  ? for shortcuts\r\n")
        self.assertTrue(
            _wait(lambda: fake.check_calls == 1 and dialog.agent_phase == "finishing")
        )
        session.push("最终结果第二部分\r\n")
        self.assertTrue(dialog.terminal_panel.terminal.running)
        self.assertTrue(
            _wait(
                lambda: dialog.stack.currentIndex() == 2
                and dialog.result_title.text() == "HEK upgrade completed"
            )
        )
        screen = dialog.terminal_panel.terminal.screen_text()
        self.assertIn("最终结果第一部分", screen)
        self.assertIn("最终结果第二部分", screen)
        dialog.close_button.click()
        self.assertTrue(_wait(lambda: detail._upgrade_dialog is None))

    def test_upgrade_idle_prompt_with_failing_check_keeps_terminal_alive(self) -> None:
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "upgrade-idle-incomplete"
        (root / ".git").mkdir(parents=True)
        (root / ".hek").mkdir()
        (root / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        workspace = self.service.create_workspace("UpgradeIdle", str(root))
        fake = FakeUpgradeService(current="2.0.2", checks_clean=False)
        factory = FakeSessionFactory(initial=b"agent start\r\n")
        window = self._make_window(
            upgrade_service=fake, terminal_session_factory=factory
        )
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        detail.action_bar.upgrade_action.trigger()
        dialog = detail._upgrade_dialog
        self.assertTrue(_wait(lambda: dialog.plan_result is not None and not dialog._busy))
        dialog.confirm_check.setChecked(True)
        with patch(
            "hek_desktop.components.upgrade.dialog.shutil.which",
            return_value="/fake/claude",
        ):
            dialog.apply_button.click()
            self.assertTrue(
                _wait(
                    lambda: dialog.agent_phase == "running"
                    and len(factory.created) == 1
                )
            )
        session = factory.created[0]
        session.push(">\r\n  ? for shortcuts\r\n")
        self.assertTrue(
            _wait(
                lambda: fake.check_calls == 1
                and dialog.agent_phase == "incomplete"
            )
        )
        self.assertTrue(dialog.terminal_panel.terminal.running)
        self.assertFalse(session.terminated or session.closed)
        self.assertEqual(
            dialog.agent_status_label.text(),
            "Agent has not finished verifying the HEK update yet. "
            "Continue in the terminal or wait for it to complete.",
        )
        self.assertTrue(dialog.agent_failure_label.isVisible())
        self.assertIn("{{project_name}}", dialog.agent_failure_label.text())
        self.assertFalse(dialog.retry_button.isVisible())

        fake.checks_clean = True
        session.push("\x1b[2J\x1b[HWorking...\r\n")
        self.assertTrue(_wait(lambda: dialog.agent_phase == "running"))
        session.push("● Done.\r\n>\r\n  ⏵⏵ accept edits on (shift+tab to cycle)\r\n")
        self.assertTrue(
            _wait(
                lambda: fake.check_calls == 2
                and dialog.stack.currentIndex() == 2
                and dialog.result_title.text() == "HEK upgrade completed"
            )
        )
        dialog.close_button.click()
        self.assertTrue(_wait(lambda: detail._upgrade_dialog is None))

    def test_upgrade_state_machine_ready_completes_verification(self) -> None:
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "upgrade-state-binding"
        (root / ".git").mkdir(parents=True)
        (root / ".hek").mkdir()
        (root / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        workspace = self.service.create_workspace("UpgradeState", str(root))
        fake = FakeUpgradeService(current="2.0.2")
        fake.agent_state_result = {
            "present": True,
            "valid": True,
            "state": "verifying",
            "message": "after apply",
            "allowed_next": ["ready", "configuring", "inspecting", "blocked", "failed"],
        }
        factory = FakeSessionFactory(initial=b"agent start\r\n")
        window = self._make_window(
            upgrade_service=fake, terminal_session_factory=factory
        )
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        detail.action_bar.upgrade_action.trigger()
        dialog = detail._upgrade_dialog
        self.assertTrue(_wait(lambda: dialog.plan_result is not None and not dialog._busy))
        dialog.confirm_check.setChecked(True)
        with patch(
            "hek_desktop.components.upgrade.dialog.shutil.which",
            return_value="/fake/claude",
        ):
            dialog.apply_button.click()
            self.assertTrue(
                _wait(
                    lambda: dialog.agent_phase == "running"
                    and len(factory.created) == 1
                )
            )
        session = factory.created[0]
        # With a state-machine record present, idle screen text must not
        # trigger verification; the agent drives completion through `ready`.
        session.push(
            "● Done.\r\n>\r\n  ⏵⏵ accept edits on (shift+tab to cycle)\r\n"
        )
        self._pump(1.8)
        self.assertEqual(fake.check_calls, 0)
        self.assertEqual(dialog.agent_phase, "running")
        self.assertTrue(dialog.terminal_panel.terminal.running)
        self.assertFalse(session.terminated or session.closed)

        fake.agent_state_result = {
            "present": True,
            "valid": True,
            "state": "ready",
            "message": "hek check passed",
            "allowed_next": ["verifying"],
        }
        dialog._on_project_events([{"type": "onboarding.state"}])
        self.assertTrue(
            _wait(
                lambda: fake.check_calls == 1
                and dialog.stack.currentIndex() == 2
                and dialog.result_title.text() == "HEK upgrade completed"
            )
        )
        dialog.close_button.click()
        self.assertTrue(_wait(lambda: detail._upgrade_dialog is None))

    def test_upgrade_verified_waits_for_agent_to_finish_turn(self) -> None:
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "upgrade-finishing-turn"
        (root / ".git").mkdir(parents=True)
        (root / ".hek").mkdir()
        (root / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        workspace = self.service.create_workspace("UpgradeFinishing", str(root))
        fake = FakeUpgradeService(current="2.0.2")
        fake.agent_state_result = {
            "present": True,
            "valid": True,
            "state": "verifying",
            "message": "after apply",
            "allowed_next": ["ready", "configuring", "inspecting", "blocked", "failed"],
        }
        factory = FakeSessionFactory(initial=b"agent start\r\n")
        window = self._make_window(
            upgrade_service=fake, terminal_session_factory=factory
        )
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        detail.action_bar.upgrade_action.trigger()
        dialog = detail._upgrade_dialog
        self.assertTrue(_wait(lambda: dialog.plan_result is not None and not dialog._busy))
        dialog.confirm_check.setChecked(True)
        with patch(
            "hek_desktop.components.upgrade.dialog.shutil.which",
            return_value="/fake/claude",
        ):
            dialog.apply_button.click()
            self.assertTrue(
                _wait(
                    lambda: dialog.agent_phase == "running"
                    and len(factory.created) == 1
                )
            )
        session = factory.created[0]
        fake.agent_state_result = {
            "present": True,
            "valid": True,
            "state": "ready",
            "message": "hek check passed",
            "allowed_next": ["verifying"],
        }
        dialog._on_project_events([{"type": "onboarding.state"}])
        self.assertTrue(
            _wait(
                lambda: fake.check_calls == 1
                and dialog.agent_phase == "finishing"
            )
        )
        self.assertEqual(dialog.stack.currentIndex(), 3)
        self.assertEqual(
            dialog.agent_status_label.text(),
            "HEK update verified. Waiting for the agent to finish…",
        )
        session.push("● Running final checks… (esc to interrupt)\r\n")
        self._pump(1.5)
        self.assertEqual(dialog.agent_phase, "finishing")
        self.assertEqual(dialog.stack.currentIndex(), 3)
        self.assertTrue(dialog.terminal_panel.terminal.running)
        self.assertFalse(session.terminated or session.closed)

        session.push(
            "\x1b[2J\x1b[H● Summary: all done.\r\n"
            ">\r\n"
            "  ⏵⏵ accept edits on (shift+tab to cycle)\r\n"
        )
        self.assertTrue(
            _wait(
                lambda: fake.check_calls == 1
                and dialog.stack.currentIndex() == 2
                and dialog.result_title.text() == "HEK upgrade completed"
            )
        )
        self.assertFalse(dialog.terminal_panel.terminal.running)
        self.assertTrue(session.terminated or session.closed)
        dialog.close_button.click()
        self.assertTrue(_wait(lambda: detail._upgrade_dialog is None))


    # ── requirement lifecycle hub (workspace overview scope) ──────────────
    def _open_lifecycle_section(self, lifecycle: FakeLifecycleService, name: str = "lifecycle-ui"):
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / name
        (root / ".git").mkdir(parents=True)
        (root / ".hek").mkdir()
        (root / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        workspace = self.service.create_workspace("LifeUI", str(root))
        window = self._make_window(lifecycle_service=lifecycle)
        window.navigator.go(
            PageKey.WORKSPACE_OVERVIEW,
            workspace_id=workspace.workspace_id,
        )
        detail = window.workspace_overview_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        self.assertTrue(detail.lifecycle_card.isVisible())
        self.assertTrue(
            _wait(lambda: detail._lifecycle_controller.state == "ready")
        )
        return root, window, detail

    def _open_requirement_detail(self, window, overview, requirement_id: str):
        from hek_desktop.navigation import PageKey

        view = overview.lifecycle_view
        view.select_requirement(requirement_id)
        item = view.change_list.currentItem()
        self.assertIsNotNone(item)
        view.change_list.itemClicked.emit(item)
        self.assertTrue(
            _wait(lambda: window.navigator.current == PageKey.REQUIREMENT_DETAIL)
        )
        page = window.requirement_detail_page
        self.assertTrue(
            _wait(
                lambda: page.state == "ready"
                and page._controller.state == "ready"
            )
        )
        return page

    def test_requirement_overview_opens_detail_page_separately(self) -> None:
        from hek_desktop.navigation import PageKey

        fake = FakeLifecycleService()
        fake.requirements = [_fake_requirement("feature-a", local=True)]
        root, window, overview = self._open_lifecycle_section(fake, "requirement-open-detail")
        view = overview.lifecycle_view
        self.assertFalse(hasattr(view, "validate_button"))
        self.assertFalse(hasattr(view, "detail_title_label"))
        page = self._open_requirement_detail(window, overview, "feature-a")
        self.assertEqual(page.workspace_id, overview.workspace_id)
        self.assertEqual(page.requirement_id, "feature-a")
        self.assertEqual(page.detail_view.current_requirement_id(), "feature-a")
        self.assertTrue(page.back_button.isVisible())
        page.back_button.click()
        self.assertTrue(
            _wait(
                lambda: window.navigator.current == PageKey.WORKSPACE_OVERVIEW
                and overview.state == "ready"
            )
        )

    def test_project_lifecycle_renders_changes_and_retranslates(self) -> None:
        from hek_desktop.i18n import set_language
        from hek_desktop.navigation import PageKey

        fake = FakeLifecycleService()
        fake.requirements = [_fake_requirement("feature-a", local=True)]
        root, window, detail = self._open_lifecycle_section(fake)
        self.assertEqual(window.navigator.current, PageKey.WORKSPACE_OVERVIEW)
        self.assertEqual(detail.lifecycle_title_label.text(), "Requirement overview")
        self.assertIn("detail workspace", detail.lifecycle_hint_label.text())
        view = detail.lifecycle_view
        self.assertEqual(view.filter_button.text(), "Show all requirements")
        self.assertEqual(view.summary_label.text(), "Active changes (1)")
        self.assertEqual(view.change_list.count(), 1)
        self.assertTrue(view.change_list.item(0).isSelected())
        self.assertIn("feature-a", view.change_list.item(0).text())
        self.assertIn("EXECUTE", view.change_list.item(0).text())
        self.assertIn("1/2", view.change_list.item(0).text())
        from hek_desktop.ui.style import build_app_qss

        qss = build_app_qss()
        self.assertIn("QListWidget#lifecycleChangeList::item:selected", qss)
        self.assertIn("QListWidget#lifecycleChangeList::item {", qss)

        page = self._open_requirement_detail(window, detail, "feature-a")
        detail_view = page.detail_view
        self.assertEqual(detail_view.detail_title_label.text(), "feature-a · next: EXECUTE")
        self.assertIn("proposal", detail_view.artifacts_label.text())
        self.assertIn("1/2", detail_view.tasks_label.text())
        self.assertIn("Governance: valid", detail_view.governance_label.text())
        self.assertIn("Approval (design): pending", detail_view.approval_label.text())
        self.assertEqual(detail_view.phases_list.count(), 7)
        self.assertIn("EXECUTE · blocked", detail_view.phases_list.item(3).text())
        self.assertTrue(detail_view.validate_button.isEnabled())
        self.assertTrue(detail_view.archive_button.isEnabled())
        self.assertTrue(detail_view.approve_button.isEnabled())

        set_language("zh-CN")
        self.assertEqual(page.title_label.text(), "需求详情")
        self.assertEqual(detail_view.detail_title_label.text(), "feature-a · 下一阶段：EXECUTE")
        page.back_button.click()
        self.assertTrue(
            _wait(
                lambda: window.navigator.current == PageKey.WORKSPACE_OVERVIEW
                and detail.state == "ready"
                and detail._lifecycle_controller.state == "ready"
            )
        )
        self.assertEqual(detail.lifecycle_title_label.text(), "需求概况")
        self.assertIn("需求详情工作区", detail.lifecycle_hint_label.text())
        self.assertEqual(view.summary_label.text(), "进行中的变更（1）")
        self.assertEqual(view.filter_button.text(), "显示全部需求")
        self.assertEqual(view.refresh_button.text(), "刷新")
        self.assertIn("feature-a", view.change_list.item(0).text())
        self.assertIn("下一阶段", view.change_list.item(0).text())
        overview_calls = [
            call for call in fake.calls if call[0] == "requirement_overview"
        ]
        self.assertGreaterEqual(len(overview_calls), 1)
        self.assertEqual(overview_calls[0], ("requirement_overview", str(root.resolve())))

    def test_project_lifecycle_validate_and_gates_operations(self) -> None:
        fake = FakeLifecycleService()
        fake.requirements = [_fake_requirement("feature-a", local=True)]
        root, window, overview = self._open_lifecycle_section(fake, "lifecycle-ops")
        page = self._open_requirement_detail(window, overview, "feature-a")
        controller = page._controller
        view = page.detail_view

        view.validate_button.click()
        self.assertTrue(
            _wait(
                lambda: ("validate_requirement", str(root.resolve()), "feature-a")
                in fake.calls
            )
        )
        self.assertTrue(
            _wait(lambda: "passed strict validation" in view.result_label.text())
        )
        self.assertTrue(_wait(lambda: controller.state == "ready"))

        fake.validate_status = "blocked"
        view.validate_button.click()
        self.assertTrue(
            _wait(lambda: "web: validation failed" in view.result_label.text())
        )
        self.assertTrue(_wait(lambda: controller.state == "ready"))

        view.review_gates_button.click()
        self.assertTrue(
            _wait(
                lambda: (
                    "run_requirement_gates",
                    str(root.resolve()),
                    "feature-a",
                    "review",
                )
                in fake.calls
            )
        )
        self.assertTrue(_wait(lambda: "review gates passed" in view.result_label.text()))
        self.assertTrue(_wait(lambda: controller.state == "ready"))

        fake.gates_status = "blocked"
        view.review_gates_button.click()
        self.assertTrue(
            _wait(lambda: "web: hard gate failed" in view.result_label.text())
        )
        self.assertTrue(_wait(lambda: controller.state == "ready"))

    def test_project_lifecycle_create_and_archive_dialogs(self) -> None:
        from hek_desktop.navigation import PageKey

        fake = FakeLifecycleService()
        fake.requirements = [_fake_requirement("feature-a", local=True)]
        root, window, detail = self._open_lifecycle_section(fake, "lifecycle-dialogs")
        controller = detail._lifecycle_controller
        view = detail.lifecycle_view

        view.create_button.click()
        self.assertTrue(
            _wait(lambda: window.navigator.current == PageKey.REQUIREMENT_CREATE)
        )
        create_page = window.requirement_create_page
        self.assertTrue(_wait(lambda: create_page.state == "ready"))
        form = create_page.draft_form
        self.assertFalse(form.member_list.isVisible())
        self.assertFalse(create_page.create_button.isEnabled())
        form.name_field.setText("Bad Name!")
        self.assertEqual(form.change_id, "bad-name")
        self.assertTrue(create_page.create_button.isEnabled())
        form.name_field.setText("archive")
        self.assertFalse(create_page.create_button.isEnabled())
        self.assertIn("must not be 'archive'", form.helper_label.text())
        form.name_field.setText("new-change")
        form.description_field.setPlainText("add feature")
        self.assertTrue(create_page.create_button.isEnabled())
        create_page.create_button.click()
        self.assertTrue(
            _wait(
                lambda: (
                    "create_requirement",
                    str(root.resolve()),
                    "new-change",
                    [],
                    "harness-engineering",
                    "add feature",
                    "standard",
                )
                in fake.calls
            )
        )
        self.assertTrue(
            _wait(lambda: window.navigator.current == PageKey.REQUIREMENT_DETAIL)
        )
        detail_page = window.requirement_detail_page
        self.assertTrue(
            _wait(
                lambda: detail_page.state == "ready"
                and detail_page._controller.state == "ready"
                and any(
                    item.get("text") == "Confirmed requirement draft"
                    for item in detail_page.agent_dock.events
                )
            )
        )
        self.assertIn("add feature", detail_page.agent_dock.input_field.text())
        detail_page.back_button.click()
        self.assertTrue(
            _wait(
                lambda: window.navigator.current == PageKey.WORKSPACE_OVERVIEW
                and detail.state == "ready"
            )
        )
        self.assertTrue(_wait(lambda: view.change_list.count() == 2))

        # Failed create keeps the creation page open and shows the error.
        fake.create_status = "blocked"
        view.create_button.click()
        self.assertTrue(
            _wait(lambda: window.navigator.current == PageKey.REQUIREMENT_CREATE)
        )
        self.assertTrue(_wait(lambda: create_page.state == "ready"))
        form = create_page.draft_form
        form.name_field.setText("feature-a")
        form.description_field.setPlainText("duplicate")
        create_page.create_button.click()
        self.assertTrue(
            _wait(lambda: "change already exists" in create_page.result_label.text())
        )
        self.assertEqual(window.navigator.current, PageKey.REQUIREMENT_CREATE)
        create_page.back_button.click()
        self.assertTrue(
            _wait(
                lambda: window.navigator.current == PageKey.WORKSPACE_OVERVIEW
                and detail.state == "ready"
            )
        )

        # Archive lives on the requirement detail page and reports phase
        # failures in the confirmation dialog.
        page = self._open_requirement_detail(window, detail, "new-change")
        detail_controller = page._controller
        detail_view = page.detail_view
        fake.archive_status = "blocked"
        detail_view.archive_button.click()
        confirm = detail_controller._archive_dialog
        self.assertIsNotNone(confirm)
        self.assertEqual(confirm.windowTitle(), "Archive change")
        self.assertIn("new-change", confirm._message_label.text())
        confirm.confirm_button.click()
        self.assertTrue(
            _wait(
                lambda: ("archive_requirement", str(root.resolve()), "new-change", True)
                in fake.calls
            )
        )
        self.assertTrue(
            _wait(
                lambda: "ARCHIVE phase check failed" in confirm.helper_label.text()
            )
        )
        self.assertTrue(confirm.isVisible())
        confirm.reject()
        self.assertTrue(_wait(lambda: detail_controller._archive_dialog is None))

        fake.archive_status = "ok"
        detail_view.archive_button.click()
        confirm = detail_controller._archive_dialog
        confirm.confirm_button.click()
        self.assertTrue(_wait(lambda: detail_controller._archive_dialog is None))
        self.assertTrue(
            _wait(lambda: window.navigator.current == PageKey.WORKSPACE_OVERVIEW)
        )
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        self.assertTrue(
            _wait(lambda: detail._lifecycle_controller.state == "ready" and view.change_list.count() == 1)
        )
        self.assertTrue(_wait(lambda: detail._lifecycle_controller.state == "ready"))

    def test_workspace_overview_lifecycle_covers_all_projects(self) -> None:
        from hek_desktop.navigation import PageKey

        multi_root = self.tmp_path / "multi-lifecycle"
        projects = []
        for name in ("alpha", "beta"):
            repo = multi_root / name
            (repo / ".git").mkdir(parents=True)
            (repo / ".hek").mkdir()
            (repo / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
            projects.append(
                {
                    "unit_id": name,
                    "project_name": name,
                    "project_path": str(repo.resolve()),
                    "primary": name == "alpha",
                }
            )
        workspace = self.service.create_workspace("MultiLife", str(multi_root))
        fake = FakeLifecycleService()
        fake.workspace_projects = projects
        fake.requirements = [_fake_requirement("shared-req", projects=projects)]
        window = self._make_window(lifecycle_service=fake)
        overview = window.workspace_overview_page
        window.navigator.go(
            PageKey.WORKSPACE_OVERVIEW,
            workspace_id=workspace.workspace_id,
        )
        self.assertTrue(_wait(lambda: overview.state == "ready"))
        self.assertTrue(overview.lifecycle_card.isVisible())
        self.assertTrue(
            _wait(lambda: overview._lifecycle_controller.state == "ready")
        )
        view = overview.lifecycle_view
        self.assertEqual(view.change_list.count(), 1)
        self.assertEqual(view.current_requirement_id(), "shared-req")
        primary_root = str((multi_root / "alpha").resolve())
        detail_page = self._open_requirement_detail(window, overview, "shared-req")
        detail_view = detail_page.detail_view
        detail_view.validate_button.click()
        self.assertTrue(
            _wait(
                lambda: (
                    "validate_requirement",
                    primary_root,
                    "shared-req",
                )
                in fake.calls
            )
        )
        self.assertTrue(
            _wait(lambda: "passed strict validation" in detail_view.result_label.text())
        )
        self.assertTrue(
            _wait(lambda: detail_page._controller.state == "ready")
        )
        # The requirement detail page owns requirement operations; the
        # project detail page is a pure per-project view for every project.
        detail = window.project_detail_page
        for name in ("alpha", "beta"):
            window.navigator.go(
                PageKey.PROJECT_DETAIL,
                workspace_id=workspace.workspace_id,
                project_path=str(multi_root / name),
            )
            self.assertTrue(
                _wait(
                    lambda n=name: detail.state == "ready"
                    and detail.project is not None
                    and detail.project.name == n
                )
            )
            self.assertTrue(detail.back_button.isVisible())
            self.assertFalse(hasattr(detail, "lifecycle_card"))
        detail.back_button.click()
        self.assertTrue(
            _wait(
                lambda: window.navigator.current == PageKey.WORKSPACE_OVERVIEW
                and overview.state == "ready"
            )
        )

    def test_project_lifecycle_multi_repo_requirement_unified_operations(self) -> None:
        from hek_desktop.navigation import PageKey

        parent = self.tmp_path / "multi-req"
        api = parent / "api"
        web = parent / "web"
        for repo in (api, web):
            (repo / ".git").mkdir(parents=True)
            (repo / ".hek").mkdir()
            (repo / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        workspace = self.service.create_workspace("MultiReq", str(parent))
        fake = FakeLifecycleService()
        fake.workspace_projects = [
            {"unit_id": "api", "project_name": "api", "project_path": str(api.resolve()), "primary": True},
            {"unit_id": "web", "project_name": "web", "project_path": str(web.resolve()), "primary": False},
        ]
        fake.requirements = [
            _fake_requirement("add-search", projects=fake.workspace_projects),
            _fake_requirement(
                "web-only",
                projects=[
                    {
                        "unit_id": "web",
                        "project_name": "web",
                        "project_path": str(web.resolve()),
                        "primary": True,
                    }
                ],
            ),
        ]
        window = self._make_window(lifecycle_service=fake)
        window.navigator.go(
            PageKey.WORKSPACE_OVERVIEW,
            workspace_id=workspace.workspace_id,
        )
        detail = window.workspace_overview_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        controller = detail._lifecycle_controller
        self.assertTrue(_wait(lambda: controller.state == "ready"))
        view = detail.lifecycle_view
        # Workspace scope shows every requirement in the workspace by default,
        # for single-repo and multi-repo workspaces alike.
        self.assertEqual(view.change_list.count(), 2)
        self.assertIn("add-search", view.change_list.item(0).text())
        self.assertIn("2 project", view.change_list.item(0).text())
        self.assertIn("web-only", view.change_list.item(1).text())
        self.assertEqual(view.current_requirement_id(), "add-search")

        view.filter_button.click()
        self.assertTrue(
            _wait(lambda: controller.state == "ready" and view.change_list.count() == 2)
        )
        self.assertEqual(view.filter_button.text(), "Only this project")
        view.filter_button.click()
        self.assertTrue(
            _wait(lambda: controller.state == "ready" and view.change_list.count() == 2)
        )
        self.assertEqual(view.filter_button.text(), "Show all requirements")

        detail_page = self._open_requirement_detail(window, detail, "add-search")
        detail_controller = detail_page._controller
        detail_view = detail_page.detail_view
        self.assertEqual(detail_view.detail_title_label.text(), "add-search · next: EXECUTE")
        self.assertIn("Projects (2)", detail_view.artifacts_label.text())
        self.assertIn("• api · add-search · coordinator · active", detail_view.artifacts_label.text())
        self.assertIn("• web · add-search-web · provider · active", detail_view.artifacts_label.text())
        self.assertIn("Approvals (all projects): pending", detail_view.approval_label.text())
        self.assertIn("Governance: valid", detail_view.governance_label.text())
        self.assertEqual(detail_view.phases_list.count(), 7)
        self.assertIn("EXECUTE · blocked", detail_view.phases_list.item(3).text())

        detail_view.validate_button.click()
        self.assertTrue(
            _wait(lambda: ("validate_requirement", str(api.resolve()), "add-search") in fake.calls)
        )
        self.assertTrue(
            _wait(lambda: "passed strict validation" in detail_view.result_label.text())
        )
        self.assertTrue(_wait(lambda: detail_controller.state == "ready"))

        fake.validate_status = "blocked"
        detail_view.validate_button.click()
        self.assertTrue(
            _wait(lambda: "web: validation failed" in detail_view.result_label.text())
        )
        self.assertTrue(_wait(lambda: detail_controller.state == "ready"))

        detail_view.review_gates_button.click()
        self.assertTrue(
            _wait(
                lambda: ("run_requirement_gates", str(api.resolve()), "add-search", "review")
                in fake.calls
            )
        )
        self.assertTrue(_wait(lambda: "review gates passed" in detail_view.result_label.text()))
        self.assertTrue(_wait(lambda: detail_controller.state == "ready"))
        detail_page.back_button.click()
        self.assertTrue(
            _wait(
                lambda: window.navigator.current == PageKey.WORKSPACE_OVERVIEW
                and detail._lifecycle_controller.state == "ready"
            )
        )
        view = detail.lifecycle_view
        controller = detail._lifecycle_controller

        # The creation page lists other projects unchecked by default;
        # checking a member creates a linked multi-repo requirement.
        view.create_button.click()
        self.assertTrue(
            _wait(lambda: window.navigator.current == PageKey.REQUIREMENT_CREATE)
        )
        create_page = window.requirement_create_page
        self.assertTrue(_wait(lambda: create_page.state == "ready"))
        form = create_page.draft_form
        self.assertTrue(form.member_list.isVisible())
        self.assertEqual(form.member_list.count(), 1)
        qss = QApplication.instance().styleSheet()
        self.assertIn("QListWidget::indicator {", qss)
        self.assertIn("width: 14px;", qss)
        self.assertIn("margin-right: 8px;", qss)
        self.assertIn("QListWidget#lifecycleMemberList::item { padding: 4px 8px;", qss)
        self.assertIn("QListWidget::indicator:hover {", qss)
        self.assertIn("QListWidget::indicator:checked {", qss)
        self.assertIn("QListWidget::indicator:disabled {", qss)
        self.assertEqual(form.member_list.item(0).text(), "web")
        self.assertEqual(form.selected_member_projects(), [])
        form.member_list.item(0).setCheckState(Qt.CheckState.Checked)
        self.assertEqual(form.selected_member_projects(), [str(web.resolve())])
        form.name_field.setText("new-req")
        form.description_field.setPlainText("new requirement")
        create_page.create_button.click()
        self.assertTrue(
            _wait(
                lambda: (
                    "create_requirement",
                    str(api.resolve()),
                    "new-req",
                    [str(web.resolve())],
                    "harness-engineering",
                    "new requirement",
                    "standard",
                )
                in fake.calls
            )
        )
        self.assertTrue(
            _wait(lambda: window.navigator.current == PageKey.REQUIREMENT_DETAIL)
        )
        self.assertTrue(_wait(lambda: window.requirement_detail_page.state == "ready"))
        window.requirement_detail_page.back_button.click()
        self.assertTrue(
            _wait(
                lambda: window.navigator.current == PageKey.WORKSPACE_OVERVIEW
                and detail._lifecycle_controller.state == "ready"
                and any(
                    item.get("requirement_id") == "new-req"
                    for item in detail.lifecycle_view.requirements
                )
            )
        )

        # Unchecked members create a single-project requirement.
        view.create_button.click()
        self.assertTrue(
            _wait(lambda: window.navigator.current == PageKey.REQUIREMENT_CREATE)
        )
        self.assertTrue(_wait(lambda: create_page.state == "ready"))
        form = create_page.draft_form
        form.name_field.setText("local-change")
        create_page.create_button.click()
        self.assertTrue(
            _wait(
                lambda: (
                    "create_requirement",
                    str(api.resolve()),
                    "local-change",
                    [],
                    "harness-engineering",
                    None,
                    "standard",
                )
                in fake.calls
            )
        )
        self.assertTrue(
            _wait(lambda: window.navigator.current == PageKey.REQUIREMENT_DETAIL)
        )
        self.assertTrue(_wait(lambda: window.requirement_detail_page.state == "ready"))
        window.requirement_detail_page.back_button.click()
        self.assertTrue(
            _wait(
                lambda: window.navigator.current == PageKey.WORKSPACE_OVERVIEW
                and detail._lifecycle_controller.state == "ready"
                and any(
                    item.get("requirement_id") == "local-change"
                    for item in detail.lifecycle_view.requirements
                )
            )
        )

        archive_page = self._open_requirement_detail(window, detail, "add-search")
        archive_controller = archive_page._controller
        archive_page.detail_view.archive_button.click()
        confirm = archive_controller._archive_dialog
        self.assertIsNotNone(confirm)
        confirm.confirm_button.click()
        self.assertTrue(
            _wait(lambda: ("archive_requirement", str(api.resolve()), "add-search", True) in fake.calls)
        )
        self.assertTrue(_wait(lambda: archive_controller._archive_dialog is None))
        self.assertTrue(
            _wait(lambda: window.navigator.current == PageKey.WORKSPACE_OVERVIEW)
        )
        self.assertTrue(_wait(lambda: detail._lifecycle_controller.state == "ready"))

    def test_project_lifecycle_approval_dialog_reuses_request_flow(self) -> None:
        from hek_desktop.navigation import PageKey

        parent = self.tmp_path / "multi-approve"
        api = parent / "api"
        web = parent / "web"
        for repo in (api, web):
            (repo / ".git").mkdir(parents=True)
            (repo / ".hek").mkdir()
            (repo / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        workspace = self.service.create_workspace("MultiApprove", str(parent))
        lifecycle = FakeLifecycleService()
        lifecycle.workspace_projects = [
            {"unit_id": "api", "project_name": "api", "project_path": str(api.resolve()), "primary": True},
            {"unit_id": "web", "project_name": "web", "project_path": str(web.resolve()), "primary": False},
        ]
        requirement = _fake_requirement("add-search", projects=lifecycle.workspace_projects)
        lifecycle.requirements = [requirement]
        requests = FakeDesktopRequestService()
        window = self._make_window(
            lifecycle_service=lifecycle, desktop_request_service=requests
        )
        window.navigator.go(
            PageKey.WORKSPACE_OVERVIEW,
            workspace_id=workspace.workspace_id,
        )
        detail = window.workspace_overview_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        self.assertTrue(
            _wait(lambda: detail._lifecycle_controller.state == "ready")
        )
        page = self._open_requirement_detail(window, detail, "add-search")
        controller = page._controller
        view = page.detail_view
        self.assertTrue(view.approve_button.isEnabled())

        view.approve_button.click()
        self.assertTrue(_wait(lambda: controller._approval_dialog is not None))
        first = controller._approval_dialog
        self.assertEqual(first.windowTitle(), "Confirm HEK approval request")
        self.assertIn("scope: coordinator", first.detail_label.text().lower())
        self.assertIn(("preview", str(api.resolve()), "local-approval"), requests.calls)
        first.approver_combo.setCurrentIndex(first.approver_combo.findData("bob"))
        first.confirm_button.click()
        self.assertTrue(
            _wait(
                lambda: (
                    "approve_local",
                    str(api.resolve()),
                    "coordinator",
                    "add-search",
                    "bob",
                    "desktop-user",
                )
                in requests.calls
            )
        )
        # Next pending approval (member project) opens automatically.
        self.assertTrue(_wait(lambda: controller._approval_dialog is not None))
        second = controller._approval_dialog
        self.assertIsNot(second, first)
        self.assertIn("scope: design", second.detail_label.text().lower())
        self.assertIn(("preview", str(web.resolve()), "local-approval"), requests.calls)
        second.approver_combo.setCurrentIndex(second.approver_combo.findData("alice"))
        second.confirm_button.click()
        self.assertTrue(
            _wait(
                lambda: (
                    "approve_local",
                    str(web.resolve()),
                    "design",
                    "add-search-web",
                    "alice",
                    "desktop-user",
                )
                in requests.calls
            )
        )
        self.assertTrue(_wait(lambda: controller._approval_dialog is None))
        self.assertTrue(
            _wait(lambda: "Approval recorded for add-search." in view.result_label.text())
        )
        overview_calls = [
            call for call in lifecycle.calls if call[0] == "requirement_overview"
        ]
        self.assertGreaterEqual(len(overview_calls), 2)

    # ── MCP-originated Desktop confirmation requests ──────────────────────
    def _request_project(self, name: str, *, initialized: bool = True):
        root = self.tmp_path / name
        (root / ".git").mkdir(parents=True)
        if initialized:
            (root / ".hek").mkdir()
            (root / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        return root

    def _queue_approval_request(self, fake: FakeDesktopRequestService, request_id: str = "req-approval-1") -> dict:
        request = _desktop_request(
            "approval.apply",
            request_id,
            {
                "scope": "design",
                "change_id": "feature-a",
                "subject_id": "feature-a",
                "requester": "alice-agent",
                "reason": "design ready",
            },
        )
        fake.queue(request)
        return request

    def test_project_detail_confirms_approval_request(self) -> None:
        from hek_desktop.i18n import set_language
        from hek_desktop.navigation import PageKey

        root = self._request_project("request-approval-ok")
        workspace = self.service.create_workspace("ReqApprove", str(root))
        fake = FakeDesktopRequestService()
        self._queue_approval_request(fake)
        statuses: list[str] = []
        window = self._make_window(desktop_request_service=fake)
        window.navigator.status_message.connect(lambda msg, _ms: statuses.append(msg))
        window.navigator.go(
            PageKey.WORKSPACE_OVERVIEW,
            workspace_id=workspace.workspace_id,
        )
        detail = window.workspace_overview_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        self.assertTrue(_wait(lambda: detail._request_flow.dialog is not None))
        dialog = detail._request_flow.dialog
        self.assertEqual(dialog.windowTitle(), "Confirm HEK approval request")
        self.assertIn("Scope: design", dialog.detail_label.text())
        self.assertIn("feature-a", dialog.detail_label.text())
        self.assertIn("alice-agent", dialog.detail_label.text())
        self.assertIn("Reason: design ready", dialog.detail_label.text())
        self.assertIn("sha256:abc123", dialog.preview_label.text())
        self.assertEqual(dialog.approver_combo.count(), 2)
        self.assertIn(("preview", str(root.resolve()), "req-approval-1"), fake.calls)

        set_language("zh-CN")
        self.assertEqual(dialog.windowTitle(), "确认 HEK 审批请求")
        self.assertIn("范围：design", dialog.detail_label.text())
        set_language("en")

        dialog.approver_combo.setCurrentIndex(dialog.approver_combo.findData("bob"))
        dialog.confirm_button.click()
        self.assertTrue(
            _wait(
                lambda: ("execute", str(root.resolve()), "req-approval-1", "bob")
                in fake.calls
            )
        )
        self.assertTrue(_wait(lambda: detail._request_flow.dialog is None))
        self.assertTrue(
            _wait(lambda: "HEK approval request recorded." in statuses)
        )
        self.assertEqual(fake.pending, [])

    def test_project_detail_declines_and_handles_failed_request(self) -> None:
        from hek_desktop.navigation import PageKey

        root = self._request_project("request-approval-decline")
        workspace = self.service.create_workspace("ReqDecline", str(root))
        fake = FakeDesktopRequestService()
        self._queue_approval_request(fake, "req-approval-2")
        window = self._make_window(desktop_request_service=fake)
        window.navigator.go(
            PageKey.WORKSPACE_OVERVIEW,
            workspace_id=workspace.workspace_id,
        )
        detail = window.workspace_overview_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        self.assertTrue(_wait(lambda: detail._request_flow.dialog is not None))
        dialog = detail._request_flow.dialog
        dialog.decline_button.click()
        self.assertTrue(_wait(lambda: detail._request_flow.dialog is None))
        self.assertIn(("reject", str(root.resolve()), "req-approval-2"), fake.calls)
        self.assertFalse(
            any(call[0] == "execute" for call in fake.calls if len(call) > 2 and call[2] == "req-approval-2")
        )
        self.assertEqual(fake.pending, [])

        # Execution failure keeps the dialog open with the error and blocks confirm;
        # a desktop_request event wakes the flow (no polling timer).
        self._queue_approval_request(fake, "req-approval-3")
        detail._request_flow._on_project_events(
            [
                {
                    "type": "desktop_request",
                    "data": {"action": "created", "request_id": "req-approval-3", "status": "pending"},
                }
            ]
        )
        fake.execute_result = {
            "status": "blocked",
            "errors": ["approval expired"],
            "error_code": "approval.expired",
        }
        self.assertTrue(_wait(lambda: detail._request_flow.dialog is not None))
        dialog = detail._request_flow.dialog
        dialog.confirm_button.click()
        self.assertTrue(_wait(lambda: "approval expired" in dialog.helper_label.text()))
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.assertTrue(dialog.isVisible())
        dialog.decline_button.click()
        self.assertTrue(_wait(lambda: detail._request_flow.dialog is None))

    def test_project_detail_preview_error_and_onboarding_install_request(self) -> None:
        from hek_desktop.navigation import PageKey

        root = self._request_project("request-install-ui", initialized=False)
        workspace = self.service.create_workspace("ReqInstall", str(root))
        requests = FakeDesktopRequestService()
        requests.preview_result = {
            "status": "blocked",
            "error_code": "approval.config-missing",
            "errors": ["approval.yaml is not configured"],
        }
        self._queue_approval_request(requests, "req-preview-bad")
        onboarding = FakeOnboardingService()
        factory = FakeSessionFactory(initial=b"agent start\r\n")
        window = self._make_window(
            desktop_request_service=requests,
            onboarding_service=onboarding,
            terminal_session_factory=factory,
        )
        window.navigator.go(
            PageKey.WORKSPACE_OVERVIEW,
            workspace_id=workspace.workspace_id,
        )
        detail = window.workspace_overview_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        self.assertTrue(_wait(lambda: detail._request_flow.dialog is not None))
        dialog = detail._request_flow.dialog
        self.assertIn("approval.yaml is not configured", dialog.helper_label.text())
        self.assertFalse(dialog.confirm_button.isEnabled())
        dialog.decline_button.click()
        self.assertTrue(_wait(lambda: detail._request_flow.dialog is None))

        # Onboarding install request is confirmed then opens the prefilled wizard
        # (no headless apply path).
        requests.queue(
            _desktop_request(
                "onboarding.install",
                "req-install-1",
                {
                    "agent": "codex",
                    "tier": 1,
                    "unit_id": "proj",
                    "workspace_id": workspace.workspace_id,
                    "primary": True,
                    "project_facts": {"name": "Demo", "owner": "alice"},
                },
            )
        )
        detail._request_flow._on_project_events(
            [{"type": "desktop_request", "data": {"action": "created", "request_id": "req-install-1", "status": "pending"}}]
        )
        self.assertTrue(_wait(lambda: detail._request_flow.dialog is not None))
        dialog = detail._request_flow.dialog
        self.assertEqual(dialog.windowTitle(), "Confirm HEK onboarding request")
        self.assertIn("Agent: codex", dialog.detail_label.text())
        self.assertIn("workspace " + workspace.workspace_id, dialog.detail_label.text())
        self.assertIn("Project facts: Demo", dialog.detail_label.text())
        dialog.confirm_button.click()
        self.assertTrue(_wait(lambda: detail._request_flow.dialog is None))
        self.assertTrue(_wait(lambda: detail._wizard is not None))
        self.assertFalse(any(call[0] == "execute" for call in requests.calls))
        wizard = detail._wizard
        self.assertTrue(_wait(lambda: wizard.next_button.isEnabled()))
        configure = wizard.configure_step
        self.assertEqual(configure.agent_combo.currentData(), "codex")
        self.assertEqual(configure.tier_combo.currentData(), 1)
        # Cancelling the wizard rejects the pending request.
        wizard.reject()
        self.assertTrue(_wait(lambda: detail._wizard is None))
        self.assertTrue(
            _wait(
                lambda: any(
                    call[0] == "decide"
                    and call[2] == "req-install-1"
                    and call[3] == "rejected"
                    for call in requests.calls
                )
            )
        )
        self.assertFalse(detail._request_flow._paused)

        # Completing the wizard approves the request and reloads the project.
        requests.queue(
            _desktop_request(
                "onboarding.install",
                "req-install-2",
                {
                    "agent": "claude",
                    "tier": 2,
                    "unit_id": "proj",
                    "workspace_id": workspace.workspace_id,
                    "primary": True,
                    "project_facts": {"name": "Demo", "owner": "alice"},
                },
            )
        )
        detail._request_flow._on_project_events(
            [{"type": "desktop_request", "data": {"action": "created", "request_id": "req-install-2", "status": "pending"}}]
        )
        self.assertTrue(_wait(lambda: detail._request_flow.dialog is not None))
        dialog = detail._request_flow.dialog
        dialog.confirm_button.click()
        self.assertTrue(_wait(lambda: detail._wizard is not None))
        wizard = detail._wizard
        self.assertTrue(_wait(lambda: wizard.next_button.isEnabled()))
        wizard.next_button.click()
        self.assertTrue(_wait(lambda: wizard.apply_button.isEnabled()))
        with patch(
            "hek_desktop.components.onboarding.wizard.shutil.which",
            return_value="/fake/claude",
        ):
            wizard.apply_button.click()
            self.assertTrue(
                _wait(
                    lambda: wizard.current_step == 2
                    and wizard._agent_phase == "running"
                    and len(factory.created) == 1
                )
            )
        onboarding.checks_clean = True
        onboarding.agent_state_result = {
            "present": True,
            "valid": True,
            "state": "ready",
            "message": "hek check passed",
            "allowed_next": ["verifying"],
        }
        wizard._on_project_events([{"type": "onboarding.state"}])
        self.assertTrue(
            _wait(
                lambda: wizard._agent_phase == "success"
                and wizard.current_step == 2
                and wizard.applied
            )
        )
        wizard.finish_button.click()
        self.assertTrue(_wait(lambda: detail._wizard is None))
        self.assertTrue(
            _wait(
                lambda: any(
                    call[0] == "decide"
                    and call[2] == "req-install-2"
                    and call[3] == "approved"
                    and isinstance(call[4], dict)
                    and call[4].get("status") == "ok"
                    for call in requests.calls
                )
            )
        )
        self.assertTrue((root / ".hek" / "VERSION").exists())

    def test_project_detail_lifecycle_processes_approval_request(self) -> None:
        root = self._request_project("request-lifecycle")
        workspace = self.service.create_workspace("ReqLife", str(root))
        lifecycle = FakeLifecycleService()
        requests = FakeDesktopRequestService()
        self._queue_approval_request(requests, "req-life-1")
        window = self._make_window(
            lifecycle_service=lifecycle, desktop_request_service=requests
        )
        from hek_desktop.navigation import PageKey

        window.navigator.go(
            PageKey.WORKSPACE_OVERVIEW,
            workspace_id=workspace.workspace_id,
        )
        detail = window.workspace_overview_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        self.assertTrue(detail.lifecycle_card.isVisible())
        self.assertTrue(
            _wait(lambda: detail._lifecycle_controller.state == "ready")
        )
        self.assertTrue(_wait(lambda: detail._request_flow.dialog is not None))
        dialog = detail._request_flow.dialog
        dialog.approver_combo.setCurrentIndex(dialog.approver_combo.findData("alice"))
        dialog.confirm_button.click()
        self.assertTrue(
            _wait(
                lambda: (
                    "execute",
                    str(root.resolve()),
                    "req-life-1",
                    "alice",
                )
                in requests.calls
            )
        )
        self.assertTrue(_wait(lambda: detail._request_flow.dialog is None))
        self.assertTrue(
            _wait(
                lambda: "HEK approval request recorded."
                in detail.lifecycle_view.result_label.text()
            )
        )
        overview_calls = [
            call for call in lifecycle.calls if call[0] == "requirement_overview"
        ]
        self.assertGreaterEqual(len(overview_calls), 2)

    def test_desktop_user_prompt_dialog_confirm_single_multi_and_extension(self) -> None:
        from hek_desktop.components.desktop_requests import ChoiceDialog
        from hek_desktop.i18n import set_language

        dialog = ChoiceDialog()
        self.addCleanup(dialog.deleteLater)
        results: list[dict] = []
        dialog.answer_submitted.connect(results.append)

        dialog.set_request(
            {
                "params": {
                    "kind": "confirm",
                    "title": "Proceed with onboarding?",
                    "message": "This writes HEK-managed files.",
                }
            }
        )
        self.assertEqual(dialog.title_label.text(), "Proceed with onboarding?")
        self.assertFalse(dialog.message_label.isHidden())
        self.assertTrue(dialog.confirm_button.isEnabled())
        self.assertEqual(dialog.confirm_button.text(), "Confirm")
        dialog.confirm_button.click()
        self.assertEqual(results[-1], {"kind": "confirm", "confirmed": True})

        dialog.set_request(
            {
                "params": {
                    "kind": "single",
                    "title": "Choose repository",
                    "options": [
                        {"id": "api", "label": "api", "description": "Backend"},
                        {"id": "web", "label": "web"},
                    ],
                }
            }
        )
        self.assertEqual(len(dialog.option_controls), 2)
        self.assertFalse(dialog.option_controls[0].isChecked())
        self.assertFalse(dialog.confirm_button.isEnabled())
        dialog.option_controls[1].setChecked(True)
        self.assertTrue(dialog.confirm_button.isEnabled())
        dialog.confirm_button.click()
        self.assertEqual(results[-1], {"kind": "single", "selected": ["web"]})

        dialog.set_request(
            {
                "params": {
                    "kind": "multi",
                    "title": "Select targets",
                    "options": [
                        {"id": "a", "label": "A"},
                        {"id": "b", "label": "B"},
                        {"id": "c", "label": "C"},
                    ],
                    "min_selected": 1,
                    "max_selected": 2,
                }
            }
        )
        self.assertFalse(dialog.confirm_button.isEnabled())
        dialog.option_controls[0].setChecked(True)
        self.assertTrue(dialog.confirm_button.isEnabled())
        dialog.option_controls[1].setChecked(True)
        self.assertTrue(dialog.confirm_button.isEnabled())
        dialog.option_controls[2].setChecked(True)
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.assertIn("3 selected", dialog.helper_label.text())
        dialog.option_controls[1].setChecked(False)
        self.assertTrue(dialog.confirm_button.isEnabled())
        dialog.confirm_button.click()
        self.assertEqual(results[-1], {"kind": "multi", "selected": ["a", "c"]})

        dialog.set_request({"params": {"kind": "future_form", "title": "Future"}})
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.assertIn("Unsupported prompt type", dialog.helper_label.text())

        set_language("zh-CN")
        dialog.set_request({"params": {"kind": "confirm", "title": "继续？"}})
        self.assertEqual(dialog.confirm_button.text(), "确认")
        self.assertEqual(dialog.cancel_button.text(), "取消")
        set_language("en")

    def test_desktop_user_prompt_host_answers_cancels_and_expires(self) -> None:
        from PySide6.QtWidgets import QWidget

        from hek_desktop.components.desktop_requests import PromptHost

        root = self.tmp_path / "prompt-host"
        root.mkdir()
        fake = FakeDesktopRequestService()
        session = fake.create_session(root, kind="onboarding")
        parent = QWidget()
        self.addCleanup(parent.deleteLater)
        host = PromptHost(
            parent,
            fake,
            session_id=session["session_id"],
            project_root=str(root),
        )
        host.start()

        q1 = f"req-00000001-{uuid.uuid4().hex[:4]}"
        fake.queue_user_prompt(
            {
                "request_id": q1,
                "session_id": session["session_id"],
                "project_root": str(root),
                "params": {
                    "kind": "single",
                    "title": "Choose target",
                    "options": [
                        {"id": "api", "label": "api"},
                        {"id": "web", "label": "web"},
                    ],
                },
                "expires_at": "9999-01-01T00:00:00Z",
            }
        )
        host.poll()
        self.assertTrue(_wait(lambda: host.dialog is not None))
        dialog = host.dialog
        self.assertEqual(dialog.title_label.text(), "Choose target")
        dialog.option_controls[0].setChecked(True)
        dialog.confirm_button.click()
        self.assertTrue(_wait(lambda: host.dialog is None))
        self.assertTrue(
            _wait(lambda: fake._find_prompt(q1)["status"] == "answered")
        )
        self.assertEqual(fake._find_prompt(q1)["result"], {"kind": "single", "selected": ["api"]})
        self.assertTrue(
            any(call[0] == "answer_user_prompt" for call in fake.calls)
        )

        q2 = f"req-00000002-{uuid.uuid4().hex[:4]}"
        fake.queue_user_prompt(
            {
                "request_id": q2,
                "session_id": session["session_id"],
                "project_root": str(root),
                "params": {
                    "kind": "multi",
                    "title": "Select many",
                    "options": [
                        {"id": "a", "label": "A"},
                        {"id": "b", "label": "B"},
                    ],
                    "min_selected": 1,
                    "max_selected": 2,
                },
                "expires_at": "9999-01-01T00:00:00Z",
            }
        )
        host.poll()
        self.assertTrue(_wait(lambda: host.dialog is not None))
        host.dialog.cancel_button.click()
        self.assertTrue(_wait(lambda: host.dialog is None))
        self.assertTrue(_wait(lambda: fake._find_prompt(q2)["status"] == "cancelled"))
        self.assertTrue(
            any(call[0] == "cancel_user_prompt" for call in fake.calls)
        )

        q3 = f"req-00000003-{uuid.uuid4().hex[:4]}"
        fake.queue_user_prompt(
            {
                "request_id": q3,
                "session_id": session["session_id"],
                "project_root": str(root),
                "params": {"kind": "confirm", "title": "Expire me"},
                "expires_at": "2000-01-01T00:00:00Z",
            }
        )
        host.poll()
        self.assertTrue(_wait(lambda: fake._find_prompt(q3)["status"] == "expired"))
        self.assertTrue(_wait(lambda: host.dialog is None))
        host.stop()

    def test_desktop_user_prompt_onboarding_and_upgrade_sessions(self) -> None:
        from hek_desktop.navigation import PageKey

        # Onboarding wizard terminal session.
        root = self.tmp_path / "prompt-onboarding"
        (root / ".git").mkdir(parents=True)
        workspace = self.service.create_workspace("PromptOnboard", str(root))
        onboarding = FakeOnboardingService()
        factory = FakeSessionFactory(initial=b"agent ready\r\n")
        requests = FakeDesktopRequestService()
        window = self._make_window(
            onboarding_service=onboarding,
            terminal_session_factory=factory,
            desktop_request_service=requests,
        )
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        detail.action_bar.onboarding_button.click()
        wizard = detail._wizard
        self.assertIsNotNone(wizard)
        self.assertTrue(_wait(lambda: wizard.current_step == 0 and wizard.next_button.isEnabled()))
        wizard.next_button.click()
        self.assertTrue(
            _wait(
                lambda: wizard.current_step == 1
                and wizard.review_step._plan_result is not None
                and wizard.apply_button.isEnabled()
            )
        )
        with patch(
            "hek_desktop.components.onboarding.wizard.shutil.which",
            return_value="/fake/claude",
        ):
            wizard.apply_button.click()
            self.assertTrue(
                _wait(lambda: wizard._agent_phase == "running" and len(factory.created) == 1)
            )
        self.assertEqual(len(requests.sessions), 1)
        session = next(iter(requests.sessions.values()))
        env = factory.created[0].env or {}
        self.assertEqual(env.get("HEK_DESKTOP_SESSION_ID"), session["session_id"])
        self.assertEqual(env.get("HEK_DESKTOP_SESSION_TOKEN"), session["token"])
        prompt_id = f"req-00000010-{uuid.uuid4().hex[:4]}"
        requests.queue_user_prompt(
            {
                "request_id": prompt_id,
                "session_id": session["session_id"],
                "project_root": str(root),
                "params": {
                    "kind": "confirm",
                    "title": "Run onboarding?",
                },
                "expires_at": "9999-01-01T00:00:00Z",
            }
        )
        wizard._prompt_host.poll()
        self.assertTrue(_wait(lambda: wizard._prompt_host.dialog is not None))
        wizard._prompt_host.dialog.confirm_button.click()
        self.assertTrue(
            _wait(lambda: requests._find_prompt(prompt_id)["status"] == "answered")
        )
        wizard._dispose_terminal()
        self.assertEqual(requests.sessions, {})
        self.assertIn(("end_session", session["session_id"]), requests.calls)

        # Upgrade dialog terminal session.
        root2 = self.tmp_path / "prompt-upgrade"
        (root2 / ".git").mkdir(parents=True)
        (root2 / ".hek").mkdir()
        (root2 / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        workspace2 = self.service.create_workspace("PromptUpgrade", str(root2))
        upgrade = FakeUpgradeService(current="2.0.2", upgrade_available_flag=True)
        factory2 = FakeSessionFactory(initial=b"agent ready\r\n")
        requests2 = FakeDesktopRequestService()
        window2 = self._make_window(
            upgrade_service=upgrade,
            terminal_session_factory=factory2,
            desktop_request_service=requests2,
        )
        window2.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace2.workspace_id,
            project_path=str(root2),
        )
        detail2 = window2.project_detail_page
        self.assertTrue(_wait(lambda: detail2.state == "ready"))
        detail2.action_bar.upgrade_action.trigger()
        dialog = detail2._upgrade_dialog
        self.assertIsNotNone(dialog)
        self.assertTrue(_wait(lambda: dialog.plan_result is not None and not dialog._busy))
        dialog.confirm_check.setChecked(True)
        with patch(
            "hek_desktop.components.upgrade.dialog.shutil.which",
            return_value="/fake/claude",
        ):
            dialog.apply_button.click()
            self.assertTrue(
                _wait(lambda: dialog.agent_phase == "running" and len(factory2.created) == 1)
            )
        self.assertEqual(len(requests2.sessions), 1)
        session2 = next(iter(requests2.sessions.values()))
        env2 = factory2.created[0].env or {}
        self.assertEqual(env2.get("HEK_DESKTOP_SESSION_ID"), session2["session_id"])
        prompt2 = f"req-00000011-{uuid.uuid4().hex[:4]}"
        requests2.queue_user_prompt(
            {
                "request_id": prompt2,
                "session_id": session2["session_id"],
                "project_root": str(root2),
                "params": {
                    "kind": "single",
                    "title": "Choose verification mode",
                    "options": [
                        {"id": "quick", "label": "Quick"},
                        {"id": "deep", "label": "Deep"},
                    ],
                },
                "expires_at": "9999-01-01T00:00:00Z",
            }
        )
        dialog._prompt_host.poll()
        self.assertTrue(_wait(lambda: dialog._prompt_host.dialog is not None))
        dialog._prompt_host.dialog.option_controls[1].setChecked(True)
        dialog._prompt_host.dialog.confirm_button.click()
        self.assertTrue(
            _wait(lambda: requests2._find_prompt(prompt2)["status"] == "answered")
        )
        self.assertEqual(
            requests2._find_prompt(prompt2)["result"],
            {"kind": "single", "selected": ["deep"]},
        )
        dialog._dispose_terminal()
        self.assertEqual(requests2.sessions, {})

    def test_desktop_request_service_user_prompt_wrappers(self) -> None:
        from hek_desktop.services.desktop_request_service import DesktopRequestService

        calls: list[tuple] = []

        class FakeCore:
            def create_desktop_session(self, root, *, kind="terminal", workspace_id=None):
                calls.append(("create", str(root), kind, workspace_id))
                return {
                    "session_id": "ds-1",
                    "token": "tok",
                    "env": {
                        "HEK_DESKTOP_SESSION_ID": "ds-1",
                        "HEK_DESKTOP_SESSION_TOKEN": "tok",
                    },
                }

            def end_desktop_session(self, session_id):
                calls.append(("end", session_id))
                return True

            def list_requests(self, root, *, status=None, session_id=None):
                calls.append(("list", str(root), status, session_id))
                return [
                    {
                        "operation": "user.prompt",
                        "request_id": "req-1",
                        "session_id": session_id,
                        "status": status,
                    },
                    {"operation": "approval.apply", "request_id": "req-2"},
                ]

            def decide_request(self, root, request_id, status, *, result=None, error=None, actor="desktop-gui"):
                calls.append(("decide", str(root), request_id, status, result, error))
                return {"status": status, "request_id": request_id, "result": result, "error": error}

        root = self.tmp_path / "service-fake"
        root.mkdir()
        service = DesktopRequestService(requests=FakeCore())
        session = service.create_session(root, kind="onboarding", workspace_id="ws-1")
        self.assertEqual(session["session_id"], "ds-1")
        self.assertTrue(service.end_session("ds-1"))
        prompts = service.list_user_prompts(root, session_id="ds-1")
        self.assertEqual([item["request_id"] for item in prompts], ["req-1"])
        self.assertEqual(
            service.answer_user_prompt(
                root, "req-1", {"kind": "confirm", "confirmed": True}
            )["status"],
            "answered",
        )
        self.assertEqual(service.cancel_user_prompt(root, "req-1")["status"], "cancelled")
        self.assertEqual(service.expire_user_prompt(root, "req-1")["status"], "expired")
        self.assertIn(("create", str(root), "onboarding", "ws-1"), calls)
        self.assertIn(("end", "ds-1"), calls)

    def test_workspace_request_flow_ignores_session_user_prompts(self) -> None:
        from hek_desktop.navigation import PageKey

        root = self._request_project("prompt-flow-filter")
        workspace = self.service.create_workspace("PromptFilter", str(root))
        requests = FakeDesktopRequestService()
        requests.pending.append(
            {
                "schema_version": 1,
                "request_id": "req-00000020-filter",
                "operation": "user.prompt",
                "status": "pending",
                "project_root": str(root),
                "session_id": "ds-fake-1",
                "params": {"kind": "confirm", "title": "Host handled"},
            }
        )
        window = self._make_window(desktop_request_service=requests)
        window.navigator.go(
            PageKey.WORKSPACE_OVERVIEW,
            workspace_id=workspace.workspace_id,
        )
        overview = window.workspace_overview_page
        self.assertTrue(_wait(lambda: overview.state == "ready"))
        self._pump(0.3)
        self.assertIsNone(overview._request_flow.dialog)

    def test_project_event_watcher_delivers_appended_events(self) -> None:
        import os
        from unittest.mock import patch as mock_patch

        from hek_desktop.ui.project_events import ProjectEventWatcher

        root = self.tmp_path / "watcher-events"
        root.mkdir()
        received: list[dict] = []
        with mock_patch.dict(
            os.environ, {"HEK_GLOBAL_DIR": str(self.tmp_path / "watcher-global")}
        ):
            from hek_core.engine import events

            watcher = ProjectEventWatcher(None, lambda: str(root), received.extend)
            watcher.start()
            # Events existing before bind are not replayed.
            watcher.refresh_now()
            self.assertEqual(received, [])
            events.emit_event(root, "onboarding.state", {"state": "pending"})
            events.emit_event(root, "desktop_request", {"action": "created"})
            watcher.refresh_now()
            self.assertEqual(
                [item["type"] for item in received],
                ["onboarding.state", "desktop_request"],
            )
            watcher.refresh_now()
            self.assertEqual(len(received), 2)
            events.emit_event(root, "lifecycle.updated", {"action": "created"})
            watcher.refresh_now()
            self.assertEqual(received[-1]["type"], "lifecycle.updated")
            watcher.stop()
            self.assertEqual(received and watcher._root, "")

    # ── phase 4: single event hub + workspace binding sync ──────────────
    def test_workspace_overview_uses_single_page_event_hub(self) -> None:
        from hek_desktop.navigation import PageKey
        from hek_desktop.ui.project_events import ProjectEventHub, ProjectEventWatcher

        root = self.tmp_path / "hub-repo"
        (root / ".git").mkdir(parents=True)
        workspace = self.service.create_workspace("Hub", str(root))
        window = self._make_window()
        window.navigator.go(
            PageKey.WORKSPACE_OVERVIEW,
            workspace_id=workspace.workspace_id,
        )
        detail = window.workspace_overview_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        # Only the page-level hub owns a filesystem watcher.
        self.assertEqual(len(detail.findChildren(ProjectEventWatcher)), 1)
        hub = detail._events
        self.assertIsInstance(hub, ProjectEventHub)
        self.assertIn(detail._request_flow._on_project_events, hub.subscribers)
        self.assertIn(detail._lifecycle_controller.on_events, hub.subscribers)
        self.assertIn(detail._on_project_events, hub.subscribers)
        self.assertIsNone(detail._request_flow._watcher)
        # Leaving the page stops the shared watcher.
        window.navigator.go(PageKey.WORKSPACE_LIST)
        self.assertEqual(hub._watcher._root, "")

    def test_workspace_binding_service_syncs_and_removes(self) -> None:
        import os
        from unittest.mock import patch as mock_patch

        try:
            from hek_core.engine.federation import identity as identity_mod
            from hek_core.engine.federation.binding import get_binding
        except ImportError:
            self.skipTest("HEK Core is not available")
        from hek_desktop.services.workspace_binding_service import (
            WorkspaceBindingService,
        )

        base = self.tmp_path / "binding-ws"
        repos = {}
        for name, primary in (("api", True), ("web", False)):
            repo = base / name
            (repo / ".git").mkdir(parents=True)
            identity_mod.write_identity(
                repo,
                {
                    "schema_version": 2,
                    "kind": "harness-unit",
                    "unit_id": name,
                    "unit_kind": "backend" if primary else "frontend",
                    "workspaces": [
                        {"workspace_id": "ws-binding", "primary": primary}
                    ],
                    "publishes": [],
                    "consumes": [],
                },
            )
            repos[name] = repo
        global_dir = self.tmp_path / "binding-global"
        with mock_patch.dict(
            os.environ,
            {
                "HEK_GLOBAL_DIR": str(global_dir),
                "HEK_WORKSPACE_BINDINGS": str(global_dir / "bindings"),
            },
        ):
            service = WorkspaceBindingService()
            # No identities yet: skipped, nothing written.
            empty = self.tmp_path / "binding-empty"
            (empty / ".git").mkdir(parents=True)
            skipped = service.sync_workspace("ws-empty", empty)
            self.assertEqual(skipped["status"], "skipped")
            self.assertIsNone(get_binding("ws-empty"))

            result = service.sync_workspace("ws-binding", base, name="Binding WS")
            self.assertEqual(result["status"], "ok", result)
            self.assertEqual(result["primary_unit_id"], "api")
            binding = get_binding("ws-binding")
            self.assertIsNotNone(binding)
            self.assertEqual(binding["name"], "Binding WS")
            self.assertEqual(binding["primary_unit_id"], "api")
            self.assertEqual(
                sorted(unit["unit_id"] for unit in binding["units"]), ["api", "web"]
            )
            unit_paths = {
                unit["unit_id"]: Path(unit["path"]).resolve()
                for unit in binding["units"]
            }
            self.assertEqual(unit_paths["api"], repos["api"].resolve())
            self.assertEqual(unit_paths["web"], repos["web"].resolve())

            self.assertTrue(service.remove_binding("ws-binding"))
            self.assertIsNone(get_binding("ws-binding"))

    def test_workspace_binding_syncs_on_enter_onboarding_and_uninstall(self) -> None:
        from hek_desktop.navigation import PageKey

        class RecordingBindingService:
            def __init__(self) -> None:
                self.synced: list[tuple[str, str, str | None]] = []
                self.removed: list[str] = []

            def sync_workspace(self, workspace_id, workspace_path, *, name=None):
                self.synced.append((workspace_id, str(workspace_path), name))
                return {"status": "ok"}

            def remove_binding(self, workspace_id):
                self.removed.append(workspace_id)
                return True

        # Multi-repo workspace enter syncs the binding.
        multi_root = self.tmp_path / "binding-sync-multi"
        for name in ("repo-a", "repo-b"):
            (multi_root / name / ".git").mkdir(parents=True)
        multi_ws = self.service.create_workspace("SyncMulti", str(multi_root))
        binding = RecordingBindingService()
        window = self._make_window(workspace_binding_service=binding)
        window.navigator.go(
            PageKey.WORKSPACE_OVERVIEW,
            workspace_id=multi_ws.workspace_id,
        )
        self.assertTrue(
            _wait(lambda: window.workspace_overview_page.state == "ready")
        )
        self.assertEqual(
            binding.synced,
            [(multi_ws.workspace_id, str(multi_root.resolve()), "SyncMulti")],
        )

        # Onboarding completion syncs again when the project reloads.
        root = self.tmp_path / "binding-sync-onboard"
        (root / ".git").mkdir(parents=True)
        ws = self.service.create_workspace("SyncOnboard", str(root))
        fake = FakeOnboardingService()
        factory = FakeSessionFactory(initial=b"agent start\r\n")
        onboarding_binding = RecordingBindingService()
        window2 = self._make_window(
            onboarding_service=fake,
            terminal_session_factory=factory,
            workspace_binding_service=onboarding_binding,
        )
        window2.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=ws.workspace_id,
            project_path=str(root),
        )
        detail = window2.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        self.assertEqual(len(onboarding_binding.synced), 1)
        detail.action_bar.onboarding_button.click()
        wizard = detail._wizard
        self.assertTrue(_wait(lambda: wizard.next_button.isEnabled()))
        wizard.next_button.click()
        self.assertTrue(_wait(lambda: wizard.apply_button.isEnabled()))
        with patch(
            "hek_desktop.components.onboarding.wizard.shutil.which",
            return_value="/fake/claude",
        ):
            wizard.apply_button.click()
            self.assertTrue(
                _wait(
                    lambda: wizard.current_step == 2
                    and wizard._agent_phase == "running"
                )
            )
        fake.checks_clean = True
        fake.agent_state_result = {
            "present": True,
            "valid": True,
            "state": "ready",
            "message": "hek check passed",
            "allowed_next": ["verifying"],
        }
        wizard._on_project_events([{"type": "onboarding.state"}])
        self.assertTrue(
            _wait(
                lambda: wizard._agent_phase == "success"
                and wizard.current_step == 2
                and wizard.applied
            )
        )
        wizard.finish_button.click()
        self.assertTrue(_wait(lambda: detail._wizard is None))
        self.assertTrue(
            _wait(lambda: len(onboarding_binding.synced) >= 2)
        )
        self.assertEqual(onboarding_binding.synced[-1][0], ws.workspace_id)

        # Uninstall completion syncs when the page reloads.
        uninstall_root = self.tmp_path / "binding-sync-uninstall"
        (uninstall_root / ".git").mkdir(parents=True)
        (uninstall_root / ".hek").mkdir()
        (uninstall_root / ".hek" / "VERSION").write_text("2.0.0", encoding="utf-8")
        ws3 = self.service.create_workspace("SyncUninstall", str(uninstall_root))
        uninstall_binding = RecordingBindingService()
        uninstall = FakeUninstallService()
        window3 = self._make_window(
            uninstall_service=uninstall,
            workspace_binding_service=uninstall_binding,
        )
        window3.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=ws3.workspace_id,
            project_path=str(uninstall_root),
        )
        detail3 = window3.project_detail_page
        self.assertTrue(_wait(lambda: detail3.state == "ready"))
        self.assertEqual(len(uninstall_binding.synced), 1)
        detail3.action_bar.uninstall_action.trigger()
        dialog = detail3._uninstall_dialog
        self.assertTrue(
            _wait(lambda: dialog.plan_result is not None and not dialog._busy)
        )
        dialog.confirm_check.setChecked(True)
        dialog.apply_button.click()
        self.assertTrue(_wait(lambda: dialog.applied))
        dialog.close_button.click()
        self.assertTrue(
            _wait(
                lambda: detail3.state == "ready"
                and detail3.hek_value.text() == "Not initialized"
            )
        )
        self.assertTrue(
            _wait(lambda: len(uninstall_binding.synced) >= 2)
        )
        self.assertEqual(uninstall_binding.synced[-1][0], ws3.workspace_id)

        # Deleting a workspace removes its Core binding.
        delete_dir = self.tmp_path / "x"
        delete_dir.mkdir()
        deleting = self.service.create_workspace("SyncDelete", str(delete_dir))
        window4 = self._make_window(workspace_binding_service=onboarding_binding)
        list_page = window4.workspace_list_page
        self.assertTrue(_wait(lambda: list_page.state == "ready"))
        list_page._open_delete_dialog(deleting.workspace_id, "SyncDelete")
        dialog2 = list_page._delete_dialog
        dialog2.confirm_button.click()
        self.assertTrue(
            _wait(lambda: deleting.workspace_id in onboarding_binding.removed)
        )

    # ── embedded terminal ─────────────────────────────────────────────────
    def test_terminal_widget_renders_output_and_forwards_keys(self) -> None:
        from PySide6.QtTest import QTest

        from hek_desktop.components.terminal.widget import TerminalWidget

        factory = FakeSessionFactory(initial=b"hello terminal\r\n$ ")
        widget = TerminalWidget(session_factory=factory)
        widget.resize(640, 320)
        widget.show()
        self.addCleanup(widget.stop_process)
        self.addCleanup(widget.close)

        captured: list[bytes] = []
        widget.output_received.connect(captured.append)
        self.assertTrue(widget.start_process(["fake-agent", "prompt"], str(self.tmp_path)))
        self.assertTrue(widget.running)
        self.assertTrue(_wait(lambda: "hello terminal" in widget.screen_text()))
        self.assertTrue(any(b"hello terminal" in chunk for chunk in captured))
        self.assertGreaterEqual(widget.columns, 20)
        self.assertGreaterEqual(widget.rows, 5)

        widget.setFocus()
        QTest.keyClicks(widget, "abc")
        QTest.keyClick(widget, Qt.Key.Key_Return)
        QTest.keyClick(widget, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClick(widget, Qt.Key.Key_Up)
        # Shift+Tab must send reverse-tab (used by agent TUIs to switch modes).
        QTest.keyClick(widget, Qt.Key.Key_Tab, Qt.KeyboardModifier.ShiftModifier)
        QTest.keyClick(widget, Qt.Key.Key_Up, Qt.KeyboardModifier.ShiftModifier)
        QTest.keyClick(widget, Qt.Key.Key_Right, Qt.KeyboardModifier.ControlModifier)
        session = factory.created[0]
        self.assertEqual(
            bytes(session.written),
            b"abc\r\x03\x1b[A\x1b[Z\x1b[1;2A\x1b[1;5C",
        )
        self.assertEqual(session.argv, ["fake-agent", "prompt"])
        self.assertEqual(session.cwd, str(self.tmp_path))

        widget.stop_process()
        self.assertFalse(widget.running)
        self.assertTrue(session.terminated)
        self.assertTrue(session.closed)

    def test_terminal_stop_process_drains_buffered_and_queued_output(self) -> None:
        from hek_desktop.components.terminal.widget import TerminalWidget

        factory = FakeSessionFactory(initial=b"start\r\n")
        widget = TerminalWidget(session_factory=factory)
        widget.resize(640, 320)
        widget.show()
        self.addCleanup(widget.stop_process)
        self.addCleanup(widget.close)
        self.assertTrue(widget.start_process(["fake-agent"], str(self.tmp_path)))
        self.assertTrue(_wait(lambda: "start" in widget.screen_text()))
        session = factory.created[0]
        # Queue final output and stop immediately before the event loop can
        # render it; shutdown must drain the PTY buffer instead of dropping it.
        session.push("final tail before exit\r\n")
        widget.stop_process()
        self.assertFalse(widget.running)
        self.assertTrue(session.terminated or session.closed)
        self.assertTrue(_wait(lambda: "final tail before exit" in widget.screen_text()))

    def test_terminal_selection_copy_and_double_click(self) -> None:
        from PySide6.QtCore import QEvent, QPointF
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtTest import QTest

        from hek_desktop.components.terminal.widget import TerminalWidget, _PAD_X, _PAD_Y

        factory = FakeSessionFactory(initial=b"hello world\r\nsecond line\r\n$ ")
        widget = TerminalWidget(session_factory=factory)
        widget.resize(640, 320)
        widget.show()
        self.addCleanup(widget.stop_process)
        self.addCleanup(widget.close)
        self.assertTrue(widget.start_process(["fake-agent"], str(self.tmp_path)))
        self.assertTrue(_wait(lambda: "hello world" in widget.screen_text()))
        session = factory.created[0]

        def point(col: int, row: int) -> QPointF:
            return QPointF(
                _PAD_X + (col + 0.5) * widget._cell_w,
                _PAD_Y + (row + 0.5) * widget._cell_h,
            )

        def send(kind, pos, button, buttons) -> None:
            global_pos = QPointF(widget.mapToGlobal(pos.toPoint()))
            event = QMouseEvent(
                kind,
                pos,
                global_pos,
                button,
                buttons,
                Qt.KeyboardModifier.NoModifier,
            )
            QApplication.sendEvent(widget, event)

        # Drag-select from row 0 col 0 through row 1 col 4.
        send(
            QEvent.Type.MouseButtonPress,
            point(0, 0),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
        )
        send(
            QEvent.Type.MouseMove,
            point(4, 1),
            Qt.MouseButton.NoButton,
            Qt.MouseButton.LeftButton,
        )
        send(
            QEvent.Type.MouseButtonRelease,
            point(4, 1),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.NoButton,
        )
        self.assertTrue(widget.has_selection)
        self.assertEqual(widget.selected_text(), "hello world\nsecon")

        # Ctrl+C with a selection copies instead of sending SIGINT.
        QTest.keyClick(widget, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        clipboard = QApplication.clipboard()
        self.assertEqual(clipboard.text(), "hello world\nsecon")
        self.assertEqual(bytes(session.written), b"")

        # Double-click selects the word under the cursor; Ctrl+Shift+C copies it.
        send(
            QEvent.Type.MouseButtonDblClick,
            point(7, 0),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
        )
        self.assertEqual(widget.selected_text(), "world")
        QTest.keyClick(
            widget,
            Qt.Key.Key_C,
            Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier,
        )
        self.assertEqual(clipboard.text(), "world")

        # Copying still works after the process has exited.
        widget._on_session_ended()
        QTest.keyClick(widget, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(clipboard.text(), "world")

        # Select-all and plain click to clear selection.
        widget.select_all()
        self.assertIn("hello world", widget.selected_text())
        self.assertIn("second line", widget.selected_text())
        send(
            QEvent.Type.MouseButtonPress,
            point(0, 2),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
        )
        send(
            QEvent.Type.MouseButtonRelease,
            point(0, 2),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.NoButton,
        )
        self.assertFalse(widget.has_selection)

        # Without a selection, Ctrl+C still sends the interrupt character.
        widget._running = True
        QTest.keyClick(widget, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(bytes(session.written), b"\x03")

    def test_terminal_scrollback_and_private_csi_ignore(self) -> None:
        from PySide6.QtCore import QPoint, QPointF
        from PySide6.QtGui import QWheelEvent
        from PySide6.QtTest import QTest

        from hek_desktop.components.terminal.widget import TerminalWidget

        widget = TerminalWidget(cols=40, rows=8)
        widget.resize(560, 240)
        widget.show()
        self.addCleanup(widget.close)
        # Private CSI ending in 'm' (modifyOtherKeys) must not enable underline.
        widget.feed_data("\x1b[>4;2mplain text\r\n")
        screen = widget._screen
        self.assertIsNotNone(screen)
        for x in range(10):
            self.assertFalse(screen.buffer[0][x].underscore)
        # Split across chunks to exercise the pending-sequence filter.
        widget.feed_data("\x1b[>")
        widget.feed_data("4;2msecond line\r\n")
        for x in range(11):
            self.assertFalse(screen.buffer[1][x].underscore)
        # Real SGR underline is still honoured.
        widget.feed_data("\x1b[4munderlined\x1b[0m\r\n")
        self.assertTrue(screen.buffer[2][0].underscore)
        self.assertFalse(screen.buffer[2][10].underscore)

        for index in range(1, 41):
            widget.feed_data(f"log line {index:02d}\r\n")
        self.assertGreater(widget.scrollback_length, 0)
        self.assertEqual(widget.scroll_offset, 0)
        self.assertIn("log line 40", widget.viewport_text())

        # Wheel up/down scrolls history smoothly.
        def wheel(delta: int) -> None:
            event = QWheelEvent(
                QPointF(20, 20),
                QPointF(20, 20),
                QPoint(),
                QPoint(0, delta),
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
                Qt.ScrollPhase.NoScrollPhase,
                False,
            )
            QApplication.sendEvent(widget, event)

        wheel(120)
        self.assertEqual(widget.scroll_offset, 3)
        self.assertNotIn("log line 40", widget.viewport_text())
        wheel(-120)
        self.assertEqual(widget.scroll_offset, 0)
        self.assertIn("log line 40", widget.viewport_text())

        # Keyboard page scrolling works even after the process exited.
        widget.scroll_up(6)
        self.assertEqual(widget.scroll_offset, 6)
        self.assertIn("log line 30", widget.viewport_text())
        QTest.keyClick(widget, Qt.Key.Key_PageDown)
        self.assertEqual(widget.scroll_offset, 0)

        # Dragging the scrollbar thumb scrubs through history too.
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QMouseEvent

        geometry = widget._scrollbar_geometry()
        self.assertIsNotNone(geometry)
        track_top, track_h, _thumb_y, thumb_h = geometry
        bar_x = widget.width() - 10.0

        def mouse(kind, y, button, buttons) -> None:
            pos = QPointF(bar_x, y)
            global_pos = QPointF(widget.mapToGlobal(pos.toPoint()))
            QApplication.sendEvent(
                widget,
                QMouseEvent(
                    kind,
                    pos,
                    global_pos,
                    button,
                    buttons,
                    Qt.KeyboardModifier.NoModifier,
                ),
            )

        mouse(
            QEvent.Type.MouseButtonPress,
            track_top,
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
        )
        self.assertTrue(widget._scrollbar_dragging)
        self.assertEqual(widget.scroll_offset, widget.scrollback_length)
        mouse(
            QEvent.Type.MouseMove,
            track_top + track_h,
            Qt.MouseButton.NoButton,
            Qt.MouseButton.LeftButton,
        )
        self.assertEqual(widget.scroll_offset, 0)
        mouse(
            QEvent.Type.MouseButtonRelease,
            track_top + track_h,
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.NoButton,
        )
        self.assertFalse(widget._scrollbar_dragging)

        # Selecting history copies the scrolled-off lines too.
        widget.select_all()
        text = widget.selected_text()
        self.assertIn("log line 01", text)
        self.assertIn("log line 40", text)
        self.assertIn("plain text", text)

    def test_terminal_wide_cjk_text_is_not_truncated_or_spaced(self) -> None:
        from hek_desktop.components.terminal.widget import TerminalWidget

        widget = TerminalWidget(cols=30, rows=6)
        widget.resize(480, 200)
        widget.show()
        self.addCleanup(widget.close)
        widget.feed_data("中文测试：HEK 接入\r\n全角符号，句号。\r\n")
        # pyte stores a blank stub cell after every wide character.
        self.assertEqual(widget._screen.buffer[0][0].data, "中")
        self.assertEqual(widget._screen.buffer[0][1].data, "")
        lines = widget.viewport_text().splitlines()
        self.assertEqual(lines[0], "中文测试：HEK 接入")
        self.assertEqual(lines[1], "全角符号，句号。")
        widget.select_all()
        selected = widget.selected_text()
        self.assertIn("中文测试：HEK 接入", selected)
        self.assertIn("全角符号，句号。", selected)
        # Ensure the widget paints wide glyphs without errors.
        widget.grab()

    def test_terminal_screen_text_survives_orphaned_wide_char_stub(self) -> None:
        from hek_desktop.components.terminal.widget import TerminalWidget

        widget = TerminalWidget(cols=20, rows=5)
        # Overwriting the leading cell of a wide character leaves a pyte stub
        # cell (data "") behind; pyte's own Screen.display raises IndexError on
        # it, but screen_text() must stay safe for the wizard's output slot.
        widget.feed_data("中文".encode("utf-8"))
        widget.feed_data(b"\r")
        widget.feed_data(b"a")
        self.assertEqual(widget._screen.buffer[0][1].data, "")
        text = widget.screen_text()
        self.assertIn("a文", text)
        lines = widget.display_lines()
        self.assertEqual(len(lines), widget._screen.lines)

    def test_real_pty_session_runs_simple_command(self) -> None:
        import sys

        from hek_desktop.components.terminal.widget import TerminalWidget

        widget = TerminalWidget()
        widget.resize(640, 320)
        widget.show()
        self.addCleanup(widget.stop_process)
        self.addCleanup(widget.close)
        ok = widget.start_process(
            [sys.executable, "-u", "-c", "print('pty-ok')"], str(self.tmp_path)
        )
        self.assertTrue(ok)
        self.assertTrue(_wait(lambda: "pty-ok" in widget.screen_text(), timeout=6.0))
        widget.stop_process()
        self.assertFalse(widget.running)

    # ── settings window ───────────────────────────────────────────────────
    def test_settings_page_navigation_and_back_returns_previous_page(self) -> None:
        from hek_desktop.i18n import set_language
        from hek_desktop.navigation import PageKey

        window = self._make_window()
        window.workspace_list_page.settings_button.click()
        self.assertTrue(_wait(lambda: window.navigator.current == PageKey.SETTINGS))
        settings_page = window.settings_page
        self.assertTrue(settings_page.isVisible())
        self.assertIn(settings_page, [window.stack.widget(i) for i in range(window.stack.count())])
        self.assertEqual(settings_page.back_button.toolTip(), "Back")
        self.assertEqual(settings_page.title_label.text(), "Settings")
        self.assertEqual(window.windowTitle(), "Settings")

        self.assertEqual(settings_page.section_list.count(), 3)
        self.assertEqual(settings_page.section_list.item(2).text(), "General Gates")
        self.assertEqual(settings_page.section_list.item(0).text(), "Global Settings")
        self.assertEqual(settings_page.section_list.item(1).text(), "Workspace Settings")
        settings_page.select_section(1)
        self.assertEqual(settings_page.content_stack.currentIndex(), 1)

        # Back returns to the previous page and reopening preserves section state.
        settings_page.back_button.click()
        self.assertTrue(_wait(lambda: window.navigator.current == PageKey.WORKSPACE_LIST))
        self.assertEqual(window.windowTitle(), "")
        window.workspace_list_page.settings_button.click()
        self.assertTrue(_wait(lambda: window.navigator.current == PageKey.SETTINGS))
        self.assertIs(window.settings_page, settings_page)
        self.assertEqual(settings_page.current_section, 1)
        # Language switch retranslates the page title/back tooltip live.
        set_language("zh-CN")
        self.assertEqual(settings_page.title_label.text(), "设置")
        self.assertEqual(settings_page.back_button.toolTip(), "返回")
        set_language("en")
        settings_page.back_button.click()
        self.assertTrue(_wait(lambda: window.navigator.current == PageKey.WORKSPACE_LIST))

    # ── i18n ──────────────────────────────────────────────────────────────
    def test_theme_setting_default_light_dark_switch_and_persistence(self) -> None:
        from hek_desktop.i18n import set_language
        from hek_desktop.theme import (
            DARK_M3,
            KEY_THEME,
            LIGHT_M3,
            M3,
            current_theme,
            set_theme,
        )
        from hek_desktop.ui import style as style_mod
        from hek_desktop.navigation import PageKey

        window = self._make_window()
        self.assertEqual(current_theme(), "light")
        self.assertEqual(M3["surface"], LIGHT_M3["surface"])
        self.assertIn(LIGHT_M3["surface"], style_mod.APP_QSS)

        window.workspace_list_page.settings_button.click()
        self.assertTrue(_wait(lambda: window.navigator.current == PageKey.SETTINGS))
        settings_win = window.settings_page
        self.assertEqual(settings_win.theme_combo.currentData(), "light")
        self.assertEqual(settings_win.theme_combo.itemText(0), "Light")
        self.assertEqual(settings_win.theme_combo.itemText(1), "Dark")

        # Switch to dark live: tokens, stylesheet, palette and setting update.
        dark_index = settings_win.theme_combo.findData("dark")
        settings_win.theme_combo.setCurrentIndex(dark_index)
        self.assertEqual(current_theme(), "dark")
        self.assertEqual(self.settings.value(KEY_THEME), "dark")
        self.assertEqual(M3["surface"], DARK_M3["surface"])
        self.assertIn(DARK_M3["surface"], style_mod.APP_QSS)
        self.assertIn(
            f'QLabel[m3Color="on_surface_variant"] {{ color: {DARK_M3["on_surface_variant"]};',
            style_mod.APP_QSS,
        )
        self.assertEqual(
            self.app.palette().window().color().name(),
            DARK_M3["surface"].lower(),
        )

        # Theme labels follow language switching.
        zh_index = settings_win.language_combo.findData("zh-CN")
        settings_win.language_combo.setCurrentIndex(zh_index)
        self.assertEqual(settings_win.theme_combo.itemText(0), "浅色")
        self.assertEqual(settings_win.theme_combo.itemText(1), "深色")
        set_language("en")
        self.assertEqual(settings_win.theme_combo.itemText(0), "Light")

        # Persisted theme is restored on startup.
        window.close()
        window.deleteLater()
        QApplication.processEvents()
        set_theme("light")
        window2 = self._make_window(settings=self.settings)
        self.assertEqual(current_theme(), "dark")
        self.assertEqual(M3["surface"], DARK_M3["surface"])
        window2.workspace_list_page.settings_button.click()
        self.assertTrue(_wait(lambda: window2.navigator.current == PageKey.SETTINGS))
        settings_win2 = window2.settings_page
        self.assertEqual(settings_win2.theme_combo.currentData(), "dark")
        light_index = settings_win2.theme_combo.findData("light")
        settings_win2.theme_combo.setCurrentIndex(light_index)
        self.assertEqual(current_theme(), "light")
        self.assertEqual(self.settings.value(KEY_THEME), "light")
        self.assertEqual(M3["surface"], LIGHT_M3["surface"])

    def test_invalid_stored_theme_falls_back_to_light(self) -> None:
        from hek_desktop.theme import KEY_THEME, current_theme

        self.settings.setValue(KEY_THEME, "sepia")
        self.settings.sync()
        window = self._make_window()
        self.assertIsNotNone(window)
        self.assertEqual(current_theme(), "light")

    def test_i18n_default_english_and_switchable_in_settings(self) -> None:
        from hek_desktop.i18n import KEY_LANGUAGE, current_language
        from hek_desktop.navigation import PageKey

        window = self._make_window()
        page = window.workspace_list_page
        self.assertTrue(_wait(lambda: page.state == "empty"))
        self.assertEqual(current_language(), "en")
        self.assertIsNone(self.settings.value(KEY_LANGUAGE))
        self.assertEqual(page.title_label.text(), "Workspaces")
        self.assertEqual(page.new_button.toolTip(), "New Workspace")
        self.assertEqual(page.empty_title_label.text(), "No workspaces yet")
        self.assertEqual(page.settings_button.toolTip(), "Settings")
        self.assertEqual(window._file_menu.title(), "File")
        self.assertEqual(window.workspace_overview_page.switch_button.toolTip(), "Switch Workspace")

        page.settings_button.click()
        self.assertTrue(_wait(lambda: window.navigator.current == PageKey.SETTINGS))
        settings_win = window.settings_page
        self.assertEqual(settings_win.title_label.text(), "Settings")
        self.assertEqual(settings_win.language_combo.currentData(), "en")
        self.assertEqual(settings_win.section_list.item(0).text(), "Global Settings")

        index = settings_win.language_combo.findData("zh-CN")
        self.assertGreaterEqual(index, 0)
        settings_win.language_combo.setCurrentIndex(index)
        QApplication.processEvents()

        self.assertEqual(current_language(), "zh-CN")
        self.assertEqual(self.settings.value(KEY_LANGUAGE), "zh-CN")
        self.assertEqual(page.title_label.text(), "工作区")
        self.assertEqual(page.new_button.toolTip(), "新建工作区")
        self.assertEqual(page.empty_title_label.text(), "还没有工作区")
        self.assertEqual(page.settings_button.toolTip(), "设置")
        self.assertEqual(window._file_menu.title(), "文件")
        self.assertEqual(settings_win.title_label.text(), "设置")
        self.assertEqual(settings_win.section_list.item(0).text(), "全局设置")
        self.assertEqual(settings_win.section_list.item(1).text(), "工作区设置")
        self.assertEqual(window.workspace_overview_page.switch_button.toolTip(), "切换工作区")

        # Persisted: a new window starts in Chinese.
        window2 = self._make_window()
        self.assertEqual(current_language(), "zh-CN")
        self.assertEqual(window2.workspace_list_page.title_label.text(), "工作区")
        self.assertEqual(window2.workspace_list_page.new_button.toolTip(), "新建工作区")
        self.assertEqual(window2.workspace_list_page.settings_button.toolTip(), "设置")

    def test_agent_working_language_setting_and_prompt_instruction(self) -> None:
        from hek_desktop.i18n import KEY_LANGUAGE
        from hek_desktop.navigation import PageKey
        from hek_desktop.services.agent_language import (
            KEY_AGENT_LANGUAGE,
            agent_language_instruction,
            append_agent_language_instruction,
            current_agent_language,
            resolve_agent_language,
            set_agent_language,
        )
        # Default: follow the interface language.
        self.assertEqual(resolve_agent_language("en"), "en")
        self.assertIn("Communication language: English", agent_language_instruction("en"))
        self.assertEqual(resolve_agent_language("zh-CN"), "zh-CN")
        self.assertIn(
            "Communication language: Simplified Chinese (简体中文)",
            agent_language_instruction("zh-CN"),
        )
        self.assertIn(
            "Communication language: English",
            append_agent_language_instruction("Verify the upgrade."),
        )

        window = self._make_window()
        page = window.workspace_list_page
        self.assertTrue(_wait(lambda: page.state == "empty"))
        page.settings_button.click()
        self.assertTrue(_wait(lambda: window.navigator.current == PageKey.SETTINGS))
        settings_win = window.settings_page
        combo = settings_win.agent_language_combo
        self.assertEqual(combo.currentData(), "auto")
        self.assertEqual(combo.currentText(), "Follow interface language")
        self.assertEqual(settings_win.global_section.agent_language_label.text(), "Agent working language")
        # Global Settings combos use the "medium" combo size with a consistent
        # width so long labels are never clipped.
        for widget in (
            settings_win.language_combo,
            settings_win.agent_language_combo,
            settings_win.theme_combo,
        ):
            self.assertEqual(widget.size_name, "medium")
            self.assertEqual(widget.font().pixelSize(), 14)
            self.assertEqual(widget.width(), 260)
            self.assertGreaterEqual(
                widget.width(),
                widget.fontMetrics().horizontalAdvance(widget.currentText()) + 48,
            )
            self.assertEqual(widget.view().font().pixelSize(), 14)

        # MaterialComboBox supports large / medium / small sizes.
        from hek_desktop.ui.widgets import MaterialComboBox

        expected_sizes = {"large": 16, "medium": 14, "small": 12}
        for size_name, pixel_size in expected_sizes.items():
            box = MaterialComboBox(size=size_name)
            self.assertEqual(box.size_name, size_name)
            self.assertEqual(box.font().pixelSize(), pixel_size)
            self.assertEqual(box.view().font().pixelSize(), pixel_size)
            self.assertEqual(box.property("comboSize"), size_name)
        box.set_size("large")
        self.assertEqual(box.size_name, "large")
        self.assertEqual(box.font().pixelSize(), 16)
        box.set_size("bogus")
        self.assertEqual(box.size_name, "medium")
        settings_panel = settings_win.gates_panel
        self.assertEqual(settings_panel.preset_combo.size_name, "small")
        self.assertEqual(settings_panel.group_combo.size_name, "small")
        self.assertEqual(settings_panel.search_field.size_name, "small")
        self.assertEqual(settings_panel.search_field.font().pixelSize(), 12)

        # Line edits and search fields support large / medium / small sizes.
        from hek_desktop.ui.widgets import MaterialLineEdit, MaterialSearchField

        for size_name, pixel_size in expected_sizes.items():
            edit = MaterialLineEdit(size=size_name)
            self.assertEqual(edit.size_name, size_name)
            self.assertEqual(edit.font().pixelSize(), pixel_size)
            self.assertEqual(edit.property("inputSize"), size_name)
            search = MaterialSearchField(size=size_name, placeholder="Find")
            self.assertEqual(search.size_name, size_name)
            self.assertEqual(search.font().pixelSize(), pixel_size)
            self.assertTrue(search.property("searchField"))
            self.assertEqual(search.placeholderText(), "Find")
            self.assertFalse(search.clear_action.isVisible())
            search.setText("abc")
            self.assertTrue(search.clear_action.isVisible())
            search.clear()
            self.assertEqual(search.text(), "")
        edit.set_size("large")
        self.assertEqual(edit.size_name, "large")
        self.assertEqual(edit.font().pixelSize(), 16)
        edit.set_size("bogus")
        self.assertEqual(edit.size_name, "medium")

        # Pick an explicit agent language independent of the UI language.
        combo.setCurrentIndex(combo.findData("zh-CN"))
        QApplication.processEvents()
        self.assertEqual(current_agent_language(), "zh-CN")
        self.assertEqual(self.settings.value(KEY_AGENT_LANGUAGE), "zh-CN")
        self.assertEqual(resolve_agent_language("en"), "zh-CN")

        # Switching UI language localizes the labels but keeps the explicit choice.
        index = settings_win.language_combo.findData("zh-CN")
        settings_win.language_combo.setCurrentIndex(index)
        QApplication.processEvents()
        self.assertEqual(current_agent_language(), "zh-CN")
        self.assertEqual(settings_win.global_section.agent_language_label.text(), "Agent 工作语言")
        self.assertEqual(combo.itemText(combo.findData("auto")), "跟随界面语言")
        self.assertEqual(self.settings.value(KEY_LANGUAGE), "zh-CN")

        # Back to "auto" follows the active UI language (now Chinese).
        combo.setCurrentIndex(combo.findData("auto"))
        QApplication.processEvents()
        self.assertEqual(current_agent_language(), "auto")
        self.assertEqual(self.settings.value(KEY_AGENT_LANGUAGE), "auto")
        self.assertEqual(resolve_agent_language(), "zh-CN")

        # A new window restores the persisted preference.
        combo.setCurrentIndex(combo.findData("en"))
        QApplication.processEvents()
        set_agent_language("auto")
        window2 = self._make_window()
        self.assertEqual(current_agent_language(), "en")
        self.assertEqual(window2.workspace_list_page.title_label.text(), "工作区")

        # Prompt fragment does not duplicate when already present.
        once = append_agent_language_instruction("Prompt")
        self.assertEqual(
            append_agent_language_instruction(once).count("Communication language:"),
            1,
        )

        # Onboarding launches the agent with the configured working language.
        self.settings.setValue(KEY_AGENT_LANGUAGE, "zh-CN")
        self.settings.sync()
        set_agent_language("zh-CN")
        fake = FakeOnboardingService()
        factory = FakeSessionFactory(initial=b"agent start\r\n")
        _root, _window, detail, wizard = self._start_onboarding_running(
            "agent-working-language-repo", fake, factory
        )
        prompt = factory.created[0].argv[1]
        self.assertIn(
            "Communication language: Simplified Chinese (简体中文)", prompt
        )
        wizard._dispose_terminal()

    def test_unknown_stored_language_falls_back_to_english(self) -> None:
        from hek_desktop.i18n import KEY_LANGUAGE, current_language

        self.settings.setValue(KEY_LANGUAGE, "fr")
        self.settings.sync()
        window = self._make_window()
        self.assertEqual(current_language(), "en")
        self.assertEqual(window.workspace_list_page.new_button.toolTip(), "New Workspace")

    # ── startup & close persistence ───────────────────────────────────────
    def test_startup_always_opens_workspace_list_for_user_choice(self) -> None:
        from hek_desktop.navigation import PageKey
        from hek_desktop.windows.main_window import KEY_LAST_WORKSPACE

        workspace = self.service.create_workspace("Restored", str(self.tmp_path))
        self.settings.setValue(KEY_LAST_WORKSPACE, workspace.workspace_id)
        self.settings.sync()

        window = self._make_window()
        self.assertEqual(window.navigator.current, PageKey.WORKSPACE_LIST)
        list_page = window.workspace_list_page
        self.assertTrue(_wait(lambda: list_page.state == "ready"))
        self.assertEqual(self.service.calls, [("list",)])

    def test_startup_ignores_stale_last_workspace_id(self) -> None:
        from hek_desktop.navigation import PageKey
        from hek_desktop.windows.main_window import KEY_LAST_WORKSPACE

        self.settings.setValue(KEY_LAST_WORKSPACE, "ws-gone")
        self.settings.sync()

        window = self._make_window()
        self.assertEqual(window.navigator.current, PageKey.WORKSPACE_LIST)
        self.assertTrue(_wait(lambda: window.workspace_list_page.state == "empty"))
        self.assertEqual(window.statusBar().currentMessage(), "")
        self.assertEqual(self.service.calls, [("list",)])

    def test_close_saves_geometry_splitters_and_last_workspace(self) -> None:
        from PySide6.QtCore import QSize

        from hek_desktop.navigation import PageKey
        from hek_desktop.windows.main_window import (
            KEY_GEOMETRY,
            KEY_LAST_WORKSPACE,
            KEY_SPLITTER_SIZES,
        )

        workspace = self.service.create_workspace("Persisted", str(self.tmp_path))
        window = self._make_window()
        page = window.workspace_list_page
        self.assertTrue(_wait(lambda: page.state == "ready"))
        self._row_for(page, workspace.workspace_id).enter_button.click()
        self.assertEqual(window.navigator.current, PageKey.WORKSPACE_OVERVIEW)
        window.resize(960, 720)
        QApplication.processEvents()
        expected_size = window.size()
        window.close()

        self.assertEqual(self.settings.value(KEY_LAST_WORKSPACE), workspace.workspace_id)
        self.assertIsNotNone(self.settings.value(KEY_GEOMETRY))
        self.assertIsNotNone(self.settings.value(KEY_SPLITTER_SIZES))
        self.assertEqual(self.settings.value(KEY_SPLITTER_SIZES), "[]")

        # New window restores geometry but still shows the workspace chooser.
        service2 = SpyService(self.store_path)
        window2 = self._make_window(service=service2)
        self.assertEqual(window2.navigator.current, PageKey.WORKSPACE_LIST)
        list_page2 = window2.workspace_list_page
        self.assertTrue(_wait(lambda: list_page2.state == "ready"))
        self.assertEqual(window2.size(), expected_size)
        self.assertEqual(list_page2.list_widget.count(), 1)

    def test_external_workspace_argument_opens_detail(self) -> None:
        from hek_desktop.navigation import PageKey

        workspace = self.service.create_workspace("External", str(self.tmp_path))
        window = self._make_window()
        window.handle_external_args(["--workspace", workspace.workspace_id])
        self.assertEqual(window.navigator.current, PageKey.WORKSPACE_OVERVIEW)
        self.assertTrue(_wait(lambda: window.workspace_overview_page.state == "ready"))

    # ── single instance ───────────────────────────────────────────────────
    def test_single_instance_forwards_args_to_primary(self) -> None:
        from hek_desktop.single_instance import SingleInstanceGuard

        key = f"hek-test-{uuid.uuid4().hex}"
        primary = SingleInstanceGuard(key)
        secondary = SingleInstanceGuard(key)
        self.addCleanup(secondary.close)
        self.addCleanup(primary.close)

        self.assertTrue(primary.try_acquire(["--workspace", "ws-1"]))
        received: list[list[str]] = []
        primary.message_received.connect(received.append)

        self.assertFalse(secondary.try_acquire(["--workspace", "ws-1"]))
        self.assertTrue(_wait(lambda: received == [["--workspace", "ws-1"]]))

    def test_single_instance_reacquires_after_close(self) -> None:
        from hek_desktop.single_instance import SingleInstanceGuard

        key = f"hek-test-{uuid.uuid4().hex}"
        first = SingleInstanceGuard(key)
        self.assertTrue(first.try_acquire([]))
        first.close()
        second = SingleInstanceGuard(key)
        self.addCleanup(second.close)
        self.assertTrue(second.try_acquire([]))

    # ── structural constraints ────────────────────────────────────────────
    def test_workflow_profile_create_dialog_and_detail_views(self) -> None:
        from hek_desktop.components.lifecycle import RequirementDraftForm

        form = RequirementDraftForm()
        form.set_members([("D:/work/api", "api"), ("D:/work/web", "web")])
        form.name_field.setText("profile-demo")
        self.assertEqual(form.selected_profile, "standard")
        self.assertTrue(form.member_list.isEnabled())
        form.profile_selector.set_selected_profile("simple")
        self.assertEqual(form.selected_profile, "simple")
        self.assertFalse(form.member_list.isEnabled())
        self.assertIn("single-project", form.members_hint.text())
        self.assertIn("harness-quick", form.helper_label.text())
        form.profile_selector.set_selected_profile("standard")
        self.assertTrue(form.member_list.isEnabled())
        self.assertIn("harness-engineering", form.helper_label.text())
        form.deleteLater()

        fake = FakeLifecycleService()
        fake.requirements = [
            _fake_requirement("simple-req", local=True, profile="simple", next_phase="EXECUTE")
        ]
        _root, window, overview = self._open_lifecycle_section(fake, "profiles-simple")
        page = self._open_requirement_detail(window, overview, "simple-req")
        view = page.detail_view
        self.assertEqual(view.profile_badge.profile, "simple")
        self.assertTrue(view.rules_card.isVisible())
        self.assertFalse(view.reflection_panel.isVisible())
        self.assertFalse(view.approve_button.isVisible())
        self.assertFalse(view.review_gates_button.isVisible())
        self.assertTrue(view.upgrade_button.isVisible())
        self.assertEqual(
            [step["phase"] for step in view.stage_stepper.steps],
            ["PROPOSE", "EXECUTE", "ARCHIVE"],
        )
        page.back_button.click()
        self.assertTrue(
            _wait(
                lambda: window.navigator.current
                == __import__("hek_desktop.navigation", fromlist=["PageKey"]).PageKey.WORKSPACE_OVERVIEW
                and overview.state == "ready"
            )
        )

        fake.requirements = [
            _fake_requirement("standard-req", local=True, profile="standard", next_phase="REVIEW")
        ]
        overview._lifecycle_controller.reload()
        self.assertTrue(_wait(lambda: overview._lifecycle_controller.state == "ready"))
        page = self._open_requirement_detail(window, overview, "standard-req")
        view = page.detail_view
        self.assertEqual(view.profile_badge.profile, "standard")
        self.assertTrue(view.reflection_panel.isVisible())
        self.assertFalse(view.rules_card.isVisible())
        self.assertFalse(view.approve_button.isVisible())
        self.assertTrue(view.review_gates_button.isVisible())
        self.assertTrue(view.upgrade_button.isVisible())
        self.assertEqual(view.reflection_panel.design_row.title_label.text(), "Design reflection")
        page.back_button.click()
        self.assertTrue(
            _wait(
                lambda: window.navigator.current
                == __import__("hek_desktop.navigation", fromlist=["PageKey"]).PageKey.WORKSPACE_OVERVIEW
                and overview.state == "ready"
            )
        )

        fake.requirements = [
            _fake_requirement("strict-req", local=True, profile="strict", next_phase="EXECUTE")
        ]
        overview._lifecycle_controller.reload()
        self.assertTrue(_wait(lambda: overview._lifecycle_controller.state == "ready"))
        page = self._open_requirement_detail(window, overview, "strict-req")
        view = page.detail_view
        self.assertEqual(view.profile_badge.profile, "strict")
        self.assertTrue(view.approve_button.isVisible())
        self.assertFalse(view.upgrade_button.isVisible())
        self.assertTrue(view.reflection_panel.isVisible())

    def test_upgrade_profile_dialog_applies_and_updates_detail(self) -> None:
        fake = FakeLifecycleService()
        fake.requirements = [
            _fake_requirement("upgrade-req", local=True, profile="simple", next_phase="EXECUTE")
        ]
        _root, window, overview = self._open_lifecycle_section(fake, "profile-upgrade")
        page = self._open_requirement_detail(window, overview, "upgrade-req")
        view = page.detail_view
        controller = page._controller
        view.upgrade_button.click()
        dialog = controller._upgrade_dialog
        self.assertIsNotNone(dialog)
        self.assertEqual(dialog.current_profile, "simple")
        self.assertEqual(dialog.target_profile, "standard")
        dialog.confirm_button.click()
        self.assertTrue(
            _wait(
                lambda: (
                    "apply_workflow_upgrade",
                    str((self.tmp_path / "profile-upgrade").resolve()),
                    "plan-upgrade-req",
                )
                in fake.calls
            )
        )
        self.assertTrue(_wait(lambda: controller._upgrade_dialog is None))
        self.assertTrue(_wait(lambda: view.profile_badge.profile == "standard"))
        self.assertIn("upgraded", view.result_label.text())
        self.assertTrue(view.reflection_panel.isVisible())
        self.assertTrue(view.review_gates_button.isVisible())
        self.assertTrue(
            _wait(
                lambda: next(
                    (
                        item
                        for item in fake.requirements
                        if item.get("requirement_id") == "upgrade-req"
                    ),
                    {},
                ).get("workflow", {}).get("profile")
                == "standard"
            )
        )

        # Failed plan keeps the dialog open with an error and does not change profile.
        fake.upgrade_status = "blocked"
        view.upgrade_button.click()
        dialog = controller._upgrade_dialog
        self.assertIsNotNone(dialog)
        dialog.confirm_button.click()
        self.assertTrue(_wait(lambda: "upgrade blocked" in dialog.helper_label.text()))
        self.assertTrue(dialog.isVisible())
        self.assertEqual(view.profile_badge.profile, "standard")
        dialog.reject()
        self.assertTrue(_wait(lambda: controller._upgrade_dialog is None))

    def test_agent_dock_launches_agent_and_answers_prompt(self) -> None:
        from unittest.mock import patch

        from hek_desktop.navigation import PageKey

        fake = FakeLifecycleService()
        fake.requirements = [
            _fake_requirement("agent-req", local=True, profile="standard", next_phase="REVIEW")
        ]
        root = self.tmp_path / "agent-dock"
        (root / ".git").mkdir(parents=True)
        (root / ".hek" / "project").mkdir(parents=True)
        (root / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        (root / ".hek" / "project" / "agent-policy.yaml").write_text(
            "schema_version: 1\nagent: claude\n", encoding="utf-8"
        )
        workspace = self.service.create_workspace("AgentDock", str(root))
        requests = FakeDesktopRequestService()
        factory = FakeSessionFactory(initial=b"agent ready\r\n")
        window = self._make_window(
            lifecycle_service=fake,
            desktop_request_service=requests,
            terminal_session_factory=factory,
        )
        window.navigator.go(
            PageKey.WORKSPACE_OVERVIEW, workspace_id=workspace.workspace_id
        )
        overview = window.workspace_overview_page
        self.assertTrue(_wait(lambda: overview.state == "ready"))
        self.assertTrue(
            _wait(lambda: overview._lifecycle_controller.state == "ready")
        )
        page = self._open_requirement_detail(window, overview, "agent-req")
        dock = page.agent_dock
        controller = page._controller
        self.assertEqual(dock.agent_name, "Claude Code")
        self.assertIn("agent-req", dock.context_label.text())
        with patch(
            "hek_desktop.pages.lifecycle_controller.shutil.which",
            return_value="/fake/claude",
        ):
            dock.set_draft("请生成 review 反思")
            dock.send_button.click()
            self.assertTrue(_wait(lambda: len(factory.created) == 1))
        session = factory.created[0]
        self.assertEqual(session.argv[0], "claude")
        self.assertTrue(any("agent-req" in item for item in session.argv))
        self.assertEqual(dock.status, "running")
        self.assertEqual(dock.events[0]["type"], "user")
        self.assertTrue(any(item.get("type") == "stream" for item in dock.events))
        self.assertTrue(any(item.get("type") == "activity" for item in dock.events))
        self.assertTrue(controller._agent_busy)
        session.push("streaming agent output line\r\n")
        self.assertTrue(
            _wait(
                lambda: any(
                    item.get("type") == "stream"
                    and "streaming agent output line" in str(item.get("text") or "")
                    for item in dock.events
                )
            )
        )
        self.assertIsNotNone(dock._stream_label)
        self.assertIn("streaming agent output line", dock._stream_label.text())

        session_id = controller._agent_session_id
        self.assertTrue(session_id)
        requests.queue_user_prompt(
            {
                "request_id": "req-agent-1",
                "session_id": session_id,
                "project_root": str(root.resolve()),
                "params": {
                    "kind": "single",
                    "title": "确认方案",
                    "message": "请选择实现方案",
                    "options": [
                        {"id": "a", "label": "方案 A"},
                        {"id": "b", "label": "方案 B"},
                    ],
                },
            }
        )
        controller._poll_agent_prompts()
        self.assertEqual(dock.status, "waiting")
        question = next(item for item in dock.events if item.get("type") == "question")
        self.assertEqual(question["id"], "req-agent-1")
        dock.option_selected.emit("req-agent-1", "a")
        self.assertIn(
            (
                "answer_user_prompt",
                os.path.normcase(str(root.resolve())),
                "req-agent-1",
                {"kind": "single", "selected": ["a"]},
            ),
            requests.calls,
        )
        self.assertEqual(dock.status, "running")

        controller._stop_agent()
        self.assertTrue(_wait(lambda: session.terminated or session.closed))
        self.assertEqual(dock.status, "idle")
        self.assertTrue(any(item.get("text") == "Agent session stopped" for item in dock.events))
        controller.stop()

    def test_agent_dock_shows_final_answer_as_agent_message(self) -> None:
        from unittest.mock import patch

        from hek_desktop.navigation import PageKey

        fake = FakeLifecycleService()
        fake.requirements = [
            _fake_requirement("final-req", local=True, profile="standard", next_phase="REVIEW")
        ]
        root = self.tmp_path / "agent-final-answer"
        (root / ".git").mkdir(parents=True)
        (root / ".hek" / "project").mkdir(parents=True)
        (root / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        (root / ".hek" / "project" / "agent-policy.yaml").write_text(
            "schema_version: 1\nagent: claude\n", encoding="utf-8"
        )
        workspace = self.service.create_workspace("AgentFinal", str(root))
        requests = FakeDesktopRequestService()
        factory = FakeSessionFactory(initial=b"agent ready\r\n")
        window = self._make_window(
            lifecycle_service=fake,
            desktop_request_service=requests,
            terminal_session_factory=factory,
        )
        window.navigator.go(
            PageKey.WORKSPACE_OVERVIEW, workspace_id=workspace.workspace_id
        )
        overview = window.workspace_overview_page
        self.assertTrue(_wait(lambda: overview.state == "ready"))
        self.assertTrue(
            _wait(lambda: overview._lifecycle_controller.state == "ready")
        )
        page = self._open_requirement_detail(window, overview, "final-req")
        dock = page.agent_dock
        controller = page._controller
        with patch(
            "hek_desktop.pages.lifecycle_controller.shutil.which",
            return_value="/fake/claude",
        ):
            dock.set_draft("请给出结论")
            dock.send_button.click()
            self.assertTrue(_wait(lambda: len(factory.created) == 1))
        session = factory.created[0]
        session.push(
            "● Read(README.md)\r\n"
            "  ⎿ Read 20 lines\r\n"
            "● 最终回答：改动已完成，测试全部通过。\r\n"
            ">\r\n"
            "  ? for shortcuts  ⏵⏵ accept edits on (shift+tab to cycle)\r\n"
        )
        self.assertTrue(
            _wait(
                lambda: "最终回答" in controller._agent_output_text()
            )
        )
        controller._on_agent_process_finished()
        self.assertTrue(
            _wait(
                lambda: any(
                    item.get("type") == "agent"
                    and "最终回答：改动已完成" in str(item.get("text") or "")
                    for item in dock.events
                )
            )
        )
        reply = next(item for item in dock.events if item.get("type") == "agent")
        self.assertEqual(reply.get("agent"), "Claude Code")
        self.assertNotIn("Read(README.md)", str(reply.get("text") or ""))
        self.assertNotIn("shortcuts", str(reply.get("text") or ""))
        self.assertEqual(dock.status, "done")
        controller.stop()

    def test_agent_dock_syncs_mcp_reply_and_marks_turn_done(self) -> None:
        from unittest.mock import patch

        from hek_desktop.navigation import PageKey

        fake = FakeLifecycleService()
        fake.requirements = [
            _fake_requirement("mcp-reply-req", local=True, profile="standard", next_phase="EXPLORE")
        ]
        root = self.tmp_path / "agent-mcp-reply"
        (root / ".git").mkdir(parents=True)
        (root / ".hek" / "project").mkdir(parents=True)
        (root / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        (root / ".hek" / "project" / "agent-policy.yaml").write_text(
            "schema_version: 1\nagent: codex\n", encoding="utf-8"
        )
        workspace = self.service.create_workspace("AgentMcpReply", str(root))
        requests = FakeDesktopRequestService()
        factory = FakeSessionFactory(initial=b"codex running\r\n")
        window = self._make_window(
            lifecycle_service=fake,
            desktop_request_service=requests,
            terminal_session_factory=factory,
        )
        window.navigator.go(
            PageKey.WORKSPACE_OVERVIEW, workspace_id=workspace.workspace_id
        )
        overview = window.workspace_overview_page
        self.assertTrue(_wait(lambda: overview.state == "ready"))
        self.assertTrue(
            _wait(lambda: overview._lifecycle_controller.state == "ready")
        )
        page = self._open_requirement_detail(window, overview, "mcp-reply-req")
        dock = page.agent_dock
        controller = page._controller
        with patch(
            "hek_desktop.pages.lifecycle_controller.shutil.which",
            return_value="/fake/codex",
        ):
            dock.set_draft("下一步做什么")
            dock.send_button.click()
            self.assertTrue(_wait(lambda: len(factory.created) == 1))
        session = factory.created[0]
        session_id = controller._agent_session_id
        self.assertTrue(session_id)
        # The prompt binds the project root and instructs the MCP reply sync.
        self.assertIn("hek_agent_reply", session.argv[1])
        self.assertIn("project_root=", session.argv[1])
        self.assertIn(root.name, session.argv[1])
        self.assertEqual(dock.status, "running")
        event = {
            "type": "agent.reply",
            "project_root": str(root.resolve()),
            "at": "2026-01-01T00:00:01Z",
            "data": {
                "reply_id": "reply-sync-1",
                "session_id": session_id,
                "text": "MCP 同步的最终回答：下一步进入 EXPLORE。",
            },
        }
        controller.on_events([event])
        self.assertEqual(dock.status, "done")
        self.assertFalse(controller._agent_busy)
        self.assertTrue(session.terminated or session.closed)
        self.assertEqual(controller._agent_session_id, "")
        replies = [item for item in dock.events if item.get("type") == "agent"]
        self.assertEqual(len(replies), 1)
        self.assertEqual(replies[0]["agent"], "Codex")
        self.assertIn("MCP 同步的最终回答", replies[0]["text"])
        # Duplicate events and a later process-finished fallback do not duplicate.
        controller.on_events([event])
        controller._on_agent_process_finished()
        replies = [item for item in dock.events if item.get("type") == "agent"]
        self.assertEqual(len(replies), 1)
        controller.stop()

    def _draft_workspace(self, name: str):
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / name
        (root / ".git").mkdir(parents=True)
        (root / ".hek" / "project").mkdir(parents=True)
        (root / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        (root / ".hek" / "project" / "agent-policy.yaml").write_text(
            "schema_version: 1\nagent: claude\n", encoding="utf-8"
        )
        workspace = self.service.create_workspace(name, str(root))
        return root, workspace, PageKey

    def test_requirement_create_page_discussion_multi_turn_and_local_draft(self) -> None:
        from unittest.mock import patch

        from hek_desktop.services.requirement_draft_store import RequirementDraftStore

        root, workspace, PageKey = self._draft_workspace("draft-discuss")
        fake = FakeLifecycleService()
        requests = FakeDesktopRequestService()
        factory = FakeSessionFactory(initial=b"agent ready\r\n")
        store = RequirementDraftStore(self.tmp_path / "draft-discuss-store")
        window = self._make_window(
            lifecycle_service=fake,
            desktop_request_service=requests,
            terminal_session_factory=factory,
            requirement_draft_store=store,
        )
        window.navigator.go(PageKey.WORKSPACE_OVERVIEW, workspace_id=workspace.workspace_id)
        overview = window.workspace_overview_page
        self.assertTrue(_wait(lambda: overview.state == "ready"))
        self.assertTrue(
            _wait(lambda: overview._lifecycle_controller.state == "ready")
        )
        before_files = sorted(str(path.relative_to(root)) for path in root.rglob("*"))
        overview.lifecycle_view.create_button.click()
        self.assertTrue(
            _wait(lambda: window.navigator.current == PageKey.REQUIREMENT_CREATE)
        )
        page = window.requirement_create_page
        self.assertTrue(_wait(lambda: page.state == "ready"))
        controller = page._controller
        dock = page.agent_dock
        self.assertEqual(dock._title_key, "lifecycle.discuss.agent_title")
        self.assertEqual(dock.agent_name, "Claude Code")
        self.assertEqual(dock._empty_key, "lifecycle.discuss.agent_empty")

        with patch(
            "hek_desktop.pages.agent_session_controller.shutil.which",
            return_value="/fake/claude",
        ):
            dock.set_draft("我想增加登录功能")
            dock.send_button.click()
            self.assertTrue(_wait(lambda: len(factory.created) == 1))
        first = factory.created[0]
        prompt = first.argv[1]
        self.assertIn("read-only exploration", prompt)
        self.assertIn("hek_requirement_propose", prompt)
        self.assertIn("我想增加登录功能", prompt)
        session_id = controller.agent.session_id
        self.assertTrue(session_id)
        self.assertEqual(first.env.get("HEK_DESKTOP_SESSION_ID"), session_id)
        self.assertTrue(
            any(
                call[0] == "create_session"
                and call[1] == os.path.normcase(str(root.resolve()))
                and call[2] == "requirement-draft"
                for call in requests.calls
            )
        )
        # Busy guard ignores concurrent sends.
        controller.agent.send("并发发送应被忽略")
        self.assertEqual(len(factory.created), 1)
        first.push("可以直接做；建议先确认影响范围。\r\n")
        self.assertTrue(
            _wait(
                lambda: any(
                    item.get("type") == "stream"
                    and "建议先确认影响范围" in str(item.get("text") or "")
                    for item in dock.events
                )
            )
        )
        controller.agent.on_process_finished()
        self.assertTrue(_wait(lambda: dock.status == "done"))
        self.assertIn(session_id, requests.sessions)

        with patch(
            "hek_desktop.pages.agent_session_controller.shutil.which",
            return_value="/fake/claude",
        ):
            dock.set_draft("主要影响哪些项目？")
            dock.send_button.click()
            self.assertTrue(_wait(lambda: len(factory.created) == 2))
        second = factory.created[1]
        second_prompt = second.argv[1]
        self.assertIn("我想增加登录功能", second_prompt)
        self.assertIn("建议先确认影响范围", second_prompt)
        self.assertIn("主要影响哪些项目？", second_prompt)
        self.assertEqual(second.env.get("HEK_DESKTOP_SESSION_ID"), session_id)
        self.assertEqual(
            len(
                [
                    call
                    for call in requests.calls
                    if call[0] == "create_session" and call[2] == "requirement-draft"
                ]
            ),
            1,
        )
        second.push("主要影响 web 项目。\r\n")
        controller.agent.on_process_finished()
        self.assertTrue(_wait(lambda: dock.status == "done"))

        # Local draft persists form and events; repository is untouched.
        form = page.draft_form
        form.name_field.setText("login-flow")
        form.description_field.setPlainText("add login")
        key = controller.draft_key
        page.back_button.click()
        self.assertTrue(
            _wait(lambda: window.navigator.current == PageKey.WORKSPACE_OVERVIEW)
        )
        saved = store.load(key)
        self.assertIsNotNone(saved)
        self.assertEqual(saved["form"]["change_id"], "login-flow")
        self.assertTrue(any(item.get("type") == "user" for item in saved["events"]))
        after_files = sorted(str(path.relative_to(root)) for path in root.rglob("*"))
        self.assertEqual(before_files, after_files)
        self.assertFalse((root / "openspec" / "changes").exists())

        overview.lifecycle_view.create_button.click()
        self.assertTrue(
            _wait(lambda: window.navigator.current == PageKey.REQUIREMENT_CREATE)
        )
        self.assertTrue(_wait(lambda: page.state == "ready"))
        self.assertEqual(page.draft_form.change_id, "login-flow")
        self.assertTrue(
            any(
                item.get("type") == "user" and "登录功能" in str(item.get("text"))
                for item in page.agent_dock.events
            )
        )
        page.back_button.click()
        self.assertTrue(
            _wait(lambda: window.navigator.current == PageKey.WORKSPACE_OVERVIEW)
        )

    def test_requirement_create_page_proposal_edit_create_and_handoff(self) -> None:
        from unittest.mock import patch

        from hek_desktop.navigation import PageKey
        from hek_desktop.services.requirement_draft_store import RequirementDraftStore

        root, workspace, _ = self._draft_workspace("draft-proposal")
        fake = FakeLifecycleService()
        requests = FakeDesktopRequestService()
        factory = FakeSessionFactory(initial=b"agent ready\r\n")
        store = RequirementDraftStore(self.tmp_path / "draft-proposal-store")
        window = self._make_window(
            lifecycle_service=fake,
            desktop_request_service=requests,
            terminal_session_factory=factory,
            requirement_draft_store=store,
        )
        window.navigator.go(PageKey.WORKSPACE_OVERVIEW, workspace_id=workspace.workspace_id)
        overview = window.workspace_overview_page
        self.assertTrue(_wait(lambda: overview.state == "ready"))
        self.assertTrue(
            _wait(lambda: overview._lifecycle_controller.state == "ready")
        )
        overview.lifecycle_view.create_button.click()
        self.assertTrue(
            _wait(lambda: window.navigator.current == PageKey.REQUIREMENT_CREATE)
        )
        page = window.requirement_create_page
        self.assertTrue(_wait(lambda: page.state == "ready"))
        controller = page._controller
        dock = page.agent_dock
        with patch(
            "hek_desktop.pages.agent_session_controller.shutil.which",
            return_value="/fake/claude",
        ):
            dock.set_draft("讨论登录")
            dock.send_button.click()
            self.assertTrue(_wait(lambda: len(factory.created) == 1))
        session_id = controller.agent.session_id
        controller.agent.on_process_finished()
        self.assertTrue(_wait(lambda: dock.status == "done"))

        requests.queue_requirement_draft(
            {
                "request_id": "req-draft-1",
                "operation": "requirement.draft",
                "status": "pending",
                "session_id": session_id,
                "project_root": str(root.resolve()),
                "params": {
                    "change_id": "login-flow",
                    "description": "add login",
                    "goal": "secure login",
                    "summary": "discussed login scope",
                    "profile": "strict",
                    "workspace_id": "ws-draft",
                    "member_paths": [],
                },
            }
        )
        controller.poll_drafts()
        form = page.draft_form
        draft_key = controller.draft_key
        self.assertTrue(page.proposal_card.isVisible())
        self.assertEqual(form.change_id, "login-flow")
        self.assertEqual(form.description, "add login")
        self.assertEqual(form.summary, "discussed login scope")
        self.assertEqual(form.selected_profile, "strict")

        # User edits are kept and passed through confirmation.
        form.name_field.setText("login-flow-v2")
        form.description_field.setPlainText("add login flow")
        page.create_button.click()
        self.assertTrue(
            _wait(
                lambda: any(
                    call[0] == "validate_requirement_draft" for call in fake.calls
                )
            )
        )
        self.assertTrue(
            _wait(
                lambda: (
                    "create_requirement",
                    str(root.resolve()),
                    "login-flow-v2",
                    [],
                    "harness-engineering",
                    "add login flow",
                    "strict",
                )
                in fake.calls
            )
        )
        self.assertEqual(fake.last_create_goal, "secure login")
        validate_call = next(
            call for call in fake.calls if call[0] == "validate_requirement_draft"
        )
        self.assertEqual(validate_call[2]["change_id"], "login-flow-v2")
        self.assertEqual(validate_call[2]["goal"], "secure login")
        self.assertTrue(
            _wait(
                lambda: any(
                    call[0] == "decide"
                    and call[2] == "req-draft-1"
                    and call[3] == "approved"
                    and isinstance(call[4], dict)
                    and call[4].get("requirement_id") == "login-flow-v2"
                    for call in requests.calls
                )
            )
        )
        self.assertTrue(
            _wait(lambda: window.navigator.current == PageKey.REQUIREMENT_DETAIL)
        )
        detail = window.requirement_detail_page
        self.assertTrue(
            _wait(
                lambda: detail.state == "ready"
                and detail._controller.state == "ready"
                and any(
                    item.get("text") == "Confirmed requirement draft"
                    for item in detail.agent_dock.events
                )
            )
        )
        self.assertIn("discussed login scope", detail.agent_dock.input_field.text())
        self.assertIsNone(store.load(draft_key))

    def test_requirement_create_page_failure_discard_and_direct_create(self) -> None:
        from unittest.mock import patch

        from hek_desktop.navigation import PageKey
        from hek_desktop.services.requirement_draft_store import RequirementDraftStore

        root, workspace, _ = self._draft_workspace("draft-failure")
        fake = FakeLifecycleService()
        requests = FakeDesktopRequestService()
        factory = FakeSessionFactory(initial=b"agent ready\r\n")
        store = RequirementDraftStore(self.tmp_path / "draft-failure-store")
        window = self._make_window(
            lifecycle_service=fake,
            desktop_request_service=requests,
            terminal_session_factory=factory,
            requirement_draft_store=store,
        )
        window.navigator.go(PageKey.WORKSPACE_OVERVIEW, workspace_id=workspace.workspace_id)
        overview = window.workspace_overview_page
        self.assertTrue(_wait(lambda: overview.state == "ready"))
        self.assertTrue(
            _wait(lambda: overview._lifecycle_controller.state == "ready")
        )
        overview.lifecycle_view.create_button.click()
        self.assertTrue(
            _wait(lambda: window.navigator.current == PageKey.REQUIREMENT_CREATE)
        )
        page = window.requirement_create_page
        self.assertTrue(_wait(lambda: page.state == "ready"))
        controller = page._controller
        form = page.draft_form

        # Agent CLI missing: form still creates directly.
        with patch(
            "hek_desktop.pages.agent_session_controller.shutil.which",
            return_value=None,
        ):
            page.agent_dock.set_draft("hello")
            page.agent_dock.send_button.click()
            self.assertTrue(
                _wait(
                    lambda: any(
                        item.get("type") == "error"
                        and "Agent CLI is not installed" in str(item.get("text"))
                        for item in page.agent_dock.events
                    )
                )
            )
        form.name_field.setText("direct-req")
        form.description_field.setPlainText("direct description")
        fake.validate_draft_result = {
            "status": "blocked",
            "error_code": "requirement.draft-conflict",
            "errors": ["change already exists"],
            "diagnostics": [
                {
                    "code": "requirement.draft-conflict",
                    "level": "blocked",
                    "message": "change already exists",
                }
            ],
        }
        page.create_button.click()
        self.assertTrue(
            _wait(lambda: "change already exists" in page.result_label.text())
        )
        self.assertEqual(window.navigator.current, PageKey.REQUIREMENT_CREATE)
        self.assertTrue(form.name_field.isEnabled())
        self.assertIsNotNone(store.load(controller.draft_key))

        # Creation failure keeps draft and pending request; discard rejects it.
        fake.validate_draft_result = None
        fake.create_status = "blocked"
        page.create_button.click()
        self.assertTrue(
            _wait(lambda: "change already exists" in page.result_label.text())
        )
        self.assertEqual(
            [call for call in requests.calls if call[0] == "decide"],
            [],
        )
        fake.create_status = "ok"
        page.create_button.click()
        self.assertTrue(
            _wait(lambda: window.navigator.current == PageKey.REQUIREMENT_DETAIL)
        )

        # Discard flow on a fresh page clears local draft and rejects pending proposal.
        window.navigator.go(
            PageKey.WORKSPACE_OVERVIEW, workspace_id=workspace.workspace_id
        )
        self.assertTrue(
            _wait(lambda: window.navigator.current == PageKey.WORKSPACE_OVERVIEW)
        )
        overview.lifecycle_view.create_button.click()
        self.assertTrue(
            _wait(lambda: window.navigator.current == PageKey.REQUIREMENT_CREATE)
        )
        self.assertTrue(_wait(lambda: page.state == "ready"))
        controller = page._controller
        form = page.draft_form
        form.name_field.setText("discard-me")
        form.description_field.setPlainText("discard description")
        with patch(
            "hek_desktop.pages.agent_session_controller.shutil.which",
            return_value="/fake/claude",
        ):
            page.agent_dock.set_draft("讨论后丢弃")
            page.agent_dock.send_button.click()
            self.assertTrue(_wait(lambda: len(factory.created) == 1))
        session_id = controller.agent.session_id
        controller.agent.on_process_finished()
        self.assertTrue(_wait(lambda: page.agent_dock.status == "done"))
        requests.queue_requirement_draft(
            {
                "request_id": "req-draft-discard",
                "operation": "requirement.draft",
                "status": "pending",
                "session_id": session_id,
                "project_root": str(root.resolve()),
                "params": {
                    "change_id": "discard-me",
                    "description": "discard description",
                    "summary": "discard summary",
                    "profile": "standard",
                },
            }
        )
        controller.poll_drafts()
        self.assertTrue(page.proposal_card.isVisible())
        discard_key = controller.draft_key
        page.discard_button.click()
        dialog = page._discard_dialog
        self.assertIsNotNone(dialog)
        dialog.confirm_button.click()
        self.assertTrue(
            _wait(lambda: window.navigator.current == PageKey.WORKSPACE_OVERVIEW)
        )
        self.assertTrue(
            any(
                call[0] == "decide"
                and call[2] == "req-draft-discard"
                and call[3] == "rejected"
                for call in requests.calls
            )
        )
        self.assertIsNone(store.load(discard_key))

    def test_requirement_draft_store_bounds_and_clear(self) -> None:
        from hek_desktop.services.requirement_draft_store import (
            RequirementDraftStore,
            draft_key,
        )

        store = RequirementDraftStore(self.tmp_path / "store-unit")
        key = draft_key("ws-store", self.tmp_path)
        self.assertIsNone(store.load(key))
        events = [{"type": "user", "text": "x" * 9000} for _ in range(200)]
        path = store.save(
            key,
            {
                "workspace_id": "ws-store",
                "primary_root": str(self.tmp_path),
                "events": events,
                "form": {"change_id": "draft-unit", "description": "d"},
            },
        )
        self.assertTrue(path.is_file())
        loaded = store.load(key)
        assert loaded is not None
        self.assertEqual(loaded["version"], 1)
        self.assertLessEqual(len(loaded["events"]), 160)
        self.assertLessEqual(len(loaded["events"][-1]["text"]), 8000)
        self.assertEqual(loaded["form"]["change_id"], "draft-unit")
        self.assertTrue(store.clear(key))
        self.assertFalse(path.exists())
        self.assertIsNone(store.load(key))

    def test_pages_do_not_import_each_other(self) -> None:
        from hek_desktop.pages import (
            project_detail_page,
            requirement_create_page,
            requirement_detail_page,
            workspace_overview_page,
            workspace_list_page,
        )

        sources = {
            "workspace_list_page": inspect.getsource(workspace_list_page),
            "workspace_overview_page": inspect.getsource(workspace_overview_page),
            "project_detail_page": inspect.getsource(project_detail_page),
            "requirement_create_page": inspect.getsource(requirement_create_page),
            "requirement_detail_page": inspect.getsource(requirement_detail_page),
        }
        forbidden = {
            "workspace_list_page": (
                "workspace_overview_page",
                "project_detail_page",
                "requirement_create_page",
                "requirement_detail_page",
            ),
            "workspace_overview_page": (
                "workspace_list_page",
                "project_detail_page",
                "requirement_create_page",
                "requirement_detail_page",
            ),
            "project_detail_page": (
                "workspace_list_page",
                "workspace_overview_page",
                "requirement_create_page",
                "requirement_detail_page",
            ),
            "requirement_create_page": (
                "workspace_list_page",
                "workspace_overview_page",
                "project_detail_page",
                "requirement_detail_page",
            ),
            "requirement_detail_page": (
                "workspace_list_page",
                "workspace_overview_page",
                "project_detail_page",
                "requirement_create_page",
            ),
        }
        for name, targets in forbidden.items():
            for target in targets:
                self.assertNotIn(target, sources[name], f"{name} must not reference {target}")

    def test_pages_define_only_page_classes(self) -> None:
        """Pages are controllers/composition only; widgets live in components/."""
        import ast

        from hek_desktop.pages import (
            project_detail_page,
            requirement_create_page,
            requirement_detail_page,
            workspace_overview_page,
            workspace_list_page,
        )

        for module in (
            workspace_list_page,
            workspace_overview_page,
            project_detail_page,
            requirement_detail_page,
            requirement_create_page,
        ):
            tree = ast.parse(inspect.getsource(module))
            for node in tree.body:
                if not isinstance(node, ast.ClassDef):
                    continue
                bases = [ast.unparse(base) for base in node.bases]
                is_page = bases == ["Page"]
                is_error = any(base.endswith("Error") for base in bases)
                self.assertTrue(
                    is_page or is_error,
                    f"{module.__name__}.{node.name} defines a widget in a page file; "
                    "move composed widgets/dialogs into components/",
                )

    # ── unified workspace scope refactor invariants ───────────────────────
    def test_lifecycle_service_forwards_workspace_id_to_core(self) -> None:
        from hek_desktop.services.lifecycle_service import LifecycleService

        calls: list[tuple] = []

        class Core:
            def requirement_overview(self, root, *, workspace_id=None):
                calls.append(("overview", str(root), workspace_id))
                return {}

            def create_requirement(
                self,
                root,
                change_id,
                member_paths,
                *,
                schema="harness-engineering",
                description=None,
                goal=None,
                workspace_id=None,
                profile=None,
            ):
                calls.append(("create", str(root), change_id, list(member_paths), workspace_id))
                return {}

            def validate_requirement_draft(self, root, draft, *, workspace_id=None):
                calls.append(("draft", str(root), dict(draft), workspace_id))
                return {}

            def validate_requirement(self, root, requirement_id, *, workspace_id=None):
                calls.append(("validate", str(root), requirement_id, workspace_id))
                return {}

            def run_requirement_gates(
                self, root, requirement_id, *, stage="review", tier="normal", workspace_id=None
            ):
                calls.append(("gates", str(root), requirement_id, stage, workspace_id))
                return {}

            def archive_requirement(
                self, root, requirement_id, *, confirm=True, workspace_id=None
            ):
                calls.append(("archive", str(root), requirement_id, confirm, workspace_id))
                return {}

        service = LifecycleService(core=Core())
        root = self.tmp_path / "lifecycle-forward"
        service.requirement_overview(root, workspace_id="ws-forward")
        service.create_requirement(root, "c1", ["/member"], workspace_id="ws-forward")
        service.validate_requirement_draft(root, {"change_id": "c1"}, workspace_id="ws-forward")
        service.validate_requirement(root, "c1", workspace_id="ws-forward")
        service.run_requirement_gates(root, "c1", workspace_id="ws-forward")
        service.archive_requirement(root, "c1", workspace_id="ws-forward")
        self.assertEqual(
            [call[0] for call in calls],
            ["overview", "create", "draft", "validate", "gates", "archive"],
        )
        self.assertTrue(all(call[-1] == "ws-forward" for call in calls), calls)

    def test_single_and_multi_workspace_use_same_overview_model(self) -> None:
        from hek_desktop.navigation import PageKey
        from hek_desktop.services.scope_service import WorkspaceScopeService

        class BindingStub:
            def __init__(self, primary_path: str) -> None:
                self.primary_path = primary_path
                self.synced: list[str] = []

            def sync_workspace(self, workspace_id, workspace_path, *, name=None):
                self.synced.append(workspace_id)
                return {
                    "status": "ok",
                    "workspace_id": workspace_id,
                    "primary_path": self.primary_path,
                }

            def remove_binding(self, workspace_id):
                return True

        single_root = self.tmp_path / "parity-single"
        (single_root / ".git").mkdir(parents=True)
        (single_root / ".hek").mkdir()
        (single_root / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        multi_root = self.tmp_path / "parity-multi"
        for name in ("api", "web"):
            repo = multi_root / name
            (repo / ".git").mkdir(parents=True)
            (repo / ".hek").mkdir()
            (repo / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        single_ws = self.service.create_workspace("ParitySingle", str(single_root))
        multi_ws = self.service.create_workspace("ParityMulti", str(multi_root))

        single_scope = WorkspaceScopeService(
            self.service, BindingStub(str(single_root.resolve()))
        ).load(single_ws.workspace_id)
        multi_scope = WorkspaceScopeService(
            self.service, BindingStub(str((multi_root / "api").resolve()))
        ).load(multi_ws.workspace_id)
        self.assertTrue(single_scope.is_single)
        self.assertFalse(multi_scope.is_single)
        self.assertEqual(single_scope.primary.name, "parity-single")
        self.assertEqual(multi_scope.primary.name, "api")
        self.assertEqual(list(single_scope.member_projects), [])
        self.assertEqual([p.name for p in multi_scope.member_projects], ["web"])
        self.assertIsNotNone(single_scope.lifecycle_root)
        self.assertIsNotNone(multi_scope.lifecycle_root)

        fake = FakeLifecycleService()
        fake.requirements = [_fake_requirement("feature-a", local=True)]
        window = self._make_window(
            lifecycle_service=fake,
            workspace_binding_service=BindingStub(str(single_root.resolve())),
        )
        overview = window.workspace_overview_page

        # Single-repo workspace entry: same overview page, project list, lifecycle hub.
        window.navigator.go(PageKey.WORKSPACE_OVERVIEW, workspace_id=single_ws.workspace_id)
        self.assertTrue(
            _wait(
                lambda: overview.state == "ready"
                and overview.workspace_id == single_ws.workspace_id
                and overview._lifecycle_controller.state == "ready"
            )
        )
        self.assertEqual(window.navigator.current, PageKey.WORKSPACE_OVERVIEW)
        self.assertEqual(overview.project_list.count(), 1)
        self.assertTrue(overview.lifecycle_card.isVisible())
        self.assertEqual(overview.lifecycle_view.change_list.count(), 1)

        # Same shape for the multi-repo workspace after switching workspaces.
        window.navigator.go(PageKey.WORKSPACE_OVERVIEW, workspace_id=multi_ws.workspace_id)
        self.assertTrue(
            _wait(
                lambda: overview.state == "ready"
                and overview.workspace_id == multi_ws.workspace_id
                and overview._lifecycle_controller.state == "ready"
            )
        )
        self.assertEqual(window.navigator.current, PageKey.WORKSPACE_OVERVIEW)
        self.assertEqual(overview.project_list.count(), 2)
        self.assertTrue(overview.lifecycle_card.isVisible())
        self.assertEqual(overview.lifecycle_view.change_list.count(), 1)

        # In both scopes opening a project leads to the same pure per-project page.
        detail = window.project_detail_page
        for workspace_id, project_path, name in (
            (single_ws.workspace_id, str(single_root), "parity-single"),
            (multi_ws.workspace_id, str(multi_root / "web"), "web"),
        ):
            window.navigator.go(
                PageKey.PROJECT_DETAIL,
                workspace_id=workspace_id,
                project_path=project_path,
            )
            self.assertTrue(
                _wait(
                    lambda n=name: detail.state == "ready"
                    and detail.project is not None
                    and detail.project.name == n
                )
            )
            self.assertTrue(detail.back_button.isVisible())
            self.assertFalse(hasattr(detail, "lifecycle_card"))
            self.assertFalse(hasattr(detail, "_request_flow"))
            detail.back_button.click()
            self.assertTrue(
                _wait(
                    lambda wid=workspace_id: window.navigator.current
                    == PageKey.WORKSPACE_OVERVIEW
                    and overview.workspace_id == wid
                    and overview.state == "ready"
                )
            )


    def test_workspace_and_project_info_live_behind_info_entries(self) -> None:
        from hek_desktop.i18n import set_language
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "info-entry"
        repo = root / "app"
        (repo / ".git").mkdir(parents=True)
        (repo / ".hek").mkdir()
        (repo / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        workspace = self.service.create_workspace("InfoEntry", str(root), owner="alice")

        window = self._make_window()
        window.navigator.go(
            PageKey.WORKSPACE_OVERVIEW, workspace_id=workspace.workspace_id
        )
        overview = window.workspace_overview_page
        self.assertTrue(_wait(lambda: overview.state == "ready"))
        # Workspace metadata is not inline content: the project list and the
        # requirement lifecycle hub are the main workspace body.
        self.assertFalse(hasattr(overview, "info_card"))
        self.assertTrue(overview.projects_title.isVisible())
        self.assertEqual(overview.info_button.text(), "info")
        self.assertEqual(overview.info_button.toolTip(), "Workspace details")
        overview.info_button.click()
        details = overview._details_dialog
        self.assertIsNotNone(details)
        self.assertEqual(details.value_text("detail.field_name"), "InfoEntry")
        self.assertEqual(details.value_text("detail.field_owner"), "alice")
        self.assertRegex(
            details.value_text("detail.field_created"),
            r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$",
        )
        set_language("zh-CN")
        self.assertEqual(overview.info_button.toolTip(), "工作区信息")
        self.assertEqual(details.windowTitle(), "工作区信息")
        set_language("en")
        details.close_button.click()
        self.assertTrue(_wait(lambda: overview._details_dialog is None))

        # Project detail keeps HEK status + actions inline; path/workspace are
        # available from the header info entry.
        overview.project_rows[0].open_button.click()
        detail = window.project_detail_page
        self.assertTrue(
            _wait(
                lambda: window.navigator.current == PageKey.PROJECT_DETAIL
                and detail.state == "ready"
            )
        )
        self.assertEqual(detail.info_button.text(), "info")
        self.assertEqual(detail.info_button.toolTip(), "Project details")
        self.assertFalse(hasattr(detail, "path_value"))
        self.assertTrue(detail.hek_value.isVisible())
        detail.info_button.click()
        project_details = detail._details_dialog
        self.assertIsNotNone(project_details)
        self.assertEqual(
            project_details.value_text("detail.field_path"), str(repo.resolve())
        )
        self.assertEqual(
            project_details.value_text("project.field_workspace"), "InfoEntry"
        )
        self.assertEqual(
            project_details.value_text("project.field_hek"), "HEK 2.0.0"
        )
        set_language("zh-CN")
        self.assertEqual(detail.info_button.toolTip(), "工程信息")
        self.assertEqual(project_details.windowTitle(), "工程信息")
        set_language("en")
        project_details.close_button.click()
        self.assertTrue(_wait(lambda: detail._details_dialog is None))


    def test_workspace_overview_add_project_plan_confirm_apply(self) -> None:
        from hek_desktop.navigation import PageKey

        class FakeMembershipService:
            def __init__(self) -> None:
                self.plan_calls: list[tuple] = []
                self.apply_calls: list[tuple] = []
                self.plan_result: dict = {
                    "status": "preview",
                    "plan_id": "plan-add-1",
                    "unit_id": "web",
                    "primary": False,
                }
                self.apply_result: dict = {"status": "ok"}

            def plan_add(self, workspace_id, path, **kwargs):
                self.plan_calls.append((workspace_id, str(path)))
                return dict(self.plan_result)

            def apply_add(self, workspace_id, path, plan_id):
                self.apply_calls.append((workspace_id, str(path), plan_id))
                return dict(self.apply_result)

        root = self.tmp_path / "add-member-ws"
        api = root / "api"
        (api / ".git").mkdir(parents=True)
        (api / ".hek").mkdir()
        (api / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        workspace = self.service.create_workspace("AddMember", str(root))
        member_dir = self.tmp_path / "web"
        (member_dir / ".git").mkdir(parents=True)
        membership = FakeMembershipService()
        window = self._make_window(membership_service=membership)
        statuses: list[str] = []
        window.navigator.status_message.connect(lambda msg, _ms: statuses.append(msg))
        window.navigator.go(
            PageKey.WORKSPACE_OVERVIEW, workspace_id=workspace.workspace_id
        )
        overview = window.workspace_overview_page
        self.assertTrue(_wait(lambda: overview.state == "ready"))
        self.assertTrue(overview.projects_section.add_button.isVisible())
        self.assertEqual(overview.projects_section.add_button.text(), "add")
        self.assertEqual(
            overview.projects_section.add_button.toolTip(), "Add Project"
        )

        overview.projects_section.add_button.click()
        dialog = overview._add_member_dialog
        self.assertIsNotNone(dialog)
        self.assertEqual(dialog.windowTitle(), "Add Project")
        self.assertFalse(dialog.confirm_button.isEnabled())
        dialog.path_field.setText(str(member_dir))
        self.assertTrue(dialog.confirm_button.isEnabled())
        self.assertEqual(dialog.confirm_button.text(), "Add")
        dialog.confirm_button.click()
        self.assertTrue(
            _wait(
                lambda: membership.plan_calls
                == [(workspace.workspace_id, str(member_dir))]
            )
        )
        self.assertTrue(_wait(lambda: dialog.stage == "preview"))
        self.assertIn("web", dialog.preview_label.text())
        self.assertIn("unit web", dialog.preview_label.text())
        self.assertIn("AddMember", dialog.preview_label.text())
        self.assertEqual(dialog.confirm_button.text(), "Confirm Add")
        self.assertTrue(dialog.isVisible())

        dialog.confirm_button.click()
        self.assertTrue(
            _wait(
                lambda: membership.apply_calls
                == [(workspace.workspace_id, str(member_dir), "plan-add-1")]
            )
        )
        self.assertTrue(_wait(lambda: overview._add_member_dialog is None))
        self.assertTrue(
            _wait(lambda: "Project added to workspace." in statuses)
        )
        self.assertEqual(membership.plan_calls[0][0], workspace.workspace_id)

        # Plan failure stays in the dialog and surfaces the localized error.
        self.assertTrue(_wait(lambda: overview.state == "ready"))
        membership.plan_result = {
            "status": "blocked",
            "blocked": True,
            "errors": ["not a Git repository"],
            "diagnostics": [
                {
                    "code": "project.not-git-repo",
                    "level": "blocked",
                    "area": "federation",
                    "message": "not a Git repository",
                }
            ],
        }
        overview.projects_section.add_button.click()
        dialog = overview._add_member_dialog
        dialog.path_field.setText(str(self.tmp_path / "not-a-repo"))
        dialog.confirm_button.click()
        self.assertTrue(
            _wait(lambda: "not a Git repository" in dialog.helper_label.text())
        )
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.stage, "input")
        dialog.path_field.setText(str(member_dir))
        self.assertEqual(dialog.helper_label.text(), "")
        dialog.reject()
        self.assertTrue(_wait(lambda: overview._add_member_dialog is None))

    def test_workspace_overview_add_uninitialized_project_routes_to_onboarding(self) -> None:
        from hek_desktop.navigation import PageKey

        class FakeMembershipService:
            def __init__(self) -> None:
                self.plan_calls: list[tuple] = []

            def plan_add(self, workspace_id, path, **kwargs):
                self.plan_calls.append((workspace_id, str(path)))
                return {
                    "status": "onboarding-required",
                    "exit_code": 0,
                    "blocked": False,
                    "plan_id": None,
                    "next_action": "initialize-and-associate",
                    "prefill": {
                        "workspace_id": workspace_id,
                        "path": str(Path(path).resolve()),
                        "unit_id": "new-member",
                        "primary": False,
                    },
                    "errors": [],
                    "diagnostics": [],
                }

            def apply_add(self, workspace_id, path, plan_id):
                raise AssertionError("apply must not run before onboarding")

        root = self.tmp_path / "add-member-onboard-ws"
        api = root / "api"
        (api / ".git").mkdir(parents=True)
        (api / ".hek").mkdir()
        (api / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        workspace = self.service.create_workspace("AddOnboard", str(root))
        fresh = self.tmp_path / "fresh-repo"
        (fresh / ".git").mkdir(parents=True)
        membership = FakeMembershipService()
        onboarding = FakeOnboardingService()
        window = self._make_window(
            membership_service=membership, onboarding_service=onboarding
        )
        window.navigator.go(
            PageKey.WORKSPACE_OVERVIEW, workspace_id=workspace.workspace_id
        )
        overview = window.workspace_overview_page
        self.assertTrue(_wait(lambda: overview.state == "ready"))
        overview.projects_section.add_button.click()
        dialog = overview._add_member_dialog
        dialog.path_field.setText(str(fresh))
        dialog.confirm_button.click()
        self.assertTrue(
            _wait(
                lambda: membership.plan_calls
                == [(workspace.workspace_id, str(fresh))]
            )
        )
        self.assertTrue(_wait(lambda: overview._member_wizard is not None))
        self.assertTrue(_wait(lambda: overview._add_member_dialog is None))
        wizard = overview._member_wizard
        self.assertEqual([p.path for p in wizard._projects], [str(fresh.resolve())])
        self.assertEqual(wizard.configure_step.unit_field.text(), "new-member")
        self.assertEqual(
            wizard.configure_step.workspace_field.text(), workspace.workspace_id
        )
        params = wizard._project_params()[0][0]["params"]
        # A new member joined to an existing workspace must not claim primary.
        self.assertIs(params["primary"], False)
        self.assertEqual(params["workspace_id"], workspace.workspace_id)
        wizard.reject()
        self.assertTrue(_wait(lambda: overview._member_wizard is None))

    def test_workspace_overview_add_button_hidden_for_root_repo_workspace(self) -> None:
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "root-repo-add"
        (root / ".git").mkdir(parents=True)
        workspace = self.service.create_workspace("RootAdd", str(root))
        window = self._make_window()
        window.navigator.go(
            PageKey.WORKSPACE_OVERVIEW, workspace_id=workspace.workspace_id
        )
        overview = window.workspace_overview_page
        self.assertTrue(_wait(lambda: overview.state == "ready"))
        self.assertEqual(overview.project_list.count(), 1)
        self.assertFalse(overview.projects_section.add_button.isVisible())
        overview.projects_section.add_button.click()
        self.assertIsNone(overview._add_member_dialog)


    # ── maintenance: diagnostics + backup restore (4.6) ───────────────────
    def _maintenance_project(self, name: str):
        root = self.tmp_path / name
        (root / ".git").mkdir(parents=True)
        (root / ".hek").mkdir()
        (root / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        workspace = self.service.create_workspace("Maint", str(root))
        return root, workspace

    def test_project_maintenance_shows_diagnostics_backups_and_copies_remedy(self) -> None:
        from PySide6.QtGui import QGuiApplication

        from hek_desktop.i18n import set_language
        from hek_desktop.navigation import PageKey

        class FakeMaintenanceService:
            def __init__(self) -> None:
                self.diagnose_calls: list[str] = []
                self.list_calls: list[str] = []
                self.findings = [
                    {
                        "id": "f1",
                        "code": "custom.finding",
                        "severity": "manual",
                        "area": "config",
                        "message": "Something needs attention",
                        "remedy": "Do the thing",
                    },
                    {
                        "id": "f2",
                        "code": "custom.ok",
                        "severity": "informational",
                        "area": "project",
                        "message": "All good",
                    },
                ]
                self.backups = [
                    {
                        "id": "20261227T000000-onboarding-apply",
                        "operation": "onboarding.apply",
                        "created_at": "2026-12-27T00:00:00Z",
                        "entries": [
                            {"target": ".hek/VERSION", "existed": True, "kind": "file"},
                            {"target": "new-file.txt", "existed": False},
                        ],
                    }
                ]

            def diagnose(self, root):
                self.diagnose_calls.append(str(root))
                return {"findings": [dict(item) for item in self.findings]}

            def list_backups(self, root):
                self.list_calls.append(str(root))
                return [dict(item) for item in self.backups]

            def restore_backup(self, root, backup_id):
                raise AssertionError("restore not expected in this test")

        root, workspace = self._maintenance_project("maint-display")
        fake = FakeMaintenanceService()
        window = self._make_window(maintenance_service=fake)
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        self.assertEqual(detail.maintenance_button.text(), "build")
        self.assertEqual(detail.maintenance_button.toolTip(), "Maintenance")
        detail.maintenance_button.click()
        dialog = detail._maintenance_dialog
        self.assertIsNotNone(dialog)
        self.assertEqual(dialog.windowTitle(), "Maintenance")
        self.assertTrue(
            _wait(lambda: not dialog.busy and len(dialog.diagnostic_cards) == 2)
        )
        self.assertEqual(fake.diagnose_calls, [str(root.resolve())])
        self.assertEqual(fake.list_calls, [str(root.resolve())])
        self.assertEqual(dialog.diagnostics_title.text(), "Diagnostics")
        self.assertEqual(dialog.backups_title.text(), "Backups")
        self.assertEqual(dialog.empty_diagnostics_label.isVisible(), False)
        self.assertEqual(dialog.empty_backups_label.isVisible(), False)

        first, second = dialog.diagnostic_cards
        self.assertEqual(first.severity_label.text(), "Manual")
        self.assertEqual(first.message_label.text(), "Something needs attention")
        self.assertEqual(first.remedy_label.text(), "Do the thing")
        self.assertEqual(first.copy_button.toolTip(), "Copy remedy")
        self.assertIsNone(second.copy_button)
        self.assertEqual(second.severity_label.text(), "Info")
        first.copy_button.click()
        self.assertEqual(QGuiApplication.clipboard().text(), "Do the thing")
        self.assertEqual(dialog.status_label.text(), "Remedy copied.")

        row = dialog.backup_rows[0]
        self.assertEqual(row.backup_id, "20261227T000000-onboarding-apply")
        self.assertIn("onboarding.apply", row.meta_label.text())
        self.assertIn("2 target(s)", row.meta_label.text())
        self.assertEqual(row.restore_button.text(), "Restore")

        set_language("zh-CN")
        self.assertEqual(dialog.windowTitle(), "维护")
        self.assertEqual(dialog.diagnostics_title.text(), "诊断")
        self.assertEqual(dialog.backups_title.text(), "备份")
        self.assertEqual(first.severity_label.text(), "需人工处理")
        self.assertEqual(first.copy_button.toolTip(), "复制补救建议")
        self.assertEqual(row.restore_button.text(), "恢复")
        self.assertIn("2 个目标", row.meta_label.text())
        set_language("en")

        dialog.close_button.click()
        self.assertTrue(_wait(lambda: detail._maintenance_dialog is None))

    def test_project_maintenance_restore_diff_confirm_apply_and_failure(self) -> None:
        from hek_desktop.i18n import set_language
        from hek_desktop.navigation import PageKey

        class FakeMaintenanceService:
            def __init__(self) -> None:
                self.diagnose_calls: list[str] = []
                self.restore_calls: list[tuple] = []
                self.restore_result = {
                    "backup_id": "b1",
                    "operation": "onboarding.apply",
                    "results": [{"target": ".hek/VERSION", "action": "restore", "status": "ok"}],
                }
                self.backups = [
                    {
                        "id": "b1",
                        "operation": "onboarding.apply",
                        "created_at": "2026-12-27T00:00:00Z",
                        "entries": [
                            {"target": ".hek/VERSION", "existed": True, "kind": "file"},
                            {"target": "new-file.txt", "existed": False},
                        ],
                    }
                ]

            def diagnose(self, root):
                self.diagnose_calls.append(str(root))
                return {"findings": []}

            def list_backups(self, root):
                return [dict(item) for item in self.backups]

            def restore_backup(self, root, backup_id):
                self.restore_calls.append((str(root), backup_id))
                return dict(self.restore_result)

        root, workspace = self._maintenance_project("maint-restore")
        fake = FakeMaintenanceService()
        window = self._make_window(maintenance_service=fake)
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        detail.maintenance_button.click()
        dialog = detail._maintenance_dialog
        self.assertTrue(_wait(lambda: not dialog.busy and len(dialog.backup_rows) == 1))
        self.assertTrue(dialog.empty_diagnostics_label.isVisible())
        self.assertEqual(dialog.empty_diagnostics_label.text(), "No diagnostic findings")

        dialog.backup_rows[0].restore_button.click()
        confirm = dialog._restore_dialog
        self.assertIsNotNone(confirm)
        self.assertEqual(confirm.windowTitle(), "Restore backup")
        self.assertIn("b1", confirm.message_label.text())
        self.assertIn("onboarding.apply", confirm.message_label.text())
        labels = [label.text() for label in confirm.diff_labels]
        self.assertEqual(labels, ["Restore  .hek/VERSION", "Remove  new-file.txt"])
        self.assertIn("overwritten", confirm.warning_label.text())
        set_language("zh-CN")
        self.assertEqual(confirm.windowTitle(), "恢复备份")
        self.assertEqual(
            [label.text() for label in confirm.diff_labels],
            ["恢复  .hek/VERSION", "移除  new-file.txt"],
        )
        self.assertEqual(confirm.confirm_button.text(), "确认恢复")
        set_language("en")
        confirm.confirm_button.click()
        self.assertTrue(
            _wait(lambda: fake.restore_calls == [(str(root.resolve()), "b1")])
        )
        self.assertTrue(_wait(lambda: dialog._restore_dialog is None))
        self.assertTrue(
            _wait(lambda: dialog.status_label.text() == "Backup b1 restored.")
        )
        self.assertGreaterEqual(len(fake.diagnose_calls), 2)
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        self.assertTrue(_wait(lambda: not dialog.busy))
        self.assertEqual(dialog.status_label.text(), "Backup b1 restored.")

        # Restore failure surfaces per-target error and keeps the dialog usable.
        fake.restore_result = {
            "backup_id": "b1",
            "operation": "onboarding.apply",
            "results": [
                {"target": ".hek/VERSION", "status": "error", "message": "permission denied"}
            ],
        }
        dialog.backup_rows[0].restore_button.click()
        confirm = dialog._restore_dialog
        self.assertIsNotNone(confirm)
        confirm.confirm_button.click()
        self.assertTrue(
            _wait(lambda: ".hek/VERSION: permission denied" in dialog.status_label.text())
        )
        self.assertFalse(dialog.busy)
        dialog.close_button.click()
        self.assertTrue(_wait(lambda: detail._maintenance_dialog is None))

    def test_project_maintenance_cancel_discards_in_flight_results(self) -> None:
        import threading

        from hek_desktop.navigation import PageKey

        class GatedMaintenanceService:
            def __init__(self) -> None:
                self.gate: threading.Event | None = threading.Event()
                self.diagnose_calls = 0

            def diagnose(self, root):
                self.diagnose_calls += 1
                gate = self.gate
                if gate is not None:
                    self.gate = None
                    gate.wait(3.0)
                return {
                    "findings": [
                        {
                            "id": "late",
                            "code": "custom.late",
                            "severity": "informational",
                            "area": "project",
                            "message": "Late result",
                        }
                    ]
                }

            def list_backups(self, root):
                return []

            def restore_backup(self, root, backup_id):
                return {"backup_id": backup_id, "results": []}

        root, workspace = self._maintenance_project("maint-cancel")
        fake = GatedMaintenanceService()
        gate = fake.gate
        window = self._make_window(maintenance_service=fake)
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        detail.maintenance_button.click()
        dialog = detail._maintenance_dialog
        self.assertTrue(dialog.busy)
        self.assertTrue(dialog.progress_bar.isVisible())
        self.assertEqual(dialog.progress_label.text(), "Running diagnostics…")
        self.assertTrue(dialog.cancel_button.isVisible())
        self.assertTrue(dialog.cancel_button.isEnabled())
        dialog.cancel_button.click()
        self.assertFalse(dialog.busy)
        self.assertFalse(dialog.progress_bar.isVisible())
        self.assertFalse(dialog.cancel_button.isVisible())
        self.assertEqual(dialog.status_label.text(), "Cancelled")
        assert gate is not None
        gate.set()
        _wait(lambda: False, timeout=0.15)
        # The stale in-flight result is discarded; nothing was rendered.
        self.assertEqual(dialog.diagnostic_cards, [])
        self.assertEqual(dialog.status_label.text(), "Cancelled")
        # A subsequent refresh loads normally.
        dialog.diagnostics_refresh_button.click()
        self.assertTrue(
            _wait(lambda: not dialog.busy and len(dialog.diagnostic_cards) == 1)
        )
        self.assertEqual(dialog.diagnostic_cards[0].message_label.text(), "Late result")
        dialog.close_button.click()
        self.assertTrue(_wait(lambda: detail._maintenance_dialog is None))


    # ── git commit panel (5.5) ────────────────────────────────────────────
    def _git_service_fake(self, files: list[dict], *, author_configured: bool = True):
        class FakeGitService:
            def __init__(self) -> None:
                self.status_calls: list[str] = []
                self.diff_calls: list[tuple] = []
                self.commit_calls: list[tuple] = []
                self.files = [dict(item) for item in files]
                self.diff_text = "--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n"
                self.author_configured = author_configured
                self.commit_result: dict = {
                    "status": "ok",
                    "exit_code": 0,
                    "commit": "abc1234def5678",
                    "branch": "main",
                    "pushed": False,
                    "hooks_ran": True,
                }
                self.commit_gate = None
                self.status_gate = None

            def status(self, root):
                self.status_calls.append(str(root))
                gate = self.status_gate
                if gate is not None:
                    self.status_gate = None
                    gate.wait(3.0)
                return {
                    "status": "ok",
                    "exit_code": 0,
                    "repo_root": str(root),
                    "branch": "main",
                    "detached": False,
                    "has_commits": True,
                    "files": [dict(item) for item in self.files],
                    "pending_count": len(self.files),
                    "clean": not self.files,
                    "author": (
                        {"name": "Test", "email": "t@example.com"}
                        if self.author_configured
                        else {"name": None, "email": None}
                    ),
                    "author_configured": self.author_configured,
                    "warnings": [],
                }

            def diff(self, root, files=None, *, staged=False):
                self.diff_calls.append((str(root), list(files or []), bool(staged)))
                return {
                    "status": "ok",
                    "exit_code": 0,
                    "files": list(files or []),
                    "staged": bool(staged),
                    "diff": self.diff_text,
                }

            def commit(self, root, files, message):
                self.commit_calls.append((str(root), list(files), str(message)))
                gate = self.commit_gate
                if gate is not None:
                    self.commit_gate = None
                    gate.wait(3.0)
                result = dict(self.commit_result)
                if result.get("status") == "ok":
                    committed = set(files)
                    self.files = [
                        item for item in self.files if item.get("path") not in committed
                    ]
                return result

        return FakeGitService()

    def test_project_git_commit_panel_status_diff_select_commit_and_i18n(self) -> None:
        from hek_desktop.i18n import set_language
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "git-panel-repo"
        (root / ".git").mkdir(parents=True)
        (root / ".hek").mkdir()
        (root / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        workspace = self.service.create_workspace("GitPanel", str(root))
        fake = self._git_service_fake(
            [
                {"path": "a.txt", "code": " M", "staged": False, "unstaged": True, "untracked": False},
                {"path": "b.txt", "code": "??", "staged": False, "unstaged": False, "untracked": True},
            ]
        )
        window = self._make_window(git_service=fake)
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        self.assertEqual(detail.git_button.text(), "commit")
        self.assertEqual(detail.git_button.toolTip(), "Git commit")
        detail.git_button.click()
        dialog = detail._git_controller.dialog
        self.assertIsNotNone(dialog)
        self.assertEqual(dialog.windowTitle(), "Commit changes")
        self.assertTrue(
            _wait(lambda: not dialog.busy and dialog.file_list.count() == 2)
        )
        self.assertEqual(dialog.repo_label.text(), "Repository: git-panel-repo")
        self.assertEqual(dialog.branch_label.text(), "Branch: main")
        self.assertEqual(dialog.author_label.text(), "Author: Test <t@example.com>")
        self.assertFalse(dialog.warning_label.isVisible())
        self.assertEqual(dialog.files_title.text(), "Changed files (2)")
        self.assertFalse(dialog.empty_label.isVisible())
        self.assertFalse(dialog.commit_button.isEnabled())
        self.assertEqual(dialog.hint_label.text(), "Hooks run normally; nothing is pushed and --no-verify is never used.")

        # Selecting a file loads its diff; checking it enables commit after message.
        dialog.file_list.setCurrentRow(0)
        self.assertTrue(
            _wait(
                lambda: fake.diff_calls
                == [(str(root.resolve()), ["a.txt"], False)]
            )
        )
        self.assertTrue(_wait(lambda: "+new" in dialog.diff_view.toPlainText()))
        self.assertEqual(dialog.diff_title.text(), "Diff: a.txt")
        item0 = dialog.file_list.item(0)
        item0.setCheckState(Qt.CheckState.Checked)
        dialog.message_edit.setPlainText("feat: update a")
        self.assertTrue(dialog.commit_button.isEnabled())
        dialog.commit_button.click()
        self.assertTrue(
            _wait(
                lambda: fake.commit_calls
                == [(str(root.resolve()), ["a.txt"], "feat: update a")]
            )
        )
        self.assertTrue(
            _wait(
                lambda: not dialog.busy
                and dialog.file_list.count() == 1
                and dialog.status_label.text() == "Committed abc1234"
            )
        )
        self.assertEqual(dialog.message(), "")
        self.assertFalse(dialog.commit_button.isEnabled())
        self.assertEqual(
            dialog.file_list.item(0).data(Qt.ItemDataRole.UserRole), "b.txt"
        )
        self.assertGreaterEqual(len(fake.status_calls), 2)

        set_language("zh-CN")
        self.assertEqual(dialog.windowTitle(), "提交变更")
        self.assertEqual(dialog.repo_label.text(), "仓库：git-panel-repo")
        self.assertEqual(dialog.branch_label.text(), "分支：main")
        self.assertEqual(dialog.files_title.text(), "变更文件（1）")
        self.assertEqual(dialog.commit_button.text(), "提交所选")
        self.assertEqual(dialog.hint_label.text(), "本地钩子会正常执行；不会自动 push，也不使用 --no-verify。")
        set_language("en")

        dialog.refresh_button.click()
        self.assertTrue(_wait(lambda: len(fake.status_calls) >= 3))
        dialog.close_button.click()
        self.assertTrue(_wait(lambda: detail._git_controller.dialog is None))

    def test_workspace_overview_git_entries_are_per_repository_with_hook_failure(self) -> None:
        from hek_desktop.navigation import PageKey

        parent = self.tmp_path / "git-multi"
        api = parent / "api"
        web = parent / "web"
        for repo in (api, web):
            (repo / ".git").mkdir(parents=True)
            (repo / ".hek").mkdir()
            (repo / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        workspace = self.service.create_workspace("GitMulti", str(parent))

        statuses: dict[str, dict] = {}

        class PerRepoGitService:
            def __init__(self) -> None:
                self.status_calls: list[str] = []
                self.commit_calls: list[tuple] = []

            def status(self, root):
                self.status_calls.append(str(root))
                return {
                    "status": "ok",
                    "branch": "main",
                    "files": [
                        {"path": "file.txt", "code": " M", "staged": False}
                    ] if str(root) == str(api.resolve()) else [],
                    "author": {"name": "T", "email": "t@e.com"},
                    "author_configured": True,
                }

            def diff(self, root, files=None, *, staged=False):
                return {"status": "ok", "files": list(files or []), "diff": "+x\n"}

            def commit(self, root, files, message):
                self.commit_calls.append((str(root), list(files), str(message)))
                if str(root) == str(api.resolve()):
                    return {
                        "status": "error",
                        "exit_code": 2,
                        "errors": ["pre-commit hook rejected the commit"],
                        "hook_failure": True,
                    }
                return {"status": "ok", "commit": "1111111222", "hooks_ran": True, "pushed": False}

        fake = PerRepoGitService()
        window = self._make_window(git_service=fake)
        window.navigator.go(
            PageKey.WORKSPACE_OVERVIEW, workspace_id=workspace.workspace_id
        )
        overview = window.workspace_overview_page
        self.assertTrue(_wait(lambda: overview.state == "ready"))
        self.assertEqual(len(overview.project_rows), 2)
        self.assertTrue(overview.project_rows[0].git_button.isVisible())
        self.assertEqual(overview.project_rows[0].git_button.text(), "commit")

        # Row git action opens the dialog for that repository only.
        overview.project_rows[0].git_button.click()
        dialog = overview._git_controller.dialog
        self.assertIsNotNone(dialog)
        self.assertTrue(_wait(lambda: not dialog.busy))
        self.assertEqual(dialog.repo_label.text(), "Repository: api")
        self.assertEqual(fake.status_calls[-1], str(api.resolve()))
        dialog.file_list.item(0).setCheckState(Qt.CheckState.Checked)
        dialog.message_edit.setPlainText("try commit")
        dialog.commit_button.click()
        self.assertTrue(
            _wait(lambda: "Git hook failed: pre-commit hook rejected the commit" in dialog.status_label.text())
        )
        self.assertFalse(dialog.busy)
        self.assertEqual(dialog.file_list.count(), 1)
        self.assertEqual(fake.commit_calls[-1][0], str(api.resolve()))
        dialog.close_button.click()
        self.assertTrue(_wait(lambda: overview._git_controller.dialog is None))

        # The other repository gets an independent dialog and clean state.
        overview.project_rows[1].git_button.click()
        dialog = overview._git_controller.dialog
        self.assertTrue(_wait(lambda: not dialog.busy))
        self.assertEqual(dialog.repo_label.text(), "Repository: web")
        self.assertEqual(fake.status_calls[-1], str(web.resolve()))
        self.assertEqual(dialog.file_list.count(), 0)
        self.assertTrue(dialog.empty_label.isVisible())
        self.assertEqual(dialog.empty_label.text(), "Working tree clean")
        self.assertFalse(dialog.commit_button.isEnabled())
        dialog.close_button.click()
        self.assertTrue(_wait(lambda: overview._git_controller.dialog is None))

    def test_project_git_dialog_requires_author_and_cancel_discards_in_flight_commit(self) -> None:
        import threading

        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "git-cancel-repo"
        (root / ".git").mkdir(parents=True)
        (root / ".hek").mkdir()
        (root / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        workspace = self.service.create_workspace("GitCancel", str(root))
        fake = self._git_service_fake(
            [{"path": "a.txt", "code": " M", "staged": False}],
            author_configured=False,
        )
        window = self._make_window(git_service=fake)
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        detail.git_button.click()
        dialog = detail._git_controller.dialog
        self.assertTrue(_wait(lambda: not dialog.busy and dialog.file_list.count() == 1))
        self.assertTrue(dialog.warning_label.isVisible())
        self.assertEqual(
            dialog.warning_label.text(),
            "Git user.name / user.email are not configured for this repository.",
        )
        dialog.file_list.item(0).setCheckState(Qt.CheckState.Checked)
        dialog.message_edit.setPlainText("msg")
        self.assertFalse(dialog.commit_button.isEnabled())

        # Author configured on refresh -> commit enabled; cancel discards in-flight result.
        fake.author_configured = True
        dialog.refresh_button.click()
        self.assertTrue(
            _wait(
                lambda: not dialog.busy
                and dialog.file_list.count() == 1
                and dialog.warning_label.isVisible() is False
            )
        )
        dialog.file_list.item(0).setCheckState(Qt.CheckState.Checked)
        dialog.message_edit.setPlainText("msg")
        self.assertTrue(dialog.commit_button.isEnabled())
        gate = threading.Event()
        fake.commit_gate = gate
        dialog.commit_button.click()
        self.assertTrue(dialog.busy)
        self.assertTrue(dialog.progress_bar.isVisible())
        self.assertEqual(dialog.progress_label.text(), "Committing…")
        self.assertTrue(dialog.cancel_button.isVisible())
        dialog.cancel_button.click()
        self.assertFalse(dialog.busy)
        self.assertFalse(dialog.progress_bar.isVisible())
        self.assertFalse(dialog.cancel_button.isVisible())
        self.assertEqual(dialog.status_label.text(), "Cancelled")
        gate.set()
        _wait(lambda: False, timeout=0.15)
        # Stale in-flight commit result was discarded (status stays Cancelled).
        self.assertEqual(dialog.status_label.text(), "Cancelled")
        self.assertEqual(len(fake.status_calls), 2)
        # A fresh commit succeeds normally after cancel.
        dialog.commit_button.click()
        self.assertTrue(
            _wait(lambda: dialog.status_label.text() == "Committed abc1234")
        )
        self.assertEqual(len(fake.commit_calls), 2)
        dialog.close_button.click()
        self.assertTrue(_wait(lambda: detail._git_controller.dialog is None))


    # ── workspace board (6.5) ─────────────────────────────────────────────
    def _board_workspace(self, name: str):
        root = self.tmp_path / name
        for child in ("api", "web"):
            repo = root / child
            (repo / ".git").mkdir(parents=True)
            (repo / ".hek").mkdir()
            (repo / ".hek" / "VERSION").write_text("2.0.43\n", encoding="utf-8")
        workspace = self.service.create_workspace("BoardWS", str(root))
        return root / "api", root / "web", workspace

    def test_workspace_board_dialog_shows_plan_members_contracts_session_and_pages(self) -> None:
        from PySide6.QtGui import QGuiApplication

        from hek_desktop.i18n import set_language
        from hek_desktop.navigation import PageKey

        api, web, workspace = self._board_workspace("board-display")

        def board_data(page: int) -> dict:
            return {
                "schema_version": 1,
                "generated_at": "2026-12-27T00:00:00Z",
                "workspace_id": workspace.workspace_id,
                "name": "BoardWS",
                "primary_unit_id": "api",
                "health": "ok",
                "diagnostics": [
                    {
                        "code": "workspace.brief-stale",
                        "level": "warning",
                        "area": "workspace",
                        "message": "brief is stale",
                    }
                ],
                "units": [
                    {
                        "unit_id": "api",
                        "path": str(api.resolve()),
                        "primary": True,
                        "availability": "local",
                        "path_exists": True,
                        "status": "ok",
                        "kit_version": "2.0.43",
                        "changes": [
                            {
                                "unit_id": "api",
                                "change_id": "workspace-plan",
                                "role": "coordinator",
                                "tasks": {"done": 2, "total": 5},
                                "approval_status": "pending",
                                "gates": {"stage": "review", "summary": "passed"},
                            }
                        ],
                        "total_changes": 1,
                        "git": {"branch": "main", "pending_count": 2, "clean": False},
                        "approvals": [{"subject": "workspace-plan"}],
                        "gate_config": {"preset": "standard", "enabled_total": 3, "blocked": False},
                        "brief": {"stale": True, "missing": False},
                        "diagnostics": [],
                    },
                    {
                        "unit_id": "web",
                        "path": str(web.resolve()),
                        "primary": False,
                        "availability": "local",
                        "path_exists": True,
                        "status": "ok",
                        "kit_version": "2.0.43",
                        "changes": [],
                        "total_changes": 0,
                        "git": {"branch": "main", "pending_count": 0, "clean": True},
                        "approvals": [],
                        "gate_config": {"preset": "standard", "enabled_total": 2, "blocked": False},
                        "brief": {"stale": False, "missing": False},
                        "diagnostics": [],
                    },
                ],
                "coordinator_change": {
                    "change_id": "workspace-plan",
                    "tasks": {"done": 2, "total": 5},
                    "approval_status": "pending",
                    "gates": {"summary": "passed"},
                },
                "contracts": [{"contract": "api-schema", "provider": "api", "consumers": ["web"]}],
                "contract_edges": [{"contract": "api-schema", "provider": "api", "consumer": "web"}],
                "sessions": {
                    "launchable": True,
                    "primary_unit_id": "api",
                    "primary_path": str(api.resolve()),
                    "writable_units": ["api", "web"],
                    "env_keys": ["HEK_WORKSPACE_ID", "HEK_WORKSPACE_BINDING"],
                },
                "pagination": {
                    "page": page,
                    "page_size": 50,
                    "total_changes": 4,
                    "has_more": page == 1,
                },
                "cached": False,
            }

        class FakeBoardService:
            def __init__(self) -> None:
                self.board_calls: list[tuple] = []
                self.session_calls: list[str] = []
                self.session_result = {
                    "allowed": True,
                    "status": "ok",
                    "workspace_id": workspace.workspace_id,
                    "primary_unit_id": "api",
                    "primary_path": str(api.resolve()),
                    "writable_units": ["api", "web"],
                    "env": {
                        "HEK_WORKSPACE_ID": workspace.workspace_id,
                        "HEK_WORKSPACE_BINDING": "C:/bindings/ws.json",
                    },
                    "prompt": "Workspace session prompt",
                }

            def board(self, workspace_id, *, page=1, page_size=50, force_refresh=False):
                self.board_calls.append((workspace_id, page, force_refresh))
                data = board_data(page)
                data["cached"] = not force_refresh
                return {"status": "ok", "exit_code": 0, "data": data, "cached": data["cached"], "diagnostics": []}

            def session(self, workspace_id):
                self.session_calls.append(workspace_id)
                return dict(self.session_result)

        fake = FakeBoardService()
        window = self._make_window(board_service=fake)
        window.navigator.go(
            PageKey.WORKSPACE_OVERVIEW, workspace_id=workspace.workspace_id
        )
        overview = window.workspace_overview_page
        self.assertTrue(_wait(lambda: overview.state == "ready"))
        self.assertEqual(overview.board_button.text(), "dashboard")
        self.assertEqual(overview.board_button.toolTip(), "Workspace board")
        overview.board_button.click()
        dialog = overview._board_controller.dialog
        self.assertIsNotNone(dialog)
        self.assertEqual(dialog.windowTitle(), "Workspace board")
        self.assertTrue(
            _wait(lambda: not dialog.busy and len(dialog.unit_cards) == 2)
        )
        self.assertEqual(fake.board_calls[0], (workspace.workspace_id, 1, True))
        self.assertEqual(fake.session_calls, [workspace.workspace_id])
        self.assertIn("BoardWS", dialog.subtitle_label.text())
        self.assertIn("Health: Healthy", dialog.subtitle_label.text())
        self.assertIn("fresh", dialog.subtitle_label.text())
        self.assertEqual(dialog.diagnostic_texts, ["brief is stale"])
        self.assertFalse(dialog.empty_diagnostics_label.isVisible())
        self.assertEqual(dialog.coordinator_label.text(), "Coordinator: workspace-plan")
        self.assertIn("tasks 2/5", dialog.coordinator_meta_label.text())
        self.assertIn("approval pending", dialog.coordinator_meta_label.text())
        self.assertIn("gates passed", dialog.coordinator_meta_label.text())
        self.assertEqual(dialog.changes_total_label.text(), "4 active change(s) in workspace")
        self.assertEqual(dialog.page_label.text(), "Page 1 · 50 per page")
        self.assertFalse(dialog.prev_button.isEnabled())
        self.assertTrue(dialog.next_button.isEnabled())

        api_card, web_card = dialog.unit_cards
        self.assertEqual(api_card.name_label.text(), "api")
        self.assertTrue(_wait(lambda: api_card.primary_label.isVisible()))
        self.assertEqual(api_card.primary_label.text(), "Primary")
        self.assertEqual(api_card.status_label.text(), "Ready")
        self.assertEqual(api_card.kit_label.text(), "HEK 2.0.43")
        self.assertEqual(api_card.git_label.text(), "Git: main · 2 pending")
        self.assertEqual(api_card.gates_label.text(), "Gates: standard · 3 enabled")
        self.assertEqual(api_card.approvals_label.text(), "Pending approvals: 1")
        self.assertEqual(api_card.brief_label.text(), "Brief: stale")
        lines = api_card.change_lines
        self.assertEqual(
            lines,
            ["workspace-plan · coordinator · tasks 2/5 · approval pending · gates passed"],
        )
        self.assertEqual(web_card.primary_label.isVisible(), False)
        self.assertEqual(web_card.git_label.text(), "Git: main · clean")
        self.assertEqual(web_card.changes_label.text(), "No active changes")

        self.assertEqual(
            dialog.contract_texts,
            ["api-schema: api → web", "api → web (api-schema)"],
        )
        self.assertEqual(
            dialog.session_status_label.text(), "Launchable from the primary repository"
        )
        self.assertIn("api", dialog.session_primary_label.text())
        self.assertIn("api, web", dialog.session_writable_label.text())
        self.assertIn("HEK_WORKSPACE_ID", dialog.session_env_label.text())
        self.assertTrue(dialog.copy_session_button.isEnabled())
        dialog.copy_session_button.click()
        clipboard_text = QGuiApplication.clipboard().text()
        self.assertIn(f"HEK_WORKSPACE_ID={workspace.workspace_id}", clipboard_text)
        self.assertIn("Workspace session prompt", clipboard_text)
        self.assertEqual(dialog.status_label.text(), "Session config copied.")

        # Pagination loads the next page without force refresh.
        dialog.next_button.click()
        self.assertTrue(
            _wait(
                lambda: not dialog.busy
                and dialog.page_label.text() == "Page 2 · 50 per page"
            )
        )
        self.assertIn((workspace.workspace_id, 2, False), fake.board_calls)
        self.assertTrue(dialog.prev_button.isEnabled())
        self.assertFalse(dialog.next_button.isEnabled())
        self.assertIn("cached", dialog.subtitle_label.text())

        # Refresh forces a fresh board aggregation for the current page.
        dialog.refresh_button.click()
        self.assertTrue(
            _wait(
                lambda: (workspace.workspace_id, 2, True) in fake.board_calls
                and not dialog.busy
            )
        )
        self.assertIn("fresh", dialog.subtitle_label.text())

        set_language("zh-CN")
        self.assertEqual(overview.board_button.toolTip(), "工作区看板")
        self.assertEqual(dialog.windowTitle(), "工作区看板")
        self.assertIn("健康：健康", dialog.subtitle_label.text())
        self.assertEqual(dialog.coordinator_label.text(), "协调变更：workspace-plan")
        self.assertEqual(dialog.changes_total_label.text(), "工作区共 4 个活跃变更")
        self.assertEqual(dialog.page_label.text(), "第 2 页 · 每页 50 条")
        self.assertEqual(dialog.next_button.text(), "下一页")
        self.assertEqual(dialog.prev_button.text(), "上一页")
        self.assertEqual(dialog.copy_session_button.text(), "复制会话配置")
        self.assertEqual(dialog.contract_texts[0], "api-schema：api → web")
        self.assertEqual(dialog.unit_cards[0].primary_label.text(), "主仓")
        set_language("en")

        dialog.close_button.click()
        self.assertTrue(_wait(lambda: overview._board_controller.dialog is None))

    def test_workspace_board_blocked_error_cancel_and_blocked_session(self) -> None:
        import threading

        from hek_desktop.navigation import PageKey

        api, web, workspace = self._board_workspace("board-cancel")

        class GatedBoardService:
            def __init__(self) -> None:
                self.mode = "blocked"
                self.gate: threading.Event | None = None
                self.calls: list[tuple] = []

            def board(self, workspace_id, *, page=1, page_size=50, force_refresh=False):
                self.calls.append((page, force_refresh))
                gate = self.gate
                if gate is not None:
                    self.gate = None
                    gate.wait(3.0)
                if self.mode == "blocked":
                    return {
                        "status": "blocked",
                        "exit_code": 2,
                        "data": None,
                        "errors": ["workspace binding not found: ws-board"],
                        "diagnostics": [
                            {
                                "code": "workspace.binding-stale",
                                "level": "blocked",
                                "area": "workspace",
                                "message": "binding not found: ws-board",
                            }
                        ],
                    }
                return {
                    "status": "ok",
                    "exit_code": 0,
                    "data": {
                        "name": "BoardWS",
                        "health": "degraded",
                        "generated_at": "2026-12-27T00:00:00Z",
                        "cached": False,
                        "diagnostics": [],
                        "coordinator_change": None,
                        "changes_total": 0,
                        "pagination": {"page": page, "page_size": 50, "total_changes": 0, "has_more": False},
                        "units": [
                            {
                                "unit_id": "api",
                                "path": str(api.resolve()),
                                "primary": True,
                                "status": "not-onboarded",
                                "kit_version": None,
                                "git": None,
                                "gate_config": None,
                                "approvals": [],
                                "brief": {"stale": False, "missing": True},
                                "changes": [],
                            }
                        ],
                        "contracts": [],
                        "contract_edges": [],
                        "sessions": {
                            "launchable": True,
                            "primary_unit_id": "api",
                            "primary_path": str(api.resolve()),
                            "writable_units": ["api"],
                            "env_keys": ["HEK_WORKSPACE_ID"],
                        },
                    },
                    "cached": False,
                    "diagnostics": [],
                }

            def session(self, workspace_id):
                return {
                    "allowed": False,
                    "status": "blocked",
                    "code": "workspace.primary-missing",
                    "message": "binding stale",
                }

        fake = GatedBoardService()
        window = self._make_window(board_service=fake)
        window.navigator.go(
            PageKey.WORKSPACE_OVERVIEW, workspace_id=workspace.workspace_id
        )
        overview = window.workspace_overview_page
        self.assertTrue(_wait(lambda: overview.state == "ready"))
        overview.board_button.click()
        dialog = overview._board_controller.dialog
        self.assertIsNotNone(dialog)
        self.assertTrue(
            _wait(
                lambda: not dialog.busy
                and "workspace binding not found" in dialog.status_label.text()
            )
        )
        self.assertEqual(dialog.unit_cards, [])
        self.assertFalse(dialog.status_label.isVisible() is False)

        # A long load can be cancelled; the late result is discarded.
        fake.mode = "ok"
        gate = threading.Event()
        fake.gate = gate
        dialog.refresh_button.click()
        self.assertTrue(dialog.busy)
        self.assertTrue(dialog.progress_bar.isVisible())
        self.assertEqual(dialog.progress_label.text(), "Loading board…")
        self.assertTrue(dialog.cancel_button.isVisible())
        dialog.cancel_button.click()
        self.assertFalse(dialog.busy)
        self.assertFalse(dialog.progress_bar.isVisible())
        self.assertEqual(dialog.status_label.text(), "Cancelled")
        gate.set()
        _wait(lambda: False, timeout=0.15)
        self.assertEqual(dialog.unit_cards, [])
        self.assertEqual(dialog.status_label.text(), "Cancelled")

        # Refresh after cancel loads degraded board with blocked session info.
        dialog.refresh_button.click()
        self.assertTrue(_wait(lambda: not dialog.busy and len(dialog.unit_cards) == 1))
        self.assertIn("Health: Degraded", dialog.subtitle_label.text())
        card = dialog.unit_cards[0]
        self.assertEqual(card.status_label.text(), "Not onboarded")
        self.assertEqual(card.git_label.text(), "Git: unavailable")
        self.assertEqual(card.gates_label.text(), "Gates: not configured")
        self.assertEqual(card.brief_label.text(), "Brief: missing")
        self.assertEqual(dialog.contract_texts, ["No contracts"])
        self.assertEqual(
            dialog.session_status_label.text(), "Session unavailable: binding stale"
        )
        self.assertFalse(dialog.copy_session_button.isEnabled())
        dialog.close_button.click()
        self.assertTrue(_wait(lambda: overview._board_controller.dialog is None))


    # ── approval configuration (5.1) ──────────────────────────────────────
    def test_project_approval_config_plan_confirm_apply_and_i18n(self) -> None:
        from hek_desktop.i18n import set_language
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "approval-config-repo"
        (root / ".git").mkdir(parents=True)
        (root / ".hek").mkdir()
        (root / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        workspace = self.service.create_workspace("ApprovalCfg", str(root))

        class FakeApprovalConfigService:
            def __init__(self) -> None:
                self.get_calls: list[str] = []
                self.plan_calls: list[tuple] = []
                self.apply_calls: list[tuple] = []
                self.raw = "schema_version: 1\napproval_mode: single\napprovers: []\n"
                self.digest = "sha256:old"
                self.missing = False
                self.valid = True
                self.errors: list[str] = []
                self.plan_result: dict = {
                    "status": "preview",
                    "unchanged": False,
                    "plan_id": "plan-approval-1",
                    "actions": [
                        {
                            "kind": "sync",
                            "target": ".hek/project/approval.yaml",
                            "reason": "update approval configuration",
                        }
                    ],
                    "warnings": [
                        {
                            "code": "approval.invalid",
                            "level": "warning",
                            "message": "team approval mode is reserved for a later release",
                        }
                    ],
                    "digest": "sha256:new",
                }

            def get(self, project_root):
                self.get_calls.append(str(project_root))
                return {
                    "status": "ok" if self.valid or not self.errors else "invalid",
                    "raw": self.raw,
                    "missing": self.missing,
                    "valid": self.valid,
                    "errors": list(self.errors),
                    "digest": self.digest if self.valid else None,
                    "path": ".hek/project/approval.yaml",
                }

            def plan(self, project_root, yaml_text, *, reason="update approval configuration"):
                self.plan_calls.append((str(project_root), str(yaml_text)))
                result = dict(self.plan_result)
                result["config"] = {}
                if result.get("status") == "blocked":
                    result["diagnostics"] = [
                        {
                            "code": "approval.config-invalid",
                            "level": "blocked",
                            "area": "approval",
                            "message": "; ".join(result.get("errors") or []),
                        }
                    ]
                return result

            def apply(self, project_root, plan_id):
                self.apply_calls.append((str(project_root), plan_id))
                self.raw = "schema_version: 1\napproval_mode: single\napprovers: [alice]\n"
                self.digest = "sha256:new"
                return {
                    "status": "ok",
                    "backup_id": "bk-1",
                    "digest": "sha256:new",
                    "audit": {
                        "event": "approval.config.updated",
                        "digest": "sha256:new",
                        "plan_id": plan_id,
                    },
                    "results": [{"kind": "sync", "target": ".hek/project/approval.yaml", "status": "ok"}],
                }

        fake = FakeApprovalConfigService()
        window = self._make_window(approval_config_service=fake)
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        self.assertEqual(detail.approval_config_button.text(), "verified_user")
        self.assertEqual(detail.approval_config_button.toolTip(), "Approval configuration")
        detail.approval_config_button.click()
        dialog = detail._approval_config_controller.dialog
        self.assertIsNotNone(dialog)
        self.assertEqual(dialog.windowTitle(), "Approval configuration")
        self.assertTrue(
            _wait(lambda: not dialog.busy and bool(dialog.current_text().strip()))
        )
        self.assertEqual(fake.get_calls, [str(root.resolve())])
        self.assertIn("schema_version: 1", dialog.current_text())
        self.assertEqual(dialog.current_label.text(), "Valid · digest sha256:old")
        self.assertIn(".hek/project/approval.yaml", dialog.editor_label.text())
        self.assertTrue(dialog.plan_button.isEnabled())
        self.assertFalse(dialog.apply_button.isEnabled())
        self.assertFalse(dialog.preview_label.isVisible())

        new_text = "schema_version: 1\napproval_mode: team\napprovers: [alice]\n"
        dialog.editor.setPlainText(new_text)
        dialog.plan_button.click()
        self.assertTrue(
            _wait(lambda: fake.plan_calls == [(str(root.resolve()), new_text)])
        )
        self.assertTrue(_wait(lambda: dialog.preview_ready))
        self.assertIn("Plan plan-approval-1", dialog.preview_label.text())
        self.assertIn("sync .hek/project/approval.yaml", dialog.preview_label.text())
        self.assertIn("sha256:new", dialog.preview_label.text())
        self.assertIn("team approval mode", dialog.preview_label.text())
        self.assertTrue(dialog.apply_button.isEnabled())

        # Editing after preview invalidates the pending plan.
        dialog.editor.setPlainText(new_text + "# edited\n")
        self.assertFalse(dialog.preview_ready)
        self.assertFalse(dialog.apply_button.isEnabled())
        self.assertFalse(dialog.preview_label.isVisible())
        dialog.editor.setPlainText(new_text)
        dialog.plan_button.click()
        self.assertTrue(
            _wait(lambda: dialog.preview_ready and len(fake.plan_calls) == 2)
        )
        dialog.apply_button.click()
        self.assertTrue(
            _wait(lambda: fake.apply_calls == [(str(root.resolve()), "plan-approval-1")])
        )
        self.assertTrue(
            _wait(
                lambda: "Approval configuration updated · digest sha256:new · backup bk-1"
                in dialog.status_label.text()
            )
        )
        self.assertIn("approvers: [alice]", dialog.current_text())
        self.assertEqual(dialog.current_label.text(), "Valid · digest sha256:new")
        self.assertFalse(dialog.apply_button.isEnabled())
        self.assertEqual(len(fake.get_calls), 2)

        set_language("zh-CN")
        self.assertEqual(dialog.windowTitle(), "审批配置")
        self.assertEqual(detail.approval_config_button.toolTip(), "审批配置")
        self.assertEqual(dialog.plan_button.text(), "生成变更计划")
        self.assertEqual(dialog.apply_button.text(), "确认并应用")
        self.assertEqual(dialog.current_label.text(), "有效 · 摘要 sha256:new")
        set_language("en")

        dialog.close_button.click()
        self.assertTrue(
            _wait(lambda: detail._approval_config_controller.dialog is None)
        )

    def test_project_approval_config_validation_invalid_file_and_cancel(self) -> None:
        import threading

        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "approval-config-validate"
        (root / ".git").mkdir(parents=True)
        (root / ".hek").mkdir()
        (root / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        workspace = self.service.create_workspace("ApprovalCfg2", str(root))

        class ValidationApprovalService:
            def __init__(self) -> None:
                self.get_calls = 0
                self.plan_calls: list[str] = []
                self.get_gate: threading.Event | None = None
                self.get_result: dict = {
                    "status": "invalid",
                    "raw": "schema_version: 99\n",
                    "missing": False,
                    "valid": False,
                    "errors": ["unsupported approval.yaml schema_version: 99"],
                    "digest": None,
                }

            def get(self, project_root):
                self.get_calls += 1
                gate = self.get_gate
                if gate is not None:
                    self.get_gate = None
                    gate.wait(3.0)
                return dict(self.get_result)

            def plan(self, project_root, yaml_text, *, reason="update approval configuration"):
                self.plan_calls.append(str(yaml_text))
                if "unknown-scope" in str(yaml_text):
                    return {
                        "status": "blocked",
                        "errors": ["unknown approval scope 'unknown-scope' for approver alice"],
                    }
                if "same" in str(yaml_text):
                    return {
                        "status": "preview",
                        "unchanged": True,
                        "plan_id": "plan-same",
                        "actions": [],
                        "warnings": [],
                        "digest": "sha256:same",
                    }
                raise AssertionError("unexpected text")

            def apply(self, project_root, plan_id):
                raise AssertionError("apply must not run without a pending plan")

        fake = ValidationApprovalService()
        gate = threading.Event()
        fake.get_gate = gate
        window = self._make_window(approval_config_service=fake)
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        detail.approval_config_button.click()
        dialog = detail._approval_config_controller.dialog
        self.assertTrue(dialog.busy)
        self.assertTrue(dialog.progress_bar.isVisible())
        self.assertEqual(dialog.progress_label.text(), "Loading approval configuration…")
        self.assertTrue(dialog.cancel_button.isVisible())
        dialog.cancel_button.click()
        self.assertFalse(dialog.busy)
        self.assertFalse(dialog.progress_bar.isVisible())
        self.assertEqual(dialog.status_label.text(), "Cancelled")
        gate.set()
        _wait(lambda: False, timeout=0.15)
        # Stale in-flight load result discarded.
        self.assertEqual(dialog.current_text(), "")
        self.assertEqual(dialog.status_label.text(), "Cancelled")

        # Refresh loads the invalid existing approval.yaml.
        fake.get_gate = None
        dialog.refresh_button.click()
        self.assertTrue(
            _wait(
                lambda: not dialog.busy
                and "unsupported approval.yaml schema_version" in dialog.current_label.text()
            )
        )
        self.assertEqual(dialog.current_text(), "schema_version: 99\n")
        self.assertTrue(dialog.status_label.isHidden() or dialog.status_label.text() == "")

        # Blocked plan surfaces validation errors and never enables apply.
        dialog.editor.setPlainText("approvers: [{id: alice, scopes: [unknown-scope]}]\n")
        dialog.plan_button.click()
        self.assertTrue(
            _wait(lambda: "unknown approval scope 'unknown-scope'" in dialog.status_label.text())
        )
        self.assertFalse(dialog.preview_ready)
        self.assertFalse(dialog.apply_button.isEnabled())

        # Unchanged configuration previews without enabling apply.
        dialog.editor.setPlainText("same\n")
        dialog.plan_button.click()
        self.assertTrue(
            _wait(lambda: dialog.preview_label.isVisible() and dialog.preview_label.text() == "No changes to apply.")
        )
        self.assertFalse(dialog.preview_ready)
        self.assertFalse(dialog.apply_button.isEnabled())

        # Missing configuration shows the default template from Core.
        fake.get_result = {
            "status": "ok",
            "raw": "schema_version: 1\napproval_mode: single\napprovers: []\n",
            "missing": True,
            "valid": True,
            "errors": [],
            "digest": "sha256:default",
        }
        dialog.refresh_button.click()
        self.assertTrue(
            _wait(
                lambda: not dialog.busy
                and dialog.current_label.text()
                == "Not configured — default configuration shown"
            )
        )
        self.assertIn("approvers: []", dialog.current_text())
        dialog.close_button.click()
        self.assertTrue(
            _wait(lambda: detail._approval_config_controller.dialog is None)
        )

    def test_pending_approval_config_button_opens_approval_config_dialog(self) -> None:
        from hek_desktop.i18n import set_language
        from hek_desktop.navigation import PageKey

        root = self._request_project("request-config-missing")
        workspace = self.service.create_workspace("ReqConfig", str(root))
        requests = FakeDesktopRequestService()
        requests.preview_result = {
            "status": "blocked",
            "error_code": "approval.config-missing",
            "errors": [
                "approval.yaml is not configured; configure approvers in Desktop"
            ],
        }
        self._queue_approval_request(requests, "req-config-1")

        class FakeApprovalConfigService:
            def __init__(self) -> None:
                self.get_calls: list[str] = []

            def get(self, project_root):
                self.get_calls.append(str(project_root))
                return {
                    "status": "ok",
                    "raw": "schema_version: 1\napproval_mode: single\napprovers: []\n",
                    "missing": True,
                    "valid": True,
                    "errors": [],
                    "digest": None,
                    "path": ".hek/project/approval.yaml",
                }

        config_service = FakeApprovalConfigService()
        window = self._make_window(
            desktop_request_service=requests,
            approval_config_service=config_service,
        )
        window.navigator.go(
            PageKey.WORKSPACE_OVERVIEW,
            workspace_id=workspace.workspace_id,
        )
        detail = window.workspace_overview_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        self.assertTrue(_wait(lambda: detail._request_flow.dialog is not None))
        dialog = detail._request_flow.dialog
        self.assertIn(
            "approval.yaml is not configured", dialog.helper_label.text()
        )
        self.assertFalse(dialog.configure_button.isHidden())
        self.assertEqual(dialog.configure_button.text(), "Configure approvers…")
        self.assertFalse(dialog.confirm_button.isEnabled())

        set_language("zh-CN")
        self.assertEqual(dialog.configure_button.text(), "配置审批人…")
        set_language("en")

        dialog.configure_button.click()
        self.assertTrue(
            _wait(lambda: detail._request_flow.dialog is None)
        )
        self.assertTrue(
            _wait(lambda: detail._approval_config_controller.dialog is not None)
        )
        config_dialog = detail._approval_config_controller.dialog
        self.assertTrue(
            _wait(lambda: bool(config_service.get_calls))
        )
        self.assertEqual(
            str(Path(config_service.get_calls[0]).resolve()), str(root.resolve())
        )
        # The pending request stays undecided while approval.yaml is configured.
        self.assertFalse(any(call[0] == "reject" for call in requests.calls))
        self.assertEqual(len(requests.pending), 1)

        requests.preview_result = {
            "status": "ok",
            "preview": {
                "scope": "design",
                "digest": "sha256:abc123",
                "approval_mode": "single",
                "candidates": [{"id": "alice", "name": "Alice Zhang"}],
            },
        }
        config_dialog.close_button.click()
        self.assertTrue(
            _wait(lambda: detail._approval_config_controller.dialog is None)
        )
        self.assertTrue(_wait(lambda: detail._request_flow.dialog is not None))
        reopened = detail._request_flow.dialog
        self.assertEqual(reopened.approver_combo.count(), 1)
        self.assertTrue(reopened.configure_button.isHidden())
        reopened.decline_button.click()
        self.assertTrue(_wait(lambda: detail._request_flow.dialog is None))

    def test_requirement_approval_missing_config_opens_config_dialog(self) -> None:
        from hek_desktop.navigation import PageKey

        root = self._request_project("requirement-config-missing")
        workspace = self.service.create_workspace("ReqConfigLocal", str(root))
        lifecycle = FakeLifecycleService()
        lifecycle.workspace_projects = [
            {
                "unit_id": "api",
                "project_name": "api",
                "project_path": str(root.resolve()),
                "primary": True,
            }
        ]
        lifecycle.requirements = [
            _fake_requirement(
                "fix-config",
                projects=lifecycle.workspace_projects,
                local=True,
            )
        ]
        requests = FakeDesktopRequestService()
        requests.preview_result = {
            "status": "blocked",
            "error_code": "approval.config-missing",
            "errors": [
                "approval.yaml is not configured; configure approvers in Desktop"
            ],
        }

        class FakeApprovalConfigService:
            def __init__(self) -> None:
                self.get_calls: list[str] = []

            def get(self, project_root):
                self.get_calls.append(str(project_root))
                return {
                    "status": "ok",
                    "raw": "schema_version: 1\napproval_mode: single\napprovers: []\n",
                    "missing": True,
                    "valid": True,
                    "errors": [],
                    "digest": None,
                    "path": ".hek/project/approval.yaml",
                }

        config_service = FakeApprovalConfigService()
        window = self._make_window(
            lifecycle_service=lifecycle,
            desktop_request_service=requests,
            approval_config_service=config_service,
        )
        window.navigator.go(
            PageKey.WORKSPACE_OVERVIEW,
            workspace_id=workspace.workspace_id,
        )
        detail = window.workspace_overview_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        self.assertTrue(
            _wait(lambda: detail._lifecycle_controller.state == "ready")
        )
        page = self._open_requirement_detail(window, detail, "fix-config")
        controller = page._controller
        view = page.detail_view
        self.assertTrue(view.approve_button.isEnabled())
        view.approve_button.click()
        self.assertTrue(_wait(lambda: controller._approval_dialog is not None))
        dialog = controller._approval_dialog
        self.assertFalse(dialog.configure_button.isHidden())
        dialog.configure_button.click()
        self.assertTrue(_wait(lambda: controller._approval_dialog is None))
        self.assertTrue(
            _wait(lambda: page._approval_config_controller.dialog is not None)
        )
        config_dialog = page._approval_config_controller.dialog
        self.assertTrue(_wait(lambda: bool(config_service.get_calls)))
        self.assertEqual(
            str(Path(config_service.get_calls[0]).resolve()), str(root.resolve())
        )

        requests.preview_result = {
            "status": "ok",
            "preview": {
                "scope": "design",
                "digest": "sha256:abc123",
                "approval_mode": "single",
                "candidates": [{"id": "alice", "name": "Alice Zhang"}],
            },
        }
        config_dialog.close_button.click()
        self.assertTrue(
            _wait(lambda: page._approval_config_controller.dialog is None)
        )
        self.assertTrue(_wait(lambda: controller._approval_dialog is not None))
        reopened = controller._approval_dialog
        self.assertEqual(reopened.approver_combo.count(), 1)
        self.assertTrue(reopened.configure_button.isHidden())
        reopened.decline_button.click()
        self.assertTrue(_wait(lambda: controller._approval_dialog is None))

    def test_workspace_project_row_has_approval_config_entry(self) -> None:
        from hek_desktop.navigation import PageKey

        root = self._request_project("row-approval-config")
        workspace = self.service.create_workspace("RowCfg", str(root))

        class FakeApprovalConfigService:
            def __init__(self) -> None:
                self.get_calls: list[str] = []

            def get(self, project_root):
                self.get_calls.append(str(project_root))
                return {
                    "status": "ok",
                    "raw": "schema_version: 1\napproval_mode: single\napprovers: []\n",
                    "missing": True,
                    "valid": True,
                    "errors": [],
                    "digest": None,
                    "path": ".hek/project/approval.yaml",
                }

        config_service = FakeApprovalConfigService()
        window = self._make_window(approval_config_service=config_service)
        window.navigator.go(
            PageKey.WORKSPACE_OVERVIEW,
            workspace_id=workspace.workspace_id,
        )
        detail = window.workspace_overview_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        row = detail.project_rows[0]
        self.assertEqual(
            row.approval_config_button.toolTip(), "Approval configuration"
        )
        row.approval_config_button.click()
        self.assertTrue(
            _wait(lambda: detail._approval_config_controller.dialog is not None)
        )
        self.assertTrue(_wait(lambda: bool(config_service.get_calls)))
        self.assertEqual(
            str(Path(config_service.get_calls[0]).resolve()), str(root.resolve())
        )
        detail._approval_config_controller.dialog.close_button.click()
        self.assertTrue(
            _wait(lambda: detail._approval_config_controller.dialog is None)
        )


    # ── one-time migration dialog (4.3/8.4) ───────────────────────────────
    def test_project_migration_dialog_confirm_plan_apply_and_rollback(self) -> None:
        from hek_desktop.i18n import set_language
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "legacy-ui"
        (root / ".git").mkdir(parents=True)
        (root / ".hek").mkdir()
        (root / ".hek" / "VERSION").write_text("1.0.0\n", encoding="utf-8")
        (root / "docs" / "methodology").mkdir(parents=True)
        (root / "docs" / "methodology" / "README.md").write_text("# old\n", encoding="utf-8")
        workspace = self.service.create_workspace("LegacyUI", str(root))

        class FakeMigrationService:
            def __init__(self) -> None:
                self.legacy = True
                self.preflight_calls: list[str] = []
                self.plan_calls: list[tuple] = []
                self.apply_calls: list[tuple] = []
                self.rollback_calls: list[tuple] = []

            def needs_migration(self, project_root):
                return self.legacy

            def preflight(self, project_root):
                self.preflight_calls.append(str(project_root))
                return {
                    "ok": True,
                    "diagnostics": [
                        {
                            "code": "legacy.relayout",
                            "level": "warning",
                            "area": "migration",
                            "message": "pre-0.6 layout detected; will be archived",
                        }
                    ],
                    "legacy": {"installed_version": "1.0.0"},
                }

            def plan(self, project_root, *, confirmations=None, primary=True, agent=None):
                ids = list(confirmations or [])
                self.plan_calls.append((str(project_root), ids))
                if not ids:
                    return {
                        "status": "confirmation-required",
                        "requires_confirmation": True,
                        "manual_items": [
                            {
                                "id": "approval:legacy-change",
                                "kind": "approval",
                                "message": "active change used approval v1; re-approve after migration",
                            },
                            {
                                "id": "relayout",
                                "kind": "relayout",
                                "message": "legacy methodology/fitness docs will be archived",
                            },
                        ],
                        "missing_confirmations": ["approval:legacy-change", "relayout"],
                        "plan_id": None,
                    }
                return {
                    "status": "preview",
                    "plan_id": "plan-mig-1",
                    "from_version": "1.0.0",
                    "to_version": "2.0.45",
                    "manual_items": [],
                    "warnings": [],
                    "plan": {
                        "actions": [
                            {"kind": "sync", "target": ".hek/VERSION"},
                            {"kind": "create", "target": ".hek/state/migrations/2.0.45.json"},
                        ]
                    },
                }

            def apply(self, project_root, plan_id):
                self.apply_calls.append((str(project_root), plan_id))
                self.legacy = False
                return {
                    "status": "ok",
                    "backup_id": "bk-mig",
                    "post_check": {
                        "ok": True,
                        "checks": [
                            {"name": "version", "ok": True, "message": "installed version 2.0.45 target 2.0.45"},
                            {"name": "no-active-legacy", "ok": True, "message": "no active legacy files"},
                        ],
                    },
                }

            def rollback(self, project_root, backup_id):
                self.rollback_calls.append((str(project_root), backup_id))
                self.legacy = True
                return {"status": "ok", "exit_code": 0, "errors": []}

        fake = FakeMigrationService()
        window = self._make_window(migration_service=fake)
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        self.assertTrue(detail.migrate_button.isVisible())
        self.assertEqual(detail.migrate_button.text(), "upgrade")
        self.assertEqual(detail.migrate_button.toolTip(), "Migrate HEK")
        detail.migrate_button.click()
        dialog = detail._migration_controller.dialog
        self.assertIsNotNone(dialog)
        self.assertTrue(
            _wait(
                lambda: not dialog.busy
                and dialog.preflight_label.text() == "Preflight passed"
            )
        )
        self.assertEqual(fake.preflight_calls, [str(root.resolve())])
        self.assertIn("pre-0.6 layout detected", dialog.diagnostics_label.text())
        self.assertEqual(dialog.plan_button.text(), "Plan migration")
        self.assertTrue(dialog.plan_button.isEnabled())
        # Planning without confirmations returns the required manual items.
        dialog.plan_button.click()
        self.assertTrue(
            _wait(lambda: not dialog.busy and len(dialog.manual_checks) == 2)
        )
        self.assertEqual(fake.plan_calls[0], (str(root.resolve()), []))
        check_texts = [check.text() for check in dialog.manual_checks]
        self.assertTrue(check_texts[0].startswith("approval:legacy-change:"))
        self.assertTrue(check_texts[1].startswith("relayout:"))
        self.assertEqual(dialog.plan_button.text(), "Confirm & Plan")
        self.assertFalse(dialog.plan_button.isEnabled())
        dialog.manual_checks[0].setChecked(True)
        self.assertFalse(dialog.plan_button.isEnabled())
        dialog.manual_checks[1].setChecked(True)
        self.assertTrue(dialog.plan_button.isEnabled())
        dialog.plan_button.click()
        self.assertTrue(
            _wait(
                lambda: fake.plan_calls[-1]
                == (str(root.resolve()), ["approval:legacy-change", "relayout"])
            )
        )
        self.assertTrue(_wait(lambda: dialog.preview_ready))
        self.assertIn("Migration plan plan-mig-1", dialog.preview_label.text())
        self.assertIn("1.0.0 → 2.0.45", dialog.preview_label.text())
        self.assertIn("2 action(s)", dialog.preview_label.text())
        self.assertIn("sync .hek/VERSION", dialog.preview_label.text())
        self.assertTrue(dialog.apply_button.isVisible())
        self.assertTrue(dialog.apply_button.isEnabled())
        dialog.apply_button.click()
        self.assertTrue(
            _wait(lambda: fake.apply_calls == [(str(root.resolve()), "plan-mig-1")])
        )
        self.assertTrue(_wait(lambda: dialog.applied))
        self.assertEqual(dialog.status_label.text(), "Migration applied · backup bk-mig")
        self.assertIn("Migration completed · backup bk-mig", dialog.preview_label.text())
        self.assertIn("✓ version", dialog.preview_label.text())
        self.assertTrue(dialog.rollback_button.isVisible())
        self.assertTrue(dialog.rollback_button.isEnabled())
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        self.assertFalse(detail.migrate_button.isVisible())

        set_language("zh-CN")
        self.assertEqual(dialog.windowTitle(), "迁移 HEK")
        self.assertEqual(detail.migrate_button.toolTip(), "迁移 HEK")
        self.assertEqual(dialog.rollback_button.text(), "回滚")
        set_language("en")

        dialog.rollback_button.click()
        self.assertTrue(
            _wait(lambda: fake.rollback_calls == [(str(root.resolve()), "bk-mig")])
        )
        self.assertTrue(
            _wait(lambda: dialog.status_label.text() == "Migration rolled back from backup.")
        )
        self.assertTrue(_wait(lambda: detail.state == "ready" and detail.migrate_button.isVisible()))
        dialog.close_button.click()
        self.assertTrue(
            _wait(lambda: detail._migration_controller.dialog is None)
        )

    def test_project_migration_preflight_blocked_cancel_and_postcheck_failure(self) -> None:
        import threading

        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "legacy-ui-fail"
        (root / ".git").mkdir(parents=True)
        (root / ".hek").mkdir()
        (root / ".hek" / "VERSION").write_text("1.0.0\n", encoding="utf-8")
        workspace = self.service.create_workspace("LegacyFail", str(root))

        class FailingMigrationService:
            def __init__(self) -> None:
                self.gate: threading.Event | None = None
                self.preflight_result: dict = {
                    "ok": False,
                    "diagnostics": [
                        {
                            "code": "migration.preflight-failed",
                            "level": "blocked",
                            "area": "migration",
                            "message": "backup directory not writable",
                        }
                    ],
                }
                self.apply_calls: list[tuple] = []

            def needs_migration(self, project_root):
                return True

            def preflight(self, project_root):
                gate = self.gate
                if gate is not None:
                    self.gate = None
                    gate.wait(3.0)
                return dict(self.preflight_result)

            def plan(self, project_root, *, confirmations=None, primary=True, agent=None):
                return {
                    "status": "preview",
                    "plan_id": "plan-fail-1",
                    "from_version": "1.0.0",
                    "to_version": "2.0.45",
                    "plan": {"actions": [{"kind": "sync", "target": ".hek/VERSION"}]},
                }

            def apply(self, project_root, plan_id):
                self.apply_calls.append((str(project_root), plan_id))
                return {
                    "status": "error",
                    "exit_code": 2,
                    "error_code": "migration.postcheck-failed",
                    "rolled_back": True,
                    "errors": ["forced post-check failure"],
                }

            def rollback(self, project_root, backup_id):
                return {"status": "ok"}

        fake = FailingMigrationService()
        gate = threading.Event()
        fake.gate = gate
        window = self._make_window(migration_service=fake)
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        detail.migrate_button.click()
        dialog = detail._migration_controller.dialog
        self.assertIsNotNone(dialog)
        self.assertTrue(dialog.busy)
        self.assertTrue(dialog.progress_bar.isVisible())
        self.assertEqual(dialog.progress_label.text(), "Running preflight…")
        self.assertTrue(dialog.cancel_button.isVisible())
        dialog.cancel_button.click()
        self.assertFalse(dialog.busy)
        self.assertFalse(dialog.progress_bar.isVisible())
        self.assertEqual(dialog.status_label.text(), "Cancelled")
        gate.set()
        _wait(lambda: False, timeout=0.15)
        self.assertEqual(dialog.preflight_label.text(), "")
        self.assertEqual(dialog.status_label.text(), "Cancelled")

        # Refresh loads the blocked preflight.
        dialog.refresh_button.click()
        self.assertTrue(
            _wait(
                lambda: not dialog.busy
                and dialog.preflight_label.text() == "Preflight blocked"
            )
        )
        self.assertIn("backup directory not writable", dialog.diagnostics_label.text())
        self.assertFalse(dialog.plan_button.isEnabled())

        # Post-check failure rolls back and is reported without marking applied.
        fake.preflight_result = {"ok": True, "diagnostics": []}
        dialog.refresh_button.click()
        self.assertTrue(
            _wait(lambda: not dialog.busy and dialog.preflight_label.text() == "Preflight passed")
        )
        dialog.plan_button.click()
        self.assertTrue(_wait(lambda: dialog.preview_ready))
        dialog.apply_button.click()
        self.assertTrue(
            _wait(
                lambda: "Post-check failed; changes were rolled back: forced post-check failure"
                in dialog.status_label.text()
            )
        )
        self.assertFalse(dialog.applied)
        self.assertEqual(fake.apply_calls[-1], (str(root.resolve()), "plan-fail-1"))
        self.assertFalse(dialog.rollback_button.isVisible())
        dialog.close_button.click()
        self.assertTrue(
            _wait(lambda: detail._migration_controller.dialog is None)
        )


    def test_gates_management_settings_and_project_dialog(self) -> None:
        from hek_desktop.components.gates.custom_gate_dialog import CustomGateDialog
        from hek_desktop.navigation import PageKey

        gate_def = {
            "id": "common.sdd-quality",
            "title": "SDD quality",
            "group": "common",
            "domain": "common",
            "stacks": [],
            "category": "requirement",
            "presets": ["standard"],
            "tier_default": "normal",
            "hard_gate_default": True,
            "configurable": True,
            "parameters": [{"name": "strict", "type": "boolean", "default": True}],
            "stages": ["review", "sync"],
        }

        class FakeGatesService:
            def __init__(self):
                self.calls = []
                self.plan_status = "preview"
                self.run_status = "passed"

            def overview(self, root):
                self.calls.append(("overview", str(root)))
                return {
                    "status": "ok",
                    "blocked": False,
                    "project_config": {"schema_version": 1, "preset": "standard", "auto_detect": True, "gates": {}},
                    "global_config": None,
                    "effective": {
                        "preset": "standard",
                        "gates": [
                            {
                                "id": gate_def["id"],
                                "enabled": True,
                                "tier": "normal",
                                "hard_gate": True,
                                "params": {"strict": True},
                                "source": "default",
                            }
                        ],
                    },
                    "high_risk": [],
                    "diagnostics": [],
                    "latest_reports": [],
                }

            def catalog(self, **kwargs):
                return {"groups": [{"id": "common", "gates": [dict(gate_def)]}]}

            def reports(self, root):
                return []

            def read_report(self, root, path):
                return {"status": "ok", "path": path, "report": {"kind": "gate-report", "summary": {"status": "passed"}, "gates": []}}

            def explain(self, gate_id):
                return {"title": "SDD quality", "description": "desc"}

            def plan(self, root, config, **kwargs):
                self.calls.append(("plan", str(root), config.get("gates")))
                if self.plan_status == "approval":
                    return {
                        "status": "blocked",
                        "errors": ["gates.approval-required: high-risk gate configuration requires Desktop GUI approval"],
                        "diagnostics": [{"code": "gates.approval-required", "message": "requires approval"}],
                        "high_risk": [{"gate_id": gate_def["id"], "reasons": ["disables default hard gate"], "layer": "project"}],
                        "config_digest": "sha256:abc",
                    }
                return {
                    "status": "preview",
                    "plan_id": "plan-1",
                    "plan": {"actions": [{"kind": "sync", "target": ".hek/project/gates.yaml", "reason": "update"}]},
                    "high_risk": [],
                    "config_digest": "sha256:abc",
                }

            def apply(self, root, plan_id):
                self.calls.append(("apply", str(root), plan_id))
                return {"status": "ok", "errors": []}

            def global_get(self):
                return {"status": "ok", "config": {"schema_version": 1, "preset": "standard", "auto_detect": True, "gates": {}}, "digest": "sha256:g"}

            def global_plan(self, config, **kwargs):
                self.calls.append(("global_plan", config))
                return {"status": "preview", "plan_id": "gplan-1", "plan": {"actions": [{"kind": "create", "target": "gates.yaml", "reason": "update"}]}, "high_risk": [], "config_digest": "sha256:g"}

            def global_apply(self, plan_id):
                self.calls.append(("global_apply", plan_id))
                return {"status": "ok", "errors": []}

            def approve_global_gate_config(self, **kwargs):
                self.calls.append(("approve_global", kwargs))
                return {"status": "ok"}

            def approve_project_gate_config(self, root, **kwargs):
                self.calls.append(("approve_project", str(root), kwargs))
                return {"status": "ok"}

            def run(self, root, *, stage="review", tier="normal", change_id=None, on_progress=None, cancel_check=None):
                self.calls.append(("run", str(root), stage, tier, change_id))
                if on_progress is not None:
                    on_progress({"step": 1, "total": 1, "gate": gate_def["id"], "status": "running"})
                if cancel_check is not None and cancel_check():
                    return {"status": "cancelled", "exit_code": 130, "errors": ["gate run cancelled"]}
                return {
                    "status": self.run_status,
                    "exit_code": 0 if self.run_status != "blocked" else 2,
                    "summary": {"status": self.run_status, "passed": 1, "failed": 0, "skipped": 0},
                    "report_path": ".hek/state/gates/reports/review-1.json",
                    "report": {"kind": "gate-report", "gates": [{"id": gate_def["id"], "status": "passed", "exit_code": 0, "message": "ok", "diagnostics": []}]},
                }

        fake = FakeGatesService()
        root = self.tmp_path / "gates-ui-repo"
        (root / ".git").mkdir(parents=True)
        (root / ".hek").mkdir()
        (root / ".hek" / "VERSION").write_text("2.0.0", encoding="utf-8")
        workspace = self.service.create_workspace("GatesUI", str(root))
        window = self._make_window(gates_service=fake)
        window.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=workspace.workspace_id,
            project_path=str(root),
        )
        detail = window.project_detail_page
        self.assertTrue(_wait(lambda: detail.state == "ready"))
        self.assertTrue(detail.gates_button.isVisible())
        detail.gates_button.click()
        dialog = detail._gates_controller.dialog
        self.assertIsNotNone(dialog)
        panel = dialog.config_panel
        self.assertTrue(_wait(lambda: len(panel._rows) == 1))
        self.assertEqual(panel.summary_label.text(), "Preset: standard · 1 effective gates")
        # Grouped list headers with dividers; filtering hides empty sections.
        self.assertEqual([label.text() for label, _ in panel._header_labels], ["General"])
        self.assertEqual(len(panel._group_widgets.get("common", [])), 2)
        self.assertIn("gatesDivider", QApplication.instance().styleSheet())
        row = panel._rows[gate_def["id"]]
        row.enabled_check.setChecked(False)
        panel._emit_preview()
        self.assertTrue(_wait(lambda: panel.plan_id() == "plan-1" and panel.apply_button.isEnabled()))
        plan_call = next(c for c in fake.calls if c[0] == "plan")
        self.assertEqual(plan_call[2][gate_def["id"]]["enabled"], False)
        panel.apply_button.click()
        self.assertTrue(_wait(lambda: any(c[0] == "apply" and c[2] == "plan-1" for c in fake.calls)))
        self.assertTrue(_wait(lambda: panel.status_label.text() == "Gate configuration applied."))
        # Quiet overview reload rebuilds rows; refresh the test handle.
        self.assertTrue(_wait(lambda: panel._rows.get(gate_def["id"]) is not row))
        row = panel._rows[gate_def["id"]]

        dialog2 = CustomGateDialog(dialog, existing_ids=["custom.existing"])
        dialog2.id_edit.setText("bad id")
        dialog2.command_edit.setText("echo hi")
        dialog2._accept()
        self.assertIn("custom.", dialog2.error_label.text())
        dialog2.id_edit.setText("custom.new-check")
        dialog2.title_edit.setText("New check")
        dialog2.pattern_edit.setText("[")
        dialog2._accept()
        self.assertIn("Invalid regular expression", dialog2.error_label.text())
        dialog2.pattern_edit.setText("")
        dialog2._accept()
        self.assertEqual(dialog2.value()["id"], "custom.new-check")
        self.assertTrue(dialog2.value()["enabled"])
        panel.set_custom_gates([dialog2.value()])
        self.assertEqual(panel.to_config()["custom_gates"][0]["id"], "custom.new-check")

        # Gate rows render on one line; overflowing text elides and the hover
        # tooltip shows the full text plus localized description/purpose. A
        # circular "?" button opens the detailed popup.
        from hek_desktop.components.gates.catalog_text import gate_text
        from hek_desktop.components.gates.info_dialog import GateInfoDialog
        from hek_desktop.i18n import set_language
        from hek_desktop.ui.widgets import ElidedLabel

        from PySide6.QtWidgets import QHBoxLayout

        self.assertIsInstance(row.layout(), QHBoxLayout)
        self.assertIsInstance(row.title_label, ElidedLabel)
        self.assertIsInstance(row.id_label, ElidedLabel)
        self.assertEqual(row.title_label.text(), "SDD quality")
        self.assertIn("SDD quality", row.title_label.toolTip())
        self.assertIn("OpenSpec", row.title_label.toolTip())
        self.assertIn("Purpose:", row.title_label.toolTip())
        self.assertEqual(row.id_label.text(), "common.sdd-quality")
        self.assertEqual(row.id_label.toolTip(), "common.sdd-quality")
        self.assertEqual(panel.scroll.horizontalScrollBarPolicy(), Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.assertEqual(row.explain_button.objectName(), "gateHelpButton")
        self.assertEqual(row.explain_button.text(), "?")
        self.assertEqual(row.explain_button.minimumWidth(), 22)
        self.assertEqual(row.explain_button.maximumWidth(), 22)
        self.assertEqual(row.explain_button.maximumHeight(), 22)
        self.assertIn("border-radius: 11px", QApplication.instance().styleSheet())
        self.assertIn("border: 1px solid", QApplication.instance().styleSheet())
        row.explain_button.click()
        info_dialogs = dialog.findChildren(GateInfoDialog)
        self.assertTrue(info_dialogs)
        info = info_dialogs[-1]
        self.assertEqual(info.title_label.text(), "SDD quality")
        self.assertIn("OpenSpec", info.description_label.text())
        self.assertTrue(info.purpose_label.text())
        info.close()
        set_language("zh-CN")
        zh_text = gate_text(gate_def, "zh-CN")
        self.assertEqual(zh_text["title"], "OpenSpec 工作区/变更结构质量")
        self.assertIn("OpenSpec", zh_text["description"])
        self.assertIn("SDD", zh_text["purpose"])
        self.assertEqual(row.title_label.text(), zh_text["title"])
        self.assertIn(zh_text["title"], row.title_label.toolTip())
        self.assertIn("作用:", row.title_label.toolTip())
        self.assertEqual(row.explain_button.toolTip(), "查看门禁描述")
        zh_info = GateInfoDialog(dialog, gate_def)
        self.assertEqual(zh_info.title_label.text(), zh_text["title"])
        self.assertIn("OpenSpec", zh_info.description_label.text())
        self.assertEqual(zh_info.close_button.text(), "关闭")
        zh_info.close()
        set_language("en")
        self.assertEqual(row.title_label.text(), "SDD quality")
        self.assertEqual(row.explain_button.toolTip(), "View gate description")

        fake.plan_status = "approval"
        panel._emit_preview()
        self.assertTrue(_wait(lambda: panel.approve_button.isVisible()))

        run_panel = dialog.run_panel
        run_panel.run_button.click()
        self.assertTrue(_wait(lambda: any(c[0] == "run" for c in fake.calls)))
        self.assertTrue(_wait(lambda: run_panel.results_table.rowCount() == 1))
        self.assertIn("passed", run_panel.status_label.text())
        dialog.close()

        page = window.workspace_list_page
        page.settings_button.click()
        self.assertTrue(_wait(lambda: window.navigator.current == PageKey.SETTINGS))
        settings_win = window.settings_page
        settings_win.gates_controller._service = fake
        settings_win.nav.section_list.setCurrentRow(2)
        settings_panel = settings_win.gates_panel
        self.assertTrue(_wait(lambda: len(settings_panel._rows) == 1))
        settings_row = settings_panel._rows[gate_def["id"]]
        settings_row.tier_combo.setCurrentIndex(settings_row.tier_combo.findData("fast"))
        settings_panel._emit_preview()
        self.assertTrue(_wait(lambda: any(c[0] == "global_plan" for c in fake.calls)))
        self.assertTrue(_wait(lambda: settings_panel.apply_button.isEnabled()))
        settings_panel.apply_button.click()
        self.assertTrue(_wait(lambda: any(c[0] == "global_apply" for c in fake.calls)))

    # ── workspace settings (add-workspace-settings) ───────────────────────
    def test_workspace_service_update_schema_v3_and_v2_compatibility(self) -> None:
        import json

        from hek_desktop.services.workspace_service import (
            WorkspaceExistsError,
            WorkspaceNotFound,
            WorkspaceService,
            WorkspaceValidationError,
            default_owner,
        )

        store = self.tmp_path / "svc-store" / "workspaces.json"
        root_a = self.tmp_path / "svc-a"
        root_b = self.tmp_path / "svc-b"
        root_a.mkdir()
        root_b.mkdir()
        svc = WorkspaceService(store)
        ws = svc.create_workspace("Alpha", str(root_a), owner="alice")
        svc.create_workspace("Beta", str(root_b))
        payload = json.loads(store.read_text(encoding="utf-8"))
        self.assertEqual(payload["schema_version"], 3)
        self.assertEqual(payload["workspaces"][0]["agent_language"], "")

        updated = svc.update_workspace(
            ws.workspace_id,
            name="Alpha 2",
            owner="  bob  ",
            path=str(root_b),
            agent_language="zh-CN",
        )
        self.assertEqual(updated.workspace_id, ws.workspace_id)
        self.assertEqual(updated.created_at, ws.created_at)
        self.assertEqual(updated.name, "Alpha 2")
        self.assertEqual(updated.owner, "bob")
        self.assertEqual(updated.path, str(root_b.resolve()))
        self.assertEqual(updated.agent_language, "zh-CN")
        cleared = svc.update_workspace(ws.workspace_id, owner="   ")
        self.assertEqual(cleared.owner, default_owner())

        with self.assertRaises(WorkspaceExistsError):
            svc.update_workspace(ws.workspace_id, name="beta")
        self.assertEqual(svc.update_workspace(ws.workspace_id, name="Alpha 2").name, "Alpha 2")
        with self.assertRaises(WorkspaceValidationError):
            svc.update_workspace(ws.workspace_id, name="  ")
        with self.assertRaises(WorkspaceValidationError):
            svc.update_workspace(ws.workspace_id, agent_language="fr")
        with self.assertRaises(WorkspaceValidationError):
            svc.update_workspace(ws.workspace_id, path=str(self.tmp_path / "missing-dir"))
        with self.assertRaises(WorkspaceNotFound):
            svc.update_workspace("ws-nope", name="X")

        v2_store = self.tmp_path / "v2-workspaces.json"
        v2_store.write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "workspaces": [
                        {
                            "workspace_id": "ws-old",
                            "name": "Old",
                            "path": str(root_a),
                            "owner": "o",
                            "created_at": "t",
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        svc2 = WorkspaceService(v2_store)
        loaded = svc2.get_workspace("ws-old")
        self.assertEqual(loaded.agent_language, "")
        svc2.update_workspace("ws-old", owner="new")
        payload2 = json.loads(v2_store.read_text(encoding="utf-8"))
        self.assertEqual(payload2["schema_version"], 3)
        self.assertEqual(payload2["workspaces"][0]["agent_language"], "")
        self.assertEqual(payload2["workspaces"][0]["name"], "Old")

    def test_membership_service_set_primary_and_remove_member_wrappers(self) -> None:
        from hek_desktop.services.membership_service import MembershipService

        class FakeCore:
            def __init__(self) -> None:
                self.calls: list[tuple] = []

            def set_primary_plan(self, workspace_id, new_primary_unit_id):
                self.calls.append(("set_primary_plan", workspace_id, new_primary_unit_id))
                return {"status": "preview", "plan_id": "p-set-1"}

            def set_primary_apply(self, workspace_id, plan_id):
                self.calls.append(("set_primary_apply", workspace_id, plan_id))
                return {"status": "ok"}

            def remove_member_plan(self, workspace_id, unit_id, *, new_primary_unit_id=None):
                self.calls.append(
                    ("remove_member_plan", workspace_id, unit_id, new_primary_unit_id)
                )
                return {"status": "preview", "plan_id": "p-remove-1"}

            def apply_remove_member(self, workspace_id, plan_id):
                self.calls.append(("apply_remove_member", workspace_id, plan_id))
                return {"status": "ok"}

        fake = FakeCore()
        svc = MembershipService(core=fake)
        self.assertEqual(svc.plan_set_primary("ws-1", "web"), {"status": "preview", "plan_id": "p-set-1"})
        self.assertEqual(svc.apply_set_primary("ws-1", "p-set-1"), {"status": "ok"})
        self.assertEqual(
            svc.plan_remove_member("ws-1", "api", new_primary_unit_id="web"),
            {"status": "preview", "plan_id": "p-remove-1"},
        )
        self.assertEqual(svc.apply_remove_member("ws-1", "p-remove-1"), {"status": "ok"})
        self.assertEqual(
            fake.calls,
            [
                ("set_primary_plan", "ws-1", "web"),
                ("set_primary_apply", "ws-1", "p-set-1"),
                ("remove_member_plan", "ws-1", "api", "web"),
                ("apply_remove_member", "ws-1", "p-remove-1"),
            ],
        )

    def test_workspace_settings_service_snapshot_binding_and_relocation(self) -> None:
        from hek_desktop.services.workspace_binding_service import WorkspaceBindingService
        from hek_desktop.services.workspace_settings_service import WorkspaceSettingsService
        from hek_desktop.services.workspace_service import (
            WorkspaceService,
            WorkspaceValidationError,
        )

        root = self.tmp_path / "wss-a"
        root2 = self.tmp_path / "wss-b"
        for base in (root, root2):
            (base / "api" / ".git").mkdir(parents=True)
            (base / "web" / ".git").mkdir(parents=True)
        empty = self.tmp_path / "wss-empty"
        empty.mkdir()
        ws_service = WorkspaceService(self.tmp_path / "wss.json")
        workspace = ws_service.create_workspace("WSS", str(root))

        class FakeBinding(WorkspaceBindingService):
            def __init__(self) -> None:
                super().__init__(core={})
                self.sync_calls: list[tuple] = []
                self.name_calls: list[tuple] = []
                self.sync_result: dict = {
                    "status": "ok",
                    "primary_path": str(root / "api"),
                    "unit_ids": ["api", "web"],
                    "unit_paths": {},
                }

            def sync_workspace(self, workspace_id, workspace_path, *, name=None):
                self.sync_calls.append((workspace_id, str(workspace_path), name))
                return dict(self.sync_result)

            def update_binding_name(self, workspace_id, name):
                self.name_calls.append((workspace_id, name))
                return {"ok": True, "updated": True, "path": "binding.json", "error": None}

        binding = FakeBinding()

        def identity_reader(workspace_id):
            def read(project):
                return project.name, project.relative_path == "api"

            return read

        service = WorkspaceSettingsService(ws_service, binding, identity_reader=identity_reader)
        snap = service.load(workspace.workspace_id)
        self.assertEqual(
            [(m.name, m.unit_id, m.is_primary, m.is_initialized) for m in snap.members],
            [("api", "api", True, False), ("web", "web", False, False)],
        )
        self.assertEqual(snap.binding["status"], "ok")
        self.assertEqual(snap.effective_agent_language, "en")

        with self.assertRaises(WorkspaceValidationError):
            service.preview_path(str(self.tmp_path / "missing-dir"))
        with self.assertRaises(WorkspaceValidationError):
            service.preview_path(str(empty))
        self.assertEqual(len(service.preview_path(str(root2))), 2)

        binding.sync_result = {"status": "skipped", "reason": "no-members"}
        renamed, status = service.update_basic(
            workspace.workspace_id, name="WSS Renamed", owner="carol"
        )
        self.assertEqual(renamed.name, "WSS Renamed")
        self.assertEqual(renamed.owner, "carol")
        self.assertEqual(binding.name_calls[-1], (workspace.workspace_id, "WSS Renamed"))
        self.assertEqual(status["status"], "skipped")
        self.assertTrue(status["name_update"]["ok"])

        binding.sync_result = {"status": "error", "error": "boom"}
        relocated, status2 = service.relocate_path(workspace.workspace_id, str(root2))
        self.assertEqual(relocated.path, str(root2.resolve()))
        self.assertEqual(status2["status"], "error")
        self.assertEqual(
            ws_service.get_workspace(workspace.workspace_id).path, str(root2.resolve())
        )

        class BoomBinding(FakeBinding):
            def sync_workspace(self, *args, **kwargs):
                raise RuntimeError("network down")

        service2 = WorkspaceSettingsService(ws_service, BoomBinding(), identity_reader=identity_reader)
        boom = service2.sync_binding(workspace.workspace_id)
        self.assertEqual(boom["status"], "error")
        self.assertIn("network down", boom["error"])

        saved = service.save_agent_language(workspace.workspace_id, "zh-CN")
        self.assertEqual(saved.agent_language, "zh-CN")
        self.assertEqual(service.load(workspace.workspace_id).effective_agent_language, "zh-CN")

    def test_workspace_settings_dialog_components_emit_signals_and_retranslate(self) -> None:
        from hek_desktop.components.workspace_settings import (
            WorkspaceSettingsDialog,
            binding_status_text,
        )
        from hek_desktop.i18n import set_language
        from hek_desktop.services.project_service import Project
        from hek_desktop.services.workspace_service import Workspace
        from hek_desktop.services.workspace_settings_service import MemberInfo

        dialog = WorkspaceSettingsDialog()
        self.addCleanup(dialog.deleteLater)
        basic = dialog.basic_section
        members = dialog.members_section
        prefs = dialog.preferences_section
        ws = Workspace(
            "ws-1",
            "Demo",
            str(self.tmp_path),
            "alice",
            "2026-01-01T00:00:00+00:00",
            "",
        )
        basic.set_snapshot(ws, {"status": "skipped", "reason": "primary-missing"})
        self.assertEqual(basic.name_field.text(), "Demo")
        self.assertEqual(basic.owner_field.text(), "alice")
        self.assertEqual(basic.id_value.text(), "ws-1")
        self.assertEqual(basic.path_value.text(), str(self.tmp_path))
        self.assertIn("No primary repository found", basic.binding_label.text())

        saved: list[tuple] = []
        basic.save_requested.connect(lambda name, owner: saved.append((name, owner)))
        basic.name_field.setText("Demo 2")
        basic.owner_field.setText("bob")
        basic.save_button.click()
        self.assertEqual(saved, [("Demo 2", "bob")])

        previews: list[str] = []
        basic.path_relocate_requested.connect(previews.append)
        basic.path_field.setText(str(self.tmp_path))
        basic.relocate_button.click()
        self.assertEqual(previews, [str(self.tmp_path)])
        basic.set_error("bad path")
        self.assertIn("bad path", basic.message_label.text())
        basic.set_message("ok")
        self.assertEqual(basic.message_label.text(), "ok")

        basic._copy_id()
        self.assertEqual(QApplication.clipboard().text(), "ws-1")
        ok_text, problem = binding_status_text(
            {"status": "ok", "primary_path": "C:/ws/api", "unit_ids": ["api"]}
        )
        self.assertFalse(problem)
        self.assertIn("C:/ws/api", ok_text)
        err_text, problem2 = binding_status_text({"status": "skipped", "reason": "primary-duplicate"})
        self.assertTrue(problem2)
        self.assertIn("Multiple primary repositories", err_text)

        api = MemberInfo(
            project=Project("api", str(self.tmp_path / "api"), "api", "2.0.0"),
            unit_id="api",
            is_primary=True,
        )
        web = MemberInfo(
            project=Project("web", str(self.tmp_path / "web"), "web", None),
            unit_id="web",
            is_primary=False,
        )
        members.set_members([api, web])
        self.assertEqual(members.member_list.count(), 2)
        self.assertIn("api", members.member_list.item(0).text())
        self.assertIn("primary", members.member_list.item(0).text())
        self.assertIn("HEK 2.0.0", members.member_list.item(0).text())
        self.assertIn("Not initialized", members.member_list.item(1).text())
        members.member_list.setCurrentRow(0)
        self.assertFalse(members.replacement_combo.isHidden())
        self.assertEqual(members.replacement_combo.currentData(), "web")
        removed: list[tuple] = []
        members.remove_requested.connect(lambda unit, new_primary: removed.append((unit, new_primary)))
        members.remove_button.click()
        self.assertEqual(removed, [("api", "web")])
        members.member_list.setCurrentRow(1)
        self.assertTrue(members.replacement_combo.isHidden())
        removed.clear()
        members.remove_button.click()
        self.assertEqual(removed, [("web", "")])
        primaries: list[str] = []
        members.set_primary_requested.connect(primaries.append)
        self.assertTrue(members.primary_button.isEnabled())
        members.primary_button.click()
        self.assertEqual(primaries, ["web"])
        members.member_list.setCurrentRow(0)
        self.assertFalse(members.primary_button.isEnabled())

        prefs.set_agent_language("", "en")
        combo = prefs.agent_language_combo
        self.assertEqual(combo.count(), 4)
        self.assertEqual(combo.currentData(), "")
        self.assertIn("Follow global", combo.itemText(0))
        self.assertIn("English", combo.itemText(0))
        selected: list[str] = []
        prefs.agent_language_selected.connect(selected.append)
        combo.setCurrentIndex(combo.findData("zh-CN"))
        self.assertEqual(selected, ["zh-CN"])
        self.assertEqual(prefs.gates_panel.scope, "workspace")
        self.assertTrue(prefs.gates_panel.custom_section.isHidden())

        set_language("zh-CN")
        self.assertEqual(dialog.windowTitle(), "工作区设置")
        self.assertEqual(dialog.nav_list.item(0).text(), "基本信息")
        self.assertEqual(basic.save_button.text(), "保存")
        self.assertIn("跟随全局", combo.itemText(0))

    def test_workspace_settings_controller_basic_save_resync_path_and_language(self) -> None:
        from dataclasses import replace
        from pathlib import Path as _Path

        from hek_desktop.pages.workspace_settings_controller import (
            WorkspaceSettingsController,
        )
        from hek_desktop.services.project_service import Project
        from hek_desktop.services.workspace_service import (
            Workspace,
            WorkspaceValidationError,
        )
        from hek_desktop.services.workspace_settings_service import (
            MemberInfo,
            WorkspaceSettingsSnapshot,
        )

        class FakeGates:
            def workspace_get(self, workspace_id):
                return {
                    "status": "ok",
                    "config": {"schema_version": 1, "preset": "standard", "auto_detect": True, "gates": {}},
                    "present": False,
                    "digest": "sha256:w",
                }

            def catalog(self, **kwargs):
                return {"groups": []}

            def explain(self, gate_id):
                return {"title": gate_id, "description": ""}

        root = self.tmp_path / "ctl-basic"
        root.mkdir()
        new_root = self.tmp_path / "ctl-basic-moved"
        (new_root / "api" / ".git").mkdir(parents=True)

        class FakeSettings:
            def __init__(self) -> None:
                ws = Workspace("ws-ctl", "Demo", str(root), "alice", "t0", "en")
                project = Project("api", str(root / "api"), "api", "2.0.0")
                self.snapshot = WorkspaceSettingsSnapshot(
                    workspace=ws,
                    members=(MemberInfo(project=project, unit_id="api", is_primary=True),),
                    binding={"status": "ok", "primary_path": str(root), "unit_ids": ["api"]},
                    effective_agent_language="en",
                )
                self.calls: list[tuple] = []
                self.fail_update: Exception | None = None

            def load(self, workspace_id):
                self.calls.append(("load", workspace_id))
                return self.snapshot

            def update_basic(self, workspace_id, *, name=None, owner=None):
                self.calls.append(("update_basic", workspace_id, name, owner))
                if self.fail_update is not None:
                    raise self.fail_update
                ws = self.snapshot.workspace
                updated = Workspace(
                    ws.workspace_id,
                    name if name is not None else ws.name,
                    ws.path,
                    owner if owner is not None else ws.owner,
                    ws.created_at,
                    ws.agent_language,
                )
                self.snapshot = replace(self.snapshot, workspace=updated)
                return updated, {"status": "ok"}

            def preview_path(self, path):
                self.calls.append(("preview_path", path))
                return [Project("api", str(new_root / "api"), "api", None)]

            def relocate_path(self, workspace_id, path):
                self.calls.append(("relocate_path", workspace_id, path))
                ws = self.snapshot.workspace
                updated = replace(ws, path=str(_Path(path).resolve()))
                self.snapshot = replace(self.snapshot, workspace=updated)
                return updated, {"status": "error", "error": "sync boom"}

            def save_agent_language(self, workspace_id, code):
                self.calls.append(("save_agent_language", workspace_id, code))
                ws = self.snapshot.workspace
                updated = replace(ws, agent_language=code)
                self.snapshot = replace(self.snapshot, workspace=updated)
                return updated

        window = self._make_window()
        fake = FakeSettings()
        controller = WorkspaceSettingsController(
            window, settings_service=fake, membership_service=object(), gates_service=FakeGates()
        )
        emitted: list[int] = []
        controller.workspace_changed.connect(lambda: emitted.append(1))
        controller.open("ws-ctl")
        dialog = controller.dialog
        self.assertIsNotNone(dialog)
        self.assertTrue(_wait(lambda: dialog.basic_section.name_field.text() == "Demo"))
        self.assertEqual(dialog.basic_section.id_value.text(), "ws-ctl")
        self.assertEqual(dialog.members_section.member_list.count(), 1)
        self.assertEqual(dialog.preferences_section.agent_language_combo.currentData(), "en")

        basic = dialog.basic_section
        basic.name_field.setText("Demo 2")
        basic.owner_field.setText("bob")
        basic.save_button.click()
        self.assertTrue(_wait(lambda: any(c[0] == "update_basic" for c in fake.calls)))
        self.assertTrue(_wait(lambda: "Workspace settings saved." in basic.message_label.text()))
        self.assertEqual(basic.name_field.text(), "Demo 2")
        self.assertEqual(basic.owner_field.text(), "bob")
        self.assertTrue(emitted)

        fake.fail_update = WorkspaceValidationError("Workspace name cannot be empty")
        basic.name_field.setText("   ")
        basic.save_button.click()
        self.assertTrue(_wait(lambda: "Workspace name cannot be empty" in basic.message_label.text()))
        fake.fail_update = None

        if basic.name_field.text() != "Demo 2":
            basic.name_field.setText("Demo 2")
        basic.resync_requested.emit()
        self.assertTrue(_wait(lambda: basic.message_label.text() == "Core binding resynchronized."))

        basic.path_field.setText(str(new_root))
        basic.relocate_button.click()
        self.assertTrue(_wait(lambda: controller._confirm is not None))
        confirm = controller._confirm
        confirm.confirm_button.click()
        self.assertTrue(_wait(lambda: any(c[0] == "relocate_path" for c in fake.calls)))
        self.assertTrue(_wait(lambda: "Path saved" in basic.message_label.text()))
        self.assertEqual(basic.current_path, str(new_root.resolve()))

        prefs = dialog.preferences_section
        combo = prefs.agent_language_combo
        combo.setCurrentIndex(combo.findData("zh-CN"))
        self.assertTrue(_wait(lambda: ("save_agent_language", "ws-ctl", "zh-CN") in fake.calls))
        self.assertTrue(_wait(lambda: dialog.status_label.text() == "Agent working language saved."))
        controller.close()
        self.assertTrue(_wait(lambda: controller.dialog is None))

    def test_workspace_settings_controller_members_add_remove_and_primary(self) -> None:
        from hek_desktop.components.add_member_dialog import AddMemberDialog
        from hek_desktop.pages.workspace_settings_controller import (
            WorkspaceSettingsController,
        )
        from hek_desktop.services.project_service import Project
        from hek_desktop.services.workspace_service import Workspace
        from hek_desktop.services.workspace_settings_service import (
            MemberInfo,
            WorkspaceSettingsSnapshot,
        )

        class FakeGates:
            def workspace_get(self, workspace_id):
                return {
                    "status": "ok",
                    "config": {"schema_version": 1, "preset": "standard", "auto_detect": True, "gates": {}},
                    "present": False,
                    "digest": "sha256:w",
                }

            def catalog(self, **kwargs):
                return {"groups": []}

            def explain(self, gate_id):
                return {"title": gate_id, "description": ""}

        root = self.tmp_path / "ctl-members"
        root.mkdir()
        member_dir = self.tmp_path / "ctl-member-new"
        (member_dir / ".git").mkdir(parents=True)
        ws = Workspace("ws-members", "Members", str(root), "alice", "t0", "")

        class FakeSettings:
            def __init__(self) -> None:
                api = Project("api", str(root / "api"), "api", "2.0.0")
                web = Project("web", str(root / "web"), "web", None)
                self.snapshot = WorkspaceSettingsSnapshot(
                    workspace=ws,
                    members=(
                        MemberInfo(project=api, unit_id="api", is_primary=True),
                        MemberInfo(project=web, unit_id="web", is_primary=False),
                    ),
                    binding={"status": "ok", "primary_path": str(root / "api"), "unit_ids": ["api", "web"]},
                    effective_agent_language="en",
                )
                self.calls: list[tuple] = []

            def load(self, workspace_id):
                self.calls.append(("load", workspace_id))
                return self.snapshot

        class FakeMembership:
            def __init__(self) -> None:
                self.calls: list[tuple] = []
                self.remove_plan_result: dict = {"status": "preview", "plan_id": "rplan-1"}
                self.primary_plan_result: dict = {"status": "preview", "plan_id": "pplan-1"}

            def plan_add(self, workspace_id, path, **kwargs):
                self.calls.append(("plan_add", workspace_id, str(path)))
                return {"status": "preview", "plan_id": "aplan-1", "unit_id": "new", "primary": False}

            def apply_add(self, workspace_id, path, plan_id):
                self.calls.append(("apply_add", workspace_id, str(path), plan_id))
                return {"status": "ok"}

            def plan_remove_member(self, workspace_id, unit_id, *, new_primary_unit_id=None):
                self.calls.append(("plan_remove", workspace_id, unit_id, new_primary_unit_id))
                return dict(self.remove_plan_result)

            def apply_remove_member(self, workspace_id, plan_id):
                self.calls.append(("apply_remove", workspace_id, plan_id))
                return {"status": "ok"}

            def plan_set_primary(self, workspace_id, new_primary_unit_id):
                self.calls.append(("plan_primary", workspace_id, new_primary_unit_id))
                return dict(self.primary_plan_result)

            def apply_set_primary(self, workspace_id, plan_id):
                self.calls.append(("apply_primary", workspace_id, plan_id))
                return {"status": "ok"}

        window = self._make_window()
        fake_settings = FakeSettings()
        fake_membership = FakeMembership()
        controller = WorkspaceSettingsController(
            window,
            settings_service=fake_settings,
            membership_service=fake_membership,
            gates_service=FakeGates(),
        )
        emitted: list[int] = []
        controller.workspace_changed.connect(lambda: emitted.append(1))
        controller.open("ws-members")
        dialog = controller.dialog
        self.assertIsNotNone(dialog)
        section = dialog.members_section
        self.assertTrue(_wait(lambda: section.member_list.count() == 2))

        section.add_button.click()
        add_dialog = controller._add_member_dialog
        self.assertIsInstance(add_dialog, AddMemberDialog)
        add_dialog.path_field.setText(str(member_dir))
        add_dialog.confirm_button.click()
        self.assertTrue(_wait(lambda: ("plan_add", "ws-members", str(member_dir)) in fake_membership.calls))
        self.assertTrue(_wait(lambda: add_dialog.stage == "preview"))
        add_dialog.confirm_button.click()
        self.assertTrue(
            _wait(
                lambda: ("apply_add", "ws-members", str(member_dir), "aplan-1")
                in fake_membership.calls
            )
        )
        self.assertTrue(_wait(lambda: controller._add_member_dialog is None))
        self.assertTrue(_wait(lambda: section.add_button.isEnabled()))
        self.assertGreaterEqual(sum(1 for c in fake_settings.calls if c[0] == "load"), 2)

        section.member_list.setCurrentRow(0)
        self.assertFalse(section.replacement_combo.isHidden())
        self.assertEqual(section.replacement_combo.currentData(), "web")
        section.remove_button.click()
        self.assertTrue(
            _wait(lambda: ("plan_remove", "ws-members", "api", "web") in fake_membership.calls)
        )
        self.assertTrue(_wait(lambda: controller._confirm is not None))
        confirm = controller._confirm
        self.assertIsNotNone(confirm)
        confirm.confirm_button.click()
        self.assertTrue(_wait(lambda: ("apply_remove", "ws-members", "rplan-1") in fake_membership.calls))
        self.assertTrue(_wait(lambda: "Member repository removed." in section.message_label.text()))
        self.assertTrue(section.add_button.isEnabled())
        self.assertTrue(emitted)

        fake_membership.remove_plan_result = {
            "status": "blocked",
            "errors": ["cannot remove member"],
            "diagnostics": [
                {"code": "workspace.membership-invalid", "level": "blocked", "message": "cannot remove member"}
            ],
        }
        section.member_list.setCurrentRow(1)
        section.remove_button.click()
        self.assertTrue(_wait(lambda: "cannot remove member" in section.message_label.text()))
        self.assertIsNone(controller._confirm)

        section.member_list.setCurrentRow(1)
        section.primary_button.click()
        self.assertTrue(_wait(lambda: ("plan_primary", "ws-members", "web") in fake_membership.calls))
        self.assertTrue(_wait(lambda: controller._confirm is not None))
        controller._confirm.confirm_button.click()
        self.assertTrue(_wait(lambda: ("apply_primary", "ws-members", "pplan-1") in fake_membership.calls))
        self.assertTrue(_wait(lambda: "Primary repository updated." in section.message_label.text()))
        self.assertTrue(section.add_button.isEnabled())

        fake_membership.primary_plan_result = {"status": "preview", "noop": True, "plan_id": None}
        section.member_list.setCurrentRow(1)
        section.primary_button.click()
        self.assertTrue(_wait(lambda: "already the primary" in section.message_label.text()))
        controller.close()
        self.assertTrue(_wait(lambda: controller.dialog is None))

    def test_workspace_settings_controller_gates_workspace_flow(self) -> None:
        from hek_desktop.pages.workspace_settings_controller import (
            WorkspaceSettingsController,
        )
        from hek_desktop.services.project_service import Project
        from hek_desktop.services.workspace_service import Workspace
        from hek_desktop.services.workspace_settings_service import (
            MemberInfo,
            WorkspaceSettingsSnapshot,
        )

        gate_def = {
            "id": "common.sdd-quality",
            "title": "SDD quality",
            "group": "common",
            "domain": "common",
            "stacks": [],
            "category": "requirement",
            "presets": ["standard"],
            "tier_default": "normal",
            "hard_gate_default": True,
            "configurable": True,
            "parameters": [],
            "stages": ["review", "sync"],
        }

        class FakeGates:
            def __init__(self) -> None:
                self.calls: list[tuple] = []
                self.plan_mode = "approval"

            def workspace_get(self, workspace_id):
                self.calls.append(("get", workspace_id))
                return {
                    "status": "ok",
                    "config": {"schema_version": 1, "preset": "standard", "auto_detect": True, "gates": {}},
                    "present": False,
                    "digest": "sha256:w1",
                }

            def catalog(self, **kwargs):
                return {"groups": [{"id": "common", "title": "General", "gates": [dict(gate_def)]}]}

            def explain(self, gate_id):
                return {"title": "SDD quality", "description": "desc"}

            def workspace_plan(self, workspace_id, config, **kwargs):
                self.calls.append(("plan", workspace_id, config.get("gates")))
                if self.plan_mode == "approval":
                    return {
                        "status": "blocked",
                        "errors": ["gates.approval-required: high-risk workspace gates configuration requires Desktop GUI approval"],
                        "diagnostics": [{"code": "gates.approval-required", "message": "requires approval"}],
                        "high_risk": [
                            {"gate_id": gate_def["id"], "reasons": ["disables default hard gate"], "layer": "workspace"}
                        ],
                        "config_digest": "sha256:w1",
                    }
                return {
                    "status": "preview",
                    "plan_id": "wplan-1",
                    "plan": {"actions": [{"kind": "create", "target": "gates.yaml", "reason": "update"}]},
                    "high_risk": [],
                    "config_digest": "sha256:w1",
                }

            def workspace_apply(self, workspace_id, plan_id):
                self.calls.append(("apply", workspace_id, plan_id))
                return {"status": "ok", "errors": []}

            def approve_workspace_gate_config(self, workspace_id, digest, approver_id, **kwargs):
                self.calls.append(("approve", workspace_id, digest, approver_id, kwargs))
                self.plan_mode = "preview"
                return {"status": "ok", "approval": {"approver_id": approver_id}}

        root = self.tmp_path / "ctl-gates"
        root.mkdir()
        ws = Workspace("ws-gates", "Gates WS", str(root), "alice", "t0", "")
        project = Project("api", str(root / "api"), "api", None)

        class FakeSettings:
            def __init__(self) -> None:
                self.snapshot = WorkspaceSettingsSnapshot(
                    workspace=ws,
                    members=(MemberInfo(project=project, unit_id="api", is_primary=True),),
                    binding={"status": "ok", "unit_ids": ["api"]},
                    effective_agent_language="en",
                )

            def load(self, workspace_id):
                return self.snapshot

        window = self._make_window()
        fake_gates = FakeGates()
        controller = WorkspaceSettingsController(
            window, settings_service=FakeSettings(), membership_service=object(), gates_service=fake_gates
        )
        emitted: list[int] = []
        controller.workspace_changed.connect(lambda: emitted.append(1))
        controller.open("ws-gates")
        dialog = controller.dialog
        self.assertIsNotNone(dialog)
        panel = dialog.preferences_section.gates_panel
        self.assertEqual(panel.scope, "workspace")
        self.assertTrue(_wait(lambda: len(panel._rows) == 1))
        self.assertTrue(any(c == ("get", "ws-gates") for c in fake_gates.calls))
        row = panel._rows[gate_def["id"]]
        row.enabled_check.setChecked(False)
        self.assertEqual(row.source_tag.property("gateSourceTone"), "workspace")
        panel._emit_preview()
        self.assertTrue(_wait(lambda: any(c[0] == "plan" for c in fake_gates.calls)))
        self.assertTrue(_wait(lambda: not panel.approve_button.isHidden()))
        self.assertFalse(panel.apply_button.isEnabled())

        panel.approve_button.click()
        self.assertTrue(
            _wait(
                lambda: any(
                    c[0] == "approve"
                    and c[1] == "ws-gates"
                    and c[2] == "sha256:w1"
                    and c[4].get("channel") == "desktop-gui"
                    for c in fake_gates.calls
                )
            )
        )
        self.assertTrue(_wait(lambda: panel.plan_id() == "wplan-1" and panel.apply_button.isEnabled()))
        panel.apply_button.click()
        self.assertTrue(_wait(lambda: ("apply", "ws-gates", "wplan-1") in fake_gates.calls))
        self.assertTrue(_wait(lambda: panel.status_label.text() == "Gate configuration applied." or emitted))
        self.assertTrue(emitted)
        controller.close()
        self.assertTrue(_wait(lambda: controller.dialog is None))

    def test_gates_service_workspace_methods_and_workspace_id_passthrough(self) -> None:
        from hek_desktop.services.gates_service import GatesService

        class FakeCore:
            def __init__(self) -> None:
                self.calls: list[tuple] = []

            def gates_overview(self, root, **kwargs):
                self.calls.append(("overview", str(root), kwargs))
                return {"status": "ok"}

            def gates_status(self, root, **kwargs):
                self.calls.append(("status", str(root), kwargs))
                return {"status": "ok"}

            def gates_run(self, root, **kwargs):
                self.calls.append(("run", str(root), kwargs))
                return {"status": "passed"}

            def workspace_gates_get(self, workspace_id):
                self.calls.append(("ws_get", workspace_id))
                return {"status": "ok", "config": {}, "present": False}

            def workspace_gates_plan(self, workspace_id, config, **kwargs):
                self.calls.append(("ws_plan", workspace_id, config, kwargs))
                return {"status": "preview", "plan_id": "p1"}

            def workspace_gates_apply(self, workspace_id, plan_id):
                self.calls.append(("ws_apply", workspace_id, plan_id))
                return {"status": "ok"}

            def approve_workspace_gate_config(self, workspace_id, digest, approver_id, **kwargs):
                self.calls.append(("ws_approve", workspace_id, digest, approver_id, kwargs))
                return {"status": "ok"}

        fake = FakeCore()
        svc = GatesService(core=fake)
        self.assertEqual(svc.overview("/tmp/a")["status"], "ok")
        svc.overview("/tmp/a", workspace_id="ws-1")
        svc.status("/tmp/a", workspace_id="ws-1")
        svc.run("/tmp/a", workspace_id="ws-1")
        self.assertEqual(svc.workspace_get("ws-1")["status"], "ok")
        self.assertEqual(svc.workspace_plan("ws-1", {"gates": {}})["plan_id"], "p1")
        self.assertEqual(svc.workspace_apply("ws-1", "p1")["status"], "ok")
        self.assertEqual(
            svc.approve_workspace_gate_config("ws-1", digest="sha256:x", approver_id="alice")["status"],
            "ok",
        )
        overview_calls = [c for c in fake.calls if c[0] == "overview"]
        self.assertEqual(overview_calls[0][2], {})
        self.assertEqual(overview_calls[1][2], {"workspace_id": "ws-1"})
        status_call = next(c for c in fake.calls if c[0] == "status")
        self.assertEqual(status_call[2], {"workspace_id": "ws-1"})
        run_call = next(c for c in fake.calls if c[0] == "run")
        self.assertEqual(run_call[2].get("workspace_id"), "ws-1")
        self.assertIn(("ws_get", "ws-1"), fake.calls)
        self.assertIn(("ws_apply", "ws-1", "p1"), fake.calls)
        approve_call = next(c for c in fake.calls if c[0] == "ws_approve")
        self.assertEqual(approve_call[1:4], ("ws-1", "sha256:x", "alice"))
        self.assertEqual(approve_call[4].get("channel"), "desktop-gui")

    def test_workspace_overview_settings_entry_and_agent_language_workspace_override(self) -> None:
        from hek_desktop.navigation import PageKey
        from hek_desktop.pages.workspace_overview_page import WorkspaceOverviewPage
        from hek_desktop.services.agent_language import (
            agent_language_instruction,
            append_agent_language_instruction,
            resolve_effective_agent_language,
            set_agent_language,
        )
        from hek_desktop.components.upgrade.dialog import UpgradeDialog
        from hek_desktop.components.onboarding import wizard as wizard_module

        root = self.tmp_path / "overview-settings-root"
        (root / ".git").mkdir(parents=True)
        (root / ".hek").mkdir()
        (root / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        workspace = self.service.create_workspace("SettingsEntry", str(root))
        window = self._make_window()
        window.navigator.go(PageKey.WORKSPACE_OVERVIEW, workspace_id=workspace.workspace_id)
        overview = window.workspace_overview_page
        self.assertTrue(_wait(lambda: overview.state == "ready"))
        button = overview.workspace_settings_button
        self.assertEqual(button.text(), "tune")
        self.assertEqual(button.toolTip(), "Workspace settings")
        self.assertEqual(button.accessibleName(), "Workspace settings")
        self.assertEqual(overview.info_button.text(), "info")

        button.click()
        controller = overview._workspace_settings_controller
        self.assertIsNotNone(controller.dialog)
        self.assertTrue(
            _wait(
                lambda: controller.dialog is not None
                and controller.dialog.basic_section.name_field.text() == "SettingsEntry"
            )
        )
        controller.dialog.reject()
        self.assertTrue(_wait(lambda: controller.dialog is None))

        set_agent_language("en")
        self.assertEqual(resolve_effective_agent_language("", "zh-CN"), "en")
        self.assertEqual(resolve_effective_agent_language("zh-CN", "en"), "zh-CN")
        self.assertEqual(resolve_effective_agent_language("auto", "zh-CN"), "zh-CN")
        self.assertEqual(resolve_effective_agent_language(None, "en"), "en")
        instruction = agent_language_instruction(workspace_language="zh-CN")
        self.assertIn("Communication language: Simplified Chinese (简体中文)", instruction)
        english = agent_language_instruction(workspace_language="en")
        self.assertIn("Communication language: English", english)
        appended = append_agent_language_instruction("Prompt body", workspace_language="zh-CN")
        self.assertEqual(appended.count("Communication language:"), 1)
        self.assertIn("Simplified Chinese", appended)
        set_agent_language("auto")

        self.assertIn("workspace_language", inspect.signature(UpgradeDialog.__init__).parameters)
        self.assertIn("workspace_language", inspect.getsource(wizard_module))
        self.assertIn("workspace_settings", inspect.getsource(WorkspaceOverviewPage))

    def test_global_time_display_format(self) -> None:
        from datetime import datetime

        from hek_desktop.components.board.dialog import WorkspaceBoardDialog
        from hek_desktop.components.gates.run_panel import GatesRunPanel
        from hek_desktop.components.maintenance.backup_row import BackupRow
        from hek_desktop.components.workspace_settings.basic_section import BasicInfoSection
        from hek_desktop.services.workspace_service import Workspace
        from hek_desktop.ui.time_format import format_display_time

        raw = "2026-12-27T00:00:00Z"
        expected = (
            datetime.fromisoformat("2026-12-27T00:00:00+00:00")
            .astimezone()
            .strftime("%Y-%m-%d %H:%M")
        )
        self.assertRegex(expected, r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")
        self.assertEqual(format_display_time(raw), expected)
        self.assertEqual(format_display_time("2026-12-27T00:00:00+00:00"), expected)
        self.assertEqual(format_display_time("2026-12-27T00:00:00"), expected)
        self.assertEqual(format_display_time(None), "-")
        self.assertEqual(format_display_time(""), "-")
        self.assertEqual(format_display_time("legacy-value"), "legacy-value")

        basic = BasicInfoSection()
        self.addCleanup(basic.deleteLater)
        basic.set_snapshot(
            Workspace("ws-1", "Demo", str(self.tmp_path), "alice", raw, ""), None
        )
        self.assertEqual(basic.created_value.text(), expected)

        backup_row = BackupRow(
            {
                "id": "b1",
                "operation": "onboarding.apply",
                "created_at": raw,
                "entries": [],
            }
        )
        self.addCleanup(backup_row.deleteLater)
        self.assertIn(expected, backup_row.meta_label.text())
        self.assertNotIn("T00:00:00", backup_row.meta_label.text())

        board = WorkspaceBoardDialog(workspace_name="Demo")
        self.addCleanup(board.deleteLater)
        board.set_data(
            {
                "name": "Demo",
                "health": "ok",
                "generated_at": raw,
                "cached": False,
                "diagnostics": [],
                "units": [],
                "contracts": [],
                "contract_edges": [],
            }
        )
        self.assertIn(expected, board.subtitle_label.text())
        self.assertNotIn("T00:00:00", board.subtitle_label.text())

        run_panel = GatesRunPanel()
        self.addCleanup(run_panel.deleteLater)
        run_panel.set_reports(
            [
                {
                    "stage": "review",
                    "status": "passed",
                    "completed_at": raw,
                    "path": "report.json",
                }
            ]
        )
        report_text = run_panel.reports_list.item(0).text()
        self.assertIn(expected, report_text)
        self.assertNotIn("T00:00:00", report_text)

    def test_application_icon_assets_and_window_icon(self) -> None:
        from PySide6.QtGui import QImage

        from hek_desktop.theme import app_icon, app_icon_path
        from hek_desktop.theme.icons import ICON_DIR

        icon = app_icon()
        self.assertFalse(icon.isNull())
        sizes = {(item.width(), item.height()) for item in icon.availableSizes()}
        for expected in ((16, 16), (32, 32), (256, 256)):
            self.assertIn(expected, sizes)
        for size in (16, 24, 32, 48, 64, 128, 256, 512, 1024):
            path = app_icon_path(size)
            self.assertTrue(path.is_file(), path)
            image = QImage(str(path))
            self.assertFalse(image.isNull())
            self.assertEqual((image.width(), image.height()), (size, size))
        master = ICON_DIR.parent / "hek.svg"
        self.assertTrue(master.is_file())
        self.assertIn("<svg", master.read_text(encoding="utf-8"))

        ico = app_icon_path()
        ico_bytes = ico.read_bytes()
        self.assertEqual(ico_bytes[:4], b"\x00\x00\x01\x00")
        self.assertGreaterEqual(int.from_bytes(ico_bytes[4:6], "little"), 6)

        icns_bytes = (ICON_DIR / "hek.icns").read_bytes()
        self.assertEqual(icns_bytes[:4], b"icns")
        self.assertEqual(int.from_bytes(icns_bytes[4:8], "big"), len(icns_bytes))
        self.assertIn(b"ic10", icns_bytes)

        window = self._make_window()
        self.assertFalse(window.windowIcon().isNull())
        window_sizes = {
            (item.width(), item.height()) for item in window.windowIcon().availableSizes()
        }
        self.assertIn((32, 32), window_sizes)
        self.assertIn((256, 256), window_sizes)

        # Windows taskbar identity: explicit AppUserModelID avoids falling back
        # to the host python.exe icon for the pip console launcher.
        from hek_desktop.platform_support import (
            APP_USER_MODEL_ID,
            set_windows_app_user_model_id,
        )

        self.assertTrue(APP_USER_MODEL_ID)
        self.assertEqual(set_windows_app_user_model_id(""), False)
        if os.name == "nt":
            self.assertTrue(set_windows_app_user_model_id())
        else:
            self.assertFalse(set_windows_app_user_model_id())
        app_source = Path(
            __import__("hek_desktop.app", fromlist=["main"]).__file__
        ).read_text(encoding="utf-8")
        self.assertIn("set_windows_app_user_model_id()", app_source)
        self.assertLess(
            app_source.index("set_windows_app_user_model_id()"),
            app_source.index("app = QApplication(args)"),
        )



if __name__ == "__main__":
    unittest.main()
