"""GUI approval center (MVP single approver) with digest-bound approval.v2 records."""

from __future__ import annotations

import hashlib
import json
import uuid
from pathlib import Path
from typing import Any

from ...adapters.storage.jsonio import read_json, write_json
from ...contracts import ensure_valid, validate
from ...kernel.diagnostics import Diagnostic
from ...kernel.paths import PathSafetyError, ensure_safe_target, normalize_posix
from ...kernel.versioning import utc_now
from ...kernel.yaml import YamlError, parse_yaml
from .config import (
    SCOPES,
    approver_config_digest,
    load_approval_config,
)

APPROVALS_DIR = ".hek/state/approvals"
AUDIT_REL = ".hek/state/approvals/audit.jsonl"
DESIGN_ARTIFACTS = (
    "requirement-reflection.json",
    "context-pack.md",
    "impact-analysis.md",
    "context-impact.json",
    "proposal.md",
    "design.md",
    "tasks.md",
)
GUI_CHANNELS = ("desktop-gui",)


class ApprovalError(ValueError):
    def __init__(self, code: str, message: str, *, diagnostics: list[dict[str, Any]] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.diagnostics = diagnostics or [
            {"code": code, "level": "blocked", "area": "approval", "message": message}
        ]


def hash_bytes(payload: bytes) -> str:
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def hash_file(path: Path) -> str:
    return hash_bytes(path.read_bytes())


def subject_digest(artifacts: dict[str, str]) -> str:
    payload = json.dumps(sorted(artifacts.items()), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hash_bytes(payload)


def _read_text_or_none(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def _safe_artifact_map(root: Path, relative_paths: list[str]) -> dict[str, str]:
    artifacts: dict[str, str] = {}
    for relative in sorted(set(relative_paths)):
        try:
            normalized = normalize_posix(relative)
        except PathSafetyError as exc:
            raise ApprovalError("approval.invalid", f"invalid artifact path: {relative}") from exc
        target = ensure_safe_target(root, root / normalized)
        if target.is_file():
            artifacts[normalized] = hash_file(target)
    return artifacts


def change_artifacts(root: Path, change_id: str) -> dict[str, str]:
    if not change_id or any(char in change_id for char in "/\\") or ".." in change_id:
        raise ApprovalError("approval.invalid", f"invalid change id: {change_id!r}")
    change_dir = Path(root) / "openspec" / "changes" / change_id
    if not change_dir.is_dir():
        raise ApprovalError("approval.invalid", f"change directory not found: openspec/changes/{change_id}")
    artifacts: dict[str, str] = {}
    for name in DESIGN_ARTIFACTS:
        path = change_dir / name
        if path.is_file():
            artifacts[name] = hash_file(path)
    specs_dir = change_dir / "specs"
    if specs_dir.is_dir():
        for path in sorted(specs_dir.rglob("*.md")):
            relative = path.relative_to(change_dir).as_posix()
            artifacts[relative] = hash_file(path)
    if not artifacts:
        raise ApprovalError("approval.invalid", f"no artifacts found in change {change_id}")
    return artifacts


def default_subject_digest(root: Path, scope: str, subject_id: str) -> str:
    """Compute the natural digest for non-file approval scopes."""
    root = Path(root)
    if scope == "fitness_change":
        from .protection import changed_protected_paths, protected_digest

        paths = changed_protected_paths(root)
        if paths:
            return protected_digest(root, paths)
    if scope == "gate_config":
        from ..gates.config import config_digest, load_gates_config

        try:
            return config_digest(load_gates_config(root))
        except Exception:  # noqa: BLE001
            pass
    return subject_digest({"scope": scope, "subject_id": subject_id})


def _resolve_artifacts(
    root: Path,
    scope: str,
    subject_id: str,
    change_id: str | None,
    artifacts: dict[str, Any] | None,
    digest: str | None = None,
) -> tuple[dict[str, str], dict[str, Any]]:
    if scope in ("design", "coordinator"):
        if artifacts and isinstance(artifacts, dict):
            if all(isinstance(value, str) and len(value) == 64 for value in artifacts.values()):
                return dict(artifacts), {}
            return _safe_artifact_map(root, list(artifacts.keys())), {}
        if not change_id:
            raise ApprovalError("approval.invalid", "change_id is required for design/coordinator approval")
        return change_artifacts(root, change_id), {}
    # Non-file scopes: bind explicit artifacts when given, else bind the target digest.
    if artifacts and isinstance(artifacts, dict) and artifacts:
        return _safe_artifact_map(root, list(artifacts.keys())), {}
    target_digest = digest or default_subject_digest(root, scope, subject_id)
    return {"subject": target_digest}, {}


def _record_path(root: Path, scope: str, digest: str, change_id: str | None, subject_id: str) -> Path:
    root = Path(root)
    if scope in ("design", "coordinator"):
        if not change_id:
            raise ApprovalError("approval.invalid", "change_id is required for design/coordinator approval")
        return root / "openspec" / "changes" / change_id / "approval.json"
    prefix = {"gate_config": "gate-config", "fitness_change": "fitness", "production": "production"}.get(scope, scope)
    safe_id = "".join(char if char.isalnum() or char in "-_" else "-" for char in subject_id)[:24]
    hex_digest = digest.split(":", 1)[-1][:16]
    return root / APPROVALS_DIR / f"{prefix}-{safe_id}-{hex_digest}.json" if scope == "production" else root / APPROVALS_DIR / f"{prefix}-{hex_digest}.json"


def _policy_for(config: dict[str, Any], scope: str) -> dict[str, Any]:
    policy = config.get("policy") or {}
    item = policy.get(scope) if isinstance(policy, dict) else None
    return item if isinstance(item, dict) else {}


def _select_approver(config: dict[str, Any], approver_id: str) -> dict[str, Any]:
    for approver in config.get("approvers", []):
        if approver.get("id") == approver_id:
            return approver
    raise ApprovalError("approval.approver-not-authorized", f"approver not configured: {approver_id}")


def _check_approver_policy(
    approver: dict[str, Any],
    scope: str,
    policy: dict[str, Any],
    requester: str,
) -> None:
    if not approver.get("enabled", False):
        raise ApprovalError("approval.approver-not-authorized", f"approver is disabled: {approver.get('id')}")
    if scope not in approver.get("scopes", []):
        raise ApprovalError("approval.approver-not-authorized", f"approver {approver.get('id')} is not authorized for scope {scope}")
    required_roles = policy.get("required_roles") or []
    if required_roles:
        roles = set(approver.get("roles", []))
        if not roles.intersection(required_roles):
            raise ApprovalError(
                "approval.approver-not-authorized",
                f"approver {approver.get('id')} lacks required role (any of {', '.join(required_roles)})",
            )
    if not policy.get("allow_self_approval", False) and approver.get("id") == requester:
        raise ApprovalError("approval.self-approval", f"requester {requester} cannot approve their own subject")


def preview_approval(
    root: Path,
    *,
    scope: str,
    subject_id: str,
    requester: str,
    change_id: str | None = None,
    artifacts: dict[str, Any] | None = None,
    digest: str | None = None,
) -> dict[str, Any]:
    root = Path(root)
    if scope not in SCOPES:
        raise ApprovalError("approval.invalid", f"unknown approval scope: {scope}")
    try:
        config = load_approval_config(root)
    except ValueError as exc:
        raise ApprovalError("approval.config-invalid", str(exc)) from exc
    if config is None:
        raise ApprovalError("approval.config-missing", "approval.yaml is not configured; configure approvers in Desktop")
    errors = validate("approval-config.v1", config)
    if errors:
        raise ApprovalError("approval.config-invalid", "; ".join(errors))
    policy = _policy_for(config, scope)
    non_file_scope = scope not in ("design", "coordinator")
    if non_file_scope and not artifacts:
        target_digest = digest or default_subject_digest(root, scope, subject_id)
        artifact_map = {"subject": target_digest}
        resolved_digest = target_digest
    else:
        artifact_map, _extra = _resolve_artifacts(root, scope, subject_id, change_id, artifacts, digest)
        resolved_digest = subject_digest(artifact_map)
    digest = resolved_digest
    candidates = []
    for approver in config.get("approvers", []):
        if not approver.get("enabled"):
            continue
        if scope not in approver.get("scopes", []):
            continue
        required_roles = policy.get("required_roles") or []
        if required_roles and not set(approver.get("roles", [])).intersection(required_roles):
            continue
        if not policy.get("allow_self_approval", False) and approver.get("id") == requester:
            continue
        candidates.append(approver)
    return {
        "scope": scope,
        "subject_id": subject_id,
        "change_id": change_id,
        "requester": requester,
        "approval_mode": config.get("approval_mode", "single"),
        "artifacts": artifact_map,
        "digest": digest,
        "subject_digest": digest,
        "approver_config_digest": approver_config_digest(config),
        "policy": policy,
        "candidates": candidates,
        "require_local_reauth": bool(policy.get("require_local_reauth", False)),
        "existing_record": _existing_record_summary(root, scope, digest, change_id, subject_id),
    }


def _existing_record_summary(root: Path, scope: str, digest: str, change_id: str | None, subject_id: str) -> dict[str, Any] | None:
    try:
        path = _record_path(root, scope, digest, change_id, subject_id)
    except ApprovalError:
        return None
    if not path.is_file():
        return None
    try:
        record = read_json(path)
    except (OSError, ValueError):
        return None
    return {"path": str(path.relative_to(root)) if path.is_relative_to(root) else str(path), "approval_id": record.get("approval_id"), "at": record.get("at")}


def _append_audit(root: Path, event: dict[str, Any]) -> None:
    path = Path(root) / AUDIT_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, ensure_ascii=False) + "\n")


def approve_subject(
    root: Path,
    *,
    scope: str,
    subject_id: str,
    approver_id: str,
    requester: str,
    channel: str,
    attestation_method: str = "local-confirm",
    change_id: str | None = None,
    artifacts: dict[str, Any] | None = None,
    expected_digest: str | None = None,
    digest: str | None = None,
    subject_extra: dict[str, Any] | None = None,
    source: str = "hek-desktop",
    device: str = "desktop-session",
) -> dict[str, Any]:
    """Create an approval.v2 record. Only the Desktop GUI channel may approve."""
    root = Path(root)
    if channel not in GUI_CHANNELS:
        raise ApprovalError(
            "approval.channel-forbidden",
            f"approvals can only be created from the Desktop GUI (channel={channel!r} rejected)",
        )
    if scope not in SCOPES:
        raise ApprovalError("approval.invalid", f"unknown approval scope: {scope}")
    if attestation_method not in ("local-confirm", "os-reauth", "signature"):
        raise ApprovalError("approval.invalid", f"invalid attestation method: {attestation_method}")
    try:
        config = load_approval_config(root)
    except ValueError as exc:
        raise ApprovalError("approval.config-invalid", str(exc)) from exc
    if config is None:
        raise ApprovalError("approval.config-missing", "approval.yaml is missing; configure approvers in Desktop first")
    errors = validate("approval-config.v1", config)
    if errors:
        raise ApprovalError("approval.config-invalid", "; ".join(errors))
    if config.get("approval_mode") != "single":
        raise ApprovalError("approval.invalid", "team approval mode is reserved for a later release; MVP supports single approval")
    policy = _policy_for(config, scope)
    if int(policy.get("min_approvals", 1)) > 1:
        raise ApprovalError("approval.invalid", "min_approvals > 1 requires team approval (not available in MVP)")
    if not approver_id:
        raise ApprovalError("approval.invalid", "approver_id is required")
    approver = _select_approver(config, approver_id)
    _check_approver_policy(approver, scope, policy, requester)
    non_file_scope = scope not in ("design", "coordinator")
    target_digest = digest
    if non_file_scope and not artifacts and target_digest is None and expected_digest is not None:
        target_digest = expected_digest
    if non_file_scope and not artifacts:
        target_digest = target_digest or default_subject_digest(root, scope, subject_id)
        artifact_map = {"subject": target_digest}
        digest = target_digest
    else:
        artifact_map, _extra = _resolve_artifacts(root, scope, subject_id, change_id, artifacts, target_digest)
        digest = subject_digest(artifact_map)
    if expected_digest and expected_digest != digest:
        raise ApprovalError(
            "approval.digest-mismatch",
            f"artifacts changed since preview: expected {expected_digest}, computed {digest}",
        )
    record_path = _record_path(root, scope, digest, change_id, subject_id)
    if record_path.exists() and scope in ("design", "coordinator"):
        # Re-approval replaces the previous record (content digest is the same or newer).
        pass
    approval_id = f"gui-{uuid.uuid4().hex}"
    subject: dict[str, Any] = {
        "scope": scope,
        "id": subject_id,
        "digest": digest,
        "requester": requester,
    }
    if change_id:
        subject["change_id"] = change_id
    if subject_extra:
        subject.update(subject_extra)
    approver_entry: dict[str, Any] = {
        "id": approver["id"],
        "name": approver.get("name", approver["id"]),
        "roles": list(approver.get("roles", [])),
        "scopes": list(approver.get("scopes", [])),
    }
    if approver.get("email"):
        approver_entry["email"] = approver["email"]
    record: dict[str, Any] = {
        "schema_version": 2,
        "status": "approved",
        "approval_mode": "single",
        "channel": "desktop-gui",
        "approval_id": approval_id,
        "at": utc_now(),
        "actor": approver["id"],
        "source": source,
        "approvers": [approver_entry],
        "approver_config_digest": approver_config_digest(config),
        "artifacts": artifact_map,
        "subject": subject,
        "attestation": {
            "method": attestation_method,
            "signature": None,
            "device": device,
            "note": "Desktop GUI approval; local declaration bound to artifact digests",
        },
    }
    ensure_valid("approval.v2", record)
    write_json(record_path, record)
    _append_audit(
        root,
        {
            "event": "approval.created",
            "approval_id": approval_id,
            "scope": scope,
            "subject_id": subject_id,
            "change_id": change_id,
            "approver_id": approver["id"],
            "requester": requester,
            "digest": digest,
            "approver_config_digest": record["approver_config_digest"],
            "method": attestation_method,
            "at": record["at"],
        },
    )
    rel_path = record_path.relative_to(root).as_posix() if record_path.is_relative_to(root) else str(record_path)
    return {"record": record, "path": rel_path, "digest": digest}


def find_record(
    root: Path,
    *,
    scope: str,
    digest: str,
    change_id: str | None = None,
    subject_id: str | None = None,
) -> Path | None:
    root = Path(root)
    if scope in ("design", "coordinator") and change_id:
        candidate = root / "openspec" / "changes" / change_id / "approval.json"
        if candidate.is_file():
            return candidate
        return None
    directory = root / APPROVALS_DIR
    if not directory.is_dir():
        return None
    prefix = {"gate_config": "gate-config", "fitness_change": "fitness", "production": "production"}.get(scope, scope)
    hex_digest = digest.split(":", 1)[-1]
    for candidate in sorted(directory.glob(f"{prefix}-*.json")):
        if candidate.name.startswith("audit"):
            continue
        if hex_digest[:16] in candidate.name or hex_digest in candidate.name:
            try:
                record = read_json(candidate)
            except (OSError, ValueError):
                continue
            subject = record.get("subject") if isinstance(record.get("subject"), dict) else {}
            if subject.get("digest") in (digest, hex_digest):
                return candidate
    for candidate in sorted(directory.glob("*.json")):
        try:
            record = read_json(candidate)
        except (OSError, ValueError):
            continue
        subject = record.get("subject") if isinstance(record.get("subject"), dict) else {}
        if subject.get("scope") == scope and subject.get("digest") in (digest, hex_digest):
            return candidate
    return None


def verify_record(
    root: Path,
    record: dict[str, Any],
    *,
    scope: str,
    digest: str | None = None,
    requester: str | None = None,
    fresh_artifacts: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Validate an approval.v2 record against current policy/config/artifacts."""
    root = Path(root)
    diagnostics: list[dict[str, Any]] = []

    def add(code: str, message: str, remedy: str | None = None) -> None:
        item: dict[str, Any] = {"code": code, "level": "blocked", "area": "approval", "message": message}
        if remedy:
            item["remedy"] = remedy
        diagnostics.append(item)

    errors = validate("approval.v2", record)
    if errors:
        add("approval.invalid", "approval.v2 validation failed: " + "; ".join(errors))
        return diagnostics
    if record.get("channel") != "desktop-gui":
        add("approval.invalid", "approval record was not created via desktop-gui channel")
    if record.get("approval_mode") != "single" or len(record.get("approvers", [])) != 1:
        add("approval.invalid", "MVP requires approval_mode=single with exactly one approver")
    subject = record.get("subject") if isinstance(record.get("subject"), dict) else {}
    recorded_digest = subject.get("digest")
    if digest and recorded_digest != digest:
        add("approval.digest-mismatch", f"approval bound to {recorded_digest}, current digest is {digest}")
    if fresh_artifacts is not None:
        recorded_artifacts = record.get("artifacts") or {}
        if recorded_artifacts != fresh_artifacts:
            add("approval.digest-mismatch", "bound artifacts changed after approval; re-approve in Desktop", "Open the Desktop approval center and approve again")
    try:
        config = load_approval_config(root)
    except ValueError as exc:
        add("approval.config-invalid", str(exc))
        return diagnostics
    if config is None:
        add("approval.config-missing", "approval.yaml is missing")
        return diagnostics
    if record.get("approver_config_digest") != approver_config_digest(config):
        add("approval.digest-mismatch", "approver configuration changed after approval; re-approval required")
        return diagnostics
    policy = _policy_for(config, scope)
    approver_entry = record["approvers"][0]
    configured = next((item for item in config.get("approvers", []) if item.get("id") == approver_entry.get("id")), None)
    if configured is None:
        add("approval.approver-not-authorized", f"approver {approver_entry.get('id')} no longer exists in approval.yaml")
        return diagnostics
    requester_value = requester if requester is not None else subject.get("requester")
    try:
        _check_approver_policy(configured, scope, policy, str(requester_value or ""))
    except ApprovalError as exc:
        add(exc.code, exc.message)
    return diagnostics


def verify_approval(
    root: Path,
    *,
    scope: str,
    subject_id: str | None = None,
    change_id: str | None = None,
    digest: str | None = None,
    artifacts: dict[str, Any] | None = None,
    record_path: Path | None = None,
) -> dict[str, Any]:
    root = Path(root)
    record: dict[str, Any] | None = None
    path: Path | None = record_path
    fresh_artifacts: dict[str, str] | None = None
    if scope in ("design", "coordinator") and change_id:
        fresh_artifacts = change_artifacts(root, change_id)
        if digest is None:
            digest = subject_digest(fresh_artifacts)
    elif artifacts:
        fresh_artifacts = _safe_artifact_map(root, list(artifacts.keys()))
        if digest is None:
            digest = subject_digest(fresh_artifacts)
    if path is None and digest is not None:
        path = find_record(root, scope=scope, digest=digest, change_id=change_id, subject_id=subject_id)
    if path is None or not path.is_file():
        return {
            "ok": False,
            "record": None,
            "path": None,
            "diagnostics": [
                {
                    "code": "approval.required" if scope != "fitness_change" else "approval.fitness-invalid",
                    "level": "blocked",
                    "area": "approval",
                    "message": f"no approval record found for scope {scope}",
                    "remedy": "Approve in the Desktop approval center",
                }
            ],
        }
    try:
        record = read_json(path)
    except (OSError, ValueError) as exc:
        return {
            "ok": False,
            "record": None,
            "path": str(path),
            "diagnostics": [{"code": "approval.invalid", "level": "blocked", "area": "approval", "message": f"cannot read approval record: {exc}"}],
        }
    diagnostics = verify_record(root, record, scope=scope, digest=digest, fresh_artifacts=fresh_artifacts)
    unique: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in diagnostics:
        key = (item.get("code", ""), item.get("message", ""))
        if key not in seen:
            unique.append(item)
            seen.add(key)
    diagnostics = unique
    return {"ok": not diagnostics, "record": record, "path": str(path), "diagnostics": diagnostics}


def verify_scope_approval(root: Path, *, scope: str, digest: str) -> dict[str, Any]:
    path = find_record(root, scope=scope, digest=digest)
    if path is None or not path.is_file():
        return {"ok": False, "record": None, "path": None, "diagnostics": [{"code": "approval.required", "level": "blocked", "area": "approval", "message": f"no approval for {scope} digest {digest}", "remedy": "Approve in the Desktop approval center"}]}
    try:
        record = read_json(path)
    except (OSError, ValueError) as exc:
        return {"ok": False, "record": None, "path": str(path), "diagnostics": [{"code": "approval.invalid", "level": "blocked", "area": "approval", "message": str(exc)}]}
    diagnostics = verify_record(root, record, scope=scope, digest=digest)
    return {"ok": not diagnostics, "record": record, "path": str(path), "diagnostics": diagnostics}


def list_pending(root: Path) -> dict[str, Any]:
    """List active changes with their approval state and configured approvers."""
    root = Path(root)
    items: list[dict[str, Any]] = []
    changes_dir = root / "openspec" / "changes"
    if changes_dir.is_dir():
        for change in sorted(changes_dir.iterdir()):
            if not change.is_dir() or change.name == "archive":
                continue
            scope = "design"
            governance = change / "governance.json"
            if governance.is_file():
                try:
                    governance_data = json.loads(governance.read_text(encoding="utf-8"))
                    workspace = governance_data.get("workspace") if isinstance(governance_data, dict) else None
                    if isinstance(workspace, dict) and workspace.get("role") == "coordinator":
                        scope = "coordinator"
                except (OSError, ValueError):
                    pass
            try:
                artifacts = change_artifacts(root, change.name)
                digest = subject_digest(artifacts)
            except ApprovalError as exc:
                items.append({"subject": change.name, "kind": scope, "status": "invalid", "diagnostics": [{"code": exc.code, "message": exc.message}]})
                continue
            verification = verify_approval(root, scope=scope, change_id=change.name)
            status = "approved" if verification["ok"] else ("invalid" if verification["path"] else "pending")
            items.append(
                {
                    "subject": change.name,
                    "kind": scope,
                    "change_id": change.name,
                    "status": status,
                    "digest": digest,
                    "approval_path": verification["path"],
                    "diagnostics": verification["diagnostics"],
                }
            )
    # High-risk gate config pending item (best-effort; never raises).
    try:
        from ..gates.config import load_gates_config, resolve_effective

        resolved = resolve_effective(root, require_approval=False)
        if resolved.get("high_risk"):
            digest = resolved.get("config_digest") or ""
            verification = verify_scope_approval(root, scope="gate_config", digest=digest)
            items.append(
                {
                    "subject": "gates.yaml high-risk change",
                    "kind": "gate_config",
                    "status": "approved" if verification["ok"] else "pending",
                    "digest": digest,
                    "approval_path": verification["path"],
                    "high_risk": resolved["high_risk"],
                }
            )
    except Exception:  # noqa: BLE001 - listing must stay read-only/best-effort
        pass
    try:
        config = load_approval_config(root)
    except ValueError as exc:
        return {"items": items, "approvers": [], "config": None, "diagnostics": [{"code": "approval.config-invalid", "message": str(exc)}]}
    return {
        "items": items,
        "approvers": list((config or {}).get("approvers", [])),
        "approval_mode": (config or {}).get("approval_mode"),
        "config": config,
        "config_digest": approver_config_digest(config) if config else None,
    }


__all__ = [
    "APPROVALS_DIR",
    "AUDIT_REL",
    "ApprovalError",
    "approve_subject",
    "change_artifacts",
    "find_record",
    "list_pending",
    "preview_approval",
    "subject_digest",
    "verify_approval",
    "verify_record",
    "verify_scope_approval",
]
