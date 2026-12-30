"""Explicit Skill update planning/apply with revision locks and file diffs."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from ...kernel.apply import bind_plan
from ...kernel.operation import Action, Plan
from ...kernel.plan_store import apply_stored_plan, load_plan_record, save_plan
from ...kernel.yaml import YamlError, dump_yaml, parse_yaml
from . import env_config, risk, service, static_safety, store

UPDATE_APPLY_OPERATION = "skill.update.apply"
_REVISION_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_VERSION_RE = store.VERSION_RE
_EDIT_KEYS = {"content", "description", "version"}


def _blocked(diagnostics: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    first = service._first_blocked(diagnostics)
    code = str(first.get("code") or "skill.update-invalid")
    message = str(first.get("message") or "skill update blocked")
    return {
        "status": "blocked",
        "exit_code": 2,
        "ok": False,
        "blocked": True,
        "plan_id": None,
        "error_code": code,
        "errors": [message],
        "diagnostics": diagnostics or [first],
        **extra,
    }


def _is_builtin_name(name: str) -> bool:
    return (
        name in set(store.builtin_skill_names()) | set(store.RESERVED_SKILL_NAMES)
        or any(name.startswith(prefix) for prefix in store.RESERVED_PREFIXES)
    )


def _normalize_candidate_files(files: Any) -> tuple[dict[str, bytes] | None, list[dict[str, Any]]]:
    if not isinstance(files, dict) or not files:
        return None, [store.diag("skill.update-invalid", "update files must be a non-empty object")]
    if len(files) > store.MAX_PACK_FILES:
        return None, [store.diag("skill.pack-too-many-files", "update has too many files")]
    normalized: dict[str, bytes] = {}
    total = 0
    for relative, content in files.items():
        if not isinstance(relative, str) or not relative:
            return None, [store.diag("skill.path-invalid", "update file paths must be non-empty strings")]
        if isinstance(content, bytes):
            raw = content
        elif isinstance(content, str):
            raw = content.encode("utf-8")
        else:
            return None, [store.diag("skill.update-invalid", f"invalid update file content: {relative}", file=relative)]
        if len(raw) > store.MAX_FILE_BYTES:
            return None, [store.diag("skill.pack-too-large", f"update file exceeds size limit: {relative}", file=relative)]
        total += len(raw)
        if total > store.MAX_PACK_BYTES:
            return None, [store.diag("skill.pack-too-large", "update package exceeds size limit")]
        normalized[relative] = raw
    return normalized, []


def _split_skill_md(text: str) -> tuple[dict[str, Any] | None, str, str | None]:
    raw = str(text or "").replace("\r\n", "\n")
    lines = raw.split("\n")
    if not lines or lines[0].strip() != "---":
        return None, "", "SKILL.md must start with YAML frontmatter"
    end = None
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            end = index
            break
    if end is None:
        return None, "", "SKILL.md frontmatter is not terminated"
    metadata, error = store.parse_skill_md(raw)
    if error or metadata is None:
        return None, "", error or "invalid SKILL.md frontmatter"
    body = "\n".join(lines[end + 1:])
    if body.startswith("\n"):
        body = body[1:]
    return metadata, body.rstrip("\n"), None


def _render_skill_md(metadata: dict[str, Any], body: str) -> str:
    return "---\n" + dump_yaml(metadata).strip() + "\n---\n\n" + body.strip() + "\n"


def _match_newlines(text: str, existing: bytes) -> str:
    if b"\r\n" in existing:
        return text.replace("\r\n", "\n").replace("\n", "\r\n")
    return text.replace("\r\n", "\n")


def _replace_top_level_scalar(
    text: str, key: str, value: str, existing: bytes
) -> str:
    rendered = _match_newlines(dump_yaml({key: value}).strip(), existing)
    pattern = re.compile(rf"(?m)^{re.escape(key)}:.*$")
    if pattern.search(text):
        return pattern.sub(lambda _match: rendered, text, count=1)
    return text.rstrip("\r\n") + _match_newlines("\n", existing) + rendered + _match_newlines("\n", existing)


def _apply_edit(
    current_files: dict[str, bytes],
    skill_name: str,
    edit: Any,
) -> tuple[dict[str, bytes] | None, list[dict[str, Any]]]:
    if not isinstance(edit, dict) or not edit:
        return None, [store.diag("skill.update-invalid", "edit mode requires an edit object")]
    unknown = sorted(set(edit) - _EDIT_KEYS)
    if unknown:
        return None, [
            store.diag("skill.update-invalid", f"unknown edit field(s): {', '.join(unknown)}")
        ]
    if "content" not in edit and "description" not in edit and "version" not in edit:
        return None, [store.diag("skill.update-invalid", "edit mode requires content, description or version")]
    current_skill_text = current_files.get("SKILL.md", b"").decode("utf-8", errors="replace")
    metadata, body, error = _split_skill_md(current_skill_text)
    if error or metadata is None:
        return None, [store.diag("skill.manifest-invalid", error or "invalid SKILL.md", file="SKILL.md")]
    new_metadata = dict(metadata)
    new_body = body
    description_changed = False
    body_changed = False
    if "description" in edit:
        description = edit.get("description")
        if not isinstance(description, str) or not description.strip() or len(description) > 500:
            return None, [store.diag("skill.manifest-invalid", "description must be 1-500 characters")]
        new_description = description.strip()
        if new_description != str(metadata.get("description") or ""):
            description_changed = True
        new_metadata["description"] = new_description
    if "content" in edit:
        content = edit.get("content")
        if not isinstance(content, str) or not content.strip():
            return None, [store.diag("skill.update-invalid", "edit content must be a non-empty string")]
        if content.lstrip().startswith("---"):
            full_metadata, full_body, full_error = _split_skill_md(content)
            if full_error or full_metadata is None:
                return None, [store.diag("skill.manifest-invalid", full_error or "invalid SKILL.md")]
            if str(full_metadata.get("name") or "") != skill_name:
                return None, [store.diag("skill.name-invalid", "edit content cannot change skill name")]
            if "description" not in edit:
                full_description = str(full_metadata.get("description") or new_metadata.get("description") or "")
                if full_description != str(metadata.get("description") or ""):
                    description_changed = True
                new_metadata["description"] = full_description
            new_body = full_body
        else:
            new_body = content
        if new_body.strip() != body.strip():
            body_changed = True
    if str(new_metadata.get("name") or "") != skill_name:
        return None, [store.diag("skill.name-invalid", "edit content cannot change skill name")]
    candidate = dict(current_files)
    current_skill_bytes = current_files.get("SKILL.md", b"")
    if description_changed or body_changed:
        skill_text = _match_newlines(
            _render_skill_md(new_metadata, new_body), current_skill_bytes
        )
        candidate["SKILL.md"] = skill_text.encode("utf-8")
    current_manifest_text = current_files.get("manifest.yaml", b"").decode("utf-8", errors="replace")
    try:
        manifest = parse_yaml(current_manifest_text)
    except YamlError as exc:
        return None, [store.diag("skill.manifest-invalid", f"manifest.yaml is invalid: {exc}", file="manifest.yaml")]
    if not isinstance(manifest, dict):
        return None, [store.diag("skill.manifest-invalid", "manifest.yaml must be a mapping", file="manifest.yaml")]
    if str(manifest.get("name") or "") != skill_name:
        return None, [store.diag("skill.name-invalid", "edit cannot change manifest name")]
    manifest_text = current_manifest_text
    manifest_changed = False
    final_description = str(new_metadata.get("description") or manifest.get("description") or "")
    if final_description != str(manifest.get("description") or ""):
        manifest_text = _replace_top_level_scalar(
            manifest_text,
            "description",
            final_description,
            current_files.get("manifest.yaml", b""),
        )
        manifest_changed = True
    if "version" in edit:
        version = edit.get("version")
        if not isinstance(version, str) or not _VERSION_RE.match(version) or len(version) > 32:
            return None, [store.diag("skill.manifest-invalid", "version must be a valid SemVer string")]
        if version != str(manifest.get("version") or ""):
            manifest_text = _replace_top_level_scalar(
                manifest_text,
                "version",
                version,
                current_files.get("manifest.yaml", b""),
            )
            manifest_changed = True
    if manifest_changed:
        candidate["manifest.yaml"] = manifest_text.encode("utf-8")
    return candidate, []


def _file_diff(
    before: dict[str, bytes], after: dict[str, bytes]
) -> dict[str, Any]:
    before_hashes = {
        path: hashlib.sha256(data).hexdigest() for path, data in before.items()
    }
    after_hashes = {
        path: hashlib.sha256(data).hexdigest() for path, data in after.items()
    }
    added = sorted(path for path in after_hashes if path not in before_hashes)
    deleted = sorted(path for path in before_hashes if path not in after_hashes)
    modified = sorted(
        path
        for path in after_hashes
        if path in before_hashes and after_hashes[path] != before_hashes[path]
    )
    unchanged = sorted(
        path
        for path in after_hashes
        if path in before_hashes and after_hashes[path] == before_hashes[path]
    )
    return {
        "added": added,
        "modified": modified,
        "deleted": deleted,
        "unchanged_count": len(unchanged),
    }


def _load_installed(
    ctx: dict[str, Any], skill_name: str
) -> tuple[dict[str, Any] | None, dict[str, bytes] | None, dict[str, Any] | None, str]:
    state = ctx.get("state") if isinstance(ctx.get("state"), dict) else {}
    state_skills = state.get("skills") if isinstance(state.get("skills"), dict) else {}
    entry = state_skills.get(skill_name)
    if not isinstance(entry, dict):
        return None, None, None, "not-found"
    pack_dir = Path(ctx["root"]) / ctx["plugins_prefix"] / skill_name
    if not pack_dir.is_dir():
        return None, None, None, "missing-dir"
    files, diagnostics = store.collect_dir_files(pack_dir)
    if diagnostics or not files:
        return None, None, None, "invalid"
    manifest, manifest_diagnostics = store.validate_pack(files)
    if manifest is None or manifest_diagnostics:
        return None, None, None, "invalid"
    if str(manifest.get("name") or "") != skill_name:
        return None, None, None, "invalid"
    recorded_digest = str(entry.get("digest") or "")
    actual_digest = str(manifest.get("digest") or "")
    if recorded_digest and recorded_digest != actual_digest:
        return None, None, None, "digest-mismatch"
    return entry, files, manifest, ""


def skill_revision_for_installed(
    ctx: dict[str, Any], skill_name: str
) -> tuple[str, dict[str, Any] | None, dict[str, bytes] | None]:
    _entry, files, manifest, error = _load_installed(ctx, skill_name)
    if error or manifest is None or files is None:
        return "", None, None
    return risk.skill_revision(manifest, files), manifest, files


def skill_update_plan(
    skill: str,
    *,
    base_revision: str,
    scope: str = "global",
    project_root: Path | str | None = None,
    mode: str = "replace",
    source: Path | str | None = None,
    files: dict[str, Any] | None = None,
    edit: dict[str, Any] | None = None,
    locale: str = "en",
) -> dict[str, Any]:
    del locale
    name = str(skill or "").strip()
    if not store.NAME_RE.match(name):
        return _blocked([store.diag("skill.name-invalid", f"invalid skill name: {skill!r}")])
    if _is_builtin_name(name):
        return _blocked([store.diag("skill.builtin-readonly", f"built-in skill cannot be updated: {name}")])
    mode_value = str(mode or "").strip().lower()
    if mode_value not in ("edit", "replace"):
        return _blocked([store.diag("skill.update-invalid", "mode must be edit or replace")])
    revision_value = str(base_revision or "").strip()
    if not _REVISION_RE.match(revision_value):
        return _blocked([store.diag("skill.revision-invalid", "base_revision must be sha256:<64 hex>")])
    ctx, scope_diagnostics = service._scope_context(scope, project_root)
    if ctx is None or any(item.get("level") == "blocked" for item in scope_diagnostics):
        return _blocked(
            scope_diagnostics or [store.diag("skill.scope-invalid", "invalid skill scope")],
            scope=str(scope or ""),
        )
    entry, current_files, current_manifest, error = _load_installed(ctx, name)
    if error:
        code = {
            "not-found": "skill.not-found",
            "missing-dir": "skill.not-found",
            "digest-mismatch": "skill.digest-mismatch",
            "invalid": "skill.update-conflict",
        }.get(error, "skill.update-conflict")
        message = {
            "not-found": f"skill is not installed in the {ctx['scope']} scope: {name}",
            "missing-dir": f"skill directory is missing: {name}",
            "digest-mismatch": f"installed skill digest does not match state: {name}",
            "invalid": f"installed skill pack is invalid: {name}",
        }.get(error, f"installed skill cannot be updated: {name}")
        return _blocked([store.diag(code, message)], scope=ctx["scope"])
    assert entry is not None and current_files is not None and current_manifest is not None
    current_revision = risk.skill_revision(current_manifest, current_files)
    if current_revision != revision_value:
        return _blocked(
            [
                store.diag(
                    "skill.update-conflict",
                    "base_revision does not match the currently installed skill revision",
                )
            ],
            scope=ctx["scope"],
            current_revision=current_revision,
        )
    diagnostics: list[dict[str, Any]] = []
    if mode_value == "edit":
        if source is not None or files is not None:
            return _blocked(
                [store.diag("skill.update-invalid", "edit mode accepts only edit payload")],
                scope=ctx["scope"],
            )
        candidate_files, edit_diagnostics = _apply_edit(current_files, name, edit)
        diagnostics.extend(edit_diagnostics)
    else:
        if edit is not None:
            return _blocked(
                [store.diag("skill.update-invalid", "replace mode does not accept edit payload")],
                scope=ctx["scope"],
            )
        if files is not None:
            candidate_files, file_diagnostics = _normalize_candidate_files(files)
            diagnostics.extend(file_diagnostics)
        elif source is not None:
            candidate_files, source_diagnostics = store.collect_pack_source(source)
            diagnostics.extend(source_diagnostics)
        else:
            candidate_files, diagnostics = None, [
                store.diag("skill.update-invalid", "replace mode requires source or files")
            ]
    if diagnostics or candidate_files is None:
        return _blocked(diagnostics or [store.diag("skill.update-invalid", "invalid update candidate")], scope=ctx["scope"])
    manifest, manifest_diagnostics = store.validate_pack(candidate_files)
    if manifest is None or manifest_diagnostics:
        return _blocked(manifest_diagnostics, scope=ctx["scope"])
    if str(manifest.get("name") or "") != name:
        return _blocked(
            [store.diag("skill.name-invalid", "update package cannot change skill name")],
            scope=ctx["scope"],
        )
    static_diagnostics = static_safety.analyze_draft(manifest, candidate_files)
    if static_diagnostics:
        return _blocked(static_diagnostics, scope=ctx["scope"])
    changes = _file_diff(current_files, candidate_files)
    if (
        not changes["added"]
        and not changes["modified"]
        and not changes["deleted"]
    ):
        return _blocked(
            [store.diag("skill.update-unchanged", "skill update contains no file changes")],
            scope=ctx["scope"],
        )
    new_revision = risk.skill_revision(manifest, candidate_files)
    risk_summary = risk.build_risk_summary(
        manifest, candidate_files, source_type="update"
    )
    groups = risk.env_groups(manifest)
    missing_env, env_status, _bindings = env_config.skill_env_state(name, groups)
    prefix = f"{ctx['plugins_prefix']}/{name}"
    actions: list[Action] = []
    for relative in sorted(candidate_files):
        kind = "update" if relative in current_files else "create"
        actions.append(
            Action(
                kind=kind,
                target=f"{prefix}/{relative}",
                reason=f"update skill {name} file {relative}",
                content=candidate_files[relative].decode("utf-8"),
            )
        )
    for relative in sorted(set(current_files) - set(candidate_files)):
        actions.append(
            Action(
                kind="delete",
                target=f"{prefix}/{relative}",
                reason=f"remove obsolete file {relative} from skill {name}",
            )
        )
    state = ctx.get("state") if isinstance(ctx.get("state"), dict) else {}
    state_skills = state.get("skills") if isinstance(state.get("skills"), dict) else {}
    new_entry = {
        "version": manifest["version"],
        "digest": manifest["digest"],
        "files": dict(manifest["files"]),
        "enabled": entry.get("enabled") is not False,
        "installed_at": str(entry.get("installed_at") or store.now_iso()),
        "updated_at": store.now_iso(),
    }
    new_state = {
        "schema_version": 1,
        "skills": {**state_skills, name: new_entry},
        "disabled_actions": list(state.get("disabled_actions") or []),
    }
    actions.append(service._state_action(ctx, new_state, f"record updated skill {name} state ({ctx['scope']})"))
    plan = Plan(
        schema_version=1,
        status="preview",
        project_root=str(ctx["root"]),
        tier=2,
        actions=actions,
        warnings=(
            [
                store.diag(
                    "skill.env-missing",
                    f"missing required environment variable(s) for {name}: {', '.join(missing_env)}",
                    level="warning",
                )
            ]
            if missing_env
            else []
        ),
        errors=[],
    )
    bind_plan(plan, Path(ctx["root"]))
    preview = service._preview_summary(
        manifest,
        candidate_files,
        scope=ctx["scope"],
        update=True,
        previous_version=str(entry.get("version") or ""),
        previous_digest=str(entry.get("digest") or ""),
        missing_env=missing_env,
    )
    from .creator import _safety_summary

    preview.update(
        {
            "mode": mode_value,
            "base_revision": current_revision,
            "new_revision": new_revision,
            "changes": changes,
            "risk_summary": risk_summary,
            "safety": _safety_summary(manifest),
            "env_status": env_status,
        }
    )
    extra = {
        "operation_kind": "update",
        "skill": name,
        "scope": ctx["scope"],
        "project_root": str(ctx["root"]) if ctx["scope"] == "project" else "",
        "mode": mode_value,
        "base_revision": current_revision,
        "new_revision": new_revision,
        "changes": changes,
        "risk_summary": risk_summary,
        "preview": preview,
    }
    save_plan(Path(ctx["root"]), plan, operation=UPDATE_APPLY_OPERATION, extra=extra)
    return {
        "status": "preview",
        "exit_code": 0,
        "ok": True,
        "blocked": False,
        "operation": "skill.update.plan",
        "scope": ctx["scope"],
        "skill": name,
        "mode": mode_value,
        "plan_id": plan.plan_id,
        "base_revision": current_revision,
        "new_revision": new_revision,
        "changes": changes,
        "risk_summary": risk_summary,
        "preview": preview,
        "plan": plan.to_dict(),
        "diagnostics": list(plan.warnings),
    }


def skill_update_apply(
    plan_id: str,
    *,
    confirm: bool = False,
    scope: str | None = None,
    project_root: Path | str | None = None,
) -> dict[str, Any]:
    if confirm is not True:
        return store.blocked(
            "operation.confirm-required",
            "apply requires explicit confirmation (confirm=true)",
        )
    plan_record = None
    found_root: Path | None = None
    for candidate in {
        str(Path(project_root).resolve()) if project_root else "",
        str(store.global_plan_root()),
    }:
        if not candidate:
            continue
        try:
            record = load_plan_record(Path(candidate), str(plan_id or ""))
        except Exception:  # noqa: BLE001
            record = None
        if record is not None:
            plan_record = record
            found_root = Path(candidate)
            break
    if plan_record is None or found_root is None:
        return store.blocked("operation.not-found", f"skill update plan not found: {plan_id}")
    if plan_record.get("operation") != UPDATE_APPLY_OPERATION:
        return store.blocked("operation.not-found", f"skill update plan not found: {plan_id}")
    extra = plan_record.get("extra") if isinstance(plan_record.get("extra"), dict) else {}
    expected_scope = str(extra.get("scope") or "global")
    if scope and str(scope).strip().lower() != expected_scope:
        return store.blocked(
            "skill.scope-invalid", f"plan belongs to scope {expected_scope}, not {scope}"
        )
    skill_name = str(extra.get("skill") or "")
    if not skill_name:
        return store.blocked("operation.not-found", f"skill update plan is invalid: {plan_id}")
    ctx, scope_diagnostics = service._scope_context(
        expected_scope, extra.get("project_root") or project_root
    )
    if ctx is None or any(item.get("level") == "blocked" for item in scope_diagnostics):
        return _blocked(
            scope_diagnostics or [store.diag("skill.scope-invalid", "invalid skill scope")],
            scope=expected_scope,
        )
    root = Path(ctx["root"])
    if str(Path(ctx["root"]).resolve()).lower() != str(found_root.resolve()).lower():
        # A plan stored under another scope/root cannot be applied through this context.
        if expected_scope == "project":
            return store.blocked(
                "skill.scope-invalid",
                "update plan project root does not match the requested project",
            )
    current_revision = ""
    _entry, current_files, current_manifest, error = _load_installed(ctx, skill_name)
    if not error and current_manifest is not None and current_files is not None:
        current_revision = risk.skill_revision(current_manifest, current_files)
    if error or current_revision != str(extra.get("base_revision") or ""):
        return _blocked(
            [
                store.diag(
                    "skill.update-conflict",
                    "skill changed or disappeared after the update plan was created",
                )
            ],
            scope=expected_scope,
        )
    result = apply_stored_plan(root, str(plan_id or ""), operation=UPDATE_APPLY_OPERATION)
    response = service._apply_result("skill.update.apply", result)
    if not response.get("ok"):
        return response
    response["skill"] = skill_name
    response["scope"] = expected_scope
    response["mode"] = str(extra.get("mode") or "")
    response["base_revision"] = str(extra.get("base_revision") or "")
    response["new_revision"] = str(extra.get("new_revision") or "")
    response["changes"] = extra.get("changes") or {}
    response["risk_summary"] = extra.get("risk_summary") or {}
    response["preview"] = extra.get("preview")
    return response


__all__ = [
    "UPDATE_APPLY_OPERATION",
    "skill_revision_for_installed",
    "skill_update_apply",
    "skill_update_plan",
]
