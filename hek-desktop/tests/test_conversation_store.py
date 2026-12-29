from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from hek_desktop.services.conversation_store import (
    ConversationStore,
    conversation_key,
)


class ConversationStoreTests(unittest.TestCase):
    def test_roundtrip_bounds_and_clear(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = ConversationStore(Path(directory))
            key = conversation_key("ws-demo")
            self.assertEqual(key, "ws-demo")
            events = [
                {
                    "type": "user",
                    "text": "x" * 25000 if index == 0 else f"message {index}",
                    "tool": "dropped",
                }
                for index in range(300)
            ]
            store.save(
                key,
                {
                    "workspace_id": "ws-demo",
                    "active_id": "missing",
                    "conversations": [
                        {"id": "conv-a", "title": "First", "events": events},
                        {"id": "conv-b", "title": "", "events": []},
                    ],
                },
            )
            loaded = store.load(key)
            self.assertEqual(loaded["version"], 1)
            self.assertEqual(loaded["workspace_id"], "ws-demo")
            self.assertEqual(loaded["active_id"], "conv-a")
            self.assertEqual(len(loaded["conversations"]), 2)
            stored_events = loaded["conversations"][0]["events"]
            self.assertEqual(len(stored_events), 240)
            self.assertNotIn("tool", stored_events[0])
            self.assertLessEqual(len(stored_events[0]["text"]), 20000)

            # Corrupt files fall back to empty state; clear removes the file.
            path = store.path_for(key)
            path.write_text("{not json", encoding="utf-8")
            self.assertEqual(store.load(key)["conversations"], [])
            self.assertTrue(store.clear(key))
            self.assertFalse(path.exists())

    def test_unknown_workspace_key_uses_path_hash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            first = conversation_key("../bad", Path(directory) / "a")
            second = conversation_key("../bad", Path(directory) / "b")
            self.assertEqual(len(first), 16)
            self.assertNotEqual(first, second)


if __name__ == "__main__":
    unittest.main()
