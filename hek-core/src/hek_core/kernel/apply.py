"""Generic Plan → Apply → Receipt executor with snapshot binding, backup and rollback."""

from __future__ import annotations

import hashlib
import os
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from ..adapters.storage.jsonio import write_json
from ..contracts import ensure_valid
from .backup import create_backup
from .operation import Action, Plan, operation_lock, plan_id as compute_plan_id, snapshot
from .paths import PathSafetyError, ensure_safe_target, is_path_link
from .versioning import utc_now

ProgressCallback = Callable[[dict[str, Any]], None]
CancelCheck = Callable[[], bool]


class PlanChangedError(RuntimeError):
    code = "plan.changed"


class PlanBlockedError(RuntimeError):
    code = "plan.blocked"


@dataclass
class ApplyOutcome:
    status: str
    operation: str
    plan_id: str | None
    receipt: dict[str, Any] | None = None
    errors: list[str] = field(default_factory=list)
    error_code: str | None = None
    exit_code: int = 0
    rolled_back: bool = False
    backup_id: str | None = None

    @property
    def ok(self) -> bool:
        return self.status in ("ok", "preview")

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "operation": self.operation,
            "plan_id": self.plan_id,
            "receipt": self.receipt,
            "errors": self.errors,
            "error_code": self.error_code,
            "exit_code": self.exit_code,
            "rolled_back": self.rolled_back,
            "backup_id": self.backup_id,
        }


def action_targets(actions: list[Action]) -> dict[str, bool]:
    """Targets bound to plan_id. Moves bind both source and destination."""
    targets: dict[str, bool] = {}
    for action in actions:
        if action.kind == "preserve":
            continue
        if action.target:
            targets[action.target] = False
        if action.kind in ("move", "rename") and action.from_target:
            targets[action.from_target] = False
    return targets


def bind_plan(plan: Plan | dict[str, Any], root: Path, *, targets: dict[str, bool] | None = None) -> str:
    """Assign a plan_id digest bound to plan content and current target snapshots."""
    data = plan.to_dict() if isinstance(plan, Plan) else dict(plan)
    data["plan_id"] = None
    bound = targets if targets is not None else action_targets([Action.from_dict(item) for item in data.get("actions", [])])
    digest = compute_plan_id(root, data, targets=bound)
    if isinstance(plan, Plan):
        plan.plan_id = digest
    return digest


def verify_plan_id(root: Path, plan_data: dict[str, Any], expected: str | None, *, targets: dict[str, bool] | None = None) -> bool:
    if not expected:
        return False
    data = dict(plan_data)
    data["plan_id"] = None
    bound = targets if targets is not None else action_targets([Action.from_dict(item) for item in data.get("actions", [])])
    actual = compute_plan_id(root, data, targets=bound)
    return actual == expected


def _read_snapshot(path: Path) -> tuple[str, Any]:
    if is_path_link(path):
        return "symlink", os.readlink(path)
    if path.is_file():
        return "file", path.read_bytes()
    if path.is_dir():
        entries: dict[str, tuple[str, Any]] = {}
        for item in sorted(path.rglob("*")):
            relative = item.relative_to(path).as_posix()
            entries[relative] = _read_snapshot(item)
        return "dir", entries
    return "absent", None


def _write_bytes_atomic(path: Path, payload: bytes) -> None:
    import tempfile

    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile("wb", dir=path.parent, prefix=f"{path.name}.", suffix=".tmp", delete=False)
    temporary = Path(handle.name)
    try:
        with handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _restore_snapshot(path: Path, kind: str, payload: Any) -> None:
    if kind == "absent":
        if path.is_dir() and not is_path_link(path):
            shutil.rmtree(path)
        elif path.exists() or is_path_link(path):
            path.unlink()
        return
    if path.is_dir() and not is_path_link(path):
        shutil.rmtree(path)
    elif path.exists() or is_path_link(path):
        path.unlink()
    if kind == "symlink":
        path.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(payload, path)
    elif kind == "file":
        _write_bytes_atomic(path, payload)
    elif kind == "dir":
        path.mkdir(parents=True, exist_ok=True)
        for relative, (child_kind, child_payload) in payload.items():
            _restore_snapshot(path / relative, child_kind, child_payload)


def _action_content(action: Action, root: Path) -> bytes:
    if action.content is not None:
        return action.content.encode("utf-8")
    if action.source:
        source = Path(action.source)
        if not source.is_absolute():
            source = root / action.source
        if not source.is_file() or is_path_link(source):
            raise FileNotFoundError(f"action source not found: {action.source}")
        return source.read_bytes()
    raise ValueError(f"action {action.kind} on {action.target} has no content or source")


def _execute_action(action: Action, root: Path) -> None:
    kind = action.kind
    if kind == "preserve":
        return
    if kind in ("mkdir", "ensure-dir"):
        ensure_safe_target(root, root / action.target).mkdir(parents=True, exist_ok=True)
        return
    if kind in ("create", "write", "sync", "update"):
        target = ensure_safe_target(root, root / action.target)
        payload = _action_content(action, root)
        if target.exists() and target.is_dir():
            raise IsADirectoryError(str(target))
        _write_bytes_atomic(target, payload)
        if action.executable:
            try:
                os.chmod(target, 0o755)
            except OSError:
                pass
        return
    if kind in ("delete", "remove"):
        target = ensure_safe_target(root, root / action.target)
        if target.is_dir() and not is_path_link(target):
            shutil.rmtree(target)
        elif target.exists() or is_path_link(target):
            target.unlink()
        return
    if kind in ("move", "rename"):
        if not action.from_target:
            raise ValueError(f"move action for {action.target} requires from_target")
        source = ensure_safe_target(root, root / action.from_target)
        target = ensure_safe_target(root, root / action.target)
        if not source.exists():
            raise FileNotFoundError(str(source))
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            if target.is_dir() and not is_path_link(target):
                shutil.rmtree(target)
            else:
                target.unlink()
        shutil.move(str(source), str(target))
        return
    if kind == "copy":
        if not action.source:
            raise ValueError(f"copy action for {action.target} requires source")
        source = Path(action.source)
        if not source.is_absolute():
            source = root / action.source
        target = ensure_safe_target(root, root / action.target)
        if not source.exists() or is_path_link(source):
            raise FileNotFoundError(str(source))
        if source.is_dir():
            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(source, target)
        else:
            _write_bytes_atomic(target, source.read_bytes())
        return
    raise ValueError(f"unsupported action kind: {kind}")


def _prepare_action_target(action: Action, root: Path) -> tuple[str, Any]:
    path = root / action.target
    if not path.parent.exists():
        # still safe to snapshot as absent; validate path components that exist
        ensure_safe_target(root, path)
    ensure_safe_target(root, path)
    return _read_snapshot(path)


def _write_receipt(root: Path, receipt: dict[str, Any], operation: str) -> Path:
    state_dir = root / ".hek" / "state" / "receipts"
    state_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    safe = "".join(char if char.isalnum() or char in "-_" else "-" for char in operation)[:48] or "operation"
    path = state_dir / f"{stamp}-{safe}.json"
    write_json(path, receipt)
    return path


def apply_plan(
    root: Path,
    plan: Plan | dict[str, Any],
    *,
    operation: str | None = None,
    expected_plan_id: str | None = None,
    backup: bool = True,
    backup_keep: int = 5,
    on_progress: ProgressCallback | None = None,
    cancel_check: CancelCheck | None = None,
    write_receipt: bool = True,
) -> ApplyOutcome:
    """Apply a bound plan atomically with rollback on failure.

    The plan's ``plan_id`` must match the current target snapshots; a stale plan
    returns ``status="plan-changed"`` (exit code 2). Any failure while applying
    restores all touched targets to their pre-apply state.
    """
    root = Path(root)
    plan_obj = plan if isinstance(plan, Plan) else Plan.from_dict(plan)
    plan_data = plan_obj.to_dict()
    op_name = operation or plan_obj.status or "operation"
    if "$" in op_name:
        op_name = "operation"
    ensure_valid("plan.v1", plan_data)
    if plan_obj.blocked or plan_data.get("status") == "blocked":
        return ApplyOutcome(
            status="blocked",
            operation=op_name,
            plan_id=plan_obj.plan_id,
            errors=list(plan_obj.errors) or ["plan is blocked"],
            error_code="operation.blocked",
            exit_code=2,
        )
    requested_id = expected_plan_id or plan_obj.plan_id
    if not requested_id:
        return ApplyOutcome(
            status="plan-changed",
            operation=op_name,
            plan_id=None,
            errors=["plan_id is required"],
            error_code="plan.changed",
            exit_code=2,
        )
    try:
        with operation_lock(root):
            if not verify_plan_id(root, plan_data, requested_id):
                return ApplyOutcome(
                    status="plan-changed",
                    operation=op_name,
                    plan_id=requested_id,
                    errors=["target files changed after plan preview; regenerate the plan"],
                    error_code="plan.changed",
                    exit_code=2,
                )
            targets = action_targets(plan_obj.actions)
            backup_manifest: dict[str, Any] | None = None
            if backup and targets:
                try:
                    backup_manifest = create_backup(
                        root,
                        list(targets.keys()),
                        operation=op_name,
                        plan_id=requested_id,
                        keep=backup_keep,
                    )
                except (OSError, PathSafetyError) as exc:
                    return ApplyOutcome(
                        status="error",
                        operation=op_name,
                        plan_id=requested_id,
                        errors=[f"backup failed: {exc}"],
                        error_code="operation.error",
                        exit_code=2,
                    )
            snapshots: dict[str, tuple[str, Any]] = {}
            for relative in targets:
                try:
                    snapshots[relative] = _prepare_action_target(Action(kind="noop", target=relative), root)
                except PathSafetyError as exc:
                    return ApplyOutcome(
                        status="blocked",
                        operation=op_name,
                        plan_id=requested_id,
                        errors=[str(exc)],
                        error_code="operation.error",
                        exit_code=2,
                        backup_id=backup_manifest["id"] if backup_manifest else None,
                    )
            results: list[dict[str, Any]] = []
            completed: list[Action] = []
            total = len(plan_obj.actions)
            error: str | None = None
            error_code: str | None = None
            cancelled = False
            try:
                for index, action in enumerate(plan_obj.actions, start=1):
                    if cancel_check is not None and cancel_check():
                        cancelled = True
                        error = "operation cancelled"
                        error_code = "operation.cancelled"
                        break
                    _execute_action(action, root)
                    completed.append(action)
                    result = {"kind": action.kind, "target": action.target, "status": "ok"}
                    results.append(result)
                    if on_progress is not None:
                        on_progress(
                            {
                                "step": index,
                                "total": total,
                                "target": action.target,
                                "result": "ok",
                                "status": "running",
                            }
                        )
            except Exception as exc:  # noqa: BLE001 - transactional boundary
                error = str(exc)
                error_code = "operation.error"
            if error is not None:
                rolled_back = False
                rollback_errors: list[str] = []
                # Roll back every target that could have been touched, in reverse.
                restore_targets = list(dict.fromkeys(list(snapshots.keys()) + [a.target for a in completed]))
                for relative in reversed(restore_targets):
                    kind, payload = snapshots.get(relative, ("absent", None))
                    try:
                        path = ensure_safe_target(root, root / relative)
                        _restore_snapshot(path, kind, payload)
                    except Exception as exc:  # noqa: BLE001 - keep trying remaining
                        rollback_errors.append(f"{relative}: {exc}")
                rolled_back = not rollback_errors
                status = "cancelled" if cancelled else "error"
                exit_code = 130 if cancelled else 2
                receipt = {
                    "schema_version": 1,
                    "operation": op_name,
                    "status": "rolled_back" if rolled_back else "rollback_failed",
                    "project_root": str(root),
                    "plan_id": requested_id,
                    "results": results,
                    "errors": [error, *rollback_errors],
                    "generated_at": utc_now(),
                }
                receipt["backup_id"] = backup_manifest["id"] if backup_manifest else None
                receipt["rolled_back"] = rolled_back
                if write_receipt:
                    try:
                        _write_receipt(root, receipt, op_name)
                    except OSError:
                        pass
                return ApplyOutcome(
                    status=status,
                    operation=op_name,
                    plan_id=requested_id,
                    receipt=receipt,
                    errors=[error, *rollback_errors],
                    error_code=error_code,
                    exit_code=exit_code,
                    rolled_back=rolled_back,
                    backup_id=backup_manifest["id"] if backup_manifest else None,
                )
            receipt = {
                "schema_version": 1,
                "operation": op_name,
                "status": "applied",
                "project_root": str(root),
                "plan_id": requested_id,
                "results": results,
                "errors": [],
                "generated_at": utc_now(),
            }
            receipt["backup_id"] = backup_manifest["id"] if backup_manifest else None
            if write_receipt:
                try:
                    receipt_path = _write_receipt(root, receipt, op_name)
                    receipt["receipt_path"] = str(receipt_path.relative_to(root).as_posix())
                except OSError as exc:
                    return ApplyOutcome(
                        status="error",
                        operation=op_name,
                        plan_id=requested_id,
                        receipt=receipt,
                        errors=[f"failed to write receipt: {exc}"],
                        error_code="operation.error",
                        exit_code=2,
                        rolled_back=False,
                        backup_id=backup_manifest["id"] if backup_manifest else None,
                    )
            ensure_valid("receipt.v1", {k: v for k, v in receipt.items() if k not in ("backup_id", "rolled_back", "receipt_path")})
            return ApplyOutcome(
                status="ok",
                operation=op_name,
                plan_id=requested_id,
                receipt=receipt,
                exit_code=0,
                backup_id=backup_manifest["id"] if backup_manifest else None,
            )
    except OSError as exc:
        message = str(exc)
        conflict = "another HEK write" in message
        return ApplyOutcome(
            status="conflict" if conflict else "error",
            operation=op_name,
            plan_id=requested_id,
            errors=[message],
            error_code="operation.conflict" if conflict else "operation.error",
            exit_code=2,
        )
