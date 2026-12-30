"""Deterministic operation risk policy for agent tool permissions.

The policy classifies each tool call into one of six risk tiers and maps the
tier to an ``allow`` / ``ask`` / ``deny`` decision:

* ``read`` / ``test`` / ``local_write``: default ``allow``
* ``commit`` / ``merge``: default ``ask``
* ``deploy``: default ``deny``

Deny wins over any allow, and ``deny_patterns`` globs match the full shell
command text with highest priority. A small built-in list of destructive
commands (for example recursive root deletion) is always denied when the
policy is enabled.

The policy is disabled by default, stored at
``<HEK_GLOBAL_DIR>/operation-policy.yaml``::

    schema_version: 1
    enabled: true
    rules:
      read: allow
      test: allow
      local_write: allow
      commit: ask
      merge: ask
      deploy: deny
    deny_patterns: ["git push --force*"]

Callers treat ``allow`` as "the policy does not require user approval" (the
caller's own permission mode still applies), ``ask`` as "require explicit user
approval even in full-access mode" and ``deny`` as "always reject".
"""

from __future__ import annotations

import fnmatch
import os
import re
import shlex
from pathlib import Path
from typing import Any

from ..config import global_dir
from ..kernel.yaml import YamlError, parse_yaml

OPERATION_POLICY_FILE = "operation-policy.yaml"
RISK_TIERS = ("read", "test", "local_write", "commit", "merge", "deploy")
DECISIONS = ("allow", "ask", "deny")
DEFAULT_RULES = {
    "read": "allow",
    "test": "allow",
    "local_write": "allow",
    "commit": "ask",
    "merge": "ask",
    "deploy": "deny",
}
_TIER_RANK = {tier: index for index, tier in enumerate(RISK_TIERS)}

_SHELL_TOOL_HINTS = ("bash", "shell", "command", "terminal", "exec", "powershell", "cmd", "run_command")
_WRITE_TOOL_HINTS = ("write", "edit", "delete", "move", "create", "rename", "patch", "notebookedit", "apply_patch")
_READ_ONLY_TOOLS = {
    "read", "read_file", "grep", "glob", "ls", "list", "list_dir", "find", "find_files",
    "webfetch", "web_fetch", "websearch", "web_search", "fetch", "search", "view", "cat",
    "askuserquestion", "ask_user_question",
}

_READ_COMMANDS = {
    "ls", "dir", "cat", "type", "head", "tail", "less", "more", "grep", "egrep", "fgrep",
    "rg", "ripgrep", "find", "pwd", "echo", "printf", "wc", "stat", "file", "tree", "du",
    "df", "which", "where", "whoami", "date", "env", "printenv", "uname", "hostname",
    "sort", "uniq", "cut", "diff", "cmp", "realpath", "dirname", "basename", "true",
    "false", "cd", "pwd", "sleep",
}
_TEST_COMMANDS = {
    "pytest", "tox", "nox", "jest", "vitest", "mocha", "rspec", "phpunit", "ctest",
    "mypy", "pyright", "flake8", "pylint", "eslint", "stylelint", "tsc",
}
_DEPLOY_COMMANDS = {
    "kubectl", "helm", "terraform", "tofu", "scp", "ssh", "sftp", "ansible-playbook",
    "twine", "serverless", "sls", "flyctl", "vercel", "netlify", "wrangler",
}
_DEPLOY_PROGRAMS = {"aws", "gcloud", "az"}
_DEPLOY_SUBCOMMANDS = {
    ("npm", "publish"), ("yarn", "publish"), ("pnpm", "publish"), ("bun", "publish"),
    ("docker", "push"), ("podman", "push"), ("gh", "release"), ("cargo", "publish"),
    ("dotnet", "nuget", "push"),
}
_GIT_COMMIT_SUBCOMMANDS = {"commit", "tag", "revert", "am", "apply"}
_GIT_MERGE_SUBCOMMANDS = {"merge", "rebase", "cherry-pick", "pull"}
_GIT_READ_SUBCOMMANDS = {
    "status", "diff", "log", "show", "branch", "rev-parse", "ls-files", "ls-tree", "blame",
    "grep", "remote", "describe", "shortlog", "cat-file", "name-rev", "check-ignore", "help",
}
_TEST_GIT_SUBCOMMANDS = {"fetch", "clone", "init", "config"}
_PYTHON_TEST_MODULES = {"pytest", "unittest", "mypy", "flake8", "ruff", "black", "isort", "pyright"}
_PACKAGE_MANAGERS = {"npm", "yarn", "pnpm", "bun"}

_BUILTIN_DANGEROUS = (
    re.compile(r"(?:^|[;&|]\s*)rm\s+-[a-z]*r[a-z]*f[a-z]*\s+(?:/|~|/\*|~/\*|\$home|%userprofile%)(?:\s|$|\*)", re.IGNORECASE),
    re.compile(r"(?:^|[;&|]\s*)rm\s+-[a-z]*f[a-z]*r[a-z]*\s+(?:/|~|/\*|~/\*|\$home|%userprofile%)(?:\s|$|\*)", re.IGNORECASE),
    re.compile(r"\bmkfs(?:\.\w+)?\b", re.IGNORECASE),
    re.compile(r"(?:^|[;&|]\s*)(?:shutdown|reboot|halt|poweroff)\b", re.IGNORECASE),
    re.compile(r"\bdd\b[^\n]*\bof=/dev/", re.IGNORECASE),
    re.compile(r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:", re.IGNORECASE),
    re.compile(r"\bformat\s+[a-z]:", re.IGNORECASE),
    re.compile(r"\bdel\s+/[fsq]+\s+[a-z]:\\", re.IGNORECASE),
    re.compile(r"\bremove-item\b[^\n]*-recurse[^\n]*-force\s+['\"]?[a-z]:\\", re.IGNORECASE),
)
_DENY_RULE_ORDER = ("builtin_dangerous", "deny_pattern", "policy_rule")


class OperationPolicyError(ValueError):
    """Raised when the operation policy file is malformed."""


def policy_path() -> Path:
    return global_dir() / OPERATION_POLICY_FILE


def default_policy() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "enabled": False,
        "rules": dict(DEFAULT_RULES),
        "deny_patterns": [],
    }


def validate_policy(data: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["operation policy must be a mapping"]
    if data.get("schema_version") != 1:
        errors.append("operation policy schema_version must be 1")
    if not isinstance(data.get("enabled", False), bool):
        errors.append("operation policy enabled must be a boolean")
    rules = data.get("rules", {})
    if not isinstance(rules, dict):
        errors.append("operation policy rules must be a mapping")
    else:
        for tier, decision in rules.items():
            if tier not in RISK_TIERS:
                errors.append(f"unknown operation policy tier: {tier}")
            elif decision not in DECISIONS:
                errors.append(f"operation policy decision for {tier} must be allow, ask or deny")
    patterns = data.get("deny_patterns", [])
    if not isinstance(patterns, list) or not all(isinstance(item, str) and item.strip() for item in patterns):
        errors.append("operation policy deny_patterns must be a list of non-empty strings")
    return errors


def load_policy(path: Path | str | None = None) -> dict[str, Any]:
    target = Path(path) if path is not None else policy_path()
    if not target.is_file():
        return default_policy()
    try:
        parsed = parse_yaml(target.read_text(encoding="utf-8"))
    except (OSError, YamlError) as exc:
        raise OperationPolicyError(f"cannot read operation policy: {exc}") from exc
    errors = validate_policy(parsed)
    if errors:
        raise OperationPolicyError("; ".join(errors))
    policy = default_policy()
    policy["enabled"] = bool(parsed.get("enabled", False))
    rules = dict(DEFAULT_RULES)
    rules.update({str(k): str(v) for k, v in (parsed.get("rules") or {}).items()})
    policy["rules"] = rules
    policy["deny_patterns"] = [str(item) for item in (parsed.get("deny_patterns") or [])]
    return policy


def _command_text(tool_input: Any) -> str:
    if not isinstance(tool_input, dict):
        return ""
    for key in ("command", "cmd", "script", "input"):
        value = tool_input.get(key)
        if isinstance(value, str):
            return value
        if isinstance(value, list) and value and all(isinstance(item, str) for item in value):
            return " ".join(value)
    return ""


def _command_tokens(command: str) -> list[str]:
    try:
        return shlex.split(command, posix=(os.name != "nt"))
    except ValueError:
        return command.split()


def _classify_git(tokens: list[str]) -> str:
    index = 1
    while index < len(tokens):
        token = tokens[index]
        if token in ("-C", "-c", "--git-dir", "--work-tree", "--namespace"):
            index += 2
            continue
        if token.startswith("-"):
            index += 1
            continue
        subcommand = token.lower()
        if subcommand in _GIT_READ_SUBCOMMANDS:
            return "read"
        if subcommand in _TEST_GIT_SUBCOMMANDS:
            return "test"
        if subcommand in _GIT_COMMIT_SUBCOMMANDS:
            return "commit"
        if subcommand in _GIT_MERGE_SUBCOMMANDS:
            return "merge"
        if subcommand == "push":
            return "deploy"
        return "local_write"
    return "read"


def _classify_argv(tokens: list[str]) -> str:
    if not tokens:
        return "read"
    first = os.path.basename(str(tokens[0])).lower()
    for suffix in (".exe", ".cmd", ".bat"):
        if first.endswith(suffix):
            first = first[: -len(suffix)]
    rest = [str(item).lower() for item in tokens[1:]]
    if first == "git":
        return _classify_git(tokens)
    if first in ("python", "python3", "py"):
        if len(rest) >= 2 and rest[0] == "-m":
            module = rest[1]
            if module in _PYTHON_TEST_MODULES:
                return "test"
            return "local_write"
        return "local_write"
    if first in ("pip", "pip3", "uv", "poetry"):
        if "install" in rest or "add" in rest or "sync" in rest or "build" in rest:
            return "local_write"
        return "read" if rest and rest[0] in ("list", "show", "freeze", "check") else "local_write"
    if first in _PACKAGE_MANAGERS:
        if not rest:
            return "read"
        subcommand = rest[0]
        if subcommand == "publish":
            return "deploy"
        if subcommand in ("test", "lint", "typecheck", "check") or subcommand.startswith("test"):
            return "test"
        if subcommand == "run" and len(rest) > 1:
            script = rest[1]
            if script in ("test", "lint", "typecheck", "check") or script.startswith("test"):
                return "test"
            if script in ("build", "format", "dev", "start"):
                return "local_write"
            return "local_write"
        if subcommand in ("ls", "list", "view", "outdated", "audit", "info", "why"):
            return "read"
        return "local_write"
    if first == "docker":
        if len(rest) >= 1 and rest[0] == "push":
            return "deploy"
        return "read" if rest and rest[0] in ("ps", "images", "logs", "inspect", "version", "info") else "local_write"
    if first in ("go", "cargo", "dotnet", "mvn", "gradle", "gradlew"):
        if "test" in rest:
            return "test"
        if first == "cargo" and rest and rest[0] == "publish":
            return "deploy"
        if first == "dotnet" and rest and rest[0] == "nuget" and len(rest) > 1 and rest[1] == "push":
            return "deploy"
        if "build" in rest or "run" in rest or "install" in rest:
            return "local_write"
        return "read" if rest and rest[0] in ("version", "list", "env", "--version") else "local_write"
    if first == "go" and rest and rest[0] == "test":
        return "test"
    if first in ("make", "cmake", "ninja", "msbuild"):
        if any("test" in item for item in rest):
            return "test"
        return "local_write"
    if first == "ruff":
        if rest and rest[0] in ("check", "format") and "--check" in rest:
            return "test"
        if rest and rest[0] == "check":
            return "test"
        return "local_write"
    if first in ("black", "isort", "prettier", "eslint", "tsc", "mypy", "pyright", "flake8"):
        if "--check" in rest or first in ("eslint", "tsc", "mypy", "pyright", "flake8"):
            return "test"
        return "local_write"
    if first in ("pytest", "jest", "vitest", "mocha", "rspec", "phpunit", "ctest") or first in _TEST_COMMANDS:
        return "test"
    if first in ("curl", "wget", "http"):
        return "local_write"
    if first in ("git", "tar", "zip", "unzip", "cp", "mv", "mkdir", "touch", "rm", "rmdir", "ln", "chmod", "chown", "sed", "awk", "patch"):
        if first in ("sed", "awk") and not any(flag in rest for flag in ("-i", "--in-place", "inplace")):
            return "read"
        if first in ("tar", "zip", "unzip") and not any(flag in rest for flag in ("-c", "-x", "-t")) and not rest:
            return "read"
        return "local_write"
    if first in _DEPLOY_COMMANDS:
        return "deploy"
    if first in _DEPLOY_PROGRAMS:
        return "deploy" if len(rest) <= 1 or rest[0] not in ("configure", "version", "help", "list", "describe", "get") else "read"
    if first in _READ_COMMANDS:
        if first in ("find",) and any(item in ("-delete", "-exec", "-execdir", "-ok") for item in rest):
            return "local_write"
        if first == "sed" and "-i" in rest:
            return "local_write"
        return "read"
    return "local_write"


def _split_command_segments(command: str) -> list[str]:
    segments = re.split(r"\s*(?:&&|\|\||;|\||\n)\s*", command)
    return [segment.strip() for segment in segments if segment.strip()]


def _strip_wrappers(tokens: list[str]) -> list[str]:
    remaining = list(tokens)
    while remaining:
        first = os.path.basename(str(remaining[0])).lower()
        if first in ("sudo", "doas", "nohup", "time", "command", "exec", "nice"):
            remaining = remaining[1:]
            while remaining and remaining[0].startswith("-"):
                remaining = remaining[1:]
            continue
        if first == "env":
            remaining = remaining[1:]
            while remaining and (remaining[0].startswith("-") or "=" in remaining[0]):
                remaining = remaining[1:]
            continue
        if first == "timeout":
            remaining = remaining[1:]
            while remaining and remaining[0].startswith("-"):
                remaining = remaining[1:]
            if remaining:
                remaining = remaining[1:]
            continue
        if "=" in first and not first.startswith("="):
            remaining = remaining[1:]
            continue
        break
    return remaining


def _classify_command(command: str) -> str:
    text = command.strip()
    if not text:
        return "read"
    selected = "read"
    for segment in _split_command_segments(text):
        tokens = _strip_wrappers(_command_tokens(segment))
        if not tokens:
            continue
        tier = _classify_argv(tokens)
        if ">" in segment or ">>" in segment:
            if _TIER_RANK[tier] < _TIER_RANK["local_write"]:
                tier = "local_write"
        if _TIER_RANK[tier] > _TIER_RANK[selected]:
            selected = tier
        if selected == "deploy":
            break
    return selected


def classify_tool_call(tool_name: str, tool_input: Any) -> str:
    """Return the risk tier for one tool invocation."""
    name = str(tool_name or "").strip().lower()
    input_dict = tool_input if isinstance(tool_input, dict) else {}
    command = _command_text(input_dict)
    if name in _READ_ONLY_TOOLS:
        return "read"
    if any(hint in name for hint in _SHELL_TOOL_HINTS) or command:
        return _classify_command(command) if command else "local_write"
    if name in ("askuserquestion", "ask_user_question"):
        return "read"
    if any(hint in name for hint in _WRITE_TOOL_HINTS):
        return "local_write"
    if any(hint in name for hint in ("read", "grep", "glob", "list", "find", "search", "fetch")):
        return "read"
    if "todo" in name:
        return "read"
    return "local_write"


def _builtin_dangerous(command: str) -> bool:
    return any(pattern.search(command) for pattern in _BUILTIN_DANGEROUS)


def evaluate_policy(
    tool_name: str,
    tool_input: Any,
    *,
    policy: dict[str, Any] | None = None,
    path: Path | str | None = None,
) -> dict[str, Any]:
    """Evaluate the policy for one tool call.

    Returns ``enabled`` (whether the policy is active), ``decision``
    (``allow``/``ask``/``deny``), ``tier``, ``reason`` and ``rule``.
    Raises :class:`OperationPolicyError` when the loaded policy is invalid.
    """
    active = policy if policy is not None else load_policy(path)
    tier = classify_tool_call(tool_name, tool_input)
    command = _command_text(tool_input) if isinstance(tool_input, dict) else ""
    outcome: dict[str, Any] = {
        "enabled": bool(active.get("enabled")),
        "decision": "allow",
        "tier": tier,
        "reason": "operation policy disabled",
        "rule": "disabled",
    }
    if not outcome["enabled"]:
        return outcome
    rules = active.get("rules") if isinstance(active.get("rules"), dict) else DEFAULT_RULES
    if command:
        if _builtin_dangerous(command):
            outcome.update({"decision": "deny", "reason": "built-in dangerous command", "rule": "builtin_dangerous"})
            return outcome
        lowered = command.strip().lower()
        for pattern in active.get("deny_patterns") or []:
            if fnmatch.fnmatchcase(lowered, str(pattern).strip().lower()):
                outcome.update({"decision": "deny", "reason": f"matched deny pattern {pattern}", "rule": "deny_pattern"})
                return outcome
    decision = str(rules.get(tier) or DEFAULT_RULES.get(tier, "allow"))
    if decision not in DECISIONS:
        decision = "deny"
    outcome.update(
        {
            "decision": decision,
            "reason": f"risk tier {tier} -> {decision}",
            "rule": "policy_rule",
        }
    )
    return outcome


def allow_option_id(options: list[Any]) -> str:
    """Return the first allow option id from a permission request, if any."""
    for option in options:
        kind = str(getattr(option, "kind", "") or "")
        option_id = str(getattr(option, "id", "") or "")
        if kind.startswith("allow") and option_id:
            return option_id
    return "allow_once"


__all__ = [
    "DECISIONS",
    "DEFAULT_RULES",
    "OPERATION_POLICY_FILE",
    "OperationPolicyError",
    "RISK_TIERS",
    "allow_option_id",
    "classify_tool_call",
    "default_policy",
    "evaluate_policy",
    "load_policy",
    "policy_path",
    "validate_policy",
]
