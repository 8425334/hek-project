"""Shared fixture builders for core tests (temporary Git repos and legacy layouts)."""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Iterator

from hek_core.engine.onboarding import apply_onboarding, plan_onboarding
from hek_core.engine.onboarding.service import (
    KIT_STORAGE_PROJECT,
    collect_kit_assets,
    kit_fingerprint,
    shipped_kit_assets,
    shipped_kit_manifest,
)
from hek_core.kernel.git import run_git


def git_repo(path: Path, *, init: bool = True) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    if init:
        run_git(path, "init", "-q")
    config = path / ".git" / "config"
    if config.is_file():
        text = config.read_text(encoding="utf-8")
        if "[user]" not in text:
            config.write_text(
                text.rstrip()
                + "\n[user]\n\tname = HEK Test\n\temail = hek-test@example.com\n",
                encoding="utf-8",
            )
            return path
    run_git(path, "config", "user.name", "HEK Test")
    run_git(path, "config", "user.email", "hek-test@example.com")
    return path


def commit_all(root: Path, message: str = "fixture") -> None:
    run_git(root, "add", "-A")
    run_git(root, "commit", "-q", "-m", message)


def write_execution_evidence(
    root: Path,
    change_id: str,
    *,
    tasks: list[str] | tuple[str, ...] | None = None,
    coordinator: str = "test-coordinator",
) -> Path:
    """Write a valid sequential execution-evidence.json fixture."""
    change = root / "openspec" / "changes" / change_id
    if tasks is None:
        tasks = ("1.1", "1.2")
    task_ids = [str(item) for item in tasks]
    stamp = "2026-01-01T00:00:00Z"
    later = "2026-01-01T00:01:00Z"
    commands = [{"command": "true", "exit_code": 0, "evidence": "test fixture"}]
    payload = {
        "schema_version": 1,
        "strategy": "sequential",
        "fallback_reason": "single test agent",
        "coordinator": coordinator,
        "capability": {
            "agent_parallelism": False,
            "isolation": "single-workspace",
            "max_concurrency": 1,
        },
        "started_at": stamp,
        "completed_at": later,
        "task_runs": [
            {
                "task_id": task_id,
                "status": "completed",
                "actor": "test-agent",
                "workspace": "default",
                "isolation": "single-workspace",
                "result_ref": f"result-{task_id}",
                "started_at": stamp,
                "completed_at": stamp,
                "changed_files": [],
                "commands": commands,
            }
            for task_id in task_ids
        ],
        "integration": {
            "actor": coordinator,
            "status": "passed",
            "order": task_ids,
            "conflicts": [],
            "changed_files": [],
            "commands": commands,
        },
    }
    target = change / "execution-evidence.json"
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target


def init_project(
    root: Path,
    *,
    unit_id: str | None = None,
    workspace_id: str = "product-x",
    primary: bool = True,
    unit_kind: str = "backend",
    agent: str = "claude",
    facts: dict[str, Any] | None = None,
    gates_preset: str = "standard",
    commit: bool = False,
    git: bool = True,
) -> dict[str, Any]:
    if git:
        git_repo(root)
    params: dict[str, Any] = {
        "agent": agent,
        "tier": 2,
        "unit_id": unit_id or root.name.lower().replace("_", "-"),
        "workspace_id": workspace_id,
        "primary": primary,
        "unit_kind": unit_kind,
        "project_facts": facts
        or {
            "name": unit_id or root.name,
            "owner": "team-test",
            "commands": {"fast_test": "true", "test": "true", "build": "true", "fitness": "hek gates run"},
            "stack": ["python"],
        },
    }
    plan = plan_onboarding(root, params)
    if plan["status"] != "preview":
        return plan
    outcome = apply_onboarding(root, plan["plan_id"])
    if outcome.get("status") != "ok":
        return {"status": "error", "outcome": outcome}
    if commit and git:
        commit_all(root, "init hek")
    return outcome


@contextlib.contextmanager
def isolated_env() -> Iterator[Path]:
    """Isolate backup storage, workspace bindings and global dir for each test."""
    previous_backup = os.environ.get("HEK_BACKUP_ROOT")
    previous_bindings = os.environ.get("HEK_WORKSPACE_BINDINGS")
    previous_global = os.environ.get("HEK_GLOBAL_DIR")
    with tempfile.TemporaryDirectory(prefix="hek_core-test-") as directory:
        base = Path(directory)
        os.environ["HEK_BACKUP_ROOT"] = str(base / "backups")
        os.environ["HEK_WORKSPACE_BINDINGS"] = str(base / "bindings")
        os.environ["HEK_GLOBAL_DIR"] = str(base / "global")
        try:
            yield base
        finally:
            if previous_backup is None:
                os.environ.pop("HEK_BACKUP_ROOT", None)
            else:
                os.environ["HEK_BACKUP_ROOT"] = previous_backup
            if previous_bindings is None:
                os.environ.pop("HEK_WORKSPACE_BINDINGS", None)
            else:
                os.environ["HEK_WORKSPACE_BINDINGS"] = previous_bindings
            if previous_global is None:
                os.environ.pop("HEK_GLOBAL_DIR", None)
            else:
                os.environ["HEK_GLOBAL_DIR"] = previous_global


def create_change(
    root: Path,
    change_id: str,
    *,
    specs: tuple[str, ...] = ("capability-a",),
    governance: dict[str, Any] | None = None,
    include_design: bool = True,
) -> Path:
    change = root / "openspec" / "changes" / change_id
    change.mkdir(parents=True, exist_ok=True)
    (change / "proposal.md").write_text(f"# {change_id} Proposal\n\n## Why\n\nTest fixture.\n", encoding="utf-8")
    (change / "tasks.md").write_text("- [x] 1.1 First task\n- [ ] 1.2 Second task\n", encoding="utf-8")
    if include_design:
        (change / "design.md").write_text(
            "\n".join(
                [
                    f"# {change_id} Design",
                    "",
                    "## Design Summary",
                    "",
                    "Test fixture design.",
                    "",
                    "## Scope and Constraints",
                    "",
                    "- In scope: fixture change.",
                    "- Out of scope: none.",
                    "- Constraints: none.",
                    "- Assumptions: none.",
                    "",
                    "## Current State",
                    "",
                    "- Entry points: none.",
                    "- Current owners: test fixture.",
                    "- Evidence: test fixture only.",
                    "",
                    "## Architecture and Relationship Topology",
                    "",
                    "```mermaid",
                    "flowchart LR",
                    "    A[Caller] --> B[Entry]",
                    "```",
                    "",
                    "## Responsibilities",
                    "",
                    "| Component | Responsibility | Depends on | Must not own | Change type |",
                    "|---|---|---|---|---|",
                    "| fixture | test behavior | none | production policy | add |",
                    "",
                    "## Runtime Flows",
                    "",
                    "```mermaid",
                    "sequenceDiagram",
                    "    Caller->>Entry: call",
                    "    Entry-->>Caller: ok",
                    "```",
                    "",
                    "## Interfaces and Data",
                    "",
                    "- Inputs and outputs: fixture only.",
                    "- Validation and errors: none.",
                    "- Persistence / schema: Not applicable - no persistence.",
                    "- Compatibility: none.",
                    "",
                    "## Quality and Operations",
                    "",
                    "- Security and permissions: Not applicable - fixture.",
                    "- Reliability: none.",
                    "- Observability: none.",
                    "- Performance and capacity: Not applicable - fixture.",
                    "- UX / accessibility: Not applicable - fixture.",
                    "",
                    "## Delivery and Rollback",
                    "",
                    "- Implementation order: single fixture change.",
                    "- Migration / rollout: Not applicable - fixture.",
                    "- Rollback: revert fixture.",
                    "- Stop conditions: failing tests.",
                    "",
                    "## Decisions and Alternatives",
                    "",
                    "### D1: Fixture behavior",
                    "",
                    "- Choice: minimal fixture.",
                    "- Reason: tests need deterministic input.",
                    "- Alternatives: none.",
                    "- Consequences: none.",
                    "- Owner: fixture.",
                    "",
                    "## Verification Strategy",
                    "",
                    "| Risk / acceptance criterion | Verification level | Exact command or evidence | Expected result |",
                    "|---|---|---|---|",
                    "| fixture works | unit | `true` | pass |",
                    "",
                    "## Risks and Open Questions",
                    "",
                    "| ID | Risk or question | Impact | Recommendation / mitigation | Blocks implementation? |",
                    "|---|---|---|---|---|",
                    "| R1 | none | none | none | no |",
                    "",
                    "## Developer Confirmation",
                    "",
                    "- [ ] C1 Confirm the fixture design.",
                    "",
                ]
            ),
            encoding="utf-8",
        )
    for spec in specs:
        spec_file = change / "specs" / spec / "spec.md"
        spec_file.parent.mkdir(parents=True, exist_ok=True)
        spec_file.write_text(f"## {spec}\n\nTest spec.\n", encoding="utf-8")
    if governance is not None:
        (change / "governance.json").write_text(json.dumps(governance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return change


def coordinator_governance(
    workspace_id: str,
    primary_unit_id: str,
    change_id: str,
    related: list[dict[str, Any]] | None = None,
    *,
    skip_specs: bool = True,
) -> dict[str, Any]:
    if related is None:
        related = [
            {"unit": primary_unit_id, "change_id": change_id, "role": "coordinator", "specs": []},
        ]
    return {
        "schema_version": 2,
        "change_id": change_id,
        "workspace": {
            "schema_version": 2,
            "workspace_id": workspace_id,
            "unit_id": primary_unit_id,
            "primary_unit_id": primary_unit_id,
            "role": "coordinator",
            "change_id": change_id,
            "derived_from": None,
            "skip_specs": skip_specs,
            "related_changes": related,
            "integration": {
                "status": "pending",
                "members": [{"unit": item["unit"], "change_id": item["change_id"], "evidence": f"openspec/changes/{item['change_id']}/evidence/events.jsonl"} for item in related if item.get("role") != "coordinator"],
            },
        },
    }


def implementation_governance(
    workspace_id: str,
    unit_id: str,
    primary_unit_id: str,
    change_id: str,
    coordinator_change_id: str,
    related: list[dict[str, Any]] | None = None,
    *,
    role: str = "provider",
) -> dict[str, Any]:
    if related is None:
        related = [{"unit": primary_unit_id, "change_id": coordinator_change_id, "role": "coordinator", "specs": []}]
    return {
        "schema_version": 2,
        "change_id": change_id,
        "workspace": {
            "schema_version": 2,
            "workspace_id": workspace_id,
            "unit_id": unit_id,
            "primary_unit_id": primary_unit_id,
            "role": role,
            "change_id": change_id,
            "derived_from": coordinator_change_id,
            "related_changes": related,
        },
    }


def write_legacy_project(
    root: Path,
    *,
    version: str = "1.0.0",
    unit_id: str = "backend-api",
    workspace_id: str = "product-x",
    fitness_rules: dict[str, str] | None = None,
    fitness_scripts: dict[str, str] | None = None,
    relayout: bool = False,
    legacy_governance: bool = True,
    extra_workspace_identity: str | None = None,
) -> Path:
    """Create a 1.x legacy project fixture with active legacy formats."""
    git_repo(root)
    (root / ".hek" / "project").mkdir(parents=True, exist_ok=True)
    (root / ".hek" / "VERSION").write_text(version + "\n", encoding="utf-8")
    identity_lines = [
        "schema_version: 1",
        "kind: harness-unit",
        f"unit_id: {unit_id}",
        "unit_kind: backend",
        f"workspace_id: {workspace_id}",
    ]
    if extra_workspace_identity:
        identity_lines.append(f"owner: {extra_workspace_identity}")
    (root / ".hek" / "project" / "identity.yaml").write_text("\n".join(identity_lines) + "\n", encoding="utf-8")
    (root / ".hek" / "project" / "agent-policy.yaml").write_text(
        "schema_version: 1\nproject_name: Legacy Demo\nowner: team-legacy\nreadable_paths: ['.']\nwritable_paths: ['.']\ndenied_paths: ['.env*']\ncommands:\n  test: 'true'\n",
        encoding="utf-8",
    )
    (root / ".hek" / "project" / "profile.yaml").write_text("schema_version: 1\nname: Legacy Demo\ntier: 2\n", encoding="utf-8")
    (root / "openspec").mkdir(exist_ok=True)
    (root / "openspec" / "config.yaml").write_text("schema: harness-engineering\n", encoding="utf-8")
    if fitness_rules is not None or fitness_scripts is not None:
        (root / ".hek" / "fitness" / "rules").mkdir(parents=True, exist_ok=True)
        (root / ".hek" / "fitness" / "scripts").mkdir(parents=True, exist_ok=True)
        (root / ".hek" / "fitness" / "scripts" / "fitness.py").write_text("# legacy executor\nprint('legacy')\n", encoding="utf-8")
        (root / ".hek" / "fitness" / "verification-ledger.md").write_text("# verification ledger\n", encoding="utf-8")
        for name, content in (fitness_rules or {}).items():
            (root / ".hek" / "fitness" / "rules" / name).write_text(content, encoding="utf-8")
        for name, content in (fitness_scripts or {}).items():
            (root / ".hek" / "fitness" / "scripts" / name).write_text(content, encoding="utf-8")
    if relayout:
        (root / "docs" / "methodology").mkdir(parents=True, exist_ok=True)
        (root / "docs" / "methodology" / "README.md").write_text("# old methodology\n", encoding="utf-8")
        (root / "docs" / "fitness").mkdir(parents=True, exist_ok=True)
        (root / "docs" / "fitness" / "README.md").write_text("# old fitness docs\n", encoding="utf-8")
    change = root / "openspec" / "changes" / "legacy-change"
    (change / "specs" / "legacy").mkdir(parents=True, exist_ok=True)
    (change / "proposal.md").write_text("# legacy change\n", encoding="utf-8")
    (change / "design.md").write_text("# design\n", encoding="utf-8")
    (change / "tasks.md").write_text("- [ ] legacy task\n", encoding="utf-8")
    (change / "specs" / "legacy" / "spec.md").write_text("# legacy spec\n", encoding="utf-8")
    if legacy_governance:
        (change / "governance.json").write_text(
            json.dumps({"schema_version": 1, "change_id": "legacy-change", "workspace": {"workspace_id": workspace_id}}),
            encoding="utf-8",
        )
    run_git(root, "add", "-A")
    run_git(root, "commit", "-q", "-m", "legacy 1.x fixture")
    return root


def legacy_kit_files(root: Path) -> None:
    """Materialize legacy project-local .hek/kit files and mark local storage."""
    files = shipped_kit_assets()
    for dest, data in files.items():
        target = root / dest
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    identity_path = root / ".hek" / "state" / "kit-identity.json"
    identity: dict[str, Any] = {}
    if identity_path.is_file():
        try:
            identity = json.loads(identity_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            identity = {}
    identity.update(
        {
            "schema_version": 1,
            "kit_storage": KIT_STORAGE_PROJECT,
            "source_fingerprint": kit_fingerprint(files),
            "files": shipped_kit_manifest(),
        }
    )
    identity_path.parent.mkdir(parents=True, exist_ok=True)
    identity_path.write_text(
        json.dumps(identity, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


__all__ = [
    "commit_all",
    "coordinator_governance",
    "create_change",
    "git_repo",
    "implementation_governance",
    "init_project",
    "isolated_env",
    "legacy_kit_files",
    "write_legacy_project",
]
