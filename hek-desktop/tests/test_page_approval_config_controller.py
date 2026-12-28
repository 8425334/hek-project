"""Page/controller tests for planning form-edited approval configuration."""

from __future__ import annotations

import copy
import os
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication, QWidget
except ImportError:  # pragma: no cover - CI without Qt
    QApplication = None  # type: ignore[assignment]

from hek_desktop.i18n import set_language
from hek_desktop.pages.approval_config_controller import ApprovalConfigController
from hek_desktop.services.approval_config_service import ApprovalConfigService


def _wait(predicate, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.005)
    QApplication.processEvents()
    return bool(predicate())


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class ApprovalConfigControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        set_language("en")

    def tearDown(self) -> None:
        set_language("en")

    def test_form_edits_serialize_to_yaml_and_plan_uses_fresh_text(self) -> None:
        root = Path("C:/example/approval-project")
        config = {
            "schema_version": 1,
            "approval_mode": "single",
            "approvers": [
                {
                    "id": "alice",
                    "name": "Alice Zhang",
                    "email": "alice@example.com",
                    "roles": ["tech-lead"],
                    "scopes": ["design"],
                    "enabled": True,
                }
            ],
            "policy": {"design": {"required_roles": ["tech-lead"]}},
        }

        class FakeCore:
            def __init__(self) -> None:
                self.plan_calls: list[tuple[str, str]] = []

            def get(self, _root):
                return {
                    "status": "ok",
                    "config": copy.deepcopy(config),
                    "raw": "schema_version: 1\napproval_mode: single\napprovers: []\n",
                    "missing": False,
                    "valid": True,
                    "errors": [],
                    "digest": "sha256:old",
                    "path": ".hek/project/approval.yaml",
                }

            def plan(self, project_root, yaml_text, *, reason="update approval configuration"):
                self.plan_calls.append((str(project_root), str(yaml_text)))
                return {
                    "status": "preview",
                    "unchanged": False,
                    "plan_id": "plan-approval-1",
                    "actions": [
                        {
                            "kind": "sync",
                            "target": ".hek/project/approval.yaml",
                            "reason": reason,
                        }
                    ],
                    "warnings": [],
                    "digest": "sha256:new",
                    "config": copy.deepcopy(config),
                }

        core = FakeCore()
        parent = QWidget()
        self.addCleanup(parent.deleteLater)
        controller = ApprovalConfigController(parent, ApprovalConfigService(core=core))
        self.addCleanup(controller.close)
        controller.open(str(root), "demo")
        dialog = controller.dialog
        self.assertIsNotNone(dialog)
        self.assertTrue(_wait(lambda: dialog.source_mode == "form"))
        self.assertTrue(dialog.plan_button.isEnabled())

        card = dialog.approvers_form.cards[0]
        card.id_edit.setText("bob")
        card.name_edit.setText("Bob Li")
        card.roles_edit.setText("architect, security-lead")
        card.scope_checks["production"].setChecked(True)
        self.assertTrue(
            _wait(lambda: "id: bob" in dialog.current_text() and "architect" in dialog.current_text())
        )
        self.assertIn("production", dialog.current_text())
        self.assertIn("schema_version: 1", dialog.current_text())

        dialog.plan_button.click()
        self.assertTrue(_wait(lambda: bool(core.plan_calls)))
        planned_root, planned_text = core.plan_calls[0]
        self.assertEqual(planned_root, str(root))
        self.assertIn("id: bob", planned_text)
        self.assertIn("security-lead", planned_text)
        self.assertIn("approval_mode: single", planned_text)
        self.assertTrue(_wait(lambda: dialog.preview_label.isVisible()))
        self.assertIn("Plan plan-approval-1", dialog.preview_label.text())
        self.assertTrue(dialog.apply_button.isEnabled())


if __name__ == "__main__":
    unittest.main()
