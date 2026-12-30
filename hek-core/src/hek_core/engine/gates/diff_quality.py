"""Diff-scoped deterministic quality gate ("AI drift" checks).

Inspects only files changed relative to a Git baseline (default ``HEAD``) and
reports issues introduced by the change:

* ``hallucinated_import`` (blocker): newly added Python/JS/TS imports not
  declared by the project manifest (and not stdlib/local/alias imports).
* ``floating_async`` (major): un-awaited ``asyncio.create_task`` /
  ``ensure_future`` or standalone ``fetch`` / ``new Promise`` expressions.
* ``syntax_error`` (blocker): changed Python files that fail to parse.
* ``duplicate_block`` (minor): repeated normalized 8-line blocks.
* ``complexity_jump`` (minor): Python function complexity >= 40 or +15 vs
  baseline.
* ``secret_leak`` (blocker): high-confidence secret patterns in changed text
  files (only the rule, line and a 4-char preview are recorded).

The gate is deterministic, caps the number of files/size it reads and only
blocks on ``fail_on`` severity (``major`` by default; ``blocker`` to relax).
"""

from __future__ import annotations

import ast
import difflib
import fnmatch
import json
import re
import sys
import tomllib
from pathlib import Path
from typing import Any

from ...kernel.git import GitError, is_git_repo, run_git

MAX_FILES = 300
MAX_FILE_BYTES = 512 * 1024
MAX_ISSUES_RETAINED = 200
DUPLICATE_BLOCK_LINES = 8
MAX_DUPLICATE_ISSUES = 10
COMPLEXITY_ABS = 40
COMPLEXITY_DELTA = 15

SKIP_DIRS = {
    ".git", ".hek", ".claude", ".agents", ".idea", ".vscode", ".vs",
    "node_modules", "dist", "build", "target", "out", "bin", "obj",
    "coverage", ".venv", "venv", "__pycache__", ".mypy_cache", ".pytest_cache",
    ".next", ".nuxt", ".gradle", ".mvn", ".tox", ".ruff_cache", ".cache",
}
_PY_SUFFIXES = {".py"}
_JS_SUFFIXES = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue"}
_TEXT_SUFFIXES = _PY_SUFFIXES | _JS_SUFFIXES | {
    ".json", ".yaml", ".yml", ".toml", ".txt", ".md", ".sh", ".bat", ".ps1",
    ".env", ".ini", ".cfg", ".conf", ".sql", ".xml", ".properties",
}
_IMPORT_TO_DIST = {
    "yaml": "pyyaml",
    "pil": "pillow",
    "cv2": "opencv-python",
    "sklearn": "scikit-learn",
    "bs4": "beautifulsoup4",
    "dateutil": "python-dateutil",
    "dotenv": "python-dotenv",
    "jwt": "pyjwt",
    "openssl": "pyopenssl",
    "serial": "pyserial",
    "gi": "pygobject",
}
_JS_IMPORT_RE = re.compile(
    r"""(?:import\s+(?:[^'"]*?\s+from\s+)?|require\s*\(\s*|import\s*\(\s*)['"]([^'"]+)['"]"""
)
_JS_FLOAT_RE = re.compile(r"^\s*(?:fetch|new\s+Promise)\s*\(", re.IGNORECASE)
_PY_ASYNC_NAMES = {"create_task", "ensure_future"}
_SECRET_RE = re.compile(
    r"(?i)(sk-[a-z0-9]{16,}|gh[pousr]_[a-z0-9]{20,}|AKIA[0-9A-Z]{16}|"
    r"xox[baprs]-[A-Za-z0-9-]{10,}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    r"(?:api[_-]?key|password|secret|token)\s*[:=]\s*['\"][^'\"]{6,}['\"])"
)


class DiffQualityError(ValueError):
    """Invalid baseline or Git state for a diff-scoped gate."""


def _result(
    status: str,
    message: str = "",
    *,
    diagnostics: list[dict[str, Any]] | None = None,
    exit_code: int = 0,
) -> dict[str, Any]:
    return {
        "status": status,
        "message": message,
        "diagnostics": diagnostics or [],
        "exit_code": exit_code,
    }


def _diag(
    code: str,
    level: str,
    message: str,
    *,
    remedy: str | None = None,
    file: str | None = None,
) -> dict[str, Any]:
    item: dict[str, Any] = {"code": code, "level": level, "area": "gates", "message": message}
    if remedy:
        item["remedy"] = remedy
    if file:
        item["file"] = file
    return item


def _skipped_path(relative: str) -> bool:
    parts = Path(relative).parts
    return any(part in SKIP_DIRS for part in parts[:-1])


def _normalize_relative(path: str) -> str:
    cleaned = path.replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.lstrip("/")


def _read_text(path: Path) -> str:
    try:
        raw = path.read_bytes()
    except OSError:
        return ""
    if len(raw) > MAX_FILE_BYTES or b"\x00" in raw[:8192]:
        return ""
    return raw.decode("utf-8", errors="replace")


def _git(root: Path, *args: str) -> Any:
    try:
        return run_git(root, *args)
    except GitError:
        return None


def changed_files(root: Path, baseline: str = "HEAD") -> tuple[list[str], str]:
    """Return changed project-relative paths compared with ``baseline``."""
    root = Path(root)
    if not is_git_repo(root):
        raise DiffQualityError("not a git repository; baseline diff unavailable")
    base = str(baseline or "HEAD").strip() or "HEAD"
    check = _git(root, "rev-parse", "--verify", f"{base}^{{commit}}")
    if check is None or check.returncode != 0:
        raise DiffQualityError(f"invalid baseline ref: {base}")
    files: list[str] = []
    diff = _git(root, "diff", "--name-only", "-z", "--diff-filter=ACMR", base, "--")
    if diff is not None and diff.returncode == 0:
        for entry in diff.stdout.split("\0"):
            relative = _normalize_relative(entry.strip())
            if relative and not _skipped_path(relative) and relative not in files:
                files.append(relative)
    untracked = _git(root, "ls-files", "--others", "--exclude-standard", "-z")
    if untracked is not None and untracked.returncode == 0:
        for entry in untracked.stdout.split("\0"):
            relative = _normalize_relative(entry.strip())
            if relative and not _skipped_path(relative) and relative not in files:
                files.append(relative)
    return sorted(files), "git"


def baseline_text(root: Path, baseline: str, relative: str) -> str:
    """Return the baseline content of a file (empty when new/missing)."""
    result = _git(root, "show", f"{baseline}:{relative}")
    if result is None or result.returncode != 0:
        return ""
    return result.stdout


def _added_lines(old_text: str, new_text: str) -> set[int]:
    old_lines = old_text.splitlines()
    new_lines = new_text.splitlines()
    added: set[int] = set()
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    for tag, _i1, _i2, j1, j2 in matcher.get_opcodes():
        if tag in ("insert", "replace"):
            added.update(range(j1 + 1, j2 + 1))
    return added


def _manifest_python_dists(root: Path) -> tuple[set[str] | None, bool]:
    allowed: set[str] = set()
    found = False
    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        found = True
        try:
            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError):
            data = {}
        project = data.get("project") if isinstance(data.get("project"), dict) else {}
        deps: list[str] = []
        deps.extend(str(item) for item in (project.get("dependencies") or []))
        optional = project.get("optional-dependencies")
        if isinstance(optional, dict):
            for values in optional.values():
                deps.extend(str(item) for item in (values or []))
        groups = data.get("dependency-groups")
        if isinstance(groups, dict):
            for values in groups.values():
                deps.extend(str(item) for item in (values or []) if isinstance(item, str))
        for raw in deps:
            name = _normalize_dist(raw)
            if name:
                allowed.add(name)
    for path in sorted(root.glob("requirements*.txt")):
        if not path.is_file():
            continue
        found = True
        for line in _read_text(path).splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith(("#", "-")):
                continue
            name = _normalize_dist(stripped)
            if name:
                allowed.add(name)
    if not found:
        return None, False
    return allowed, True


def _normalize_dist(raw: str) -> str:
    head = re.split(r"[<>=!~;\[\s]", str(raw or ""), maxsplit=1)[0].strip().lower()
    return head.replace("_", "-").replace(".", "-")


def _module_allowed(
    root: Path,
    module: str,
    allowed_dists: set[str],
) -> bool:
    top = module.split(".")[0]
    if not top:
        return True
    if top in getattr(sys, "stdlib_module_names", set()) or top == "__future__":
        return True
    for candidate in (
        root / f"{top}.py",
        root / top / "__init__.py",
        root / "src" / f"{top}.py",
        root / "src" / top / "__init__.py",
    ):
        if candidate.exists():
            return True
    normalized = top.lower()
    dist = _IMPORT_TO_DIST.get(normalized, normalized)
    return dist in allowed_dists or normalized in allowed_dists


def _python_imports(tree: ast.AST) -> dict[str, int]:
    found: dict[str, int] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                name = alias.name.split(".")[0]
                found.setdefault(name, getattr(node, "lineno", 1))
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                continue
            if node.module:
                name = node.module.split(".")[0]
                found.setdefault(name, getattr(node, "lineno", 1))
    return found


def _python_complexity(tree: ast.AST) -> dict[str, int]:
    result: dict[str, int] = {}

    def complexity(node: ast.AST) -> int:
        total = 1
        for child in ast.walk(node):
            if isinstance(child, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.With, ast.AsyncWith, ast.IfExp, ast.Assert, ast.comprehension)):
                total += 1
            elif isinstance(child, ast.BoolOp):
                total += max(1, len(child.values) - 1)
        return total

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            result[str(node.name)] = complexity(node)
    return result


def _duplicate_block_findings(relative: str, lines: list[str]) -> list[tuple[str, int, str]]:
    if len(lines) < DUPLICATE_BLOCK_LINES * 2:
        return []
    normalized = [line.strip() for line in lines]
    seen: dict[tuple[str, ...], int] = {}
    findings: list[tuple[str, int, str]] = []
    for index in range(0, len(normalized) - DUPLICATE_BLOCK_LINES + 1):
        block = tuple(normalized[index : index + DUPLICATE_BLOCK_LINES])
        if sum(1 for item in block if item) < DUPLICATE_BLOCK_LINES:
            continue
        if block in seen and len(findings) < MAX_DUPLICATE_ISSUES:
            findings.append(
                (
                    relative,
                    seen[block] + 1,
                    f"duplicate_block: repeated {DUPLICATE_BLOCK_LINES}-line block also at line {index + 1}",
                )
            )
        else:
            seen.setdefault(block, index)
    return findings


def _python_findings(
    root: Path,
    relative: str,
    old_text: str,
    new_text: str,
    added: set[int],
    *,
    allowed_dists: set[str] | None,
) -> list[tuple[str, str, int | None, str]]:
    """Return ``(rule, severity, line, message)`` tuples for one Python file."""
    findings: list[tuple[str, str, int | None, str]] = []
    try:
        tree = ast.parse(new_text)
    except SyntaxError as exc:
        findings.append(("syntax_error", "blocker", exc.lineno, f"syntax_error: {exc.msg}"))
        return findings
    old_tree: ast.AST | None = None
    if old_text:
        try:
            old_tree = ast.parse(old_text)
        except SyntaxError:
            old_tree = None
    if allowed_dists is not None:
        new_imports = _python_imports(tree)
        old_imports = _python_imports(old_tree) if old_tree is not None else {}
        for name, line in sorted(new_imports.items(), key=lambda item: (item[1], item[0])):
            if name in old_imports:
                continue
            if not _module_allowed(root, name, allowed_dists):
                findings.append(
                    (
                        "hallucinated_import",
                        "blocker",
                        line,
                        f"hallucinated_import: '{name}' is not declared in project dependencies, stdlib or local modules",
                    )
                )
    try:
        for node in ast.walk(tree):
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
                func = node.value.func
                name = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""
                if name in _PY_ASYNC_NAMES and node.lineno in added:
                    findings.append(
                        (
                            "floating_async",
                            "major",
                            node.lineno,
                            f"floating_async: un-awaited {name}() result is discarded",
                        )
                    )
    except Exception:  # noqa: BLE001 - defensive AST walk
        pass
    old_complexity = _python_complexity(old_tree) if old_tree is not None else {}
    for name, value in sorted(_python_complexity(tree).items()):
        baseline = old_complexity.get(name, 0)
        if value >= COMPLEXITY_ABS or value - baseline >= COMPLEXITY_DELTA:
            line = next(
                (
                    getattr(node, "lineno", None)
                    for node in ast.walk(tree)
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
                ),
                None,
            )
            findings.append(
                (
                    "complexity_jump",
                    "minor",
                    line,
                    f"complexity_jump: function '{name}' complexity {value} (baseline {baseline})",
                )
            )
    for _relative, line, message in _duplicate_block_findings(relative, new_text.splitlines()):
        findings.append(("duplicate_block", "minor", line, message))
    return findings


def _package_json_deps(root: Path) -> tuple[set[str] | None, bool]:
    manifest = root / "package.json"
    if not manifest.is_file():
        return None, False
    allowed: set[str] = set()
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set(), True
    for key in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
        section = data.get(key) if isinstance(data, dict) else None
        if isinstance(section, dict):
            allowed.update(str(name).lower() for name in section)
    return allowed, True


def _js_package_name(specifier: str) -> str:
    specifier = specifier.strip()
    if specifier.startswith("@"):
        parts = specifier.split("/")
        return "/".join(parts[:2]).lower()
    return specifier.split("/")[0].lower()


def _js_findings(
    root: Path,
    relative: str,
    old_text: str,
    new_text: str,
    added: set[int],
    *,
    allowed_dists: set[str] | None,
) -> list[tuple[str, str, int | None, str]]:
    findings: list[tuple[str, str, int | None, str]] = []
    if allowed_dists is not None:
        old_specs = {match.group(1) for match in _JS_IMPORT_RE.finditer(old_text)}
        lines = new_text.splitlines()
        for index, line in enumerate(lines, start=1):
            for match in _JS_IMPORT_RE.finditer(line):
                specifier = match.group(1).strip()
                if specifier in old_specs:
                    continue
                if specifier.startswith((".", "/")) or specifier.startswith(("node:", "@/", "~/", "#", "http:", "https:")):
                    continue
                package = _js_package_name(specifier)
                if package and package not in allowed_dists:
                    findings.append(
                        (
                            "hallucinated_import",
                            "blocker",
                            index,
                            f"hallucinated_import: package '{package}' is not declared in package.json",
                        )
                    )
    for index, line in enumerate(new_text.splitlines(), start=1):
        if index in added and _JS_FLOAT_RE.match(line):
            if re.search(r"\b(?:await|return|then)\b|\=", line):
                continue
            findings.append(
                (
                    "floating_async",
                    "major",
                    index,
                    "floating_async: standalone fetch/new Promise expression is not awaited or handled",
                )
            )
    for _relative, line, message in _duplicate_block_findings(relative, new_text.splitlines()):
        findings.append(("duplicate_block", "minor", line, message))
    return findings


def _secret_findings(relative: str, text: str) -> list[tuple[str, str, int | None, str]]:
    findings: list[tuple[str, str, int | None, str]] = []
    if not _SECRET_RE.search(text):
        return findings
    for index, line in enumerate(text.splitlines(), start=1):
        match = _SECRET_RE.search(line)
        if not match:
            continue
        value = match.group(0)
        preview = value[-4:] if len(value) >= 4 else ""
        findings.append(
            (
                "secret_leak",
                "blocker",
                index,
                f"secret_leak: high-confidence secret pattern on line {index} (ends with '{preview}')",
            )
        )
        if len(findings) >= 20:
            break
    return findings


def evaluate_diff_quality(
    root: Path | str,
    *,
    baseline: str = "HEAD",
    fail_on: str = "major",
    exclude: list[str] | None = None,
    max_files: int = MAX_FILES,
) -> dict[str, Any]:
    """Run diff-scoped quality checks and return the standard gate result."""
    root = Path(root)
    fail_on = str(fail_on or "major").strip().lower()
    if fail_on not in ("blocker", "major"):
        return _result(
            "error",
            f"invalid fail_on severity: {fail_on!r}",
            exit_code=2,
            diagnostics=[_diag("gates.config-invalid", "blocked", f"common.diff-quality fail_on must be blocker or major, got {fail_on!r}")],
        )
    try:
        files, source = changed_files(root, baseline)
    except DiffQualityError as exc:
        return _result(
            "error",
            str(exc),
            exit_code=2,
            diagnostics=[_diag("gates.config-invalid", "blocked", str(exc), remedy="Use common.diff-quality in a Git repository with a valid baseline ref")],
        )
    patterns = [str(item) for item in (exclude or []) if str(item).strip()]
    selected = [
        relative
        for relative in files
        if not any(fnmatch.fnmatch(relative, pattern) for pattern in patterns)
    ][: max(1, int(max_files))]
    py_allowed, _py_found = _manifest_python_dists(root)
    js_allowed, _js_found = _package_json_deps(root)
    findings: list[tuple[str, str, str, int | None, str]] = []
    checked = 0
    for relative in selected:
        full = root / relative
        if not full.is_file() or full.is_symlink():
            continue
        suffix = full.suffix.lower()
        new_text = _read_text(full)
        if not new_text and suffix not in _TEXT_SUFFIXES:
            continue
        checked += 1
        old_text = baseline_text(root, str(baseline or "HEAD"), relative)
        added = _added_lines(old_text, new_text)
        per_file: list[tuple[str, str, int | None, str]] = []
        if suffix in _PY_SUFFIXES:
            per_file.extend(_python_findings(root, relative, old_text, new_text, added, allowed_dists=py_allowed))
        elif suffix in _JS_SUFFIXES:
            per_file.extend(_js_findings(root, relative, old_text, new_text, added, allowed_dists=js_allowed))
        if suffix in _TEXT_SUFFIXES:
            per_file.extend(_secret_findings(relative, new_text))
        for rule, severity, line, message in per_file:
            findings.append((rule, severity, relative, line, message))
            if len(findings) >= MAX_ISSUES_RETAINED:
                break
        if len(findings) >= MAX_ISSUES_RETAINED:
            break
    block_levels = {"blocker"} if fail_on == "blocker" else {"blocker", "major"}
    blocking = [item for item in findings if item[1] in block_levels]
    diagnostics: list[dict[str, Any]] = []
    for _rule, severity, relative, line, message in findings:
        level = "blocked" if severity in block_levels else "warning"
        location = f"{relative}:{line}" if line else relative
        diagnostics.append(
            _diag(
                "gates.hard-gate-failed" if level == "blocked" else "gates.warning",
                level,
                f"{location}: {message}",
                file=relative,
                remedy="Fix the reported diff-quality issue or exclude the file via the gate exclude parameter",
            )
        )
    counts = {
        "blocker": sum(1 for item in findings if item[1] == "blocker"),
        "major": sum(1 for item in findings if item[1] == "major"),
        "minor": sum(1 for item in findings if item[1] == "minor"),
    }
    summary = f"checked {checked} changed file(s) vs {baseline}; findings blocker={counts['blocker']} major={counts['major']} minor={counts['minor']}"
    if blocking:
        return _result("failed", summary, diagnostics=diagnostics, exit_code=1)
    return _result("passed", summary, diagnostics=diagnostics, exit_code=0)


__all__ = [
    "DiffQualityError",
    "MAX_FILE_BYTES",
    "MAX_FILES",
    "MAX_ISSUES_RETAINED",
    "baseline_text",
    "changed_files",
    "evaluate_diff_quality",
]
