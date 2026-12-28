"""Receipt-driven uninstall engine: digest-verified removals, preserved facts, prune."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ... import KIT_VERSION
from ...adapters.storage.jsonio import read_json, write_json
from ...kernel.apply import bind_plan
from ...kernel.git import is_git_repo
from ...kernel.operation import Action, Plan
from ...kernel.plan_store import apply_stored_plan, save_plan
from ...kernel.versioning import utc_now
from ..onboarding.service import (
    AGENT_STATE_REL,
    HEK_VERSION_REL,
    PROJECT_FACT_FILES,
    ROOT_ENTRY_FILES,
    collect_kit_assets,
    sha256_bytes,
)

UNINSTALL_RECORD_REL = ".hek/state/uninstall.json"
PROJECT_FACT_SET = set(PROJECT_FACT_FILES) | set(ROOT_ENTRY_FILES) | {"openspec/config.yaml", "AI.md"}


def _diag(code: str, message: str, level: str = "blocked") -> dict[str, Any]:
    return {"code": code, "level": level, "area": "uninstall", "message": message}


def _normalize_sha256(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    digest = value.strip()
    return digest if digest.startswith("sha256:") else "sha256:" + digest


def _expand_tree(manifest: dict[str, str | None], base: str, tree: object) -> int:
    if not isinstance(tree, dict):
        return 0
    count = 0
    prefix = base.rstrip("/")
    for relative, digest in tree.items():
        if not isinstance(relative, str) or not relative:
            continue
        normalized = _normalize_sha256(digest)
        if normalized is None:
            continue
        manifest[f"{prefix}/{relative}"] = normalized
        count += 1
    return count


def _legacy_v1_results(
    manifest: dict[str, str | None],
    results: object,
    prune_dirs: list[str],
    legacy_preserved: list[dict[str, str]],
) -> None:
    """Translate a legacy v1 onboarding receipt (results[]) into a v2 manifest.

    v1 stored per-file digests in ``results``: regular targets carry ``sha256``,
    directory trees carry ``tree``/``trees`` (relative path -> digest), and
    created directories use ``result: "ready"``. v1 marked pre-existing files as
    ``preserved`` but still recorded their digest; digest-recorded preserved
    entries are treated as digest-verified removals so a complete v1 uninstall
    removes the v1 control plane while modified files are still kept.
    """
    if not isinstance(results, list):
        return
    for entry in results:
        if not isinstance(entry, dict):
            continue
        target = entry.get("target")
        if not isinstance(target, str) or not target:
            continue
        result = str(entry.get("result") or "")
        if result in {"report", "preserve"}:
            continue
        if result == "ready":
            prune_dirs.append(target)
            continue
        if entry.get("provider") == "openspec":
            directories = entry.get("directories")
            trees = entry.get("trees") if isinstance(entry.get("trees"), dict) else {}
            if not isinstance(directories, list) or not directories:
                directories = [target]
            expanded = 0
            for directory in directories:
                if not isinstance(directory, str) or not directory:
                    continue
                expanded += _expand_tree(manifest, directory, trees.get(directory))
            if not expanded:
                legacy_preserved.append({"target": target, "reason": "no recorded digests; left in place"})
            continue
        tree = entry.get("tree")
        if isinstance(tree, dict):
            expanded = _expand_tree(manifest, target, tree)
            if expanded:
                continue
        if isinstance(entry.get("files"), int):
            legacy_preserved.append({"target": target, "reason": "no recorded digests; left in place"})
            continue
        digest = _normalize_sha256(entry.get("sha256"))
        if digest is not None:
            manifest[target] = digest
            continue
        if result == "preserved":
            legacy_preserved.append({"target": target, "reason": "preserved by legacy v1 install"})


def _installed_manifest(root: Path) -> tuple[dict[str, str | None], bool, list[str], list[dict[str, str]]]:
    """Return installed path -> digest, receipt presence, prune dirs and legacy preserved notes."""
    manifest: dict[str, str | None] = {}
    prune_dirs: list[str] = []
    legacy_preserved: list[dict[str, str]] = []
    kit_identity_path = root / ".hek" / "state" / "kit-identity.json"
    if kit_identity_path.is_file():
        try:
            payload = read_json(kit_identity_path)
        except (OSError, ValueError):
            payload = None
        if isinstance(payload, dict):
            files = payload.get("files")
            if isinstance(files, dict):
                for relative, digest in files.items():
                    manifest[str(relative)] = _normalize_sha256(digest)
            # v1 kit-identity.json stores ``files`` as a count (int); it is
            # accepted as a receipt marker but carries no per-file digests.
        manifest[".hek/state/kit-identity.json"] = None
    onboarding_path = root / ".hek" / "state" / "onboarding.json"
    if onboarding_path.is_file():
        try:
            payload = read_json(onboarding_path)
        except (OSError, ValueError):
            payload = None
        if isinstance(payload, dict):
            files = payload.get("files")
            if isinstance(files, list):
                for relative in files:
                    manifest.setdefault(str(relative), None)
            managed = payload.get("managed_files")
            if isinstance(managed, dict):
                for relative, digest in managed.items():
                    # HEK-managed platform Skills / schema: digest-verified removal.
                    manifest[str(relative)] = _normalize_sha256(digest)
            _legacy_v1_results(manifest, payload.get("results"), prune_dirs, legacy_preserved)
        manifest[".hek/state/onboarding.json"] = None
    return manifest, bool(manifest), prune_dirs, legacy_preserved


def plan_uninstall(root: Path | str, *, keep_project_facts: bool = True) -> dict[str, Any]:
    root = Path(root)
    if not root.is_dir() or not is_git_repo(root):
        return {
            "status": "blocked",
            "exit_code": 2,
            "blocked": True,
            "plan_id": None,
            "diagnostics": [_diag("project.not-git-repo", f"not a Git repository: {root}")],
            "errors": [f"not a Git repository: {root}"],
            "removals": [],
            "preserved": [],
        }
    manifest, has_receipt, prune_dirs, legacy_preserved = _installed_manifest(root)
    warnings: list[dict[str, Any]] = []
    removals: list[dict[str, str]] = []
    preserved: list[dict[str, str]] = []
    if not has_receipt:
        warnings.append(
            {
                "code": "uninstall.no-receipt",
                "level": "warning",
                "area": "uninstall",
                "message": "no installation receipt; degraded to removing only files byte-identical to the bundled Core assets",
            }
        )
        shipped = collect_kit_assets()
        for relative, data in sorted(shipped.items()):
            target = root / relative
            if not target.is_file():
                continue
            if target.read_bytes() == data:
                removals.append({"target": relative, "reason": "byte-identical to bundled Core asset"})
            else:
                preserved.append({"target": relative, "reason": "modified or no receipt"})
    else:
        for relative in sorted(manifest):
            target = root / relative
            digest = manifest[relative]
            recorded = (root / relative).exists() or target.is_symlink()
            if not recorded:
                continue
            if relative in PROJECT_FACT_SET and keep_project_facts:
                preserved.append({"target": relative, "reason": "project fact (keep_project_facts)"})
                continue
            if target.is_symlink():
                preserved.append({"target": relative, "reason": "symlink target"})
                continue
            if digest and target.is_file():
                current = "sha256:" + sha256_bytes(target.read_bytes())
                if current != digest:
                    preserved.append({"target": relative, "reason": "modified after install"})
                    continue
            removals.append({"target": relative, "reason": "receipt recorded and digest verified" if digest else "receipt recorded"})
        if keep_project_facts:
            for relative in sorted(PROJECT_FACT_SET):
                if (root / relative).is_file() and not any(item["target"] == relative for item in preserved):
                    preserved.append({"target": relative, "reason": "project fact"})
        known = {item["target"] for item in removals} | {item["target"] for item in preserved}
        for item in legacy_preserved:
            if item["target"] in known:
                continue
            if not (root / item["target"]).exists():
                continue
            preserved.append(item)
            known.add(item["target"])
    # The HEK version marker is HEK-owned; cover older receipts that did not
    # record it in the install manifest.
    version_path = root / HEK_VERSION_REL
    known_targets = {item["target"] for item in removals} | {item["target"] for item in preserved}
    if (
        version_path.is_file()
        and not version_path.is_symlink()
        and HEK_VERSION_REL not in known_targets
    ):
        removals.append({"target": HEK_VERSION_REL, "reason": "HEK version marker"})
    agent_state_path = root / AGENT_STATE_REL
    if (
        agent_state_path.is_file()
        and not agent_state_path.is_symlink()
        and AGENT_STATE_REL not in known_targets
    ):
        removals.append({"target": AGENT_STATE_REL, "reason": "agent onboarding state record"})
    # Never delete the git repository or .git internals.
    removals = [item for item in removals if item["target"] and not item["target"].startswith(".git/") and item["target"] != ".git"]
    actions = [
        Action(kind="delete", target=item["target"], reason=item["reason"])
        for item in removals
        if (root / item["target"]).exists() or (root / item["target"]).is_symlink()
    ]
    plan = Plan(project_root=str(root), status="preview", actions=actions)
    plan.warnings = warnings
    plan.plan_id = bind_plan(plan, root)
    extra_prune = sorted({item for item in prune_dirs if isinstance(item, str) and item})
    save_plan(
        root,
        plan,
        operation="uninstall.apply",
        extra={
            "removals": removals,
            "preserved": preserved,
            "keep_project_facts": keep_project_facts,
            "prune_dirs": extra_prune,
        },
    )
    return {
        "status": "preview",
        "exit_code": 0,
        "blocked": False,
        "plan_id": plan.plan_id,
        "plan": plan.to_dict(),
        "removals": removals,
        "preserved": preserved,
        "warnings": warnings,
        "prune_dirs": extra_prune,
        "degraded": not has_receipt,
    }


def _prune_empty_dirs(
    root: Path,
    targets: list[str] | None = None,
    extra_dirs: list[str] | None = None,
) -> list[str]:
    removed: list[str] = []
    protected = {root, root / ".hek", root / ".hek" / "state", root / ".git"}
    candidates: set[Path] = set()
    hek = root / ".hek"
    if hek.is_dir():
        for path in hek.rglob("*"):
            if path.is_dir() and not path.is_symlink():
                candidates.add(path)
    for target in targets or []:
        parent = (root / target).parent
        while parent != root and parent.is_relative_to(root):
            candidates.add(parent)
            parent = parent.parent
    for target in extra_dirs or []:
        if not isinstance(target, str) or not target:
            continue
        candidate = root / target
        if candidate == root or ".git" in candidate.parts:
            continue
        try:
            if candidate.is_dir() and not candidate.is_symlink() and candidate.resolve().is_relative_to(root.resolve()):
                candidates.add(candidate)
        except OSError:
            continue
    for path in sorted(candidates, key=lambda item: len(item.parts), reverse=True):
        if path in protected or not path.is_dir() or path.is_symlink():
            continue
        try:
            if not any(path.iterdir()):
                path.rmdir()
                removed.append(path.relative_to(root).as_posix())
        except OSError:
            continue
    return removed


def _emit_uninstall_event(root, plan_id):
    from ..events import emit_event

    emit_event(root, "project.updated", {"operation": "uninstall", "plan_id": plan_id})


def apply_uninstall(root: Path | str, plan_id: str) -> dict[str, Any]:
    root = Path(root)
    outcome = apply_stored_plan(root, plan_id, operation="uninstall.apply")
    if outcome.get("status") != "ok":
        return outcome
    extra = outcome.get("extra") or {}
    removed = [item["target"] for item in extra.get("removals", [])]
    pruned = _prune_empty_dirs(root, removed, extra.get("prune_dirs"))
    preserved = extra.get("preserved", [])
    record = {
        "schema_version": 1,
        "status": "uninstalled",
        "applied_at": utc_now(),
        "kit_version": KIT_VERSION,
        "plan_id": plan_id,
        "backup_id": outcome.get("backup_id"),
        "receipt_path": (outcome.get("receipt") or {}).get("receipt_path"),
        "removed": removed,
        "preserved": preserved,
        "pruned_dirs": pruned,
    }
    state_dir = root / ".hek" / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    write_json(state_dir / "uninstall.json", record)
    outcome["removed"] = removed
    outcome["preserved"] = preserved
    outcome["pruned_dirs"] = pruned
    outcome["receipt_record"] = UNINSTALL_RECORD_REL
    _emit_uninstall_event(root, plan_id)
    return outcome


__all__ = ["UNINSTALL_RECORD_REL", "apply_uninstall", "plan_uninstall"]
