"""Project and global advisory knowledge store engine.

Knowledge entries are user-owned Markdown files with YAML frontmatter stored
under ``.hek/knowledge/<id>.md`` (project) and ``<HEK_GLOBAL_DIR>/knowledge/<id>.md``
(global, default ``~/.hek-desktop/knowledge``). Knowledge is advisory only: it
never replaces methodology, gates, workflow profiles or lessons, and HEK never
auto-promotes it into those layers.
"""

from __future__ import annotations

import json
import math
import os
import re
import unicodedata
from pathlib import Path
from typing import Any

from ...config import global_dir
from ...kernel.paths import PathSafetyError, ensure_safe_target, normalize_posix
from ...kernel.versioning import utc_now
from ...kernel.yaml import YamlError, dump_yaml, parse_yaml

KNOWLEDGE_REL = ".hek/knowledge"
GLOBAL_KNOWLEDGE_DIR = "knowledge"
PREFLIGHT_REL = "openspec/changes/{change_id}/knowledge-preflight.json"
KINDS = ("reference", "decision", "pattern", "gotcha")
STATUSES = ("draft", "active", "archived")
AUTHORITY = "advisory"

MAX_FILE_BYTES = 131072
MAX_BODY_BYTES = 65536
MAX_EXCERPT = 400
MAX_TAGS = 16
MAX_TAG_CHARS = 40
MAX_PATHS = 16
MAX_TITLE_CHARS = 200
MAX_SOURCE_CHARS = 120
DEFAULT_LIMIT = 20
MAX_LIMIT = 100

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_AUDIT_FIELDS = (
    "source",
    "created_at",
    "updated_at",
    "approved_by",
    "approved_at",
    "approval_reference",
    "archived_by",
    "archived_at",
)
_PUBLIC_FIELDS = (
    "id",
    "scope",
    "title",
    "kind",
    "status",
    "tags",
    "paths",
    "source",
    "created_at",
    "updated_at",
    "approved_by",
    "approved_at",
)


def _diag(code: str, message: str, *, level: str = "warning", remedy: str | None = None, file: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {"code": code, "level": level, "area": "knowledge", "message": message}
    if remedy:
        item["remedy"] = remedy
    if file:
        item["file"] = file
    return item


def _error(code: str, message: str, *, level: str = "blocked", **extra: Any) -> dict[str, Any]:
    return {
        "status": "blocked",
        "exit_code": 2,
        "ok": False,
        "error_code": code,
        "errors": [message],
        "diagnostics": [_diag(code, message, level=level)],
        **extra,
    }


def _ok(**data: Any) -> dict[str, Any]:
    return {"status": "ok", "exit_code": 0, "ok": True, **data}


def _public(entry: dict[str, Any]) -> dict[str, Any]:
    payload = {field: entry.get(field) for field in _PUBLIC_FIELDS}
    payload["tags"] = list(entry.get("tags") or [])
    payload["paths"] = list(entry.get("paths") or [])
    payload["authority"] = AUTHORITY
    return payload


def _normalize_str_list(values: object, *, limit: int, max_chars: int, field: str) -> tuple[list[str], list[str]]:
    if values is None:
        return [], []
    if not isinstance(values, (list, tuple)):
        return [], [f"{field} must be a list of strings"]
    cleaned: list[str] = []
    errors: list[str] = []
    for item in values:
        if not isinstance(item, str) or not item.strip():
            errors.append(f"{field} items must be non-empty strings")
            continue
        text = item.strip()
        if len(text) > max_chars:
            errors.append(f"{field} item exceeds {max_chars} chars: {text[:32]}...")
            continue
        if text not in cleaned:
            cleaned.append(text)
    if len(cleaned) > limit:
        errors.append(f"{field} may have at most {limit} items")
    return cleaned, errors


def _normalize_paths(values: object) -> tuple[list[str], list[str], bool]:
    """Normalize knowledge paths; the third return value marks a path-safety failure."""
    if values is None:
        return [], [], False
    if not isinstance(values, (list, tuple)):
        return [], ["paths must be a list of relative paths"], False
    cleaned: list[str] = []
    errors: list[str] = []
    unsafe = False
    for item in values:
        if not isinstance(item, str):
            errors.append("paths items must be strings")
            continue
        try:
            normalized = normalize_posix(item)
        except PathSafetyError:
            unsafe = True
            errors.append(f"invalid relative path: {item!r}")
            continue
        if normalized not in cleaned:
            cleaned.append(normalized)
    if len(cleaned) > MAX_PATHS:
        errors.append(f"paths may have at most {MAX_PATHS} items")
    return cleaned, errors, unsafe


def _split_frontmatter(text: str) -> tuple[str, str]:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if normalized.startswith("\ufeff"):
        normalized = normalized[1:]
    if not normalized.startswith("---\n"):
        raise ValueError("missing YAML frontmatter delimited by ---")
    lines = normalized.split("\n")
    end: int | None = None
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            end = index
            break
    if end is None:
        raise ValueError("unterminated YAML frontmatter")
    front = "\n".join(lines[1:end])
    body = "\n".join(lines[end + 1 :]).strip()
    return front, body


def _validate_meta(raw: object, stem: str) -> tuple[dict[str, Any] | None, list[str]]:
    if not isinstance(raw, dict):
        return None, ["frontmatter must be a YAML mapping"]
    errors: list[str] = []
    if not _ID_RE.match(stem):
        errors.append("file name must be a lowercase slug (a-z, 0-9, '-', max 64 chars)")
    meta_id = raw.get("id")
    if meta_id is not None and (not isinstance(meta_id, str) or meta_id.strip() != stem):
        errors.append("frontmatter id must equal the file name stem")

    title = raw.get("title")
    if not isinstance(title, str) or not title.strip():
        errors.append("title is required")
        title_text = ""
    else:
        title_text = title.strip()
        if len(title_text) > MAX_TITLE_CHARS:
            errors.append(f"title exceeds {MAX_TITLE_CHARS} chars")

    kind = raw.get("kind")
    if kind not in KINDS:
        errors.append("kind must be one of: " + ", ".join(KINDS))

    status = raw.get("status", "draft")
    if status not in STATUSES:
        errors.append("status must be one of: " + ", ".join(STATUSES))

    tags, tag_errors = _normalize_str_list(raw.get("tags"), limit=MAX_TAGS, max_chars=MAX_TAG_CHARS, field="tags")
    errors.extend(tag_errors)
    paths, path_errors, unsafe = _normalize_paths(raw.get("paths"))
    errors.extend(path_errors if not unsafe else ["paths must be project-relative and normalized"])
    if unsafe:
        errors.append("paths contain an unsafe relative path")

    for field in _AUDIT_FIELDS:
        if field in raw and raw[field] is not None and not isinstance(raw[field], str):
            errors.append(f"{field} must be a string")

    if errors:
        return None, errors
    meta: dict[str, Any] = {
        "id": stem,
        "title": title_text,
        "kind": str(kind),
        "status": str(status),
        "tags": tags,
        "paths": paths,
    }
    for field in _AUDIT_FIELDS:
        value = raw.get(field)
        if isinstance(value, str) and value.strip():
            meta[field] = value.strip()
    return meta, []


def _parse_entry_text(text: str, stem: str, scope: str) -> tuple[dict[str, Any] | None, list[str]]:
    try:
        front, body = _split_frontmatter(text)
    except ValueError as exc:
        return None, [str(exc)]
    try:
        raw = parse_yaml(front)
    except YamlError as exc:
        return None, [f"invalid YAML frontmatter: {exc}"]
    meta, errors = _validate_meta(raw, stem)
    if errors or meta is None:
        return None, errors or ["invalid knowledge entry"]
    entry = dict(meta)
    entry["scope"] = scope
    entry["body"] = body
    entry["raw"] = raw
    return entry, []


def _entry_file(scope: str, entry_id: str) -> str:
    if scope == "project":
        return f"{KNOWLEDGE_REL}/{entry_id}.md"
    return f"{GLOBAL_KNOWLEDGE_DIR}/{entry_id}.md"


def _scope_dirs(root: Path, scope: str) -> Path:
    if scope == "project":
        return root / KNOWLEDGE_REL
    return global_dir() / GLOBAL_KNOWLEDGE_DIR


def _scan_store(root: Path, scope: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    directory = _scope_dirs(root, scope)
    entries: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []
    if not directory.exists() and not directory.is_symlink():
        return entries, diagnostics
    if directory.is_symlink() or not directory.is_dir():
        diagnostics.append(
            _diag(
                "knowledge.invalid",
                f"knowledge store is not a directory or is a symlink: {scope}",
                file=_entry_file(scope, "store"),
            )
        )
        return entries, diagnostics
    for path in sorted(directory.iterdir(), key=lambda item: item.name):
        if path.is_symlink():
            diagnostics.append(
                _diag(
                    "knowledge.invalid",
                    f"symlink knowledge entry ignored: {path.name}",
                    file=_entry_file(scope, path.name),
                )
            )
            continue
        if path.is_dir():
            for nested in sorted(path.glob("**/*.md")):
                if nested.is_file() and not nested.is_symlink():
                    relative = f"{path.name}/{nested.relative_to(path).as_posix()}"
                    diagnostics.append(
                        _diag(
                            "knowledge.invalid",
                            f"nested knowledge entry ignored: {relative}",
                            file=_entry_file(scope, relative),
                        )
                    )
            continue
        if not path.is_file() or path.suffix.lower() != ".md":
            continue
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        if size > MAX_FILE_BYTES:
            diagnostics.append(
                _diag(
                    "knowledge.invalid",
                    f"knowledge entry exceeds {MAX_FILE_BYTES} bytes: {path.name}",
                    file=_entry_file(scope, path.name),
                )
            )
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            diagnostics.append(
                _diag(
                    "knowledge.invalid",
                    f"knowledge entry is unreadable: {path.name}: {exc}",
                    file=_entry_file(scope, path.name),
                )
            )
            continue
        entry, problems = _parse_entry_text(text, path.stem, scope)
        if entry is None:
            for problem in problems:
                diagnostics.append(
                    _diag(
                        "knowledge.invalid",
                        f"{path.name}: {problem}",
                        file=_entry_file(scope, path.name),
                    )
                )
            continue
        entry["file"] = _entry_file(scope, path.stem)
        entries.append(entry)
    return entries, diagnostics


def _scope_plan(scope: object, include_global: bool) -> tuple[list[str] | None, str | None]:
    value = "" if scope is None else str(scope).strip()
    if value not in ("", "project", "global"):
        return None, "scope must be one of: project, global"
    if value == "project":
        return ["project"], None
    if value == "global":
        return ["global"], None
    return (["project", "global"] if include_global else ["project"]), None


def _collect_entries(
    root: Path,
    *,
    include_global: bool = True,
    scope: object = "",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str | None]:
    scopes, scope_error = _scope_plan(scope, include_global)
    if scope_error or scopes is None:
        return [], [], scope_error
    entries: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    # Project entries shadow same-id global entries.
    for current in scopes:
        found, problems = _scan_store(root, current)
        diagnostics.extend(problems)
        for entry in found:
            entry_id = str(entry.get("id") or "")
            if current == "global" and entry_id in seen_ids:
                continue
            if current == "project":
                seen_ids.add(entry_id)
            entries.append(entry)
    rank = {"project": 0, "global": 1}
    entries.sort(key=lambda item: (rank.get(str(item.get("scope")), 9), str(item.get("id") or "")))
    return entries, diagnostics, None


def list_knowledge(
    root: Path | str,
    *,
    include_global: bool = True,
    status: str | None = "active",
    kinds: list[str] | tuple[str, ...] | None = None,
    scope: str = "",
) -> dict[str, Any]:
    """List knowledge entries filtered by status, kind and scope."""
    root = Path(root)
    entries, diagnostics, scope_error = _collect_entries(root, include_global=include_global, scope=scope)
    if scope_error:
        return _error("knowledge.invalid", scope_error)
    kind_filter: list[str] | None = None
    if kinds:
        kind_filter = [str(item).strip() for item in kinds if str(item).strip()]
        invalid = [item for item in kind_filter if item not in KINDS]
        if invalid:
            return _error("knowledge.invalid", "kind must be one of: " + ", ".join(KINDS))
    if status is not None and status not in STATUSES:
        return _error("knowledge.invalid", "status must be one of: " + ", ".join(STATUSES))
    selected = [
        entry
        for entry in entries
        if (status is None or entry.get("status") == status)
        and (kind_filter is None or entry.get("kind") in kind_filter)
    ]
    return _ok(
        entries=[_public(entry) for entry in selected],
        count=len(selected),
        diagnostics=diagnostics,
    )


def get_knowledge(
    root: Path | str,
    entry_id: str,
    *,
    scope: str | None = None,
    include_global: bool = True,
) -> dict[str, Any]:
    """Read one knowledge entry (project first, then global) with its body."""
    root = Path(root)
    value = str(entry_id or "").strip()
    if not _ID_RE.match(value):
        return _error("knowledge.not-found", f"knowledge entry not found: {value!r}")
    entries, diagnostics, scope_error = _collect_entries(
        root,
        include_global=include_global,
        scope="" if scope is None else scope,
    )
    if scope_error:
        return _error("knowledge.invalid", scope_error)
    for entry in entries:
        if entry.get("id") == value:
            payload = _public(entry)
            return _ok(
                entry=payload,
                content=str(entry.get("body") or ""),
                authority=AUTHORITY,
                diagnostics=diagnostics,
            )
    return _error("knowledge.not-found", f"knowledge entry not found: {value}")


_CJK_CHUNK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+|[^\W_]+")
_K1 = 1.2
_B = 0.75
_FIELD_WEIGHTS = (
    ("title", 3.0),
    ("id", 2.0),
    ("tags", 4.0),
    ("paths", 3.5),
    ("body", 1.0),
)


def _normalize_text(value: object) -> str:
    return unicodedata.normalize("NFKC", str(value or "")).lower()


def _tokenize(value: object) -> list[str]:
    """Deterministic English + CJK-bigram tokenizer (no external NLP deps)."""
    text = _normalize_text(value)
    tokens: list[str] = []
    for match in _CJK_CHUNK_RE.finditer(text):
        chunk = match.group(0)
        if not chunk:
            continue
        if _is_cjk_chunk(chunk):
            if len(chunk) == 1:
                tokens.append(chunk)
            else:
                tokens.extend(
                    chunk[index : index + 2] for index in range(len(chunk) - 1)
                )
        else:
            tokens.append(chunk)
    return tokens


def _is_cjk_chunk(chunk: str) -> bool:
    first = ord(chunk[0])
    return (
        0x3400 <= first <= 0x4DBF
        or 0x4E00 <= first <= 0x9FFF
        or 0xF900 <= first <= 0xFAFF
    )


def _entry_search_fields(entry: dict[str, Any]) -> dict[str, list[str]]:
    return {
        "title": _tokenize(entry.get("title") or ""),
        "id": _tokenize(entry.get("id") or ""),
        "tags": _tokenize(" ".join(str(item) for item in entry.get("tags") or [])),
        "paths": _tokenize(" ".join(str(item) for item in entry.get("paths") or [])),
        "body": _tokenize(entry.get("body") or ""),
    }


def _entry_phrase_text(entry: dict[str, Any]) -> str:
    return " ".join(
        [
            str(entry.get("id") or ""),
            str(entry.get("title") or ""),
            *[str(item) for item in entry.get("tags") or []],
            *[str(item) for item in entry.get("paths") or []],
            str(entry.get("body") or ""),
        ]
    )


def _find_any(text: str, needles: list[str]) -> int:
    lowered = _normalize_text(text)
    positions = [
        lowered.find(_normalize_text(needle))
        for needle in needles
        if str(needle or "").strip()
    ]
    valid = [index for index in positions if index >= 0]
    return min(valid) if valid else -1


def _excerpt(body: str, terms: list[str] | tuple[str, ...] = ()) -> str:
    text = re.sub(r"\s+", " ", body).strip()
    if len(text) <= MAX_EXCERPT:
        return text
    needles = [str(item) for item in terms or () if str(item or "").strip()]
    position = _find_any(text, needles)
    if position < 0:
        return text[:MAX_EXCERPT]
    prefix_len = 1 if position > MAX_EXCERPT // 3 else 0
    start = max(0, position - max(0, (MAX_EXCERPT - prefix_len) // 3))
    end = min(len(text), start + MAX_EXCERPT - prefix_len)
    suffix_len = 1 if end < len(text) else 0
    if suffix_len and end - start > MAX_EXCERPT - prefix_len - suffix_len:
        end = start + MAX_EXCERPT - prefix_len - suffix_len
    snippet = text[start:end].strip()
    if start > 0:
        snippet = "…" + snippet
    if end < len(text):
        snippet = snippet + "…"
    return snippet[:MAX_EXCERPT]


def _match_paths(target: str, prefixes: list[str]) -> list[str]:
    hits: list[str] = []
    for prefix in prefixes:
        trimmed = prefix.rstrip("/")
        if target == trimmed or target.startswith(trimmed + "/"):
            hits.append(target)
            break
    return hits


def search_knowledge(
    root: Path | str,
    *,
    keywords: list[str] | tuple[str, ...] = (),
    paths: list[str] | tuple[str, ...] = (),
    kinds: list[str] | tuple[str, ...] = (),
    scope: str = "",
    limit: int = DEFAULT_LIMIT,
    include_global: bool = True,
) -> dict[str, Any]:
    """Deterministically search active advisory knowledge entries.

    Retrieval is lexical and explainable: a small NFKC-normalized tokenizer
    handles English words and CJK character bigrams, then BM25-style scoring
    boosts matches in title/id/tags/paths over body text. Existing keyword,
    path, kind and scope filters (and their ``basis`` strings) are preserved.
    """
    root = Path(root)
    words = [str(item).strip().lower() for item in keywords or () if str(item).strip()]
    normalized_paths, path_errors, unsafe = _normalize_paths(list(paths or ()))
    if unsafe:
        return _error("knowledge.path-unsafe", "paths must be project-relative and normalized")
    if path_errors:
        return _error("knowledge.invalid", "; ".join(path_errors))
    kind_list = [str(item).strip() for item in kinds or () if str(item).strip()]
    if any(item not in KINDS for item in kind_list):
        return _error("knowledge.invalid", "kind must be one of: " + ", ".join(KINDS))
    scope_text = str(scope or "").strip()
    if scope_text not in ("", "project", "global"):
        return _error("knowledge.invalid", "scope must be one of: project, global")
    try:
        limit_value = int(limit)
    except (TypeError, ValueError):
        limit_value = DEFAULT_LIMIT
    limit_value = max(1, min(limit_value, MAX_LIMIT))

    entries, diagnostics, scope_error = _collect_entries(root, include_global=include_global, scope=scope_text)
    if scope_error:
        return _error("knowledge.invalid", scope_error)
    active_entries = [entry for entry in entries if entry.get("status") == "active"]
    query_active = bool(words or normalized_paths or kind_list or scope_text)
    if not query_active:
        matched = [
            {
                **_public(entry),
                "excerpt": _excerpt(str(entry.get("body") or "")),
                "basis": ["all"],
            }
            for entry in active_entries[:limit_value]
        ]
        return _ok(
            query={"keywords": words, "paths": normalized_paths, "kinds": kind_list, "scope": scope_text, "limit": limit_value},
            entries=matched,
            count=len(matched),
            no_match=False,
            diagnostics=diagnostics,
        )

    word_phrases = [_normalize_text(word) for word in words]
    word_tokens = [_tokenize(word) for word in words]
    query_tokens: list[str] = []
    for tokens in word_tokens:
        for token in tokens:
            if token not in query_tokens:
                query_tokens.append(token)

    prepared: list[dict[str, Any]] = []
    document_frequency: dict[str, int] = {token: 0 for token in query_tokens}
    for index, entry in enumerate(active_entries):
        fields = _entry_search_fields(entry)
        all_tokens = set().union(*[set(tokens) for tokens in fields.values()]) if fields else set()
        phrase_text = _normalize_text(_entry_phrase_text(entry))
        matched_words: list[str] = []
        for word, phrase, tokens in zip(words, word_phrases, word_tokens):
            if phrase and phrase in phrase_text:
                matched_words.append(word)
            elif tokens and all(token in all_tokens for token in tokens):
                matched_words.append(word)
        for token in query_tokens:
            if token in all_tokens:
                document_frequency[token] = document_frequency.get(token, 0) + 1
        prepared.append(
            {
                "entry": entry,
                "index": index,
                "fields": fields,
                "phrase_text": phrase_text,
                "matched_words": matched_words,
            }
        )

    class_count = max(1, len(prepared))
    field_lengths: dict[str, list[int]] = {
        name: [len(item["fields"][name]) for item in prepared] or [0]
        for name, _weight in _FIELD_WEIGHTS
    }
    avg_lengths: dict[str, float] = {
        name: max(1.0, sum(lengths) / max(1, len(lengths)))
        for name, lengths in field_lengths.items()
    }

    def _bm25_score(item: dict[str, Any]) -> float:
        fields = item["fields"]
        token_counts: dict[str, dict[str, int]] = {}
        for name, _weight in _FIELD_WEIGHTS:
            counts: dict[str, int] = {}
            for token in fields.get(name, []):
                counts[token] = counts.get(token, 0) + 1
            token_counts[name] = counts
        score = 0.0
        for token in query_tokens:
            df = document_frequency.get(token, 0)
            if df <= 0:
                continue
            idf = math.log(1.0 + (class_count - df + 0.5) / (df + 0.5))
            tf_weighted = 0.0
            for name, weight in _FIELD_WEIGHTS:
                frequency = token_counts[name].get(token, 0)
                if not frequency:
                    continue
                length_norm = 1.0 - _B + _B * (
                    len(fields.get(name, [])) / avg_lengths[name]
                )
                tf_weighted += weight * (frequency / max(0.2, length_norm))
            if tf_weighted > 0:
                score += idf * (tf_weighted * (_K1 + 1.0)) / (tf_weighted + _K1)
        # Reward exact phrase hits and metadata/path criteria without changing
        # the public response shape.
        for word, phrase in zip(words, word_phrases):
            if phrase and word in item["matched_words"] and phrase in item["phrase_text"]:
                score += 1.0
        return score

    scored: list[dict[str, Any]] = []
    for item in prepared:
        entry = item["entry"]
        basis: list[str] = []
        if item["matched_words"]:
            basis.append("keyword:" + ",".join(item["matched_words"]))
        if normalized_paths:
            entry_paths = [str(path) for path in entry.get("paths") or []]
            path_hits: list[str] = []
            for target in normalized_paths:
                for hit in _match_paths(target, entry_paths):
                    if hit not in path_hits:
                        path_hits.append(hit)
            if path_hits:
                basis.append("path:" + ",".join(path_hits))
        if kind_list and entry.get("kind") in kind_list:
            basis.append("kind:" + str(entry.get("kind")))
        if scope_text and entry.get("scope") == scope_text:
            basis.append("scope:" + scope_text)
        if not basis:
            continue
        score = _bm25_score(item) if item["matched_words"] else 0.0
        if any(part.startswith("keyword:") for part in basis):
            # Phrase-only matches (e.g. single CJK char or punctuation) still
            # rank below actual BM25 hits but remain retrievable.
            score += 0.05
        if any(part.startswith("path:") for part in basis):
            score += 4.0
        if any(part.startswith("kind:") for part in basis):
            score += 1.0
        if any(part.startswith("scope:") for part in basis):
            score += 1.0
        scored.append({**item, "basis": basis, "score": score})

    scored.sort(key=lambda item: (-float(item["score"]), int(item["index"])))
    excerpt_terms = [*word_phrases, *query_tokens]
    matched = [
        {
            **_public(item["entry"]),
            "excerpt": _excerpt(
                str(item["entry"].get("body") or ""), excerpt_terms
            ),
            "basis": item["basis"],
        }
        for item in scored[:limit_value]
    ]
    return _ok(
        query={"keywords": words, "paths": normalized_paths, "kinds": kind_list, "scope": scope_text, "limit": limit_value},
        entries=matched,
        count=len(matched),
        no_match=bool(query_active and not matched),
        diagnostics=diagnostics,
    )


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.parent / f".{path.name}.tmp-{os.getpid()}"
    try:
        temp.write_text(text, encoding="utf-8")
        os.replace(temp, path)
    finally:
        if temp.exists():
            try:
                temp.unlink()
            except OSError:
                pass


def _render_entry(meta: dict[str, Any], body: str) -> str:
    rendered = dump_yaml(meta)
    return f"---\n{rendered}---\n\n{body.strip()}\n"


def add_knowledge(
    root: Path | str,
    *,
    id: str,
    title: str,
    kind: str,
    content: str,
    tags: list[str] | tuple[str, ...] | None = None,
    paths: list[str] | tuple[str, ...] | None = None,
    source: str = "",
    overwrite: bool = False,
    confirm: bool = False,
) -> dict[str, Any]:
    """Create (or confirmed-overwrite) a project knowledge entry as a draft."""
    root = Path(root)
    entry_id = str(id or "").strip()
    if not _ID_RE.match(entry_id):
        return _error(
            "knowledge.path-unsafe",
            "knowledge id must be a lowercase slug (a-z, 0-9, '-', max 64 chars)",
        )
    if not isinstance(title, str) or not title.strip():
        return _error("knowledge.invalid", "title is required")
    title_text = title.strip()
    if len(title_text) > MAX_TITLE_CHARS:
        return _error("knowledge.invalid", f"title exceeds {MAX_TITLE_CHARS} chars")
    if kind not in KINDS:
        return _error("knowledge.invalid", "kind must be one of: " + ", ".join(KINDS))
    if not isinstance(content, str) or not content.strip():
        return _error("knowledge.invalid", "content is required")
    body = content.strip()
    if len(body.encode("utf-8")) > MAX_BODY_BYTES:
        return _error("knowledge.invalid", f"content exceeds {MAX_BODY_BYTES} bytes")
    tag_list, tag_errors = _normalize_str_list(tags, limit=MAX_TAGS, max_chars=MAX_TAG_CHARS, field="tags")
    if tag_errors:
        return _error("knowledge.invalid", "; ".join(tag_errors))
    path_list, path_errors, unsafe = _normalize_paths(paths)
    if unsafe:
        return _error("knowledge.path-unsafe", "; ".join(path_errors) or "paths are unsafe")
    if path_errors:
        return _error("knowledge.invalid", "; ".join(path_errors))
    source_text = str(source or "").strip() or "user"
    if len(source_text) > MAX_SOURCE_CHARS:
        return _error("knowledge.invalid", f"source exceeds {MAX_SOURCE_CHARS} chars")

    target = root / KNOWLEDGE_REL / f"{entry_id}.md"
    try:
        ensured = ensure_safe_target(root, target)
    except PathSafetyError as exc:
        return _error("knowledge.path-unsafe", str(exc))

    existing: dict[str, Any] | None = None
    existing_raw: dict[str, Any] | None = None
    if ensured.exists() or ensured.is_symlink():
        if ensured.is_symlink() or not ensured.is_file():
            return _error("knowledge.path-unsafe", f"knowledge target is not a regular file: {entry_id}")
        try:
            existing, _problems = _parse_entry_text(ensured.read_text(encoding="utf-8"), entry_id, "project")
        except (OSError, UnicodeDecodeError):
            existing = None
        if existing is not None and isinstance(existing.get("raw"), dict):
            existing_raw = dict(existing["raw"])
        if not overwrite:
            return _error(
                "knowledge.exists",
                f"knowledge entry already exists: {entry_id}",
                remedy="Review the existing entry and retry with overwrite=true and confirm=true",
            )
        if not confirm:
            return _error(
                "knowledge.confirm-required",
                "overwriting an existing knowledge entry requires confirm=true after user approval",
                remedy="Ask the user, then retry with confirm=true",
            )

    now = utc_now()
    if existing is not None:
        data = {
            "id": entry_id,
            "title": title_text,
            "kind": kind,
            "status": "draft",
            "tags": tag_list,
            "paths": path_list,
            "source": source_text,
            "created_at": str(existing.get("created_at") or (existing_raw or {}).get("created_at") or now),
            "updated_at": now,
        }
        unchanged = (
            str(existing.get("title") or "") == title_text
            and str(existing.get("kind") or "") == kind
            and str(existing.get("body") or "") == body
            and list(existing.get("tags") or []) == tag_list
            and list(existing.get("paths") or []) == path_list
            and str(existing.get("source") or "") == source_text
        )
        if unchanged:
            payload = _public(existing)
            return _ok(entry=payload, path=_entry_file("project", entry_id), idempotent=True)
    else:
        data = {
            "id": entry_id,
            "title": title_text,
            "kind": kind,
            "status": "draft",
            "tags": tag_list,
            "paths": path_list,
            "source": source_text,
            "created_at": now,
            "updated_at": now,
        }
    try:
        _atomic_write(ensured, _render_entry(data, body))
    except OSError as exc:
        return _error("knowledge.invalid", f"cannot write knowledge entry: {exc}")
    result_entry = dict(data)
    result_entry["scope"] = "project"
    result_entry["body"] = body
    return _ok(
        entry=_public(result_entry),
        path=_entry_file("project", entry_id),
        idempotent=False,
    )


def save_knowledge(
    root: Path | str,
    *,
    scope: str = "project",
    id: str,
    title: str,
    kind: str,
    content: str,
    status: str = "draft",
    tags: list[str] | tuple[str, ...] | None = None,
    paths: list[str] | tuple[str, ...] | None = None,
    source: str = "",
    overwrite: bool = False,
    confirm: bool = False,
) -> dict[str, Any]:
    """User-owned Desktop management write for project/global knowledge.

    Unlike the governed ``add_knowledge`` MCP channel (project drafts only),
    this supports global entries and preserves the explicitly selected status.
    It is intended for the Desktop user UI and is not exposed through MCP,
    CLI or API tool channels.  Overwriting an existing file requires both
    ``overwrite=True`` and ``confirm=True``.
    """

    scope_text = str(scope or "project").strip().lower()
    if scope_text not in ("project", "global"):
        return _error("knowledge.invalid", "scope must be one of: project, global")
    entry_id = str(id or "").strip()
    if not _ID_RE.match(entry_id):
        return _error(
            "knowledge.path-unsafe",
            "knowledge id must be a lowercase slug (a-z, 0-9, '-', max 64 chars)",
        )
    if not isinstance(title, str) or not title.strip():
        return _error("knowledge.invalid", "title is required")
    title_text = title.strip()
    if len(title_text) > MAX_TITLE_CHARS:
        return _error("knowledge.invalid", f"title exceeds {MAX_TITLE_CHARS} chars")
    if kind not in KINDS:
        return _error("knowledge.invalid", "kind must be one of: " + ", ".join(KINDS))
    target_status = str(status or "").strip()
    if target_status not in STATUSES:
        return _error(
            "knowledge.invalid",
            "status must be one of: " + ", ".join(STATUSES),
        )
    if not isinstance(content, str) or not content.strip():
        return _error("knowledge.invalid", "content is required")
    body = content.strip()
    if len(body.encode("utf-8")) > MAX_BODY_BYTES:
        return _error("knowledge.invalid", f"content exceeds {MAX_BODY_BYTES} bytes")
    tag_list, tag_errors = _normalize_str_list(
        tags, limit=MAX_TAGS, max_chars=MAX_TAG_CHARS, field="tags"
    )
    if tag_errors:
        return _error("knowledge.invalid", "; ".join(tag_errors))
    path_list, path_errors, unsafe = _normalize_paths(paths)
    if unsafe:
        return _error("knowledge.path-unsafe", "; ".join(path_errors) or "paths are unsafe")
    if path_errors:
        return _error("knowledge.invalid", "; ".join(path_errors))
    source_text = str(source or "").strip()
    if len(source_text) > MAX_SOURCE_CHARS:
        return _error(
            "knowledge.invalid", f"source exceeds {MAX_SOURCE_CHARS} chars"
        )

    if scope_text == "project":
        root_path = Path(root)
        store_root = root_path
        target = root_path / KNOWLEDGE_REL / f"{entry_id}.md"
    else:
        root_path = Path(root)
        store_root = Path(global_dir())
        target = store_root / GLOBAL_KNOWLEDGE_DIR / f"{entry_id}.md"
    try:
        ensured = ensure_safe_target(store_root, target)
    except PathSafetyError as exc:
        return _error("knowledge.path-unsafe", str(exc))

    existing: dict[str, Any] | None = None
    existing_raw: dict[str, Any] | None = None
    if ensured.exists() or ensured.is_symlink():
        if ensured.is_symlink() or not ensured.is_file():
            return _error(
                "knowledge.path-unsafe",
                f"knowledge target is not a regular file: {entry_id}",
            )
        try:
            existing, _problems = _parse_entry_text(
                ensured.read_text(encoding="utf-8"), entry_id, scope_text
            )
        except (OSError, UnicodeDecodeError):
            existing = None
        if existing is not None and isinstance(existing.get("raw"), dict):
            existing_raw = dict(existing["raw"])
        if not overwrite:
            return _error(
                "knowledge.exists",
                f"knowledge entry already exists: {entry_id}",
                remedy="Use overwrite=true and confirm=true to update an existing entry",
            )
        if not confirm:
            return _error(
                "knowledge.confirm-required",
                "overwriting an existing knowledge entry requires confirm=true after user approval",
                remedy="Ask the user, then retry with confirm=true",
            )

    now = utc_now()
    existing_source = str((existing or {}).get("source") or (existing_raw or {}).get("source") or "").strip()
    final_source = source_text or existing_source or "user"
    created = (
        str((existing or {}).get("created_at") or (existing_raw or {}).get("created_at") or "").strip()
        or now
    )
    meta: dict[str, Any] = dict(existing_raw or {})
    meta.update(
        {
            "id": entry_id,
            "title": title_text,
            "kind": kind,
            "status": target_status,
            "tags": tag_list,
            "paths": path_list,
            "source": final_source,
            "created_at": created,
            "updated_at": now,
        }
    )
    if target_status == "active":
        meta.pop("archived_by", None)
        meta.pop("archived_at", None)
    try:
        _atomic_write(ensured, _render_entry(meta, body))
    except OSError as exc:
        return _error("knowledge.invalid", f"cannot write knowledge entry: {exc}")
    result_entry = dict(meta)
    result_entry["scope"] = scope_text
    result_entry["body"] = body
    return _ok(
        entry=_public(result_entry),
        path=_entry_file(scope_text, entry_id),
        created=existing is None,
    )


def set_knowledge_status(
    root: Path | str,
    id: str,
    status: str,
    *,
    actor: str,
    approver: str = "",
    reference: str = "",
    confirm: bool = False,
) -> dict[str, Any]:
    """Transition a project knowledge entry status (activation requires confirm)."""
    root = Path(root)
    entry_id = str(id or "").strip()
    if not _ID_RE.match(entry_id):
        return _error("knowledge.path-unsafe", "knowledge id must be a lowercase slug (a-z, 0-9, '-', max 64 chars)")
    target_status = str(status or "").strip()
    if target_status not in STATUSES:
        return _error("knowledge.invalid", "status must be one of: " + ", ".join(STATUSES))
    actor_text = str(actor or "").strip()
    if not actor_text:
        return _error("knowledge.invalid", "actor is required")

    target = root / KNOWLEDGE_REL / f"{entry_id}.md"
    try:
        ensured = ensure_safe_target(root, target)
    except PathSafetyError as exc:
        return _error("knowledge.path-unsafe", str(exc))

    if not ensured.exists() and not ensured.is_symlink():
        global_entries, _diag_global = _scan_store(root, "global")
        if any(entry.get("id") == entry_id for entry in global_entries):
            return _error(
                "knowledge.global-readonly",
                f"global knowledge entry is read-only through HEK tools: {entry_id}",
                remedy="Edit ~/.hek-desktop/knowledge directly or copy the entry into the project store",
            )
        return _error("knowledge.not-found", f"knowledge entry not found: {entry_id}")
    if ensured.is_symlink() or not ensured.is_file():
        return _error("knowledge.path-unsafe", f"knowledge target is not a regular file: {entry_id}")
    try:
        existing, problems = _parse_entry_text(ensured.read_text(encoding="utf-8"), entry_id, "project")
    except (OSError, UnicodeDecodeError) as exc:
        return _error("knowledge.invalid", f"cannot read knowledge entry: {exc}")
    if existing is None:
        return _error("knowledge.invalid", "; ".join(problems) or "invalid knowledge entry")

    current_status = str(existing.get("status") or "draft")
    if target_status == current_status:
        return _error(
            "knowledge.invalid-transition",
            f"knowledge entry is already {target_status}",
            remedy="Use draft→active (confirmed) or →archived transitions",
        )
    if target_status == "draft":
        return _error(
            "knowledge.invalid-transition",
            f"transition {current_status}→draft is not allowed",
            remedy="Use draft→active (confirmed) or →archived transitions",
        )
    if target_status == "active":
        if not confirm:
            return _error(
                "knowledge.confirm-required",
                "activating a knowledge entry requires confirm=true after user approval",
                remedy="Ask the user, then retry with confirm=true",
            )
        approver_text = str(approver or "").strip()
        if not approver_text:
            return _error("knowledge.invalid", "approver is required to activate a knowledge entry")
    now = utc_now()
    meta = dict(existing.get("raw") or {})
    meta.update(
        {
            "id": entry_id,
            "title": existing.get("title"),
            "kind": existing.get("kind"),
            "status": target_status,
            "tags": list(existing.get("tags") or []),
            "paths": list(existing.get("paths") or []),
        }
    )
    if existing.get("source"):
        meta["source"] = existing.get("source")
    if existing.get("created_at"):
        meta["created_at"] = existing.get("created_at")
    meta["updated_at"] = now
    if target_status == "active":
        meta["approved_by"] = str(approver or "").strip()
        meta["approved_at"] = now
        reference_text = str(reference or "").strip()
        if reference_text:
            meta["approval_reference"] = reference_text
        meta.pop("archived_by", None)
        meta.pop("archived_at", None)
    else:
        meta["archived_by"] = actor_text
        meta["archived_at"] = now
    try:
        _atomic_write(ensured, _render_entry(meta, str(existing.get("body") or "")))
    except OSError as exc:
        return _error("knowledge.invalid", f"cannot write knowledge entry: {exc}")
    updated = dict(existing)
    updated.update(
        {
            "status": target_status,
            "updated_at": now,
            "approved_by": meta.get("approved_by", existing.get("approved_by")),
            "approved_at": meta.get("approved_at", existing.get("approved_at")),
            "archived_by": meta.get("archived_by"),
            "archived_at": meta.get("archived_at"),
        }
    )
    return _ok(entry=_public(updated), path=_entry_file("project", entry_id))


def _change_dir(root: Path, change_id: str) -> Path | None:
    value = str(change_id or "").strip()
    if not value or "/" in value or "\\" in value or ".." in value:
        return None
    path = root / "openspec" / "changes" / value
    return path if path.is_dir() else None


def preflight_knowledge(
    root: Path | str,
    change_id: str,
    *,
    keywords: list[str] | tuple[str, ...] = (),
    paths: list[str] | tuple[str, ...] = (),
    kinds: list[str] | tuple[str, ...] = (),
    scope: str = "",
    limit: int = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """Retrieve advisory knowledge for a change and record knowledge-preflight.json."""
    root = Path(root)
    change = _change_dir(root, change_id)
    if change is None:
        return _error("knowledge.change-missing", f"change not found: {change_id}")
    retrieved = search_knowledge(
        root,
        keywords=keywords,
        paths=paths,
        kinds=kinds,
        scope=scope,
        limit=limit,
    )
    if not retrieved.get("ok"):
        return retrieved
    matched = retrieved["entries"]
    payload = {
        "schema_version": 1,
        "kind": "knowledge-preflight",
        "authority": AUTHORITY,
        "change_id": str(change_id),
        "at": utc_now(),
        "query": retrieved["query"],
        "matched_ids": [f"{item.get('scope')}:{item.get('id')}" for item in matched],
        "matched": matched,
        "no_match": retrieved["no_match"],
    }
    relative = PREFLIGHT_REL.format(change_id=str(change_id))
    target = root / relative
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError as exc:
        return _error("knowledge.invalid", f"cannot write knowledge preflight record: {exc}")
    return _ok(
        path=relative,
        record=payload,
        entries=matched,
        count=len(matched),
        no_match=retrieved["no_match"],
        diagnostics=retrieved.get("diagnostics") or [],
    )


__all__ = [
    "AUTHORITY",
    "DEFAULT_LIMIT",
    "GLOBAL_KNOWLEDGE_DIR",
    "KINDS",
    "KNOWLEDGE_REL",
    "MAX_BODY_BYTES",
    "MAX_EXCERPT",
    "MAX_FILE_BYTES",
    "MAX_LIMIT",
    "PREFLIGHT_REL",
    "STATUSES",
    "add_knowledge",
    "get_knowledge",
    "list_knowledge",
    "preflight_knowledge",
    "save_knowledge",
    "search_knowledge",
    "set_knowledge_status",
]
