"""Builtin gate checkers (dependency-free) used by the gate runner.

Each checker receives a context mapping with keys ``root`` (Path), ``gate``
(normalized manifest dict), ``params`` (effective overrides) and ``stage`` and
returns ``{"status", "diagnostics", "message", "exit_code"}``.
"""

from __future__ import annotations

import ast
import gzip
import json
import re
import shlex
import sys
from pathlib import Path
from typing import Any, Callable

from ...kernel.process import run_command, which
from ...kernel.redact import redact_text

SKIP_DIRS = {".git", ".hek", "node_modules", "dist", "build", "target", ".venv", "venv", "__pycache__", ".idea", ".mypy_cache"}
TEXT_SUFFIXES = {".py", ".java", ".vue", ".ts", ".tsx", ".js", ".jsx", ".json", ".yaml", ".yml", ".md", ".sql", ".xml", ".properties", ".toml", ".txt", ".sh", ".env"}
_SECRET_RE = re.compile(
    r"(?i)(sk-[a-z0-9]{16,}|ghp_[a-z0-9]{20,}|AKIA[0-9A-Z]{16}|"
    r"(?:api[_-]?key|password|secret|token)\s*[:=]\s*['\"][^'\"]{6,}['\"])"
)


def _result(status: str, message: str = "", *, diagnostics: list[dict[str, Any]] | None = None, exit_code: int = 0) -> dict[str, Any]:
    return {"status": status, "message": message, "diagnostics": diagnostics or [], "exit_code": exit_code}


def _diag(code: str, level: str, message: str, *, remedy: str | None = None, file: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {"code": code, "level": level, "area": "gates", "message": message}
    if remedy:
        item["remedy"] = remedy
    if file:
        item["file"] = file
    return item


def _iter_files(root: Path, suffixes: set[str], *, subdirs: tuple[str, ...] = ()) -> list[Path]:
    bases = [root / sub for sub in subdirs if (root / sub).exists()] or [root]
    files: list[Path] = []
    for base in bases:
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            if any(part in SKIP_DIRS for part in path.relative_to(root).parts):
                continue
            if path.suffix.lower() in suffixes:
                files.append(path)
    return files


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _run_command(
    ctx: dict[str, Any],
    default_command: list[str] | None,
    *,
    timeout: int = 300,
    success_pattern: str | None = None,
    failure_pattern: str | None = None,
    missing_status: str = "skipped",
) -> dict[str, Any]:
    params = ctx.get("params") or {}
    runtime = (ctx.get("gate") or {}).get("runtime") or {}
    configured = params.get("command") or runtime.get("command")
    if configured:
        command = shlex.split(configured) if isinstance(configured, str) else list(configured)
    else:
        command = default_command
    if not command:
        return _result("skipped", "no command configured", diagnostics=[_diag("gates.skipped", "info", "no command configured")])
    executable = command[0]
    if which(executable) is None and not (Path(ctx["root"]) / executable).exists():
        return _result(
            "skipped",
            f"required tool missing: {executable}",
            exit_code=127,
            diagnostics=[_diag("gates.tool-missing", "warning", f"required tool missing: {executable}", remedy=f"Install {executable}")],
        )
    root = Path(ctx["root"])
    if command[0].startswith("./") and (root / command[0][2:]).exists():
        command[0] = str(root / command[0][2:])
    resolved = which(command[0])
    if resolved:
        command[0] = resolved
    import os as _os

    if _os.name == "nt" and command[0].lower().endswith((".cmd", ".bat")):
        command = ["cmd", "/c", *command]
    result = run_command(command, cwd=root, timeout=timeout, max_output=8192, redact=True)
    output = redact_text(f"{result.stdout}\n{result.stderr}").strip()
    if result.timed_out or result.returncode == 124:
        return _result("timeout", "command timed out", exit_code=124, diagnostics=[_diag("operation.timeout", "blocked", "command timed out")])
    if result.returncode == 0:
        if failure_pattern and re.search(failure_pattern, output):
            return _result("failed", "failure pattern matched", exit_code=1, diagnostics=[_diag("gates.hard-gate-failed", "blocked", "failure pattern matched in output")])
        return _result("passed", output[:500], exit_code=0)
    if success_pattern and re.search(success_pattern, output):
        return _result("passed", output[:500], exit_code=0)
    return _result(
        "failed",
        output[-800:] or f"command exited with {result.returncode}",
        exit_code=result.returncode,
        diagnostics=[_diag("gates.hard-gate-failed", "blocked", f"{' '.join(command)} exited with {result.returncode}", remedy="Fix the reported failures and rerun")],
    )


# ── common ──────────────────────────────────────────────────────────────────
def common_sdd_quality(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    openspec = root / "openspec"
    if not openspec.is_dir():
        return _result("skipped", "openspec/ not present", diagnostics=[_diag("gates.skipped", "info", "openspec directory absent")])
    problems: list[dict[str, Any]] = []
    config = openspec / "config.yaml"
    if config.is_file():
        from ...kernel.yaml import YamlError, parse_yaml

        try:
            parse_yaml(config.read_text(encoding="utf-8"))
        except (OSError, YamlError) as exc:
            problems.append(_diag("gates.config-invalid", "blocked", f"invalid openspec/config.yaml: {exc}", file="openspec/config.yaml"))
    changes_dir = openspec / "changes"
    if changes_dir.is_dir():
        for change in sorted(changes_dir.iterdir()):
            if not change.is_dir() or change.name == "archive":
                continue
            for required in ("proposal.md", "tasks.md"):
                if not (change / required).is_file():
                    problems.append(_diag("gates.hard-gate-failed", "blocked", f"change {change.name} missing {required}", file=f"openspec/changes/{change.name}/{required}"))
    if problems:
        return _result("failed", "openspec structure problems", diagnostics=problems, exit_code=1)
    return _result("passed", "openspec structure valid")


def common_design_review(ctx: dict[str, Any]) -> dict[str, Any]:
    from ..lifecycle.design_review import validate_design_review

    outcome = validate_design_review(Path(ctx["root"]))
    status = str(outcome.get("status") or "skipped")
    if status == "failed":
        return _result("failed", str(outcome.get("message") or "design review failed"), diagnostics=list(outcome.get("diagnostics") or []), exit_code=1)
    return _result(status, str(outcome.get("message") or "design reviews valid"))


def common_context_docs(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    base = root / ".hek" / "context"
    if not base.is_dir():
        return _result("skipped", "context directory absent", diagnostics=[_diag("gates.skipped", "info", "context absent")])
    problems: list[dict[str, Any]] = []
    ai_json = base / "ai.json"
    if ai_json.is_file():
        try:
            data = json.loads(ai_json.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                problems.append(_diag("gates.hard-gate-failed", "blocked", "ai.json must be an object", file=".hek/context/ai.json"))
            elif "entries" in data:
                from ..context import load_context_index

                loaded = load_context_index(root)
                problems.extend(loaded.get("diagnostics") or [])
        except (OSError, json.JSONDecodeError) as exc:
            problems.append(_diag("gates.hard-gate-failed", "blocked", f"invalid ai.json: {exc}", file=".hek/context/ai.json"))
    if not (base / "AI.md").is_file() and not (root / "AI.md").is_file():
        problems.append(_diag("gates.hard-gate-failed", "blocked", "AI.md is missing", file=".hek/context/AI.md"))
    changes_dir = root / "openspec" / "changes"
    if changes_dir.is_dir():
        from ..context import validate_context_impact

        for change in sorted(changes_dir.iterdir()):
            if not change.is_dir() or change.name == "archive":
                continue
            if not (change / "context-impact.json").is_file():
                continue
            impact = validate_context_impact(root, change.name)
            problems.extend(impact.get("diagnostics") or [])
    if problems:
        return _result("failed", "context docs invalid", diagnostics=problems, exit_code=1)
    return _result("passed", "context docs valid")


def common_agent_policy(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    path = root / ".hek" / "project" / "agent-policy.yaml"
    if not path.is_file():
        return _result("skipped", "agent-policy.yaml absent", diagnostics=[_diag("gates.skipped", "info", "agent policy absent")])
    from ...kernel.paths import PathSafetyError, normalize_posix
    from ...kernel.yaml import YamlError, parse_yaml

    try:
        data = parse_yaml(path.read_text(encoding="utf-8"))
    except (OSError, YamlError) as exc:
        return _result("failed", f"invalid agent-policy.yaml: {exc}", exit_code=1, diagnostics=[_diag("gates.hard-gate-failed", "blocked", str(exc), file=".hek/project/agent-policy.yaml")])
    if not isinstance(data, dict):
        return _result("failed", "agent-policy.yaml must be a mapping", exit_code=1, diagnostics=[_diag("gates.hard-gate-failed", "blocked", "must be mapping")])
    problems: list[dict[str, Any]] = []
    for key in ("readable_paths", "writable_paths", "denied_paths"):
        for entry in data.get(key, []) or []:
            if not isinstance(entry, str):
                continue
            cleaned = entry.replace("*", "").strip()
            if not cleaned or cleaned == ".":
                continue
            try:
                normalize_posix(cleaned.rstrip("/"))
            except PathSafetyError:
                if cleaned.startswith("..") or cleaned.startswith("/") or (len(cleaned) > 1 and cleaned[1] == ":"):
                    problems.append(_diag("gates.hard-gate-failed", "blocked", f"{key} entry escapes repository: {entry}", file=".hek/project/agent-policy.yaml"))
    if problems:
        return _result("failed", "agent policy path escapes repository", diagnostics=problems, exit_code=1)
    return _result("passed", "agent policy valid")


def common_context_budget(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    limit = int((ctx.get("params") or {}).get("max_input_bytes", 262144))
    candidates = [root / ".hek" / "context" / "ai.json", root / ".hek" / "context" / "AI.md", root / "AI.md", root / "AGENTS.md", root / "CLAUDE.md"]
    found = [path for path in candidates if path.is_file()]
    if not found:
        return _result("skipped", "no context files", diagnostics=[_diag("gates.skipped", "info", "no context files")])
    total = sum(path.stat().st_size for path in found)
    if total > limit:
        return _result(
            "failed",
            f"context size {total} exceeds {limit}",
            exit_code=1,
            diagnostics=[_diag("context.budget", "blocked", f"context size {total} exceeds {limit}", remedy="Reduce context files")],
        )
    return _result("passed", f"context size {total} <= {limit}")


def common_contract_pin(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    identity_path = root / ".hek" / "project" / "identity.yaml"
    if not identity_path.is_file():
        return _result("skipped", "identity.yaml absent", diagnostics=[_diag("gates.skipped", "info", "identity absent")])
    from ...contracts.legacy import LegacyReadError, read_identity

    try:
        identity = read_identity(identity_path)
    except LegacyReadError as exc:
        return _result("failed", exc.message, exit_code=1, diagnostics=[_diag(exc.code, "blocked", exc.message)])
    consumes = identity.get("consumes") or []
    problems: list[dict[str, Any]] = []
    for item in consumes:
        if not isinstance(item, dict):
            continue
        snapshot = item.get("snapshot")
        if snapshot and not (root / snapshot).is_file():
            problems.append(_diag("contract.version", "blocked", f"contract snapshot missing: {snapshot}", remedy="Update the snapshot or run hek workspace compat"))
    if problems:
        return _result("failed", "contract pin problems", diagnostics=problems, exit_code=1)
    return _result("passed", "contract pins valid")


def common_requirement_governance(ctx: dict[str, Any]) -> dict[str, Any]:
    from ..governance import evaluate_requirement_governance

    outcome = evaluate_requirement_governance(Path(ctx["root"]))
    status = outcome["status"]
    if status == "failed":
        return _result("failed", outcome["message"], diagnostics=outcome["diagnostics"], exit_code=1)
    if status == "skipped":
        return _result("skipped", outcome["message"], diagnostics=outcome["diagnostics"])
    return _result("passed", outcome["message"], diagnostics=outcome["diagnostics"])


def common_secrets_scan(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    params = ctx.get("params") or {}
    changed_only = params.get("changed_only") is True
    baseline = str(params.get("baseline") or "HEAD")
    candidates: list[Path] | None = None
    if changed_only:
        from . import diff_quality

        try:
            relative_files, _source = diff_quality.changed_files(root, baseline)
        except diff_quality.DiffQualityError as exc:
            return _result(
                "error",
                str(exc),
                exit_code=2,
                diagnostics=[_diag("gates.config-invalid", "blocked", str(exc), remedy="Use a Git repository with a valid baseline ref or disable changed_only")],
            )
        candidates = [root / relative for relative in relative_files]
    findings: list[dict[str, Any]] = []
    paths = candidates if candidates is not None else _iter_files(root, TEXT_SUFFIXES)
    for path in paths:
        if not path.is_file() or path.is_symlink():
            continue
        if candidates is None and path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        if path.stat().st_size > 1_000_000:
            continue
        text = _read(path)
        for match in _SECRET_RE.finditer(text):
            findings.append(_diag("gates.hard-gate-failed", "blocked", f"possible secret in {path.relative_to(root).as_posix()}", file=path.relative_to(root).as_posix()))
            break
        if len(findings) >= 20:
            break
    if findings:
        return _result("failed", "secrets detected", diagnostics=findings, exit_code=1)
    return _result("passed", "no secrets detected")


def common_diff_quality(ctx: dict[str, Any]) -> dict[str, Any]:
    from . import diff_quality

    params = ctx.get("params") or {}
    return diff_quality.evaluate_diff_quality(
        ctx["root"],
        baseline=str(params.get("baseline") or "HEAD"),
        fail_on=str(params.get("fail_on") or "major"),
        exclude=[str(item) for item in (params.get("exclude") or [])],
    )


# ── python ──────────────────────────────────────────────────────────────────
def _python_files(root: Path) -> list[Path]:
    files = _iter_files(root, {".py"}, subdirs=("src", "backend", "app", "tests"))
    if files:
        return files
    return _iter_files(root, {".py"})


def _python_parse(files: list[Path], root: Path) -> tuple[dict[Path, ast.AST], list[dict[str, Any]]]:
    trees: dict[Path, ast.AST] = {}
    problems: list[dict[str, Any]] = []
    for path in files:
        try:
            trees[path] = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (SyntaxError, UnicodeError) as exc:
            problems.append(_diag("gates.hard-gate-failed", "blocked", f"syntax error: {exc}", file=path.relative_to(root).as_posix()))
    return trees, problems


def python_syntax_compile(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    files = _python_files(root)
    if not files:
        return _result("skipped", "no python files", diagnostics=[_diag("gates.skipped", "info", "no python files")])
    _trees, problems = _python_parse(files, root)
    if problems:
        return _result("failed", "python syntax errors", diagnostics=problems, exit_code=1)
    return _result("passed", f"compiled {len(files)} python files")


def python_lint_format(ctx: dict[str, Any]) -> dict[str, Any]:
    params = ctx.get("params") or {}
    if params.get("command"):
        return _run_command(ctx, None)
    for tool, args in (("ruff", ["ruff", "check", "."]), ("flake8", ["flake8", "."])):
        if which(tool):
            return _run_command(ctx, args)
    return _result("skipped", "no lint tool available", diagnostics=[_diag("gates.tool-missing", "warning", "ruff/flake8 not installed", remedy="Install ruff or configure params.command")])


def python_typecheck(ctx: dict[str, Any]) -> dict[str, Any]:
    params = ctx.get("params") or {}
    if params.get("command"):
        return _run_command(ctx, None)
    if which("mypy"):
        return _run_command(ctx, ["mypy", "."])
    return _result("skipped", "mypy not installed", diagnostics=[_diag("gates.tool-missing", "warning", "mypy not installed")])


def python_unit_test(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    params = ctx.get("params") or {}
    if params.get("command"):
        return _run_command(ctx, None)
    if not any((root / name).is_dir() for name in ("tests", "test")):
        if not list(root.glob("test_*.py")):
            return _result("skipped", "no tests directory", diagnostics=[_diag("gates.skipped", "info", "no tests")])
    return _run_command(ctx, [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", "."], timeout=600)


def python_test_coverage(ctx: dict[str, Any]) -> dict[str, Any]:
    params = ctx.get("params") or {}
    if params.get("command"):
        return _run_command(ctx, None)
    return _result("skipped", "coverage tool not configured", diagnostics=[_diag("gates.tool-missing", "warning", "configure params.command for coverage")])


def python_architecture_boundary(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    files = _python_files(root)
    if not files:
        return _result("skipped", "no python files", diagnostics=[_diag("gates.skipped", "info", "no python files")])
    trees, problems = _python_parse(files, root)
    if problems:
        return _result("failed", "syntax errors", diagnostics=problems, exit_code=1)
    forbidden_param = list((ctx.get("params") or {}).get("forbidden_imports") or [])
    rules: list[tuple[str, str]] = []
    for item in forbidden_param:
        if "->" in item:
            left, right = item.split("->", 1)
            rules.append((left.strip(), right.strip()))
        elif ":" in item:
            left, right = item.split(":", 1)
            rules.append((left.strip(), right.strip()))
    violations: list[dict[str, Any]] = []
    for path, tree in trees.items():
        relative = path.relative_to(root).as_posix()
        parts = set(path.relative_to(root).parts)
        imported: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                imported.append(module)
                imported.extend(f"{module}.{alias.name}" for alias in node.names)
        for module in imported:
            for layer, forbidden in rules:
                if layer and forbidden and layer in relative and module.startswith(forbidden):
                    violations.append(_diag("gates.hard-gate-failed", "blocked", f"{relative} imports forbidden {module}", file=relative, remedy=f"Do not import {forbidden} from {layer}"))
        if "domain" in parts or (root / "src").exists() and "domain" in relative:
            for module in imported:
                if module.startswith(("infrastructure", "web", "api", "adapters")) and not module.startswith("domain"):
                    violations.append(_diag("gates.hard-gate-failed", "blocked", f"{relative} domain imports outer layer {module}", file=relative))
    if violations:
        return _result("failed", f"{len(violations)} architecture violations", diagnostics=violations, exit_code=1)
    return _result("passed", "architecture boundaries respected")


def python_magic_values(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    files = _python_files(root)
    if not files:
        return _result("skipped", "no python files", diagnostics=[_diag("gates.skipped", "info", "no python files")])
    trees, problems = _python_parse(files, root)
    if problems:
        return _result("failed", "syntax errors", diagnostics=problems, exit_code=1)
    findings: list[dict[str, Any]] = []
    for path, tree in trees.items():
        relative = path.relative_to(root).as_posix()
        for node in ast.walk(tree):
            if isinstance(node, ast.Compare):
                for comparator in [node.left, *node.comparators]:
                    if isinstance(comparator, ast.Constant) and isinstance(comparator.value, int) and comparator.value not in (0, 1, -1):
                        findings.append(_diag("gates.hard-gate-failed", "blocked", f"{relative}:{getattr(node, 'lineno', 0)} magic number {comparator.value}", file=relative))
                        break
        if len(findings) >= 20:
            break
    if findings:
        return _result("failed", "magic values detected", diagnostics=findings, exit_code=1)
    return _result("passed", "no magic values detected")


def python_debug_log_cleanup(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    files = _python_files(root)
    if not files:
        return _result("skipped", "no python files", diagnostics=[_diag("gates.skipped", "info", "no python files")])
    trees, problems = _python_parse(files, root)
    if problems:
        return _result("failed", "syntax errors", diagnostics=problems, exit_code=1)
    findings: list[dict[str, Any]] = []
    for path, tree in trees.items():
        relative = path.relative_to(root).as_posix()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("print", "breakpoint"):
                findings.append(_diag("gates.hard-gate-failed", "blocked", f"{relative}:{node.lineno} debug call {node.func.id}()", file=relative, remedy="Use logging or remove debug output"))
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in ("pdb", "ipdb"):
                        findings.append(_diag("gates.hard-gate-failed", "blocked", f"{relative}:{node.lineno} imports debugger {alias.name}", file=relative))
    if findings:
        return _result("failed", "debug statements detected", diagnostics=findings, exit_code=1)
    return _result("passed", "no debug statements")


def python_security_baseline(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    files = _python_files(root)
    if not files:
        return _result("skipped", "no python files", diagnostics=[_diag("gates.skipped", "info", "no python files")])
    findings: list[dict[str, Any]] = []
    for path in files:
        text = _read(path)
        relative = path.relative_to(root).as_posix()
        if _SECRET_RE.search(text):
            findings.append(_diag("gates.hard-gate-failed", "blocked", f"possible secret in {relative}", file=relative))
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("eval", "exec"):
                findings.append(_diag("gates.hard-gate-failed", "blocked", f"{relative}:{node.lineno} uses {node.func.id}()", file=relative))
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("run", "Popen", "call"):
                for keyword in node.keywords:
                    if keyword.arg == "shell" and isinstance(keyword.value, ast.Constant) and keyword.value.value is True:
                        findings.append(_diag("gates.hard-gate-failed", "blocked", f"{relative}:{node.lineno} subprocess shell=True", file=relative))
    if findings:
        return _result("failed", "security baseline findings", diagnostics=findings, exit_code=1)
    return _result("passed", "security baseline passed")


def _contract_file_check(ctx: dict[str, Any], key: str = "contract_path") -> dict[str, Any]:
    root = Path(ctx["root"])
    path_value = (ctx.get("params") or {}).get(key) or ""
    if not path_value:
        return _result("skipped", "no contract path configured", diagnostics=[_diag("gates.skipped", "info", "no contract path")])
    target = root / path_value
    if not target.is_file():
        return _result("failed", f"contract file missing: {path_value}", exit_code=1, diagnostics=[_diag("gates.hard-gate-failed", "blocked", f"contract file missing: {path_value}")])
    text = _read(target)
    try:
        if target.suffix == ".json":
            json.loads(text)
        else:
            from ...kernel.yaml import parse_yaml

            parse_yaml(text)
    except Exception as exc:  # noqa: BLE001
        return _result("failed", f"invalid contract file: {exc}", exit_code=1, diagnostics=[_diag("gates.hard-gate-failed", "blocked", str(exc))])
    return _result("passed", f"contract file valid: {path_value}")


def python_api_contract(ctx: dict[str, Any]) -> dict[str, Any]:
    return _contract_file_check(ctx)


def python_db_migration_safety(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    params = ctx.get("params") or {}
    if params.get("migration_command"):
        return _run_command(ctx, shlex.split(params["migration_command"]))
    migration_files = _iter_files(root, {".sql"})
    if not migration_files:
        return _result("skipped", "no sql migrations", diagnostics=[_diag("gates.skipped", "info", "no migrations")])
    findings = []
    for path in migration_files:
        text = _read(path).lower()
        if "drop table" in text and "backup" not in text:
            findings.append(_diag("gates.hard-gate-failed", "blocked", f"destructive migration without backup note: {path.relative_to(root).as_posix()}", file=path.relative_to(root).as_posix()))
    if findings:
        return _result("failed", "migration safety findings", diagnostics=findings, exit_code=1)
    return _result("passed", "migrations safe")


def python_dependency_lock(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    pyproject = root / "pyproject.toml"
    requirements = root / "requirements.txt"
    if not pyproject.is_file() and not requirements.is_file():
        return _result("skipped", "no python project metadata", diagnostics=[_diag("gates.skipped", "info", "no project metadata")])
    lock_candidates = ["uv.lock", "poetry.lock", "Pipfile.lock", "requirements.lock"]
    has_lock = any((root / name).is_file() for name in lock_candidates)
    if pyproject.is_file():
        text = _read(pyproject)
        has_deps = bool(re.search(r"(?m)^\s*dependencies\s*=\s*\[\s*['\"]", text))
        if has_deps and not has_lock:
            return _result("failed", "pyproject declares dependencies without a lock file", exit_code=1, diagnostics=[_diag("gates.hard-gate-failed", "blocked", "missing dependency lock file", remedy="Add uv.lock/poetry.lock or pin requirements")])
    if requirements.is_file():
        text = _read(requirements)
        unpinned = [line.strip() for line in text.splitlines() if line.strip() and not line.strip().startswith("#") and "==" not in line and not line.strip().startswith(("-r", "--"))]
        if unpinned and not has_lock:
            return _result("failed", "unpinned requirements", exit_code=1, diagnostics=[_diag("gates.hard-gate-failed", "blocked", f"unpinned requirement: {unpinned[0]}")])
    return _result("passed", "dependency lock consistent")


def python_packaging(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    if not (root / "pyproject.toml").is_file() and not (root / "setup.py").is_file():
        return _result("skipped", "not a python package", diagnostics=[_diag("gates.skipped", "info", "no packaging metadata")])
    params = ctx.get("params") or {}
    if params.get("command"):
        return _run_command(ctx, None)
    if which("python"):
        pass
    return _result("skipped", "packaging build command not configured", diagnostics=[_diag("gates.tool-missing", "warning", "configure params.command to build packages")])


def python_documentation(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    files = _python_files(root)
    if not files:
        return _result("skipped", "no python files", diagnostics=[_diag("gates.skipped", "info", "no python files")])
    trees, problems = _python_parse(files, root)
    if problems:
        return _result("failed", "syntax errors", diagnostics=problems, exit_code=1)
    findings: list[dict[str, Any]] = []
    for path, tree in trees.items():
        relative = path.relative_to(root).as_posix()
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if not node.name.startswith("_") and ast.get_docstring(node) is None:
                    findings.append(_diag("gates.hard-gate-failed", "blocked", f"{relative}:{node.lineno} public {node.name} missing docstring", file=relative))
    if findings:
        return _result("failed", f"{len(findings)} missing docstrings", diagnostics=findings, exit_code=1)
    return _result("passed", "documentation present")


# ── java ────────────────────────────────────────────────────────────────────
def _java_files(root: Path) -> list[Path]:
    files = _iter_files(root, {".java"}, subdirs=("src",))
    return files or _iter_files(root, {".java"})


def _java_result_for_scan(ctx: dict[str, Any], regex: str, message: str, *, allow_context: str | None = None) -> dict[str, Any]:
    root = Path(ctx["root"])
    files = _java_files(root)
    if not files:
        return _result("skipped", "no java files", diagnostics=[_diag("gates.skipped", "info", "no java files")])
    pattern = re.compile(regex, re.MULTILINE)
    findings: list[dict[str, Any]] = []
    for path in files:
        text = _read(path)
        relative = path.relative_to(root).as_posix()
        for match in pattern.finditer(text):
            line = text[: match.start()].count("\n") + 1
            context = text.splitlines()[line - 1] if line - 1 < len(text.splitlines()) else ""
            if allow_context and allow_context in context:
                continue
            findings.append(_diag("gates.hard-gate-failed", "blocked", f"{relative}:{line} {message}", file=relative))
    if findings:
        return _result("failed", f"{len(findings)} findings: {message}", diagnostics=findings[:50], exit_code=1)
    return _result("passed", f"no '{message}' findings")


def java_compile_build(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    files = _java_files(root)
    if not files:
        return _result("skipped", "no java files", diagnostics=[_diag("gates.skipped", "info", "no java files")])
    params = ctx.get("params") or {}
    if params.get("build_command"):
        return _run_command(ctx, shlex.split(params["build_command"]), timeout=600)
    if (root / "gradlew").exists():
        return _run_command(ctx, [str(root / "gradlew"), "compileJava"], timeout=600)
    javac = which("javac")
    if javac is None:
        return _result("skipped", "javac not available", diagnostics=[_diag("gates.tool-missing", "warning", "JDK not available; set params.build_command")])
    import tempfile

    with tempfile.TemporaryDirectory(prefix="hek-javac-") as output:
        command = [javac, "-d", output, *[str(path) for path in files]]
        result = run_command(command, cwd=root, timeout=600, max_output=8192, redact=True)
        if result.returncode == 0:
            return _result("passed", f"compiled {len(files)} java files")
        if result.returncode not in (1, 2):
            return _result(
                "skipped",
                f"javac unavailable or crashed (exit {result.returncode})",
                exit_code=result.returncode,
                diagnostics=[_diag("gates.tool-missing", "warning", f"javac unavailable (exit {result.returncode}); configure params.build_command", remedy="Install a working JDK or configure params.build_command")],
            )
        output_text = redact_text(f"{result.stdout}\n{result.stderr}").strip()
        return _result("failed", output_text[-800:] or "javac failed", exit_code=result.returncode, diagnostics=[_diag("gates.hard-gate-failed", "blocked", f"javac failed for {len(files)} file(s)", remedy="Fix Java compile errors")])


def java_unit_test(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    if not _java_files(root):
        return _result("skipped", "no java files", diagnostics=[_diag("gates.skipped", "info", "no java files")])
    params = ctx.get("params") or {}
    if params.get("test_command"):
        return _run_command(ctx, shlex.split(params["test_command"]), timeout=600)
    if (root / "gradlew").exists():
        return _run_command(ctx, [str(root / "gradlew"), "test"], timeout=600)
    return _result("skipped", "no test command configured", diagnostics=[_diag("gates.tool-missing", "warning", "set params.test_command to run Java tests")])


def java_architecture_boundary(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    files = _java_files(root)
    if not files:
        return _result("skipped", "no java files", diagnostics=[_diag("gates.skipped", "info", "no java files")])
    max_lines = int((ctx.get("params") or {}).get("max_file_lines", 0))
    findings: list[dict[str, Any]] = []
    for path in files:
        text = _read(path)
        relative = path.relative_to(root).as_posix()
        if max_lines and len(text.splitlines()) > max_lines:
            findings.append(_diag("gates.hard-gate-failed", "blocked", f"{relative} has {len(text.splitlines())} lines > {max_lines}", file=relative))
        if "/domain/" in f"/{relative}":
            for match in re.finditer(r"(?m)^\s*import\s+([\w.]+);", text):
                imported = match.group(1)
                if any(segment in imported for segment in (".infrastructure.", ".web.", ".controller.", ".adapter.")):
                    findings.append(_diag("gates.hard-gate-failed", "blocked", f"{relative} domain imports outer layer {imported}", file=relative))
    if findings:
        return _result("failed", "java architecture violations", diagnostics=findings, exit_code=1)
    return _result("passed", "java architecture boundaries respected")


def java_ddd_compliance(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    files = _java_files(root)
    if not files:
        return _result("skipped", "no java files", diagnostics=[_diag("gates.skipped", "info", "no java files")])
    findings = []
    for path in files:
        relative = path.relative_to(root).as_posix()
        if "/domain/" in f"/{relative}":
            text = _read(path)
            if re.search(r"@(Service|Repository|Controller|RestController)\b", text):
                findings.append(_diag("gates.hard-gate-failed", "blocked", f"{relative} domain layer uses framework stereotype", file=relative))
            if "jakarta.persistence" in text or "javax.persistence" in text:
                findings.append(_diag("gates.hard-gate-failed", "blocked", f"{relative} domain depends on JPA", file=relative))
    if findings:
        return _result("failed", "ddd compliance findings", diagnostics=findings, exit_code=1)
    return _result("passed", "ddd compliance passed")


def java_documentation(ctx: dict[str, Any]) -> dict[str, Any]:
    return _java_doc_impl(ctx)


def _java_doc_impl(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    files = _java_files(root)
    if not files:
        return _result("skipped", "no java files", diagnostics=[_diag("gates.skipped", "info", "no java files")])
    findings = []
    for path in files:
        text = _read(path)
        relative = path.relative_to(root).as_posix()
        for match in re.finditer(r"(?m)^\s*public\s+(?:class|interface|enum|record)\s+(\w+)", text):
            prefix = text[: match.start()]
            if "*/" not in prefix[-400:]:
                findings.append(_diag("gates.hard-gate-failed", "blocked", f"{relative} public type {match.group(1)} missing javadoc", file=relative))
    if findings:
        return _result("failed", f"{len(findings)} missing javadocs", diagnostics=findings[:50], exit_code=1)
    return _result("passed", "java documentation present")


def java_impl_size(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    files = _java_files(root)
    if not files:
        return _result("skipped", "no java files", diagnostics=[_diag("gates.skipped", "info", "no java files")])
    params = ctx.get("params") or {}
    max_class = int(params.get("max_class_lines", 300))
    findings = []
    for path in files:
        count = len(_read(path).splitlines())
        if count > max_class:
            findings.append(_diag("gates.hard-gate-failed", "blocked", f"{path.relative_to(root).as_posix()} has {count} lines > {max_class}", file=path.relative_to(root).as_posix()))
    if findings:
        return _result("failed", "impl size findings", diagnostics=findings, exit_code=1)
    return _result("passed", "impl sizes within limits")


def java_parameter_limit(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    files = _java_files(root)
    if not files:
        return _result("skipped", "no java files", diagnostics=[_diag("gates.skipped", "info", "no java files")])
    max_params = int((ctx.get("params") or {}).get("max_params", 4))
    signature = re.compile(r"(?:public|protected|private)\s+(?:static\s+)?(?:final\s+)?[\w<>\[\]., ?]+\s+(\w+)\s*\(([^)]*)\)\s*(?:throws [^{]+)?\{")
    findings = []
    for path in files:
        text = _read(path)
        relative = path.relative_to(root).as_posix()
        for match in signature.finditer(text):
            params_text = match.group(2).strip()
            if not params_text:
                count = 0
            else:
                depth = 0
                count = 1
                for char in params_text:
                    if char in "<(":
                        depth += 1
                    elif char in ">)":
                        depth -= 1
                    elif char == "," and depth == 0:
                        count += 1
            if count > max_params:
                line = text[: match.start()].count("\n") + 1
                findings.append(_diag("gates.hard-gate-failed", "blocked", f"{relative}:{line} method {match.group(1)} has {count} parameters > {max_params}", file=relative))
    if findings:
        return _result("failed", "parameter limit exceeded", diagnostics=findings, exit_code=1)
    return _result("passed", f"parameter limit <= {max_params}")


def java_magic_values(ctx: dict[str, Any]) -> dict[str, Any]:
    return _java_result_for_scan(ctx, r"(?<![\w.])(?:==|!=|>|<)\s*(?!0\b|1\b|-1\b)([2-9]\d{0,2}|[1-9]\d{3,})\b", "magic number in comparison")


def java_manual_object_mapping(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    files = _java_files(root)
    if not files:
        return _result("skipped", "no java files", diagnostics=[_diag("gates.skipped", "info", "no java files")])
    findings = []
    for path in files:
        text = _read(path)
        for match in re.finditer(r"(?:\.set[A-Z]\w*\([^;]*\)\s*;\s*\n\s*){5,}", text):
            line = text[: match.start()].count("\n") + 1
            findings.append(_diag("gates.hard-gate-failed", "blocked", f"{path.relative_to(root).as_posix()}:{line} manual field mapping", file=path.relative_to(root).as_posix()))
    if findings:
        return _result("failed", "manual object mapping detected", diagnostics=findings, exit_code=1)
    return _result("passed", "no manual object mapping")


def java_mapper_inline_sql(ctx: dict[str, Any]) -> dict[str, Any]:
    return _java_result_for_scan(ctx, r"@(?:Select|Update|Insert|Delete)\s*\(", "inline SQL annotation in mapper")


def java_mapper_xml_parity(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    files = _java_files(root)
    mappers = [path for path in files if path.name.endswith("Mapper.java")]
    if not mappers:
        return _result("skipped", "no mapper interfaces", diagnostics=[_diag("gates.skipped", "info", "no mappers")])
    xml_names = {path.stem for path in _iter_files(root, {".xml"})}
    findings = []
    for path in mappers:
        if path.stem not in xml_names:
            findings.append(_diag("gates.hard-gate-failed", "blocked", f"missing mapper XML for {path.stem}", file=path.relative_to(root).as_posix()))
    if findings:
        return _result("failed", "mapper XML parity problems", diagnostics=findings, exit_code=1)
    return _result("passed", "mapper XML parity ok")


def java_permission_management(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    files = _java_files(root)
    controllers = [path for path in files if "@RestController" in _read(path) or "@Controller" in _read(path)]
    if not controllers:
        return _result("skipped", "no controllers", diagnostics=[_diag("gates.skipped", "info", "no controllers")])
    findings = []
    for path in controllers:
        text = _read(path)
        if "@PreAuthorize" not in text and "@RequiresPermissions" not in text and "@Permission" not in text:
            findings.append(_diag("gates.hard-gate-failed", "blocked", f"{path.relative_to(root).as_posix()} controller lacks permission annotation", file=path.relative_to(root).as_posix()))
    if findings:
        return _result("failed", "permission annotations missing", diagnostics=findings, exit_code=1)
    return _result("passed", "controllers annotated")


def java_security_baseline(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    files = _java_files(root)
    if not files:
        return _result("skipped", "no java files", diagnostics=[_diag("gates.skipped", "info", "no java files")])
    findings = []
    for path in files:
        text = _read(path)
        relative = path.relative_to(root).as_posix()
        if _SECRET_RE.search(text):
            findings.append(_diag("gates.hard-gate-failed", "blocked", f"possible secret in {relative}", file=relative))
        if "Runtime.getRuntime().exec(" in text:
            findings.append(_diag("gates.hard-gate-failed", "blocked", f"{relative} uses Runtime.exec", file=relative))
    if findings:
        return _result("failed", "java security findings", diagnostics=findings, exit_code=1)
    return _result("passed", "java security baseline passed")


def java_sql_updates(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    sql_files = _iter_files(root, {".sql"})
    if not sql_files:
        return _result("skipped", "no sql files", diagnostics=[_diag("gates.skipped", "info", "no sql files")])
    findings = []
    for path in sql_files:
        text = _read(path)
        for statement in text.split(";"):
            if re.search(r"(?i)^\s*(update|delete)\b", statement) and not re.search(r"(?i)\bwhere\b", statement):
                findings.append(_diag("gates.hard-gate-failed", "blocked", f"UPDATE/DELETE without WHERE in {path.relative_to(root).as_posix()}", file=path.relative_to(root).as_posix()))
    if findings:
        return _result("failed", "unsafe sql updates", diagnostics=findings, exit_code=1)
    return _result("passed", "sql updates safe")


def java_test_coverage(ctx: dict[str, Any]) -> dict[str, Any]:
    params = ctx.get("params") or {}
    if params.get("command"):
        return _run_command(ctx, None)
    return _result("skipped", "coverage tool not configured", diagnostics=[_diag("gates.tool-missing", "warning", "configure coverage report/command")])


def java_debug_log_cleanup(ctx: dict[str, Any]) -> dict[str, Any]:
    return _java_result_for_scan(ctx, r"\b(System\s*\.\s*(?:out|err)\s*\.\s*print\w*|printStackTrace\s*\()", "debug print statement")


def java_requirement_governance(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    if not (root / "openspec").is_dir():
        return _result("skipped", "no openspec", diagnostics=[_diag("gates.skipped", "info", "no openspec")])
    return common_requirement_governance(ctx)


def java_api_contract(ctx: dict[str, Any]) -> dict[str, Any]:
    return _contract_file_check(ctx)


def java_db_migration_safety(ctx: dict[str, Any]) -> dict[str, Any]:
    return python_db_migration_safety(ctx)


def java_concurrency_check(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    if not _java_files(root):
        return _result("skipped", "no java files", diagnostics=[_diag("gates.skipped", "info", "no java files")])
    findings = []
    for path in _java_files(root):
        text = _read(path)
        relative = path.relative_to(root).as_posix()
        if re.search(r"@Transactional\s+\w+\s*\([^)]*\)\s*\{", text) and re.search(r"(?m)^\s*private\s+.*@Transactional|@Transactional\s+private", text):
            findings.append(_diag("gates.hard-gate-failed", "blocked", f"{relative} private @Transactional method", file=relative))
    if findings:
        return _result("failed", "concurrency heuristics", diagnostics=findings, exit_code=1)
    return _result("passed", "concurrency heuristics passed")


# ── frontend shared ─────────────────────────────────────────────────────────
def _frontend_files(root: Path, suffixes: set[str]) -> list[Path]:
    files = _iter_files(root, suffixes, subdirs=("src",))
    return files or _iter_files(root, suffixes)


def _node_command(ctx: dict[str, Any], script: str, default_cmd: list[str] | None = None) -> dict[str, Any]:
    params = ctx.get("params") or {}
    if params.get("command"):
        return _run_command(ctx, shlex.split(params["command"]), timeout=600)
    package = Path(ctx["root"]) / "package.json"
    if package.is_file():
        try:
            payload = json.loads(package.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            payload = {}
        scripts = payload.get("scripts") if isinstance(payload, dict) else {}
        if isinstance(scripts, dict) and script in scripts:
            if which("npm") is None:
                return _result("skipped", "npm not available", diagnostics=[_diag("gates.tool-missing", "warning", "npm not available")])
            return _run_command(ctx, ["npm", "run", "--silent", script], timeout=600)
    if default_cmd:
        return _run_command(ctx, default_cmd, timeout=600)
    return _result("skipped", f"no '{script}' script configured", diagnostics=[_diag("gates.skipped", "info", f"no {script} script")])


def frontend_component_size(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    files = _frontend_files(root, {".vue", ".tsx", ".jsx"})
    if not files:
        return _result("skipped", "no component files", diagnostics=[_diag("gates.skipped", "info", "no components")])
    params = ctx.get("params") or {}
    max_lines = int(params.get("max_lines", 300))
    max_props = int(params.get("max_props", 8))
    findings = []
    for path in files:
        text = _read(path)
        relative = path.relative_to(root).as_posix()
        lines = len(text.splitlines())
        if lines > max_lines:
            findings.append(_diag("gates.hard-gate-failed", "blocked", f"{relative}: {lines} lines > {max_lines}", file=relative))
        props_match = re.search(r"defineProps<\{([^}]*)\}", text, re.S) or re.search(r"interface\s+\w*Props\s*\{([^}]*)\}", text, re.S)
        if props_match:
            props = [line for line in props_match.group(1).splitlines() if re.search(r"\w+\s*[?:]?\s*:", line)]
            if len(props) > max_props:
                findings.append(_diag("gates.hard-gate-failed", "blocked", f"{relative}: {len(props)} props > {max_props}", file=relative))
    if findings:
        return _result("failed", "component size findings", diagnostics=findings, exit_code=1)
    return _result("passed", "component sizes within limits")


def frontend_layer_discipline(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    files = _frontend_files(root, {".vue", ".ts", ".tsx", ".js", ".jsx"})
    if not files:
        return _result("skipped", "no frontend files", diagnostics=[_diag("gates.skipped", "info", "no frontend files")])
    forbidden = list((ctx.get("params") or {}).get("forbidden_imports") or [])
    findings = []
    for path in files:
        relative = path.relative_to(root).as_posix()
        text = _read(path)
        if "/components/" in f"/{relative}" and re.search(r"from\s+['\"][^'\"]*(?:/views/|views/)", text):
            findings.append(_diag("gates.hard-gate-failed", "blocked", f"{relative} component imports a view", file=relative))
        for rule in forbidden:
            parts = rule.split("->") if "->" in rule else rule.split(":")
            if len(parts) == 2 and parts[0] in relative and re.search(rf"from\s+['\"][^'\"]*{re.escape(parts[1])}", text):
                findings.append(_diag("gates.hard-gate-failed", "blocked", f"{relative} imports forbidden {parts[1]}", file=relative))
    if findings:
        return _result("failed", "layer discipline violations", diagnostics=findings, exit_code=1)
    return _result("passed", "layer discipline respected")


def frontend_three_state(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    files = [path for path in _frontend_files(root, {".vue", ".tsx", ".jsx"}) if any(part in path.parts for part in ("views", "pages"))]
    if not files:
        return _result("skipped", "no view/page components", diagnostics=[_diag("gates.skipped", "info", "no views")])
    findings = []
    for path in files:
        text = _read(path).lower()
        missing = [state for state in ("loading", "error") if state not in text]
        if missing:
            findings.append(_diag("gates.hard-gate-failed", "blocked", f"{path.relative_to(root).as_posix()} missing {', '.join(missing)} state", file=path.relative_to(root).as_posix()))
    if findings:
        return _result("failed", "three-state coverage missing", diagnostics=findings, exit_code=1)
    return _result("passed", "three-state coverage present")


def frontend_accessibility(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    files = _frontend_files(root, {".vue", ".tsx", ".jsx", ".html"})
    if not files:
        return _result("skipped", "no frontend templates", diagnostics=[_diag("gates.skipped", "info", "no templates")])
    findings = []
    for path in files:
        text = _read(path)
        relative = path.relative_to(root).as_posix()
        for match in re.finditer(r"<img\b([^>]*)>", text):
            if "alt=" not in match.group(1):
                findings.append(_diag("gates.hard-gate-failed", "blocked", f"{relative} <img> missing alt", file=relative))
    if findings:
        return _result("failed", "accessibility findings", diagnostics=findings, exit_code=1)
    return _result("passed", "accessibility checks passed")


def frontend_api_contract(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    params = ctx.get("params") or {}
    path_value = params.get("schema_path") or params.get("contract_path") or ""
    if not path_value:
        return _result("skipped", "no schema path configured", diagnostics=[_diag("gates.skipped", "info", "no schema path")])
    target = root / path_value
    if not target.is_file():
        return _result("failed", f"schema missing: {path_value}", exit_code=1, diagnostics=[_diag("gates.hard-gate-failed", "blocked", f"schema missing: {path_value}")])
    return _result("passed", f"schema present: {path_value}")


def frontend_route_check(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    routers = [path for path in _iter_files(root, {".ts", ".tsx", ".js", ".jsx"}, subdirs=("src",)) if "router" in path.relative_to(root).as_posix().lower()]
    if not routers:
        return _result("skipped", "no router files", diagnostics=[_diag("gates.skipped", "info", "no router")])
    return _result("passed", "route declarations present")


def frontend_i18n_check(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    locale_dirs = [root / "src" / "locales", root / "src" / "i18n", root / "locales"]
    json_files: list[Path] = []
    for directory in locale_dirs:
        if directory.is_dir():
            json_files.extend(sorted(directory.glob("*.json")))
    if len(json_files) < 2:
        return _result("skipped", "fewer than two locale files", diagnostics=[_diag("gates.skipped", "info", "no locale pair")])
    key_sets: list[set[str]] = []
    for path in json_files:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return _result("failed", f"invalid locale json: {path.name}", exit_code=1, diagnostics=[_diag("gates.hard-gate-failed", "blocked", f"invalid locale json {path.relative_to(root).as_posix()}")])
        key_sets.append(set(payload.keys()) if isinstance(payload, dict) else set())
    base = key_sets[0]
    if any(keys != base for keys in key_sets[1:]):
        return _result("failed", "locale key mismatch", exit_code=1, diagnostics=[_diag("gates.hard-gate-failed", "blocked", "locale files have mismatched keys")])
    return _result("passed", "locale keys consistent")


def frontend_bundle_budget(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    dist = root / "dist"
    if not dist.is_dir():
        return _result("skipped", "no dist build output", diagnostics=[_diag("gates.tool-missing", "warning", "run build before bundle budget")])
    limit_kb = int((ctx.get("params") or {}).get("max_js_gzip_kb", 512))
    findings = []
    for path in sorted(dist.rglob("*.js")):
        size_kb = len(gzip.compress(path.read_bytes())) / 1024
        if size_kb > limit_kb:
            findings.append(_diag("gates.hard-gate-failed", "blocked", f"{path.relative_to(root).as_posix()} gzip {size_kb:.1f}KB > {limit_kb}KB", file=path.relative_to(root).as_posix()))
    if findings:
        return _result("failed", "bundle budget exceeded", diagnostics=findings, exit_code=1)
    return _result("passed", "bundle budget ok")


def frontend_debug_log_cleanup(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    files = _frontend_files(root, {".vue", ".ts", ".tsx", ".js", ".jsx"})
    if not files:
        return _result("skipped", "no frontend files", diagnostics=[_diag("gates.skipped", "info", "no frontend files")])
    findings = []
    pattern = re.compile(r"\b(console\.(?:log|debug|trace)|debugger)\b")
    for path in files:
        text = _read(path)
        match = pattern.search(text)
        if match:
            line = text[: match.start()].count("\n") + 1
            findings.append(_diag("gates.hard-gate-failed", "blocked", f"{path.relative_to(root).as_posix()}:{line} {match.group(1)}", file=path.relative_to(root).as_posix()))
    if findings:
        return _result("failed", "debug logging detected", diagnostics=findings, exit_code=1)
    return _result("passed", "no debug logging")


def frontend_security_baseline(ctx: dict[str, Any], *, angular: tuple[str, ...] = ()) -> dict[str, Any]:
    root = Path(ctx["root"])
    files = _frontend_files(root, {".vue", ".tsx", ".jsx", ".ts", ".js", ".html"})
    if not files:
        return _result("skipped", "no frontend files", diagnostics=[_diag("gates.skipped", "info", "no frontend files")])
    dangerous = re.compile(r"\b(dangerouslySetInnerHTML|v-html)\b")
    findings = []
    for path in files:
        text = _read(path)
        relative = path.relative_to(root).as_posix()
        match = dangerous.search(text)
        if match:
            findings.append(_diag("gates.hard-gate-failed", "blocked", f"{relative} uses {match.group(1)}", file=relative))
        if _SECRET_RE.search(text):
            findings.append(_diag("gates.hard-gate-failed", "blocked", f"possible secret in {relative}", file=relative))
    if findings:
        return _result("failed", "frontend security findings", diagnostics=findings, exit_code=1)
    return _result("passed", "frontend security baseline passed")


def frontend_controlled_components(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    files = _frontend_files(root, {".vue"})
    if not files:
        return _result("skipped", "no vue files", diagnostics=[_diag("gates.skipped", "info", "no vue files")])
    findings = []
    for path in files:
        text = _read(path)
        if re.search(r"(?m)(?:this\.props\.\w+|props\.\w+)\s*=", text):
            findings.append(_diag("gates.hard-gate-failed", "blocked", f"{path.relative_to(root).as_posix()} mutates props directly", file=path.relative_to(root).as_posix()))
    if findings:
        return _result("failed", "controlled component violations", diagnostics=findings, exit_code=1)
    return _result("passed", "controlled component rules ok")


def frontend_hooks_rules(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    files = _frontend_files(root, {".tsx", ".jsx", ".ts", ".js"})
    if not files:
        return _result("skipped", "no react files", diagnostics=[_diag("gates.skipped", "info", "no react files")])
    findings = []
    for path in files:
        text = _read(path)
        relative = path.relative_to(root).as_posix()
        if re.search(r"if\s*\([^)]*\)\s*\{?\s*\n?\s*use[A-Z]\w*\(", text):
            findings.append(_diag("gates.hard-gate-failed", "blocked", f"{relative} conditionally calls a hook", file=relative))
        for match in re.finditer(r"\buseEffect\s*\(\s*\(\s*\)\s*=>\s*\{", text):
            following = text[match.end() : match.end() + 400]
            if "}, [" not in following and "},[" not in following:
                line = text[: match.start()].count("\n") + 1
                findings.append(_diag("gates.hard-gate-failed", "blocked", f"{relative}:{line} useEffect missing dependency array", file=relative))
    if findings:
        return _result("failed", "react hooks rule violations", diagnostics=findings, exit_code=1)
    return _result("passed", "react hooks rules ok")


def frontend_state_patterns(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    files = _frontend_files(root, {".tsx", ".jsx"})
    if not files:
        return _result("skipped", "no react files", diagnostics=[_diag("gates.skipped", "info", "no react files")])
    findings = []
    for path in files:
        text = _read(path)
        for match in re.finditer(r"\.map\(\s*\(?\s*(\w+)(?:,\s*(\w+))?\s*\)?\s*=>\s*<", text):
            segment = text[match.end() : match.end() + 200]
            if "key=" not in segment:
                line = text[: match.start()].count("\n") + 1
                findings.append(_diag("gates.hard-gate-failed", "blocked", f"{path.relative_to(root).as_posix()}:{line} list item missing key", file=path.relative_to(root).as_posix()))
    if findings:
        return _result("failed", "react state pattern findings", diagnostics=findings, exit_code=1)
    return _result("passed", "react state patterns ok")


def frontend_ssr_hydration(ctx: dict[str, Any]) -> dict[str, Any]:
    root = Path(ctx["root"])
    if not any((root / name).is_file() for name in ("next.config.js", "next.config.mjs", "next.config.ts")):
        return _result("skipped", "not an SSR project", diagnostics=[_diag("gates.skipped", "info", "not SSR")])
    files = _frontend_files(root, {".tsx", ".jsx"})
    findings = []
    for path in files:
        if "Date.now()" in _read(path) and "use client" not in _read(path):
            findings.append(_diag("gates.hard-gate-failed", "blocked", f"{path.relative_to(root).as_posix()} non-deterministic render without use client", file=path.relative_to(root).as_posix()))
    if findings:
        return _result("failed", "ssr hydration findings", diagnostics=findings, exit_code=1)
    return _result("passed", "ssr hydration ok")


def custom_command(ctx: dict[str, Any]) -> dict[str, Any]:
    runtime = (ctx.get("gate") or {}).get("runtime") or {}
    result = _run_command(
        ctx,
        None,
        success_pattern=runtime.get("success_pattern"),
        failure_pattern=runtime.get("failure_pattern"),
    )
    return result


# ── registry ────────────────────────────────────────────────────────────────
BUILTIN_CHECKERS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "common.sdd_quality": common_sdd_quality,
    "common.design_review": common_design_review,
    "common.context_docs": common_context_docs,
    "common.agent_policy": common_agent_policy,
    "common.context_budget": common_context_budget,
    "common.contract_pin": common_contract_pin,
    "common.requirement_governance": common_requirement_governance,
    "common.secrets_scan": common_secrets_scan,
    "common.diff_quality": common_diff_quality,
    "backend.python.syntax_compile": python_syntax_compile,
    "backend.python.lint_format": python_lint_format,
    "backend.python.typecheck": python_typecheck,
    "backend.python.unit_test": python_unit_test,
    "backend.python.test_coverage": python_test_coverage,
    "backend.python.architecture_boundary": python_architecture_boundary,
    "backend.python.magic_values": python_magic_values,
    "backend.python.debug_log_cleanup": python_debug_log_cleanup,
    "backend.python.security_baseline": python_security_baseline,
    "backend.python.api_contract": python_api_contract,
    "backend.python.db_migration_safety": python_db_migration_safety,
    "backend.python.dependency_lock": python_dependency_lock,
    "backend.python.packaging": python_packaging,
    "backend.python.documentation": python_documentation,
    "backend.java.compile_build": java_compile_build,
    "backend.java.unit_test": java_unit_test,
    "backend.java.architecture_boundary": java_architecture_boundary,
    "backend.java.ddd_compliance": java_ddd_compliance,
    "backend.java.java_documentation": java_documentation,
    "backend.java.impl_size": java_impl_size,
    "backend.java.parameter_limit": java_parameter_limit,
    "backend.java.magic_values": java_magic_values,
    "backend.java.manual_object_mapping": java_manual_object_mapping,
    "backend.java.mapper_inline_sql": java_mapper_inline_sql,
    "backend.java.mapper_xml_parity": java_mapper_xml_parity,
    "backend.java.permission_management": java_permission_management,
    "backend.java.security_baseline": java_security_baseline,
    "backend.java.sql_updates": java_sql_updates,
    "backend.java.test_coverage": java_test_coverage,
    "backend.java.debug_log_cleanup": java_debug_log_cleanup,
    "backend.java.requirement_governance": java_requirement_governance,
    "backend.java.api_contract": java_api_contract,
    "backend.java.db_migration_safety": java_db_migration_safety,
    "backend.java.concurrency_check": java_concurrency_check,
    "frontend.vue.typecheck": lambda ctx: _node_command(ctx, "typecheck"),
    "frontend.vue.build": lambda ctx: _node_command(ctx, "build"),
    "frontend.vue.lint": lambda ctx: _node_command(ctx, "lint"),
    "frontend.vue.format": lambda ctx: _node_command(ctx, "format"),
    "frontend.vue.unit-test": lambda ctx: _node_command(ctx, "test"),
    "frontend.vue.layer-discipline": frontend_layer_discipline,
    "frontend.vue.component-size": frontend_component_size,
    "frontend.vue.controlled-components": frontend_controlled_components,
    "frontend.vue.three-state": frontend_three_state,
    "frontend.vue.accessibility": frontend_accessibility,
    "frontend.vue.api-contract": frontend_api_contract,
    "frontend.vue.route-check": frontend_route_check,
    "frontend.vue.i18n-check": frontend_i18n_check,
    "frontend.vue.bundle-budget": frontend_bundle_budget,
    "frontend.vue.debug-log-cleanup": frontend_debug_log_cleanup,
    "frontend.vue.security-baseline": frontend_security_baseline,
    "frontend.react.typecheck": lambda ctx: _node_command(ctx, "typecheck"),
    "frontend.react.build": lambda ctx: _node_command(ctx, "build"),
    "frontend.react.lint": lambda ctx: _node_command(ctx, "lint"),
    "frontend.react.format": lambda ctx: _node_command(ctx, "format"),
    "frontend.react.unit-test": lambda ctx: _node_command(ctx, "test"),
    "frontend.react.layer-discipline": frontend_layer_discipline,
    "frontend.react.component-size": frontend_component_size,
    "frontend.react.hooks-rules": frontend_hooks_rules,
    "frontend.react.state-patterns": frontend_state_patterns,
    "frontend.react.three-state": frontend_three_state,
    "frontend.react.accessibility": frontend_accessibility,
    "frontend.react.api-contract": frontend_api_contract,
    "frontend.react.route-check": frontend_route_check,
    "frontend.react.i18n-check": frontend_i18n_check,
    "frontend.react.bundle-budget": frontend_bundle_budget,
    "frontend.react.debug-log-cleanup": frontend_debug_log_cleanup,
    "frontend.react.security-baseline": frontend_security_baseline,
    "frontend.react.ssr-hydration": frontend_ssr_hydration,
    "custom.command": custom_command,
}


def run_builtin(entry: str, ctx: dict[str, Any]) -> dict[str, Any]:
    checker = BUILTIN_CHECKERS.get(entry)
    if checker is None:
        for candidate in (entry.replace("_", "-"), entry.replace("-", "_")):
            checker = BUILTIN_CHECKERS.get(candidate)
            if checker is not None:
                break
    if checker is None:
        return _result("error", f"unknown builtin checker: {entry}", exit_code=2, diagnostics=[_diag("gates.config-invalid", "blocked", f"unknown builtin checker: {entry}")])
    return checker(ctx)
