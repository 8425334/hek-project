"""Tests for Markdown document reading services."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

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


__all__ = ["MarkdownServiceTests"]
