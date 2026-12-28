"""Shared fixture builders for core tests (temporary Git repos and legacy layouts)."""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Iterator

from hek_core.engine.approval import config as approval_config
from hek_core.engine.onboarding import apply_onboarding, plan_onboarding
from hek_core.engine.onboarding.service import (
    KIT_STORAGE_PROJECT,
    collect_kit_assets,
    kit_fingerprint,
    shipped_kit_assets,
    shipped_kit_manifest,
)
from hek_core.kernel.git import run_git


def standard_approvers() -> list[dict[str, Any]]:
    return [
        {
            "id": "alice",
            "name": "Alice Zhang",
            "email": "alice@example.com",
            "roles": ["tech-lead", "architect"],
            "scopes": ["design", "coordinator", "gate_config", "fitness_change", "production"],
            "enabled": True,
        },
        {
            "id": "bob",
            "name": "Bob Li",
            "email": "bob@example.com",
            "roles": ["security-lead"],
            "scopes": ["fitness_change", "production"],
            "enabled": True,
        },
    ]


def standard_approval_config() -> dict[str, Any]:
    config = approval_config.default_approval_config()
    config["approvers"] = standard_approvers()
    return config


def git_repo(path: Path, *, init: bool = True) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    if init:
        run_git(path, "init", "-q")
    run_git(path, "config", "user.name", "HEK Test")
    run_git(path, "config", "user.email", "hek-test@example.com")
    return path


def commit_all(root: Path, message: str = "fixture") -> None:
    run_git(root, "add", "-A")
    run_git(root, "commit", "-q", "-m", message)


def init_project(
    root: Path,
    *,
    unit_id: str | None = None,
    workspace_id: str = "product-x",
    primary: bool = True,
    unit_kind: str = "backend",
    agent: str = "claude",
    facts: dict[str, Any] | None = None,
    approval_config: dict[str, Any] | None = None,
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
        "approval_config": approval_config if approval_config is not None else standard_approval_config(),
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
    (change / "tasks.md").write_text("- [x] first task\n- [ ] second task\n", encoding="utf-8")
    if include_design:
        (change / "design.md").write_text(f"# {change_id} Design\n", encoding="utf-8")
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
    legacy_approval: bool = True,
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
    if legacy_approval:
        (change / "approval.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "status": "approved",
                    "actor": "alice",
                    "source": "pull-request",
                    "approval_id": "PR-1",
                    "at": "2026-01-01T00:00:00Z",
                    "artifacts": {"proposal.md": "sha256:legacy"},
                }
            ),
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
    "standard_approval_config",
    "standard_approvers",
    "write_legacy_project",
]
