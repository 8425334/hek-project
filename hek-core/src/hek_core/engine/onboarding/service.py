"""Onboarding engine (internal API only; initialization is Desktop GUI-only).

Covers read-only detection, plan generation, transactional apply, and
deterministic post-install checks for fresh/partial/legacy/current/relayout
states.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from ... import KIT_VERSION
from ...adapters.agents.registry import find_agent
from ...adapters.openspec import OpenSpecAdapter
from ...adapters.storage.jsonio import read_json
from ...config import assets_root
from ...contracts import validate
from ...contracts.legacy import LegacyReadError, read_identity, upgrade_identity_v1
from ...kernel.apply import bind_plan
from ...kernel.diagnostics import BLOCKED, Diagnostic
from ...kernel.git import GitError, is_git_repo, run_git
from ...kernel.operation import Action, Plan
from ...kernel.paths import PathSafetyError, normalize_posix
from ...kernel.plan_store import apply_stored_plan, save_plan
from ...kernel.versioning import compare_versions, parse_version, read_version
from ...kernel.yaml import YamlError, dump_yaml, parse_yaml
from ..agent_management.service import (
    analyze_agents,
    find_root_entry_template,
    render_root_entry,
    root_entry_file_for,
)
from ..gates.catalog import detect_stacks
from ..events import emit_event
from ..gates.config import resolve_effective
from ..version_snapshot import (
    UPGRADE_SNAPSHOT_REL,
    VERSION_SNAPSHOT_REL,
    build_snapshot,
    build_upgrade_snapshot,
    describe_upgrade_snapshot,
    load_upgrade_snapshot,
    snapshot_json,
    upgrade_snapshot_json,
)
from .agent_hooks import desired_claude_hook_settings, inspect_claude_hooks
from .agent_mcp import desired_agent_mcp_settings, inspect_agent_mcp
from .agent_state import AGENT_STATE_REL, STATES, TRANSITIONS, inspect_state
from .engineering_skill import ENGINEERING_SKILL_URI, inspect_engineering_skill
from .guide import ensure_guide
from .inspect import HEK_VERSION_REL, IDENTITY_REL, POLICY_REL, inspect_project
from .legacy_refs import find_stale_references, migrate_references
from .platform_skills import (
    OPENSPEC_SCHEMA_NAME,
    inspect_openspec_schema,
    inspect_platform_skills,
    legacy_engineering_skill_dirs,
    managed_skill_manifest,
    openspec_schema_files,
    platform_skill_files,
)

PLACEHOLDER_RE = re.compile(r"\{\{[a-zA-Z0-9_]+\}\}")
OFFSET_MARKER = "managed by HEK"
PROJECT_FACT_FILES = (
    ".hek/project/agent-policy.yaml",
    ".hek/project/profile.yaml",
    ".hek/project/identity.yaml",
    ".hek/project/gates.yaml",
    ".hek/project/approval.yaml",
    ".hek/context/ai.json",
    "openspec/config.yaml",
)
ROOT_ENTRY_FILES = ("CLAUDE.md", "AGENTS.md", "GEMINI.md")


class OnboardingError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def collect_kit_assets() -> dict[str, bytes]:
    """Map ``.hek/kit/<rel>`` destinations to shipped asset bytes."""
    root = assets_root()
    result: dict[str, bytes] = {}
    for tree in ("core", "engineering", "templates", "gates", "migrations"):
        base = root / tree
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            if "__pycache__" in path.parts:
                continue
            relative = path.relative_to(root).as_posix()
            result[f".hek/kit/{relative}"] = path.read_bytes()
    return result


KIT_STORAGE_CORE = "core"
KIT_STORAGE_PROJECT = "project"
KIT_PREFIX = ".hek/kit/"
SYNTHETIC_KIT_README = "# HEK Kit\n\nManaged by HEK Core. Do not edit; changes are detected as drift.\n"


def shipped_kit_assets() -> dict[str, bytes]:
    """Official kit assets served from the Core install path (incl. synthetic README)."""
    files = collect_kit_assets()
    files[".hek/kit/README.md"] = SYNTHETIC_KIT_README.encode("utf-8")
    return files


def shipped_kit_manifest() -> dict[str, str]:
    return {
        dest: "sha256:" + sha256_bytes(data)
        for dest, data in shipped_kit_assets().items()
    }


def kit_identity_manifest() -> dict[str, str]:
    manifest = shipped_kit_manifest()
    manifest[HEK_VERSION_REL] = "sha256:" + sha256_bytes((KIT_VERSION + "\n").encode("utf-8"))
    return manifest


def kit_fingerprint(files: dict[str, bytes]) -> str:
    payload = sorted((path, sha256_bytes(data)) for path, data in files.items())
    return hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode("utf-8")).hexdigest()


def render_template(relative: str, values: dict[str, Any]) -> str:
    path = assets_root() / "templates" / relative
    text = path.read_text(encoding="utf-8")
    for key, value in values.items():
        if isinstance(value, str):
            replacement = value
        else:
            replacement = json.dumps(value, ensure_ascii=False)
        text = text.replace("{{" + key + "}}", replacement)
    return text


def _normalize_unit_id(value: str) -> str:
    cleaned = re.sub(r"[^a-z0-9-]+", "-", value.strip().lower()).strip("-")
    if not cleaned:
        cleaned = "unit"
    if len(cleaned) < 2:
        cleaned = cleaned + "1"
    return cleaned[:64]


def _normalize_workspace_id(value: str | None) -> str:
    if not value:
        return "workspace"
    cleaned = re.sub(r"[^a-z0-9-]+", "-", value.strip().lower()).strip("-")
    if not cleaned:
        return "workspace"
    if len(cleaned) < 2:
        cleaned = cleaned + "1"
    return cleaned[:64]


def _legacy_active_files(root: Path) -> list[str]:
    found: list[str] = []
    for relative in (
        ".hek/project/identity.yaml",
        ".hek/fitness/scripts/fitness.py",
    ):
        path = root / relative
        if not path.is_file():
            continue
        if relative.endswith("identity.yaml"):
            try:
                data = parse_yaml(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("schema_version") == 1:
                    found.append(relative)
            except (OSError, YamlError):
                found.append(relative)
        else:
            found.append(relative)
    rules_dir = root / ".hek" / "fitness" / "rules"
    if rules_dir.is_dir():
        for path in sorted(rules_dir.glob("*.md")):
            found.append(path.relative_to(root).as_posix())
    changes = root / "openspec" / "changes"
    if changes.is_dir():
        for change in sorted(changes.iterdir()):
            if not change.is_dir() or change.name == "archive":
                continue
            for name in ("governance.json", "approval.json"):
                path = change / name
                if not path.is_file():
                    continue
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(data, dict) and data.get("schema_version") == 1:
                    found.append(path.relative_to(root).as_posix())
    return found


def legacy_active_files(root: Path) -> list[str]:
    return _legacy_active_files(Path(root))


def migration_required(root: Path) -> Diagnostic | None:
    root = Path(root)
    files = _legacy_active_files(root)
    installed = read_version(root / HEK_VERSION_REL)
    legacy_major = False
    if installed:
        try:
            legacy_major = compare_versions(parse_version(installed), parse_version("2.0.0")) < 0 and parse_version(installed).major < parse_version(KIT_VERSION).major
        except ValueError:
            legacy_major = False
    if files or legacy_major:
        detail = f" ({len(files)} active legacy file(s))" if files else f" (installed {installed})"
        return Diagnostic(
            "migration.required",
            BLOCKED,
            f"one-time migration required{detail}",
            area="migration",
            remedy="Open the project in Desktop and run the migration wizard",
        )
    return None


def detect(root: Path | str) -> dict[str, Any]:
    """Read-only project state classification and recommended action."""
    root = Path(root).resolve()
    inspection = inspect_project(root)
    data = inspection.to_dict()
    diagnostics = [item.to_dict() for item in inspection.diagnostics]
    state = inspection.status
    installed = inspection.installed_version
    if inspection.status != "blocked":
        root = Path(inspection.project_root)
        legacy_files = _legacy_active_files(root)
        # An uninstalled project may keep leftover project facts, including a
        # v1 identity written by older tooling.  That is recoverable during
        # onboarding (identity gets upgraded in the plan) rather than a full
        # legacy migration.
        recoverable_identity = (
            installed is None
            and legacy_files == [IDENTITY_REL]
            and not (root / HEK_VERSION_REL).is_file()
        )
        if (root / "docs" / "methodology").is_dir() and not (root / HEK_VERSION_REL).is_file():
            state = "relayout"
        elif legacy_files and not recoverable_identity:
            state = "legacy"
        elif installed is not None:
            try:
                parsed_installed = parse_version(installed)
                parsed_kit = parse_version(KIT_VERSION)
                relation = compare_versions(parsed_installed, parsed_kit)
                if relation < 0 and parsed_installed.major < parsed_kit.major:
                    state = "legacy"
                elif relation < 0:
                    state = "upgrade"
                elif relation > 0:
                    state = "downgrade"
                else:
                    state = "current"
            except ValueError:
                state = "invalid"
        elif any((root / marker).exists() for marker in (POLICY_REL, IDENTITY_REL, ".hek/state/onboarding.json")):
            state = "partial"
        else:
            state = "fresh"
        recursion_guard = _legacy_active_files(root)
        if recursion_guard and not recoverable_identity and state not in ("legacy", "relayout"):
            state = "legacy"
    stacks = detect_stacks(root) if root.is_dir() else {"detected": [], "evidence": [], "domains": {}}
    adapter = OpenSpecAdapter()
    prerequisites = {
        "git": {"available": is_git_repo(root) if root.is_dir() else False},
        "node": adapter.probe_node().to_dict(),
        "openspec": adapter.probe_openspec().to_dict(),
    }
    recommended = []
    if state == "fresh":
        recommended = ["initialize"]
    elif state == "partial":
        recommended = ["repair", "complete-initialization"]
    elif state == "legacy":
        recommended = ["migrate"]
    elif state == "relayout":
        recommended = ["migrate-layout"]
    elif state == "upgrade":
        recommended = ["upgrade"]
    elif state == "downgrade":
        recommended = ["update-desktop"]
    elif state == "current":
        recommended = ["inspect", "configure-gates", "check"]
    return {
        **data,
        "state": state,
        "status": "blocked" if inspection.status == "blocked" else state,
        "diagnostics": diagnostics,
        "legacy_files": _legacy_active_files(root) if root.is_dir() else [],
        "stacks": stacks,
        "prerequisites": prerequisites,
        "recommended_actions": recommended,
        "kit_version": KIT_VERSION,
    }


def _root_entry_file(agent: str | None) -> str:
    return root_entry_file_for(agent)


def _root_entry_template(root_file: str, agent: str | None = None) -> str:
    return find_root_entry_template(root_file, agent)


def _serialize_list(items: list[str]) -> str:
    return "[" + ", ".join(json.dumps(item, ensure_ascii=False) for item in items) + "]"


def _yaml_flow(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _build_facts(root: Path, params: dict[str, Any], agent: str | None) -> tuple[dict[str, str], list[str]]:
    project_facts = dict(params.get("project_facts") or {})
    missing: list[str] = []
    project_name = project_facts.get("name") or params.get("project_name") or "{{project_name}}"
    owner = project_facts.get("owner") or params.get("owner") or "{{owner}}"
    commands = project_facts.get("commands")
    if not isinstance(commands, dict) or not commands:
        commands = {"fast_test": "{{fast_test}}", "test": "{{test}}", "build": "{{build}}", "fitness": "hek gates run"}
    stack = project_facts.get("stack") or [item["stack"] for item in detect_stacks(root).get("detected", [])]
    tier = int(params.get("tier", 2))
    readable = list(project_facts.get("readable_paths", ["."]))
    writable = list(project_facts.get("writable_paths", ["."]))
    denied = list(project_facts.get("denied_paths", [".env*", "secrets/**"]))
    values = {
        "project_name": project_name,
        "owner": owner,
        "agent": agent or "none",
        "tier": str(tier),
        "readable_paths": _serialize_list(readable),
        "writable_paths": _serialize_list(writable),
        "denied_paths": _serialize_list(denied),
        "commands": json.dumps(commands, ensure_ascii=False),
        "stack": _serialize_list(stack if isinstance(stack, list) else [str(stack)]),
    }
    if "{{" in json.dumps(values):
        missing.append("project_facts")
    return values, missing


def _generate_gates_config(root: Path, params: dict[str, Any]) -> dict[str, Any]:
    detected_domains = detect_stacks(root).get("domains", {})
    explicit = params.get("gates_config")
    if explicit is not None:
        return dict(explicit)
    preset_name = params.get("gates_preset") or params.get("preset") or "standard"
    overrides = params.get("gates_overrides") or {}
    config = {
        "schema_version": 1,
        "domains": detected_domains,
        "auto_detect": True,
        "preset": preset_name,
        "gates": dict(overrides),
    }
    return config


def build_plan(
    root: Path | str,
    params: dict[str, Any] | None = None,
    *,
    mode: str = "onboarding",
) -> tuple[Plan, list[Diagnostic]]:
    """Build a bound onboarding/upgrade/reinstall plan without writing anything."""
    if mode not in ("onboarding", "upgrade", "reinstall"):
        raise OnboardingError("onboarding.mode-invalid", f"unknown onboarding plan mode: {mode}")
    params = dict(params or {})
    root = Path(root).resolve()
    diagnostics: list[Diagnostic] = []
    plan = Plan(project_root=str(root), status="preview", tier=int(params.get("tier", 2)), agent=params.get("agent"))
    if not root.is_dir():
        diagnostics.append(Diagnostic("project.root-missing", BLOCKED, f"project directory does not exist: {root}", area="project"))
        plan.status = "blocked"
        plan.blocked = True
        plan.errors = [diagnostics[-1].message]
        return plan, diagnostics
    try:
        if not is_git_repo(root):
            raise GitError("not a git repository")
        top = run_git(root, "rev-parse", "--show-toplevel").stdout.strip()
        if Path(top).resolve() != root:
            diagnostics.append(
                Diagnostic("project.not-git-repo", BLOCKED, f"target must be a Git repository root: {root}", area="project", remedy="Select the repository root")
            )
    except GitError:
        diagnostics.append(
            Diagnostic("project.not-git-repo", BLOCKED, f"not a Git repository: {root}", area="project", remedy="Select a Git repository root or run git init")
        )
    if diagnostics:
        plan.status = "blocked"
        plan.blocked = True
        plan.errors = [item.message for item in diagnostics]
        return plan, diagnostics
    state = detect(root)["state"]
    installed_version = (
        read_version(root / HEK_VERSION_REL)
        if (root / HEK_VERSION_REL).is_file()
        else None
    )
    if mode in ("upgrade", "reinstall"):
        if installed_version is None:
            diagnostics.append(
                Diagnostic(
                    "upgrade.not-installed",
                    BLOCKED,
                    "HEK is not installed in this project; complete onboarding first",
                    area="upgrade",
                    remedy="Run onboarding in HEK Desktop",
                )
            )
            plan.status = "blocked"
            plan.blocked = True
            plan.errors = [diagnostics[-1].message]
            return plan, diagnostics
        if mode == "upgrade" and state != "upgrade":
            diagnostics.append(
                Diagnostic(
                    "upgrade.not-required",
                    BLOCKED,
                    f"project is already at Core version {KIT_VERSION}; use reinstall instead",
                    area="upgrade",
                    remedy="Use reinstall to reapply the current version",
                )
            )
            plan.status = "blocked"
            plan.blocked = True
            plan.errors = [diagnostics[-1].message]
            return plan, diagnostics
    if state in ("downgrade", "invalid"):
        diagnostics.append(
            Diagnostic("kit.version-mismatch", BLOCKED, f"installed version {read_version(root / HEK_VERSION_REL)} is newer than Core {KIT_VERSION}", area="version", remedy="Upgrade HEK Desktop")
        )
        plan.status = "blocked"
        plan.blocked = True
        plan.errors = [diagnostics[-1].message]
        return plan, diagnostics
    if state == "legacy":
        diagnostics.append(
            Diagnostic("migration.required", BLOCKED, "project uses legacy active formats", area="migration", remedy="Run the migration wizard")
        )
        plan.status = "blocked"
        plan.blocked = True
        plan.errors = [diagnostics[-1].message]
        return plan, diagnostics
    if state == "relayout":
        diagnostics.append(
            Diagnostic("migration.required", BLOCKED, "legacy pre-0.6 layout detected", area="migration", remedy="Run the migration wizard to relayout")
        )
        plan.status = "blocked"
        plan.blocked = True
        plan.errors = [diagnostics[-1].message]
        return plan, diagnostics
    if state == "current" and mode == "onboarding":
        plan.warnings.append({"code": "onboarding.noop", "level": "info", "area": "onboarding", "message": "project is already current"})
        plan.plan_id = bind_plan(plan, root, targets={})
        return plan, diagnostics
    agent = params.get("agent")
    root_file = str(params.get("root_entry") or _root_entry_file(agent))
    identity_existing = root / IDENTITY_REL
    unit_id = _normalize_unit_id(str(params.get("unit_id") or root.name))
    workspace_id = _normalize_workspace_id(params.get("workspace_id"))
    primary = bool(params.get("primary", True))
    detected = detect_stacks(root)
    unit_kind = params.get("unit_kind") or (detected["detected"][0]["domain"] if detected["detected"] else "library")
    if unit_kind not in ("backend", "frontend", "mobile", "library", "docs", "infra"):
        unit_kind = "library"
    # Upgrade a leftover v1 identity (for example from an uninstalled project)
    # to v2 and link it to the selected workspace during onboarding.
    identity_upgrade_content: str | None = None
    if identity_existing.is_file() and not (root / HEK_VERSION_REL).is_file():
        try:
            raw_identity = parse_yaml(identity_existing.read_text(encoding="utf-8"))
        except (OSError, YamlError):
            raw_identity = None
        if isinstance(raw_identity, dict) and raw_identity.get("schema_version") == 1:
            try:
                upgraded_identity = upgrade_identity_v1(raw_identity, primary=primary)
                upgraded_identity["workspaces"] = [
                    {"workspace_id": workspace_id, "primary": primary}
                ]
                if not validate("identity.v2", upgraded_identity):
                    identity_upgrade_content = dump_yaml(upgraded_identity)
            except LegacyReadError:
                identity_upgrade_content = None
    values, _missing = _build_facts(root, params, agent)
    actions: list[Action] = []
    preserved: list[str] = []
    gate_config = _generate_gates_config(root, params)
    from ..gates.config import validate_config

    gate_errors = validate_config(gate_config)
    if gate_errors:
        for message in gate_errors:
            diagnostics.append(Diagnostic("gates.config-invalid", BLOCKED, message, area="gates"))
        plan.status = "blocked"
        plan.blocked = True
        plan.errors = gate_errors
        return plan, diagnostics
    shipped = shipped_kit_assets()
    file_contents: dict[str, str] = {}
    file_contents[".hek/project/identity.yaml"] = render_template(
        "project/identity.yaml.tmpl",
        {"unit_id": unit_id, "unit_kind": unit_kind, "workspace_id": workspace_id, "primary": "true" if primary else "false"},
    )
    file_contents[POLICY_REL] = render_template("project/agent-policy.yaml.tmpl", values)
    file_contents[".hek/project/profile.yaml"] = render_template("project/profile.yaml.tmpl", values)
    file_contents[".hek/project/gates.yaml"] = dump_yaml(gate_config)
    if params.get("approval_config"):
        file_contents[".hek/project/approval.yaml"] = dump_yaml(params["approval_config"])
    elif params.get("approvers"):
        file_contents[".hek/project/approval.yaml"] = render_template(
            "project/approval.yaml.tmpl", {"approvers": json.dumps(params["approvers"], ensure_ascii=False)}
        )
    file_contents[".hek/context/ai.json"] = json.dumps(
        {
            "schema_version": 1,
            "project": values["project_name"],
            "context_root": ".hek/context",
            "budget": {"max_input_bytes": 262144},
            "entries": [
                {"path": ".hek/context/AI.md", "role": "index"},
                {"path": POLICY_REL, "role": "policy"},
                {"path": ".hek/project/profile.yaml", "role": "profile"},
            ],
        },
        ensure_ascii=False,
        indent=2,
    ) + "\n"
    file_contents[".hek/context/AI.md"] = (
        "# {{project_name}} — AI Context Index\n\n"
        + objmarker()
        + "\n\n- Project facts: `.hek/project/agent-policy.yaml`, `profile.yaml`, `identity.yaml`, `gates.yaml`\n"
        "- Gates: call HEK MCP tool `hek_gates_run` (stage: review, tier: normal)\n"
        "- Check: call HEK MCP tool `hek_project_check`\n"
    )
    if not (root / "openspec" / "config.yaml").is_file():
        file_contents["openspec/config.yaml"] = (
            f"# OpenSpec workspace config\n{objmarker()}\nschema: harness-engineering\n"
        )
    if not (root / ".gitignore").is_file():
        file_contents[".gitignore"] = ""
    entry_existing = root / root_file
    template_values = {"project_name": values["project_name"]}
    entry_content = render_root_entry(root_file, template_values, agent=agent, marker=objmarker())
    root_entry_templates: dict[str, str] = {}
    for candidate in ROOT_ENTRY_FILES:
        if not (root / candidate).is_file():
            continue
        if candidate == root_file:
            root_entry_templates[candidate] = entry_content
        else:
            root_entry_templates[candidate] = render_root_entry(candidate, template_values, agent=agent, marker=objmarker())
    migrated_contents = migrate_references(root, root_entry_templates=root_entry_templates)
    migrated_paths = set(migrated_contents)
    for relative, content in migrated_contents.items():
        file_contents[relative] = content
    if not entry_existing.exists():
        file_contents[root_file] = entry_content
    elif OFFSET_MARKER in entry_existing.read_text(encoding="utf-8", errors="replace"):
        file_contents[root_file] = entry_content
    elif root_file in migrated_paths:
        file_contents[root_file] = migrated_contents[root_file]
    else:
        preserved.append(root_file)
    agent_analysis = analyze_agents(
        root,
        [agent] if agent else [],
        template_values=template_values,
        marker=objmarker(),
        include_root_entry=False,
        include_platform_skills=True,
        include_schema=True,
        include_mcp=True,
        include_hooks=True,
        include_legacy=True,
    )
    platform_files: dict[str, bytes] = {}
    schema_files: dict[str, bytes] = {}
    hook_files: dict[str, bytes] = {}
    mcp_files: dict[str, bytes] = {}
    for change in agent_analysis["files"]:
        category = change["category"]
        target = str(change["target"])
        data = str(change["content"]).encode("utf-8")
        if category == "platform_skills":
            platform_files[target] = data
        elif category == "openspec_schema":
            schema_files[target] = data
        elif category == "hooks":
            hook_files[target] = data
        elif category == "mcp":
            mcp_files[target] = data
    for finding in agent_analysis["findings"]:
        if finding.get("status") != "manual":
            continue
        if finding.get("category") in ("hooks", "mcp"):
            plan.warnings.append(
                {
                    "code": str(finding.get("code") or "onboarding.mcp-invalid"),
                    "level": "warning",
                    "area": "onboarding",
                    "message": str(finding.get("message") or ""),
                }
            )
    # Kit assets stay in the Core install path; the project records only the
    # logical manifest/fingerprint for drift checks and receipt-driven uninstall.
    manifest_files = kit_identity_manifest()
    fingerprint = kit_fingerprint(shipped)
    state_files = {
        ".hek/state/kit-identity.json": json.dumps(
            {
                "schema_version": 1,
                "kit_version": KIT_VERSION,
                "kit_storage": KIT_STORAGE_CORE,
                "source_fingerprint": fingerprint,
                "tier": int(params.get("tier", 2)),
                "agent": agent,
                "files": manifest_files,
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        ".hek/state/onboarding.json": json.dumps(
            {
                "schema_version": 1,
                "state": "installed",
                "kit_version": KIT_VERSION,
                "tier": int(params.get("tier", 2)),
                "agent": agent,
                "unit_id": unit_id,
                "workspace_id": workspace_id,
                "fingerprint": fingerprint,
                "root_entry": root_file,
                "files": sorted(manifest_files),
                "managed_files": managed_skill_manifest(agent),
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        HEK_VERSION_REL: KIT_VERSION + "\n",
        VERSION_SNAPSHOT_REL: snapshot_json(build_snapshot()),
    }
    if mode in ("upgrade", "reinstall"):
        upgrade_snapshot = build_upgrade_snapshot(
            root,
            installed_version or "",
            KIT_VERSION,
            mode=mode,
        )
        state_files[UPGRADE_SNAPSHOT_REL] = upgrade_snapshot_json(upgrade_snapshot)
    desired: dict[str, bytes] = {}
    for relative, text in file_contents.items():
        desired[relative] = text.encode("utf-8")
    for relative, data in {**schema_files, **platform_files, **hook_files, **mcp_files}.items():
        desired[relative] = data
    for relative, text in state_files.items():
        desired[relative] = text.encode("utf-8")
    managed_skill_paths = set(platform_files) | set(schema_files)
    managed_hook_paths = set(hook_files)
    managed_mcp_paths = set(mcp_files)
    for relative in sorted(desired):
        try:
            normalized = normalize_posix(relative)
        except PathSafetyError:
            continue
        target = root / normalized
        payload = desired[relative].decode("utf-8", errors="replace")
        if target.exists():
            existing_bytes = target.read_bytes()
            if existing_bytes == desired[relative]:
                continue
            if normalized.startswith(".hek/kit/"):
                actions.append(Action(kind="sync", target=normalized, reason="kit asset drift", content=payload))
                continue
            if normalized in migrated_paths:
                actions.append(
                    Action(
                        kind="sync",
                        target=normalized,
                        reason="migrate legacy HEK v1 references",
                        content=payload,
                    )
                )
                continue
            if normalized in managed_skill_paths:
                actions.append(
                    Action(
                        kind="sync",
                        target=normalized,
                        reason="sync agent platform Skills / OpenSpec schema",
                        content=payload,
                    )
                )
                continue
            if normalized in managed_hook_paths:
                actions.append(
                    Action(
                        kind="sync",
                        target=normalized,
                        reason="sync Claude Code governance hooks",
                        content=payload,
                    )
                )
                continue
            if normalized in managed_mcp_paths:
                actions.append(
                    Action(
                        kind="sync",
                        target=normalized,
                        reason="install HEK MCP server configuration",
                        content=payload,
                    )
                )
                continue
            if normalized == IDENTITY_REL and identity_upgrade_content is not None:
                actions.append(
                    Action(
                        kind="sync",
                        target=normalized,
                        reason="upgrade legacy identity v1 -> v2",
                        content=identity_upgrade_content,
                    )
                )
                continue
            if mode in ("upgrade", "reinstall") and normalized in (
                HEK_VERSION_REL,
                ".hek/state/kit-identity.json",
                ".hek/state/onboarding.json",
                VERSION_SNAPSHOT_REL,
                UPGRADE_SNAPSHOT_REL,
            ):
                actions.append(
                    Action(
                        kind="sync",
                        target=normalized,
                        reason="HEK installation state refresh",
                        content=payload,
                    )
                )
                continue
            if mode in ("upgrade", "reinstall") and normalized == root_file:
                actions.append(
                    Action(
                        kind="sync",
                        target=normalized,
                        reason="HEK managed root entry refresh",
                        content=payload,
                    )
                )
                continue
            preserved.append(normalized)
            continue
        create_reason = (
            "install HEK MCP server configuration"
            if normalized in managed_mcp_paths
            else "onboarding installed asset"
        )
        actions.append(Action(kind="create", target=normalized, reason=create_reason, content=payload))
    for removal in agent_analysis["removes"]:
        actions.append(
            Action(
                kind="remove",
                target=str(removal["target"]),
                reason=str(removal.get("reason") or "remove legacy engineering Skill copy (hosted by HEK Core via MCP)"),
            )
        )
    if state == "partial":
        plan.warnings.append({"code": "onboarding.partial", "level": "info", "area": "onboarding", "message": "partial installation detected; existing files are preserved"})
    adapter = OpenSpecAdapter()
    node = adapter.probe_node()
    openspec = adapter.probe_openspec()
    if not node.available:
        plan.warnings.append({"code": node.code or "node.missing", "level": "warning", "area": "environment", "message": node.reason or "node missing"})
    if not openspec.available:
        plan.warnings.append({"code": openspec.code or "openspec.missing", "level": "warning", "area": "environment", "message": openspec.reason or "openspec missing"})
    plan.actions = actions
    plan.warnings.append(
        {
            "code": "onboarding.preserved",
            "level": "info",
            "area": "onboarding",
            "message": "project facts preserved: " + (", ".join(sorted(set(preserved))) or "none"),
        }
    )
    plan.plan_id = bind_plan(plan, root)
    plan_params = dict(params)
    plan_params["_root_entry"] = root_file
    plan_params["_unit_id"] = unit_id
    return plan, diagnostics


def objmarker() -> str:
    return "<!-- HEK: managed by HEK; keep project facts in .hek/project -->"


_INSTALL_OPERATIONS = {
    "onboarding": "onboarding.apply",
    "upgrade": "onboarding.upgrade",
    "reinstall": "onboarding.reinstall",
}


def _existing_install_params(root: Path) -> dict[str, Any]:
    """Recover install parameters from existing project metadata for upgrade/reinstall."""
    root = Path(root)
    meta: dict[str, Any] = {}
    onboarding_path = root / ".hek" / "state" / "onboarding.json"
    if onboarding_path.is_file():
        try:
            loaded = read_json(onboarding_path)
            if isinstance(loaded, dict):
                meta = loaded
        except (OSError, ValueError):
            meta = {}
    unit_id = meta.get("unit_id")
    workspace_id = meta.get("workspace_id")
    unit_kind = None
    identity_path = root / IDENTITY_REL
    if identity_path.is_file():
        try:
            identity = parse_yaml(identity_path.read_text(encoding="utf-8"))
        except (OSError, YamlError):
            identity = None
        if isinstance(identity, dict):
            if identity.get("schema_version") == 2:
                unit_id = unit_id or identity.get("unit_id")
                unit_kind = unit_kind or identity.get("unit_kind")
                workspaces = identity.get("workspaces")
                if isinstance(workspaces, list):
                    for entry in workspaces:
                        if isinstance(entry, dict) and entry.get("workspace_id"):
                            if workspace_id is None or entry.get("primary"):
                                workspace_id = entry.get("workspace_id")
                            if entry.get("primary"):
                                break
    params: dict[str, Any] = {
        "agent": meta.get("agent"),
        "tier": int(meta.get("tier") or 2),
        "unit_id": unit_id or _normalize_unit_id(root.name),
        "workspace_id": workspace_id or "workspace",
        "primary": True,
    }
    if unit_kind:
        params["unit_kind"] = unit_kind
    if meta.get("root_entry"):
        params["root_entry"] = meta.get("root_entry")
    facts: dict[str, Any] = {}
    for relative in (POLICY_REL, ".hek/project/profile.yaml"):
        fact_path = root / relative
        if not fact_path.is_file():
            continue
        try:
            fact_data = parse_yaml(fact_path.read_text(encoding="utf-8"))
        except (OSError, YamlError):
            continue
        if not isinstance(fact_data, dict):
            continue
        project_block = fact_data.get("project") if isinstance(fact_data.get("project"), dict) else {}
        name = fact_data.get("project_name") or fact_data.get("name") or project_block.get("name")
        owner = fact_data.get("owner") or project_block.get("owner")
        commands = fact_data.get("commands")
        stack = fact_data.get("stack") or project_block.get("stack")
        for key in ("readable_paths", "writable_paths", "denied_paths"):
            value = fact_data.get(key) or project_block.get(key)
            if isinstance(value, list) and value:
                facts[key] = value
        if isinstance(name, str) and name.strip() and "{{" not in name:
            facts.setdefault("name", name.strip())
        if isinstance(owner, str) and owner.strip() and "{{" not in owner:
            facts.setdefault("owner", owner.strip())
        if isinstance(commands, dict) and commands:
            if not any("{{" in str(value) for value in commands.values()):
                facts.setdefault("commands", commands)
        if isinstance(stack, list) and stack:
            facts.setdefault("stack", stack)
    if facts:
        params["project_facts"] = facts
    return params


def _plan_install(
    root: Path | str,
    params: dict[str, Any] | None,
    *,
    mode: str,
) -> dict[str, Any]:
    root = Path(root)
    effective = dict(params or {})
    if mode in ("upgrade", "reinstall"):
        base = _existing_install_params(root)
        base.update({key: value for key, value in effective.items() if value is not None})
        effective = base
    plan, diagnostics = build_plan(root, effective, mode=mode)
    data = plan.to_dict()
    installed_version = (
        read_version(root / HEK_VERSION_REL)
        if (root / HEK_VERSION_REL).is_file()
        else None
    )
    if plan.blocked:
        return {
            "status": "blocked",
            "exit_code": 2,
            "blocked": True,
            "mode": mode,
            "plan_id": plan.plan_id,
            "plan": data,
            "diagnostics": [item.to_dict() for item in diagnostics],
            "errors": list(plan.errors),
            "installed_version": installed_version,
            "kit_version": KIT_VERSION,
            "agent": effective.get("agent"),
        }
    operation = _INSTALL_OPERATIONS[mode]
    save_plan(
        Path(plan.project_root),
        plan,
        operation=operation,
        extra={"params": effective, "mode": mode},
    )
    stored = dict(effective)
    stored["_operation"] = operation
    stored["_mode"] = mode
    _save_plan_params(Path(plan.project_root), str(plan.plan_id), stored)
    return {
        "status": "preview",
        "exit_code": 0,
        "blocked": False,
        "mode": mode,
        "plan_id": plan.plan_id,
        "plan": data,
        "warnings": list(plan.warnings),
        "errors": list(plan.errors),
        "state": detect(plan.project_root)["state"],
        "installed_version": installed_version,
        "kit_version": KIT_VERSION,
        "agent": effective.get("agent"),
    }


def plan_onboarding(root: Path | str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    return _plan_install(root, params, mode="onboarding")


def plan_upgrade(root: Path | str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    return _plan_install(root, params, mode="upgrade")


def plan_reinstall(root: Path | str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    return _plan_install(root, params, mode="reinstall")


def _save_plan_params(root: Path, plan_id: str, params: dict[str, Any]) -> None:
    path = root / ".hek" / "state" / "plans" / f"{plan_id}.params.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(params, ensure_ascii=False, indent=2), encoding="utf-8")


def _load_plan_params(root: Path, plan_id: str) -> dict[str, Any]:
    path = root / ".hek" / "state" / "plans" / f"{plan_id}.params.json"
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def apply_onboarding(root: Path | str, plan_id: str) -> dict[str, Any]:
    root = Path(root)
    params = _load_plan_params(root, plan_id)
    operation = str(params.get("_operation") or "onboarding.apply")
    outcome = apply_stored_plan(root, plan_id, operation=operation)
    if outcome.get("status") == "ok" and params.get("git_add"):
        root_entry = _root_entry_file(params.get("agent"))
        if (root / root_entry).is_file():
            try:
                run_git(root, "add", "--", root_entry)
            except GitError:
                pass
    if outcome.get("status") == "ok":
        try:
            (root / ".hek" / "state" / "plans" / f"{plan_id}.params.json").unlink()
        except OSError:
            pass
        if operation in ("onboarding.upgrade", "onboarding.reinstall"):
            _mark_update_verification(root)
        emit_event(root, "project.updated", {"operation": operation, "plan_id": plan_id})
    return outcome


def _mark_update_verification(root: Path) -> None:
    """Move a ready onboarding state back to verifying so the agent re-checks after update."""
    try:
        from .agent_state import AgentStateError, inspect_state, transition
    except Exception:  # noqa: BLE001
        return
    info = inspect_state(root)
    if not (info.get("present") and info.get("valid") and info.get("state") == "ready"):
        return
    try:
        transition(
            root,
            "verifying",
            message="HEK update applied; verification pending",
            actor="system",
        )
    except AgentStateError:
        pass


def apply_upgrade(root: Path | str, plan_id: str) -> dict[str, Any]:
    return apply_onboarding(root, plan_id)


def apply_reinstall(root: Path | str, plan_id: str) -> dict[str, Any]:
    return apply_onboarding(root, plan_id)


def check_installation(root: Path | str) -> dict[str, Any]:
    """Deterministic post-install check: kit identity, facts, placeholders, gates."""
    root = Path(root)
    checks: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []

    def add(name: str, status: str, message: str, *, code: str | None = None, remedy: str | None = None) -> None:
        item = {"name": name, "status": status, "message": message}
        checks.append(item)
        if status != "passed":
            entry: dict[str, Any] = {"code": code or "configuration.invalid", "level": "blocked" if status == "failed" else "warning", "area": "project", "message": f"{name}: {message}"}
            if remedy:
                entry["remedy"] = remedy
            diagnostics.append(entry)

    version_file = root / HEK_VERSION_REL
    if not version_file.is_file():
        add("kit-identity", "failed", "not installed (.hek/VERSION missing)", code="configuration.invalid", remedy="Initialize the project in Desktop")
        return {"ok": False, "exit_code": 2, "checks": checks, "diagnostics": diagnostics, "placeholders": []}
    installed = read_version(version_file)
    try:
        relation = compare_versions(parse_version(str(installed)), parse_version(KIT_VERSION))
    except ValueError:
        relation = 0
    if relation > 0:
        add("kit-identity", "failed", f"installed version {installed} is newer than Core {KIT_VERSION}", code="kit.version-mismatch", remedy="Upgrade HEK Desktop")
    elif relation < 0:
        add("kit-identity", "warning", f"installed version {installed} is behind Core {KIT_VERSION}", code="kit.version-mismatch", remedy="Run the upgrade wizard")
    else:
        add("kit-identity", "passed", f"installed version {installed}")
    legacy = _legacy_active_files(root)
    if legacy:
        add("legacy-formats", "failed", f"legacy active files present: {', '.join(legacy[:5])}", code="migration.required", remedy="Run the migration wizard")
    else:
        add("legacy-formats", "passed", "no active legacy formats")
    kit_identity_path = root / ".hek" / "state" / "kit-identity.json"
    if kit_identity_path.is_file():
        try:
            identity = read_json(kit_identity_path)
        except (OSError, ValueError) as exc:
            add("kit-files", "failed", f"invalid kit-identity.json: {exc}", code="configuration.invalid", remedy="Run repair")
        else:
            broken: list[str] = []
            recorded = identity.get("files") if isinstance(identity.get("files"), dict) else {}
            storage = str(identity.get("kit_storage") or KIT_STORAGE_PROJECT)
            if storage == KIT_STORAGE_CORE:
                shipped = shipped_kit_assets()
                expected_manifest = shipped_kit_manifest()
                if identity.get("source_fingerprint") != kit_fingerprint(shipped):
                    broken.append("source_fingerprint mismatch")
                for relative, digest in expected_manifest.items():
                    if recorded.get(relative) != digest:
                        broken.append(f"core mismatch {relative}")
                for relative, digest in recorded.items():
                    if relative == HEK_VERSION_REL:
                        continue
                    if relative.startswith(KIT_PREFIX):
                        data = shipped.get(relative)
                        if data is None:
                            broken.append(f"missing {relative}")
                        elif "sha256:" + sha256_bytes(data) != digest:
                            broken.append(f"core mismatch {relative}")
                    else:
                        target = root / relative
                        if not target.is_file():
                            broken.append(f"missing {relative}")
                        elif digest and "sha256:" + sha256_bytes(target.read_bytes()) != digest:
                            broken.append(f"modified {relative}")
            else:
                for relative, digest in recorded.items():
                    if relative == HEK_VERSION_REL:
                        continue
                    target = root / relative
                    if not target.is_file():
                        broken.append(f"missing {relative}")
                    elif digest and "sha256:" + sha256_bytes(target.read_bytes()) != digest:
                        broken.append(f"modified {relative}")
            broken = list(dict.fromkeys(broken))
            if broken:
                add("kit-files", "failed", f"{len(broken)} kit file(s) drifted: {', '.join(broken[:3])}", code="configuration.invalid", remedy="Run repair to restore kit assets")
            else:
                add("kit-files", "passed", "kit files match recorded manifest")
    else:
        add("kit-files", "failed", "kit-identity.json missing", code="configuration.invalid", remedy="Run repair")
    try:
        identity_data = read_identity(root / IDENTITY_REL)
        add("identity", "passed", f"identity v2 valid ({identity_data.get('unit_id')})")
    except FileNotFoundError:
        add("identity", "failed", "identity.yaml missing", code="identity.missing", remedy="Complete initialization")
    except LegacyReadError as exc:
        add("identity", "failed", exc.message, code=exc.code, remedy="Run the migration wizard")
    except ValueError as exc:
        add("identity", "failed", str(exc), code="identity.schema", remedy="Fix identity.yaml")
    placeholders: list[str] = []
    placeholder_files = list(PROJECT_FACT_FILES) + list(ROOT_ENTRY_FILES)
    for relative in placeholder_files:
        path = root / relative
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for match in PLACEHOLDER_RE.finditer(text):
            placeholders.append(f"{relative}: {match.group(0)}")
    if placeholders:
        add("placeholders", "failed", f"{len(placeholders)} placeholder(s) require project facts", code="configuration.invalid", remedy="Fill project facts in the GUI form or use the Agent handoff prompt")
    else:
        add("placeholders", "passed", "no unfilled placeholders")
    for relative, name in ((POLICY_REL, "agent-policy"), (".hek/project/profile.yaml", "profile")):
        path = root / relative
        if not path.is_file():
            add(name, "failed", f"{relative} missing", code="configuration.invalid", remedy="Run initialization/repair")
            continue
        try:
            parsed = parse_yaml(path.read_text(encoding="utf-8"))
            if not isinstance(parsed, dict):
                raise YamlError("must be a mapping")
            add(name, "passed", f"{relative} valid")
        except (OSError, YamlError) as exc:
            add(name, "failed", f"{relative}: {exc}", code="configuration.invalid", remedy="Fix the file")
    stale_refs = find_stale_references(root)
    if stale_refs:
        stale_files = sorted({item["file"] for item in stale_refs})
        stale_examples = ", ".join(item["reference"] for item in stale_refs[:3])
        add(
            "legacy-references",
            "failed",
            f"stale HEK v1 path references in {', '.join(stale_files)} ({stale_examples})",
            code="docs.legacy-references",
            remedy="Run the Desktop upgrade/reinstall wizard to migrate legacy HEK v1 references",
        )
    else:
        add("legacy-references", "passed", "no stale HEK v1 path references")
    approval_path = root / ".hek" / "project" / "approval.yaml"
    if not approval_path.is_file():
        add(
            "approval",
            "warning",
            "approval.yaml is missing; source edits are blocked until approvers are configured in Desktop",
            code="approval.config-missing",
            remedy="Configure approvers in the Desktop approval center",
        )
    else:
        try:
            from ..approval.config import load_approval_config, validate_approval_config

            approval_config = load_approval_config(root)
            errors = validate_approval_config(approval_config) if isinstance(approval_config, dict) else ["approval.yaml must be a mapping"]
            if errors:
                add("approval", "failed", "approval.yaml invalid: " + "; ".join(errors), code="approval.config-invalid", remedy="Fix the approval configuration in the Desktop approval center")
            else:
                add("approval", "passed", f"approval.yaml valid ({len(approval_config.get('approvers', []))} approver(s))")
        except ValueError as exc:
            add("approval", "failed", f"approval.yaml invalid: {exc}", code="approval.config-invalid", remedy="Fix the approval configuration in the Desktop approval center")
    if not (root / "openspec" / "config.yaml").is_file():
        add("openspec", "warning", "openspec/config.yaml missing", code="openspec.missing", remedy="Run OpenSpec initialization through Desktop")
    else:
        schema_info = inspect_openspec_schema(root)
        config_schema: Any = None
        try:
            parsed_config = parse_yaml((root / "openspec" / "config.yaml").read_text(encoding="utf-8"))
            if isinstance(parsed_config, dict):
                config_schema = parsed_config.get("schema")
        except (OSError, YamlError):
            config_schema = None
        if not schema_info["current"]:
            detail = f"{schema_info['missing_count']} missing, {schema_info['stale_count']} drifted"
            add(
                "openspec",
                "failed",
                f"openspec/config.yaml present but bundled OpenSpec schemas are incomplete ({detail})",
                code="openspec.schema-missing",
                remedy="Call the hek_repair_diagnose/hek_repair_apply MCP tools or run the Desktop upgrade/reinstall wizard to restore the bundled OpenSpec schemas (harness-engineering, harness-quick)",
            )
        elif config_schema not in (None, OPENSPEC_SCHEMA_NAME):
            add(
                "openspec",
                "warning",
                f"openspec/config.yaml uses schema {config_schema!r} instead of {OPENSPEC_SCHEMA_NAME!r}",
                code="openspec.schema-mismatch",
                remedy=f"Set `schema: {OPENSPEC_SCHEMA_NAME}` in openspec/config.yaml",
            )
        else:
            add("openspec", "passed", f"openspec/config.yaml present; {OPENSPEC_SCHEMA_NAME} schema ready")
    try:
        resolved = resolve_effective(root)
        if resolved["blocked"]:
            add("gates-config", "failed", "; ".join(item.message for item in resolved["diagnostics"] if item.level == BLOCKED), code="gates.config-invalid", remedy="Fix gates.yaml")
        else:
            add("gates-config", "passed", f"{sum(1 for g in resolved['effective']['gates'] if g['enabled'])} gates enabled")
    except Exception as exc:  # noqa: BLE001
        add("gates-config", "failed", str(exc), code="gates.config-invalid", remedy="Fix gates.yaml")
    skill_info = inspect_engineering_skill()
    if not skill_info.get("core_ok"):
        add(
            "skills",
            "failed",
            "engineering Skill assets missing from Core",
            code="onboarding.skills-assets-missing",
            remedy="Restore the HEK Core installation",
        )
    else:
        add(
            "skills",
            "passed",
            f"engineering Skill {skill_info.get('version', 'unknown')} hosted by HEK Core ({skill_info.get('core_files', 0)} files)",
        )
    recorded_agent: str | None = None
    onboarding_meta_path = root / ".hek" / "state" / "onboarding.json"
    if onboarding_meta_path.is_file():
        try:
            meta = read_json(onboarding_meta_path)
            if isinstance(meta, dict) and isinstance(meta.get("agent"), str):
                recorded_agent = meta.get("agent")
        except (OSError, ValueError):
            recorded_agent = None
    hook_info = inspect_claude_hooks(root, recorded_agent)
    if hook_info.get("applicable"):
        if hook_info["current"]:
            add("agent-hooks", "passed", f"Claude Code governance hooks ready in {hook_info['path']}")
        elif not hook_info.get("valid", True):
            add(
                "agent-hooks",
                "failed",
                f"{hook_info['path']} is invalid: {hook_info.get('error') or 'invalid JSON'}",
                code="onboarding.hooks-invalid",
                remedy=f"Fix JSON in {hook_info['path']} and call the hek_repair_diagnose/hek_repair_apply MCP tools or run the Desktop upgrade/reinstall wizard",
            )
        else:
            add(
                "agent-hooks",
                "failed",
                f"Claude Code governance hooks missing in {hook_info['path']} ({len(hook_info.get('missing') or [])} missing)",
                code="onboarding.hooks-missing",
                remedy="Call the hek_repair_diagnose/hek_repair_apply MCP tools or run the Desktop upgrade/reinstall wizard to install Claude Code governance hooks",
            )
    mcp_info = inspect_agent_mcp(root, recorded_agent)
    if mcp_info.get("applicable"):
        if mcp_info["current"]:
            add("agent-mcp", "passed", f"HEK MCP server ready in {mcp_info['path']}")
        elif not mcp_info.get("valid", True):
            add(
                "agent-mcp",
                "failed",
                f"{mcp_info['path']} is invalid: {mcp_info.get('error') or 'invalid configuration'}",
                code="onboarding.mcp-invalid",
                remedy=f"Fix {mcp_info['path']} and call the hek_repair_diagnose/hek_repair_apply MCP tools or run the Desktop upgrade/reinstall wizard",
            )
        else:
            add(
                "agent-mcp",
                "failed",
                f"HEK MCP server not registered in {mcp_info['path']}",
                code="onboarding.mcp-missing",
                remedy="Call the hek_repair_diagnose/hek_repair_apply MCP tools or run the Desktop upgrade/reinstall wizard to install HEK MCP configuration",
            )
    platform_info = inspect_platform_skills(root, recorded_agent)
    if platform_info.get("applicable"):
        if platform_info["current"]:
            add(
                "platform-skills",
                "passed",
                f"OpenSpec Skills ready in {platform_info['skill_root']} ({platform_info['file_count']} files)",
            )
        elif platform_info["present"]:
            add(
                "platform-skills",
                "failed",
                f"OpenSpec platform Skills stale in {platform_info['skill_root']} ({platform_info['stale_count']} drifted)",
                code="onboarding.skills-stale",
                remedy="Call the hek_repair_diagnose/hek_repair_apply MCP tools or run the Desktop upgrade/reinstall wizard to refresh OpenSpec platform Skills",
            )
        else:
            add(
                "platform-skills",
                "failed",
                f"OpenSpec Skills not registered for {platform_info['agent']} in {platform_info['skill_root']} ({platform_info['missing_count']} missing)",
                code="onboarding.skills-missing",
                remedy="Call the hek_repair_diagnose/hek_repair_apply MCP tools or run the Desktop upgrade/reinstall wizard to register OpenSpec platform Skills",
            )
    legacy_skill_dirs = legacy_engineering_skill_dirs(root)
    if legacy_skill_dirs:
        add(
            "skill-copies",
            "failed",
            f"legacy engineering Skill copies present: {', '.join(legacy_skill_dirs)}",
            code="onboarding.legacy-skill-copy",
            remedy="Call the hek_repair_diagnose/hek_repair_apply MCP tools or run the Desktop upgrade/reinstall wizard to remove legacy engineering Skill copies",
        )
    else:
        add("skill-copies", "passed", "no legacy engineering Skill copies")
    agent_state = inspect_state(root)
    if not agent_state.get("valid"):
        add(
            "agent-onboarding",
            "failed",
            "invalid .hek/state/agent-onboarding.json: "
            + "; ".join(agent_state.get("errors") or []),
            code="onboarding.state-invalid",
            remedy="Repair it with the hek_onboarding_state_* MCP tools; never edit the state file manually",
        )
    elif not agent_state.get("present"):
        add("agent-onboarding", "passed", "no agent onboarding state recorded yet")
    elif agent_state.get("state") in ("blocked", "failed"):
        add(
            "agent-onboarding",
            "warning",
            f"agent state {agent_state.get('state')}: {agent_state.get('message') or ''}".strip(),
            code="onboarding.agent-blocked",
            remedy="Resolve the reported reason and continue via `hek_onboarding_state_set` (HEK MCP)",
        )
    else:
        add(
            "agent-onboarding",
            "passed",
            f"agent state {agent_state.get('state')} (valid state machine transitions)",
        )
    ok = not any(item["level"] == "blocked" for item in diagnostics)
    return {
        "ok": ok,
        "exit_code": 0 if ok else 2,
        "checks": checks,
        "diagnostics": diagnostics,
        "placeholders": placeholders,
        "agent_state": agent_state,
        "skills": skill_info,
        "platform_skills": platform_info,
        "skill_copies": {"legacy": legacy_skill_dirs},
        "agent_hooks": hook_info,
        "agent_mcp": mcp_info,
    }


def handoff(
    root: Path | str,
    plan_id: str | None = None,
    *,
    mode: str = "onboarding",
    previous_version: str | None = None,
    reasons: list[str] | None = None,
) -> dict[str, Any]:
    root = Path(root)
    guide = ensure_guide()
    skill = ENGINEERING_SKILL_URI
    check = check_installation(root)
    version_snapshot: dict[str, Any] | None = None
    snapshot_summary = ""
    if mode in ("upgrade", "reinstall"):
        version_snapshot = load_upgrade_snapshot(root)
        if version_snapshot is None:
            version_snapshot = build_upgrade_snapshot(
                root,
                previous_version or "",
                KIT_VERSION,
                mode=mode,
            )
        snapshot_summary = describe_upgrade_snapshot(version_snapshot)
        if not previous_version:
            captured = str(version_snapshot.get("from_version") or "").strip()
            previous_version = captured or None
        verb = "upgraded" if mode == "upgrade" else "reinstalled"
        previous = f" from {previous_version}" if previous_version else ""
        prompt = (
            f"HEK was {verb}{previous} to version {KIT_VERSION} in project {root.name} ({root}). "
            f"HEK MCP server `hek` is configured for this project; use its MCP tools only (resources: hek://guide/onboarding, hek://skill/engineering; global guide {guide}; read the Core-hosted engineering Skill with MCP tool hek_skill_read or resource {skill}). "
            f"Version snapshot pushed from Core for this upgrade: {snapshot_summary}. "
            f"Read `{UPGRADE_SNAPSHOT_REL}` in the project root before verification so you precisely identify the changed Core kit assets/contracts and migrate affected project files. "
            "All `.hek/kit/**` keys in the snapshot/kit-identity manifests are logical Core-hosted asset paths, not project files: never try to read `.hek/kit/**` from disk; read the engineering Skill only through HEK MCP (`hek_skill_read` or `hek://skill/engineering`). "
            "Verify the project after the HEK update: call `hek_project_check` and fix only reported issues using "
            "verified repository facts; keep .hek/project/identity.yaml at schema_version 2 with workspaces[] and never "
            "rewrite it to legacy v1; never create or copy .hek/kit/**; ignore legacy `hek 1.0.0` output. "
            "Use the onboarding state machine via MCP: call `hek_onboarding_state_show`; if a "
            "state file exists, advance allowed transitions (for example verifying -> ready) via `hek_onboarding_state_set` and finish at `ready` after "
            "`hek_project_check` returns ok; if no state file exists, continue without creating one. "
            "When a user choice is needed in this Desktop terminal session, call `hek_ask_user` and poll `hek_desktop_request_status`; if it returns `desktop.channel-unavailable`, fall back to normal conversation. "
            "Never directly edit HEK-managed agent configuration files (MCP settings, hook settings, managed root entry content, managed Skill/schema files); agent configuration drift is discovered automatically by HEK MCP and confirmed by the user in HEK Desktop, inspect it read-only with `hek_agent_status`. "
            "Summary: report changed files and `hek_project_check` results."
        )
        instruction_intro = f"HEK {mode} applied ({previous.lstrip() or 'current'} -> {KIT_VERSION})."
        instructions = [
            f"Read the global guide at {guide} and the Core-hosted engineering Skill via HEK MCP (resource {skill} or tool hek_skill_read).",
            instruction_intro,
            f"Read the pushed Core version snapshot at {UPGRADE_SNAPSHOT_REL} (summary: {snapshot_summary}) and migrate changed managed files precisely.",
            "Never read project-local `.hek/kit/**` paths; they are logical Core-hosted manifests, not project files. Read the engineering Skill only via HEK MCP.",
            "Call MCP tool `hek_project_check` and fix only reported issues with verified repository facts.",
            "Keep identity.yaml at schema_version 2; never create .hek/kit/** copies.",
            "Call MCP tool `hek_onboarding_state_show` and finish at state `ready` when present.",
            "Never directly edit HEK-managed agent configuration files; drift is reported automatically to Desktop, inspect with `hek_agent_status`.",
        ]
    else:
        prompt = (
            f"HEK MCP server `hek` is configured for this project; use its MCP tools only (resources: hek://guide/onboarding at {guide}; Core-hosted engineering Skill {skill}). "
            "Follow the onboarding state machine via MCP: call `hek_onboarding_state_begin`, then `hek_onboarding_state_set` with inspecting/configuring/verifying, "
            "read AGENTS.md / CLAUDE.md, .hek/context/AI.md and .hek/project/agent-policy.yaml, "
            "fill any placeholder fields with verified repository facts (do not invent commands or "
            "permissions), keep identity.yaml at schema_version 2, call `hek_project_check` until it "
            "returns ok, then call `hek_onboarding_state_set` with state `ready`. "
            "All `.hek/kit/**` entries in manifests are logical Core-hosted asset paths, not project files: never try to read `.hek/kit/**` from disk; read the engineering Skill only through HEK MCP (`hek_skill_read` or `hek://skill/engineering`). "
            "Never edit .hek/state/agent-onboarding.json manually. Before non-trivial code changes read the engineering "
            f"Skill via HEK MCP (resource {skill} or tool hek_skill_read) and follow it. "
            "When a user choice is needed in this Desktop terminal session, call `hek_ask_user` and poll `hek_desktop_request_status`; if it returns `desktop.channel-unavailable`, fall back to normal conversation. "
            "Never directly edit HEK-managed agent configuration files (MCP settings, hook settings, managed root entry content, managed Skill/schema files); agent configuration drift is discovered automatically by HEK MCP and confirmed by the user in HEK Desktop, inspect it read-only with `hek_agent_status`."
        )
        instructions = [
            f"Read the global guide at {guide} (MCP resource hek://guide/onboarding).",
            f"Read the engineering Skill via HEK MCP (resource {skill} or tool hek_skill_read) before non-trivial code changes; never read `.hek/kit/**` project paths.",
            "Call MCP tool `hek_onboarding_state_begin`.",
            "Open the project root in your Agent session.",
            "Read .hek/context/AI.md and .hek/project/agent-policy.yaml.",
            "Replace placeholders with verified repository facts only; keep identity.yaml v2.",
            "Call MCP tools `hek_project_check` and `hek_gates_run` (stage review, tier normal).",
            "Record every phase via MCP tool `hek_onboarding_state_set` and finish with `ready`.",
            "Never directly edit HEK-managed agent configuration files; drift is reported automatically to Desktop, inspect with `hek_agent_status`.",
        ]
    if reasons:
        cleaned = [str(item).strip() for item in reasons if str(item).strip()]
        if cleaned:
            prompt += (
                " Previous verification failed; fix these issues and re-run MCP tool `hek_project_check`: "
                + "; ".join(cleaned)
                + "."
            )
    result: dict[str, Any] = {
        "prompt": prompt,
        "guide": str(guide),
        "engineering_skill_resource": ENGINEERING_SKILL_URI,
        "state_file": AGENT_STATE_REL,
        "state_machine": {"states": list(STATES), "transitions": {key: list(value) for key, value in TRANSITIONS.items()}},
        "mcp": {
            "server": "hek",
            "transport": "stdio",
            "command": "hek",
            "args": ["mcp"],
            "resources": ["hek://guide/onboarding", "hek://skill/engineering"],
            "tools": [
                "hek_skill_read",
                "hek_project_check",
                "hek_onboarding_check",
                "hek_onboarding_state_show",
                "hek_onboarding_state_begin",
                "hek_onboarding_state_set",
                "hek_ask_user",
                "hek_desktop_request_status",
                "hek_agent_status",
                "hek_gates_run",
                "hek_workspace_guard",
                "hek_repair_diagnose",
                "hek_repair_apply",
            ],
        },
        "instructions": instructions,
        "check": check,
        "state": detect(root)["state"],
        "plan_id": plan_id,
        "mode": mode,
        "previous_version": previous_version,
    }
    if version_snapshot is not None:
        result["version_snapshot"] = version_snapshot
        result["version_snapshot_file"] = UPGRADE_SNAPSHOT_REL
        result["version_snapshot_summary"] = snapshot_summary
    return result


def check_project(root: Path | str) -> dict[str, Any]:
    """Project check entry: migration gate first, then installation checks."""
    root = Path(root)
    detect_data = detect(root)
    if detect_data["status"] == "blocked":
        return {
            "ok": False,
            "exit_code": 2,
            "diagnostics": detect_data["diagnostics"],
            "checks": [],
            "state": "blocked",
        }
    required = migration_required(root)
    if required is not None:
        return {
            "ok": False,
            "exit_code": 2,
            "diagnostics": [required.to_dict()],
            "checks": [{"name": "migration", "status": "failed", "message": required.message}],
            "state": detect_data["state"],
        }
    result = check_installation(root)
    result["state"] = detect_data["state"]
    return result


__all__ = [
    "AGENT_STATE_REL",
    "OnboardingError",
    "apply_onboarding",
    "apply_reinstall",
    "apply_upgrade",
    "build_plan",
    "check_installation",
    "check_project",
    "KIT_STORAGE_CORE",
    "KIT_STORAGE_PROJECT",
    "collect_kit_assets",
    "kit_identity_manifest",
    "shipped_kit_assets",
    "shipped_kit_manifest",
    "detect",
    "handoff",
    "kit_fingerprint",
    "legacy_active_files",
    "migration_required",
    "objmarker",
    "plan_onboarding",
    "plan_reinstall",
    "plan_upgrade",
    "render_template",
]
