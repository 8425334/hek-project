"""Tests for Markdown document reading and the workbench conversation list."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover - CI without Qt
    QApplication = None  # type: ignore[assignment]

from hek_desktop.markdown_render import markdown_document_html, render_markdown
from hek_desktop.services.markdown_service import (
    MarkdownFileError,
    list_markdown_files,
    read_markdown_file,
    resolve_markdown_link,
)


class MarkdownServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "project"
        self.root.mkdir()
        (self.root / "README.md").write_text(
            "# Demo Project\n\nHello **world**.\n", encoding="utf-8"
        )
        (self.root / "docs").mkdir()
        (self.root / "docs" / "guide.md").write_text(
            "# Guide\n\nSee [readme](../README.md).\n", encoding="utf-8"
        )
        (self.root / "openspec").mkdir()
        (self.root / "openspec" / "tasks.md").write_text(
            "# Tasks\n\n- [ ] one\n", encoding="utf-8"
        )
        (self.root / "node_modules").mkdir()
        (self.root / "node_modules" / "ignored.md").write_text("# Ignored\n", encoding="utf-8")
        (self.root / ".hidden").mkdir()
        (self.root / ".hidden" / "secret.md").write_text("# Secret\n", encoding="utf-8")
        (self.root / "notes.txt").write_text("not markdown", encoding="utf-8")

    def test_list_markdown_files_skips_noise_and_sorts(self) -> None:
        files = list_markdown_files(self.root)
        self.assertEqual(
            [item["path"] for item in files],
            ["README.md", "docs/guide.md", "openspec/tasks.md"],
        )
        self.assertEqual(files[0]["name"], "README.md")
        self.assertEqual(files[0]["title"], "README")

    def test_list_markdown_files_respects_limit(self) -> None:
        files = list_markdown_files(self.root, max_files=1)
        self.assertEqual([item["path"] for item in files], ["README.md"])

    def test_read_markdown_file_returns_content_title_and_truncation(self) -> None:
        document = read_markdown_file(self.root, "docs/guide.md")
        self.assertEqual(document["path"], "docs/guide.md")
        self.assertEqual(document["title"], "Guide")
        self.assertIn("See [readme](../README.md).", document["content"])
        self.assertFalse(document["truncated"])

        truncated = read_markdown_file(self.root, "README.md", max_bytes=8)
        self.assertTrue(truncated["truncated"])
        self.assertEqual(truncated["content"], "# Demo P")

    def test_read_markdown_file_rejects_escape_and_non_markdown(self) -> None:
        with self.assertRaises(MarkdownFileError) as ctx:
            read_markdown_file(self.root, "../outside.md")
        self.assertEqual(ctx.exception.code, "markdown.path-invalid")
        with self.assertRaises(MarkdownFileError) as ctx:
            read_markdown_file(self.root, "notes.txt")
        self.assertEqual(ctx.exception.code, "markdown.unsupported")
        with self.assertRaises(MarkdownFileError) as ctx:
            read_markdown_file(self.root, "missing.md")
        self.assertEqual(ctx.exception.code, "markdown.not-found")

    def test_resolve_markdown_link(self) -> None:
        self.assertEqual(
            resolve_markdown_link(self.root, "docs/guide.md", "../README.md"),
            "README.md",
        )
        self.assertEqual(
            resolve_markdown_link(self.root, "README.md", "docs/guide.md#section"),
            "docs/guide.md",
        )
        self.assertEqual(resolve_markdown_link(self.root, "README.md", "https://example.com/a.md"), "")
        self.assertEqual(resolve_markdown_link(self.root, "README.md", "../outside.md"), "")
        self.assertEqual(resolve_markdown_link(self.root, "README.md", "notes.txt"), "")

    def test_render_markdown_uses_open_source_renderer(self) -> None:
        html = render_markdown("# Title\n\n| A | B |\n|---|---|\n| 1 | 2 |\n")
        self.assertIn("<h1>Title</h1>", html)
        self.assertIn("<table>", html)
        document = markdown_document_html(html, {"workspace_ink": "#111111"})
        self.assertIn("<!DOCTYPE html>", document)
        self.assertIn("#111111", document)


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class MarkdownReaderComponentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_panel_lists_files_emits_selection_and_renders_document(self) -> None:
        from hek_desktop.components.markdown_reader import MarkdownReaderPanel

        panel = MarkdownReaderPanel()
        panel.show()
        requested: list[str] = []
        panel.file_requested.connect(requested.append)
        panel.set_files(
            [
                {"path": "README.md", "name": "README.md", "title": "Demo"},
                {"path": "docs/guide.md", "name": "guide.md", "title": "Guide"},
            ]
        )
        self.assertEqual(panel.file_list.count(), 2)
        self.assertEqual(panel.count_label.text(), "2 files")
        panel.file_list.setCurrentRow(1)
        QApplication.processEvents()
        self.assertEqual(requested, ["docs/guide.md"])
        self.assertEqual(panel.current_path(), "docs/guide.md")

        panel.set_document(
            {
                "path": "docs/guide.md",
                "name": "guide.md",
                "title": "Guide",
                "content": "# Guide\n\n**bold** text",
                "truncated": False,
            }
        )
        QApplication.processEvents()
        self.assertIs(panel.stack.currentWidget(), panel.view)
        self.assertIn("Guide", panel.view.toPlainText())
        self.assertIn("bold", panel.view.toPlainText())

        panel.set_error("boom")
        self.assertIn("boom", panel.state_label.text())
        panel.close()

    def test_conversation_list_renders_preview_and_emits_signals(self) -> None:
        from hek_desktop.components.lifecycle import ConversationList

        sidebar = ConversationList()
        sidebar.show()
        selected: list[str] = []
        deleted: list[str] = []
        sidebar.conversation_selected.connect(selected.append)
        sidebar.conversation_delete_requested.connect(deleted.append)
        sidebar.set_conversations(
            [
                {
                    "id": "conv-one",
                    "title": "First chat",
                    "preview": "Hello from the agent",
                },
                {"id": "conv-two", "title": "Second chat", "preview": ""},
            ],
            "conv-one",
        )
        QApplication.processEvents()
        self.assertEqual(sidebar.list_widget.count(), 2)
        self.assertEqual(sidebar.conversations[0]["preview"], "Hello from the agent")
        self.assertEqual(sidebar.current_conversation_id(), "conv-one")
        self.assertIsNotNone(sidebar.conversation_delete_button("conv-one"))
        sidebar.conversation_delete_button("conv-one").click()
        QApplication.processEvents()
        self.assertEqual(deleted, ["conv-one"])
        sidebar.list_widget.setCurrentRow(1)
        QApplication.processEvents()
        self.assertEqual(selected, ["conv-two"])
        sidebar.close()


__all__ = ["MarkdownReaderComponentTests", "MarkdownServiceTests"]
