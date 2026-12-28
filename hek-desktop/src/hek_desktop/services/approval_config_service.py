"""Desktop-side adapter for approval.yaml configuration (GUI-only plan/apply).

Every change goes through Core ``plan_approval_config`` (validation, bound
plan id) and ``apply_stored_plan`` (backup, receipt, rollback). Agents cannot
edit ``.hek/project/approval.yaml`` directly (protected control path).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


class ApprovalConfigServiceError(RuntimeError):
    """HEK Core approval configuration support is unavailable."""


def _load_modules() -> tuple[Any, Any, Any]:
    try:
        from hek_core.engine.approval import config as approval_config  # type: ignore[import-not-found]
        from hek_core.kernel import plan_store as plan_store_mod  # type: ignore[import-not-found]
        from hek_core.kernel import yaml as yaml_mod  # type: ignore[import-not-found]
    except Exception as exc:  # noqa: BLE001 - surface as domain error
        raise ApprovalConfigServiceError(
            f"HEK Core approval configuration is not available: {exc}"
        ) from exc
    return approval_config, plan_store_mod, yaml_mod


class ApprovalConfigService:
    def __init__(self, core: Any | None = None) -> None:
        # ``core`` may inject an object exposing get/plan/apply (tests).
        self._core = core

    def get(self, project_root: str | Path) -> dict[str, Any]:
        root = Path(project_root)
        if self._core is not None and hasattr(self._core, "get"):
            return dict(self._core.get(root))
        approval_config, _plan_store, yaml_mod = _load_modules()
        path = root / approval_config.APPROVAL_CONFIG_REL
        raw = ""
        try:
            if path.is_file():
                raw = path.read_text(encoding="utf-8")
        except OSError as exc:
            return {
                "status": "error",
                "errors": [str(exc)],
                "raw": "",
                "missing": False,
                "valid": False,
                "digest": None,
                "config": None,
            }
        try:
            config = approval_config.load_approval_config(root)
        except ValueError as exc:
            return {
                "status": "invalid",
                "errors": [str(exc)],
                "raw": raw or yaml_mod.dump_yaml(approval_config.default_approval_config()),
                "missing": not path.is_file(),
                "valid": False,
                "digest": None,
                "config": None,
            }
        missing = config is None
        if missing:
            config = approval_config.default_approval_config()
            text = yaml_mod.dump_yaml(config)
        else:
            text = raw
        errors = approval_config.validate_approval_config(config)
        return {
            "status": "ok",
            "config": config,
            "raw": text,
            "missing": missing,
            "valid": not errors,
            "errors": errors,
            "digest": approval_config.approver_config_digest(config),
            "path": approval_config.APPROVAL_CONFIG_REL,
        }

    def serialize(self, config: dict[str, Any]) -> str:
        if self._core is not None and hasattr(self._core, "serialize"):
            return str(self._core.serialize(config))
        _approval_config, _plan_store, yaml_mod = _load_modules()
        return str(yaml_mod.dump_yaml(config))

    def plan(
        self,
        project_root: str | Path,
        yaml_text: str,
        *,
        reason: str = "update approval configuration",
    ) -> dict[str, Any]:
        root = Path(project_root)
        if self._core is not None and hasattr(self._core, "plan"):
            return dict(self._core.plan(root, yaml_text, reason=reason))
        approval_config, plan_store, yaml_mod = _load_modules()
        try:
            parsed = yaml_mod.parse_yaml(str(yaml_text or ""))
        except Exception as exc:  # noqa: BLE001
            message = f"invalid YAML: {exc}"
            return {
                "status": "blocked",
                "errors": [message],
                "diagnostics": [
                    {
                        "code": "approval.config-invalid",
                        "level": "blocked",
                        "area": "approval",
                        "message": message,
                    }
                ],
            }
        if not isinstance(parsed, dict):
            message = "approval configuration must be a mapping"
            return {
                "status": "blocked",
                "errors": [message],
                "diagnostics": [
                    {
                        "code": "approval.config-invalid",
                        "level": "blocked",
                        "area": "approval",
                        "message": message,
                    }
                ],
            }
        plan, diagnostics = approval_config.plan_approval_config(
            root, parsed, reason=reason
        )
        if plan.blocked or any(item.level == "blocked" for item in diagnostics):
            return {
                "status": "blocked",
                "errors": list(plan.errors) or [item.message for item in diagnostics],
                "diagnostics": [item.to_dict() for item in diagnostics],
            }
        digest = approval_config.approver_config_digest(parsed)
        if not plan.actions:
            return {
                "status": "preview",
                "unchanged": True,
                "plan_id": plan.plan_id,
                "actions": [],
                "warnings": list(plan.warnings),
                "digest": digest,
                "config": parsed,
            }
        plan_store.save_plan(
            root,
            plan,
            operation="approval.config.apply",
            extra={"config": parsed},
        )
        return {
            "status": "preview",
            "unchanged": False,
            "plan_id": plan.plan_id,
            "actions": [
                {"kind": item.kind, "target": item.target, "reason": item.reason}
                for item in plan.actions
            ],
            "warnings": list(plan.warnings),
            "digest": digest,
            "config": parsed,
        }

    def apply(self, project_root: str | Path, plan_id: str) -> dict[str, Any]:
        root = Path(project_root)
        if self._core is not None and hasattr(self._core, "apply"):
            return dict(self._core.apply(root, plan_id))
        approval_config, plan_store, _yaml_mod = _load_modules()
        outcome = plan_store.apply_stored_plan(
            root, str(plan_id), operation="approval.config.apply"
        )
        result = dict(outcome) if isinstance(outcome, dict) else {"status": "error"}
        if result.get("status") == "ok":
            try:
                config = approval_config.load_approval_config(root)
            except ValueError:
                config = None
            digest = approval_config.approver_config_digest(config) if config else None
            result["audit"] = {
                "event": "approval.config.updated",
                "digest": digest,
                "plan_id": str(plan_id),
            }
            result["digest"] = digest
        return result


__all__ = ["ApprovalConfigService", "ApprovalConfigServiceError"]
