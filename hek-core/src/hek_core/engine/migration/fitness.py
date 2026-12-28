"""Legacy .hek/fitness rules/checkers/scripts scanning and conversion to gates."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ...config import assets_root

MAPPING_REL = Path("migrations") / "gates-v2.json"


def _allowed_params(gate_id: str) -> set[str]:
    try:
        from ..gates.catalog import find_gate

        manifest = find_gate(gate_id)
        return {item.get("name") for item in manifest.get("parameters", []) if item.get("name")}
    except Exception:  # noqa: BLE001
        return set()
PARAM_LINE_RE = re.compile(r"^\s*([a-z_][a-z0-9_]*)\s*:\s*(-?\d+(?:\.\d+)?)\s*$", re.IGNORECASE)
HEADING_RE = re.compile(r"^\s*#+\s*(.+?)\s*$")


def load_mapping() -> dict[str, Any]:
    path = assets_root() / MAPPING_REL
    if not path.is_file():
        return {"schema_version": 1, "checkers": {}, "rules": {}}
    payload = json.loads(path.read_text(encoding="utf-8"))
    return payload if isinstance(payload, dict) else {"schema_version": 1, "checkers": {}, "rules": {}}


def _slug(value: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return cleaned or "rule"


def _extract_params(text: str) -> dict[str, Any]:
    params: dict[str, Any] = {}
    for line in text.splitlines():
        match = PARAM_LINE_RE.match(line.strip())
        if match:
            raw = match.group(2)
            params[match.group(1)] = int(float(raw)) if "." in raw else int(raw)
    return params


def _title(text: str, fallback: str) -> str:
    for line in text.splitlines():
        match = HEADING_RE.match(line)
        if match:
            return match.group(1)
    return fallback


def scan_legacy_fitness(root: Path) -> dict[str, Any]:
    """Scan ``.hek/fitness`` and map known assets to gate ids and custom gates."""
    root = Path(root)
    fitness = root / ".hek" / "fitness"
    mapping = load_mapping()
    checker_map: dict[str, dict[str, Any]] = mapping.get("checkers", {})
    rule_map: dict[str, list[str]] = mapping.get("rules", {})
    result: dict[str, Any] = {
        "fitness_present": fitness.is_dir(),
        "mapped_gates": {},
        "custom_gates": [],
        "manual_review": [],
        "archive_moves": [],
        "ledger_present": False,
        "legacy_executor_present": False,
        "rule_files": [],
        "script_files": [],
    }
    if not fitness.is_dir():
        return result
    archive_base = ".hek/state/migrations/archive/fitness"
    ledger = fitness / "verification-ledger.md"
    if ledger.is_file():
        result["ledger_present"] = True
        result["archive_moves"].append({"from": ".hek/fitness/verification-ledger.md", "to": f"{archive_base}/verification-ledger.md"})
    rules_dir = fitness / "rules"
    rule_params: dict[str, dict[str, Any]] = {}
    if rules_dir.is_dir():
        for path in sorted(rules_dir.glob("*.md")):
            text = path.read_text(encoding="utf-8", errors="replace")
            relative = path.relative_to(root).as_posix()
            result["rule_files"].append(relative)
            result["archive_moves"].append({"from": relative, "to": f"{archive_base}/rules/{path.name}"})
            params = _extract_params(text)
            rule_params[path.name] = params
            known = rule_map.get(path.name) or rule_map.get(_slug(path.stem) + ".md") or rule_map.get(path.stem)
            if known:
                for gate_id in known:
                    entry = result["mapped_gates"].setdefault(gate_id, {"enabled": True, "params": {}})
                    allowed = _allowed_params(gate_id)
                    for key, value in params.items():
                        if key in allowed:
                            entry["params"][key] = value
                continue
            slug = _slug(path.stem)
            custom_id = f"custom.{slug}"
            result["custom_gates"].append(
                {
                    "id": custom_id,
                    "title": _title(text, slug),
                    "enabled": True,
                    "tier": "normal",
                    "hard_gate": False,
                    "stages": ["review"],
                    "params": {},
                }
            )
            result["manual_review"].append(
                {
                    "id": f"fitness-rule:{slug}",
                    "kind": "rule",
                    "target": relative,
                    "message": f"custom legacy fitness rule mapped to {custom_id}; confirm conversion",
                }
            )
    scripts_dir = fitness / "scripts"
    if scripts_dir.is_dir():
        for path in sorted(scripts_dir.glob("*.py")):
            relative = path.relative_to(root).as_posix()
            result["script_files"].append(relative)
            result["archive_moves"].append({"from": relative, "to": f"{archive_base}/scripts/{path.name}"})
            if path.name == "fitness.py":
                result["legacy_executor_present"] = True
                continue
            stem = path.stem
            known_entry = checker_map.get(stem)
            if known_entry:
                gates_for_checker: list[str] = list(known_entry.get("gates", []))
                extracted = rule_params.get(f"{_slug(stem.replace('check_', ''))}.md") or {}
                for gate_id in gates_for_checker:
                    entry = result["mapped_gates"].setdefault(gate_id, {"enabled": True, "params": {}})
                    allowed = _allowed_params(gate_id)
                    for key, value in extracted.items():
                        if key in allowed:
                            entry["params"][key] = value
                    # Extracted parameters from checker script lines like MIN=80? best-effort skipped.
                continue
            slug = _slug(stem.replace("check_", ""))
            custom_id = f"custom.{slug}"
            result["custom_gates"].append(
                {
                    "id": custom_id,
                    "title": f"Legacy custom gate {slug}",
                    "command": f"python {archive_base}/scripts/{path.name}",
                    "enabled": True,
                    "tier": "normal",
                    "hard_gate": False,
                    "stages": ["review"],
                    "params": {},
                }
            )
            result["manual_review"].append(
                {
                    "id": f"fitness-script:{slug}",
                    "kind": "script",
                    "target": relative,
                    "message": f"custom legacy script mapped to {custom_id} (archived command); confirm conversion",
                }
            )
    # Other files under .hek/fitness (e.g. README, custom subdirs) are archived for safety.
    for path in sorted(fitness.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        if relative in result["rule_files"] or relative in result["script_files"] or relative == ".hek/fitness/verification-ledger.md":
            continue
        if relative == ".hek/fitness/README.md":
            continue
        result["archive_moves"].append({"from": relative, "to": f"{archive_base}/other/{path.relative_to(fitness).as_posix()}"})
    return result


def build_gates_config_from_legacy(existing: dict[str, Any] | None, scan: dict[str, Any]) -> dict[str, Any]:
    config: dict[str, Any]
    if isinstance(existing, dict):
        config = json.loads(json.dumps(existing))
    else:
        config = {"schema_version": 1, "preset": "standard", "auto_detect": True, "domains": {}, "gates": {}}
    config.setdefault("schema_version", 1)
    config.setdefault("preset", "standard")
    config.setdefault("auto_detect", True)
    config.setdefault("domains", {})
    gates = config.setdefault("gates", {})
    for gate_id, override in (scan.get("mapped_gates") or {}).items():
        existing_override = gates.get(gate_id) if isinstance(gates.get(gate_id), dict) else {}
        merged = dict(existing_override)
        merged.setdefault("enabled", override.get("enabled", True))
        params = dict(merged.get("params") or {})
        params.update(override.get("params") or {})
        if params:
            merged["params"] = params
        gates[gate_id] = merged
    custom_existing = list(config.get("custom_gates") or [])
    existing_ids = {item.get("id") for item in custom_existing if isinstance(item, dict)}
    for custom in scan.get("custom_gates") or []:
        if custom.get("id") not in existing_ids:
            custom_existing.append(custom)
            existing_ids.add(custom.get("id"))
    if custom_existing:
        config["custom_gates"] = custom_existing
    return config


__all__ = ["build_gates_config_from_legacy", "load_mapping", "scan_legacy_fitness"]
