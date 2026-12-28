from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.support import isolated_env

from hek_core.adapters.storage import read_json, write_json
from hek_core.kernel.apply import apply_plan, bind_plan
from hek_core.kernel.backup import create_backup, list_backups, restore_backup
from hek_core.kernel.operation import Action, Plan, operation_lock, plan_id
from hek_core.kernel.plan_store import apply_stored_plan, save_plan


class OperationTests(unittest.TestCase):
    def test_plan_serializes_actions(self) -> None:
        plan = Plan(project_root="/tmp/p", actions=[Action("sync", ".hek/VERSION", "version", content="2.0.0\n")])
        data = plan.to_dict()
        self.assertEqual(data["schema_version"], 1)
        self.assertEqual(data["actions"][0]["kind"], "sync")
        self.assertEqual(data["actions"][0]["content"], "2.0.0\n")
        self.assertEqual(Plan.from_dict(data).actions[0].content, "2.0.0\n")

    def test_plan_id_is_bound_to_target_content(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "file.txt"
            target.write_text("one", encoding="utf-8")
            targets = {"file.txt": False}
            first = plan_id(root, {"status": "preview"}, targets=targets)
            self.assertEqual(first, plan_id(root, {"status": "preview"}, targets=targets))
            target.write_text("two", encoding="utf-8")
            second = plan_id(root, {"status": "preview"}, targets=targets)
            self.assertNotEqual(first, second)

    def test_write_json_is_atomic_and_readable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state" / "record.json"
            write_json(path, {"ok": True, "value": "中文"})
            self.assertEqual(read_json(path), {"ok": True, "value": "中文"})

    def test_operation_lock_serialises(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with operation_lock(root):
                with self.assertRaises(OSError):
                    with operation_lock(root):
                        pass


class ApplyTests(unittest.TestCase):
    def _plan(self, root: Path, actions: list[Action]) -> Plan:
        plan = Plan(project_root=str(root), status="preview", actions=actions)
        plan.plan_id = bind_plan(plan, root)
        return plan

    def test_apply_creates_updates_and_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory)
            (root / "existing.txt").write_text("old", encoding="utf-8")
            plan = self._plan(
                root,
                [
                    Action("create", "new.txt", "create file", content="hello\n"),
                    Action("sync", "existing.txt", "update file", content="new\n"),
                ],
            )
            outcome = apply_plan(root, plan, operation="test.apply")
            self.assertEqual(outcome.status, "ok")
            self.assertEqual((root / "new.txt").read_text(encoding="utf-8"), "hello\n")
            self.assertEqual((root / "existing.txt").read_text(encoding="utf-8"), "new\n")
            receipt = outcome.receipt
            self.assertEqual(receipt["status"], "applied")
            self.assertEqual(len(receipt["results"]), 2)
            self.assertTrue((root / ".hek/state/receipts").is_dir())
            # Idempotent rerun is rejected as plan.changed (new.txt snapshot changed).
            rerun = apply_plan(root, plan, operation="test.apply")
            self.assertEqual(rerun.status, "plan-changed")
            self.assertEqual(rerun.exit_code, 2)
            self.assertEqual(rerun.error_code, "plan.changed")

    def test_target_change_after_preview_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory)
            (root / "a.txt").write_text("base", encoding="utf-8")
            plan = self._plan(root, [Action("sync", "a.txt", "update", content="planned")])
            (root / "a.txt").write_text("drifted", encoding="utf-8")
            outcome = apply_plan(root, plan)
            self.assertEqual(outcome.status, "plan-changed")
            self.assertEqual(outcome.exit_code, 2)
            self.assertEqual((root / "a.txt").read_text(encoding="utf-8"), "drifted")

    def test_midway_failure_rolls_back_all_targets(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory)
            (root / "a.txt").write_text("original-a", encoding="utf-8")
            (root / "move-src.txt").write_text("move-me", encoding="utf-8")
            plan = self._plan(
                root,
                [
                    Action("sync", "a.txt", "change a", content="changed-a"),
                    Action("create", "b.txt", "create b", content="new-b"),
                    Action("move", "moved/move-src.txt", "move", from_target="move-src.txt"),
                    Action("write", "c.txt", "will fail", content="c\n"),
                ],
            )
            real_execute = __import__("hek_core.kernel.apply", fromlist=["_execute_action"])._execute_action

            def failing(action: Action, root_path: Path) -> None:
                if action.target == "c.txt":
                    raise RuntimeError("simulated write failure")
                return real_execute(action, root_path)

            with patch("hek_core.kernel.apply._execute_action", side_effect=failing):
                outcome = apply_plan(root, plan, operation="test.rollback")
            self.assertEqual(outcome.status, "error")
            self.assertTrue(outcome.rolled_back)
            self.assertEqual(outcome.exit_code, 2)
            self.assertEqual((root / "a.txt").read_text(encoding="utf-8"), "original-a")
            self.assertFalse((root / "b.txt").exists())
            self.assertFalse((root / "moved/move-src.txt").exists())
            self.assertEqual((root / "move-src.txt").read_text(encoding="utf-8"), "move-me")
            self.assertFalse((root / "c.txt").exists())

    def test_cancel_rolls_back(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory)
            (root / "a.txt").write_text("one", encoding="utf-8")
            plan = self._plan(root, [Action("sync", "a.txt", "update", content="two"), Action("create", "b.txt", "create", content="b")])
            calls = {"n": 0}

            def cancel() -> bool:
                calls["n"] += 1
                return calls["n"] > 1

            outcome = apply_plan(root, plan, cancel_check=cancel)
            self.assertEqual(outcome.status, "cancelled")
            self.assertEqual(outcome.exit_code, 130)
            self.assertEqual((root / "a.txt").read_text(encoding="utf-8"), "one")
            self.assertFalse((root / "b.txt").exists())

    def test_backup_creation_restore_and_retention(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory)
            (root / "a.txt").write_text("v1", encoding="utf-8")
            first = create_backup(root, ["a.txt", "missing.txt"], operation="test")
            self.assertTrue(Path(first["path"]).is_dir())
            (root / "a.txt").write_text("v2", encoding="utf-8")
            (root / "missing.txt").write_text("created", encoding="utf-8")
            restored = restore_backup(root, first["id"])
            self.assertEqual((root / "a.txt").read_text(encoding="utf-8"), "v1")
            self.assertFalse((root / "missing.txt").exists())
            self.assertEqual(len(restored["results"]), 2)
            # Retention keeps only the most recent N backups.
            for index in range(7):
                create_backup(root, ["a.txt"], operation=f"op-{index}", keep=3)
            self.assertEqual(len(list_backups(root)), 3)

    def test_plan_store_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory)
            plan = self._plan(root, [Action("create", "x.txt", "create", content="x\n")])
            save_plan(root, plan, operation="store.apply")
            outcome = apply_stored_plan(root, plan.plan_id)
            self.assertEqual(outcome["status"], "ok")
            self.assertEqual((root / "x.txt").read_text(encoding="utf-8"), "x\n")
            missing = apply_stored_plan(root, "does-not-exist")
            self.assertEqual(missing["status"], "error")
            self.assertEqual(missing["error_code"], "operation.not-found")


if __name__ == "__main__":
    unittest.main()
