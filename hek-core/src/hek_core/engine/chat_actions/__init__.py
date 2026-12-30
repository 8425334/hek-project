"""Effective auxiliary action catalog derived from enabled Skills.

Every action comes from an enabled Skill's ``actions`` declaration (no separate
built-in action table).  This module resolves label/prompt presentation specs,
evaluates optional ``when`` conditions and applies disabled-action overrides.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from ...kernel.paths import PathSafetyError, is_path_link, normalize_posix
from ..skills import catalog, store

_PROMPT_VAR_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


def pick_locale_text(values: Any, locale: str) -> str | None:
    """Resolve an inline locale mapping: exact -> primary language -> en -> first."""
    if not isinstance(values, dict) or not values:
        return None
    items = {str(key): str(value) for key, value in values.items() if isinstance(value, str)}
    if not items:
        return None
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


def render_prompt(template: str, context: dict[str, Any] | None = None) -> str:
    """Expand context prompt variables while preserving ``{input}`` for send time."""
    ctx = context or {}

    def _replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name == "input":
            return match.group(0)
        if name not in store.PROMPT_VARIABLES:
            return match.group(0)
        value = ctx.get(name, "")
        return "" if value is None else str(value)

    return _PROMPT_VAR_RE.sub(_replace, template or "")


def _title_spec(labels: dict[str, Any]) -> dict[str, Any]:
    if labels.get("title_i18n_key"):
        return {"i18n_key": labels["title_i18n_key"]}
    if isinstance(labels.get("title"), dict):
        return {"i18n": dict(labels["title"])}
    return {}


def _description_spec(labels: dict[str, Any]) -> dict[str, Any]:
    if labels.get("description_i18n_key"):
        return {"i18n_key": labels["description_i18n_key"]}
    if isinstance(labels.get("description"), dict):
        return {"i18n": dict(labels["description"])}
    return {}


def evaluate_when(
    when: Any,
    *,
    root: Path | str | None,
    agent: str | None,
    locale: str,
) -> bool:
    """Evaluate an action's ``when`` predicates (AND across keys, OR within lists)."""
    if not isinstance(when, dict) or not when:
        return True
    if "project_markers" in when:
        markers = when.get("project_markers")
        if not isinstance(markers, list) or not markers or root is None:
            return False
        project_root = Path(root)
        matched = False
        for marker in markers:
            try:
                relative = normalize_posix(str(marker))
            except PathSafetyError:
                continue
            target = project_root / relative
            try:
                if is_path_link(target):
                    continue
                if target.exists():
                    matched = True
                    break
            except OSError:
                continue
        if not matched:
            return False
    if "agent" in when:
        agents = when.get("agent")
        if not isinstance(agents, list) or not agents or not agent:
            return False
        if str(agent) not in agents:
            return False
    if "language" in when:
        languages = when.get("language")
        if not isinstance(languages, list) or not languages:
            return False
        wanted = str(locale or "")
        primary = wanted.split("-")[0].lower()
        allowed = {str(item) for item in languages}
        allowed_primary = {item.split("-")[0].lower() for item in allowed}
        if wanted not in allowed and primary not in allowed_primary:
            return False
    return True


def _resolve_prompt(action: dict[str, Any], locale: str) -> tuple[str | None, str | None, list[dict[str, Any]]]:
    """Return (rendered_prompt, prompt_i18n_key, diagnostics)."""
    prompt = action.get("prompt")
    if not isinstance(prompt, dict) or not prompt:
        return None, None, [store.diag("skill.prompt-invalid", f"action {action.get('id')} has no prompt")]
    if "i18n_key" in prompt:
        key = prompt.get("i18n_key")
        if not isinstance(key, str) or not key:
            return None, None, [store.diag("skill.prompt-invalid", f"action {action.get('id')} has invalid prompt i18n_key")]
        return None, key, []
    text = pick_locale_text(prompt, locale)
    if text is None:
        return None, None, [store.diag("skill.prompt-invalid", f"action {action.get('id')} has no usable prompt")]
    unknown = sorted({name for name in _PROMPT_VAR_RE.findall(text) if name not in store.PROMPT_VARIABLES})
    if unknown:
        return None, None, [
            store.diag(
                "skill.prompt-invalid",
                f"action {action.get('id')} prompt uses unsupported variable(s): {', '.join(unknown)}",
            )
        ]
    return text, None, []


def catalog_chat_actions(
    root: Path | str | None = None,
    *,
    locale: str = "en",
    context: dict[str, Any] | None = None,
    global_root: Path | str | None = None,
) -> dict[str, Any]:
    """Return the effective auxiliary action catalog for the given context."""
    ctx = dict(context or {})
    root_value = ctx.get("root") if ctx.get("root") is not None else root
    language = str(ctx.get("language") or locale or "en")
    records, diagnostics, disabled_actions = catalog.resolve_records(
        root_value,
        global_root=global_root,
    )
    render_context: dict[str, Any] = {
        "input": "",
        "project": str(ctx.get("project") or ctx.get("project_name") or ""),
        "project_name": str(ctx.get("project_name") or ""),
        "root": str(root_value) if root_value is not None else "",
        "workspace": str(ctx.get("workspace") or ""),
        "language": language,
    }
    agent_value = ctx.get("agent")
    agent = str(agent_value) if isinstance(agent_value, str) and agent_value else None
    disabled_set = set(disabled_actions)
    actions: list[dict[str, Any]] = []
    diagnostics = list(diagnostics)
    for name in sorted(records):
        record = records[name]
        manifest = record["manifest"]
        for action in manifest.get("actions") or []:
            qualified = f"{name}.{action['id']}"
            if qualified in disabled_set:
                continue
            if not evaluate_when(action.get("when"), root=root_value, agent=agent, locale=language):
                continue
            prompt_text, prompt_key, prompt_diagnostics = _resolve_prompt(action, language)
            if prompt_diagnostics:
                diagnostics.extend(prompt_diagnostics)
                continue
            labels = action.get("labels") or {}
            actions.append(
                {
                    "id": qualified,
                    "action_id": action["id"],
                    "skill": name,
                    "version": str(manifest.get("version") or ""),
                    "source": record["source"],
                    "kind": action.get("kind", "prompt"),
                    "icon": action.get("icon"),
                    "order": int(action.get("order", 100)),
                    "title": _title_spec(labels),
                    "description": _description_spec(labels),
                    "prompt": render_prompt(prompt_text, render_context) if prompt_text is not None else None,
                    "prompt_i18n_key": prompt_key,
                    "reference": action.get("reference"),
                    "when": action.get("when") or {},
                }
            )
    actions.sort(key=lambda item: (int(item.get("order", 100)), str(item.get("id") or "")))
    return {
        "status": "ok",
        "exit_code": 0,
        "ok": True,
        "locale": language,
        "actions": actions,
        "diagnostics": store._dedupe_diagnostics(diagnostics),
        "disabled_actions": disabled_actions,
    }


__all__ = [
    "catalog_chat_actions",
    "evaluate_when",
    "pick_locale_text",
    "render_prompt",
]
