"""Core release version snapshots and upgrade snapshots pushed to Agents.

Each Core release can carry a deterministic snapshot of its project-facing
assets and contracts.  During project upgrade/reinstall, Core diffs the old
installed manifest against the target snapshot and persists the result in the
project so the handed-off Agent can identify exactly which Core assets changed.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .. import API_SCHEMA_VERSION, KIT_VERSION
from ..adapters.assets.manifest import asset_manifest
from ..adapters.storage.jsonio import read_json
from ..config import assets_root, package_root
from ..kernel.versioning import compare_versions, parse_version, source_fingerprint

SNAPSHOT_SCHEMA_VERSION = 1
SNAPSHOT_DIRNAME = "version_snapshots"
VERSION_SNAPSHOT_REL = ".hek/state/version-snapshot.json"
UPGRADE_SNAPSHOT_REL = ".hek/state/upgrade-snapshot.json"
KIT_IDENTITY_REL = ".hek/state/kit-identity.json"


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def snapshots_dir() -> Path:
    """Directory containing bundled per-Core-version snapshot JSON files."""
    return package_root() / SNAPSHOT_DIRNAME


def snapshot_path(version: str) -> Path:
    return snapshots_dir() / f"{version}.json"


def contracts_manifest() -> dict[str, str]:
    """Deterministic manifest of shipped contract schemas/diagnostics (not .py)."""
    root = package_root() / "contracts"
    manifest: dict[str, str] = {}
    if not root.is_dir():
        return manifest
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        relative = path.relative_to(root)
        if "__pycache__" in relative.parts or path.suffix in (".py", ".pyc", ".pyo"):
            continue
        manifest[relative.as_posix()] = _sha256_bytes(path.read_bytes())
    return manifest


def _snapshot_digest(snapshot: dict[str, Any]) -> str:
    payload = {key: value for key, value in snapshot.items() if key != "snapshot_digest"}
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return "sha256:" + _sha256_bytes(encoded)


def verify_snapshot_digest(snapshot: dict[str, Any]) -> bool:
    digest = snapshot.get("snapshot_digest")
    return isinstance(digest, str) and digest == _snapshot_digest(snapshot)


def build_snapshot(
    version: str | None = None,
    *,
    assets_dir: Path | None = None,
    contracts_dir: Path | None = None,
) -> dict[str, Any]:
    """Build a deterministic snapshot for a Core version from live assets/contracts."""
    effective = str(version or KIT_VERSION)
    # Lazy import avoids an onboarding.service <-> version_snapshot import cycle.
    from .onboarding.service import kit_fingerprint, shipped_kit_assets, shipped_kit_manifest

    shipped = shipped_kit_assets()
    kit_files = shipped_kit_manifest()
    kit_files[".hek/VERSION"] = "sha256:" + _sha256_bytes((effective + "\n").encode("utf-8"))
    assets = asset_manifest(assets_dir) if assets_dir is not None else asset_manifest()
    contracts = contracts_manifest() if contracts_dir is None else _contracts_manifest_from(contracts_dir)
    snapshot: dict[str, Any] = {
        "schema_version": SNAPSHOT_SCHEMA_VERSION,
        "core_version": effective,
        "kit_version": effective,
        "api_schema_version": API_SCHEMA_VERSION,
        "kit_storage": "core",
        "kit_files_are_logical": True,
        "engineering_skill": {
            "hosted_by": "hek-core",
            "resource": "hek://skill/engineering",
            "tool": "hek_skill_read",
            "materialized_in_project": False,
        },
        "source_fingerprint": kit_fingerprint(shipped),
        "assets_fingerprint": source_fingerprint(assets_dir) if assets_dir is not None else source_fingerprint(assets_root()),
        "assets": dict(sorted(assets.items())),
        "kit_files": dict(sorted(kit_files.items())),
        "contracts": dict(sorted(contracts.items())),
    }
    snapshot["snapshot_digest"] = _snapshot_digest(snapshot)
    return snapshot


def _contracts_manifest_from(root: Path) -> dict[str, str]:
    manifest: dict[str, str] = {}
    if not root.is_dir():
        return manifest
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        relative = path.relative_to(root)
        if "__pycache__" in relative.parts or path.suffix in (".py", ".pyc", ".pyo"):
            continue
        manifest[relative.as_posix()] = _sha256_bytes(path.read_bytes())
    return manifest


def snapshot_json(snapshot: dict[str, Any]) -> str:
    return json.dumps(snapshot, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def write_bundled_snapshot(version: str | None = None, *, snapshots_root: Path | None = None) -> Path:
    snapshot = build_snapshot(version)
    directory = snapshots_root or snapshots_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{snapshot['core_version']}.json"
    path.write_text(snapshot_json(snapshot), encoding="utf-8")
    return path


def load_snapshot(version: str) -> dict[str, Any] | None:
    path = snapshot_path(version)
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict) or payload.get("core_version") != version:
        return None
    return payload


def _diff_manifests(old: dict[str, str] | None, new: dict[str, str]) -> dict[str, Any]:
    if old is None:
        return {
            "available": False,
            "added": [],
            "modified": [],
            "removed": [],
            "unchanged": 0,
            "counts": {"added": 0, "modified": 0, "removed": 0, "unchanged": 0},
        }
    old_keys = set(old)
    new_keys = set(new)
    added = sorted(new_keys - old_keys)
    removed = sorted(old_keys - new_keys)
    modified = sorted(key for key in (new_keys & old_keys) if old.get(key) != new.get(key))
    unchanged = len(new_keys & old_keys) - len(modified)
    return {
        "available": True,
        "added": added,
        "modified": modified,
        "removed": removed,
        "unchanged": unchanged,
        "counts": {
            "added": len(added),
            "modified": len(modified),
            "removed": len(removed),
            "unchanged": unchanged,
        },
    }


def _read_release_migrations(from_version: str, to_version: str) -> list[dict[str, Any]]:
    path = assets_root() / "migrations" / "releases.json"
    if not path.is_file():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    entries = payload.get("releases") if isinstance(payload, dict) else payload
    if not isinstance(entries, list):
        return []
    try:
        from_key = parse_version(from_version)
        to_key = parse_version(to_version)
    except ValueError:
        return []
    matched: list[dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        raw_version = entry.get("version") or entry.get("to_version") or entry.get("target_version")
        if not isinstance(raw_version, str):
            continue
        try:
            entry_key = parse_version(raw_version)
        except ValueError:
            continue
        if compare_versions(from_key, entry_key) < 0 and compare_versions(entry_key, to_key) <= 0:
            matched.append(dict(entry))
    matched.sort(key=lambda item: str(item.get("version") or item.get("to_version") or item.get("target_version") or ""))
    return matched


def _old_manifest(root: Path, from_version: str) -> tuple[dict[str, str] | None, dict[str, Any], str]:
    """Best-effort old project manifest: project snapshot -> kit-identity -> bundled snapshot."""
    if from_version:
        project_snapshot_path = root / VERSION_SNAPSHOT_REL
        if project_snapshot_path.is_file():
            try:
                payload = read_json(project_snapshot_path)
            except (OSError, ValueError):
                payload = None
            if (
                isinstance(payload, dict)
                and payload.get("core_version") == from_version
                and isinstance(payload.get("kit_files"), dict)
            ):
                return dict(payload["kit_files"]), payload, "project-snapshot"
        identity_path = root / KIT_IDENTITY_REL
        if identity_path.is_file():
            try:
                identity = read_json(identity_path)
            except (OSError, ValueError):
                identity = None
            if isinstance(identity, dict) and isinstance(identity.get("files"), dict):
                files = {
                    str(key): str(value)
                    for key, value in identity["files"].items()
                    if isinstance(key, str) and isinstance(value, str)
                }
                synthetic = {
                    "schema_version": SNAPSHOT_SCHEMA_VERSION,
                    "core_version": from_version,
                    "kit_version": str(identity.get("kit_version") or from_version),
                    "source_fingerprint": identity.get("source_fingerprint"),
                    "kit_files": dict(sorted(files.items())),
                    "contracts": None,
                    "snapshot_digest": None,
                }
                return files, synthetic, "project-kit-identity"
        
        bundled = load_snapshot(from_version)
        if bundled is not None and isinstance(bundled.get("kit_files"), dict):
            return (
                {str(key): str(value) for key, value in bundled["kit_files"].items()},
                bundled,
                "bundled-snapshot",
            )
    return None, {}, "unavailable"


def build_upgrade_snapshot(
    root: Path | str,
    from_version: str,
    to_version: str | None = None,
    *,
    mode: str = "upgrade",
) -> dict[str, Any]:
    """Build the old->new snapshot diff pushed to the Agent after an update."""
    root = Path(root)
    target_version = str(to_version or KIT_VERSION)
    old_version = str(from_version or "")
    to_snapshot = build_snapshot(target_version)
    old_kit_files, from_snapshot, baseline_source = _old_manifest(root, old_version)
    old_contracts = (
        from_snapshot.get("contracts")
        if isinstance(from_snapshot.get("contracts"), dict)
        else None
    )
    changes = {
        "kit_files": _diff_manifests(old_kit_files, to_snapshot["kit_files"]),
        "contracts": _diff_manifests(old_contracts, to_snapshot["contracts"]),
    }
    migrations = _read_release_migrations(old_version, target_version)
    summary = {
        "from_version": old_version,
        "to_version": target_version,
        "baseline_source": baseline_source,
        "baseline_available": old_kit_files is not None,
        "kit_files": changes["kit_files"]["counts"],
        "contracts": changes["contracts"]["counts"],
        "release_migrations": len(migrations),
    }
    upgrade: dict[str, Any] = {
        "schema_version": SNAPSHOT_SCHEMA_VERSION,
        "kind": "hek-upgrade-snapshot",
        "mode": mode,
        "from_version": old_version,
        "to_version": target_version,
        "baseline_source": baseline_source,
        "baseline_available": old_kit_files is not None,
        "from_snapshot": from_snapshot or None,
        "to_snapshot": to_snapshot,
        "changes": changes,
        "release_migrations": migrations,
        "summary": summary,
        "agent_notes": [
            "All .hek/kit/** keys in from_snapshot/to_snapshot/changes are logical Core-hosted asset paths, not files materialized in the project; never try to read them from disk.",
            "Read the engineering Skill only through HEK MCP: call hek_skill_read or read resource hek://skill/engineering (and hek://skill/engineering/<relative path>).",
        ],
    }
    upgrade["snapshot_digest"] = _snapshot_digest(upgrade)
    return upgrade


def upgrade_snapshot_json(upgrade: dict[str, Any]) -> str:
    return json.dumps(upgrade, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def load_upgrade_snapshot(root: Path | str) -> dict[str, Any] | None:
    path = Path(root) / UPGRADE_SNAPSHOT_REL
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def describe_upgrade_snapshot(upgrade: dict[str, Any]) -> str:
    summary = upgrade.get("summary") if isinstance(upgrade.get("summary"), dict) else {}
    from_version = str(upgrade.get("from_version") or summary.get("from_version") or "unknown")
    to_version = str(upgrade.get("to_version") or summary.get("to_version") or KIT_VERSION)
    parts = [f"{from_version} -> {to_version}"]
    kit_counts = changes_counts(upgrade, "kit_files")
    if upgrade.get("baseline_available"):
        parts.append(
            "kit files: +%d ~%d -%d" % (kit_counts["added"], kit_counts["modified"], kit_counts["removed"])
        )
        contract_counts = changes_counts(upgrade, "contracts")
        if contract_counts["available"]:
            parts.append(
                "contracts: +%d ~%d -%d"
                % (contract_counts["added"], contract_counts["modified"], contract_counts["removed"])
            )
        else:
            parts.append("contracts: baseline unavailable")
    else:
        parts.append("old manifest unavailable; use target snapshot + hek_project_check")
    migration_count = int(summary.get("release_migrations") or 0)
    if migration_count:
        parts.append(f"release migrations: {migration_count}")
    return "; ".join(parts)


def changes_counts(upgrade: dict[str, Any], section: str) -> dict[str, Any]:
    changes = upgrade.get("changes") if isinstance(upgrade.get("changes"), dict) else {}
    entry = changes.get(section) if isinstance(changes.get(section), dict) else {}
    counts = entry.get("counts") if isinstance(entry.get("counts"), dict) else {}
    result: dict[str, Any] = {
        "available": bool(entry.get("available")),
        "added": int(counts.get("added") or 0),
        "modified": int(counts.get("modified") or 0),
        "removed": int(counts.get("removed") or 0),
        "unchanged": int(counts.get("unchanged") or 0),
    }
    return result


__all__ = [
    "KIT_IDENTITY_REL",
    "SNAPSHOT_DIRNAME",
    "SNAPSHOT_SCHEMA_VERSION",
    "UPGRADE_SNAPSHOT_REL",
    "VERSION_SNAPSHOT_REL",
    "build_snapshot",
    "build_upgrade_snapshot",
    "changes_counts",
    "contracts_manifest",
    "describe_upgrade_snapshot",
    "load_snapshot",
    "load_upgrade_snapshot",
    "snapshot_json",
    "snapshot_path",
    "snapshots_dir",
    "upgrade_snapshot_json",
    "verify_snapshot_digest",
    "write_bundled_snapshot",
]
