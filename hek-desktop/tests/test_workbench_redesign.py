"""Offscreen tests for the no-home-page, project-grouped workbench redesign."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover - CI without Qt
    QApplication = None  # type: ignore[assignment]
    Qt = None  # type: ignore[assignment]

from hek_desktop.services.conversation_store import (
    ConversationStore,
    WORKBENCH_KEY,
    conversation_key,
)
from hek_desktop.services.workspace_service import WorkspaceService

try:
    from hek_desktop.tests.test_gui_offscreen import FakePreflightService, _wait
except ImportError:  # pragma: no cover
    from tests.test_gui_offscreen import FakePreflightService, _wait


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class WorkbenchRedesignTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from hek_desktop.i18n import set_language
        from hek_desktop.theme import set_theme

        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        set_theme("light")
        self.addCleanup(set_theme, "light")
        set_language("en")
        self.addCleanup(set_language, "en")
        self.store_path = self.root / "workspaces.json"
        self.settings_path = self.root / "settings.ini"
        self.service = WorkspaceService(self.store_path)
        from PySide6.QtCore import QSettings

        self.settings = QSettings(str(self.settings_path), QSettings.Format.IniFormat)
        self.windows: list[object] = []

    def tearDown(self) -> None:
        from PySide6.QtCore import QCoreApplication, QEvent

        for window in self.windows:
            try:
                window.close()
                window.deleteLater()
            except RuntimeError:
                pass
        QCoreApplication.sendPostedEvents(None, int(QEvent.Type.DeferredDelete))
        QApplication.processEvents()

    def _window(self, conversation_store: ConversationStore | None = None):
        from PySide6.QtCore import QSettings
        from hek_desktop.windows.main_window import MainWindow

        store = conversation_store or ConversationStore(self.root / "conversations")
        window = MainWindow(
            workspace_service=self.service,
            settings=self.settings,
            conversation_store=store,
            preflight_service=FakePreflightService(),
        )
        window.show()
        self.windows.append(window)
        return window, store

    @staticmethod
    def _same(first: str, second: str) -> bool:
        return os.path.normcase(str(first or "")) == os.path.normcase(str(second or ""))

    def _project(self, name: str) -> Path:
        root = self.root / name
        (root / ".git").mkdir(parents=True)
        (root / ".hek").mkdir()
        (root / ".hek" / "VERSION").write_text("2.0.0", encoding="utf-8")
        return root.resolve()

    def test_opening_app_lands_directly_on_single_workbench_page(self) -> None:
        from hek_desktop.navigation import PageKey

        first = self._project("alpha")
        second = self._project("beta")
        ws_first = self.service.create_workspace("Alpha", str(first))
        self.service.create_workspace("Beta", str(second))
        from hek_desktop.windows.main_window import KEY_LAST_WORKSPACE

        self.settings.setValue(KEY_LAST_WORKSPACE, ws_first.workspace_id)
        self.settings.sync()

        window, _store = self._window()
        page = window.workspace_chat_page
        self.assertEqual(window.stack.count(), 1)
        self.assertIs(window.navigator.current, PageKey.WORKSPACE_CHAT)
        self.assertFalse(hasattr(window, "workspace_list_page"))
        self.assertNotIn("back", page.action_buttons)
        self.assertTrue(_wait(lambda: window.project_hub_controller.scope is not None))
        self.assertEqual(window.project_hub_controller.workspace_id, ws_first.workspace_id)
        # Multiple projects: user picks one in the chat composer.
        self.assertEqual(page.current_project_path(), "")
        self.assertEqual(page.project_combo.property("needsProject"), "true")
        self.assertEqual(
            [os.path.normcase(str(page.project_combo.itemData(i) or "")) for i in range(page.project_combo.count())],
            ["", os.path.normcase(str(first)), os.path.normcase(str(second)), "__browse__"],
        )

    def test_new_conversation_selects_working_project_in_chat_and_groups_history(self) -> None:
        first = self._project("alpha")
        second = self._project("beta")
        self.service.create_workspace("Alpha", str(first))
        self.service.create_workspace("Beta", str(second))
        window, store = self._window()
        hub = window.project_hub_controller
        page = window.workspace_chat_page
        self.assertTrue(_wait(lambda: hub.scope is not None))

        # Choose a project inside the chat composer.
        page.project_combo.setCurrentIndex(page.project_combo.findData(str(first)))
        self.assertTrue(
            _wait(lambda: self._same(hub.chat_controller.active_project_path(), str(first)))
        )
        self.assertEqual(
            [group["name"] for group in page.conversation_history.groups], ["Alpha"]
        )
        self.assertFalse(page.chat_dock._send_blocked)
        first_conv_id = page.current_conversation_id()

        # Clicking New conversation starts unassigned and requires a project.
        page.new_conversation_button.click()
        self.assertTrue(
            _wait(lambda: page.current_conversation_id() != first_conv_id)
        )
        self.assertEqual(page.current_project_path(), "")
        self.assertTrue(page.chat_dock._send_blocked)
        self.assertEqual(
            [group["name"] for group in page.conversation_history.groups],
            ["Alpha", "Unassigned"],
        )
        self.assertEqual(
            page.conversation_history.group_header(""),
            page.conversation_history.group_header(""),
        )
        self.assertIsNotNone(page.conversation_history.group_header(""))

        # Selecting the second project moves the new conversation into Beta.
        page.project_combo.setCurrentIndex(page.project_combo.findData(str(second)))
        self.assertTrue(
            _wait(lambda: self._same(hub.chat_controller.active_project_path(), str(second)))
        )
        self.assertEqual(
            [group["name"] for group in page.conversation_history.groups],
            ["Beta", "Alpha"],
        )
        persisted = store.load(WORKBENCH_KEY)
        new_record = next(
            item for item in persisted["conversations"] if item["id"] == page.current_conversation_id()
        )
        self.assertTrue(self._same(new_record["project_path"], str(second)))
        self.assertEqual(new_record["project_name"], "Beta")

        # Switching back to the first conversation restores Alpha context.
        alpha_row = next(
            index
            for index in range(page.conversation_list.count())
            if page.conversation_list.item(index).data(Qt.ItemDataRole.UserRole)
            == first_conv_id
        )
        page.conversation_list.setCurrentRow(alpha_row)
        self.assertTrue(_wait(lambda: page.current_conversation_id() == first_conv_id))
        self.assertTrue(self._same(hub.chat_controller.active_project_path(), str(first)))
        self.assertTrue(self._same(page.current_project_path(), str(first)))

    def test_group_headers_collapse_and_expand(self) -> None:
        root = self._project("alpha")
        self.service.create_workspace("Alpha", str(root))
        window, _store = self._window()
        hub = window.project_hub_controller
        page = window.workspace_chat_page
        self.assertTrue(_wait(lambda: hub.scope is not None))
        page.project_combo.setCurrentIndex(page.project_combo.findData(str(root)))
        self.assertTrue(
            _wait(lambda: self._same(hub.chat_controller.active_project_path(), str(root)))
        )
        key = os.path.normcase(os.path.normpath(str(root)))
        header = page.conversation_history.group_header(key)
        self.assertIsNotNone(header)
        assert header is not None
        self.assertEqual(page.conversation_list.count(), 2)

        from PySide6.QtTest import QTest

        QTest.mouseClick(header, Qt.MouseButton.LeftButton)
        self.assertEqual(page.conversation_list.count(), 1)
        QTest.mouseClick(header, Qt.MouseButton.LeftButton)
        self.assertEqual(page.conversation_list.count(), 2)

    def test_global_conversation_store_migrates_legacy_workspace_files(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            store = ConversationStore(base)
            key = conversation_key("ws-legacy")
            store.save(
                key,
                {
                    "version": 1,
                    "workspace_id": "ws-legacy",
                    "active_id": "conv-second",
                    "conversations": [
                        {"id": "conv-first", "title": "Old", "events": []},
                        {"id": "conv-second", "title": "Active", "events": []},
                    ],
                },
            )
            loaded = store.load(WORKBENCH_KEY)
            self.assertEqual(loaded["version"], 2)
            self.assertEqual(loaded["active_id"], "conv-second")
            self.assertEqual(
                [item["id"] for item in loaded["conversations"]],
                ["conv-first", "conv-second"],
            )
            self.assertTrue(loaded["conversations"][0]["workspace_id"] == "ws-legacy")
            store.save(WORKBENCH_KEY, loaded)
            again = store.load(WORKBENCH_KEY)
            self.assertEqual(again["active_id"], "conv-second")
            self.assertEqual(len(again["conversations"]), 2)


if __name__ == "__main__":
    unittest.main()
