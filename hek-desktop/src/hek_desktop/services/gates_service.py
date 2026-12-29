"""Desktop adapter for HEK Core gate catalog, configuration and runs."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable
from types import SimpleNamespace


class GatesServiceError(RuntimeError):
    """HEK Core gates service is unavailable."""


class GatesService:
    def __init__(self, core: Any | None = None) -> None:
        self._core = core

    def _load(self) -> Any:
        if self._core is not None:
            return self._core
        try:
            import importlib

            catalog_mod = importlib.import_module("hek_core.engine.gates.catalog")
            service_mod = importlib.import_module("hek_core.engine.gates.service")
        except Exception as exc:  # noqa: BLE001 - surface as domain error
            raise GatesServiceError(f"HEK Core gates service is not available: {exc}") from exc

        self._core = SimpleNamespace(
            catalog=catalog_mod.catalog,
            explain_gate=service_mod.explain_gate,
            gates_overview=service_mod.gates_overview,
            gates_plan=service_mod.gates_plan,
            gates_apply=service_mod.gates_apply,
            gates_run=service_mod.gates_run,
            gates_status=service_mod.gates_status,
            list_gate_reports=service_mod.list_gate_reports,
            read_gate_report=service_mod.read_gate_report,
            global_gates_get=service_mod.global_gates_get,
            global_gates_plan=service_mod.global_gates_plan,
            global_gates_apply=service_mod.global_gates_apply,
            workspace_gates_get=getattr(service_mod, "workspace_gates_get", None),
            workspace_gates_plan=getattr(service_mod, "workspace_gates_plan", None),
            workspace_gates_apply=getattr(service_mod, "workspace_gates_apply", None),
        )
        return self._core

    def _require(self, name: str) -> Any:
        core = self._load()
        func = getattr(core, name, None)
        if not callable(func):
            raise GatesServiceError(
                f"HEK Core gates service function is not available: {name}"
            )
        return func

    def overview(self, project_root: str | Path, *, workspace_id: str | None = None) -> dict[str, Any]:
        core = self._load()
        if workspace_id:
            return dict(core.gates_overview(Path(project_root), workspace_id=workspace_id))
        return dict(core.gates_overview(Path(project_root)))

    def status(self, project_root: str | Path, *, workspace_id: str | None = None) -> dict[str, Any]:
        core = self._load()
        if workspace_id:
            return dict(core.gates_status(Path(project_root), workspace_id=workspace_id))
        return dict(core.gates_status(Path(project_root)))

    def catalog(self, *, group: str | None = None, stack: str | None = None, category: str | None = None) -> dict[str, Any]:
        return dict(self._load().catalog(group=group, stack=stack, category=category))

    def explain(self, gate_id: str) -> dict[str, Any]:
        return dict(self._load().explain_gate(gate_id))

    def plan(self, project_root: str | Path, config: dict[str, Any], *, reason: str = "update gates config") -> dict[str, Any]:
        return dict(self._load().gates_plan(Path(project_root), config, reason=reason))

    def apply(self, project_root: str | Path, plan_id: str) -> dict[str, Any]:
        return dict(self._load().gates_apply(Path(project_root), str(plan_id)))

    def run(
        self,
        project_root: str | Path,
        *,
        stage: str = "review",
        tier: str = "normal",
        change_id: str | None = None,
        on_progress: Callable[[dict[str, Any]], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
        workspace_id: str | None = None,
    ) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "stage": stage,
            "tier": tier,
            "change_id": change_id,
            "on_progress": on_progress,
            "cancel_check": cancel_check,
        }
        if workspace_id:
            kwargs["workspace_id"] = workspace_id
        return dict(self._load().gates_run(Path(project_root), **kwargs))

    def reports(self, project_root: str | Path) -> list[dict[str, Any]]:
        return [dict(item) for item in self._load().list_gate_reports(Path(project_root))]

    def read_report(self, project_root: str | Path, report_path: str) -> dict[str, Any]:
        return dict(self._load().read_gate_report(Path(project_root), str(report_path)))

    def global_get(self) -> dict[str, Any]:
        return dict(self._load().global_gates_get())

    def global_plan(self, config: dict[str, Any], *, reason: str = "update global general gates config") -> dict[str, Any]:
        return dict(self._load().global_gates_plan(config, reason=reason))

    def global_apply(self, plan_id: str) -> dict[str, Any]:
        return dict(self._load().global_gates_apply(str(plan_id)))

    # ── workspace default gates layer ─────────────────────────────────────
    def workspace_get(self, workspace_id: str) -> dict[str, Any]:
        return dict(self._require("workspace_gates_get")(str(workspace_id)))

    def workspace_plan(
        self,
        workspace_id: str,
        config: dict[str, Any],
        *,
        reason: str = "update workspace default gates config",
    ) -> dict[str, Any]:
        return dict(
            self._require("workspace_gates_plan")(
                str(workspace_id), config, reason=reason
            )
        )

    def workspace_apply(self, workspace_id: str, plan_id: str) -> dict[str, Any]:
        return dict(
            self._require("workspace_gates_apply")(str(workspace_id), str(plan_id))
        )



__all__ = ["GatesService", "GatesServiceError"]
