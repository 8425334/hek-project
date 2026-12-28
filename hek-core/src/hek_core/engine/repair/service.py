"""Diagnose and repair engine: finding classification, per-item repair, re-diagnosis."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from ...adapters.storage.jsonio import read_json, write_json
from ...adapters.environment import hek_cli_info
from ... import KIT_VERSION
from ...kernel.apply import _execute_action, action_targets, bind_plan, verify_plan_id
from ...kernel.backup import create_backup
from ...kernel.operation import Action, Plan, operation_lock
from ...kernel.paths import PathSafetyError, ensure_safe_target
from ...kernel.plan_store import delete_plan, load_plan_record, save_plan
from ...kernel.versioning import read_version, utc_now
from ..agent_management.service import analyze_agents, render_root_entry
from ..approval.protection import check_fitness_protection
from ..gates.config import GATES_CONFIG_REL, resolve_effective
from ..onboarding.agent_hooks import desired_claude_hook_settings, inspect_claude_hooks
from ..onboarding.agent_mcp import desired_agent_mcp_settings, inspect_agent_mcp
from ..onboarding.legacy_refs import find_stale_references
from ..onboarding.platform_skills import (
    inspect_openspec_schema,
    inspect_platform_skills,
    legacy_engineering_skill_dirs,
    openspec_schema_files,
    platform_skill_files,
)
from ..onboarding.service import (
    HEK_VERSION_REL,
    IDENTITY_REL,
    OFFSET_MARKER,
    PLACEHOLDER_RE,
    POLICY_REL,
    PROJECT_FACT_FILES,
    KIT_PREFIX,
    KIT_STORAGE_CORE,
    KIT_STORAGE_PROJECT,
    _root_entry_file,
    _root_entry_template,
    detect,
    kit_fingerprint,
    kit_identity_manifest,
    legacy_active_files,
    objmarker,
    render_template,
    sha256_bytes,
    shipped_kit_assets,
    shipped_kit_manifest,
)

REPAIR_RECORD_REL = ".hek/state/repair.json"


def _finding(
    finding_id: str,
    code: str,
    severity: str,
    area: str,
    message: str,
    *,
    remedy: str | None = None,
    target: str | None = None,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "id": finding_id,
        "code": code,
        "severity": severity,
        "area": area,
        "message": message,
    }
    if remedy:
        item["remedy"] = remedy
    if target:
        item["target"] = target
    return item


def diagnose(root: Path | str) -> dict[str, Any]:
    """Read-only diagnosis with repairable/manual/informational findings and a bound repair plan."""
    root = Path(root)
    findings: list[dict[str, Any]] = []
    actions: list[Action] = []
    state = detect(root)
    status = state.get("status")
    if status == "blocked":
        for item in state.get("diagnostics", []):
            findings.append(_finding(f"blocked:{item.get('code')}", item.get("code", "project.blocked"), "manual", item.get("area", "project"), item.get("message", ""), remedy=item.get("remedy")))
        return _diagnose_result(root, findings, actions, state="blocked")
    if not (root / HEK_VERSION_REL).is_file():
        findings.append(
            _finding(
                "not-installed",
                "configuration.invalid",
                "manual",
                "onboarding",
                "project is not initialized",
                remedy="Open the project in the Desktop initialization wizard",
            )
        )
        return _diagnose_result(root, findings, actions, state="not-installed")
    installed = read_version(root / HEK_VERSION_REL)
    if installed != KIT_VERSION:
        findings.append(
            _finding(
                "version-drift",
                "kit.version-mismatch",
                "manual",
                "version",
                f"installed version {installed} differs from Core {KIT_VERSION}",
                remedy="Run the upgrade/migration wizard in Desktop",
            )
        )
    legacy = legacy_active_files(root)
    cli_info = hek_cli_info()
    if cli_info.get("legacy_shadow"):
        v2_hint = cli_info.get("v2_path") or "the HEK v2 Python CLI"
        findings.append(
            _finding(
                "legacy-hek-shadow",
                "environment.legacy-hek",
                "manual",
                "environment",
                f"`hek` on PATH resolves to legacy v{cli_info.get('version')} at {cli_info.get('path')}",
                remedy=f"Remove the legacy hek 1.0.0 shim or put HEK v2 CLI first on PATH (v2: {v2_hint})",
            )
        )
        findings.append(
            _finding(
                "legacy-active",
                "migration.required",
                "manual",
                "migration",
                f"legacy active files require one-time migration: {', '.join(legacy[:5])}",
                remedy="Run the migration wizard in Desktop",
            )
        )
    # Kit assets: new installs reference Core assets (kit_storage=core); old
    # installs may still carry project-local .hek/kit files (kit_storage=project).
    kit_identity_path = root / ".hek" / "state" / "kit-identity.json"
    shipped = shipped_kit_assets()
    shipped_manifest = shipped_kit_manifest()
    recorded_files: dict[str, str] = {}
    recorded_fingerprint: Any = None
    identity_invalid = False
    storage = KIT_STORAGE_PROJECT if (root / ".hek" / "kit").is_dir() else KIT_STORAGE_CORE
    if kit_identity_path.is_file():
        try:
            kit_identity = read_json(kit_identity_path)
            if not isinstance(kit_identity, dict):
                raise ValueError("kit-identity.json must be an object")
            files = kit_identity.get("files")
            recorded_files = dict(files) if isinstance(files, dict) else {}
            recorded_fingerprint = kit_identity.get("source_fingerprint")
            storage = str(kit_identity.get("kit_storage") or KIT_STORAGE_PROJECT)
        except (OSError, ValueError):
            identity_invalid = True
            findings.append(_finding("kit-identity-invalid", "configuration.invalid", "repairable", "kit", "kit-identity.json is invalid", remedy="Restore kit-identity from shipped assets"))
    else:
        findings.append(_finding("kit-identity-missing", "configuration.invalid", "repairable", "kit", "kit-identity.json is missing", remedy="Restore kit-identity from shipped assets"))
    drift_targets: list[str] = []
    if storage == KIT_STORAGE_CORE:
        if recorded_fingerprint != kit_fingerprint(shipped):
            drift_targets.append("source_fingerprint mismatch")
        for relative, digest in sorted(shipped_manifest.items()):
            if recorded_files.get(relative) != digest:
                drift_targets.append(relative)
    else:
        for relative, digest in sorted(recorded_files.items()):
            if relative == HEK_VERSION_REL:
                continue
            target = root / relative
            if not target.is_file() or ("sha256:" + sha256_bytes(target.read_bytes())) != digest:
                drift_targets.append(relative)
        for relative in sorted(shipped):
            if relative not in recorded_files and not (root / relative).is_file():
                drift_targets.append(relative)
    if drift_targets:
        findings.append(
            _finding(
                "control-plane-drift",
                "configuration.invalid",
                "repairable",
                "kit",
                f"{len(drift_targets)} kit file(s) missing or drifted: {', '.join(drift_targets[:5])}",
                remedy="Restore kit assets from the bundled Core",
            )
        )
        if storage != KIT_STORAGE_CORE:
            for relative in drift_targets:
                data = shipped.get(relative)
                if data is not None:
                    actions.append(
                        Action(
                            kind="sync" if (root / relative).is_file() else "create",
                            target=relative,
                            reason="restore kit asset",
                            content=data.decode("utf-8", errors="replace"),
                        )
                    )
    if not kit_identity_path.is_file() or identity_invalid or drift_targets:
        manifest_files = kit_identity_manifest()
        previous: dict[str, Any] = {}
        if (root / ".hek" / "state" / "onboarding.json").is_file():
            try:
                previous = read_json(root / ".hek" / "state" / "onboarding.json")
            except (OSError, ValueError):
                previous = {}
        kit_identity = {
            "schema_version": 1,
            "kit_version": KIT_VERSION,
            "kit_storage": storage,
            "source_fingerprint": kit_fingerprint(shipped),
            "tier": int(previous.get("tier", 2)),
            "agent": previous.get("agent"),
            "files": manifest_files,
        }
        actions.append(
            Action(
                kind="sync" if kit_identity_path.is_file() else "create",
                target=".hek/state/kit-identity.json",
                reason="restore kit identity record",
                content=json.dumps(kit_identity, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            )
        )
    # Project facts: never overwritten; missing facts route to onboarding.
    for relative in (POLICY_REL, ".hek/project/profile.yaml", IDENTITY_REL, GATES_CONFIG_REL):
        if not (root / relative).is_file():
            findings.append(
                _finding(
                    f"missing-fact:{relative}",
                    "configuration.invalid",
                    "manual",
                    "project",
                    f"project fact missing: {relative}",
                    remedy="Complete initialization in Desktop (repair never recreates project facts)",
                    target=relative,
                )
            )
    if not (root / ".hek" / "project" / "approval.yaml").is_file():
        findings.append(
            _finding(
                "approval-config-missing",
                "approval.config-missing",
                "manual",
                "approval",
                "approval.yaml is not configured",
                remedy="Configure approvers in the Desktop approval center",
                target=".hek/project/approval.yaml",
            )
        )
    # Placeholders in project facts.
    placeholder_files = list(PROJECT_FACT_FILES) + ["CLAUDE.md", "AGENTS.md", "GEMINI.md"]
    placeholders: list[str] = []
    for relative in placeholder_files:
        path = root / relative
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace")
            if PLACEHOLDER_RE.search(text):
                placeholders.append(relative)
    if placeholders:
        findings.append(
            _finding(
                "placeholders",
                "configuration.invalid",
                "manual",
                "project",
                "unfilled placeholders: " + ", ".join(placeholders),
                remedy="Fill project facts in the GUI form or use the Agent handoff prompt",
            )
        )
    # Agent-managed assets come from the unified normalization pipeline.
    agent = None
    if (root / ".hek" / "state" / "onboarding.json").is_file():
        try:
            agent = read_json(root / ".hek" / "state" / "onboarding.json").get("agent")
        except (OSError, ValueError):
            agent = None
    analysis = analyze_agents(
        root,
        [str(agent)] if isinstance(agent, str) and agent else [],
        include_root_entry=True,
        include_platform_skills=True,
        include_schema=(root / "openspec" / "config.yaml").is_file(),
        include_mcp=True,
        include_hooks=True,
        include_legacy=True,
    )
    # Root entry missing -> repairable (repair only restores missing entries, never rewrites user content).
    root_entry = _root_entry_file(agent)
    root_change = next(
        (
            item
            for item in analysis["files"]
            if item["category"] == "root_entry" and item["target"] == root_entry and item["kind"] == "create"
        ),
        None,
    )
    if not (root / root_entry).is_file():
        findings.append(
            _finding(
                "root-entry-missing",
                "configuration.invalid",
                "repairable",
                "context",
                f"root entry {root_entry} is missing",
                remedy=f"Restore {root_entry} from template",
                target=root_entry,
            )
        )
        if root_change is not None:
            content = str(root_change["content"])
        else:
            content = render_root_entry(root_entry, {"project_name": root.name}, agent=agent if isinstance(agent, str) else None)
        actions.append(Action(kind="create", target=root_entry, reason="restore root entry", content=content))
    platform_finding = next(
        (item for item in analysis["findings"] if item["category"] == "platform_skills" and item["status"] == "repairable"),
        None,
    )
    if platform_finding is not None:
        stale_only = platform_finding["code"] == "onboarding.skills-stale"
        finding_id = "platform-skills-stale" if stale_only else "platform-skills-missing"
        findings.append(
            _finding(
                finding_id,
                str(platform_finding["code"]),
                "repairable",
                "skills",
                str(platform_finding["message"]),
                remedy="Restore OpenSpec platform Skills from Core",
                target=str(platform_finding["target"]),
            )
        )
        for item in analysis["files"]:
            if item["category"] != "platform_skills":
                continue
            if platform_finding.get("agent") and item.get("agent") != platform_finding.get("agent"):
                continue
            actions.append(
                Action(
                    kind=str(item["kind"]),
                    target=str(item["target"]),
                    reason="restore agent platform Skills",
                    content=str(item["content"]),
                )
            )
    legacy_skill_dirs = list(analysis["legacy_dirs"])
    if legacy_skill_dirs:
        findings.append(
            _finding(
                "legacy-engineering-skill",
                "onboarding.legacy-skill-copy",
                "repairable",
                "skills",
                "legacy engineering Skill copies present (hosted by HEK Core via MCP): " + ", ".join(legacy_skill_dirs),
                remedy="Remove legacy engineering Skill copies; read the Skill via HEK MCP (hek_skill_read / hek://skill/engineering)",
                target=legacy_skill_dirs[0],
            )
        )
        for relative in legacy_skill_dirs:
            actions.append(
                Action(
                    kind="remove",
                    target=relative,
                    reason="remove legacy engineering Skill copy",
                )
            )
    hook_finding = next((item for item in analysis["findings"] if item["category"] == "hooks"), None)
    if hook_finding is not None:
        hook_path = str(hook_finding["target"])
        if hook_finding["status"] == "manual":
            findings.append(
                _finding(
                    "agent-hooks-invalid",
                    "onboarding.hooks-invalid",
                    "manual",
                    "hooks",
                    f"Claude Code governance hooks cannot be installed: {hook_finding['message']}",
                    remedy=f"Fix JSON in {hook_path} and rerun repair",
                    target=hook_path,
                )
            )
        else:
            findings.append(
                _finding(
                    "agent-hooks-missing",
                    "onboarding.hooks-missing",
                    "repairable",
                    "hooks",
                    f"Claude Code governance hooks missing in {hook_path}",
                    remedy="Install HEK PreToolUse/Stop governance hooks for Claude Code",
                    target=hook_path,
                )
            )
            for item in analysis["files"]:
                if item["category"] == "hooks":
                    actions.append(
                        Action(
                            kind=str(item["kind"]),
                            target=str(item["target"]),
                            reason="install Claude Code governance hooks",
                            content=str(item["content"]),
                        )
                    )
    mcp_finding = next((item for item in analysis["findings"] if item["category"] == "mcp"), None)
    if mcp_finding is not None:
        mcp_path_value = str(mcp_finding["target"])
        if mcp_finding["status"] == "manual":
            findings.append(
                _finding(
                    "agent-mcp-invalid",
                    "onboarding.mcp-invalid",
                    "manual",
                    "mcp",
                    str(mcp_finding["message"]),
                    remedy=f"Fix {mcp_path_value} and rerun repair",
                    target=mcp_path_value,
                )
            )
        else:
            findings.append(
                _finding(
                    "agent-mcp-missing",
                    "onboarding.mcp-missing",
                    "repairable",
                    "mcp",
                    f"HEK MCP server not registered in {mcp_path_value}",
                    remedy="Install/refresh HEK MCP server configuration for the agent",
                    target=mcp_path_value,
                )
            )
            for item in analysis["files"]:
                if item["category"] == "mcp":
                    actions.append(
                        Action(
                            kind=str(item["kind"]),
                            target=str(item["target"]),
                            reason="install HEK MCP server configuration",
                            content=str(item["content"]),
                        )
                    )
    schema_finding = next((item for item in analysis["findings"] if item["category"] == "openspec_schema"), None)
    if schema_finding is not None:
        findings.append(
            _finding(
                "openspec-schema-missing",
                "openspec.schema-missing",
                "repairable",
                "openspec",
                str(schema_finding["message"]),
                remedy="Restore the bundled OpenSpec schemas (harness-engineering, harness-quick)",
                target="openspec/schemas/harness-engineering",
            )
        )
        for item in analysis["files"]:
            if item["category"] == "openspec_schema":
                actions.append(
                    Action(
                        kind=str(item["kind"]),
                        target=str(item["target"]),
                        reason="restore OpenSpec harness-engineering schema",
                        content=str(item["content"]),
                    )
                )
    stale_refs = find_stale_references(root)
    if stale_refs:
        stale_files = sorted({item["file"] for item in stale_refs})
        findings.append(
            _finding(
                "legacy-references",
                "docs.legacy-references",
                "manual",
                "context",
                f"stale HEK v1 path references in {', '.join(stale_files)}",
                remedy="Run the Desktop upgrade/reinstall wizard to migrate legacy HEK v1 references",
            )
        )
    # Gates config validity.
    if (root / GATES_CONFIG_REL).is_file():
        resolved = resolve_effective(root, require_approval=False)
        if resolved["blocked"]:
            findings.append(
                _finding(
                    "gates-config-invalid",
                    "gates.config-invalid",
                    "manual",
                    "gates",
                    "; ".join(item.message for item in resolved["diagnostics"] if item.level == "blocked"),
                    remedy="Fix gates.yaml and regenerate the configuration plan",
                    target=GATES_CONFIG_REL,
                )
            )
    # Protected fitness control-plane changes without approval.
    protection = check_fitness_protection(root)
    if protection["blocked"]:
        findings.append(
            _finding(
                "fitness-change-requires-approval",
                "approval.fitness-invalid",
                "manual",
                "approval",
                protection["message"],
                remedy="Approve the protected change in the Desktop approval center",
            )
        )
        for diag in protection.get("diagnostics", []):
            if diag.get("code") == "approval.legacy-env-deprecated":
                findings.append(_finding("legacy-env-approval", diag["code"], "informational", "approval", diag["message"], remedy=diag.get("remedy")))
    if not (root / "openspec" / "config.yaml").is_file():
        findings.append(
            _finding(
                "openspec-config-missing",
                "openspec.missing",
                "informational",
                "openspec",
                "openspec/config.yaml is missing",
                remedy="Run OpenSpec initialization through Desktop when lifecycle commands are needed",
            )
        )
    if not findings:
        findings.append(_finding("healthy", "ok", "informational", "project", "no findings; project is healthy"))
    return _diagnose_result(root, findings, actions, state=state.get("state", "current"))


def _diagnose_result(root: Path, findings: list[dict[str, Any]], actions: list[Action], *, state: str) -> dict[str, Any]:
    result: dict[str, Any] = {
        "state": state,
        "findings": findings,
        "repairable": [item for item in findings if item["severity"] == "repairable"],
        "manual": [item for item in findings if item["severity"] == "manual"],
        "informational": [item for item in findings if item["severity"] == "informational"],
        "repairs": [action.to_dict() for action in actions],
        "plan_id": None,
        "plan": None,
    }
    if actions:
        plan = Plan(project_root=str(root), status="preview", actions=actions)
        plan.warnings = [{"code": item["code"], "level": "info", "area": item["area"], "message": item["message"]} for item in findings if item["severity"] == "informational"]
        plan.plan_id = bind_plan(plan, root)
        save_plan(root, plan, operation="repair.apply", extra={"findings": findings})
        result["plan_id"] = plan.plan_id
        result["plan"] = plan.to_dict()
    return result


def apply_repair(root: Path | str, plan_id: str) -> dict[str, Any]:
    """Apply repairs item by item; a single failure never rolls back successful items."""
    root = Path(root)
    record = load_plan_record(root, plan_id)
    if record is None or not isinstance(record.get("plan"), dict):
        return {"status": "error", "exit_code": 2, "error_code": "operation.not-found", "errors": [f"plan not found: {plan_id}"], "results": []}
    plan = Plan.from_dict(record["plan"])
    try:
        with operation_lock(root):
            if not verify_plan_id(root, plan.to_dict(), plan_id):
                return {
                    "status": "plan-changed",
                    "exit_code": 2,
                    "error_code": "plan.changed",
                    "errors": ["targets changed after repair preview; regenerate the plan"],
                    "results": [],
                    "plan_id": plan_id,
                }
            targets = action_targets(plan.actions)
            backup = None
            if targets:
                try:
                    backup = create_backup(root, list(targets.keys()), operation="repair.apply", plan_id=plan_id)
                except (OSError, PathSafetyError) as exc:
                    return {"status": "error", "exit_code": 2, "error_code": "operation.error", "errors": [f"backup failed: {exc}"], "results": []}
            results: list[dict[str, Any]] = []
            failures = 0
            for action in plan.actions:
                try:
                    ensure_safe_target(root, root / action.target)
                    _execute_action(action, root)
                    results.append({"kind": action.kind, "target": action.target, "status": "ok", "reason": action.reason})
                except Exception as exc:  # noqa: BLE001 - per-item isolation
                    failures += 1
                    results.append({"kind": action.kind, "target": action.target, "status": "failed", "error": str(exc), "reason": action.reason})
            residual = diagnose(root)
            record_payload = {
                "schema_version": 1,
                "applied_at": utc_now(),
                "plan_id": plan_id,
                "status": "ok" if failures == 0 else "partially-applied",
                "results": results,
                "errors": [item["error"] for item in results if item["status"] == "failed"],
                "backup_id": backup["id"] if backup else None,
                "residual_findings": residual["findings"],
            }
            write_json(root / REPAIR_RECORD_REL, record_payload)
            delete_plan(root, plan_id)
            return {
                "status": "ok" if failures == 0 else "partially-applied",
                "exit_code": 0,
                "error_code": None,
                "errors": record_payload["errors"],
                "results": results,
                "plan_id": plan_id,
                "backup_id": record_payload["backup_id"],
                "receipt_path": REPAIR_RECORD_REL,
                "verification": {
                    "ok": not residual["repairable"],
                    "findings": residual["findings"],
                },
            }
    except OSError as exc:
        conflict = "another HEK write" in str(exc)
        return {
            "status": "conflict" if conflict else "error",
            "exit_code": 2,
            "error_code": "operation.conflict" if conflict else "operation.error",
            "errors": [str(exc)],
            "results": [],
        }


__all__ = ["REPAIR_RECORD_REL", "apply_repair", "diagnose"]
