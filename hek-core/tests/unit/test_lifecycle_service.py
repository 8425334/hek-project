from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tests.support import create_change, git_repo, init_project, isolated_env

from hek_core.mcp import call_tool
from hek_core.engine.lifecycle import service as lifecycle_service


class _FakeAdapter:
    def __init__(self, *, behavior: str = "ok"):
        self.behavior = behavior
        self.calls: list[tuple[list[str], str, bool]] = []

    def diagnostics(self):
        return []

    def run(self, *arguments, cwd, isolated=False, timeout=None, cancel_check=None):
        self.calls.append((list(arguments), str(cwd), bool(isolated)))
        root = Path(cwd)
        stdout = ""
        stderr = ""
        returncode = 0
        args = list(arguments)
        if args[:3] == ["new", "change", args[2] if len(args) > 2 else ""]:
            if self.behavior == "ok":
                change = root / "openspec" / "changes" / args[2]
                change.mkdir(parents=True, exist_ok=True)
                (change / ".openspec.yaml").write_text("schema: harness-engineering\n", encoding="utf-8")
            else:
                returncode = 1
                stderr = "openspec failed"
        elif args[:1] == ["validate"]:
            if self.behavior == "invalid":
                returncode = 1
                stdout = json.dumps(
                    {
                        "items": [
                            {
                                "id": args[1],
                                "type": "change",
                                "valid": False,
                                "issues": [{"message": "proposal.md missing Why section"}],
                            }
                        ],
                        "summary": {"totals": {"items": 1, "passed": 0, "failed": 1}},
                    }
                )
            else:
                stdout = json.dumps(
                    {
                        "items": [{"id": args[1], "type": "change", "valid": True, "issues": []}],
                        "summary": {"totals": {"items": 1, "passed": 1, "failed": 0}},
                    }
                )
        elif args[:1] == ["archive"]:
            if self.behavior == "archive-fail":
                returncode = 1
                stderr = "archive rejected"
            else:
                stdout = json.dumps({"archived": args[1]})
        return SimpleNamespace(
            returncode=returncode,
            stdout=stdout,
            stderr=stderr,
            duration_ms=1,
            timed_out=False,
            cancelled=False,
            truncated=False,
            command=["openspec", *args],
        )


class LifecycleServiceTests(unittest.TestCase):
    def _fixture(self, directory: str, name: str) -> Path:
        root = Path(directory) / name
        outcome = init_project(root, unit_id=name, workspace_id=f"ws-{name}", commit=True)
        self.assertEqual(outcome.get("status"), "ok", outcome)
        create_change(root, "feature-a")
        return root

    def test_overview_reports_artifacts_tasks_phases_and_next_phase(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = self._fixture(directory, "life-overview")
            data = lifecycle_service.overview(root)
            self.assertEqual(data["status"], "ok")
            self.assertEqual(data["count"], 1)
            change = data["changes"][0]
            self.assertEqual(change["change_id"], "feature-a")
            self.assertTrue(change["artifacts"]["proposal"])
            self.assertTrue(change["artifacts"]["design"])
            self.assertEqual(change["artifacts"]["specs"], ["specs/capability-a/spec.md"])
            self.assertEqual(change["tasks"], {"total": 2, "completed": 1, "pending": 1})
            self.assertIsNone(change["governance"])
            self.assertNotIn("approval", change)
            phase_names = [item["phase"] for item in change["phases"]]
            self.assertEqual(
                phase_names,
                ["EXPLORE", "PROPOSE", "DESIGN", "EXECUTE", "REVIEW", "SYNC", "ARCHIVE"],
            )
            self.assertEqual(change["next_phase"], "REVIEW")

            # Unified requirement overview exposes single-project changes as requirements.
            envelope = call_tool("hek_requirement_overview", {"path": str(root)})
            self.assertEqual(envelope["status"], "ok")
            requirements = envelope["data"]["requirements"]
            self.assertEqual(len(requirements), 1)
            self.assertEqual(requirements[0]["requirement_id"], "feature-a")
            self.assertEqual(requirements[0]["projects"][0]["unit_id"], "life-overview")
            self.assertTrue(requirements[0]["local"])
            from hek_core.api.server import handle_message

            response = handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "lifecycle.requirement.overview",
                    "params": {"path": str(root)},
                }
            )
            assert response is not None
            self.assertEqual(response["result"]["status"], "ok")
            self.assertEqual(
                response["result"]["data"]["requirements"][0]["requirement_id"],
                "feature-a",
            )

    def test_check_phase_and_validate_tools(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = self._fixture(directory, "life-phase")
            design = lifecycle_service.check_phase_for_change(root, "feature-a", "DESIGN")
            self.assertTrue(design["ok"], design)
            execute = lifecycle_service.check_phase_for_change(root, "feature-a", "EXECUTE")
            self.assertTrue(execute["ok"], execute["diagnostics"])

            adapter = _FakeAdapter(behavior="invalid")
            with patch.object(
                lifecycle_service, "OpenSpecAdapter", return_value=adapter
            ):
                validated = lifecycle_service.validate_change(root, "feature-a")
            self.assertEqual(validated["status"], "blocked")
            self.assertFalse(validated["ok"])
            self.assertIn(
                "proposal.md missing Why section", " ".join(validated["errors"])
            )
            self.assertEqual(adapter.calls[0][0][:2], ["validate", "feature-a"])
            self.assertIn("--strict", adapter.calls[0][0])
            self.assertIn("--json", adapter.calls[0][0])
            self.assertTrue(adapter.calls[0][2])

    def test_create_change_validation_and_execution(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "life-create")
            blocked = lifecycle_service.create_change(root, "new-change")
            self.assertEqual(blocked["status"], "blocked")
            self.assertEqual(blocked["error_code"], "project.not-initialized")
            outcome = init_project(root, unit_id="life-create", workspace_id="ws-create", commit=True)
            self.assertEqual(outcome.get("status"), "ok", outcome)
            invalid = lifecycle_service.create_change(root, "../escape")
            self.assertEqual(invalid["error_code"], "lifecycle.change-id-invalid")
            adapter = _FakeAdapter()
            with patch.object(
                lifecycle_service, "OpenSpecAdapter", return_value=adapter
            ):
                created = lifecycle_service.create_change(
                    root,
                    "new-change",
                    schema="harness-engineering",
                    description="add feature",
                )
                duplicate = lifecycle_service.create_change(root, "new-change")
            self.assertEqual(created["status"], "ok", created.get("errors"))
            self.assertEqual(created["change_id"], "new-change")
            self.assertTrue((root / "openspec" / "changes" / "new-change").is_dir())
            args = adapter.calls[0][0]
            self.assertEqual(args[:3], ["new", "change", "new-change"])
            self.assertIn("--schema", args)
            self.assertIn("harness-engineering", args)
            self.assertEqual(duplicate["status"], "blocked")
            self.assertEqual(duplicate["error_code"], "spec.exists")
            self.assertEqual(len(adapter.calls), 1)

    def test_create_change_with_skip_specs_writes_openspec_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = self._fixture(directory, "life-skip-create")
            adapter = _FakeAdapter()
            with patch.object(
                lifecycle_service, "OpenSpecAdapter", return_value=adapter
            ):
                created = lifecycle_service.create_change(
                    root, "docs-only", skip_specs=True
                )
            self.assertEqual(created["status"], "ok", created.get("errors"))
            config = (
                root / "openspec" / "changes" / "docs-only" / ".openspec.yaml"
            ).read_text(encoding="utf-8")
            self.assertIn("schema: harness-engineering", config)
            self.assertIn("skip_specs: true", config)
            change_dir = root / "openspec" / "changes" / "docs-only"
            (change_dir / "proposal.md").write_text("# Docs only\n", encoding="utf-8")
            (change_dir / "tasks.md").write_text("- [ ] update docs\n", encoding="utf-8")
            phase = lifecycle_service.check_phase_for_change(
                root, "docs-only", "DESIGN"
            )
            self.assertTrue(phase["ok"], phase)

    def test_validate_change_syncs_legacy_coordinator_skip_specs(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = self._fixture(directory, "life-skip-legacy")
            change = root / "openspec" / "changes" / "feature-a"
            (change / ".openspec.yaml").write_text(
                "schema: harness-engineering\n", encoding="utf-8"
            )
            (change / "governance.json").write_text(
                json.dumps(
                    {
                        "schema_version": 2,
                        "change_id": "feature-a",
                        "workspace": {
                            "schema_version": 2,
                            "role": "coordinator",
                            "skip_specs": True,
                        },
                    }
                ),
                encoding="utf-8",
            )
            adapter = _FakeAdapter()
            with patch.object(
                lifecycle_service, "OpenSpecAdapter", return_value=adapter
            ):
                validated = lifecycle_service.validate_change(root, "feature-a")
            self.assertEqual(validated["status"], "ok", validated.get("errors"))
            config = (change / ".openspec.yaml").read_text(encoding="utf-8")
            self.assertIn("schema: harness-engineering", config)
            self.assertIn("skip_specs: true", config)

    def test_run_gates_delegates_and_validates_parameters(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = self._fixture(directory, "life-gates")
            bad_stage = lifecycle_service.run_gates(root, "feature-a", stage="bogus")
            self.assertEqual(bad_stage["status"], "blocked")
            self.assertEqual(bad_stage["error_code"], "configuration.invalid")
            bad_tier = lifecycle_service.run_gates(root, "feature-a", tier="huge")
            self.assertEqual(bad_tier["status"], "blocked")
            missing = lifecycle_service.run_gates(root, "missing-change")
            self.assertEqual(missing["error_code"], "spec.missing")
            with patch.object(
                lifecycle_service.gate_service,
                "gates_run",
                return_value={"status": "ok", "report_path": ".hek/report.json"},
            ) as mocked:
                result = lifecycle_service.run_gates(
                    root, "feature-a", stage="review", tier="fast"
                )
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["stage"], "review")
            self.assertEqual(result["tier"], "fast")
            mocked.assert_called_once_with(
                root, stage="review", tier="fast", change_id="feature-a"
            )

    def test_archive_requires_confirmation_and_phase_check(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = self._fixture(directory, "life-archive")
            unconfirmed = lifecycle_service.archive_change(root, "feature-a")
            self.assertEqual(unconfirmed["status"], "blocked")
            self.assertEqual(unconfirmed["error_code"], "confirmation.required")
            with patch.object(
                lifecycle_service,
                "check_phase",
                return_value={
                    "ok": False,
                    "phase": "ARCHIVE",
                    "diagnostics": [
                        {
                            "code": "spec.missing",
                            "level": "blocked",
                            "area": "lifecycle",
                            "message": "archive prerequisites not met",
                        }
                    ],
                },
            ):
                phase_blocked = lifecycle_service.archive_change(
                    root, "feature-a", confirm=True
                )
            self.assertEqual(phase_blocked["status"], "blocked")
            self.assertEqual(phase_blocked["error_code"], "lifecycle.phase-blocked")
            self.assertTrue(phase_blocked["diagnostics"])

            adapter = _FakeAdapter()
            with patch.object(
                lifecycle_service, "OpenSpecAdapter", return_value=adapter
            ), patch.object(
                lifecycle_service,
                "check_phase",
                return_value={"ok": True, "phase": "ARCHIVE", "diagnostics": []},
            ):
                archived = lifecycle_service.archive_change(
                    root, "feature-a", confirm=True, skip_specs=True
                )
            self.assertEqual(archived["status"], "ok", archived.get("errors"))
            self.assertTrue(archived["archived"])
            self.assertEqual(
                adapter.calls[0][0],
                ["archive", "feature-a", "--yes", "--json", "--skip-specs"],
            )

            failing = _FakeAdapter(behavior="archive-fail")
            with patch.object(
                lifecycle_service, "OpenSpecAdapter", return_value=failing
            ), patch.object(
                lifecycle_service,
                "check_phase",
                return_value={"ok": True, "phase": "ARCHIVE", "diagnostics": []},
            ):
                failed = lifecycle_service.archive_change(
                    root, "feature-a", confirm=True
                )
            self.assertEqual(failed["status"], "blocked")
            self.assertEqual(failed["error_code"], "openspec.exec-error")


if __name__ == "__main__":
    unittest.main()
