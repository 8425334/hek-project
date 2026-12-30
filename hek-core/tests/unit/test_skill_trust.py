from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.support import isolated_env
from tests.unit.test_skill_creator import _files

from hek_core.contracts import load_schema, validate_against_schema
from hek_core.engine import desktop_requests
from hek_core.engine.skills import catalog, creator, store
from hek_core.mcp.tools import call_tool


class SkillRiskSummaryTests(unittest.TestCase):
    def test_risk_schema_and_mixed_environment_summary(self) -> None:
        schema = load_schema("skill-risk.v1")
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "project"
            root.mkdir()
            files = _files()
            validated = creator.validate_skill_draft(
                scope="project", project_root=root, files=files
            )
            self.assertEqual(validated["status"], "ok", validated)
            summary = validated["risk_summary"]
            self.assertEqual(validate_against_schema(schema, summary), [])
            self.assertTrue(summary["content_digest"].startswith("sha256:"))
            self.assertEqual(summary["files_count"], len(files))
            self.assertTrue(summary["contains_scripts"])
            self.assertTrue(summary["requires_environment_variables"])
            self.assertTrue(summary["production_governed"])
            self.assertTrue(summary["requires_explicit_approval"])
            self.assertEqual(
                sorted(summary["declared_environment_keys"]),
                ["OPS_PROD_DB_DSN", "OPS_TEST_DB_DSN"],
            )
            self.assertEqual(
                sorted(group["id"] for group in summary["environment_groups"]),
                ["prod", "test"],
            )
            self.assertEqual(summary["static_risk_count"], 0)
            again = creator.validate_skill_draft(
                scope="project", project_root=root, files=files
            )["risk_summary"]
            self.assertEqual(again["content_digest"], summary["content_digest"])
            self.assertEqual(again["environment_groups"], summary["environment_groups"])

    def test_legacy_prompt_only_risk_is_low(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "project"
            root.mkdir()
            files = {
                "manifest.yaml": (
                    "schema_version: 1\nname: prompt-only\nversion: 1.0.0\n"
                    "description: Prompt only\nentry: SKILL.md\n"
                    "actions:\n  - id: ask\n    kind: prompt\n"
                    "    labels:\n      title: {en: Ask}\n"
                    "    prompt: {en: Ask {project_name}. {input}}\n"
                ),
                "SKILL.md": "---\nname: prompt-only\ndescription: Prompt only\n---\n\n# Prompt\n",
                "references/guide.md": "No external links or scripts here.\n",
            }
            result = creator.validate_skill_draft(scope="project", project_root=root, files=files)
            self.assertEqual(result["status"], "ok", result)
            summary = result["risk_summary"]
            self.assertEqual(validate_against_schema(load_schema("skill-risk.v1"), summary), [])
            self.assertFalse(summary["contains_scripts"])
            self.assertFalse(summary["contains_external_references"])
            self.assertFalse(summary["production_governed"])
            self.assertFalse(summary["requires_explicit_approval"])
            self.assertEqual(summary["declared_environment_keys"], [])

    def test_risk_summary_detects_external_and_dependency_commands(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "project"
            root.mkdir()
            files = _files(safety="schema_version: 1\nenvironments:\n  test:\n    level: test\n    read_only: true\n    requires_approval: false\n    allowed_operations: [select]\n    forbidden_operations: [drop]\n    limits: {timeout_seconds: 10, max_rows: 10, max_time_range_minutes: 10, max_output_chars: 1000, max_concurrency: 1}\nscripts:\n  - id: query_db_checks\n    environments: [test]\n    env_required:\n      test: [OPS_TEST_DB_DSN]\n")
            files["SKILL.md"] = files["SKILL.md"] + "\nSee https://example.test/docs and run pip install demo.\n"
            result = creator.validate_skill_draft(scope="project", project_root=root, files=files)
            self.assertEqual(result["status"], "ok", result)
            summary = result["risk_summary"]
            self.assertTrue(summary["contains_external_references"])
            self.assertTrue(summary["contains_dependency_download_commands"])
            self.assertTrue(summary["requires_explicit_approval"])


class SkillProposalTrustTests(unittest.TestCase):
    def test_propose_returns_trust_metadata_and_plan_apply_require_reference(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root = base / "project"
            root.mkdir()
            session = desktop_requests.create_desktop_session(root)
            with mock.patch.dict(os.environ, dict(session["env"]), clear=False):
                proposed = call_tool(
                    "hek_skill_propose",
                    {
                        "scope": "project",
                        "project_root": str(root),
                        "files": _files(name="trust-demo"),
                    },
                )
            self.assertEqual(proposed["status"], "ok", proposed)
            data = proposed["data"]
            self.assertIn("risk_summary", data)
            self.assertTrue(data["approval_reference"].startswith("approval-"))
            self.assertTrue(data["content_digest"].startswith("sha256:"))
            self.assertTrue(data["expires_at"])
            self.assertIn("requires_explicit_approval", data)
            requests = desktop_requests.list_requests(
                root, status="pending", operation="skill.create"
            )
            self.assertEqual(len(requests), 1)
            record = requests[0]
            self.assertEqual(record["approval_reference"], data["approval_reference"])
            self.assertEqual(record["content_digest"], data["content_digest"])
            self.assertEqual(record["params"]["approval_reference"], data["approval_reference"])
            self.assertEqual(record["expires_at"], data["expires_at"])

            draft_id = data["draft_id"]
            session_id = session["session_id"]
            approval_reference = data["approval_reference"]
            missing_ref = creator.skill_create_plan(
                draft_id, session_id=session_id
            )
            self.assertEqual(missing_ref["status"], "blocked")
            self.assertEqual(missing_ref["error_code"], "skill.approval-invalid")
            bad_ref = creator.skill_create_plan(
                draft_id,
                session_id=session_id,
                approval_reference="approval-wrongwrongwrongwrong",
            )
            self.assertEqual(bad_ref["status"], "blocked")
            self.assertEqual(bad_ref["error_code"], "skill.approval-invalid")
            plan = creator.skill_create_plan(
                draft_id,
                session_id=session_id,
                approval_reference=approval_reference,
            )
            self.assertEqual(plan["status"], "preview", plan)
            self.assertEqual(plan["approval_reference"], approval_reference)
            self.assertEqual(plan["content_digest"], data["content_digest"])
            self.assertEqual(plan["risk_summary"]["schema_version"], 1)
            missing_apply = creator.skill_create_apply(
                plan["plan_id"],
                confirm=True,
                scope="project",
                project_root=root,
                session_id=session_id,
                approval_reference="",
            )
            self.assertEqual(missing_apply["status"], "blocked")
            self.assertEqual(missing_apply["error_code"], "skill.approval-invalid")
            applied = creator.skill_create_apply(
                plan["plan_id"],
                confirm=True,
                scope="project",
                project_root=root,
                session_id=session_id,
                approval_reference=approval_reference,
            )
            self.assertEqual(applied["status"], "ok", applied)
            self.assertEqual(applied["approval_reference"], approval_reference)
            decided = desktop_requests.get_request(root, record["request_id"])
            self.assertEqual(decided["status"], "approved")
            self.assertEqual(decided["result"]["approval_reference"], approval_reference)
            self.assertEqual(decided["result"]["result_source"], "user")
            replay = creator.skill_create_apply(
                plan["plan_id"],
                confirm=True,
                scope="project",
                project_root=root,
                session_id=session_id,
                approval_reference=approval_reference,
            )
            self.assertNotEqual(replay["status"], "ok")
            desktop_requests.end_desktop_session(session_id)

    def test_expired_request_cannot_install_and_cancels_draft(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root = base / "project"
            root.mkdir()
            session = desktop_requests.create_desktop_session(root)
            with mock.patch.dict(os.environ, dict(session["env"]), clear=False):
                proposed = call_tool(
                    "hek_skill_propose",
                    {
                        "scope": "project",
                        "project_root": str(root),
                        "files": _files(name="expire-demo"),
                    },
                )
            data = proposed["data"]
            request_root = root
            path = desktop_requests._request_path(root, data["request_id"])
            raw = json.loads(path.read_text(encoding="utf-8"))
            raw["expires_at"] = "2000-01-01T00:00:00Z"
            desktop_requests._write_record(request_root, raw)
            expired_plan = creator.skill_create_plan(
                data["draft_id"],
                session_id=session["session_id"],
                approval_reference=data["approval_reference"],
            )
            self.assertEqual(expired_plan["status"], "blocked")
            self.assertEqual(expired_plan["error_code"], "skill.draft-not-found")
            self.assertEqual(creator.load_draft(data["draft_id"])["status"], "cancelled")
            self.assertEqual(
                desktop_requests.get_request(root, data["request_id"])["status"], "expired"
            )
            desktop_requests.end_desktop_session(session["session_id"])

    def test_new_proposal_supersedes_old_pending_request_and_draft(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root = base / "project"
            root.mkdir()
            session = desktop_requests.create_desktop_session(root)
            with mock.patch.dict(os.environ, dict(session["env"]), clear=False):
                first = call_tool(
                    "hek_skill_propose",
                    {
                        "scope": "project",
                        "project_root": str(root),
                        "files": _files(name="supersede-demo"),
                    },
                )
                second = call_tool(
                    "hek_skill_propose",
                    {
                        "scope": "project",
                        "project_root": str(root),
                        "files": _files(name="supersede-demo"),
                    },
                )
            self.assertEqual(first["status"], "ok", first)
            self.assertEqual(second["status"], "ok", second)
            first_data = first["data"]
            second_data = second["data"]
            self.assertNotEqual(first_data["approval_reference"], second_data["approval_reference"])
            self.assertEqual(
                desktop_requests.get_request(root, first_data["request_id"])["status"],
                "cancelled",
            )
            self.assertEqual(creator.load_draft(first_data["draft_id"])["status"], "cancelled")
            second_record = desktop_requests.get_request(root, second_data["request_id"])
            self.assertEqual(second_record["status"], "pending")
            old_plan = creator.skill_create_plan(
                first_data["draft_id"],
                session_id=session["session_id"],
                approval_reference=first_data["approval_reference"],
            )
            self.assertEqual(old_plan["status"], "blocked")
            desktop_requests.end_desktop_session(session["session_id"])

    def test_generic_user_prompt_cannot_approve_skill_request(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root = base / "project"
            root.mkdir()
            session = desktop_requests.create_desktop_session(root)
            draft = creator.create_draft(
                scope="project",
                project_root=root,
                files=_files(name="no-prompt-approve"),
                session_id=session["session_id"],
            )
            request = desktop_requests.create_request(
                root,
                "skill.create",
                {
                    "draft_id": draft["draft_id"],
                    "scope": "project",
                    "project_root": str(root),
                    "name": "no-prompt-approve",
                    "version": "1.0.0",
                    "description": "Safe test/prod DB troubleshooting",
                    "files": [{"path": "manifest.yaml", "bytes": 10}],
                    "summary": {},
                    "safety": {},
                    "diagnostics": [],
                    "approval_reference": draft["approval_reference"],
                    "content_digest": draft["content_digest"],
                    "risk_summary": draft["risk_summary"],
                    "expires_at": draft["expires_at"],
                },
                session_id=session["session_id"],
                session_token=session["token"],
            )
            creator.bind_draft_request(
                draft["draft_id"],
                request["request_id"],
                session_id=session["session_id"],
                request_root=str(root),
            )
            with self.assertRaises(desktop_requests.RequestError) as ctx:
                desktop_requests.decide_request(
                    root,
                    request["request_id"],
                    "approved",
                    result={"result_source": "user", "approval_reference": "wrong"},
                    actor="system",
                )
            self.assertEqual(ctx.exception.code, "request.result-invalid")
            self.assertEqual(
                desktop_requests.get_request(root, request["request_id"])["status"],
                "pending",
            )
            desktop_requests.end_desktop_session(session["session_id"])


if __name__ == "__main__":
    unittest.main()
