"""Structured operation log and redacted support bundle export."""

from __future__ import annotations

import json
import os
import platform
import zipfile
from pathlib import Path
from typing import Any

from .. import API_SCHEMA_VERSION, KIT_VERSION, __version__
from ..adapters.environment import probe_environment
from ..adapters.storage.jsonio import read_json
from ..config import assets_root
from ..contracts import available_schemas, load_diagnostic_catalog
from ..kernel.redact import redact_text, redact_value
from ..kernel.versioning import source_fingerprint, utc_now

OPLOG_REL = ".hek/state/operation.log"


def _redact_paths(text: str, root: Path | None = None) -> str:
    result = redact_text(text)
    home = str(Path.home())
    if home and home != "/":
        result = result.replace(home, "~")
    if root is not None:
        try:
            result = result.replace(str(Path(root).resolve()), "<project>")
        except OSError:
            pass
    return result


def record_operation(
    root: Path | str | None,
    *,
    operation: str,
    request_id: Any = None,
    status: str = "ok",
    error_code: str | None = None,
    duration_ms: int = 0,
    results: list[dict[str, Any]] | None = None,
    diagnostics: list[dict[str, Any]] | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Append a structured, redacted operation event to the per-repo operation log."""
    entry: dict[str, Any] = {
        "schema_version": 1,
        "at": utc_now(),
        "operation": operation,
        "request_id": request_id,
        "status": status,
        "error_code": error_code,
        "duration_ms": int(duration_ms),
        "results": redact_value(results or []),
        "diagnostic_codes": sorted({str(item.get("code")) for item in diagnostics or [] if isinstance(item, dict) and item.get("code")}),
    }
    if extra:
        entry["extra"] = redact_value(extra)
    if root is not None:
        try:
            path = Path(root) / OPLOG_REL
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            pass
    return entry


def read_operations(root: Path | str, *, limit: int = 100) -> list[dict[str, Any]]:
    path = Path(root) / OPLOG_REL
    if not path.is_file():
        return []
    entries: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for line in lines[-limit:]:
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            entries.append(payload)
    return entries


def _safe_receipts(root: Path, limit: int = 20) -> list[dict[str, Any]]:
    directory = root / ".hek" / "state" / "receipts"
    if not directory.is_dir():
        return []
    files = sorted(directory.glob("*.json"))[-limit:]
    items: list[dict[str, Any]] = []
    for path in files:
        try:
            payload = read_json(path)
        except (OSError, ValueError):
            continue
        items.append({"file": path.name, "receipt": redact_value(payload)})
    return items


def export_support_bundle(root: Path | str, output_path: Path | str | None = None) -> dict[str, Any]:
    """Export a redacted support bundle zip (no secrets/tokens/production data)."""
    root = Path(root)
    if output_path is None:
        stamp = __import__("datetime").datetime.now(__import__("datetime").timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        output = root / ".hek" / "state" / "support" / f"hek-support-{stamp}.zip"
    else:
        output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    environment = redact_value(probe_environment())
    for section in ("python", "git", "node", "openspec", "core"):
        item = environment.get(section)
        if isinstance(item, dict):
            for key in ("executable", "path", "assets_root"):
                if isinstance(item.get(key), str):
                    item[key] = _redact_paths(item[key], root)
    manifest = {
        "schema_version": 1,
        "generated_at": utc_now(),
        "app_version": __version__,
        "kit_version": KIT_VERSION,
        "api_schema_version": API_SCHEMA_VERSION,
        "platform": platform.system(),
        "python_version": platform.python_version(),
        "assets_fingerprint": source_fingerprint(assets_root()),
        "schemas": available_schemas(),
        "diagnostic_codes": sorted(load_diagnostic_catalog()),
        "environment": environment,
        "redaction": "secrets/tokens/passwords and home/project absolute paths are redacted",
    }
    operations = read_operations(root, limit=200)
    receipts = _safe_receipts(root)
    contents: dict[str, str] = {
        "manifest.json": json.dumps(manifest, ensure_ascii=False, indent=2),
        "operations.json": json.dumps(operations, ensure_ascii=False, indent=2),
        "receipts.json": json.dumps(receipts, ensure_ascii=False, indent=2),
        "diagnostics.yaml": _redact_paths((Path(__file__).resolve().parents[1] / "contracts" / "diagnostics.yaml").read_text(encoding="utf-8"), root),
    }
    latest_report = root / ".hek" / "state" / "gates" / "latest-review.json"
    if latest_report.is_file():
        try:
            contents["gates-latest-review.json"] = json.dumps(redact_value(read_json(latest_report)), ensure_ascii=False, indent=2)
        except (OSError, ValueError):
            pass
    approval_audit = root / ".hek" / "state" / "approvals" / "audit.jsonl"
    if approval_audit.is_file():
        contents["approval-audit.jsonl"] = _redact_paths(approval_audit.read_text(encoding="utf-8"), root)
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, text in contents.items():
            archive.writestr(name, _redact_paths(text, root))
    return {"path": str(output), "contents": sorted(contents), "manifest": manifest}


__all__ = ["OPLOG_REL", "export_support_bundle", "read_operations", "record_operation"]
