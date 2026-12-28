"""Localize HEK Core onboarding messages for desktop UI display.

Core emits English codes/messages.  The desktop keeps its own translation
tables and maps structured codes (falling back to known raw strings, then the
original text) so the preview UI follows the selected UI language.
"""

from __future__ import annotations

import re
from typing import Any

from ..i18n import tr

_ACTION_REASONS = {
    "onboarding installed asset": "core.reason.installed_asset",
    "kit asset drift": "core.reason.kit_drift",
    "upgrade legacy identity v1 -> v2": "core.reason.identity_upgrade",
    "HEK installation state refresh": "core.reason.state_refresh",
    "HEK managed root entry refresh": "core.reason.root_entry_refresh",
    "migrate legacy HEK v1 references": "core.reason.legacy_reference_migration",
    "sync agent platform Skills / OpenSpec schema": "core.reason.platform_skill_sync",
    "install OpenSpec platform Skills / schema": "core.reason.platform_skill_sync",
    "restore agent platform Skills": "core.reason.platform_skill_restore",
    "remove legacy engineering Skill copy": "core.reason.legacy_skill_remove",
    "remove legacy engineering Skill copy (hosted by HEK Core via MCP)": "core.reason.legacy_skill_remove",
    "restore OpenSpec harness-engineering schema": "core.reason.openspec_schema_restore",
}
_RAW_TEXT = {
    "project uses legacy active formats": "core.diag.legacy",
    "legacy pre-0.6 layout detected": "core.diag.relayout",
    "not a git repository": "core.diag.not_git_generic",
    "not a Git repository": "core.diag.not_git_generic",
}
_WARNINGS = {
    "onboarding.noop": "core.warn.noop",
    "onboarding.partial": "core.warn.partial",
    "node.missing": "core.warn.node_missing",
    "node.version-unsupported": "core.warn.node_version",
    "openspec.missing": "core.warn.openspec_missing",
    "openspec.version-unsupported": "core.warn.openspec_version",
}


def _lookup(key: str, fallback: str) -> str:
    translated = tr(key)
    return fallback if translated == key else translated


def localize_recommended(action: object) -> str:
    text = str(action)
    return _lookup(f"core.recommended.{text}", text)


def localize_action_kind(kind: object) -> str:
    text = str(kind)
    return _lookup(f"core.kind.{text.lower()}", text.upper())


def localize_action_reason(reason: object) -> str:
    text = str(reason or "").strip()
    if not text:
        return ""
    key = _ACTION_REASONS.get(text)
    if key:
        return tr(key)
    return localize_core_text(text)


def localize_domain(domain: object) -> str:
    text = str(domain)
    return _lookup(f"core.domain.{text}", text)


def localize_core_text(text: str) -> str:
    raw = (text or "").strip()
    if not raw:
        return ""
    if raw in _RAW_TEXT:
        return tr(_RAW_TEXT[raw])
    for prefix, key in (
        ("not a Git repository:", "core.diag.not_git"),
        ("not a git repository:", "core.diag.not_git"),
    ):
        if raw.startswith(prefix):
            detail = raw[len(prefix):].strip()
            return tr(key, detail=detail)
    if raw.startswith("target must be a Git repository root:"):
        detail = raw.split(":", 1)[1].strip()
        return tr("core.diag.not_git_root", detail=detail)
    if raw.startswith("project directory does not exist:"):
        detail = raw.split(":", 1)[1].strip()
        return tr("core.diag.root_missing", detail=detail)
    return raw


def localize_diagnostic(item: object) -> str:
    if not isinstance(item, dict):
        return localize_core_text(str(item))
    code = str(item.get("code") or "")
    message = str(item.get("message") or "")
    if code == "project.not-git-repo":
        if message.startswith("target must be a Git repository root:"):
            detail = message.split(":", 1)[1].strip()
            return tr("core.diag.not_git_root", detail=detail)
        if message.startswith("not a Git repository:"):
            detail = message.split(":", 1)[1].strip()
            return tr("core.diag.not_git", detail=detail)
        return tr("core.diag.not_git_generic")
    if code == "project.root-missing":
        detail = message.split(":", 1)[1].strip() if ":" in message else message
        return tr("core.diag.root_missing", detail=detail)
    if code == "onboarding.blocked-state":
        state = str(item.get("state") or "")
        state_key = f"onboarding.state.{state}"
        state_label = tr(state_key)
        if state_label == state_key:
            state_label = state
        return tr(
            "onboarding.blocked_state_reason",
            project=str(item.get("project") or ""),
            state=state_label,
        )
    if code == "migration.required":
        return tr("core.diag.relayout") if "relayout" in message else tr("core.diag.legacy")
    if code == "kit.version-mismatch":
        return tr("core.diag.version_mismatch")
    if code == "upgrade.not-required":
        return tr("core.diag.upgrade_not_required")
    if code == "upgrade.not-installed":
        return tr("core.diag.upgrade_not_installed")
    if code == "gates.config-invalid":
        detail = localize_core_text(message) or message
        return tr("core.diag.gates_invalid", detail=detail)
    localized = localize_core_text(message)
    return localized or code or message


def localize_warning(item: object) -> str:
    if not isinstance(item, dict):
        return localize_core_text(str(item))
    code = str(item.get("code") or "")
    message = str(item.get("message") or "")
    if code == "onboarding.preserved":
        files = message.split(":", 1)[1].strip() if ":" in message else "none"
        if files == "none":
            files = tr("core.none")
        return tr("core.warn.preserved", files=files)
    key = _WARNINGS.get(code)
    if key:
        return tr(key)
    localized = localize_core_text(message)
    return localized or code


def localize_check_name(name: object) -> str:
    text = str(name)
    return _lookup(f"core.check.{text}", text)


def localize_check_message(name: object, message: object) -> str:
    check_name = str(name)
    raw = str(message or "")
    if check_name == "kit-identity":
        match = re.fullmatch(r"installed version (\S+)", raw)
        if match:
            return tr("core.check_msg.installed", version=match.group(1))
        match = re.fullmatch(r"installed version (\S+) is newer than Core (\S+)", raw)
        if match:
            return tr(
                "core.check_msg.installed_newer", version=match.group(1), core=match.group(2)
            )
        match = re.fullmatch(r"installed version (\S+) is behind Core (\S+)", raw)
        if match:
            return tr(
                "core.check_msg.installed_behind", version=match.group(1), core=match.group(2)
            )
        if raw == "not installed (.hek/VERSION missing)":
            return tr("core.check_msg.not_installed")
    if check_name == "legacy-formats":
        if raw == "no active legacy formats":
            return tr("core.check_msg.no_legacy")
        match = re.fullmatch(r"legacy active files present: (.*)", raw)
        if match:
            return tr("core.check_msg.legacy_present", files=match.group(1))
    if check_name == "kit-files":
        if raw == "kit files match recorded manifest":
            return tr("core.check_msg.kit_match")
        if raw == "kit-identity.json missing":
            return tr("core.check_msg.kit_missing")
        match = re.fullmatch(r"(\d+) kit file\(s\) drifted: (.*)", raw)
        if match:
            return tr("core.check_msg.kit_drift", count=match.group(1), files=match.group(2))
    if check_name == "identity":
        if raw == "identity.yaml missing":
            return tr("core.check_msg.identity_missing")
        match = re.fullmatch(r"identity v2 valid \((.*)\)", raw)
        if match:
            return tr("core.check_msg.identity_valid", unit_id=match.group(1))
    if check_name == "placeholders":
        if raw == "no unfilled placeholders":
            return tr("core.check_msg.no_placeholders")
        match = re.fullmatch(r"(\d+) placeholder\(s\) require project facts", raw)
        if match:
            return tr("core.check_msg.placeholders", count=match.group(1))
    if check_name in ("agent-policy", "profile"):
        match = re.fullmatch(r"(\S+) valid", raw)
        if match:
            return tr("core.check_msg.file_valid", path=match.group(1))
        match = re.fullmatch(r"(\S+) missing", raw)
        if match:
            return tr("core.check_msg.file_missing", path=match.group(1))
        if ": " in raw:
            path, error = raw.split(": ", 1)
            return tr("core.check_msg.file_invalid", path=path, error=error)
    if check_name == "openspec":
        if raw == "openspec/config.yaml missing":
            return tr("core.check_msg.openspec_missing")
        if raw == "openspec/config.yaml present":
            return tr("core.check_msg.openspec_present")
        if raw == "openspec/config.yaml present; harness-engineering schema ready":
            return tr("core.check_msg.openspec_schema_ready")
        match = re.fullmatch(r"openspec/config.yaml present but harness-engineering schema incomplete \((.*)\)", raw)
        if match:
            return tr("core.check_msg.openspec_schema_missing", detail=match.group(1))
        match = re.fullmatch(r"openspec/config.yaml uses schema '([^']+)' instead of 'harness-engineering'", raw)
        if match:
            return tr("core.check_msg.openspec_schema_mismatch", schema=match.group(1))
    if check_name == "legacy-references":
        if raw == "no stale HEK v1 path references":
            return tr("core.check_msg.legacy_refs_ok")
        match = re.fullmatch(r"stale HEK v1 path references in ([^(]+) \(.*\)", raw)
        if match:
            return tr("core.check_msg.legacy_refs_failed", files=match.group(1).strip())
    if check_name == "platform-skills":
        match = re.fullmatch(r"OpenSpec Skills ready in (\S+) \((\d+) files\)", raw)
        if match:
            return tr("core.check_msg.platform_skills_ready", root=match.group(1), count=match.group(2))
        match = re.fullmatch(r"OpenSpec platform Skills stale in (\S+) \((\d+) drifted\)", raw)
        if match:
            return tr("core.check_msg.platform_skills_stale", root=match.group(1), count=match.group(2))
        match = re.fullmatch(r"OpenSpec Skills not registered for (\S+) in (\S+) \((\d+) missing\)", raw)
        if match:
            return tr("core.check_msg.platform_skills_missing", agent=match.group(1), root=match.group(2), count=match.group(3))
    if check_name == "skill-copies":
        if raw == "no legacy engineering Skill copies":
            return tr("core.check_msg.skill_copies_ok")
        match = re.fullmatch(r"legacy engineering Skill copies present: (.+)", raw)
        if match:
            return tr("core.check_msg.skill_copies_legacy", paths=match.group(1))
    if check_name == "gates-config":
        match = re.fullmatch(r"(\d+) gates enabled", raw)
        if match:
            return tr("core.check_msg.gates_enabled", count=match.group(1))
    if check_name == "skills":
        if raw == "engineering Skill assets missing from Core":
            return tr("core.check_msg.skills_missing_core")
        match = re.fullmatch(r"engineering Skill (\S+) hosted by HEK Core \((\d+) files\)", raw)
        if match:
            return tr(
                "core.check_msg.skills_ready",
                version=match.group(1),
                count=match.group(2),
            )
    if check_name == "agent-onboarding":
        if raw == "no agent onboarding state recorded yet":
            return tr("core.check_msg.agent_state_not_recorded")
        match = re.fullmatch(r"agent state (\S+) \(valid state machine transitions\)", raw)
        if match:
            return tr("core.check_msg.agent_state_valid", state=match.group(1))
        match = re.fullmatch(r"agent state (\S+): (.*)", raw)
        if match:
            return tr(
                "core.check_msg.agent_state_blocked",
                state=match.group(1),
                message=match.group(2),
            )
        prefix = "invalid .hek/state/agent-onboarding.json: "
        if raw.startswith(prefix):
            return tr("core.check_msg.agent_state_invalid", errors=raw[len(prefix):])
    localized = localize_core_text(raw)
    return localized or raw


def collect_messages(items: Any, localizer: Any) -> list[str]:
    result: list[str] = []
    if not isinstance(items, list):
        return result
    for item in items:
        text = localizer(item)
        if text and text not in result:
            result.append(text)
    return result
