"""Component tests for the approval configuration form dialog."""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover - CI without Qt
    QApplication = None  # type: ignore[assignment]

from hek_desktop.components.approval_config_dialog import ApprovalConfigDialog
from hek_desktop.components.approval_config_form import APPROVER_SCOPES
from hek_desktop.i18n import set_language


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class ApprovalConfigDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        set_language("en")

    def tearDown(self) -> None:
        set_language("en")

    @staticmethod
    def _config() -> dict:
        return {
            "schema_version": 1,
            "approval_mode": "single",
            "approvers": [
                {
                    "id": "alice",
                    "name": "Alice Zhang",
                    "email": "alice@example.com",
                    "roles": ["tech-lead", "architect"],
                    "scopes": ["design", "coordinator"],
                    "enabled": True,
                    "note": "keep-me",
                }
            ],
            "policy": {
                "design": {
                    "required_roles": ["tech-lead"],
                    "min_approvals": 1,
                    "allow_self_approval": False,
                }
            },
        }

    def _dialog(self, config: dict | None = None) -> ApprovalConfigDialog:
        dialog = ApprovalConfigDialog(None, project_name="demo")
        self.addCleanup(dialog.deleteLater)
        dialog.set_loaded(
            {
                "status": "ok",
                "config": config if config is not None else self._config(),
                "raw": "schema_version: 1\napproval_mode: single\napprovers: []\n",
                "missing": False,
                "valid": True,
                "errors": [],
                "digest": "sha256:old",
                "path": ".hek/project/approval.yaml",
            }
        )
        return dialog

    def test_form_populates_edits_adds_removes_and_retranslates(self) -> None:
        dialog = self._dialog()
        self.assertEqual(dialog.source_mode, "form")
        self.assertFalse(dialog.form_section.isHidden())
        self.assertTrue(dialog.raw_section.isHidden())
        form = dialog.approvers_form
        self.assertEqual(len(form.cards), 1)
        card = form.cards[0]
        self.assertEqual(card.title_label.text(), "Approver 1")
        self.assertTrue(card.enabled_check.isChecked())
        self.assertEqual(card.id_edit.text(), "alice")
        self.assertEqual(card.name_edit.text(), "Alice Zhang")
        self.assertEqual(card.email_edit.text(), "alice@example.com")
        self.assertEqual(card.roles_edit.text(), "tech-lead, architect")
        self.assertTrue(card.scope_checks["design"].isChecked())
        self.assertTrue(card.scope_checks["coordinator"].isChecked())
        self.assertFalse(card.scope_checks["production"].isChecked())
        self.assertFalse(form.scroll.isHidden())
        self.assertTrue(form.empty_label.isHidden())

        edited: list[dict] = []
        dialog.config_edited.connect(lambda config: edited.append(dict(config)))
        card.name_edit.setText("Alice Chen")
        card.roles_edit.setText("tech-lead，architect")
        card.scope_checks["coordinator"].setChecked(False)
        card.scope_checks["production"].setChecked(True)
        card.enabled_check.setChecked(False)
        self.assertTrue(edited)
        latest = edited[-1]
        self.assertEqual(latest["approvers"][0]["name"], "Alice Chen")
        self.assertEqual(latest["approvers"][0]["roles"], ["tech-lead", "architect"])
        self.assertEqual(latest["approvers"][0]["scopes"], ["design", "production"])
        self.assertFalse(latest["approvers"][0]["enabled"])
        self.assertEqual(latest["approvers"][0]["note"], "keep-me")
        self.assertEqual(latest["policy"], self._config()["policy"])

        # Approval mode changes are part of the same draft config.
        dialog.mode_combo.setCurrentIndex(dialog.mode_combo.findData("team"))
        self.assertEqual(edited[-1]["approval_mode"], "team")

        # Add a new approver card with default scopes, fill it, then remove it.
        dialog.add_approver_button.click()
        self.assertEqual(len(form.cards), 2)
        second = form.cards[1]
        self.assertEqual(second.title_label.text(), "Approver 2")
        self.assertEqual(
            [name for name in APPROVER_SCOPES if second.scope_checks[name].isChecked()],
            list(APPROVER_SCOPES),
        )
        second.id_edit.setText("bob")
        second.name_edit.setText("Bob Li")
        second.email_edit.setText("bob@example.com")
        second.roles_edit.setText("security-lead")
        second.scope_checks["design"].setChecked(False)
        second.scope_checks["coordinator"].setChecked(False)
        second.scope_checks["gate_config"].setChecked(False)
        self.assertEqual(edited[-1]["approvers"][1]["id"], "bob")
        self.assertEqual(
            edited[-1]["approvers"][1]["scopes"], ["fitness_change", "production"]
        )
        second.remove_button.click()
        self.assertEqual(len(form.cards), 1)
        self.assertEqual(edited[-1]["approvers"][0]["id"], "alice")

        # Both languages are supported for fields, scope labels and actions.
        set_language("zh-CN")
        zh_card = form.cards[0]
        self.assertEqual(zh_card.title_label.text(), "审批人 1")
        self.assertEqual(zh_card.enabled_check.text(), "启用")
        self.assertEqual(zh_card.id_label.text(), "ID")
        self.assertEqual(zh_card.name_label.text(), "姓名")
        self.assertEqual(zh_card.email_label.text(), "邮箱")
        self.assertEqual(zh_card.roles_label.text(), "角色")
        self.assertEqual(zh_card.scopes_label.text(), "范围")
        self.assertEqual(zh_card.scope_checks["design"].text(), "设计")
        self.assertEqual(zh_card.scope_checks["gate_config"].text(), "门禁配置")
        self.assertEqual(zh_card.remove_button.text(), "删除")
        self.assertEqual(dialog.mode_label.text(), "审批模式")
        self.assertEqual(dialog.mode_combo.itemText(0), "单人审批")
        self.assertEqual(dialog.mode_combo.itemText(1), "团队审批（预留）")
        self.assertEqual(dialog.mode_combo.currentData(), "team")
        self.assertEqual(dialog.approvers_title_label.text(), "审批人")
        self.assertEqual(dialog.add_approver_button.text(), "添加审批人")
        self.assertIn("角色", dialog.approvers_hint_label.text())
        self.assertIn("YAML", dialog.raw_hint_label.text())

        # Remove the last card -> localized empty-state hint.
        zh_card.remove_button.click()
        self.assertEqual(len(form.cards), 0)
        self.assertFalse(form.empty_label.isHidden())
        self.assertEqual(
            form.empty_label.text(), "尚未配置审批人，请至少添加一位审批人。"
        )

    def test_invalid_raw_config_uses_yaml_fallback_with_localized_hint(self) -> None:
        dialog = ApprovalConfigDialog(None, project_name="demo")
        self.addCleanup(dialog.deleteLater)
        raw = "schema_version: 99\n"
        dialog.set_loaded(
            {
                "status": "invalid",
                "config": None,
                "raw": raw,
                "missing": False,
                "valid": False,
                "errors": ["unsupported approval.yaml schema_version: 99"],
                "digest": None,
            }
        )
        self.assertEqual(dialog.source_mode, "raw")
        self.assertTrue(dialog.form_section.isHidden())
        self.assertFalse(dialog.raw_section.isHidden())
        self.assertEqual(dialog.current_text(), raw)
        self.assertEqual(dialog.editor_label.text(), ".hek/project/approval.yaml")
        self.assertIn("unsupported approval.yaml schema_version", dialog.current_label.text())
        self.assertIn("cannot be shown as a form", dialog.raw_hint_label.text())
        set_language("zh-CN")
        self.assertIn("无法以表单显示", dialog.raw_hint_label.text())
        self.assertEqual(dialog.current_text(), raw)

    def test_missing_config_shows_missing_status_and_empty_form(self) -> None:
        dialog = ApprovalConfigDialog(None, project_name="demo")
        self.addCleanup(dialog.deleteLater)
        dialog.set_loaded(
            {
                "status": "ok",
                "config": {
                    "schema_version": 1,
                    "approval_mode": "single",
                    "approvers": [],
                    "policy": {},
                },
                "raw": "schema_version: 1\napproval_mode: single\napprovers: []\n",
                "missing": True,
                "valid": False,
                "errors": ["$.approvers: must have at least 1 items"],
                "digest": "sha256:default",
            }
        )
        self.assertEqual(dialog.source_mode, "form")
        self.assertEqual(
            dialog.current_label.text(), "Not configured — default configuration shown"
        )
        self.assertEqual(len(dialog.approvers_form.cards), 0)
        self.assertFalse(dialog.approvers_form.empty_label.isHidden())
        self.assertTrue(dialog.add_approver_button.isEnabled())

    def test_form_omits_blank_email_and_preserves_extra_fields(self) -> None:
        config = self._config()
        del config["approvers"][0]["email"]
        dialog = self._dialog(config)
        edited: list[dict] = []
        dialog.config_edited.connect(lambda value: edited.append(dict(value)))
        card = dialog.approvers_form.cards[0]
        self.assertEqual(card.email_edit.text(), "")
        card.name_edit.setText("Alice Zhang-Li")
        self.assertTrue(edited)
        approver = edited[-1]["approvers"][0]
        self.assertEqual(approver["name"], "Alice Zhang-Li")
        self.assertNotIn("email", approver)
        self.assertEqual(approver["roles"], ["tech-lead", "architect"])
        self.assertEqual(approver["scopes"], ["design", "coordinator"])
        self.assertTrue(approver["enabled"])
        self.assertEqual(approver["note"], "keep-me")

    def test_config_with_unknown_scope_falls_back_to_yaml(self) -> None:
        config = self._config()
        config["approvers"][0]["scopes"] = ["unknown-scope"]
        dialog = self._dialog(config)
        self.assertEqual(dialog.source_mode, "raw")
        self.assertTrue(dialog.form_section.isHidden())
        self.assertFalse(dialog.raw_section.isHidden())


if __name__ == "__main__":
    unittest.main()
