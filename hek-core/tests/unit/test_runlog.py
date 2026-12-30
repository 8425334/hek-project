from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tests.support import isolated_env

from hek_core.engine import runlog


class RunLogTests(unittest.TestCase):
    def test_records_redacted_events_and_artifacts_roundtrip(self) -> None:
        secret = "sk-ABCDEFGHIJKLMNOPQRSTUVWXYZ123456"
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "project"
            root.mkdir()
            recorder = runlog.new_run(
                root,
                kind="agent_turn",
                metadata={"agent": "claude", "api_key": secret},
            )
            self.assertTrue(runlog.RUN_ID_RE.match(recorder.run_id))
            entry = recorder.event(
                "tool_call",
                name="Bash",
                text="run command",
                data={"command": f"echo {secret}"},
            )
            self.assertEqual(entry["seq"], 2)
            artifact = recorder.artifact("result.txt", f"final answer {secret}")
            self.assertEqual(artifact["name"], "result.txt")
            recorder.finish("completed", is_error=False)
            loaded = runlog.read_run(root, recorder.run_id)
            self.assertTrue(loaded["exists"])
            self.assertEqual(loaded["meta"]["status"], "finished")
            self.assertEqual(loaded["meta"]["outcome"], "completed")
            self.assertEqual(loaded["meta"]["api_key"], "[REDACTED]")
            kinds = [item["kind"] for item in loaded["events"]]
            self.assertEqual(kinds[0], "run_start")
            self.assertIn("tool_call", kinds)
            self.assertIn("artifact", kinds)
            self.assertEqual(kinds[-1], "run_end")
            raw = (recorder.directory / "events.jsonl").read_text(encoding="utf-8")
            self.assertNotIn(secret, raw)
            result_text = (recorder.directory / "result.txt").read_text(encoding="utf-8")
            self.assertNotIn(secret, result_text)
            listed = runlog.list_runs(root)
            self.assertEqual([item["run_id"] for item in listed], [recorder.run_id])

    def test_rejects_unknown_event_kind_and_unsafe_artifact_names(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "project"
            root.mkdir()
            recorder = runlog.new_run(root)
            with self.assertRaises(runlog.RunLogError):
                recorder.event("not-a-kind", value=1)
            with self.assertRaises(runlog.RunLogError):
                recorder.artifact("../escape.txt", "x")
            with self.assertRaises(runlog.RunLogError):
                runlog.run_dir(root, "../bad")

    def test_event_data_is_bounded(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "project"
            root.mkdir()
            recorder = runlog.new_run(root)
            entry = recorder.event("status", text="x" * 50000, nested={"a": "y" * 50000})
            assert entry is not None
            import json

            encoded = json.dumps(entry, ensure_ascii=False)
            self.assertLessEqual(len(encoded.encode("utf-8")), runlog.MAX_EVENT_DATA_BYTES + 600)
            self.assertNotIn("x" * 5000, encoded)

    def test_event_cap_marks_truncated(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "project"
            root.mkdir()
            recorder = runlog.new_run(root)
            for index in range(runlog.MAX_EVENTS + 5):
                recorder.event("status", index=index)
            self.assertTrue(recorder.meta.get("events_truncated"))
            self.assertEqual(len(runlog.read_run(root, recorder.run_id)["events"]), runlog.MAX_EVENTS)


if __name__ == "__main__":
    unittest.main()
