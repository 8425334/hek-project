"""发送按钮在运行中就地切换为停止按钮。"""
from __future__ import annotations

import unittest

from PySide6.QtWidgets import QApplication

from hek_desktop.components.lifecycle import AgentDock


class AgentDockSendStopTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def test_send_button_switches_to_stop_while_busy(self) -> None:
        dock = AgentDock()
        dock.resize(420, 320)
        dock.show()
        QApplication.processEvents()

        # 头部不再保留独立的停止按钮。
        self.assertFalse(hasattr(dock, "stop_button"))

        sent: list[str] = []
        stopped: list[int] = []
        dock.send_requested.connect(sent.append)
        dock.stop_requested.connect(lambda: stopped.append(1))

        self.assertEqual(dock.send_button.text(), "send")
        self.assertEqual(dock.send_button.property("action"), "send")
        self.assertFalse(dock.send_button.isEnabled())

        dock.input_field.setPlainText("check gates")
        QApplication.processEvents()
        self.assertTrue(dock.send_button.isEnabled())

        dock.set_busy(True)
        QApplication.processEvents()
        self.assertEqual(dock.send_button.text(), "stop")
        self.assertEqual(dock.send_button.property("action"), "stop")
        # 运行中按钮必须可点，用于停止当前会话。
        self.assertTrue(dock.send_button.isEnabled())
        # 运行中仍可调整权限范围，供后续工具请求立即生效。
        self.assertTrue(dock.permission_combo.isEnabled())
        changed: list[str] = []
        dock.permission_mode_changed.connect(changed.append)
        dock.set_permission_mode("deny-all")
        QApplication.processEvents()
        self.assertEqual(changed, ["deny-all"])
        self.assertEqual(dock.permission_mode, "deny-all")
        self.assertTrue(dock.permission_combo.isEnabled())

        dock.send_button.click()
        QApplication.processEvents()
        self.assertEqual(stopped, [1])
        self.assertEqual(sent, [])

        dock.set_busy(False)
        QApplication.processEvents()
        self.assertEqual(dock.send_button.text(), "send")
        self.assertEqual(dock.send_button.property("action"), "send")
        self.assertTrue(dock.send_button.isEnabled())
        dock.close()


if __name__ == "__main__":
    unittest.main()
