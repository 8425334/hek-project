"""Skill pack validation, file/digest helpers and storage layout.

A Skill pack is declarative data: ``manifest.yaml`` (``skill-pack.v1``) plus a
``SKILL.md`` entry and optional reference documents and Python scripts.  This
module never imports or executes pack code.  All file access is path-checked
and bounded; validation returns structured diagnostics instead of raising for
user errors.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from ...config import assets_root, global_dir
from ...contracts import load_schema, validate_against_schema
from ...kernel.paths import PathSafetyError, is_path_link, normalize_posix
from ...kernel.versioning import utc_now
from ...kernel.yaml import YamlError, dump_yaml, parse_yaml

GLOBAL_PLUGINS_REL = "plugins/skills"
GLOBAL_STATE_REL = "v2/skills.json"
GLOBAL_APPROVALS_REL = "v2/skill-approvals"
GLOBAL_DRAFTS_REL = "v2/skill-drafts"
GLOBAL_CREDENTIALS_REL = "v2/skill-credentials.json"
GLOBAL_SECRETS_REL = "secrets"
PROJECT_PLUGINS_REL = ".hek/plugins/skills"
PROJECT_STATE_REL = ".hek/skills.yaml"
BUILTIN_SKILLS_ASSETS_REL = "skills"

MAX_PACK_BYTES = 2 * 1024 * 1024
MAX_PACK_FILES = 200
MAX_FILE_BYTES = 512 * 1024
MAX_PATH_LENGTH = 200
MAX_SCRIPT_COUNT = 16
MAX_ACTION_COUNT = 32
MAX_ENV_COUNT = 16
MAX_ARGS_SCHEMA_CHARS = 8192

ALLOWED_EXTENSIONS = (".md", ".yaml", ".yml", ".json", ".txt", ".py")
PROMPT_VARIABLES = ("input", "project", "project_name", "root", "workspace", "language")
RESERVED_SKILL_NAMES = ("engineering",)
RESERVED_PREFIXES = ("openspec-",)

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")
SCRIPT_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
SCRIPT_PATH_RE = re.compile(r"^scripts/[A-Za-z0-9][A-Za-z0-9_.-]*\.py$")
ACTION_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,47}$")
ICON_RE = re.compile(r"^[a-z][a-z0-9_]{0,47}$")
ENV_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
LOCALE_RE = re.compile(r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})?$")
PROMPT_VAR_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
REFERENCE_RE = re.compile(r"^references/[A-Za-z0-9][A-Za-z0-9_.-]*\.md$")

SCHEMA_ID = "skill-pack.v1"
SAFETY_SCHEMA_ID = "skill-safety.v1"
SAFETY_ENVIRONMENT_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
MAX_DRAFT_COUNT = 100
MAX_DRAFT_FILES = 200
MAX_DRAFT_FILE_BYTES = 512 * 1024
MAX_DRAFT_TOTAL_BYTES = 2 * 1024 * 1024
MAX_DRAFT_JSON_BYTES = 2 * 1024 * 1024
MAX_SECRET_VALUE_LENGTH = 8192
SCHEMA_KEYWORDS = {
    "type",
    "required",
    "properties",
    "additionalProperties",
    "enum",
    "const",
    "items",
    "minItems",
    "maxItems",
    "pattern",
    "minimum",
    "maximum",
    "minLength",
    "maxLength",
}


def diag(
    code: str,
    message: str,
    *,
    level: str = "blocked",
    remedy: str | None = None,
    file: str | None = None,
    skill: str | None = None,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "code": code,
        "level": level,
        "area": "skill",
        "message": message,
    }
    if remedy:
        item["remedy"] = remedy
    if file:
        item["file"] = file
    if skill:
        item["skill"] = skill
    return item


def blocked(code: str, message: str, *, diagnostics: list[dict[str, Any]] | None = None, **extra: Any) -> dict[str, Any]:
    items = diagnostics if diagnostics is not None else [diag(code, message)]
    return {
        "status": "blocked",
        "exit_code": 2,
        "ok": False,
        "error_code": code,
        "errors": [message],
        "diagnostics": items,
        **extra,
    }


def ok(**data: Any) -> dict[str, Any]:
    return {"status": "ok", "exit_code": 0, "ok": True, **data}


# ── built-in assets ────────────────────────────────────────────────────────


def builtin_skills_root() -> Path:
    return assets_root() / BUILTIN_SKILLS_ASSETS_REL


def builtin_pack_names() -> list[str]:
    root = builtin_skills_root()
    if not root.is_dir():
        return []
    names: list[str] = []
    for path in sorted(root.iterdir()):
        if path.is_dir() and not path.is_symlink() and NAME_RE.match(path.name):
            names.append(path.name)
    return names


def builtin_skill_names() -> list[str]:
    names = ["engineering", *builtin_pack_names()]
    return sorted(dict.fromkeys(names))


def builtin_pack_dir(name: str) -> Path:
    if name not in builtin_pack_names():
        raise FileNotFoundError(f"unknown built-in skill: {name}")
    return builtin_skills_root() / name


# ── storage paths ──────────────────────────────────────────────────────────


def global_plugins_dir() -> Path:
    return global_dir() / GLOBAL_PLUGINS_REL


def global_state_path() -> Path:
    return global_dir() / GLOBAL_STATE_REL


def global_approvals_dir() -> Path:
    return global_dir() / GLOBAL_APPROVALS_REL


def global_drafts_dir() -> Path:
    return global_dir() / GLOBAL_DRAFTS_REL


def global_credentials_path() -> Path:
    return global_dir() / GLOBAL_CREDENTIALS_REL


def draft_path(draft_id: str) -> Path:
    safe = str(draft_id or "").strip()
    if not re.match(r"^draft-[A-Za-z0-9_-]{8,80}$", safe):
        raise ValueError(f"invalid draft id: {draft_id!r}")
    return global_drafts_dir() / f"{safe}.json"


def global_secrets_path(skill: str) -> Path:
    return global_dir() / GLOBAL_SECRETS_REL / f"{skill}.env"


def project_plugins_dir(root: Path | str) -> Path:
    return Path(root) / PROJECT_PLUGINS_REL


def read_secrets_file(skill: str) -> dict[str, str]:
    """Parse ``<global>/secrets/<skill>.env`` as simple KEY=VALUE lines (no shell expansion)."""
    path = global_secrets_path(skill)
    values: dict[str, str] = {}
    if not path.is_file() or is_path_link(path):
        return values
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return values
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not ENV_NAME_RE.match(key):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        values[key] = value
    return values


def resolve_env_values(skill: str, names: list[str] | tuple[str, ...]) -> tuple[dict[str, str], list[str]]:
    """Resolve declared env names: host environment first, then the global secrets file."""
    file_values = read_secrets_file(skill) if names else {}
    resolved: dict[str, str] = {}
    missing: list[str] = []
    for name in names:
        value = os.environ.get(name)
        if value is None or value == "":
            value = file_values.get(name)
        if value is None or value == "":
            missing.append(name)
        else:
            resolved[name] = str(value)
    return resolved, missing


def project_state_path(root: Path | str) -> Path:
    return Path(root) / PROJECT_STATE_REL


def global_plan_root() -> Path:
    """Plan/apply root for global-scope operations (same style as global gates)."""
    return global_dir()


def project_plan_root(root: Path | str) -> Path:
    """Plan/apply root for project-scope operations (existing kernel plan store)."""
    return Path(root)


def empty_state() -> dict[str, Any]:
    return {"schema_version": 1, "skills": {}, "disabled_actions": []}


def normalize_state(raw: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    diagnostics: list[dict[str, Any]] = []
    if not isinstance(raw, dict):
        diagnostics.append(diag("skill.state-invalid", "skill state must be an object"))
        return empty_state(), diagnostics
    if raw.get("schema_version") != 1:
        diagnostics.append(diag("skill.state-invalid", "unsupported skill state schema_version"))
        return empty_state(), diagnostics
    skills_raw = raw.get("skills")
    skills: dict[str, dict[str, Any]] = {}
    if skills_raw is not None:
        if not isinstance(skills_raw, dict):
            diagnostics.append(diag("skill.state-invalid", "skill state 'skills' must be an object"))
        else:
            for name, entry in skills_raw.items():
                if not isinstance(name, str) or not NAME_RE.match(name) or not isinstance(entry, dict):
                    diagnostics.append(diag("skill.state-invalid", f"invalid skill state entry: {name!r}"))
                    continue
                files = entry.get("files")
                cleaned_files: dict[str, str] = {}
                if isinstance(files, dict):
                    for relative, digest in files.items():
                        if isinstance(relative, str) and isinstance(digest, str):
                            cleaned_files[relative] = digest
                skills[name] = {
                    "version": str(entry.get("version") or ""),
                    "digest": str(entry.get("digest") or ""),
                    "files": cleaned_files,
                    "enabled": entry.get("enabled") is not False,
                    "installed_at": str(entry.get("installed_at") or ""),
                    "updated_at": str(entry.get("updated_at") or ""),
                }
    disabled = raw.get("disabled_actions")
    disabled_actions: list[str] = []
    if disabled is not None:
        if not isinstance(disabled, list) or not all(isinstance(item, str) for item in disabled):
            diagnostics.append(diag("skill.state-invalid", "skill state 'disabled_actions' must be a list of strings"))
        else:
            seen: set[str] = set()
            for item in disabled:
                if item and item not in seen:
                    seen.add(item)
                    disabled_actions.append(item)
    state = {
        "schema_version": 1,
        "skills": skills,
        "disabled_actions": sorted(disabled_actions),
    }
    return state, diagnostics


def read_state_file(path: Path, *, fmt: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if not path.is_file():
        return empty_state(), []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        return empty_state(), [diag("skill.state-invalid", f"cannot read skill state: {exc}", file=str(path))]
    try:
        raw = json.loads(text) if fmt == "json" else parse_yaml(text)
    except (json.JSONDecodeError, YamlError) as exc:
        return empty_state(), [diag("skill.state-invalid", f"invalid skill state: {exc}", file=str(path))]
    state, diagnostics = normalize_state(raw)
    for item in diagnostics:
        item.setdefault("file", str(path))
    return state, diagnostics


def read_global_state() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    return read_state_file(global_state_path(), fmt="json")


def read_project_state(root: Path | str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    return read_state_file(project_state_path(root), fmt="yaml")


def state_text(state: dict[str, Any], *, fmt: str) -> str:
    if fmt == "json":
        return json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    return dump_yaml(state)


def validate_project_root(root: Path | str | None) -> Path | None:
    if root is None:
        return None
    path = Path(root)
    try:
        if not path.is_dir():
            return None
    except OSError:
        return None
    return path


# ── digests ────────────────────────────────────────────────────────────────


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_digests(files: dict[str, bytes]) -> dict[str, str]:
    return {
        relative: f"sha256:{_sha256_bytes(files[relative])}"
        for relative in sorted(files)
    }


def pack_digest(files: dict[str, bytes]) -> str:
    payload = "\n".join(
        f"{relative}:{_sha256_bytes(files[relative])}"
        for relative in sorted(files)
    )
    return "sha256:" + _sha256_bytes(payload.encode("utf-8"))


# ── file validation ────────────────────────────────────────────────────────


def _safe_relative_path(value: str) -> bool:
    if not isinstance(value, str) or not value or "\\" in value or value.startswith("/"):
        return False
    if len(value) > MAX_PATH_LENGTH or "\x00" in value:
        return False
    if ":" in value.split("/")[0]:
        return False
    parts = value.split("/")
    return all(part not in ("", ".", "..") for part in parts)


def _credential_like(relative: str) -> bool:
    parts = relative.split("/")
    if any(part == "secrets" for part in parts[:-1]):
        return True
    name = parts[-1].lower()
    return name == ".env" or name.startswith(".env.") or name.endswith(".env")


def validate_pack_files(files: dict[str, bytes]) -> list[dict[str, Any]]:
    diagnostics: list[dict[str, Any]] = []
    if not isinstance(files, dict) or not files:
        return [diag("skill.manifest-invalid", "skill pack is empty; manifest.yaml and SKILL.md are required")]
    if "manifest.yaml" not in files:
        diagnostics.append(diag("skill.manifest-invalid", "skill pack is missing manifest.yaml", file="manifest.yaml"))
    if "SKILL.md" not in files:
        diagnostics.append(diag("skill.manifest-invalid", "skill pack is missing SKILL.md", file="SKILL.md"))
    if len(files) > MAX_PACK_FILES:
        diagnostics.append(
            diag("skill.pack-too-many-files", f"skill pack has more than {MAX_PACK_FILES} files")
        )
    total = 0
    for relative, data in sorted(files.items()):
        if not _safe_relative_path(relative):
            diagnostics.append(diag("skill.path-invalid", f"unsafe file path in skill pack: {relative!r}", file=str(relative)))
            continue
        if _credential_like(relative):
            diagnostics.append(diag("skill.credentials-rejected", f"credential-like file is not allowed: {relative}", file=relative))
        suffix = Path(relative).suffix.lower()
        if suffix not in ALLOWED_EXTENSIONS:
            diagnostics.append(
                diag("skill.file-type-unsupported", f"unsupported file type in skill pack: {relative}", file=relative)
            )
        if not isinstance(data, (bytes, bytearray)):
            diagnostics.append(diag("skill.manifest-invalid", f"invalid file content: {relative}", file=relative))
            continue
        size = len(data)
        total += size
        if size > MAX_FILE_BYTES:
            diagnostics.append(
                diag("skill.pack-too-large", f"file exceeds {MAX_FILE_BYTES} bytes: {relative}", file=relative)
            )
        if suffix in ALLOWED_EXTENSIONS:
            try:
                bytes(data).decode("utf-8")
            except UnicodeDecodeError:
                diagnostics.append(
                    diag("skill.file-type-unsupported", f"file is not valid UTF-8 text: {relative}", file=relative)
                )
    if total > MAX_PACK_BYTES:
        diagnostics.append(
            diag("skill.pack-too-large", f"skill pack exceeds {MAX_PACK_BYTES} bytes of content ({total} bytes)")
        )
    return diagnostics


def collect_dir_files(source: Path) -> tuple[dict[str, bytes], list[dict[str, Any]]]:
    """Collect a pack directory without following symlinks and within limits."""
    diagnostics: list[dict[str, Any]] = []
    files: dict[str, bytes] = {}
    if not source.exists() or not source.is_dir():
        return {}, [diag("skill.pack-not-found", f"skill pack directory not found: {source}")]
    try:
        entries = sorted(source.rglob("*"))
    except OSError as exc:
        return {}, [diag("skill.pack-invalid", f"cannot read skill pack: {exc}")]
    count = 0
    total = 0
    for path in entries:
        relative = path.relative_to(source).as_posix()
        if is_path_link(path):
            diagnostics.append(diag("skill.symlink-rejected", f"symlinks are not allowed in skill packs: {relative}", file=relative))
            continue
        if "__pycache__" in path.parts:
            continue
        if not path.is_file():
            continue
        count += 1
        if count > MAX_PACK_FILES:
            diagnostics.append(
                diag("skill.pack-too-many-files", f"skill pack has more than {MAX_PACK_FILES} files")
            )
            break
        try:
            size = path.stat().st_size
        except OSError:
            diagnostics.append(diag("skill.pack-invalid", f"cannot stat file: {relative}", file=relative))
            continue
        if size > MAX_FILE_BYTES:
            diagnostics.append(
                diag("skill.pack-too-large", f"file exceeds {MAX_FILE_BYTES} bytes: {relative}", file=relative)
            )
            continue
        total += size
        if total > MAX_PACK_BYTES:
            diagnostics.append(
                diag("skill.pack-too-large", f"skill pack exceeds {MAX_PACK_BYTES} bytes of content")
            )
            break
        try:
            files[relative] = path.read_bytes()
        except OSError as exc:
            diagnostics.append(diag("skill.pack-invalid", f"cannot read file {relative}: {exc}", file=relative))
    diagnostics.extend(validate_pack_files(files))
    return files, _dedupe_diagnostics(diagnostics)


def collect_zip_files(archive: Path) -> tuple[dict[str, bytes], list[dict[str, Any]]]:
    """Read a Skill pack zip archive safely into memory (no extraction to disk)."""
    diagnostics: list[dict[str, Any]] = []
    files: dict[str, bytes] = {}
    if not archive.is_file():
        return {}, [diag("skill.pack-not-found", f"skill pack archive not found: {archive}")]
    try:
        handle = zipfile.ZipFile(archive)
    except (zipfile.BadZipFile, OSError) as exc:
        return {}, [diag("skill.pack-invalid", f"invalid skill pack archive: {exc}")]
    with handle:
        infos = [info for info in handle.infolist() if not info.is_dir()]
        if len(infos) > MAX_PACK_FILES:
            diagnostics.append(diag("skill.pack-too-many-files", f"skill pack has more than {MAX_PACK_FILES} files"))
            return {}, diagnostics
        total_declared = 0
        for info in infos:
            name = info.filename
            if "\\" in name or name.startswith("/") or ":" in name.split("/")[0]:
                diagnostics.append(diag("skill.path-invalid", f"unsafe archive entry: {name!r}", file=name))
                continue
            parts = name.split("/")
            if any(part in ("", ".", "..") for part in parts):
                diagnostics.append(diag("skill.path-invalid", f"unsafe archive entry: {name!r}", file=name))
                continue
            mode = (info.external_attr >> 16) & 0xFFFF
            if stat.S_ISLNK(mode):
                diagnostics.append(diag("skill.symlink-rejected", f"symlinks are not allowed in skill packs: {name}", file=name))
                continue
            if info.flag_bits & 0x1:
                diagnostics.append(diag("skill.pack-invalid", f"encrypted archive entry is not allowed: {name}", file=name))
                continue
            total_declared += int(info.file_size or 0)
            if info.file_size and info.file_size > MAX_FILE_BYTES:
                diagnostics.append(diag("skill.pack-too-large", f"file exceeds {MAX_FILE_BYTES} bytes: {name}", file=name))
                continue
            if total_declared > MAX_PACK_BYTES:
                diagnostics.append(diag("skill.pack-too-large", f"skill pack exceeds {MAX_PACK_BYTES} bytes of content"))
                break
            try:
                with handle.open(info, "r") as stream:
                    data = stream.read(MAX_FILE_BYTES + 1)
            except (OSError, zipfile.BadZipFile) as exc:
                diagnostics.append(diag("skill.pack-invalid", f"cannot read archive entry {name}: {exc}", file=name))
                continue
            if len(data) > MAX_FILE_BYTES:
                diagnostics.append(diag("skill.pack-too-large", f"file exceeds {MAX_FILE_BYTES} bytes: {name}", file=name))
                continue
            files[name] = data
    diagnostics.extend(validate_pack_files(files))
    if diagnostics:
        return {}, _dedupe_diagnostics(diagnostics)
    return files, []


def collect_pack_source(source: Path | str) -> tuple[dict[str, bytes], list[dict[str, Any]]]:
    """Validate a directory or zip source and return its files plus diagnostics."""
    path = Path(source)
    if path.is_dir():
        return collect_dir_files(path)
    if path.is_file():
        return collect_zip_files(path)
    return {}, [diag("skill.pack-not-found", f"skill pack source not found: {path}")]


def _dedupe_diagnostics(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[str, str, str]] = set()
    result: list[dict[str, Any]] = []
    for item in items:
        key = (str(item.get("code")), str(item.get("file") or ""), str(item.get("message")))
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


# ── manifest semantic validation ───────────────────────────────────────────


def _locale_map_errors(value: object, field: str, *, max_chars: int) -> list[dict[str, Any]]:
    if not isinstance(value, dict) or not value:
        return [diag("skill.manifest-invalid", f"{field} must be a non-empty locale mapping")]
    diagnostics: list[dict[str, Any]] = []
    if "i18n_key" in value:
        return [diag("skill.manifest-invalid", f"{field} i18n_key is only allowed in built-in Skills")]
    for key, text in value.items():
        if not isinstance(key, str) or not LOCALE_RE.match(key):
            diagnostics.append(diag("skill.manifest-invalid", f"{field} has invalid locale key: {key!r}"))
            continue
        if not isinstance(text, str) or not text.strip() or len(text) > max_chars:
            diagnostics.append(
                diag("skill.manifest-invalid", f"{field}.{key} must be a non-empty string up to {max_chars} characters")
            )
    return diagnostics


def prompt_variables(text: str) -> list[str]:
    return PROMPT_VAR_RE.findall(text or "")


def validate_prompt_variables(text: str, field: str) -> list[dict[str, Any]]:
    unknown = sorted({name for name in prompt_variables(text) if name not in PROMPT_VARIABLES})
    if not unknown:
        return []
    return [
        diag(
            "skill.prompt-invalid",
            f"{field} uses unsupported prompt variable(s): {', '.join(unknown)}",
        )
    ]


def validate_args_schema(schema: object, *, path: str = "args_schema") -> list[dict[str, Any]]:
    """Validate the JSON Schema subset accepted for script arguments."""
    diagnostics: list[dict[str, Any]] = []
    if not isinstance(schema, dict):
        return [diag("skill.manifest-invalid", f"{path} must be an object")]
    if schema.get("type") != "object":
        diagnostics.append(diag("skill.manifest-invalid", f"{path}.type must be 'object'"))
    try:
        encoded = json.dumps(schema, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        return [diag("skill.manifest-invalid", f"{path} is not JSON serializable")]
    if len(encoded) > MAX_ARGS_SCHEMA_CHARS:
        diagnostics.append(
            diag("skill.manifest-invalid", f"{path} exceeds {MAX_ARGS_SCHEMA_CHARS} characters")
        )

    def _walk(node: object, where: str) -> None:
        if not isinstance(node, dict):
            diagnostics.append(diag("skill.manifest-invalid", f"{where} must be a schema object"))
            return
        unknown = sorted(set(node) - SCHEMA_KEYWORDS)
        if unknown:
            diagnostics.append(
                diag("skill.manifest-invalid", f"{where} uses unsupported schema keyword(s): {', '.join(unknown)}")
            )
        node_type = node.get("type")
        if node_type is not None and node_type not in (
            "object",
            "array",
            "string",
            "integer",
            "number",
            "boolean",
            "null",
        ):
            diagnostics.append(diag("skill.manifest-invalid", f"{where}.type is invalid: {node_type!r}"))
        if "required" in node:
            required = node["required"]
            if not isinstance(required, list) or not all(isinstance(item, str) for item in required):
                diagnostics.append(diag("skill.manifest-invalid", f"{where}.required must be a list of strings"))
            elif isinstance(node.get("properties"), dict):
                missing = [item for item in required if item not in node["properties"]]
                if missing:
                    diagnostics.append(
                        diag("skill.manifest-invalid", f"{where}.required references unknown properties: {', '.join(missing)}")
                    )
        if "properties" in node:
            properties = node["properties"]
            if not isinstance(properties, dict):
                diagnostics.append(diag("skill.manifest-invalid", f"{where}.properties must be an object"))
            else:
                for key, child in properties.items():
                    if not isinstance(key, str) or not key:
                        diagnostics.append(diag("skill.manifest-invalid", f"{where}.properties keys must be non-empty strings"))
                        continue
                    _walk(child, f"{where}.properties.{key}")
        additional = node.get("additionalProperties")
        if additional is not None and not isinstance(additional, bool):
            if isinstance(additional, dict):
                _walk(additional, f"{where}.additionalProperties")
            else:
                diagnostics.append(
                    diag("skill.manifest-invalid", f"{where}.additionalProperties must be a boolean or schema object")
                )
        if "items" in node:
            _walk(node["items"], f"{where}.items")
        if "enum" in node and (not isinstance(node["enum"], list) or not node["enum"]):
            diagnostics.append(diag("skill.manifest-invalid", f"{where}.enum must be a non-empty list"))
        if "pattern" in node:
            if not isinstance(node["pattern"], str):
                diagnostics.append(diag("skill.manifest-invalid", f"{where}.pattern must be a string"))
            else:
                try:
                    re.compile(node["pattern"])
                except re.error:
                    diagnostics.append(diag("skill.manifest-invalid", f"{where}.pattern is not a valid regular expression"))

    _walk(schema, path)
    return diagnostics


def parse_skill_md(text: str) -> tuple[dict[str, Any] | None, str | None]:
    """Parse YAML frontmatter from SKILL.md; returns (metadata, error)."""
    raw = str(text or "")
    if not raw.startswith("---"):
        return None, "SKILL.md must start with YAML frontmatter"
    lines = raw.replace("\r\n", "\n").split("\n")
    if lines[0].strip() != "---":
        return None, "SKILL.md must start with YAML frontmatter"
    end = None
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            end = index
            break
    if end is None:
        return None, "SKILL.md frontmatter is not terminated"
    try:
        metadata = parse_yaml("\n".join(lines[1:end]))
    except YamlError as exc:
        return None, f"SKILL.md frontmatter is invalid YAML: {exc}"
    if not isinstance(metadata, dict):
        return None, "SKILL.md frontmatter must be a mapping"
    if not isinstance(metadata.get("name"), str) or not metadata["name"].strip():
        return None, "SKILL.md frontmatter must declare name"
    if not isinstance(metadata.get("description"), str) or not metadata["description"].strip():
        return None, "SKILL.md frontmatter must declare description"
    return metadata, None


def _validate_when(when: object) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    diagnostics: list[dict[str, Any]] = []
    if when is None:
        return {}, diagnostics
    if not isinstance(when, dict):
        return {}, [diag("skill.manifest-invalid", "action.when must be an object")]
    allowed = {"project_markers", "agent", "language"}
    unknown = sorted(set(when) - allowed)
    if unknown:
        diagnostics.append(
            diag("skill.manifest-invalid", f"action.when uses unsupported predicate(s): {', '.join(unknown)}")
        )
    cleaned: dict[str, Any] = {}
    markers = when.get("project_markers")
    if markers is not None:
        if not isinstance(markers, list) or len(markers) > 16:
            diagnostics.append(diag("skill.manifest-invalid", "when.project_markers must be a list of at most 16 paths"))
        else:
            cleaned_markers: list[str] = []
            for item in markers:
                if not isinstance(item, str) or not item.strip() or len(item) > 120:
                    diagnostics.append(diag("skill.manifest-invalid", "when.project_markers entries must be non-empty strings"))
                    continue
                try:
                    cleaned_markers.append(normalize_posix(item))
                except PathSafetyError:
                    diagnostics.append(
                        diag("skill.manifest-invalid", f"when.project_markers entry must be a safe relative path: {item!r}")
                    )
            cleaned["project_markers"] = sorted(dict.fromkeys(cleaned_markers))
    agents = when.get("agent")
    if agents is not None:
        from ...adapters.agents.registry import AGENTS

        known = {spec.id for spec in AGENTS}
        if not isinstance(agents, list) or len(agents) > 8 or not all(isinstance(item, str) for item in agents):
            diagnostics.append(diag("skill.manifest-invalid", "when.agent must be a list of agent ids"))
        else:
            unknown_agents = [item for item in agents if item not in known]
            if unknown_agents:
                diagnostics.append(
                    diag("skill.manifest-invalid", f"when.agent has unknown agent id(s): {', '.join(unknown_agents)}")
                )
            cleaned["agent"] = sorted(dict.fromkeys(item for item in agents if item in known))
    languages = when.get("language")
    if languages is not None:
        if not isinstance(languages, list) or len(languages) > 8 or not all(
            isinstance(item, str) and LOCALE_RE.match(item) for item in languages
        ):
            diagnostics.append(diag("skill.manifest-invalid", "when.language must be a list of locale codes"))
        else:
            cleaned["language"] = sorted(dict.fromkeys(languages))
    return cleaned, diagnostics


def validate_manifest(
    manifest: object,
    *,
    files: dict[str, bytes] | None = None,
    builtin: bool = False,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Validate a skill-pack.v1 manifest, returning normalized data and diagnostics."""
    diagnostics: list[dict[str, Any]] = []
    if not isinstance(manifest, dict):
        return None, [diag("skill.manifest-invalid", "manifest.yaml must be a mapping")]
    if manifest.get("schema_version") != 1:
        return None, [
            diag(
                "skill.schema-unsupported",
                f"unsupported skill manifest schema_version: {manifest.get('schema_version')!r}",
            )
        ]
    name = manifest.get("name")
    if not isinstance(name, str) or not NAME_RE.match(name):
        return None, [
            diag(
                "skill.name-invalid",
                "skill name must match ^[a-z0-9][a-z0-9-]{0,63}$",
            )
        ]
    if not builtin and (
        name in set(builtin_skill_names()) | set(RESERVED_SKILL_NAMES)
        or any(name.startswith(prefix) for prefix in RESERVED_PREFIXES)
    ):
        return None, [diag("skill.name-reserved", f"skill name is reserved: {name}")]

    # Pre-scan action kinds so unsupported kinds get their dedicated diagnostic.
    raw_actions = manifest.get("actions")
    if isinstance(raw_actions, list):
        for action in raw_actions:
            if isinstance(action, dict) and action.get("kind") not in (None, "prompt"):
                return None, [
                    diag(
                        "skill.action-kind-unsupported",
                        f"unsupported action kind: {action.get('kind')!r} (this version supports only 'prompt')",
                    )
                ]

    schema = load_schema(SCHEMA_ID)
    schema_errors = validate_against_schema(schema, manifest)
    if schema_errors:
        diagnostics.extend(
            diag("skill.manifest-invalid", message) for message in schema_errors
        )
        return None, diagnostics

    version = str(manifest["version"])
    if len(version) > 32 or not VERSION_RE.match(version):
        diagnostics.append(diag("skill.manifest-invalid", "version must be a bounded SemVer string"))
    description = manifest["description"]
    if not isinstance(description, str) or not description.strip() or len(description) > 500:
        diagnostics.append(diag("skill.manifest-invalid", "description must be 1-500 characters"))
    entry = str(manifest.get("entry") or "SKILL.md")

    if files is not None:
        if entry not in files:
            diagnostics.append(diag("skill.manifest-invalid", f"entry file is missing from the pack: {entry}", file=entry))
        skill_text = files.get("SKILL.md", b"").decode("utf-8", errors="replace") if "SKILL.md" in files else ""
        metadata, error = parse_skill_md(skill_text)
        if error:
            diagnostics.append(diag("skill.manifest-invalid", error, file="SKILL.md"))
        elif metadata is not None and metadata.get("name") != name:
            diagnostics.append(
                diag(
                    "skill.manifest-invalid",
                    f"SKILL.md frontmatter name {metadata.get('name')!r} does not match manifest name {name!r}",
                    file="SKILL.md",
                )
            )

    normalized_scripts: list[dict[str, Any]] = []
    raw_scripts = manifest.get("scripts") or []
    if not isinstance(raw_scripts, list):
        diagnostics.append(diag("skill.manifest-invalid", "scripts must be a list"))
        raw_scripts = []
    if len(raw_scripts) > MAX_SCRIPT_COUNT:
        diagnostics.append(diag("skill.manifest-invalid", f"scripts may declare at most {MAX_SCRIPT_COUNT} entries"))
    seen_scripts: set[str] = set()
    for index, script in enumerate(raw_scripts):
        where = f"scripts[{index}]"
        if not isinstance(script, dict):
            diagnostics.append(diag("skill.manifest-invalid", f"{where} must be an object"))
            continue
        script_id = script.get("id")
        if not isinstance(script_id, str) or not SCRIPT_ID_RE.match(script_id):
            diagnostics.append(diag("skill.manifest-invalid", f"{where}.id is invalid"))
            continue
        if script_id in seen_scripts:
            diagnostics.append(diag("skill.manifest-invalid", f"duplicate script id: {script_id}"))
            continue
        seen_scripts.add(script_id)
        path = script.get("path")
        if not isinstance(path, str) or not SCRIPT_PATH_RE.match(path):
            diagnostics.append(diag("skill.manifest-invalid", f"{where}.path must match scripts/<name>.py"))
            continue
        if files is not None and path not in files:
            diagnostics.append(diag("skill.manifest-invalid", f"script file is missing: {path}", file=path))
        runtime = script.get("runtime", "python")
        if runtime != "python":
            diagnostics.append(diag("skill.runtime-unsupported", f"unsupported script runtime: {runtime!r}"))
        description_value = script.get("description", "")
        if description_value is None:
            description_value = ""
        if not isinstance(description_value, str) or len(description_value) > 200:
            diagnostics.append(diag("skill.manifest-invalid", f"{where}.description must be a string up to 200 characters"))
        args_schema = script.get("args_schema", {"type": "object", "properties": {}})
        diagnostics.extend(validate_args_schema(args_schema, path=f"{where}.args_schema"))
        timeout = script.get("timeout_seconds", 60)
        if isinstance(timeout, bool) or not isinstance(timeout, int) or not (1 <= timeout <= 300):
            diagnostics.append(diag("skill.manifest-invalid", f"{where}.timeout_seconds must be an integer between 1 and 300"))
            timeout = 60
        risk = script.get("risk", "read")
        if risk not in ("read", "write"):
            diagnostics.append(diag("skill.manifest-invalid", f"{where}.risk must be 'read' or 'write'"))
            risk = "read"
        env_required = script.get("env_required") or []
        if not isinstance(env_required, list) or len(env_required) > MAX_ENV_COUNT:
            diagnostics.append(diag("skill.manifest-invalid", f"{where}.env_required must be a list of at most {MAX_ENV_COUNT} names"))
            env_required = []
        cleaned_env: list[str] = []
        for item in env_required:
            if not isinstance(item, str) or not ENV_NAME_RE.match(item):
                diagnostics.append(diag("skill.manifest-invalid", f"{where}.env_required entries must be environment variable names"))
                continue
            if item not in cleaned_env:
                cleaned_env.append(item)
        normalized_scripts.append(
            {
                "id": script_id,
                "path": path,
                "runtime": "python",
                "description": str(description_value or ""),
                "args_schema": args_schema,
                "timeout_seconds": int(timeout),
                "risk": str(risk),
                "env_required": cleaned_env,
            }
        )

    normalized_actions: list[dict[str, Any]] = []
    raw_actions = manifest.get("actions") or []
    if not isinstance(raw_actions, list):
        diagnostics.append(diag("skill.manifest-invalid", "actions must be a list"))
        raw_actions = []
    if len(raw_actions) > MAX_ACTION_COUNT:
        diagnostics.append(diag("skill.manifest-invalid", f"actions may declare at most {MAX_ACTION_COUNT} entries"))
    seen_actions: set[str] = set()
    for index, action in enumerate(raw_actions):
        where = f"actions[{index}]"
        if not isinstance(action, dict):
            diagnostics.append(diag("skill.manifest-invalid", f"{where} must be an object"))
            continue
        action_id = action.get("id")
        if not isinstance(action_id, str) or not ACTION_ID_RE.match(action_id):
            diagnostics.append(diag("skill.manifest-invalid", f"{where}.id is invalid"))
            continue
        if action_id in seen_actions:
            diagnostics.append(diag("skill.manifest-invalid", f"duplicate action id: {action_id}"))
            continue
        seen_actions.add(action_id)
        kind = action.get("kind", "prompt")
        if kind != "prompt":
            diagnostics.append(diag("skill.action-kind-unsupported", f"unsupported action kind: {kind!r}"))
            continue

        labels_raw = action.get("labels")
        labels: dict[str, Any] = {}
        if not isinstance(labels_raw, dict):
            diagnostics.append(diag("skill.manifest-invalid", f"{where}.labels must be an object"))
            labels_raw = {}
        has_title_key = "title_i18n_key" in labels_raw
        has_desc_key = "description_i18n_key" in labels_raw
        if has_title_key or has_desc_key:
            if not builtin:
                diagnostics.append(
                    diag("skill.manifest-invalid", f"{where}.labels i18n keys are only allowed in built-in Skills")
                )
            if has_title_key:
                key = labels_raw.get("title_i18n_key")
                if not isinstance(key, str) or not key.strip() or len(key) > 120:
                    diagnostics.append(diag("skill.manifest-invalid", f"{where}.labels.title_i18n_key is invalid"))
                labels["title_i18n_key"] = key
            if has_desc_key:
                key = labels_raw.get("description_i18n_key")
                if not isinstance(key, str) or not key.strip() or len(key) > 120:
                    diagnostics.append(diag("skill.manifest-invalid", f"{where}.labels.description_i18n_key is invalid"))
                labels["description_i18n_key"] = key
        if "title" in labels_raw:
            diagnostics.extend(_locale_map_errors(labels_raw.get("title"), f"{where}.labels.title", max_chars=200))
            labels["title"] = labels_raw.get("title")
        elif not has_title_key:
            diagnostics.append(diag("skill.manifest-invalid", f"{where}.labels.title is required"))
        if "description" in labels_raw:
            diagnostics.extend(
                _locale_map_errors(labels_raw.get("description"), f"{where}.labels.description", max_chars=200)
            )
            labels["description"] = labels_raw.get("description")

        icon = action.get("icon")
        if icon is not None and (not isinstance(icon, str) or not ICON_RE.match(icon)):
            diagnostics.append(diag("skill.manifest-invalid", f"{where}.icon is invalid"))
            icon = None
        order = action.get("order", 100)
        if isinstance(order, bool) or not isinstance(order, int) or not (0 <= order <= 1000):
            diagnostics.append(diag("skill.manifest-invalid", f"{where}.order must be an integer between 0 and 1000"))
            order = 100

        prompt_raw = action.get("prompt")
        prompt_data: dict[str, Any] = {}
        if not isinstance(prompt_raw, dict):
            diagnostics.append(diag("skill.manifest-invalid", f"{where}.prompt must be an object"))
        elif "i18n_key" in prompt_raw:
            if not builtin or set(prompt_raw) != {"i18n_key"}:
                diagnostics.append(
                    diag("skill.manifest-invalid", f"{where}.prompt i18n_key is only allowed in built-in Skills")
                )
            else:
                key = prompt_raw.get("i18n_key")
                if not isinstance(key, str) or not key.strip() or len(key) > 120:
                    diagnostics.append(diag("skill.manifest-invalid", f"{where}.prompt.i18n_key is invalid"))
                prompt_data = {"i18n_key": key}
        else:
            diagnostics.extend(_locale_map_errors(prompt_raw, f"{where}.prompt", max_chars=4000))
            if isinstance(prompt_raw, dict):
                for locale, text in prompt_raw.items():
                    if isinstance(text, str):
                        diagnostics.extend(validate_prompt_variables(text, f"{where}.prompt.{locale}"))
            prompt_data = prompt_raw if isinstance(prompt_raw, dict) else {}

        reference = action.get("reference")
        if reference is not None:
            if not isinstance(reference, str) or not REFERENCE_RE.match(reference):
                diagnostics.append(diag("skill.manifest-invalid", f"{where}.reference must match references/<name>.md"))
                reference = None
            elif files is not None and reference not in files:
                diagnostics.append(
                    diag("skill.manifest-invalid", f"action reference file is missing: {reference}", file=reference)
                )

        when, when_diagnostics = _validate_when(action.get("when"))
        diagnostics.extend(when_diagnostics)

        normalized_actions.append(
            {
                "id": action_id,
                "kind": "prompt",
                "labels": labels,
                "icon": icon,
                "order": int(order),
                "prompt": prompt_data,
                "reference": reference,
                "when": when,
            }
        )

    if diagnostics:
        return None, _dedupe_diagnostics(diagnostics)

    normalized = {
        "schema_version": 1,
        "name": name,
        "version": version,
        "description": str(description),
        "entry": entry,
        "scripts": normalized_scripts,
        "actions": normalized_actions,
        "builtin": bool(builtin),
    }
    return normalized, []


def load_manifest_text(text: str) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    try:
        manifest = parse_yaml(text)
    except YamlError as exc:
        return None, [diag("skill.manifest-invalid", f"manifest.yaml is not valid YAML: {exc}")]
    return manifest, []


def _has_any_operation(operations: list[str], tokens: tuple[str, ...]) -> bool:
    normalized = {str(item).strip().lower() for item in operations}
    return any(
        token in normalized
        or any(token in item or item in token for item in normalized)
        for token in tokens
    )


def validate_safety_policy(
    raw: Any,
    manifest: dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Validate and normalize a skill-safety.v1 policy document."""
    diagnostics: list[dict[str, Any]] = []
    if not isinstance(raw, dict):
        return None, [diag("skill.safety-invalid", "safety.yaml must be a mapping", file="safety.yaml")]
    if raw.get("schema_version") != 1:
        return None, [
            diag(
                "skill.schema-unsupported",
                f"unsupported skill safety schema_version: {raw.get('schema_version')!r}",
                file="safety.yaml",
            )
        ]
    try:
        schema = load_schema(SAFETY_SCHEMA_ID)
    except Exception as exc:  # noqa: BLE001
        return None, [diag("skill.safety-invalid", f"skill safety contract unavailable: {exc}", file="safety.yaml")]
    schema_errors = validate_against_schema(schema, raw)
    if schema_errors:
        return None, [
            diag("skill.safety-invalid", message, file="safety.yaml")
            for message in schema_errors
        ]
    environments_raw = raw.get("environments")
    if not isinstance(environments_raw, dict) or not environments_raw:
        return None, [diag("skill.safety-invalid", "safety.yaml must declare at least one environment", file="safety.yaml")]
    if len(environments_raw) > 16:
        diagnostics.append(diag("skill.safety-invalid", "safety.yaml may declare at most 16 environments", file="safety.yaml"))
    environments: dict[str, dict[str, Any]] = {}
    for env_id, env_raw in sorted(environments_raw.items()):
        if not isinstance(env_id, str) or not SAFETY_ENVIRONMENT_ID_RE.match(env_id):
            diagnostics.append(diag("skill.safety-invalid", f"invalid environment id: {env_id!r}", file="safety.yaml"))
            continue
        if not isinstance(env_raw, dict):
            diagnostics.append(diag("skill.safety-invalid", f"environment {env_id!r} must be a mapping", file="safety.yaml"))
            continue
        allowed = [str(item) for item in env_raw.get("allowed_operations") or []]
        forbidden = [str(item) for item in env_raw.get("forbidden_operations") or []]
        limits_raw = env_raw.get("limits") if isinstance(env_raw.get("limits"), dict) else {}
        limits = {
            "timeout_seconds": int(limits_raw.get("timeout_seconds") or 0),
            "max_rows": int(limits_raw.get("max_rows") or 0),
            "max_time_range_minutes": int(limits_raw.get("max_time_range_minutes") or 0),
            "max_output_chars": int(limits_raw.get("max_output_chars") or 0),
            "max_concurrency": int(limits_raw.get("max_concurrency") or 0),
        }
        level = str(env_raw.get("level") or "test").lower()
        read_only = bool(env_raw.get("read_only"))
        requires_approval = bool(env_raw.get("requires_approval"))
        if level == "production":
            if not read_only:
                diagnostics.append(diag("skill.safety-invalid", f"production environment {env_id!r} must set read_only: true", file="safety.yaml"))
            if not requires_approval:
                diagnostics.append(diag("skill.safety-invalid", f"production environment {env_id!r} must set requires_approval: true", file="safety.yaml"))
            for label, tokens in (
                ("DDL", ("ddl", "drop", "alter", "truncate", "create")),
                ("DML/write", ("dml", "insert", "update", "delete", "write")),
                ("restart/kill", ("restart", "kill", "stop")),
                ("shell mutation", ("shell", "shell_write", "exec")),
            ):
                if not _has_any_operation(forbidden, tokens):
                    diagnostics.append(
                        diag(
                            "skill.safety-invalid",
                            f"production environment {env_id!r} forbidden_operations must cover {label}",
                            file="safety.yaml",
                        )
                    )
            for key, minimum in (
                ("timeout_seconds", 1),
                ("max_rows", 1),
                ("max_time_range_minutes", 1),
                ("max_output_chars", 1),
                ("max_concurrency", 1),
            ):
                if limits[key] < minimum:
                    diagnostics.append(
                        diag(
                            "skill.safety-invalid",
                            f"production environment {env_id!r} limit {key} must be positive",
                            file="safety.yaml",
                        )
                    )
        environments[env_id] = {
            "level": level,
            "read_only": read_only,
            "requires_approval": requires_approval,
            "allowed_operations": allowed,
            "forbidden_operations": forbidden,
            "limits": limits,
            "target_requirements": [str(item) for item in env_raw.get("target_requirements") or []],
        }

    manifest_actions = {
        str(item.get("id") or "")
        for item in (manifest or {}).get("actions") or []
        if isinstance(item, dict)
    }
    manifest_scripts = {
        str(item.get("id") or ""): item
        for item in (manifest or {}).get("scripts") or []
        if isinstance(item, dict)
    }
    normalized_actions: list[dict[str, Any]] = []
    seen_actions: set[str] = set()
    for index, action in enumerate(raw.get("actions") or []):
        if not isinstance(action, dict):
            diagnostics.append(diag("skill.safety-invalid", f"actions[{index}] must be an object", file="safety.yaml"))
            continue
        action_id = str(action.get("id") or "")
        if action_id in seen_actions:
            diagnostics.append(diag("skill.safety-invalid", f"duplicate safety action id: {action_id}", file="safety.yaml"))
            continue
        seen_actions.add(action_id)
        if manifest_actions and action_id not in manifest_actions:
            diagnostics.append(diag("skill.safety-invalid", f"safety action is not declared in manifest: {action_id}", file="safety.yaml"))
        action_envs = [str(item) for item in action.get("environments") or []]
        if not action_envs or any(item not in environments for item in action_envs):
            diagnostics.append(diag("skill.safety-invalid", f"action {action_id!r} references an unknown environment", file="safety.yaml"))
        risk = str(action.get("risk") or "read")
        normalized_actions.append(
            {
                "id": action_id,
                "environments": action_envs,
                "risk": risk,
                "requires_approval": bool(action.get("requires_approval")),
            }
        )
    normalized_scripts: list[dict[str, Any]] = []
    seen_scripts: set[str] = set()
    for index, script in enumerate(raw.get("scripts") or []):
        if not isinstance(script, dict):
            diagnostics.append(diag("skill.safety-invalid", f"scripts[{index}] must be an object", file="safety.yaml"))
            continue
        script_id = str(script.get("id") or "")
        if script_id in seen_scripts:
            diagnostics.append(diag("skill.safety-invalid", f"duplicate safety script id: {script_id}", file="safety.yaml"))
            continue
        seen_scripts.add(script_id)
        if manifest_scripts and script_id not in manifest_scripts:
            diagnostics.append(diag("skill.safety-invalid", f"safety script is not declared in manifest: {script_id}", file="safety.yaml"))
        script_envs = [str(item) for item in script.get("environments") or []]
        if not script_envs or any(item not in environments for item in script_envs):
            diagnostics.append(diag("skill.safety-invalid", f"script {script_id!r} references an unknown environment", file="safety.yaml"))
        script_manifest = manifest_scripts.get(script_id) or {}
        if str(script_manifest.get("risk") or "read") == "write":
            for env_id in script_envs:
                if environments.get(env_id, {}).get("read_only"):
                    diagnostics.append(
                        diag(
                            "skill.safety-invalid",
                            f"write-risk script {script_id!r} is bound to read-only environment {env_id!r}",
                            file="safety.yaml",
                        )
                    )
        env_required_raw = script.get("env_required") if isinstance(script.get("env_required"), dict) else {}
        env_required: dict[str, list[str]] = {}
        for env_id, names in sorted(env_required_raw.items()):
            if env_id not in environments:
                diagnostics.append(diag("skill.safety-invalid", f"script {script_id!r} env_required references unknown environment {env_id!r}", file="safety.yaml"))
                continue
            cleaned_names: list[str] = []
            if isinstance(names, list):
                for name in names:
                    if not isinstance(name, str) or not ENV_NAME_RE.match(name):
                        diagnostics.append(diag("skill.safety-invalid", f"invalid environment variable name in script {script_id!r}: {name!r}", file="safety.yaml"))
                        continue
                    if name not in cleaned_names:
                        cleaned_names.append(name)
            env_required[env_id] = cleaned_names
        normalized_scripts.append(
            {
                "id": script_id,
                "environments": script_envs,
                "env_required": env_required,
            }
        )
    if diagnostics:
        return None, _dedupe_diagnostics(diagnostics)
    return {
        "schema_version": 1,
        "environments": environments,
        "actions": normalized_actions,
        "scripts": normalized_scripts,
    }, []


def load_safety_policy_text(text: str) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    try:
        raw = parse_yaml(text)
    except YamlError as exc:
        return None, [diag("skill.safety-invalid", f"safety.yaml is not valid YAML: {exc}", file="safety.yaml")]
    return raw, []


def validate_pack(
    files: dict[str, bytes],
    *,
    builtin: bool = False,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Validate pack files and manifest together; returns (normalized, diagnostics)."""
    diagnostics = validate_pack_files(files)
    if diagnostics:
        return None, diagnostics
    raw_text = files.get("manifest.yaml", b"").decode("utf-8", errors="replace")
    raw_manifest, parse_diagnostics = load_manifest_text(raw_text)
    diagnostics.extend(parse_diagnostics)
    if parse_diagnostics:
        return None, diagnostics
    manifest, manifest_diagnostics = validate_manifest(raw_manifest, files=files, builtin=builtin)
    diagnostics.extend(manifest_diagnostics)
    if diagnostics or manifest is None:
        return None, _dedupe_diagnostics(diagnostics)
    if "safety.yaml" in files:
        safety_text = files["safety.yaml"].decode("utf-8", errors="replace")
        raw_safety, safety_parse_diagnostics = load_safety_policy_text(safety_text)
        diagnostics.extend(safety_parse_diagnostics)
        if raw_safety is not None and not safety_parse_diagnostics:
            safety, safety_diagnostics = validate_safety_policy(raw_safety, manifest)
            diagnostics.extend(safety_diagnostics)
            if safety is not None and not safety_diagnostics:
                manifest["safety"] = safety
        if diagnostics:
            return None, _dedupe_diagnostics(diagnostics)
    manifest["digest"] = pack_digest(files)
    manifest["files"] = file_digests(files)
    return manifest, []


def load_builtin_pack(name: str) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    if name not in builtin_pack_names():
        return None, [diag("skill.not-found", f"unknown built-in skill: {name}")]
    files, diagnostics = collect_dir_files(builtin_pack_dir(name))
    if diagnostics:
        return None, diagnostics
    manifest, diagnostics = validate_pack(files, builtin=True)
    if manifest is None:
        return None, diagnostics
    return manifest, []


def now_iso() -> str:
    return utc_now()


__all__ = [
    "ALLOWED_EXTENSIONS",
    "GLOBAL_APPROVALS_REL",
    "GLOBAL_CREDENTIALS_REL",
    "GLOBAL_DRAFTS_REL",
    "GLOBAL_PLUGINS_REL",
    "GLOBAL_SECRETS_REL",
    "GLOBAL_STATE_REL",
    "MAX_DRAFT_COUNT",
    "MAX_DRAFT_FILES",
    "MAX_DRAFT_FILE_BYTES",
    "MAX_DRAFT_JSON_BYTES",
    "MAX_DRAFT_TOTAL_BYTES",
    "PROJECT_PLUGINS_REL",
    "PROJECT_STATE_REL",
    "PROMPT_VARIABLES",
    "RESERVED_SKILL_NAMES",
    "SAFETY_SCHEMA_ID",
    "SCHEMA_ID",
    "blocked",
    "builtin_pack_dir",
    "builtin_pack_names",
    "builtin_skill_names",
    "builtin_skills_root",
    "collect_dir_files",
    "collect_pack_source",
    "collect_zip_files",
    "diag",
    "empty_state",
    "file_digests",
    "global_approvals_dir",
    "global_credentials_path",
    "global_plan_root",
    "global_plugins_dir",
    "global_secrets_path",
    "global_state_path",
    "load_builtin_pack",
    "load_manifest_text",
    "normalize_state",
    "now_iso",
    "ok",
    "pack_digest",
    "parse_skill_md",
    "project_plan_root",
    "project_plugins_dir",
    "project_state_path",
    "prompt_variables",
    "read_global_state",
    "read_project_state",
    "read_state_file",
    "resolve_env_values",
    "state_text",
    "validate_args_schema",
    "validate_manifest",
    "validate_pack",
    "validate_pack_files",
    "validate_project_root",
    "validate_prompt_variables",
]
