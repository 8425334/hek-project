"""Qt-free adapter and label resolution for Skill-driven auxiliary actions."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from .skills_service import SkillsServiceError


def pick_localized_text(values: object, locale: str) -> str:
    """Resolve an inline locale mapping: exact -> primary language -> en -> first."""
    if not isinstance(values, dict) or not values:
        return ""
    items = {
        str(key): str(value)
        for key, value in values.items()
        if isinstance(value, str) and value
    }
    if not items:
        return ""
    wanted = str(locale or "").strip()
    if wanted in items:
        return items[wanted]
    primary = wanted.split("-")[0].lower()
    for key, value in items.items():
        if key.split("-")[0].lower() == primary:
            return value
    if "en" in items:
        return items["en"]
    return items[sorted(items)[0]]


def resolve_label(
    spec: object,
    *,
    locale: str,
    translate: Callable[[str], str] | None = None,
) -> str:
    """Resolve a Core label spec (``{"i18n_key": ...}`` or ``{"i18n": {...}}``)."""
    if isinstance(spec, str):
        return spec
    if not isinstance(spec, dict):
        return ""
    key = spec.get("i18n_key")
    if isinstance(key, str) and key:
        if translate is not None:
            try:
                return str(translate(key))
            except Exception:  # noqa: BLE001 - translation failure falls back to the key
                return key
        return key
    if "i18n" in spec:
        return pick_localized_text(spec.get("i18n"), locale)
    return pick_localized_text(spec, locale)


def resolve_action_descriptors(
    result: object,
    *,
    locale: str,
    translate: Callable[[str], str] | None = None,
) -> list[dict[str, Any]]:
    """Convert Core action descriptors into plain-text UI descriptors."""
    if not isinstance(result, dict):
        return []
    actions: list[dict[str, Any]] = []
    for item in result.get("actions") or []:
        if not isinstance(item, dict):
            continue
        action_id = str(item.get("id") or "")
        if not action_id:
            continue
        prompt_key = item.get("prompt_i18n_key")
        if isinstance(prompt_key, str) and prompt_key:
            prompt = (
                str(translate(prompt_key))
                if translate is not None
                else prompt_key
            )
        else:
            prompt = str(item.get("prompt") or "")
        actions.append(
            {
                "id": action_id,
                "skill": str(item.get("skill") or ""),
                "version": str(item.get("version") or ""),
                "source": str(item.get("source") or ""),
                "kind": str(item.get("kind") or "prompt"),
                "order": int(item.get("order") or 0),
                "icon": str(item.get("icon") or ""),
                "title": resolve_label(item.get("title"), locale=locale, translate=translate),
                "description": resolve_label(item.get("description"), locale=locale, translate=translate),
                "prompt": prompt,
            }
        )
    return actions


class ChatActionsService:
    """Qt-free lazy wrapper around the Core auxiliary action catalog."""

    def __init__(self, core: Any | None = None, skills_service: SkillsService | None = None) -> None:
        self._core = core
        self._skills_service = skills_service

    def _load(self) -> Any:
        if self._core is not None:
            return self._core
        try:
            import importlib

            module = importlib.import_module("hek_core.engine.chat_actions")
        except Exception as exc:  # noqa: BLE001
            raise SkillsServiceError(f"HEK Core chat actions catalog is not available: {exc}") from exc
        self._core = SimpleNamespace(catalog_chat_actions=module.catalog_chat_actions)
        return self._core

    def catalog(
        self,
        root: str | Path | None,
        *,
        locale: str = "en",
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        core = self._load()
        root_arg = Path(root) if str(root or "").strip() else None
        return dict(
            core.catalog_chat_actions(
                root_arg,
                locale=locale,
                context=dict(context or {}),
            )
        )

    def descriptors(
        self,
        root: str | Path | None,
        *,
        locale: str,
        context: dict[str, Any] | None,
        translate: Callable[[str], str] | None = None,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        result = self.catalog(root, locale=locale, context=context)
        return (
            resolve_action_descriptors(result, locale=locale, translate=translate),
            result,
        )


__all__ = [
    "ChatActionsService",
    "pick_localized_text",
    "resolve_action_descriptors",
    "resolve_label",
]
