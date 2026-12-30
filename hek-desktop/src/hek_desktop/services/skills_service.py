"""Desktop adapter for HEK Core Skill pack catalog and transactions."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any


class SkillsServiceError(RuntimeError):
    """HEK Core skills service is unavailable."""


class SkillsService:
    """Qt-free lazy wrapper around ``hek_core.engine.skills`` functions."""

    def __init__(self, core: Any | None = None) -> None:
        self._core = core

    def _load(self) -> Any:
        if self._core is not None:
            return self._core
        try:
            import importlib

            catalog_mod = importlib.import_module("hek_core.engine.skills.catalog")
            service_mod = importlib.import_module("hek_core.engine.skills.service")
            creator_mod = importlib.import_module("hek_core.engine.skills.creator")
            env_config_mod = importlib.import_module("hek_core.engine.skills.env_config")
            update_mod = importlib.import_module("hek_core.engine.skills.skill_update")
            chat_mod = importlib.import_module("hek_core.engine.chat_actions")
        except Exception as exc:  # noqa: BLE001 - surface as domain error
            raise SkillsServiceError(f"HEK Core skills service is not available: {exc}") from exc
        self._core = SimpleNamespace(
            list_skills=catalog_mod.list_skills,
            read_skill_file=catalog_mod.read_skill_file,
            catalog_chat_actions=chat_mod.catalog_chat_actions,
            skill_import_plan=service_mod.skill_import_plan,
            skill_import_apply=service_mod.skill_import_apply,
            skill_set_enabled_plan=service_mod.skill_set_enabled_plan,
            skill_set_enabled_apply=service_mod.skill_set_enabled_apply,
            skill_remove_plan=service_mod.skill_remove_plan,
            skill_remove_apply=service_mod.skill_remove_apply,
            validate_skill_draft=creator_mod.validate_skill_draft,
            load_draft=creator_mod.load_draft,
            cancel_draft=creator_mod.cancel_draft,
            skill_create_plan=creator_mod.skill_create_plan,
            skill_create_apply=creator_mod.skill_create_apply,
            save_skill_env=env_config_mod.save_skill_env,
            skill_update_plan=update_mod.skill_update_plan,
            skill_update_apply=update_mod.skill_update_apply,
        )
        return self._core

    def _require(self, name: str) -> Any:
        core = self._load()
        func = getattr(core, name, None)
        if not callable(func):
            raise SkillsServiceError(f"HEK Core skills function is not available: {name}")
        return func

    def list_skills(
        self,
        root: str | Path,
        *,
        include_disabled: bool = False,
        locale: str = "en",
    ) -> dict[str, Any]:
        root_arg = Path(root) if str(root or "").strip() else None
        return dict(
            self._require("list_skills")(
                root_arg,
                include_disabled=bool(include_disabled),
                locale=locale,
            )
        )

    def catalog_chat_actions(
        self,
        root: str | Path | None,
        *,
        locale: str = "en",
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        root_arg = Path(root) if str(root or "").strip() else None
        return dict(
            self._require("catalog_chat_actions")(
                root_arg,
                locale=locale,
                context=dict(context or {}),
            )
        )

    def import_plan(
        self,
        source: str | Path,
        scope: str,
        *,
        project_root: str = "",
        locale: str = "en",
    ) -> dict[str, Any]:
        return dict(
            self._require("skill_import_plan")(
                str(source),
                str(scope or "global"),
                project_root=project_root or None,
                locale=locale,
            )
        )

    def import_apply(
        self,
        plan_id: str,
        *,
        confirm: bool = False,
        scope: str = "global",
        project_root: str = "",
    ) -> dict[str, Any]:
        return dict(
            self._require("skill_import_apply")(
                str(plan_id),
                confirm=confirm is True,
                scope=str(scope or "global"),
                project_root=project_root or None,
            )
        )

    def set_enabled_plan(
        self,
        *,
        scope: str = "global",
        skill: str | None = None,
        action_id: str | None = None,
        enabled: bool = True,
        project_root: str = "",
    ) -> dict[str, Any]:
        return dict(
            self._require("skill_set_enabled_plan")(
                scope=str(scope or "global"),
                skill=skill,
                action_id=action_id,
                enabled=bool(enabled),
                project_root=project_root or None,
            )
        )

    def set_enabled_apply(
        self,
        plan_id: str,
        *,
        confirm: bool = False,
        scope: str = "global",
        project_root: str = "",
    ) -> dict[str, Any]:
        return dict(
            self._require("skill_set_enabled_apply")(
                str(plan_id),
                confirm=confirm is True,
                scope=str(scope or "global"),
                project_root=project_root or None,
            )
        )

    def remove_plan(
        self,
        skill: str,
        *,
        scope: str = "global",
        project_root: str = "",
    ) -> dict[str, Any]:
        return dict(
            self._require("skill_remove_plan")(
                str(skill),
                scope=str(scope or "global"),
                project_root=project_root or None,
            )
        )

    def remove_apply(
        self,
        plan_id: str,
        *,
        confirm: bool = False,
        scope: str = "global",
        project_root: str = "",
    ) -> dict[str, Any]:
        return dict(
            self._require("skill_remove_apply")(
                str(plan_id),
                confirm=confirm is True,
                scope=str(scope or "global"),
                project_root=project_root or None,
            )
        )

    def validate_draft(
        self,
        *,
        scope: str = "global",
        project_root: str = "",
        files: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        return dict(
            self._require("validate_skill_draft")(
                scope=str(scope or "global"),
                project_root=project_root or None,
                files=dict(files or {}),
            )
        )

    def load_draft(self, draft_id: str) -> dict[str, Any] | None:
        payload = self._require("load_draft")(str(draft_id or ""))
        return dict(payload) if isinstance(payload, dict) else None

    def cancel_draft(self, draft_id: str) -> bool:
        return bool(self._require("cancel_draft")(str(draft_id or "")))

    def read_skill_file(
        self,
        root: str | Path | None,
        skill: str,
        relative: str = "SKILL.md",
    ) -> dict[str, Any]:
        root_arg = Path(root) if str(root or "").strip() else None
        return dict(
            self._require("read_skill_file")(
                root_arg,
                str(skill or ""),
                str(relative or "SKILL.md"),
            )
        )

    def update_plan(
        self,
        skill: str,
        base_revision: str,
        *,
        mode: str = "replace",
        scope: str = "global",
        project_root: str = "",
        source: str = "",
        files: dict[str, Any] | None = None,
        edit: dict[str, Any] | None = None,
        locale: str = "en",
    ) -> dict[str, Any]:
        return dict(
            self._require("skill_update_plan")(
                str(skill or ""),
                base_revision=str(base_revision or ""),
                scope=str(scope or "global"),
                project_root=project_root or None,
                mode=str(mode or "replace"),
                source=source or None,
                files=dict(files) if isinstance(files, dict) else None,
                edit=dict(edit) if isinstance(edit, dict) else None,
                locale=str(locale or "en"),
            )
        )

    def update_apply(
        self,
        plan_id: str,
        *,
        confirm: bool = False,
        scope: str = "global",
        project_root: str = "",
    ) -> dict[str, Any]:
        return dict(
            self._require("skill_update_apply")(
                str(plan_id or ""),
                confirm=confirm is True,
                scope=str(scope or "global"),
                project_root=project_root or None,
            )
        )

    def save_env(self, skill: str, values: dict[str, Any]) -> dict[str, Any]:
        raw = dict(values or {})
        if any(key in raw for key in ("set", "remove", "disable", "enable")):
            payload = raw
        else:
            payload = {
                str(key): str(value)
                for key, value in raw.items()
            }
        return dict(
            self._require("save_skill_env")(str(skill or ""), payload)
        )

    def create_plan(
        self,
        draft_id: str,
        *,
        scope: str = "global",
        project_root: str = "",
        session_id: str = "",
        approval_reference: str = "",
    ) -> dict[str, Any]:
        return dict(
            self._require("skill_create_plan")(
                str(draft_id or ""),
                scope=str(scope or "global"),
                project_root=project_root or None,
                session_id=str(session_id or ""),
                approval_reference=str(approval_reference or ""),
            )
        )

    def create_apply(
        self,
        plan_id: str,
        *,
        confirm: bool = False,
        scope: str = "global",
        project_root: str = "",
        session_id: str = "",
        draft_id: str = "",
        approval_reference: str = "",
    ) -> dict[str, Any]:
        return dict(
            self._require("skill_create_apply")(
                str(plan_id or ""),
                confirm=confirm is True,
                scope=str(scope or "global"),
                project_root=project_root or None,
                session_id=str(session_id or ""),
                draft_id=str(draft_id or ""),
                approval_reference=str(approval_reference or ""),
            )
        )


__all__ = ["SkillsService", "SkillsServiceError"]
