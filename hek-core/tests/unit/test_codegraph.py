from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tests.support import isolated_env

from hek_core.engine import codegraph


class CodeGraphTests(unittest.TestCase):
    def _repo(self, directory: Path) -> Path:
        root = directory / "code-project"
        (root / "src").mkdir(parents=True)
        (root / "src" / "app.py").write_text(
            "import os\n"
            "import requests\n\n"
            "class OrderService:\n"
            "    def create_order(self):\n"
            "        return 1\n\n"
            "def build_index(items):\n"
            "    return list(items)\n",
            encoding="utf-8",
        )
        (root / "web").mkdir()
        (root / "web" / "main.ts").write_text(
            "import React from 'react';\n"
            "export class Store {}\n"
            "export function renderApp() {}\n"
            "const handleClick = (event) => event;\n",
            encoding="utf-8",
        )
        (root / "node_modules" / "ignored").mkdir(parents=True)
        (root / "node_modules" / "ignored" / "index.js").write_text("function nope() {}\n", encoding="utf-8")
        (root / ".git").mkdir()
        (root / ".git" / "hook.py").write_text("def nope():\n    pass\n", encoding="utf-8")
        return root

    def test_build_index_extracts_symbols_imports_and_skips_noise(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = self._repo(Path(directory))
            index = codegraph.build_index(root)
            paths = [item["path"] for item in index["files"]]
            self.assertEqual(paths, ["src/app.py", "web/main.ts"])
            app = next(item for item in index["files"] if item["path"] == "src/app.py")
            names = {(item["name"], item["kind"]) for item in app["symbols"]}
            self.assertIn(("OrderService", "class"), names)
            self.assertIn(("create_order", "method"), names)
            self.assertIn(("build_index", "function"), names)
            self.assertIn("os", app["imports"])
            self.assertIn("requests", app["imports"])
            web = next(item for item in index["files"] if item["path"] == "web/main.ts")
            web_names = {(item["name"], item["kind"]) for item in web["symbols"]}
            self.assertIn(("Store", "class"), web_names)
            self.assertIn(("renderApp", "function"), web_names)
            self.assertIn(("handleClick", "function"), web_names)
            self.assertIn("react", web["imports"])

    def test_code_map_queries_symbols_files_overview_and_limit(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = self._repo(Path(directory))
            symbol = codegraph.code_map(root, query="Order")
            self.assertEqual(symbol["status"], "ok")
            self.assertEqual(symbol["hits"][0]["path"], "src/app.py")
            self.assertEqual(symbol["hits"][0]["symbol"], "OrderService")
            files = codegraph.code_map(root, query="main", kind="file")
            self.assertEqual([hit["path"] for hit in files["hits"]], ["web/main.ts"])
            overview = codegraph.code_map(root)
            self.assertEqual({item["path"] for item in overview["directories"]}, {"src", "web"})
            limited = codegraph.code_map(root, query="e", limit=1)
            self.assertEqual(len(limited["hits"]), 1)
            missing = codegraph.code_map(root / "does-not-exist")
            self.assertEqual(missing["status"], "blocked")

    def test_mcp_code_map_tool(self) -> None:
        from hek_core.mcp import tools as mcp_tools

        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = self._repo(Path(directory))
            listing = {item["name"] for item in mcp_tools.list_tools()}
            self.assertIn("hek_code_map", listing)
            result = mcp_tools.call_tool("hek_code_map", {"path": str(root), "query": "OrderService"})
            self.assertEqual(result["status"], "ok", result)
            self.assertEqual(result["data"]["hits"][0]["symbol"], "OrderService")
            bad = mcp_tools.call_tool("hek_code_map", {})
            self.assertEqual(bad["status"], "error", bad)
            self.assertEqual(bad["error_code"], "code.path-invalid")


if __name__ == "__main__":
    unittest.main()
