"""Gate catalog loader.

The catalog is assembled from per-package manifests under
``hek-core/assets/gates/<domain>[/<stack>]/manifest.yaml`` (plus ``common``).
Every gate manifest is validated against ``gate-manifest.v1`` (fail-closed).
Unknown groups/stacks/gates raise :class:`CatalogError`.
"""

from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from ...config import assets_root
from ...contracts import validate
from ...kernel.yaml import YamlError, parse_yaml

KNOWN_GROUPS = ("common", "frontend", "backend")
RESERVED_PACKAGES = ("_template", "presets")
CATALOG_REL = Path("gates")


class CatalogError(ValueError):
    """Raised when the gate catalog is missing, malformed or filtered invalidly."""


def _gate_from_manifest(manifest: dict[str, Any], package: str) -> dict[str, Any]:
    gate = dict(manifest)
    gate.setdefault("tier", gate.get("tier_default"))
    gate.setdefault("hard_gate", gate.get("hard_gate_default"))
    gate["group"] = gate.get("domain", package.split(".")[0])
    gate["package"] = package
    return gate


@lru_cache(maxsize=16)
def _load_packages_cached(
    base_text: str,
) -> tuple[
    tuple[dict[str, Any], ...],
    frozenset[str],
    frozenset[str],
    tuple[tuple[str, str], ...],
]:
    base = Path(base_text)
    packages: list[dict[str, Any]] = []
    groups: set[str] = set()
    stacks: set[str] = set()
    digests: dict[str, str] = {}
    for manifest_path in sorted(base.rglob("manifest.yaml")):
        relative = manifest_path.relative_to(base)
        parts = relative.parts
        if any(part in RESERVED_PACKAGES for part in parts[:-1]):
            continue
        try:
            payload = parse_yaml(manifest_path.read_text(encoding="utf-8"))
        except (OSError, YamlError) as exc:
            raise CatalogError(f"invalid gate package manifest {relative}: {exc}") from exc
        if not isinstance(payload, dict):
            raise CatalogError(f"gate package manifest must be a mapping: {relative}")
        if payload.get("schema_version") != 1:
            raise CatalogError(f"gate package manifest must be schema_version 1: {relative}")
        package_name = str(payload.get("package") or ".".join(parts[:-1]))
        raw_gates = payload.get("gates")
        if not isinstance(raw_gates, list):
            raise CatalogError(f"gate package manifest gates must be a list: {relative}")
        if not raw_gates:
            continue
        for raw in raw_gates:
            if not isinstance(raw, dict):
                raise CatalogError(f"gate manifest entry must be a mapping in {relative}")
            errors = validate("gate-manifest.v1", raw)
            if errors:
                raise CatalogError(f"invalid gate manifest {raw.get('id', '?')}: " + "; ".join(errors))
            gate = _gate_from_manifest(raw, package_name)
            groups.add(gate["group"])
            for stack in gate.get("stacks", []):
                stacks.add(stack)
            packages.append(gate)
        digests[relative.as_posix()] = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    if not packages:
        raise CatalogError(f"no gate packages found under {base}")
    return (
        tuple(dict(item) for item in packages),
        frozenset(groups),
        frozenset(stacks),
        tuple(sorted(digests.items())),
    )


def _load_packages(root: Path | None = None) -> tuple[list[dict[str, Any]], set[str], set[str], dict[str, str]]:
    base = (root or assets_root()) / CATALOG_REL
    if not base.is_dir():
        raise CatalogError(f"gate catalog directory not found: {base}")
    items, groups, stacks, digest_items = _load_packages_cached(str(base))
    return (
        [dict(item) for item in items],
        set(groups),
        set(stacks),
        dict(digest_items),
    )


def _known_stacks(root: Path | None = None) -> set[str]:
    base = (root or assets_root()) / CATALOG_REL
    stacks: set[str] = set()
    if not base.is_dir():
        return stacks
    for manifest_path in base.rglob("manifest.yaml"):
        parts = manifest_path.relative_to(base).parts
        if any(part in RESERVED_PACKAGES for part in parts[:-1]):
            continue
        if len(parts) >= 3 and parts[0] in ("frontend", "backend"):
            stacks.add(parts[1])
    return stacks


def manifests(*, root: Path | None = None) -> list[dict[str, Any]]:
    items, _groups, _stacks, _digests = _load_packages(root)
    return items


def catalog_digest(root: Path | None = None) -> str:
    _items, _groups, _stacks, digests = _load_packages(root)
    payload = json.dumps(sorted(digests.items()), separators=(",", ":"), sort_keys=True).encode("utf-8")
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def find_gate(gate_id: str, *, root: Path | None = None) -> dict[str, Any]:
    for gate in manifests(root=root):
        if gate.get("id") == gate_id:
            return gate
    raise CatalogError(f"unknown gate: {gate_id}")


def _matches_stack(gate: dict[str, Any], stack: str) -> bool:
    stacks = gate.get("stacks") or []
    return not stacks or stack in stacks


def catalog(
    *,
    group: str | None = None,
    stack: str | None = None,
    category: str | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    items, groups, stacks, _digests = _load_packages(root)
    known_groups = groups | set(KNOWN_GROUPS)
    known_stacks = stacks | _known_stacks(root)
    if group is not None and group not in known_groups:
        raise CatalogError(f"unknown gate group: {group}")
    if stack is not None and stack not in known_stacks:
        raise CatalogError(f"unknown gate stack: {stack}")
    grouped: dict[str, list[dict[str, Any]]] = {name: [] for name in KNOWN_GROUPS}
    for gate in items:
        gate_group = gate.get("group", "common")
        if group and gate_group != group:
            continue
        if stack and gate_group != "common" and not _matches_stack(gate, stack):
            continue
        if category and gate.get("category") != category:
            continue
        grouped.setdefault(gate_group, []).append(gate)
    result_groups: list[dict[str, Any]] = []
    for group_id in KNOWN_GROUPS:
        gates = grouped.get(group_id, [])
        if not gates:
            continue
        group_stacks = sorted({stack_id for gate in gates for stack_id in gate.get("stacks", [])})
        result_groups.append(
            {
                "id": group_id,
                "title": {"common": "通用门禁", "frontend": "前端门禁", "backend": "后端门禁"}.get(group_id, group_id),
                "stacks": group_stacks,
                "gates": gates,
            }
        )
    # Any extension package group that is not one of the three primary groups.
    for group_id in sorted(set(grouped) - set(KNOWN_GROUPS)):
        gates = grouped[group_id]
        if gates:
            result_groups.append({"id": group_id, "title": group_id, "stacks": [], "gates": gates})
    return {
        "schema_version": 1,
        "groups": result_groups,
        "total_gates": sum(len(item["gates"]) for item in result_groups),
        "catalog_digest": catalog_digest(root),
    }


def load_catalog(root: Path | None = None) -> dict[str, Any]:
    return catalog(root=root)


def gate_count(payload: dict[str, Any]) -> int:
    total = 0
    for group in payload.get("groups", []):
        total += len(group.get("gates", []))
    return total


def detect_stacks(project_root: Path | str) -> dict[str, Any]:
    """Detect project domains/stacks from repository file facts."""
    root = Path(project_root)
    detected: list[dict[str, Any]] = []
    evidence: list[str] = []

    def add(domain: str, stack: str, reason: str) -> None:
        if not any(item["domain"] == domain and item["stack"] == stack for item in detected):
            detected.append({"domain": domain, "stack": stack})
        if reason not in evidence:
            evidence.append(reason)

    if any((root / name).is_file() for name in ("pom.xml", "build.gradle", "build.gradle.kts")):
        add("backend", "java", "java build file")
    if (root / "pyproject.toml").is_file() or (root / "requirements.txt").is_file():
        add("backend", "python", "python project file")
    package_json = root / "package.json"
    if package_json.is_file():
        try:
            payload = json.loads(package_json.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            payload = {}
        deps = {}
        for key in ("dependencies", "devDependencies", "peerDependencies"):
            if isinstance(payload.get(key), dict):
                deps.update(payload[key])
        if "vue" in deps or any((root / name).exists() for name in ("vite.config.ts", "vite.config.js")):
            if "vue" in deps or (root / "src" / "App.vue").exists():
                add("frontend", "vue", "package.json vue dependency")
        if "react" in deps or "next" in deps:
            add("frontend", "react", "package.json react dependency")
        if not any(item["domain"] == "frontend" for item in detected):
            if (root / "src" / "App.vue").exists():
                add("frontend", "vue", "src/App.vue")
            elif any((root / "src").glob("**/*.tsx")) if (root / "src").is_dir() else False:
                add("frontend", "react", "src/**/*.tsx")
    return {"project_root": str(root), "detected": detected, "evidence": evidence, "domains": _domains_map(detected)}


def _domains_map(detected: list[dict[str, Any]]) -> dict[str, Any]:
    domains: dict[str, Any] = {}
    for item in detected:
        domain = item["domain"]
        stack = item["stack"]
        if domain not in domains:
            domains[domain] = {"stack": stack}
        elif domains[domain]["stack"] != stack and stack not in str(domains[domain].get("stack", "")).split(","):
            existing = domains[domain]["stack"]
            domains[domain]["stack"] = f"{existing},{stack}"
    return domains


__all__ = [
    "CatalogError",
    "KNOWN_GROUPS",
    "catalog",
    "catalog_digest",
    "detect_stacks",
    "find_gate",
    "gate_count",
    "load_catalog",
    "manifests",
]
