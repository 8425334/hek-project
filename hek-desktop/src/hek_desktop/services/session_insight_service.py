"""Read-only workspace insight for the session workspace panel.

Collects workflow/requirement progress and recent gate reports from Core for
the currently active project.  All failures are reported as empty sections so
the panel never blocks the workbench on an uninitialized project.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


class SessionInsightService:
    """Qt-free adapter over Core lifecycle overview and gate reports."""

    def load(self, project_root: str | Path, workspace_id: str = "") -> dict[str, Any]:
        root = Path(str(project_root or ""))
        result: dict[str, Any] = {
            "project_root": str(root) if str(project_root or "").strip() else "",
            "requirements": [],
            "gates": [],
            "errors": [],
        }
        if not str(project_root or "").strip() or not root.is_dir():
            return result
        try:
            from hek_core.engine.lifecycle import service as lifecycle_service  # type: ignore[import-not-found]

            overview = lifecycle_service.requirement_overview(
                root,
                workspace_id=str(workspace_id or "").strip() or None,
            )
            if isinstance(overview, dict):
                for item in overview.get("requirements") or []:
                    if isinstance(item, dict):
                        result["requirements"].append(self._compact_requirement(item))
                if overview.get("status") not in (None, "ok"):
                    result["errors"].extend(
                        str(err) for err in overview.get("errors") or [] if str(err)
                    )
        except Exception as exc:  # noqa: BLE001 - insight is best-effort
            result["errors"].append(str(exc))
        try:
            from hek_core.engine.gates import service as gate_service  # type: ignore[import-not-found]

            reports = gate_service.list_gate_reports(root, limit=8)
            if isinstance(reports, list):
                for report in reports:
                    if not isinstance(report, dict):
                        continue
                    result["gates"].append(
                        {
                            "path": str(report.get("path") or ""),
                            "stage": str(report.get("stage") or ""),
                            "tier": str(report.get("tier") or ""),
                            "status": str(report.get("status") or ""),
                            "change_id": str(report.get("change_id") or ""),
                            "completed_at": str(report.get("completed_at") or ""),
                            "summary": dict(report.get("summary") or {})
                            if isinstance(report.get("summary"), dict)
                            else {},
                        }
                    )
        except Exception as exc:  # noqa: BLE001 - insight is best-effort
            result["errors"].append(str(exc))
        return result

    def run_pending_gates(
        self, project_root: str | Path, workspace_id: str = ""
    ) -> dict[str, Any]:
        """Run workflow-required gates (review/sync) for active requirements.

        Returns the Core summary with one entry per executed stage. Failures
        degrade to a structured ``error`` result so the conversation runtime
        never breaks a finished turn.
        """
        root = Path(str(project_root or ""))
        if not str(project_root or "").strip() or not root.is_dir():
            return {
                "status": "skipped",
                "ok": True,
                "runs": [],
                "errors": [],
                "diagnostics": [],
            }
        try:
            from hek_core.engine.lifecycle import service as lifecycle_service  # type: ignore[import-not-found]

            result = lifecycle_service.run_pending_gates(
                root,
                workspace_id=str(workspace_id or "").strip() or None,
            )
            if not isinstance(result, dict):
                raise ValueError("invalid pending gates result")
            return dict(result)
        except Exception as exc:  # noqa: BLE001 - conversation gates are best-effort
            return {
                "status": "error",
                "ok": False,
                "runs": [],
                "errors": [str(exc) or type(exc).__name__],
                "diagnostics": [],
            }

    @staticmethod
    def _compact_requirement(item: dict[str, Any]) -> dict[str, Any]:
        workflow = item.get("workflow") if isinstance(item.get("workflow"), dict) else {}
        tasks = item.get("tasks") if isinstance(item.get("tasks"), dict) else {}
        phases = []
        for phase in item.get("phases") or []:
            if isinstance(phase, dict):
                phases.append(
                    {
                        "phase": str(phase.get("phase") or ""),
                        "ok": bool(phase.get("ok")),
                    }
                )
        coordinator = (
            item.get("coordinator") if isinstance(item.get("coordinator"), dict) else {}
        )
        members = [entry for entry in item.get("members") or [] if isinstance(entry, dict)]
        return {
            "requirement_id": str(item.get("requirement_id") or ""),
            "workspace_id": str(item.get("workspace_id") or ""),
            "primary_unit_id": str(item.get("primary_unit_id") or ""),
            "profile": str(workflow.get("profile") or "legacy"),
            "schema": str(workflow.get("schema") or ""),
            "next_phase": str(item.get("next_phase") or ""),
            "next_action": str(item.get("next_action") or ""),
            "tasks": {
                "total": int(tasks.get("total", 0) or 0),
                "completed": int(tasks.get("completed", 0) or 0),
                "pending": int(tasks.get("pending", 0) or 0),
            },
            "phases": phases,
            "ok": bool(item.get("ok")),
            "governance_ok": bool(item.get("governance_ok", False)),
            "member_count": len(members),
            "coordinator_project": str(coordinator.get("project_name") or ""),
            "local": bool(item.get("local", False)),
        }


__all__ = ["SessionInsightService"]
