"""Normalized agent asset analysis, drift detection and desired state.

All installation/maintenance flows and the MCP orchestrator derive agent
asset expectations from this single module instead of re-assembling per-agent
rules in onboarding, repair and migration.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Iterable

from ... import KIT_VERSION
from ...adapters.agents.registry import AgentSpec, capabilities_for, find_agent, managed_agents
from ...adapters.storage.jsonio import read_json
from ...config import assets_root
from ...kernel.yaml import YamlError, parse_yaml
from ..onboarding.agent_hooks import desired_claude_hook_settings
from ..onboarding.agent_mcp import desired_agent_mcp_settings
from ..onboarding.platform_skills import (
    inspect_openspec_schema,
    inspect_platform_skills,
    legacy_engineering_skill_dirs,
    openspec_schema_files,
    platform_skill_files,
)

ROOT_ENTRY_MARKER = "<!-- HEK: managed by HEK; keep project facts in .hek/project -->"
_SHARED_ROOT_FILES = {"AGENTS.md"}


def capabilities_for_spec(spec: AgentSpec) -> dict[str, Any]:
    return capabilities_for(spec)


def root_entry_file_for(agent: str | None) -> str:
    spec = find_agent(agent)
    return spec.root_file if spec else "AGENTS.md"


def find_root_entry_template(root_file: str, agent: str | None = None) -> str:
    spec = find_agent(agent) if agent else None
    if spec is not None and spec.root_file == root_file and spec.root_entry_template:
        return spec.root_entry_template
    for item in managed_agents():
        if item.root_file == root_file and item.root_entry_template:
            return item.root_entry_template
    return "root/agents.md.tmpl"


def render_root_entry(root_file: str, values: dict[str, Any], *, agent: str | None = None, marker: str = ROOT_ENTRY_MARKER) -> str:
    relative = find_root_entry_template(root_file, agent)
    path = assets_root() / "templates" / relative
    text = path.read_text(encoding="utf-8")
    for key, value in values.items():
        replacement = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        text = text.replace("{{" + key + "}}", replacement)
    return text.rstrip("\n") + f"\n\n{marker}\n"


def _project_name_from_facts(root: Path) -> str | None:
    for relative in (".hek/project/agent-policy.yaml", ".hek/project/profile.yaml"):
        path = root / relative
        if not path.is_file():
            continue
        try:
            data = parse_yaml(path.read_text(encoding="utf-8"))
        except (OSError, YamlError):
            continue
        if not isinstance(data, dict):
            continue
        project = data.get("project") if isinstance(data.get("project"), dict) else {}
        for value in (data.get("project_name"), data.get("name"), project.get("name")):
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


def default_template_values(root: Path | str) -> dict[str, Any]:
    root = Path(root)
    name = _project_name_from_facts(root) or root.name
    return {"project_name": name}


def recorded_agent(root: Path | str) -> str | None:
    path = Path(root) / ".hek" / "state" / "onboarding.json"
    if not path.is_file():
        return None
    try:
        meta = read_json(path)
    except (OSError, ValueError):
        return None
    if isinstance(meta, dict) and isinstance(meta.get("agent"), str):
        return str(meta.get("agent"))
    return None


def _agent_config_dirs(spec: AgentSpec) -> tuple[str, ...]:
    mapping = {
        "claude": (".claude",),
        "codex": (".codex", ".agents"),
        "opencode": (".opencode",),
        "cursor": (".cursor",),
        "gemini": (".gemini",),
    }
    return mapping.get(spec.id, ())


def agent_evidence(root: Path | str, spec: AgentSpec) -> list[str]:
    """Return evidence markers that show a managed agent is used in the project."""
    root = Path(root)
    evidence: list[str] = []
    if spec.mcp_path and (root / spec.mcp_path).is_file():
        evidence.append(spec.mcp_path)
    if spec.skill_root and (root / spec.skill_root).is_dir():
        evidence.append(spec.skill_root)
    for directory in _agent_config_dirs(spec):
        if (root / directory).is_dir() and directory not in evidence:
            evidence.append(directory + "/")
    # Root entry is weak evidence when shared by several agents (AGENTS.md).
    if spec.root_file and spec.root_file not in _SHARED_ROOT_FILES and (root / spec.root_file).is_file():
        evidence.append(spec.root_file)
    return evidence


def _unsupported_finding(value: str) -> dict[str, Any]:
    agent_id = value or "unknown"
    return {
        "id": f"{agent_id}:agent:unsupported",
        "agent": agent_id,
        "category": "agent",
        "status": "manual",
        "code": "agent.unsupported",
        "target": "",
        "message": f"agent {agent_id!r} is not a managed stable platform",
        "remedy": "Use one of the managed agents: claude, codex, opencode, cursor, gemini",
    }


def resolve_targets(
    root: Path | str,
    agents: Iterable[str] | None = None,
    *,
    recorded: str | None = None,
) -> dict[str, Any]:
    """Resolve explicit or evidence-detected managed agent specs."""
    root = Path(root)
    unsupported: list[str] = []
    findings: list[dict[str, Any]] = []
    specs: list[AgentSpec] = []
    evidence: dict[str, list[str]] = {}
    explicit = agents is not None
    if explicit:
        for raw in agents or []:
            value = str(raw or "").strip()
            if not value:
                continue
            spec = find_agent(value)
            if spec is None or not spec.managed:
                if value not in unsupported:
                    unsupported.append(value)
                    findings.append(_unsupported_finding(value))
                continue
            if spec.id not in {item.id for item in specs}:
                specs.append(spec)
                evidence[spec.id] = agent_evidence(root, spec)
        return {
            "explicit": True,
            "specs": specs,
            "unsupported": unsupported,
            "findings": findings,
            "evidence": evidence,
            "recorded": recorded,
        }
    recorded_value = recorded if recorded is not None else recorded_agent(root)
    recorded_spec: AgentSpec | None = None
    if recorded_value:
        candidate = find_agent(recorded_value)
        if candidate is not None and candidate.managed:
            recorded_spec = candidate
        else:
            unsupported.append(str(recorded_value))
            findings.append(_unsupported_finding(str(recorded_value)))
    for spec in managed_agents():
        markers = agent_evidence(root, spec)
        evidence[spec.id] = markers
        is_recorded = recorded_spec is not None and spec.id == recorded_spec.id
        if markers or is_recorded:
            specs.append(spec)
    return {
        "explicit": False,
        "specs": specs,
        "unsupported": unsupported,
        "findings": findings,
        "evidence": evidence,
        "recorded": recorded_value,
    }


def _finding(
    agent: str | None,
    category: str,
    target: str,
    code: str,
    status: str,
    message: str,
    *,
    remedy: str | None = None,
) -> dict[str, Any]:
    owner = agent or "project"
    item: dict[str, Any] = {
        "id": f"{owner}:{category}:{target or code}",
        "agent": agent,
        "category": category,
        "status": status,
        "code": code,
        "target": target,
        "message": message,
    }
    if remedy:
        item["remedy"] = remedy
    return item


def _decode(data: bytes | str) -> str:
    return data if isinstance(data, str) else data.decode("utf-8", errors="replace")


def analyze_agents(
    root: Path | str,
    agents: Iterable[str] | None = None,
    *,
    recorded: str | None = None,
    template_values: dict[str, Any] | None = None,
    marker: str = ROOT_ENTRY_MARKER,
    include_root_entry: bool = True,
    include_platform_skills: bool = True,
    include_schema: bool = True,
    include_mcp: bool = True,
    include_hooks: bool = True,
    include_legacy: bool = True,
) -> dict[str, Any]:
    """Compute unified normalized findings and desired file changes for agents."""
    root = Path(root)
    resolved = resolve_targets(root, agents, recorded=recorded)
    specs: list[AgentSpec] = list(resolved["specs"])
    findings: list[dict[str, Any]] = list(resolved["findings"])
    files: list[dict[str, Any]] = []
    removes: list[dict[str, Any]] = []
    root_entries: list[dict[str, Any]] = []
    preserved: list[str] = []
    values = dict(template_values) if template_values is not None else default_template_values(root)

    def add_file(category: str, agent: str | None, target: str, kind: str, reason: str, content: str) -> None:
        if any(item["target"] == target for item in files):
            return
        files.append(
            {
                "category": category,
                "agent": agent,
                "target": target,
                "kind": kind,
                "reason": reason,
                "content": content,
            }
        )

    # Root entry documents (shared AGENTS.md is emitted once).
    if include_root_entry:
        seen_root: set[str] = set()
        for spec in specs:
            if not spec.root_entry_template or spec.root_file in seen_root:
                continue
            seen_root.add(spec.root_file)
            target = spec.root_file
            desired = render_root_entry(target, values, agent=spec.id, marker=marker)
            path = root / target
            entry: dict[str, Any] = {
                "agent": spec.id,
                "target": target,
                "content": desired,
                "exists": path.is_file(),
                "preserved": False,
                "needs_update": False,
                "kind": None,
                "reason": "",
            }
            if not path.is_file():
                entry.update({"needs_update": True, "kind": "create", "reason": "onboarding installed asset"})
                findings.append(
                    _finding(
                        spec.id,
                        "root_entry",
                        target,
                        "configuration.invalid",
                        "repairable",
                        f"root entry {target} is missing",
                        remedy=f"Restore {target} from template",
                    )
                )
                add_file("root_entry", spec.id, target, "create", "onboarding installed asset", desired)
            else:
                text = path.read_text(encoding="utf-8", errors="replace")
                if marker in text:
                    if text != desired:
                        entry.update({"needs_update": True, "kind": "sync", "reason": "sync managed root entry"})
                        findings.append(
                            _finding(
                                spec.id,
                                "root_entry",
                                target,
                                "configuration.invalid",
                                "repairable",
                                f"managed root entry {target} is stale",
                                remedy=f"Refresh {target} from template",
                            )
                        )
                        add_file("root_entry", spec.id, target, "sync", "sync managed root entry", desired)
                else:
                    entry["preserved"] = True
                    preserved.append(target)
            root_entries.append(entry)

    # Platform OpenSpec Skills / commands.
    if include_platform_skills:
        for spec in specs:
            info = inspect_platform_skills(root, spec)
            if not info.get("applicable") or info.get("current"):
                continue
            stale_only = bool(info.get("present"))
            code = "onboarding.skills-stale" if stale_only else "onboarding.skills-missing"
            detail = (
                f"{info.get('stale_count', 0)} drifted"
                if stale_only
                else f"{info.get('missing_count', 0)} missing"
            )
            findings.append(
                _finding(
                    spec.id,
                    "platform_skills",
                    str(info.get("skill_root") or ""),
                    code,
                    "repairable",
                    f"OpenSpec platform Skills in {info.get('skill_root')} are incomplete ({detail})",
                    remedy="Restore OpenSpec platform Skills from Core",
                )
            )
            for relative, data in sorted(platform_skill_files(spec).items()):
                target_path = root / relative
                current = False
                try:
                    current = target_path.is_file() and target_path.read_bytes() == data
                except OSError:
                    current = False
                if current:
                    continue
                add_file(
                    "platform_skills",
                    spec.id,
                    relative,
                    "sync" if target_path.is_file() else "create",
                    "sync agent platform Skills / OpenSpec schema",
                    _decode(data),
                )

    # Bundled OpenSpec schemas (project-level shared asset).
    if include_schema:
        schema_info = inspect_openspec_schema(root)
        if not schema_info.get("current"):
            missing_count = int(schema_info.get("missing_count", 0))
            stale_count = int(schema_info.get("stale_count", 0))
            findings.append(
                _finding(
                    None,
                    "openspec_schema",
                    "openspec/schemas/harness-engineering",
                    "openspec.schema-missing",
                    "repairable",
                    f"bundled OpenSpec schemas are incomplete ({missing_count} missing, {stale_count} drifted)",
                    remedy="Restore the bundled OpenSpec schemas (harness-engineering, harness-quick)",
                )
            )
            for relative, data in sorted(openspec_schema_files().items()):
                target_path = root / relative
                current = False
                try:
                    current = target_path.is_file() and target_path.read_bytes() == data
                except OSError:
                    current = False
                if current:
                    continue
                add_file(
                    "openspec_schema",
                    None,
                    relative,
                    "sync" if target_path.is_file() else "create",
                    "sync agent platform Skills / OpenSpec schema",
                    _decode(data),
                )

    # HEK MCP configuration.
    if include_mcp:
        for spec in specs:
            update = desired_agent_mcp_settings(root, spec.id)
            if not update.get("applicable"):
                continue
            path_value = str(update.get("path") or "")
            if update.get("error"):
                findings.append(
                    _finding(
                        spec.id,
                        "mcp",
                        path_value,
                        "onboarding.mcp-invalid",
                        "manual",
                        f"HEK MCP configuration cannot be installed: {update['error']}",
                        remedy=f"Fix {path_value} and rerun normalization/repair",
                    )
                )
            elif update.get("needs_update") and update.get("content") is not None:
                findings.append(
                    _finding(
                        spec.id,
                        "mcp",
                        path_value,
                        "onboarding.mcp-missing",
                        "repairable",
                        f"HEK MCP server not registered in {path_value}",
                        remedy="Install/refresh HEK MCP server configuration for the agent",
                    )
                )
                add_file(
                    "mcp",
                    spec.id,
                    path_value,
                    "sync" if (root / path_value).is_file() else "create",
                    "install HEK MCP server configuration",
                    str(update["content"]),
                )

    # Governance hooks (capability matrix: native only).
    if include_hooks:
        for spec in specs:
            if spec.hooks_mode != "native":
                continue
            update = desired_claude_hook_settings(root, spec.id)
            if not update.get("applicable"):
                continue
            path_value = str(update.get("path") or spec.hooks_path or "")
            if update.get("error"):
                findings.append(
                    _finding(
                        spec.id,
                        "hooks",
                        path_value,
                        "onboarding.hooks-invalid",
                        "manual",
                        f"governance hooks cannot be installed: {update['error']}",
                        remedy=f"Fix JSON in {path_value} and rerun normalization/repair",
                    )
                )
            elif update.get("needs_update") and update.get("content") is not None:
                findings.append(
                    _finding(
                        spec.id,
                        "hooks",
                        path_value,
                        "onboarding.hooks-missing",
                        "repairable",
                        f"governance hooks missing in {path_value}",
                        remedy=f"Install HEK governance hooks for {spec.label}",
                    )
                )
                add_file(
                    "hooks",
                    spec.id,
                    path_value,
                    "sync" if (root / path_value).is_file() else "create",
                    "sync Claude Code governance hooks",
                    str(update["content"]),
                )

    # Legacy engineering Skill copies.
    legacy_dirs: list[str] = []
    if include_legacy:
        legacy_dirs = legacy_engineering_skill_dirs(root)
        for relative in legacy_dirs:
            owner: str | None = None
            for spec in specs:
                if spec.skill_root and relative.startswith(spec.skill_root.rstrip("/") + "/"):
                    owner = spec.id
                    break
            findings.append(
                _finding(
                    owner,
                    "legacy_skill",
                    relative,
                    "onboarding.legacy-skill-copy",
                    "repairable",
                    f"legacy engineering Skill copy present: {relative} (hosted by HEK Core via MCP)",
                    remedy="Remove legacy engineering Skill copies; read the Skill via HEK MCP",
                )
            )
            removes.append(
                {
                    "category": "legacy_skill",
                    "agent": owner,
                    "target": relative,
                    "kind": "remove",
                    "reason": "remove legacy engineering Skill copy (hosted by HEK Core via MCP)",
                }
            )

    return {
        "status": "ok",
        "resolved": resolved,
        "specs": specs,
        "unsupported": list(resolved["unsupported"]),
        "findings": findings,
        "files": files,
        "removes": removes,
        "root_entries": root_entries,
        "preserved": preserved,
        "legacy_dirs": legacy_dirs,
        "evidence": resolved["evidence"],
        "explicit": bool(resolved["explicit"]),
        "template_values": values,
        "marker": marker,
    }


def desired_agent_files(
    root: Path | str,
    agents: Iterable[str] | None = None,
    *,
    recorded: str | None = None,
    template_values: dict[str, Any] | None = None,
    marker: str = ROOT_ENTRY_MARKER,
    **flags: bool,
) -> dict[str, Any]:
    """Return ``{relative: bytes}`` desired agent files from ``analyze_agents``."""
    analysis = analyze_agents(
        root,
        agents,
        recorded=recorded,
        template_values=template_values,
        marker=marker,
        **flags,
    )
    files: dict[str, bytes] = {}
    for item in analysis["files"]:
        files[str(item["target"])] = str(item["content"]).encode("utf-8")
    return files


def _fingerprint(analysis: dict[str, Any]) -> str:
    findings = sorted(
        [
            [
                str(item.get("agent") or ""),
                str(item.get("category") or ""),
                str(item.get("code") or ""),
                str(item.get("status") or ""),
                str(item.get("target") or ""),
            ]
            for item in analysis["findings"]
        ]
    )
    desired = sorted(
        [
            [
                str(item.get("category") or ""),
                str(item.get("agent") or ""),
                str(item.get("target") or ""),
                str(item.get("kind") or ""),
                hashlib.sha256(str(item.get("content") or "").encode("utf-8")).hexdigest(),
            ]
            for item in analysis["files"]
        ]
    )
    removes = sorted(
        [
            [
                str(item.get("category") or ""),
                str(item.get("agent") or ""),
                str(item.get("target") or ""),
                str(item.get("kind") or ""),
            ]
            for item in analysis["removes"]
        ]
    )
    payload = {
        "kit_version": KIT_VERSION,
        "findings": findings,
        "desired": desired,
        "removes": removes,
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def detect_drift(
    root: Path | str,
    agents: Iterable[str] | None = None,
    *,
    recorded: str | None = None,
    include_schema: bool = True,
) -> dict[str, Any]:
    """Read-only normalized drift model with deterministic fingerprint."""
    root = Path(root)
    analysis = analyze_agents(root, agents, recorded=recorded, include_schema=include_schema)
    findings: list[dict[str, Any]] = list(analysis["findings"])
    specs: list[AgentSpec] = analysis["specs"]
    agent_entries: list[dict[str, Any]] = []
    for spec in specs:
        agent_findings = [item for item in findings if item.get("agent") == spec.id]
        if any(item.get("status") == "manual" for item in agent_findings):
            status = "manual"
        elif any(item.get("status") == "repairable" for item in agent_findings):
            status = "drift"
        else:
            status = "current"
        agent_entries.append(
            {
                "id": spec.id,
                "label": spec.label,
                "detected": bool(analysis["evidence"].get(spec.id)) or recorded is not None,
                "evidence": list(analysis["evidence"].get(spec.id) or []),
                "managed": True,
                "status": status,
                "capabilities": capabilities_for(spec),
            }
        )
    for value in analysis["unsupported"]:
        agent_entries.append(
            {
                "id": value,
                "label": value,
                "detected": False,
                "evidence": [],
                "managed": False,
                "status": "unsupported",
                "capabilities": {},
            }
        )
    actions_summary = [
        {
            "kind": item["kind"],
            "target": item["target"],
            "reason": item["reason"],
            "agent": item["agent"],
            "category": item["category"],
        }
        for item in analysis["files"]
    ] + [
        {
            "kind": item["kind"],
            "target": item["target"],
            "reason": item["reason"],
            "agent": item["agent"],
            "category": item["category"],
        }
        for item in analysis["removes"]
    ]
    fingerprint = _fingerprint(analysis)
    repairable = any(item.get("status") == "repairable" for item in findings)
    explicit_blocked = bool(analysis["explicit"] and not specs and analysis["unsupported"])
    if explicit_blocked:
        actions_summary = []
        repairable = False
    result: dict[str, Any] = {
        "status": "blocked" if explicit_blocked else "ok",
        "exit_code": 2 if explicit_blocked else 0,
        "project_root": str(root.resolve()),
        "kit_version": KIT_VERSION,
        "agents": agent_entries,
        "findings": findings,
        "fingerprint": fingerprint,
        "up_to_date": not repairable,
        "has_repairable_drift": repairable,
        "actions_summary": actions_summary,
        "preserved": list(analysis["preserved"]),
        "unsupported": list(analysis["unsupported"]),
        "_analysis": analysis,
    }
    if explicit_blocked:
        result["error_code"] = "agent.unsupported"
        result["errors"] = [f"unsupported agent: {value}" for value in analysis["unsupported"]]
        result["diagnostics"] = [
            {
                "code": "agent.unsupported",
                "level": "blocked",
                "area": "agent",
                "message": f"unsupported agent: {value}",
            }
            for value in analysis["unsupported"]
        ]
    return result


def public_drift(drift: dict[str, Any]) -> dict[str, Any]:
    """Strip internal analysis payload from a drift model for API responses."""
    return {key: value for key, value in drift.items() if not key.startswith("_")}


__all__ = [
    "ROOT_ENTRY_MARKER",
    "agent_evidence",
    "analyze_agents",
    "capabilities_for_spec",
    "default_template_values",
    "detect_drift",
    "desired_agent_files",
    "find_root_entry_template",
    "public_drift",
    "recorded_agent",
    "render_root_entry",
    "resolve_targets",
    "root_entry_file_for",
]
