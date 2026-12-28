"""One-time forced migration engine (1.x → target major release)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from ... import KIT_VERSION
from ...adapters.assets.manifest import asset_manifest
from ...adapters.openspec import OpenSpecAdapter
from ...adapters.storage.jsonio import read_json, write_json
from ...config import assets_root
from ...contracts import validate
from ...contracts.legacy import (
    LegacyReadError,
    read_identity,
    upgrade_governance_v1,
    upgrade_identity_v1,
)
from ...kernel.apply import bind_plan
from ...kernel.backup import backup_root, restore_backup
from ...kernel.diagnostics import BLOCKED, Diagnostic
from ...kernel.git import GitError, is_git_repo, run_git
from ...kernel.operation import Action, Plan
from ...kernel.plan_store import apply_stored_plan, save_plan
from ...kernel.versioning import compare_versions, parse_version, read_version, utc_now
from ...kernel.yaml import YamlError, dump_yaml, parse_yaml
from ..gates.catalog import detect_stacks
from ..gates.config import GATES_CONFIG_REL, load_gates_config, resolve_effective, validate_config
from ..onboarding.service import (
    IDENTITY_REL as ONBOARDING_IDENTITY_REL,
    OFFSET_MARKER,
    PLACEHOLDER_RE,
    _legacy_active_files,
    _root_entry_file,
    KIT_STORAGE_CORE,
    _root_entry_template,
    kit_fingerprint,
    kit_identity_manifest,
    legacy_active_files,
    render_template,
    sha256_bytes,
    shipped_kit_assets,
)
from ..onboarding.legacy_refs import migrate_references
from ..onboarding.platform_skills import (
    legacy_engineering_skill_dirs,
    openspec_schema_files,
    platform_skill_files,
)
from ..onboarding.agent_hooks import desired_claude_hook_settings
from ..onboarding.agent_mcp import desired_agent_mcp_settings
from .fitness import build_gates_config_from_legacy, scan_legacy_fitness

VERSION_REL = ".hek/VERSION"
KIT_IDENTITY_REL = ".hek/state/kit-identity.json"
ONBOARDING_REL = ".hek/state/onboarding.json"
MIGRATION_REL_DIR = ".hek/state/migrations"


def _diag(code: str, message: str, *, level: str = "blocked", area: str = "migration", remedy: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {"code": code, "level": level, "area": area, "message": message}
    if remedy:
        item["remedy"] = remedy
    return item


def detect_legacy(root: Path) -> dict[str, Any]:
    root = Path(root)
    installed = read_version(root / VERSION_REL)
    legacy_files = _legacy_active_files(root)
    fitness = scan_legacy_fitness(root)
    active_changes = []
    changes_dir = root / "openspec" / "changes"
    if changes_dir.is_dir():
        for change in sorted(changes_dir.iterdir()):
            if not change.is_dir() or change.name == "archive":
                continue
            entry: dict[str, Any] = {"change_id": change.name}
            for name, key in (("governance.json", "governance_version"), ("approval.json", "approval_version")):
                path = change / name
                if path.is_file():
                    try:
                        payload = json.loads(path.read_text(encoding="utf-8"))
                        entry[key] = payload.get("schema_version") if isinstance(payload, dict) else None
                    except (OSError, ValueError):
                        entry[key] = None
            active_changes.append(entry)
    relayout = (root / "docs" / "methodology").is_dir() or (root / "docs" / "fitness").is_dir()
    fitness_legacy = bool(
        fitness.get("rule_files")
        or fitness.get("script_files")
        or fitness.get("ledger_present")
        or fitness.get("legacy_executor_present")
    )
    needs = bool(legacy_files or relayout or fitness_legacy)
    if installed:
        try:
            if compare_versions(parse_version(installed), parse_version(KIT_VERSION)) < 0 and parse_version(installed).major < parse_version(KIT_VERSION).major:
                needs = True
        except ValueError:
            pass
    if not installed and (legacy_files or fitness_legacy or active_changes):
        needs = True
    return {
        "installed_version": installed,
        "kit_version": KIT_VERSION,
        "legacy_files": legacy_files,
        "fitness": fitness,
        "active_changes": active_changes,
        "relayout": relayout,
        "needs_migration": needs,
    }


def preflight(root: Path) -> dict[str, Any]:
    root = Path(root)
    diagnostics: list[dict[str, Any]] = []
    if not root.is_dir():
        diagnostics.append(_diag("project.root-missing", f"project directory does not exist: {root}", remedy="Select an existing Git repository"))
        return {"ok": False, "diagnostics": diagnostics, "legacy": None}
    try:
        if not is_git_repo(root):
            raise GitError("not a git repository")
        top = run_git(root, "rev-parse", "--show-toplevel").stdout.strip()
        if Path(top).resolve() != root.resolve():
            diagnostics.append(_diag("project.not-git-repo", "target must be the Git repository root", remedy="Select the repository root"))
    except GitError:
        diagnostics.append(_diag("project.not-git-repo", f"not a Git repository: {root}", remedy="Select a Git repository root"))
    legacy = detect_legacy(root) if not diagnostics else None
    if legacy and legacy["installed_version"]:
        try:
            if compare_versions(parse_version(legacy["installed_version"]), parse_version(KIT_VERSION)) > 0:
                diagnostics.append(
                    _diag("kit.version-mismatch", f"project version {legacy['installed_version']} is newer than Core {KIT_VERSION}", remedy="Upgrade HEK Desktop; downgrades are blocked")
                )
        except ValueError:
            diagnostics.append(_diag("migration.preflight-failed", f"invalid installed version: {legacy['installed_version']}"))
    if legacy and legacy["relayout"]:
        diagnostics.append(
            _diag("legacy.relayout", "pre-0.6 layout detected (docs/methodology or docs/fitness); will be archived", level="warning")
        )
    if legacy is not None:
        adapter = OpenSpecAdapter()
        node = adapter.probe_node()
        openspec = adapter.probe_openspec()
        if not node.available:
            diagnostics.append(_diag(node.code or "node.missing", node.reason or "Node missing", level="warning", area="environment", remedy="Install Node >= 20.19"))
        if not openspec.available:
            diagnostics.append(_diag(openspec.code or "openspec.missing", openspec.reason or "OpenSpec missing", level="warning", area="environment", remedy="Install OpenSpec 1.12"))
    try:
        directory = backup_root()
        directory.mkdir(parents=True, exist_ok=True)
        probe = directory / ".write-probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        diagnostics.append(_diag("migration.preflight-failed", f"backup directory not writable: {exc}", remedy="Check HEK_BACKUP_ROOT permissions"))
    ok = not any(item["level"] == "blocked" for item in diagnostics)
    return {"ok": ok, "diagnostics": diagnostics, "legacy": legacy}


def _action_for_file(target: str, content: str, reason: str) -> Action:
    return Action(
        kind="create" if not content else "sync",
        target=target,
        reason=reason,
        content=content,
        content_digest="sha256:" + hashlib.sha256(content.encode("utf-8")).hexdigest(),
    )


def build_migration_plan(root: Path, *, primary: bool = True, agent: str | None = None) -> tuple[Plan, list[dict[str, Any]], list[dict[str, Any]]]:
    root = Path(root)
    plan = Plan(project_root=str(root), status="preview")
    warnings: list[dict[str, Any]] = []
    manual_items: list[dict[str, Any]] = []
    actions: dict[str, Action] = {}

    def put_action(action: Action) -> None:
        actions[action.target] = action

    legacy = detect_legacy(root)
    identity_data: dict[str, Any] | None = None
    identity_target = root / ONBOARDING_IDENTITY_REL
    if identity_target.is_file():
        try:
            raw = parse_yaml(identity_target.read_text(encoding="utf-8"))
        except (OSError, YamlError) as exc:
            manual_items.append({"id": "identity-invalid", "kind": "identity", "target": ONBOARDING_IDENTITY_REL, "message": f"identity.yaml unreadable: {exc}"})
            raw = None
        if isinstance(raw, dict):
            if raw.get("schema_version") == 1:
                try:
                    identity_data = upgrade_identity_v1(raw, primary=primary)
                    content = dump_yaml(identity_data)
                    put_action(Action(kind="sync", target=ONBOARDING_IDENTITY_REL, reason="identity v1 -> v2", content=content))
                except LegacyReadError as exc:
                    manual_items.append({"id": "identity-upgrade", "kind": "identity", "target": ONBOARDING_IDENTITY_REL, "message": exc.message})
            elif raw.get("schema_version") == 2:
                identity_data = raw
            else:
                manual_items.append({"id": "identity-version", "kind": "identity", "target": ONBOARDING_IDENTITY_REL, "message": f"unsupported identity schema_version {raw.get('schema_version')!r}"})
    workspace_id = "workspace"
    primary_unit_id = "unit"
    if identity_data:
        workspaces = identity_data.get("workspaces") or []
        if workspaces:
            workspace_id = workspaces[0].get("workspace_id", workspace_id)
        primary_unit_id = identity_data.get("unit_id", primary_unit_id)
        for membership in workspaces:
            if membership.get("primary"):
                # The primary unit id comes from the authoritative primary identity.
                primary_unit_id = primary_unit_id
    # Active change governance / legacy approvals.
    changes_dir = root / "openspec" / "changes"
    if changes_dir.is_dir():
        for change in sorted(changes_dir.iterdir()):
            if not change.is_dir() or change.name == "archive":
                continue
            governance_path = change / "governance.json"
            if governance_path.is_file():
                try:
                    payload = json.loads(governance_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    payload = None
                if isinstance(payload, dict) and payload.get("schema_version") == 1:
                    try:
                        upgraded = upgrade_governance_v1(payload, workspace_id=workspace_id, primary_unit_id=primary_unit_id)
                        content = json.dumps(upgraded, ensure_ascii=False, indent=2) + "\n"
                        relative = governance_path.relative_to(root).as_posix()
                        put_action(Action(kind="sync", target=relative, reason="governance v1 -> v2", content=content))
                    except LegacyReadError as exc:
                        manual_items.append(
                            {
                                "id": f"governance:{change.name}",
                                "kind": "governance",
                                "target": governance_path.relative_to(root).as_posix(),
                                "message": exc.message,
                            }
                        )
            approval_path = change / "approval.json"
            if approval_path.is_file():
                try:
                    payload = json.loads(approval_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    payload = None
                if isinstance(payload, dict) and payload.get("schema_version") == 1:
                    archive_rel = f"{MIGRATION_REL_DIR}/archive/approvals/{change.name}/approval.json"
                    put_action(
                        Action(
                            kind="move",
                            target=archive_rel,
                            from_target=approval_path.relative_to(root).as_posix(),
                            reason="archive active legacy approval v1; re-approve in GUI",
                        )
                    )
                    manual_items.append(
                        {
                            "id": f"approval:{change.name}",
                            "kind": "approval",
                            "target": approval_path.relative_to(root).as_posix(),
                            "message": f"active change {change.name} used approval v1; re-approve in the Desktop approval center after migration",
                        }
                    )
    # Legacy fitness migration.
    fitness = legacy["fitness"]
    fitness_legacy = bool(
        fitness.get("rule_files")
        or fitness.get("script_files")
        or fitness.get("ledger_present")
        or fitness.get("legacy_executor_present")
    )
    if fitness_legacy:
        try:
            existing_gates = load_gates_config(root)
        except Exception:  # noqa: BLE001
            existing_gates = None
        gates_config = build_gates_config_from_legacy(existing_gates, fitness)
        errors = validate_config(gates_config)
        if errors:
            for message in errors:
                manual_items.append({"id": "fitness-gates-config", "kind": "fitness", "target": GATES_CONFIG_REL, "message": message})
        content = dump_yaml(gates_config)
        put_action(Action(kind="sync" if (root / GATES_CONFIG_REL).is_file() else "create", target=GATES_CONFIG_REL, reason="legacy fitness -> gates.yaml", content=content))
        for move in fitness.get("archive_moves", []):
            if (root / move["from"]).exists():
                put_action(Action(kind="move", target=move["to"], from_target=move["from"], reason="archive legacy fitness asset"))
        readme = (
            "# Fitness control plane\n\nLegacy `.hek/fitness` rules, scripts and the old executor were migrated one-time to "
            "`gates.yaml` (gate engine). The archived originals are under `.hek/state/migrations/archive/fitness/`.\n\n"
            "Call HEK MCP tool `hek_gates_run` (stage: review, tier: normal) and approve gate changes in the Desktop approval center.\n"
        )
        put_action(Action(kind="sync" if (root / ".hek/fitness/README.md").is_file() else "create", target=".hek/fitness/README.md", reason="fitness migration note", content=readme))
        manual_items.extend(fitness.get("manual_review", []))
    # Relayout of pre-0.6 docs layout.
    if legacy["relayout"]:
        for relative in ("docs/methodology", "docs/fitness"):
            source = root / relative
            if source.exists():
                destination = f"{MIGRATION_REL_DIR}/archive/relayout/{Path(relative).name}"
                put_action(Action(kind="move", target=destination, from_target=relative, reason="legacy pre-0.6 layout relayout"))
        manual_items.append(
            {
                "id": "relayout",
                "kind": "relayout",
                "target": "docs/methodology",
                "message": "legacy documentation layout archived; review manual docs references",
            }
        )
    # Assets / kit / version / fingerprints: official kit assets stay in the
    # Core install path; the project only records the manifest/fingerprint.
    shipped = shipped_kit_assets()
    manifest_files = kit_identity_manifest()
    fingerprint = kit_fingerprint(shipped)
    previous_onboarding: dict[str, Any] = {}
    if (root / ONBOARDING_REL).is_file():
        try:
            previous_onboarding = read_json(root / ONBOARDING_REL)
        except (OSError, ValueError):
            previous_onboarding = {}
    effective_agent = agent or previous_onboarding.get("agent")
    template_values = {"project_name": root.name}
    root_entry = _root_entry_file(effective_agent)
    entry_path = root / root_entry
    if not entry_path.is_file():
        content = render_template(_root_entry_template(root_entry), template_values)
        content = content.rstrip("\n") + f"\n\n<!-- {OFFSET_MARKER} -->\n"
        put_action(Action(kind="create", target=root_entry, reason="migrate root entry", content=content))
    elif OFFSET_MARKER in entry_path.read_text(encoding="utf-8", errors="replace"):
        template = render_template(_root_entry_template(root_entry), template_values)
        template = template.rstrip("\n") + f"\n\n<!-- {OFFSET_MARKER} -->\n"
        if template != entry_path.read_text(encoding="utf-8"):
            put_action(Action(kind="sync", target=root_entry, reason="sync managed root entry", content=template))
    root_entry_templates = {
        candidate: render_template(_root_entry_template(candidate), template_values).rstrip("\n")
        + f"\n\n<!-- {OFFSET_MARKER} -->\n"
        for candidate in ("CLAUDE.md", "AGENTS.md", "GEMINI.md")
        if (root / candidate).is_file()
    }
    for relative, content in migrate_references(root, root_entry_templates=root_entry_templates).items():
        put_action(Action(kind="sync", target=relative, reason="migrate legacy HEK v1 references", content=content))
    for relative, data in sorted({**openspec_schema_files(), **platform_skill_files(effective_agent)}.items()):
        target_path = root / relative
        try:
            if target_path.is_file() and target_path.read_bytes() == data:
                continue
        except OSError:
            pass
        put_action(
            Action(
                kind="sync" if target_path.is_file() else "create",
                target=relative,
                reason="install OpenSpec platform Skills / schema",
                content=data.decode("utf-8", errors="replace"),
            )
        )
    for relative in legacy_engineering_skill_dirs(root):
        put_action(
            Action(
                kind="remove",
                target=relative,
                reason="remove legacy engineering Skill copy (hosted by HEK Core via MCP)",
            )
        )
    hook_update = desired_claude_hook_settings(root, effective_agent)
    if hook_update.get("applicable"):
        if hook_update.get("error"):
            manual_items.append(
                {
                    "id": "agent-hooks-invalid",
                    "kind": "hooks",
                    "target": str(hook_update.get("path", ".claude/settings.json")),
                    "message": hook_update["error"],
                }
            )
        elif hook_update.get("needs_update") and hook_update.get("content") is not None:
            hook_target = root / hook_update["path"]
            put_action(
                Action(
                    kind="sync" if hook_target.is_file() else "create",
                    target=hook_update["path"],
                    reason="install Claude Code governance hooks",
                    content=hook_update["content"],
                )
            )
    mcp_update = desired_agent_mcp_settings(root, effective_agent)
    if mcp_update.get("applicable"):
        if mcp_update.get("error"):
            manual_items.append(
                {
                    "id": "agent-mcp-invalid",
                    "kind": "mcp",
                    "target": str(mcp_update.get("path") or ""),
                    "message": mcp_update["error"],
                }
            )
        elif mcp_update.get("needs_update") and mcp_update.get("content") is not None:
            mcp_target = root / mcp_update["path"]
            put_action(
                Action(
                    kind="sync" if mcp_target.is_file() else "create",
                    target=mcp_update["path"],
                    reason="install HEK MCP server configuration",
                    content=mcp_update["content"],
                )
            )
    kit_identity = {
        "schema_version": 1,
        "kit_version": KIT_VERSION,
        "kit_storage": KIT_STORAGE_CORE,
        "source_fingerprint": fingerprint,
        "tier": int(previous_onboarding.get("tier", 2)),
        "agent": effective_agent,
        "files": manifest_files,
    }
    put_action(
        Action(
            kind="sync" if (root / KIT_IDENTITY_REL).is_file() else "create",
            target=KIT_IDENTITY_REL,
            reason="refresh kit identity fingerprint",
            content=json.dumps(kit_identity, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        )
    )
    put_action(
        Action(
            kind="sync",
            target=VERSION_REL,
            reason="set target version",
            content=KIT_VERSION + "\n",
        )
    )
    manual_ids = [item["id"] for item in manual_items]
    record = {
        "schema_version": 1,
        "from_version": legacy["installed_version"] or "1.x",
        "to_version": KIT_VERSION,
        "migration_kind": "one-time-forced",
        "manual_items": manual_ids,
        "migrated": sorted(set(actions)),
        "status": "planned",
    }
    put_action(
        Action(
            kind="create",
            target=f"{MIGRATION_REL_DIR}/{KIT_VERSION}.json",
            reason="migration receipt placeholder",
            content=json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        )
    )
    gitignore_entries = [".hek/state/workspace/", ".hek/state/approvals/", ".hek/state/plans/", ".hek/state/gates/", ".hek/state/receipts/"]
    if not (root / ".hek" / ".gitignore").is_file():
        warnings.append(
            {
                "code": "migration.gitignore-suggested",
                "level": "info",
                "area": "migration",
                "message": "suggest adding to .gitignore: " + ", ".join(gitignore_entries),
            }
        )
        put_action(
            Action(
                kind="create",
                target=".hek/.gitignore",
                reason="suggested gitignore entries for local state",
                content="\n".join(entry.replace(".hek/", "") for entry in gitignore_entries) + "\n",
            )
        )
    plan.actions = [actions[target] for target in sorted(actions)]
    plan.warnings = warnings
    return plan, manual_items, warnings


def plan_migration(
    root: Path | str,
    *,
    confirmations: list[str] | None = None,
    primary: bool = True,
    agent: str | None = None,
) -> dict[str, Any]:
    root = Path(root)
    pre = preflight(root)
    if not pre["ok"]:
        return {
            "status": "blocked",
            "exit_code": 2,
            "blocked": True,
            "diagnostics": pre["diagnostics"],
            "errors": [item["message"] for item in pre["diagnostics"] if item["level"] == "blocked"],
            "plan_id": None,
        }
    plan, manual_items, warnings = build_migration_plan(root, primary=primary, agent=agent)
    manual_ids = [item["id"] for item in manual_items]
    confirmation_list = list(confirmations or [])
    missing = [item for item in manual_ids if item not in confirmation_list]
    if manual_items and missing:
        return {
            "status": "confirmation-required",
            "exit_code": 0,
            "blocked": False,
            "requires_confirmation": True,
            "manual_items": manual_items,
            "missing_confirmations": missing,
            "warnings": warnings,
            "plan": plan.to_dict(),
            "plan_id": None,
            "diagnostics": pre["diagnostics"],
        }
    plan.plan_id = bind_plan(plan, root)
    save_plan(root, plan, operation="migration.apply", extra={"manual_items": manual_items, "confirmations": confirmation_list})
    return {
        "status": "preview",
        "exit_code": 0,
        "blocked": False,
        "plan_id": plan.plan_id,
        "plan": plan.to_dict(),
        "manual_items": manual_items,
        "warnings": warnings,
        "diagnostics": pre["diagnostics"],
        "from_version": detect_legacy(root)["installed_version"],
        "to_version": KIT_VERSION,
    }


def post_check(root: Path | str) -> dict[str, Any]:
    root = Path(root)
    checks: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []

    def add(name: str, ok: bool, message: str, code: str = "migration.postcheck-failed", level: str = "blocked") -> None:
        checks.append({"name": name, "ok": ok, "message": message})
        if not ok:
            diagnostics.append(_diag(code, message, level=level))

    installed = read_version(root / VERSION_REL)
    add("version", installed == KIT_VERSION, f"installed version {installed} target {KIT_VERSION}")
    legacy_files = _legacy_active_files(root)
    add("no-active-legacy", not legacy_files, "no active legacy files" if not legacy_files else f"legacy files remain: {', '.join(legacy_files[:5])}")
    identity_path = root / ONBOARDING_IDENTITY_REL
    if identity_path.is_file():
        try:
            identity = read_identity(identity_path)
            add("identity-v2", identity.get("schema_version") == 2, f"identity v2 valid ({identity.get('unit_id')})")
        except LegacyReadError as exc:
            add("identity-v2", False, exc.message, code=exc.code)
        except Exception as exc:  # noqa: BLE001
            add("identity-v2", False, str(exc), code="identity.schema")
    else:
        add("identity-v2", True, "identity.yaml not present (not required)")
    legacy_fitness = scan_legacy_fitness(root)
    active_scripts = [path for path in legacy_fitness.get("script_files", []) if path != ".hek/fitness/scripts/fitness.py"]
    fitness_executor_gone = not (root / ".hek/fitness/scripts/fitness.py").exists()
    rules_gone = not any((root / ".hek/fitness/rules").glob("*.md")) if (root / ".hek/fitness/rules").is_dir() else True
    add("legacy-fitness-archived", fitness_executor_gone and rules_gone and (not legacy_fitness.get("fitness_present") or True), "legacy fitness executor/rules archived")
    add("kit-identity", (root / KIT_IDENTITY_REL).is_file(), "kit-identity.json present")
    resolved = resolve_effective(root, require_approval=False)
    add("gates-config", not resolved["blocked"], "gates config resolves" if not resolved["blocked"] else "; ".join(item.message for item in resolved["diagnostics"] if item.level == BLOCKED))
    record_path = root / MIGRATION_REL_DIR / f"{KIT_VERSION}.json"
    add("migration-record", record_path.is_file(), "migration record present")
    return {"ok": not diagnostics, "checks": checks, "diagnostics": diagnostics}


def apply_migration(root: Path | str, plan_id: str) -> dict[str, Any]:
    root = Path(root)
    outcome = apply_stored_plan(root, plan_id, operation="migration.apply")
    if outcome.get("status") != "ok":
        return outcome
    post = post_check(root)
    outcome["post_check"] = post
    if not post["ok"]:
        backup_id = outcome.get("backup_id")
        rolled_back = False
        if backup_id:
            try:
                restore_backup(root, backup_id)
                rolled_back = True
            except Exception as exc:  # noqa: BLE001
                post["diagnostics"].append(_diag("operation.error", f"rollback from backup failed: {exc}"))
        outcome["status"] = "error"
        outcome["error_code"] = "migration.postcheck-failed"
        outcome["exit_code"] = 2
        outcome["rolled_back"] = rolled_back
        outcome["errors"] = [item["message"] for item in post["diagnostics"] if item["level"] == "blocked"]
        return outcome
    record_path = root / MIGRATION_REL_DIR / f"{KIT_VERSION}.json"
    try:
        record = read_json(record_path)
    except (OSError, ValueError):
        record = {"schema_version": 1, "to_version": KIT_VERSION}
    record.update(
        {
            "status": "migrated",
            "applied_at": utc_now(),
            "plan_id": plan_id,
            "backup_id": outcome.get("backup_id"),
            "receipt_path": (outcome.get("receipt") or {}).get("receipt_path"),
            "post_checks": post["checks"],
        }
    )
    write_json(record_path, record)
    return outcome


def rollback_migration(root: Path | str, backup_id: str) -> dict[str, Any]:
    try:
        restored = restore_backup(Path(root), backup_id)
    except FileNotFoundError as exc:
        return {"status": "error", "exit_code": 2, "error_code": "backup.not-found", "errors": [str(exc)]}
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "exit_code": 2, "error_code": "operation.error", "errors": [str(exc)]}
    return {"status": "ok", "exit_code": 0, "errors": [], "restored": restored}


__all__ = [
    "apply_migration",
    "build_migration_plan",
    "detect_legacy",
    "plan_migration",
    "post_check",
    "preflight",
    "rollback_migration",
]
