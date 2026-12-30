"""Effective Skill catalog across built-in, global and project scopes.

Precedence is project > global > built-in.  Built-in Skills (``engineering``
legacy adapter and ``assets/skills/*``) are read-only; external Skills must be
recorded in the scope state file with a matching digest or they are excluded
with a diagnostic.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ...config import global_dir
from ...kernel.paths import is_path_link
from ...kernel.versioning import utc_now
from . import store


def _engineering_skill():
    from ..onboarding import engineering_skill

    return engineering_skill


def _sorted_public_action(skill_name: str, action: dict[str, Any]) -> dict[str, Any]:
    labels = action.get("labels") or {}
    title: dict[str, Any]
    description: dict[str, Any]
    if labels.get("title_i18n_key"):
        title = {"i18n_key": labels["title_i18n_key"]}
    else:
        title = {"i18n": dict(labels.get("title") or {})}
    if labels.get("description_i18n_key"):
        description = {"i18n_key": labels["description_i18n_key"]}
    elif labels.get("description"):
        description = {"i18n": dict(labels.get("description") or {})}
    else:
        description = {}
    return {
        "id": f"{skill_name}.{action['id']}",
        "action_id": action["id"],
        "kind": action.get("kind", "prompt"),
        "title": title,
        "description": description,
        "icon": action.get("icon"),
        "order": action.get("order", 100),
        "reference": action.get("reference"),
    }


def _env_groups(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the variable groups actually required at runtime, grouped by env."""
    safety = manifest.get("safety") if isinstance(manifest.get("safety"), dict) else {}
    groups: list[dict[str, Any]] = []
    if safety:
        environments = safety.get("environments") if isinstance(safety.get("environments"), dict) else {}
        by_env: dict[str, list[str]] = {}
        for script in safety.get("scripts") or []:
            if not isinstance(script, dict):
                continue
            env_required = script.get("env_required") if isinstance(script.get("env_required"), dict) else {}
            for env_id, names in env_required.items():
                if not isinstance(names, list):
                    continue
                bucket = by_env.setdefault(str(env_id), [])
                for name in names:
                    text = str(name)
                    if text and text not in bucket:
                        bucket.append(text)
        for env_id in sorted(by_env):
            names = by_env[env_id]
            if not names:
                continue
            env_meta = environments.get(env_id) if isinstance(environments.get(env_id), dict) else {}
            groups.append(
                {
                    "id": env_id,
                    "level": str(env_meta.get("level") or ""),
                    "names": list(names),
                }
            )
        return groups
    names: list[str] = []
    for script in manifest.get("scripts") or []:
        if not isinstance(script, dict):
            continue
        for name in script.get("env_required") or []:
            text = str(name)
            if text and text not in names:
                names.append(text)
    if names:
        groups.append({"id": "default", "level": "", "names": names})
    return groups


def public_skill_entry(record: dict[str, Any]) -> dict[str, Any]:
    manifest = record["manifest"]
    name = str(manifest["name"])
    scripts = [
        {
            "id": script["id"],
            "runtime": script.get("runtime", "python"),
            "risk": script.get("risk", "read"),
            "timeout_seconds": script.get("timeout_seconds", 60),
            "env_required": list(script.get("env_required") or []),
            "description": script.get("description", ""),
        }
        for script in manifest.get("scripts") or []
    ]
    actions = [
        _sorted_public_action(name, action)
        for action in sorted(
            manifest.get("actions") or [],
            key=lambda item: (int(item.get("order", 100)), item["id"]),
        )
    ]
    safety = manifest.get("safety") if isinstance(manifest.get("safety"), dict) else {}
    safety_summary = {}
    if safety:
        safety_summary = {
            "environments": {
                env_id: {
                    "level": env.get("level", ""),
                    "read_only": bool(env.get("read_only")),
                    "requires_approval": bool(env.get("requires_approval")),
                    "allowed_operations": list(env.get("allowed_operations") or []),
                    "forbidden_operations": list(env.get("forbidden_operations") or []),
                    "limits": dict(env.get("limits") or {}),
                    "target_requirements": list(env.get("target_requirements") or []),
                }
                for env_id, env in (safety.get("environments") or {}).items()
                if isinstance(env, dict)
            },
            "actions": [dict(item) for item in safety.get("actions") or [] if isinstance(item, dict)],
            "scripts": [dict(item) for item in safety.get("scripts") or [] if isinstance(item, dict)],
        }
    return {
        "name": name,
        "version": manifest.get("version", ""),
        "description": manifest.get("description", ""),
        "source": record["source"],
        "scope": record["scope"],
        "enabled": bool(record.get("enabled", True)),
        "digest": manifest.get("digest", ""),
        "legacy": bool(record.get("legacy", False)),
        "scripts": scripts,
        "actions": actions,
        "safety": safety_summary,
        "env_groups": _env_groups(manifest),
    }


def _engineering_record() -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    mod = _engineering_skill()
    files = mod.engineering_skill_files()
    if not files:
        return None, [
            store.diag(
                "skill.assets-missing",
                "engineering Skill assets are missing from HEK Core",
            )
        ]
    version = mod.engineering_skill_version()
    manifest = {
        "schema_version": 1,
        "name": "engineering",
        "version": version,
        "description": "HEK engineering governance Skill (built-in)",
        "entry": "SKILL.md",
        "scripts": [],
        "actions": [],
        "builtin": True,
        "digest": store.pack_digest(files),
        "files": store.file_digests(files),
    }
    return {
        "name": "engineering",
        "source": "builtin",
        "scope": "builtin",
        "enabled": True,
        "legacy": True,
        "manifest": manifest,
        "files": files,
    }, []


def _builtin_records() -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    records: dict[str, dict[str, Any]] = {}
    diagnostics: list[dict[str, Any]] = []
    eng_record, eng_diagnostics = _engineering_record()
    diagnostics.extend(eng_diagnostics)
    if eng_record is not None:
        records["engineering"] = eng_record
    for name in store.builtin_pack_names():
        files, file_diagnostics = store.collect_dir_files(store.builtin_pack_dir(name))
        if file_diagnostics:
            for item in file_diagnostics:
                item.setdefault("skill", name)
            diagnostics.extend(file_diagnostics)
            continue
        manifest, manifest_diagnostics = store.validate_pack(files, builtin=True)
        if manifest is None:
            for item in manifest_diagnostics:
                item.setdefault("skill", name)
            diagnostics.extend(manifest_diagnostics)
            continue
        records[name] = {
            "name": name,
            "source": "builtin",
            "scope": "builtin",
            "enabled": True,
            "legacy": False,
            "manifest": manifest,
            "files": files,
        }
    return records, diagnostics


def _load_scope_records(
    scope: str,
    plugins_dir: Path,
    state: dict[str, Any],
    *,
    state_diagnostics: list[dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    records: dict[str, dict[str, Any]] = {}
    diagnostics: list[dict[str, Any]] = list(state_diagnostics)
    if not plugins_dir.is_dir():
        return records, diagnostics
    try:
        entries = sorted(plugins_dir.iterdir())
    except OSError as exc:
        return records, diagnostics + [store.diag("skill.catalog-invalid", f"cannot list {plugins_dir}: {exc}")]
    state_skills = state.get("skills") if isinstance(state.get("skills"), dict) else {}
    for path in entries:
        name = path.name
        if is_path_link(path):
            diagnostics.append(
                store.diag("skill.symlink-rejected", f"symlinked skill directory is not allowed: {name}", file=str(path))
            )
            continue
        if not path.is_dir():
            continue
        if not store.NAME_RE.match(name) or name in set(store.builtin_skill_names()) | set(store.RESERVED_SKILL_NAMES) or any(
            name.startswith(prefix) for prefix in store.RESERVED_PREFIXES
        ):
            code = "skill.name-reserved" if store.NAME_RE.match(name) else "skill.name-invalid"
            diagnostics.append(
                store.diag(code, f"invalid or reserved skill directory name: {name}", file=str(path))
            )
            continue
        state_entry = state_skills.get(name) if isinstance(state_skills, dict) else None
        if not isinstance(state_entry, dict):
            diagnostics.append(
                store.diag(
                    "skill.state-missing",
                    f"skill directory has no state record: {name}",
                    file=str(path),
                )
            )
            continue
        files, file_diagnostics = store.collect_dir_files(path)
        if file_diagnostics:
            for item in file_diagnostics:
                item.setdefault("skill", name)
            diagnostics.extend(file_diagnostics)
            continue
        manifest, manifest_diagnostics = store.validate_pack(files)
        if manifest is None:
            for item in manifest_diagnostics:
                item.setdefault("skill", name)
            diagnostics.extend(manifest_diagnostics)
            continue
        recorded_digest = str(state_entry.get("digest") or "")
        recorded_files = state_entry.get("files") if isinstance(state_entry.get("files"), dict) else {}
        current_files = manifest.get("files") or {}
        if recorded_digest != manifest.get("digest") or (recorded_files and recorded_files != current_files):
            diagnostics.append(
                store.diag(
                    "skill.digest-mismatch",
                    f"installed skill files no longer match the recorded digest: {name}",
                    file=str(path),
                    skill=name,
                )
            )
            continue
        records[name] = {
            "name": name,
            "source": scope,
            "scope": scope,
            "enabled": state_entry.get("enabled") is not False,
            "legacy": False,
            "manifest": manifest,
            "files": files,
            "state": state_entry,
            "path": str(path),
        }
    return records, diagnostics


def resolve_records(
    root: Path | str | None = None,
    *,
    include_disabled: bool = False,
    global_root: Path | str | None = None,
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]], list[str]]:
    """Return effective records (name -> record), diagnostics and disabled action ids."""
    diagnostics: list[dict[str, Any]] = []
    merged, builtin_diagnostics = _builtin_records()
    diagnostics.extend(builtin_diagnostics)

    resolved_global = Path(global_root) if global_root is not None else global_dir()
    global_state, global_state_diagnostics = store.read_state_file(resolved_global / store.GLOBAL_STATE_REL, fmt="json")
    global_records, global_diagnostics = _load_scope_records(
        "global",
        resolved_global / store.GLOBAL_PLUGINS_REL,
        global_state,
        state_diagnostics=global_state_diagnostics,
    )
    diagnostics.extend(global_diagnostics)
    for name, record in global_records.items():
        merged[name] = record

    disabled_actions = set(global_state.get("disabled_actions") or [])
    if root is not None and store.validate_project_root(root) is not None:
        project_root = Path(root)
        project_state, project_state_diagnostics = store.read_state_file(project_root / store.PROJECT_STATE_REL, fmt="yaml")
        project_records, project_diagnostics = _load_scope_records(
            "project",
            project_root / store.PROJECT_PLUGINS_REL,
            project_state,
            state_diagnostics=project_state_diagnostics,
        )
        diagnostics.extend(project_diagnostics)
        for name, record in project_records.items():
            merged[name] = record
        disabled_actions.update(project_state.get("disabled_actions") or [])

    effective: dict[str, dict[str, Any]] = {}
    for name in sorted(merged):
        record = merged[name]
        if not record.get("enabled", True) and not include_disabled:
            diagnostics.append(
                store.diag("skill.disabled", f"skill is disabled: {name}", level="info", skill=name)
            )
            continue
        effective[name] = record
    return effective, store._dedupe_diagnostics(diagnostics), sorted(disabled_actions)


def list_skills(
    root: Path | str | None = None,
    *,
    include_disabled: bool = False,
    locale: str = "en",
    global_root: Path | str | None = None,
) -> dict[str, Any]:
    """Envelope-shaped effective Skill listing for MCP/API/CLI/Desktop."""
    del locale  # labels are returned as specs; Desktop resolves them through i18n
    records, diagnostics, disabled_actions = resolve_records(
        root,
        include_disabled=include_disabled,
        global_root=global_root,
    )
    skills: list[dict[str, Any]] = []
    for name in sorted(records):
        entry = public_skill_entry(records[name])
        env_names: list[str] = []
        for group in entry.get("env_groups") or []:
            if not isinstance(group, dict):
                continue
            for env_name in group.get("names") or []:
                text = str(env_name)
                if text and text not in env_names:
                    env_names.append(text)
        _values, missing_env = store.resolve_env_values(name, env_names)
        entry["missing_env"] = missing_env
        skills.append(entry)
    return {
        "status": "ok",
        "exit_code": 0,
        "ok": True,
        "skills": skills,
        "diagnostics": diagnostics,
        "disabled_actions": disabled_actions,
        "generated_at": utc_now(),
    }


def _resolve_path_value(name: str, value: str) -> str | None:
    if not isinstance(value, str):
        return None
    candidate = value.strip()
    if not candidate:
        return None
    uri = f"hek://skill/{name}"
    if candidate == uri:
        return "SKILL.md"
    prefix = uri + "/"
    if candidate.startswith(prefix):
        candidate = candidate[len(prefix):]
    if not candidate or "\\" in candidate or candidate.startswith("/"):
        return None
    if ":" in candidate.split("/")[0]:
        return None
    parts = candidate.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return None
    return "/".join(parts)


def read_skill_file(
    root: Path | str | None,
    skill: str,
    relative: str | None = None,
    *,
    global_root: Path | str | None = None,
) -> dict[str, Any]:
    """Read one whitelisted file from an effective Skill."""
    name = str(skill or "").strip()
    if not name:
        return store.blocked("skill.path-invalid", "skill must be a non-empty string")
    if relative is None or str(relative).strip() == "":
        relative = "SKILL.md"
    records, diagnostics, _disabled = resolve_records(root, global_root=global_root)
    record = records.get(name)
    if record is None:
        disabled_records, _diags, _disabled_actions = resolve_records(root, include_disabled=True, global_root=global_root)
        if name in disabled_records and disabled_records[name].get("enabled") is False:
            return store.blocked("skill.disabled", f"skill is disabled: {name}")
        return store.blocked("skill.not-found", f"unknown skill: {name}")
    resolved = _resolve_path_value(name, str(relative))
    files = record.get("files") or {}
    if resolved is None or resolved not in files:
        return store.blocked(
            "skill.path-invalid",
            f"unknown skill path: {relative!r}",
            data={"skill": name, "path": str(relative or ""), "files": sorted(files)},
        )
    content = bytes(files[resolved]).decode("utf-8", errors="replace")
    return store.ok(
        skill=name,
        version=str(record["manifest"].get("version") or ""),
        kit_version=None,
        path=resolved,
        content=content,
        files=sorted(files),
        digest=str(record["manifest"].get("digest") or ""),
    )


def get_skill_record(
    root: Path | str | None,
    name: str,
    *,
    global_root: Path | str | None = None,
    include_disabled: bool = False,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    records, diagnostics, _disabled = resolve_records(
        root,
        include_disabled=include_disabled,
        global_root=global_root,
    )
    return records.get(str(name or "")), diagnostics


__all__ = [
    "get_skill_record",
    "list_skills",
    "public_skill_entry",
    "read_skill_file",
    "resolve_records",
]
