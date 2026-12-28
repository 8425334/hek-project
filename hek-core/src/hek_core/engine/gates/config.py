"""Gate configuration parsing, preset merging, validation and effective resolution."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from ...adapters.storage.jsonio import read_json, write_json
from ...config import assets_root, global_dir
from ...contracts import validate
from ...kernel.apply import bind_plan
from ...kernel.diagnostics import BLOCKED, WARNING, Diagnostic
from ...kernel.operation import Action, Plan
from ...kernel.yaml import YamlError, dump_yaml, parse_yaml
from ...kernel.versioning import utc_now
from .catalog import CatalogError, catalog_digest, detect_stacks, manifests

GATES_CONFIG_REL = ".hek/project/gates.yaml"
APPROVALS_DIR = ".hek/state/approvals"
DEFAULT_PRESET = "standard"
GLOBAL_GATES_DIRNAME = "gates-config"
GLOBAL_GATES_FILE = "gates.yaml"
WORKSPACE_GATES_DIRNAME = "workspaces"
WORKSPACE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")


def global_gates_root() -> Path:
    return global_dir() / GLOBAL_GATES_DIRNAME


def global_gates_config_path() -> Path:
    return global_gates_root() / GLOBAL_GATES_FILE


def load_global_gates_config() -> dict[str, Any] | None:
    path = global_gates_config_path()
    if not path.is_file():
        return None
    try:
        data = parse_yaml(path.read_text(encoding="utf-8"))
    except (OSError, YamlError) as exc:
        raise GatesConfigError("gates.config-invalid", f"cannot parse global gates config: {exc}") from exc
    if not isinstance(data, dict):
        raise GatesConfigError("gates.config-invalid", "global gates config must be a mapping")
    if data.get("schema_version") != 1:
        raise GatesConfigError("schema.unsupported", f"unsupported global gates schema_version: {data.get('schema_version')!r}")
    return data


def validate_global_config(config: dict[str, Any]) -> list[str]:
    errors = validate_config(config)
    if config.get("custom_gates"):
        errors.append("global gates config must not define custom_gates")
    return errors


class GatesConfigError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def load_gates_config(root: Path) -> dict[str, Any]:
    path = Path(root) / GATES_CONFIG_REL
    if not path.is_file():
        return {"schema_version": 1, "preset": DEFAULT_PRESET, "gates": {}}
    try:
        data = parse_yaml(path.read_text(encoding="utf-8"))
    except (OSError, YamlError) as exc:
        raise GatesConfigError("gates.config-invalid", f"cannot parse gates.yaml: {exc}") from exc
    if not isinstance(data, dict):
        raise GatesConfigError("gates.config-invalid", "gates.yaml must be a mapping")
    if data.get("schema_version") != 1:
        raise GatesConfigError("schema.unsupported", f"unsupported gates.yaml schema_version: {data.get('schema_version')!r}")
    return data


def validate_config(config: dict[str, Any]) -> list[str]:
    errors = validate("gates-config.v1", config)
    if errors:
        return errors
    domains = config.get("domains") or {}
    if not isinstance(domains, dict):
        return ["domains must be a mapping"]
    known_packages = {gate.get("package") for gate in manifests()}
    known_stacks = {stack for gate in manifests() for stack in gate.get("stacks", [])}
    for domain_name, value in domains.items():
        if domain_name not in ("common", "frontend", "backend"):
            errors.append(f"unknown domain in gates.yaml: {domain_name}")
            continue
        if not isinstance(value, dict):
            errors.append(f"domain {domain_name} must be a mapping")
            continue
        stacks_value = value.get("stack")
        if stacks_value is None:
            continue
        stack_names = [part.strip() for part in str(stacks_value).split(",") if part.strip()]
        for stack in stack_names:
            if stack not in known_stacks:
                errors.append(f"unknown stack in gates.yaml: {stack}")
            elif not any(package and package.startswith(f"{domain_name}.{stack}") for package in known_packages):
                errors.append(f"stack {stack} does not belong to domain {domain_name}")
    return errors


def _preset_path(name: str) -> Path:
    return assets_root() / "gates" / "presets" / f"{name}.yaml"


def load_preset(name: str = DEFAULT_PRESET) -> dict[str, Any]:
    path = _preset_path(name)
    if not path.is_file():
        path = _preset_path(DEFAULT_PRESET)
    if not path.is_file():
        return {"schema_version": 1, "preset": DEFAULT_PRESET, "defaults": {}, "gates": {}}
    data = parse_yaml(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise GatesConfigError("gates.config-invalid", f"invalid preset file: {path}")
    data["preset"] = name if path.stem == name else DEFAULT_PRESET
    return data


def _profile_stacks(root: Path) -> list[str]:
    path = Path(root) / ".hek" / "project" / "profile.yaml"
    if not path.is_file():
        return []
    try:
        data = parse_yaml(path.read_text(encoding="utf-8"))
    except (OSError, YamlError):
        return []
    if not isinstance(data, dict):
        return []
    raw = data.get("stack")
    if isinstance(raw, str):
        items = raw.split(",")
    elif isinstance(raw, list):
        items = [str(item) for item in raw]
    else:
        return []
    return [item.strip() for item in items if item.strip()]


def _stack_domains() -> dict[str, str]:
    mapping: dict[str, str] = {}
    for gate in manifests():
        domain = gate.get("domain")
        if domain not in ("frontend", "backend"):
            continue
        for stack in gate.get("stacks", []) or []:
            mapping.setdefault(str(stack), str(domain))
    return mapping


def _active_stacks(config: dict[str, Any], root: Path) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {"frontend": [], "backend": []}
    declared = config.get("domains") or {}
    if declared:
        for domain_name, value in declared.items():
            if domain_name in result and isinstance(value, dict) and value.get("stack"):
                for stack in str(value["stack"]).split(","):
                    stack = stack.strip()
                    if stack and stack not in result[domain_name]:
                        result[domain_name].append(stack)
        return result
    if config.get("auto_detect", True):
        detected = detect_stacks(root).get("domains", {})
        for domain_name, value in detected.items():
            if domain_name in result and isinstance(value, dict):
                for stack in str(value.get("stack", "")).split(","):
                    stack = stack.strip()
                    if stack and stack not in result[domain_name]:
                        result[domain_name].append(stack)
        # Fall back to explicit project facts when file-based detection finds
        # nothing for a domain (for example a plain ``javac`` project with no
        # pom.xml/build.gradle but ``stack: [java]`` in profile.yaml).
        missing_domains = [name for name in ("frontend", "backend") if not result[name]]
        if missing_domains:
            domains = _stack_domains()
            for stack in _profile_stacks(root):
                domain_name = domains.get(stack)
                if domain_name in missing_domains and stack not in result[domain_name]:
                    result[domain_name].append(stack)
    return result


def _param_default_map(preset: dict[str, Any]) -> dict[str, Any]:
    defaults = preset.get("defaults") or {}
    return {
        "minimum_percent": defaults.get("coverage_minimum_percent", 80),
        "max_params": defaults.get("java_max_parameters", 4),
        "max_lines": defaults.get("component_max_lines", 300),
        "max_props": defaults.get("component_max_props", 8),
        "max_js_gzip_kb": defaults.get("bundle_max_js_gzip_kb", 512),
        "max_input_bytes": defaults.get("context_max_input_bytes", 262144),
    }


def _validate_param(gate_id: str, definition: dict[str, Any], name: str, value: Any) -> str | None:
    expected = definition.get("type", "string")
    if expected == "integer":
        if not isinstance(value, int) or isinstance(value, bool):
            return f"{gate_id}: parameter {name} must be an integer"
        if "minimum" in definition and value < definition["minimum"]:
            return f"{gate_id}: parameter {name} must be >= {definition['minimum']}"
        if "maximum" in definition and value > definition["maximum"]:
            return f"{gate_id}: parameter {name} must be <= {definition['maximum']}"
    elif expected == "number":
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return f"{gate_id}: parameter {name} must be a number"
    elif expected == "boolean":
        if not isinstance(value, bool):
            return f"{gate_id}: parameter {name} must be a boolean"
    elif expected == "string":
        if not isinstance(value, str):
            return f"{gate_id}: parameter {name} must be a string"
    elif expected == "list[string]":
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            return f"{gate_id}: parameter {name} must be a list of strings"
    elif expected == "list[integer]":
        if not isinstance(value, list) or not all(isinstance(item, int) and not isinstance(item, bool) for item in value):
            return f"{gate_id}: parameter {name} must be a list of integers"
    return None


def _relaxes_param(name: str, manifest_default: Any, preset_default: Any, value: Any) -> bool:
    baseline = manifest_default if manifest_default is not None else preset_default
    if baseline is None or value is None:
        return False
    if not isinstance(baseline, (int, float)) or isinstance(baseline, bool):
        return False
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    if name in ("minimum_percent",):
        return value < baseline
    if name.startswith("max_") or name.endswith("_limit"):
        return value > baseline
    return False


# Thresholds whose relaxation is a high-risk change.
RELAXABLE_PARAMS = {"minimum_percent", "max_params", "max_lines", "max_props", "max_js_gzip_kb", "max_input_bytes", "max_class_lines", "max_method_lines"}


def config_digest(config: dict[str, Any]) -> str:
    """Digest of the proposed project gate configuration (for gate_config approval)."""
    payload = json.dumps(config, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def _verify_gate_config_approval(root: Path, digest: str) -> tuple[bool, str | None]:
    """Verify a digest-bound GUI gate_config approval record exists."""
    from ..approval.center import verify_scope_approval

    result = verify_scope_approval(Path(root), scope="gate_config", digest=digest)
    if result["ok"]:
        record = result.get("record") or {}
        return True, record.get("approval_id")
    return False, None


def _custom_gate_manifest(custom: dict[str, Any]) -> dict[str, Any]:
    gate_id = custom.get("id", "")
    stages = custom.get("stages") or ([custom["stage"]] if custom.get("stage") else ["review", "sync"])
    return {
        "id": gate_id,
        "version": 1,
        "title": custom.get("title") or gate_id,
        "description": custom.get("title") or gate_id,
        "domain": "custom",
        "stacks": [],
        "category": "custom",
        "status": "stable",
        "tier_default": custom.get("tier", "normal"),
        "stages": list(stages),
        "hard_gate_default": bool(custom.get("hard_gate", False)),
        "configurable": True,
        "parameters": [],
        "path_scope": list(custom.get("path_scope", [])),
        "runtime": {
            "type": "command" if custom.get("command") else "builtin",
            "command": custom.get("command"),
            "entry": "custom.command",
            "success_pattern": custom.get("pattern"),
            "timeout": 300,
        },
        "tool_requirements": [],
        "depends_on": [],
        "conflicts": [],
        "presets": ["standard", "regulated", "experimental", "light"],
        "group": "custom",
        "package": "custom",
        "tier": custom.get("tier", "normal"),
        "hard_gate": bool(custom.get("hard_gate", False)),
        "custom": True,
    }


def _merge_gate_override(base: dict[str, Any] | None, override: dict[str, Any] | None) -> dict[str, Any]:
    """Field-level merge: override wins; params dicts merge by key."""
    merged: dict[str, Any] = dict(base or {})
    for key, value in (override or {}).items():
        if key == "params" and isinstance(value, dict):
            params = dict(merged.get("params") or {})
            params.update(value)
            merged["params"] = params
        else:
            merged[key] = value
    return merged


def _merge_overrides(*layers: dict[str, Any]) -> dict[str, Any]:
    """Merge override layers in ascending priority (later layers win)."""
    merged: dict[str, Any] = {}
    keys: set[str] = set()
    for layer in layers:
        keys.update(layer)
    for gate_id in sorted(keys):
        combined: dict[str, Any] = {}
        for layer in layers:
            value = layer.get(gate_id)
            if isinstance(value, dict):
                combined = _merge_gate_override(combined, value)
        if combined:
            merged[gate_id] = combined
    return merged


def _layer_gates_risk(
    config: dict[str, Any], *, layer: str
) -> tuple[list[str], list[dict[str, Any]]]:
    """Validate override ids/params and detect high-risk entries in a config layer."""
    errors: list[str] = []
    high_risk: list[dict[str, Any]] = []
    preset_name = str(config.get("preset") or DEFAULT_PRESET)
    preset = load_preset(preset_name)
    defaults = _param_default_map(preset)
    by_id = {gate["id"]: gate for gate in manifests()}
    for gate_id, override in sorted((config.get("gates") or {}).items()):
        gate = by_id.get(gate_id)
        if gate is None:
            errors.append(f"unknown gate in {layer} gates config: {gate_id}")
            continue
        if not isinstance(override, dict):
            errors.append(f"{gate_id}: override must be a mapping")
            continue
        if gate.get("configurable") is False and any(
            key in override for key in ("enabled", "tier", "hard_gate", "params")
        ):
            errors.append(f"gate is not configurable: {gate_id}")
        presets_list = gate.get("presets", ["standard"])
        preset_enabled = (
            "standard" in presets_list
            or preset_name in presets_list
            or gate.get("domain") == "custom"
        )
        reasons: list[str] = []
        if "enabled" in override:
            if gate.get("hard_gate_default") and override["enabled"] is False and preset_enabled:
                reasons.append("disables default hard gate")
        if "hard_gate" in override and gate.get("hard_gate_default") and override["hard_gate"] is False:
            reasons.append("relaxes hard_gate")
        definitions = {d.get("name"): d for d in gate.get("parameters", [])}
        for name, value in (override.get("params") or {}).items():
            if name == "command" and isinstance(value, str):
                continue
            if name not in definitions:
                errors.append(f"{gate_id}: unknown parameter {name}")
                continue
            problem = _validate_param(gate_id, definitions[name], name, value)
            if problem:
                errors.append(problem)
                continue
            if name in RELAXABLE_PARAMS and _relaxes_param(
                name, definitions[name].get("default"), defaults.get(name), value
            ):
                reasons.append(f"relaxes parameter {name} ({value})")
        if reasons:
            high_risk.append({"gate_id": gate_id, "reasons": reasons, "layer": layer})
    return errors, high_risk


def global_gates_risk(config: dict[str, Any]) -> tuple[list[str], list[dict[str, Any]]]:
    """Validate override ids/params and detect high-risk entries in a global config."""
    return _layer_gates_risk(config, layer="global")


def workspace_gates_risk(config: dict[str, Any]) -> tuple[list[str], list[dict[str, Any]]]:
    """Validate override ids/params and detect high-risk entries in a workspace config."""
    return _layer_gates_risk(config, layer="workspace")


def _global_approval_path(digest: str) -> Path:
    hex_digest = digest.split(":", 1)[-1][:16]
    return global_gates_root() / APPROVALS_DIR / f"gate-config-global-{hex_digest}.json"


def record_global_gate_config_approval(
    digest: str,
    approver_id: str,
    *,
    requester: str = "desktop-user",
    channel: str = "desktop-gui",
) -> dict[str, Any]:
    """Write a digest-bound global gate_config approval (Desktop GUI only)."""
    if channel not in ("desktop-gui",):
        raise GatesConfigError("gates.approval-channel", "global gate_config approval requires the desktop-gui channel")
    if not digest or not str(approver_id or "").strip():
        raise GatesConfigError("approval.invalid", "digest and approver_id are required")
    record = {
        "schema_version": 2,
        "kind": "approval",
        "scope": "gate_config",
        "subject_id": "global-gates.yaml",
        "digest": digest,
        "approver_id": str(approver_id).strip(),
        "approvers": [{"id": str(approver_id).strip(), "roles": ["global-admin"], "scopes": ["gate_config"]}],
        "requester": requester,
        "channel": channel,
        "attestation": "local-confirm",
        "created_at": utc_now(),
    }
    path = _global_approval_path(digest)
    write_json(path, record)
    return record


def verify_global_gate_config_approval(digest: str) -> tuple[bool, str | None]:
    path = _global_approval_path(digest)
    if not path.is_file():
        return False, None
    try:
        record = read_json(path)
    except (OSError, ValueError):
        return False, None
    if not isinstance(record, dict):
        return False, None
    if record.get("scope") != "gate_config" or record.get("digest") != digest:
        return False, None
    if record.get("channel") != "desktop-gui" or not str(record.get("approver_id") or "").strip():
        return False, None
    return True, str(record.get("approver_id"))


def validate_workspace_id(workspace_id: str) -> str:
    """Validate a HEK workspace id used for workspace-scoped gates config."""
    value = str(workspace_id or "").strip()
    if not WORKSPACE_ID_RE.fullmatch(value):
        raise GatesConfigError("gates.config-invalid", f"invalid workspace_id: {workspace_id!r}")
    return value


def workspace_gates_root(workspace_id: str) -> Path:
    key = validate_workspace_id(workspace_id)
    return global_gates_root() / WORKSPACE_GATES_DIRNAME / key


def workspace_gates_config_path(workspace_id: str) -> Path:
    key = validate_workspace_id(workspace_id)
    return workspace_gates_root(key) / f"{key}.yaml"


def load_workspace_gates_config(workspace_id: str) -> dict[str, Any] | None:
    key = validate_workspace_id(workspace_id)
    path = workspace_gates_config_path(key)
    if not path.is_file():
        return None
    try:
        data = parse_yaml(path.read_text(encoding="utf-8"))
    except (OSError, YamlError) as exc:
        raise GatesConfigError("gates.config-invalid", f"cannot parse workspace gates config: {exc}") from exc
    if not isinstance(data, dict):
        raise GatesConfigError("gates.config-invalid", "workspace gates config must be a mapping")
    if data.get("schema_version") != 1:
        raise GatesConfigError("schema.unsupported", f"unsupported workspace gates schema_version: {data.get('schema_version')!r}")
    return data


def validate_workspace_config(config: dict[str, Any]) -> list[str]:
    errors = validate_config(config)
    if config.get("custom_gates"):
        errors.append("workspace gates config must not define custom_gates")
    return errors


def _workspace_approval_path(workspace_id: str, digest: str) -> Path:
    hex_digest = digest.split(":", 1)[-1][:16]
    return workspace_gates_root(workspace_id) / "approvals" / f"gate-config-workspace-{hex_digest}.json"


def record_workspace_gate_config_approval(
    workspace_id: str,
    digest: str,
    approver_id: str,
    *,
    requester: str = "desktop-user",
    channel: str = "desktop-gui",
) -> dict[str, Any]:
    """Write a digest-bound workspace gate_config approval (Desktop GUI only)."""
    if channel not in ("desktop-gui",):
        raise GatesConfigError("gates.approval-channel", "workspace gate_config approval requires the desktop-gui channel")
    if not digest or not str(approver_id or "").strip():
        raise GatesConfigError("approval.invalid", "digest and approver_id are required")
    record = {
        "schema_version": 2,
        "kind": "approval",
        "scope": "gate_config",
        "subject_id": "workspace-gates.yaml",
        "digest": digest,
        "approver_id": str(approver_id).strip(),
        "approvers": [{"id": str(approver_id).strip(), "roles": ["workspace-admin"], "scopes": ["gate_config"]}],
        "requester": requester,
        "channel": channel,
        "attestation": "local-confirm",
        "created_at": utc_now(),
    }
    path = _workspace_approval_path(workspace_id, digest)
    write_json(path, record)
    return record


def verify_workspace_gate_config_approval(workspace_id: str, digest: str) -> tuple[bool, str | None]:
    path = _workspace_approval_path(workspace_id, digest)
    if not path.is_file():
        return False, None
    try:
        record = read_json(path)
    except (OSError, ValueError):
        return False, None
    if not isinstance(record, dict):
        return False, None
    if record.get("scope") != "gate_config" or record.get("digest") != digest:
        return False, None
    if record.get("channel") != "desktop-gui" or not str(record.get("approver_id") or "").strip():
        return False, None
    return True, str(record.get("approver_id"))


def plan_workspace_gates_config(
    workspace_id: str, new_config: dict[str, Any], *, reason: str = "update workspace default gates config"
) -> Plan:
    """Build a bound Plan writing the workspace default gates config (GUI-approved if high-risk)."""
    key = validate_workspace_id(workspace_id)
    root = workspace_gates_root(key)
    errors = validate_workspace_config(new_config)
    risk: list[dict[str, Any]] = []
    if not errors:
        risk_errors, risk = workspace_gates_risk(new_config)
        errors.extend(risk_errors)
    plan = Plan(project_root=str(root), status="preview", actions=[])
    if errors:
        plan.status = "blocked"
        plan.blocked = True
        plan.errors = errors
        return plan
    digest = config_digest(new_config)
    if risk:
        approved, _approval_id = verify_workspace_gate_config_approval(key, digest)
        if not approved:
            plan.status = "blocked"
            plan.blocked = True
            details = "; ".join(f"{entry['gate_id']} ({', '.join(entry['reasons'])})" for entry in risk)
            plan.errors = [
                f"gates.approval-required: high-risk workspace default gates configuration requires Desktop GUI approval: {details}"
            ]
            return plan
    target = f"{key}.yaml"
    content = dump_yaml(new_config)
    existing = root / target
    if existing.is_file() and existing.read_text(encoding="utf-8") == content:
        plan.status = "preview"
        plan.errors = []
        plan.actions = []
        plan.warnings.append(
            {"code": "gates.noop", "level": "info", "area": "gates", "message": "workspace gates config is already up to date"}
        )
        plan.plan_id = bind_plan(plan, root, targets={})
        return plan
    plan.actions.append(
        Action(
            kind="sync" if existing.is_file() else "create",
            target=target,
            reason=reason,
            content=content,
            content_digest="sha256:" + hashlib.sha256(content.encode("utf-8")).hexdigest(),
        )
    )
    plan.plan_id = bind_plan(plan, root)
    return plan


def resolve_effective(
    root: Path,
    *,
    config: dict[str, Any] | None = None,
    global_config: dict[str, Any] | None = None,
    workspace_id: str | None = None,
    workspace_config: dict[str, Any] | None = None,
    require_approval: bool = True,
) -> dict[str, Any]:
    """Merge preset, manifests, detected stacks and gates.yaml into effective gates.

    Returns ``{"effective": ..., "diagnostics": [...], "blocked": bool,
    "high_risk": [...]}``. High-risk overrides without a bound GUI approval
    record block resolution with ``gates.approval-required``.
    """
    root = Path(root)
    diagnostics: list[Diagnostic] = []
    try:
        cfg = load_gates_config(root) if config is None else config
    except GatesConfigError as exc:
        diagnostics.append(Diagnostic(exc.code, BLOCKED, exc.message, area="gates", remedy="Fix gates.yaml and retry"))
        return {"effective": None, "diagnostics": diagnostics, "blocked": True, "high_risk": []}
    validation_errors = validate_config(cfg)
    if validation_errors:
        for message in validation_errors:
            code = "gates.unknown-gate" if "unknown gate" in message else "gates.config-invalid"
            diagnostics.append(Diagnostic(code, BLOCKED, message, area="gates", remedy="Fix gates.yaml"))
        return {"effective": None, "diagnostics": diagnostics, "blocked": True, "high_risk": []}
    project_cfg = cfg
    project_overrides = cfg.get("gates") or {}
    project_custom = list(cfg.get("custom_gates") or [])
    try:
        global_cfg = load_global_gates_config() if global_config is None else global_config
    except GatesConfigError as exc:
        diagnostics.append(Diagnostic(exc.code, BLOCKED, exc.message, area="gates", remedy="Fix the global general gates config and retry"))
        return {"effective": None, "diagnostics": diagnostics, "blocked": True, "high_risk": []}
    if global_cfg is not None:
        global_errors = validate_global_config(global_cfg)
        if not global_errors:
            global_errors, _global_risk = global_gates_risk(global_cfg)
        if global_errors:
            for message in global_errors:
                code = "gates.unknown-gate" if "unknown gate" in message else "gates.config-invalid"
                diagnostics.append(Diagnostic(code, BLOCKED, message, area="gates", remedy="Fix the global general gates config"))
            return {"effective": None, "diagnostics": diagnostics, "blocked": True, "high_risk": []}
    workspace_cfg: dict[str, Any] | None = None
    workspace_key = str(workspace_id).strip() if workspace_id is not None else ""
    if workspace_config is not None:
        workspace_cfg = workspace_config
    elif workspace_key:
        try:
            workspace_cfg = load_workspace_gates_config(workspace_key)
        except GatesConfigError as exc:
            diagnostics.append(
                Diagnostic(
                    exc.code,
                    BLOCKED,
                    exc.message,
                    area="gates",
                    remedy="Fix the workspace default gates config and retry",
                )
            )
            return {"effective": None, "diagnostics": diagnostics, "blocked": True, "high_risk": []}
    if workspace_cfg is not None:
        workspace_errors = validate_workspace_config(workspace_cfg)
        if not workspace_errors:
            workspace_errors, _workspace_risk = workspace_gates_risk(workspace_cfg)
        if workspace_errors:
            for message in workspace_errors:
                code = "gates.unknown-gate" if "unknown gate" in message else "gates.config-invalid"
                diagnostics.append(
                    Diagnostic(
                        code,
                        BLOCKED,
                        message,
                        area="gates",
                        remedy="Fix the workspace default gates config",
                    )
                )
            return {"effective": None, "diagnostics": diagnostics, "blocked": True, "high_risk": []}
    global_overrides = dict((global_cfg or {}).get("gates") or {})
    workspace_overrides = dict((workspace_cfg or {}).get("gates") or {})
    preset_name = (
        (workspace_cfg or {}).get("preset")
        or (global_cfg or {}).get("preset")
        or project_cfg.get("preset")
        or DEFAULT_PRESET
    )
    preset = load_preset(preset_name)
    defaults = _param_default_map(preset)
    all_gates = manifests()
    by_id = {gate["id"]: gate for gate in all_gates}
    overrides = _merge_overrides(global_overrides, workspace_overrides, project_overrides)
    for gate_id in overrides:
        if gate_id not in by_id:
            diagnostics.append(
                Diagnostic(
                    "gates.unknown-gate",
                    BLOCKED,
                    f"unknown gate in gates.yaml: {gate_id}",
                    area="gates",
                    remedy="Use a gate id from hek gates catalog",
                )
            )
    custom_manifests: dict[str, dict[str, Any]] = {}
    for custom in project_custom:
        if not isinstance(custom, dict) or not custom.get("id"):
            continue
        gate_id = custom["id"]
        if gate_id in by_id or gate_id in custom_manifests:
            diagnostics.append(Diagnostic("gates.config-invalid", BLOCKED, f"duplicate custom gate: {gate_id}", area="gates"))
            continue
        manifest = _custom_gate_manifest(custom)
        custom_manifests[gate_id] = manifest
        by_id[gate_id] = manifest
        # Custom gates declared in custom_gates are enabled through the entry itself
        # unless explicitly overridden.
        overrides.setdefault(
            gate_id,
            {
                "enabled": bool(custom.get("enabled", True)),
                "tier": manifest["tier_default"],
                "hard_gate": manifest["hard_gate_default"],
                "params": dict(custom.get("params", {})),
            },
        )
    if any(item.level == BLOCKED for item in diagnostics):
        return {"effective": None, "diagnostics": diagnostics, "blocked": True, "high_risk": []}
    active_cfg = dict(project_cfg)
    if workspace_cfg is not None and "auto_detect" in workspace_cfg:
        active_cfg["auto_detect"] = workspace_cfg.get("auto_detect")
    elif global_cfg is not None and "auto_detect" in global_cfg:
        active_cfg["auto_detect"] = global_cfg.get("auto_detect")
    if not project_cfg.get("domains"):
        if workspace_cfg is not None and workspace_cfg.get("domains"):
            active_cfg["domains"] = workspace_cfg.get("domains")
        elif global_cfg is not None and global_cfg.get("domains"):
            active_cfg["domains"] = global_cfg.get("domains")
    active = _active_stacks(active_cfg, root)
    active_stacks = set(active["frontend"]) | set(active["backend"])
    catalog_fingerprint = catalog_digest()
    gates_out: list[dict[str, Any]] = []
    high_risk: list[dict[str, Any]] = []
    for gate_id, gate in sorted(by_id.items()):
        group = gate.get("group") or gate.get("domain")
        stacks = list(gate.get("stacks", []))
        override = overrides.get(gate_id)
        applicable = group == "common" or any(stack in active_stacks for stack in stacks) or override is not None
        if not applicable:
            continue
        presets_list = gate.get("presets", ["standard"])
        preset_enabled = ("standard" in presets_list or preset_name in presets_list or gate.get("domain") == "custom")
        enabled = preset_enabled
        tier = gate.get("tier_default", "normal")
        hard_gate = gate.get("hard_gate_default", False)
        params: dict[str, Any] = {}
        for definition in gate.get("parameters", []):
            name = definition.get("name")
            default = definition.get("default")
            if name in defaults and (default is None or name in ("minimum_percent", "max_params", "max_lines", "max_props", "max_js_gzip_kb", "max_input_bytes")):
                default = defaults[name]
            if default is not None:
                params[name] = default
        if preset_name == "light" and tier == "deep":
            enabled = False
        reasons: list[str] = []
        if override:
            if "enabled" in override:
                if gate.get("hard_gate_default") and override["enabled"] is False and preset_enabled:
                    reasons.append("disables default hard gate")
                enabled = bool(override["enabled"])
            if "tier" in override:
                tier = override["tier"]
            if "hard_gate" in override:
                if gate.get("hard_gate_default") and override["hard_gate"] is False:
                    reasons.append("relaxes hard_gate")
                hard_gate = bool(override["hard_gate"])
            override_params = override.get("params") or {}
            definitions = {definition.get("name"): definition for definition in gate.get("parameters", [])}
            for name, value in override_params.items():
                if name == "command" and isinstance(value, str):
                    params[name] = value
                    continue
                if name not in definitions and gate.get("domain") != "custom":
                    diagnostics.append(
                        Diagnostic(
                            "gates.config-invalid",
                            BLOCKED,
                            f"{gate_id}: unknown parameter {name}",
                            area="gates",
                            remedy="Remove the parameter or use a manifest-defined parameter",
                        )
                    )
                    continue
                if name in definitions:
                    problem = _validate_param(gate_id, definitions[name], name, value)
                    if problem:
                        diagnostics.append(Diagnostic("gates.config-invalid", BLOCKED, problem, area="gates"))
                        continue
                    definition = definitions[name]
                    manifest_default = definition.get("default")
                    preset_default = defaults.get(name)
                    if name in RELAXABLE_PARAMS and _relaxes_param(name, manifest_default, preset_default, value):
                        reasons.append(f"relaxes parameter {name} ({value})")
                params[name] = value
        if gate.get("configurable") is False and override and any(
            key in override for key in ("enabled", "tier", "hard_gate", "params")
        ):
            diagnostics.append(
                Diagnostic("gates.config-invalid", BLOCKED, f"gate is not configurable: {gate_id}", area="gates")
            )
        if gate_id in custom_manifests:
            source = "custom"
        elif gate_id in project_overrides:
            source = "project"
        elif gate_id in workspace_overrides:
            source = "workspace"
        elif gate_id in global_overrides:
            source = "global"
        else:
            source = "default"
        if reasons:
            if source in ("project", "custom"):
                layer = "project"
            elif source == "workspace":
                layer = "workspace"
            else:
                layer = "global"
            high_risk.append({"gate_id": gate_id, "reasons": reasons, "layer": layer})
        gates_out.append(
            {
                "id": gate_id,
                "group": group,
                "stacks": stacks,
                "enabled": bool(enabled),
                "category": gate.get("category", "custom"),
                "tier": tier,
                "hard_gate": bool(hard_gate),
                "stages": gate.get("stages", ["review", "sync"]),
                "params": params,
                "runtime": gate.get("runtime", {"type": "builtin"}),
                "depends_on": gate.get("depends_on", []),
                "tool_requirements": gate.get("tool_requirements", []),
                "path_scope": gate.get("path_scope", []),
                "title": gate.get("title", gate_id),
                "configurable": gate.get("configurable", True),
                "default_enabled": preset_enabled,
                "default_hard_gate": gate.get("hard_gate_default", False),
                "source": source,
            }
        )
    if any(item.level == BLOCKED for item in diagnostics):
        return {"effective": None, "diagnostics": diagnostics, "blocked": True, "high_risk": high_risk, "config_digest": config_digest(cfg)}
    enabled_ids = {item["id"] for item in gates_out if item["enabled"]}
    for item in gates_out:
        if not item["enabled"]:
            continue
        for dependency in item.get("depends_on", []):
            if dependency not in enabled_ids:
                diagnostics.append(
                    Diagnostic(
                        "gates.config-invalid",
                        BLOCKED,
                        f"{item['id']} depends on disabled or missing gate {dependency}",
                        area="gates",
                        remedy=f"Enable {dependency} or disable {item['id']}",
                    )
                )
    proposed_digest = config_digest(project_cfg)
    global_digest = config_digest(global_cfg) if global_cfg is not None else None
    workspace_digest = config_digest(workspace_cfg) if workspace_cfg is not None else None
    approval_id: str | None = None
    global_approval_id: str | None = None
    workspace_approval_id: str | None = None
    project_risk = [entry for entry in high_risk if entry.get("layer") not in ("global", "workspace")]
    global_risk = [entry for entry in high_risk if entry.get("layer") == "global"]
    workspace_risk = [entry for entry in high_risk if entry.get("layer") == "workspace"]
    if require_approval and project_risk:
        approved, approval_id = _verify_gate_config_approval(root, proposed_digest)
        if not approved:
            details = "; ".join(f"{entry['gate_id']} ({', '.join(entry['reasons'])})" for entry in project_risk)
            diagnostics.append(
                Diagnostic(
                    "gates.approval-required",
                    BLOCKED,
                    f"high-risk gate configuration requires Desktop GUI approval: {details}",
                    area="gates",
                    remedy="Open the Desktop approval center, approve scope gate_config for this configuration digest, then regenerate the plan.",
                )
            )
    if require_approval and global_risk and global_digest:
        approved_global, global_approval_id = verify_global_gate_config_approval(global_digest)
        if not approved_global:
            details = "; ".join(f"{entry['gate_id']} ({', '.join(entry['reasons'])})" for entry in global_risk)
            diagnostics.append(
                Diagnostic(
                    "gates.approval-required",
                    BLOCKED,
                    f"high-risk global general gates configuration requires Desktop GUI approval: {details}",
                    area="gates",
                    remedy="Confirm the high-risk change in Settings (Desktop GUI), then regenerate the plan.",
                )
            )
    if require_approval and workspace_risk and workspace_digest:
        approved_workspace = False
        if workspace_key:
            try:
                approved_workspace, workspace_approval_id = verify_workspace_gate_config_approval(
                    workspace_key, workspace_digest
                )
            except GatesConfigError:
                approved_workspace, workspace_approval_id = False, None
        if not approved_workspace:
            details = "; ".join(
                f"{entry['gate_id']} ({', '.join(entry['reasons'])})" for entry in workspace_risk
            )
            diagnostics.append(
                Diagnostic(
                    "gates.approval-required",
                    BLOCKED,
                    f"high-risk workspace default gates configuration requires Desktop GUI approval: {details}",
                    area="gates",
                    remedy="Confirm the high-risk change in Workspace Settings (Desktop GUI), then regenerate the plan.",
                )
            )
    if any(item.level == BLOCKED for item in diagnostics):
        blocked: dict[str, Any] = {
            "effective": None,
            "diagnostics": diagnostics,
            "blocked": True,
            "high_risk": high_risk,
            "config_digest": proposed_digest,
            "global_config_digest": global_digest,
            "approval_id": approval_id or global_approval_id or workspace_approval_id,
        }
        if workspace_digest is not None:
            blocked["workspace_config_digest"] = workspace_digest
            blocked["workspace_config"] = workspace_cfg
        return blocked
    digest_payload = {
        "preset": preset_name,
        "domains": active,
        "catalog_digest": catalog_fingerprint,
        "gates": [
            {
                "id": item["id"],
                "enabled": item["enabled"],
                "tier": item["tier"],
                "hard_gate": item["hard_gate"],
                "stages": item["stages"],
                "params": item["params"],
                "runtime": item["runtime"],
                "depends_on": item["depends_on"],
            }
            for item in gates_out
        ],
    }
    effective_digest = "sha256:" + hashlib.sha256(
        json.dumps(digest_payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    effective = {
        "schema_version": 1,
        "preset": preset_name,
        "domains": active,
        "gates": gates_out,
        "effective_config_digest": effective_digest,
        "catalog_digest": catalog_fingerprint,
    }
    ensure_errors = validate("gates-effective.v1", effective)
    if ensure_errors:
        diagnostics.append(Diagnostic("gates.config-invalid", BLOCKED, "effective gates invalid: " + "; ".join(ensure_errors), area="gates"))
        return {"effective": None, "diagnostics": diagnostics, "blocked": True, "high_risk": high_risk, "config_digest": proposed_digest}
    result: dict[str, Any] = {
        "effective": effective,
        "diagnostics": diagnostics,
        "blocked": False,
        "high_risk": high_risk,
        "config_digest": proposed_digest,
        "global_config_digest": global_digest,
        "approval_id": approval_id or global_approval_id or workspace_approval_id,
        "global_config": global_cfg,
    }
    if workspace_digest is not None:
        result["workspace_config_digest"] = workspace_digest
        result["workspace_config"] = workspace_cfg
    return result


def effective_summary(root: Path, *, workspace_id: str | None = None) -> dict[str, Any]:
    """Read-only status summary: effective config, drift and missing tools."""
    from ...kernel.process import which

    resolved = resolve_effective(root, workspace_id=workspace_id)
    if resolved["blocked"]:
        return resolved
    effective = resolved["effective"]
    missing_tools: list[str] = []
    for gate in effective["gates"]:
        if not gate["enabled"]:
            continue
        for tool in gate.get("tool_requirements", []):
            if which(tool) is None and tool not in missing_tools:
                missing_tools.append(tool)
    return {
        **resolved,
        "missing_tools": missing_tools,
        "digest": effective["effective_config_digest"],
    }


def plan_gates_config(root: Path, new_config: dict[str, Any], *, reason: str = "update gates config") -> Plan:
    """Build a bound Plan for writing gates.yaml (blocked if invalid/high-risk unapproved)."""
    root = Path(root)
    errors = validate_config(new_config)
    plan = Plan(project_root=str(root), status="preview", actions=[])
    if errors:
        plan.status = "blocked"
        plan.blocked = True
        plan.errors = errors
        return plan
    resolved = resolve_effective(root, config=new_config)
    if resolved["blocked"]:
        plan.status = "blocked"
        plan.blocked = True
        plan.errors = [item.message for item in resolved["diagnostics"] if item.level == BLOCKED]
        plan.warnings = [item.to_dict() for item in resolved["diagnostics"]]
        return plan
    target = GATES_CONFIG_REL
    content = dump_yaml(new_config)
    existing = root / target
    if existing.is_file() and existing.read_text(encoding="utf-8") == content:
        plan.status = "preview"
        plan.errors = []
        plan.actions = []
        plan.warnings.append(
            {"code": "gates.noop", "level": "info", "area": "gates", "message": "gates.yaml is already up to date"}
        )
        plan.plan_id = bind_plan(plan, root, targets={})
        return plan
    plan.actions.append(
        Action(
            kind="sync" if existing.is_file() else "create",
            target=target,
            reason=reason,
            content=content,
            content_digest="sha256:" + hashlib.sha256(content.encode("utf-8")).hexdigest(),
        )
    )
    plan.plan_id = bind_plan(plan, root)
    return plan


def plan_global_gates_config(
    new_config: dict[str, Any], *, reason: str = "update global general gates config"
) -> Plan:
    """Build a bound Plan writing the global general gates config."""
    root = global_gates_root()
    errors = validate_global_config(new_config)
    risk: list[dict[str, Any]] = []
    if not errors:
        risk_errors, risk = global_gates_risk(new_config)
        errors.extend(risk_errors)
    plan = Plan(project_root=str(root), status="preview", actions=[])
    if errors:
        plan.status = "blocked"
        plan.blocked = True
        plan.errors = errors
        return plan
    digest = config_digest(new_config)
    if risk:
        approved, _approval_id = verify_global_gate_config_approval(digest)
        if not approved:
            plan.status = "blocked"
            plan.blocked = True
            details = "; ".join(f"{entry['gate_id']} ({', '.join(entry['reasons'])})" for entry in risk)
            plan.errors = [
                f"gates.approval-required: high-risk global general gates configuration requires Desktop GUI approval: {details}"
            ]
            return plan
    target = GLOBAL_GATES_FILE
    content = dump_yaml(new_config)
    existing = root / target
    if existing.is_file() and existing.read_text(encoding="utf-8") == content:
        plan.status = "preview"
        plan.errors = []
        plan.actions = []
        plan.warnings.append(
            {"code": "gates.noop", "level": "info", "area": "gates", "message": "global gates config is already up to date"}
        )
        plan.plan_id = bind_plan(plan, root, targets={})
        return plan
    plan.actions.append(
        Action(
            kind="sync" if existing.is_file() else "create",
            target=target,
            reason=reason,
            content=content,
            content_digest="sha256:" + hashlib.sha256(content.encode("utf-8")).hexdigest(),
        )
    )
    plan.plan_id = bind_plan(plan, root)
    return plan


def apply_gates_config(root: Path, plan_id: str, *, operation: str = "gates.apply") -> dict[str, Any]:
    """Decorated by callers with a stored plan; see engine.gates.service."""
    raise NotImplementedError("use gates.service.apply_plan_with_store")


__all__ = [
    "DEFAULT_PRESET",
    "GATES_CONFIG_REL",
    "GLOBAL_GATES_DIRNAME",
    "GLOBAL_GATES_FILE",
    "WORKSPACE_GATES_DIRNAME",
    "GatesConfigError",
    "apply_gates_config",
    "config_digest",
    "effective_summary",
    "global_gates_config_path",
    "global_gates_risk",
    "global_gates_root",
    "load_gates_config",
    "load_global_gates_config",
    "load_preset",
    "load_workspace_gates_config",
    "plan_gates_config",
    "plan_global_gates_config",
    "plan_workspace_gates_config",
    "record_global_gate_config_approval",
    "record_workspace_gate_config_approval",
    "resolve_effective",
    "validate_config",
    "validate_global_config",
    "validate_workspace_config",
    "validate_workspace_id",
    "verify_global_gate_config_approval",
    "verify_workspace_gate_config_approval",
    "workspace_gates_config_path",
    "workspace_gates_risk",
    "workspace_gates_root",
]
