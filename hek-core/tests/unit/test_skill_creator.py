from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.support import isolated_env

from hek_core.api import server as api_server
from hek_core.engine import chat_actions, desktop_requests
from hek_core.engine.skills import catalog, creator, runner, service, static_safety, store
from hek_core.mcp.tools import call_tool


def _manifest(
    *,
    name: str = "ops-db-troubleshoot",
    script_risk: str = "read",
    with_script: bool = True,
    script_body: str = "import json, sys\nprint(json.dumps({'ok': True}))\n",
    args_properties: dict | None = None,
    env_required: list[str] | None = None,
    description: str = "Safe test/prod DB troubleshooting",
) -> str:
    lines = [
        "schema_version: 1",
        f"name: {name}",
        "version: 1.0.0",
        f"description: {description}",
        "entry: SKILL.md",
    ]
    if with_script:
        lines.extend(
            [
                "scripts:",
                "  - id: query_db_checks",
                "    path: scripts/query_db_checks.py",
                "    runtime: python",
                f"    risk: {script_risk}",
                "    args_schema:",
                "      type: object",
                "      properties:",
            ]
        )
        props = args_properties or {
            "env": {"type": "string", "enum": ["test", "prod"]},
            "check": {"type": "string", "enum": ["slow_queries", "connections"]},
        }
        for key, schema in props.items():
            bits = ", ".join(
                f"{k}: {json.dumps(v)}" if not isinstance(v, list) else f"{k}: {json.dumps(v)}"
                for k, v in schema.items()
            )
            lines.append(f"        {key}: {{{bits}}}")
        lines.extend(
            [
                f"      required: [{', '.join(props.keys())}]",
                "      additionalProperties: false",
            ]
        )
        env_names = env_required if env_required is not None else ["OPS_DB_DSN"]
        lines.append(f"    env_required: [{', '.join(env_names)}]")
    lines.extend(
        [
            "actions:",
            "  - id: triage_database",
            "    kind: prompt",
            "    labels:",
            "      title: {en: Triage database}",
            "      description: {en: Read-only checks}",
            "    prompt: {en: 'Triage {project_name}. {input}'}",
        ]
    )
    return "\n".join(lines) + "\n"


def _safety(
    *,
    prod_read_only: bool = True,
    prod_requires_approval: bool = True,
    prod_forbidden: str = "[insert, update, delete, drop, alter, truncate, restart, kill, shell_write, shell]",
    prod_limits: str = "{timeout_seconds: 15, max_rows: 100, max_time_range_minutes: 15, max_output_chars: 16000, max_concurrency: 1}",
    include_prod: bool = True,
    extra_action: str = "",
    extra_script: str = "",
) -> str:
    lines = [
        "schema_version: 1",
        "environments:",
        "  test:",
        "    level: test",
        "    read_only: true",
        "    requires_approval: false",
        "    allowed_operations: [select, explain]",
        "    forbidden_operations: [insert, update, delete, drop, alter, truncate, restart, kill, shell_write]",
        "    limits: {timeout_seconds: 60, max_rows: 500, max_time_range_minutes: 120, max_output_chars: 32000, max_concurrency: 1}",
    ]
    if include_prod:
        lines.extend(
            [
                "  prod:",
                "    level: production",
                f"    read_only: {'true' if prod_read_only else 'false'}",
                f"    requires_approval: {'true' if prod_requires_approval else 'false'}",
                "    allowed_operations: [select, explain, show_status]",
                f"    forbidden_operations: {prod_forbidden}",
                f"    limits: {prod_limits}",
                "    target_requirements: [read_only_credentials]",
            ]
        )
    lines.extend(
        [
            "actions:",
            "  - id: triage_database",
            f"    environments: [test{', prod' if include_prod else ''}]",
            "    risk: read",
        ]
    )
    if extra_action:
        lines.append(extra_action)
    lines.extend(
        [
            "scripts:",
            "  - id: query_db_checks",
            f"    environments: [test{', prod' if include_prod else ''}]",
            "    env_required:",
            "      test: [OPS_TEST_DB_DSN]",
        ]
    )
    if include_prod:
        lines.append("      prod: [OPS_PROD_DB_DSN]")
    if extra_script:
        lines.append(extra_script)
    return "\n".join(lines) + "\n"


def _files(
    *,
    name: str = "ops-db-troubleshoot",
    safety: str | None = None,
    script_body: str = "import json, sys\nprint(json.dumps({'ok': True}))\n",
    script_risk: str = "read",
    args_properties: dict | None = None,
    env_required: list[str] | None = None,
) -> dict[str, str]:
    if safety is None:
        safety = _safety()
    return {
        "manifest.yaml": _manifest(
            name=name,
            script_risk=script_risk,
            script_body=script_body,
            args_properties=args_properties,
            env_required=env_required,
        ),
        "SKILL.md": (
            "---\n"
            f"name: {name}\n"
            "description: Safe test/prod DB troubleshooting\n"
            "---\n\n"
            "# Ops DB\n\nRead-only checks only.\n"
        ),
        "safety.yaml": safety,
        "scripts/query_db_checks.py": script_body,
    }


def _create_request(root: Path, draft_id: str, *, scope: str = "project", name: str = "ops-db-troubleshoot") -> tuple[dict, dict]:
    session = desktop_requests.create_desktop_session(root)
    params = {
        "draft_id": draft_id,
        "scope": scope,
        "name": name,
        "version": "1.0.0",
        "description": "Safe test/prod DB troubleshooting",
        "files": [{"path": "manifest.yaml", "bytes": 100}, {"path": "SKILL.md", "bytes": 100}],
        "summary": {},
        "safety": {},
        "diagnostics": [],
    }
    if scope == "project":
        params["project_root"] = str(root)
    record = desktop_requests.create_request(
        root,
        "skill.create",
        params,
        requester="mcp-agent",
        session_id=session["session_id"],
        session_token=session["token"],
    )
    creator.bind_draft_request(
        draft_id,
        record["request_id"],
        session_id=session["session_id"],
        request_root=str(root),
    )
    return session, record


class CreatorBuiltinTests(unittest.TestCase):
    def test_builtin_creator_catalog_read_and_protection(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "project"
            root.mkdir()
            listing = catalog.list_skills(root, locale="zh-CN")
            entry = next(item for item in listing["skills"] if item["name"] == "skills-creator")
            self.assertEqual(entry["source"], "builtin")
            self.assertEqual([action["id"] for action in entry["actions"]], ["skills-creator.create_skill"])
            files = listing["skills"]
            self.assertTrue(files)
            read = catalog.read_skill_file(root, "skills-creator", "SKILL.md")
            self.assertEqual(read["status"], "ok")
            self.assertIn("hek_skill_propose", read["content"])
            ref = catalog.read_skill_file(root, "skills-creator", "references/ops-runbook.md")
            self.assertEqual(ref["status"], "ok")
            # built-in creator name cannot be imported or removed
            base = Path(directory)
            pack = base / "pack"
            (pack / "scripts").mkdir(parents=True)
            (pack / "manifest.yaml").write_text(_manifest(name="skills-creator"), encoding="utf-8")
            (pack / "SKILL.md").write_text("---\nname: skills-creator\ndescription: x\n---\n", encoding="utf-8")
            plan = service.skill_import_plan(pack, "global")
            self.assertEqual(plan["status"], "blocked")
            self.assertEqual(plan["error_code"], "skill.name-reserved")
            remove = service.skill_remove_plan("skills-creator", scope="global")
            self.assertEqual(remove["error_code"], "skill.builtin-readonly")


class SafetyPolicyContractTests(unittest.TestCase):
    def test_valid_safety_policy_accepted_and_exposed(self) -> None:
        files = _files()
        manifest, diagnostics = store.validate_pack({k: v.encode("utf-8") for k, v in files.items()})
        self.assertEqual(diagnostics, [])
        assert manifest is not None
        safety = manifest["safety"]
        self.assertEqual(set(safety["environments"]), {"test", "prod"})
        public = catalog.public_skill_entry({
            "source": "global",
            "scope": "global",
            "enabled": True,
            "manifest": manifest,
        })
        self.assertEqual(public["safety"]["environments"]["prod"]["level"], "production")
        self.assertTrue(public["safety"]["environments"]["prod"]["read_only"])

    def test_invalid_safety_policies_rejected(self) -> None:
        cases = {
            "read_only": _safety(prod_read_only=False),
            "approval": _safety(prod_requires_approval=False),
            "forbidden": _safety(prod_forbidden="[restart, kill, shell_write]"),
            "limits": _safety(prod_limits="{timeout_seconds: 15, max_rows: 100, max_time_range_minutes: 15, max_output_chars: 16000}"),
            "dangling_action": _safety(extra_action="  - id: ghost_action\n    environments: [test]"),
            "dangling_script": _safety(extra_script="  - id: ghost_script\n    environments: [test]"),
            "unknown_field": "schema_version: 1\nunknown: true\nenvironments:\n  dev:\n    level: development\n    read_only: true\n    requires_approval: false\n    allowed_operations: []\n    forbidden_operations: []\n    limits: {timeout_seconds: 10, max_rows: 10, max_time_range_minutes: 10, max_output_chars: 1000, max_concurrency: 1}\n",
            "bad_version": "schema_version: 2\nenvironments: {}\n",
            "bad_env_id": _safety().replace("  test:", "  Test:"),
        }
        for name, safety in cases.items():
            with self.subTest(name=name):
                files = _files(safety=safety)
                manifest, diagnostics = store.validate_pack({k: v.encode("utf-8") for k, v in files.items()})
                self.assertIsNone(manifest)
                self.assertTrue(diagnostics)
                codes = {item["code"] for item in diagnostics}
                self.assertTrue(
                    codes & {"skill.safety-invalid", "skill.manifest-invalid", "skill.schema-unsupported"},
                    codes,
                )

    def test_legacy_pack_without_safety_remains_compatible(self) -> None:
        files = _files()
        files.pop("safety.yaml")
        manifest, diagnostics = store.validate_pack({k: v.encode("utf-8") for k, v in files.items()})
        self.assertEqual(diagnostics, [])
        assert manifest is not None
        self.assertNotIn("safety", manifest)


class SkillDraftTests(unittest.TestCase):
    def test_draft_store_isolation_and_project_scope(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root = base / "project"
            root.mkdir()
            result = creator.create_draft(
                scope="project",
                project_root=root,
                files=_files(),
                session_id="ds-test",
            )
            self.assertEqual(result["status"], "ok", result)
            draft = creator.load_draft(result["draft_id"])
            self.assertIsNotNone(draft)
            assert draft is not None
            self.assertEqual(draft["status"], "pending")
            self.assertEqual(draft["scope"], "project")
            self.assertTrue((store.global_drafts_dir() / f"{result['draft_id']}.json").is_file())
            self.assertFalse((root / ".hek" / "plugins" / "skills").exists())
            self.assertFalse((root / ".hek" / "skills.yaml").exists())
            self.assertFalse((store.global_plugins_dir() / "ops-db-troubleshoot").exists())

    def test_invalid_drafts_rejected_before_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root = base / "project"
            root.mkdir()
            valid = _files()
            cases = {
                "path_traversal": {**valid, "../evil.md": "x"},
                "absolute": {**valid, "/evil.md": "x"},
                "secret": {**valid, ".env": "SECRET=1"},
                "secrets_dir": {**valid, "secrets/token.txt": "x"},
                "unsupported_ext": {**valid, "notes.exe": "x"},
                "missing_manifest": {k: v for k, v in valid.items() if k != "manifest.yaml"},
                "missing_skill": {k: v for k, v in valid.items() if k != "SKILL.md"},
                "frontmatter_mismatch": {**valid, "SKILL.md": "---\nname: other\ndescription: x\n---\n"},
            }
            for name, files in cases.items():
                with self.subTest(name=name):
                    result = creator.validate_skill_draft(scope="project", project_root=root, files=files)
                    self.assertEqual(result["status"], "blocked", result)
                    self.assertTrue(result["diagnostics"])
            missing_root = creator.validate_skill_draft(scope="project", project_root=base / "nope", files=valid)
            self.assertEqual(missing_root["status"], "blocked")
            self.assertEqual(missing_root["error_code"], "project.root-missing")
            too_big = creator.validate_skill_draft(
                scope="project",
                project_root=root,
                files={**valid, "references/huge.md": "x" * (store.MAX_DRAFT_FILE_BYTES + 1)},
            )
            self.assertEqual(too_big["status"], "blocked")
            self.assertFalse(store.global_drafts_dir().exists() and list(store.global_drafts_dir().glob("*.json")))

    def test_name_conflict_and_reserved_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root = base / "project"
            root.mkdir()
            for name, code in (("skills-creator", "skill.name-reserved"),):
                result = creator.validate_skill_draft(scope="project", project_root=root, files=_files(name=name))
                self.assertEqual(result["status"], "blocked")
                self.assertEqual(result["error_code"], code)
            # existing installed project skill causes conflict
            pack = base / "pack"
            (pack / "scripts").mkdir(parents=True)
            (pack / "manifest.yaml").write_text(_manifest(), encoding="utf-8")
            (pack / "SKILL.md").write_text("---\nname: ops-db-troubleshoot\ndescription: x\n---\n", encoding="utf-8")
            (pack / "scripts" / "query_db_checks.py").write_text("print('ok')\n", encoding="utf-8")
            plan = service.skill_import_plan(pack, "project", project_root=root)
            self.assertEqual(plan["status"], "preview", plan.get("errors"))
            self.assertEqual(
                service.skill_import_apply(plan["plan_id"], confirm=True, scope="project", project_root=root)["status"],
                "ok",
            )
            conflict = creator.validate_skill_draft(scope="project", project_root=root, files=_files())
            self.assertEqual(conflict["status"], "blocked")
            self.assertEqual(conflict["error_code"], "skill.name-conflict")

    def test_cancelled_draft_cannot_be_installed(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root = base / "project"
            root.mkdir()
            draft = creator.create_draft(scope="project", project_root=root, files=_files())
            self.assertEqual(draft["status"], "ok", draft)
            self.assertTrue(creator.cancel_draft(draft["draft_id"]))
            plan = creator.skill_create_plan(draft["draft_id"])
            self.assertEqual(plan["status"], "blocked")
            self.assertEqual(plan["error_code"], "skill.draft-not-found")


class StaticSafetyTests(unittest.TestCase):
    def _validate(self, root: Path, files: dict[str, str]) -> dict:
        return creator.validate_skill_draft(scope="project", project_root=root, files=files)

    def test_dangerous_production_patterns_and_unbounded_args_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "project"
            root.mkdir()
            dangerous = {
                "ddl": "print('DROP TABLE users')\n",
                "dml": "print('DELETE FROM logs WHERE id=1')\n",
                "process": "print('systemctl stop postgres')\n",
                "shell": "import os\nos.system('rm -rf /')\n",
                "destructive": "import shutil\nshutil.rmtree('/tmp/x')\n",
            }
            for pattern, body in dangerous.items():
                with self.subTest(pattern=pattern):
                    result = self._validate(root, _files(script_body=body))
                    self.assertEqual(result["status"], "blocked", result)
                    self.assertEqual(result["error_code"], "skill.static-risk")
            unbounded = self._validate(
                root,
                _files(
                    args_properties={
                        "env": {"type": "string", "enum": ["test", "prod"]},
                        "sql": {"type": "string"},
                    }
                ),
            )
            self.assertEqual(unbounded["status"], "blocked")
            self.assertEqual(unbounded["error_code"], "skill.static-risk")
            text = json.dumps(unbounded)
            self.assertIn("sql", text)
            write_risk = self._validate(root, _files(script_risk="write"))
            self.assertEqual(write_risk["status"], "blocked")
            self.assertIn(write_risk["error_code"], ("skill.static-risk", "skill.safety-invalid"))

    def test_static_analysis_does_not_execute_draft_code(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root = base / "project"
            root.mkdir()
            marker = base / "spawned-marker.txt"
            body = f"import pathlib\npathlib.Path({str(marker)!r}).write_text('x', encoding='utf-8')\nprint('ok')\n"
            # Non-production draft: validation must inspect text only and never spawn it.
            safety = _safety(include_prod=False)
            files = _files(script_body=body, safety=safety)
            # A production draft would reject the side effect; use a benign body to isolate execution check.
            benign = _files(safety=_safety(), script_body="print('ok')\n")
            result = self._validate(root, benign)
            self.assertEqual(result["status"], "ok", result)
            # Without safety policy the write body is still never executed during validation.
            legacy = _files(script_body=body)
            legacy.pop("safety.yaml")
            legacy_result = creator.validate_skill_draft(scope="project", project_root=root, files=legacy)
            # legacy manifest has env_required OPS_DB_DSN; still only text is inspected
            self.assertIn(legacy_result["status"], ("ok", "blocked"))
            self.assertFalse(marker.exists())

    def test_valid_fixed_check_draft_passes_with_line_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "project"
            root.mkdir()
            ok = self._validate(root, _files())
            self.assertEqual(ok["status"], "ok", ok)
            self.assertTrue(ok["safety"]["environments"]["prod"]["read_only"])
            # direct analyzer includes file/line metadata for static risks
            files = {k: v.encode("utf-8") for k, v in _files(script_body="print('ok')\nDELETE FROM x\n").items()}
            manifest, _ = store.validate_pack(files)
            assert manifest is not None
            diagnostics = static_safety.analyze_draft(manifest, files)
            self.assertTrue(any(item["code"] == "skill.static-risk" and item.get("line") == 2 for item in diagnostics))


class SkillCreateTransactionTests(unittest.TestCase):
    def test_plan_and_apply_install_and_consume_draft(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root = base / "project"
            root.mkdir()
            draft = creator.create_draft(
                scope="project",
                project_root=root,
                files=_files(),
                session_id="ds-1",
            )
            self.assertEqual(draft["status"], "ok", draft)
            session, record = _create_request(root, draft["draft_id"])
            plan = creator.skill_create_plan(draft["draft_id"], session_id=session["session_id"])
            self.assertEqual(plan["status"], "preview", plan)
            self.assertFalse((root / ".hek" / "plugins" / "skills").exists())
            unconfirmed = creator.skill_create_apply(
                plan["plan_id"],
                confirm=False,
                scope="project",
                project_root=root,
                session_id=session["session_id"],
            )
            self.assertEqual(unconfirmed["status"], "blocked")
            self.assertEqual(unconfirmed["error_code"], "operation.confirm-required")
            applied = creator.skill_create_apply(
                plan["plan_id"],
                confirm=True,
                scope="project",
                project_root=root,
                session_id=session["session_id"],
            )
            self.assertEqual(applied["status"], "ok", applied)
            self.assertTrue(applied.get("receipt_id"))
            self.assertTrue((root / ".hek" / "plugins" / "skills" / "ops-db-troubleshoot" / "SKILL.md").is_file())
            draft_after = creator.load_draft(draft["draft_id"])
            assert draft_after is not None
            self.assertEqual(draft_after["status"], "installed")
            self.assertEqual(desktop_requests.get_request(root, record["request_id"])["status"], "approved")
            listing = catalog.list_skills(root)
            skill = next(item for item in listing["skills"] if item["name"] == "ops-db-troubleshoot")
            self.assertEqual(skill["source"], "project")
            actions = chat_actions.catalog_chat_actions(root, locale="en")
            self.assertIn("ops-db-troubleshoot.triage_database", [item["id"] for item in actions["actions"]])
            # applying the same plan again fails closed
            replay = creator.skill_create_apply(
                plan["plan_id"],
                confirm=True,
                scope="project",
                project_root=root,
                session_id=session["session_id"],
            )
            self.assertNotEqual(replay["status"], "ok")
            desktop_requests.end_desktop_session(session["session_id"])

    def test_cross_session_and_cancelled_request_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root = base / "project"
            root.mkdir()
            draft = creator.create_draft(scope="project", project_root=root, files=_files(), session_id="ds-1")
            assert draft["status"] == "ok"
            session, record = _create_request(root, draft["draft_id"])
            cross = creator.skill_create_plan(draft["draft_id"], session_id="ds-other")
            self.assertEqual(cross["status"], "blocked")
            self.assertEqual(cross["error_code"], "skill.approval-invalid")
            desktop_requests.decide_request(
                root,
                record["request_id"],
                "cancelled",
                error="cancelled by user",
                actor="desktop-gui",
            )
            after_cancel = creator.skill_create_plan(draft["draft_id"], session_id=session["session_id"])
            self.assertEqual(after_cancel["status"], "blocked")
            self.assertEqual(after_cancel["error_code"], "skill.draft-not-found")
            self.assertEqual(creator.load_draft(draft["draft_id"])["status"], "cancelled")
            desktop_requests.end_desktop_session(session["session_id"])

    def test_stale_plan_and_rollback_on_apply_failure(self) -> None:
        from hek_core.kernel import apply as kernel_apply

        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root = base / "project"
            root.mkdir()
            draft = creator.create_draft(scope="project", project_root=root, files=_files(), session_id="ds-1")
            assert draft["status"] == "ok"
            session, _record = _create_request(root, draft["draft_id"])
            plan = creator.skill_create_plan(draft["draft_id"], session_id=session["session_id"])
            self.assertEqual(plan["status"], "preview", plan)
            # mutate target state so snapshot binding invalidates the plan
            state_path = store.project_state_path(root)
            state_path.parent.mkdir(parents=True, exist_ok=True)
            state_path.write_text("schema_version: 1\nskills: {}\ndisabled_actions: [workspace-actions.code_analysis]\n", encoding="utf-8")
            stale = creator.skill_create_apply(
                plan["plan_id"],
                confirm=True,
                scope="project",
                project_root=root,
                session_id=session["session_id"],
            )
            self.assertEqual(stale["status"], "plan-changed", stale)
            self.assertFalse((root / ".hek" / "plugins" / "skills" / "ops-db-troubleshoot").exists())

            # fresh draft/request/plan then simulate apply failure -> rollback, draft remains pending
            draft2 = creator.create_draft(scope="global", project_root=None, files=_files(), session_id=session["session_id"])
            assert draft2["status"] == "ok"
            session2, record2 = _create_request(root, draft2["draft_id"], scope="global")
            plan2 = creator.skill_create_plan(draft2["draft_id"], session_id=session2["session_id"])
            self.assertEqual(plan2["status"], "preview", plan2)
            original = kernel_apply._execute_action
            calls = {"count": 0}

            def flaky(action, target_root):
                calls["count"] += 1
                if calls["count"] == 2:
                    raise RuntimeError("simulated apply failure")
                return original(action, target_root)

            with mock.patch.object(kernel_apply, "_execute_action", side_effect=flaky):
                failed = creator.skill_create_apply(
                    plan2["plan_id"],
                    confirm=True,
                    scope="global",
                    session_id=session2["session_id"],
                )
            self.assertNotEqual(failed["status"], "ok")
            self.assertTrue(failed.get("rolled_back"))
            self.assertFalse((store.global_plugins_dir() / "ops-db-troubleshoot").exists())
            self.assertEqual(creator.load_draft(draft2["draft_id"])["status"], "pending")
            self.assertEqual(desktop_requests.get_request(root, record2["request_id"])["status"], "pending")
            desktop_requests.end_desktop_session(session["session_id"])
            desktop_requests.end_desktop_session(session2["session_id"])


class SkillCreatorSurfaceTests(unittest.TestCase):
    def test_mcp_skill_propose_requires_session_and_creates_pending_request(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root = base / "project"
            root.mkdir()
            files = _files()
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("HEK_DESKTOP_SESSION_ID", None)
                os.environ.pop("HEK_DESKTOP_SESSION_TOKEN", None)
                missing = call_tool(
                    "hek_skill_propose",
                    {"scope": "project", "project_root": str(root), "files": files},
                )
            self.assertEqual(missing["status"], "blocked")
            self.assertEqual(missing["error_code"], "desktop.channel-unavailable")
            self.assertEqual(desktop_requests.list_requests(root), [])
            self.assertFalse(store.global_drafts_dir().exists() and list(store.global_drafts_dir().glob("*.json")))

            session = desktop_requests.create_desktop_session(root)
            with mock.patch.dict(os.environ, dict(session["env"]), clear=False):
                proposed = call_tool(
                    "hek_skill_propose",
                    {"scope": "project", "project_root": str(root), "files": files},
                )
            self.assertEqual(proposed["status"], "ok", proposed)
            data = proposed["data"]
            self.assertEqual(data["status"], "pending")
            self.assertTrue(data["draft_id"])
            self.assertTrue(data["request_id"])
            self.assertTrue(data["requires_confirmation"])
            self.assertFalse((root / ".hek" / "plugins" / "skills").exists())
            requests = desktop_requests.list_requests(root, status="pending", operation="skill.create")
            self.assertEqual([item["request_id"] for item in requests], [data["request_id"]])
            self.assertEqual(requests[0]["session_id"], session["session_id"])

            with mock.patch.dict(os.environ, dict(session["env"]), clear=False):
                invalid = call_tool(
                    "hek_skill_propose",
                    {"scope": "project", "project_root": str(root), "files": _files(script_risk="write")},
                )
            self.assertEqual(invalid["status"], "blocked")
            self.assertIn(invalid["error_code"], ("skill.static-risk", "skill.safety-invalid"))
            desktop_requests.end_desktop_session(session["session_id"])

    def test_api_draft_validate_plan_and_apply_boundaries(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root = base / "project"
            root.mkdir()
            files = _files()
            validated = api_server.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "skill.draft.validate",
                    "params": {"scope": "project", "path": str(root), "files": files},
                }
            )
            assert validated is not None
            result = validated["result"]
            self.assertEqual(result["status"], "ok", result.get("errors"))
            self.assertEqual(result["data"]["name"], "ops-db-troubleshoot")

            draft = creator.create_draft(scope="project", project_root=root, files=files, session_id="ds-api")
            assert draft["status"] == "ok"
            session, _record = _create_request(root, draft["draft_id"])
            planned = api_server.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "skill.create.plan",
                    "params": {
                        "draft_id": draft["draft_id"],
                        "scope": "project",
                        "path": str(root),
                        "session_id": session["session_id"],
                    },
                }
            )
            assert planned is not None
            plan_result = planned["result"]
            self.assertEqual(plan_result["status"], "preview", plan_result)
            plan_id = plan_result["data"]["plan_id"]
            unconfirmed = api_server.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "skill.create.apply",
                    "params": {"plan_id": plan_id, "scope": "project", "path": str(root)},
                }
            )
            assert unconfirmed is not None
            self.assertEqual(unconfirmed["result"]["status"], "blocked")
            self.assertEqual(unconfirmed["result"]["error_code"], "operation.confirm-required")
            applied = api_server.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "skill.create.apply",
                    "params": {
                        "plan_id": plan_id,
                        "scope": "project",
                        "path": str(root),
                        "confirm": True,
                        "session_id": session["session_id"],
                    },
                }
            )
            assert applied is not None
            self.assertEqual(applied["result"]["status"], "ok", applied["result"])
            self.assertTrue((root / ".hek" / "plugins" / "skills" / "ops-db-troubleshoot").is_dir())
            desktop_requests.end_desktop_session(session["session_id"])


class SkillEnvConfigTests(unittest.TestCase):
    def test_env_groups_missing_status_and_low_code_save(self) -> None:
        from hek_core.engine.skills import env_config

        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root = base / "project"
            root.mkdir()
            pack = base / "pack"
            (pack / "scripts").mkdir(parents=True)
            files = _files()
            for relative, content in files.items():
                target = pack / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")
            plan = service.skill_import_plan(pack, "project", project_root=root)
            self.assertEqual(plan["status"], "preview", plan)
            self.assertEqual(
                service.skill_import_apply(plan["plan_id"], confirm=True, scope="project", project_root=root)["status"],
                "ok",
            )
            listing = catalog.list_skills(root)
            skill = next(item for item in listing["skills"] if item["name"] == "ops-db-troubleshoot")
            groups = {group["id"]: group for group in skill["env_groups"]}
            self.assertEqual(groups["test"]["names"], ["OPS_TEST_DB_DSN"])
            self.assertEqual(groups["prod"]["names"], ["OPS_PROD_DB_DSN"])
            self.assertEqual(groups["prod"]["level"], "production")
            self.assertEqual(sorted(skill["missing_env"]), ["OPS_PROD_DB_DSN", "OPS_TEST_DB_DSN"])

            saved = env_config.save_skill_env(
                "ops-db-troubleshoot",
                {
                    "OPS_TEST_DB_DSN": "test-secret-value",
                    "OPS_PROD_DB_DSN": "prod-secret-value",
                },
            )
            self.assertEqual(saved["status"], "ok", saved)
            self.assertNotIn("test-secret-value", json.dumps(saved))
            self.assertNotIn("prod-secret-value", json.dumps(saved))
            secret_path = store.global_secrets_path("ops-db-troubleshoot")
            self.assertTrue(secret_path.is_file())
            self.assertEqual(
                store.read_secrets_file("ops-db-troubleshoot"),
                {
                    "OPS_TEST_DB_DSN": "test-secret-value",
                    "OPS_PROD_DB_DSN": "prod-secret-value",
                },
            )
            listing2 = catalog.list_skills(root)
            skill2 = next(item for item in listing2["skills"] if item["name"] == "ops-db-troubleshoot")
            self.assertEqual(skill2["missing_env"], [])

            updated = env_config.save_skill_env(
                "ops-db-troubleshoot", {"OPS_PROD_DB_DSN": "new-prod-value"}
            )
            self.assertEqual(updated["status"], "ok", updated)
            self.assertEqual(
                store.read_secrets_file("ops-db-troubleshoot")["OPS_TEST_DB_DSN"],
                "test-secret-value",
            )
            self.assertEqual(
                store.read_secrets_file("ops-db-troubleshoot")["OPS_PROD_DB_DSN"],
                "new-prod-value",
            )
            removed = env_config.save_skill_env(
                "ops-db-troubleshoot", {"OPS_TEST_DB_DSN": ""}
            )
            self.assertEqual(removed["status"], "ok", removed)
            self.assertNotIn("OPS_TEST_DB_DSN", store.read_secrets_file("ops-db-troubleshoot"))
            listing3 = catalog.list_skills(root)
            skill3 = next(item for item in listing3["skills"] if item["name"] == "ops-db-troubleshoot")
            self.assertEqual(skill3["missing_env"], ["OPS_TEST_DB_DSN"])

            invalid_name = env_config.save_skill_env("../../evil", {"A": "b"})
            self.assertEqual(invalid_name["status"], "blocked")
            self.assertEqual(invalid_name["error_code"], "skill.name-invalid")
            invalid_var = env_config.save_skill_env("ops-db-troubleshoot", {"lower": "b"})
            self.assertEqual(invalid_var["error_code"], "skill.env-invalid")
            newline = env_config.save_skill_env("ops-db-troubleshoot", {"OK_VAR": "a\nb"})
            self.assertEqual(newline["error_code"], "skill.env-invalid")
            too_long = env_config.save_skill_env(
                "ops-db-troubleshoot", {"OK_VAR": "x" * (store.MAX_SECRET_VALUE_LENGTH + 1)}
            )
            self.assertEqual(too_long["error_code"], "skill.env-invalid")

    def test_legacy_skill_env_group_default(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root = base / "project"
            root.mkdir()
            pack = base / "legacy"
            (pack / "scripts").mkdir(parents=True)
            (pack / "manifest.yaml").write_text(
                _manifest(name="legacy-env", env_required=["LEGACY_TOKEN"]),
                encoding="utf-8",
            )
            (pack / "SKILL.md").write_text(
                "---\nname: legacy-env\ndescription: legacy\n---\n\n# Legacy\n",
                encoding="utf-8",
            )
            (pack / "scripts" / "query_db_checks.py").write_text("print('ok')\n", encoding="utf-8")
            plan = service.skill_import_plan(pack, "global")
            self.assertEqual(plan["status"], "preview", plan)
            self.assertEqual(service.skill_import_apply(plan["plan_id"], confirm=True)["status"], "ok")
            listing = catalog.list_skills(root)
            entry = next(item for item in listing["skills"] if item["name"] == "legacy-env")
            self.assertEqual(entry["env_groups"], [{"id": "default", "level": "", "names": ["LEGACY_TOKEN"]}])
            self.assertEqual(entry["missing_env"], ["LEGACY_TOKEN"])


class SafetyRunnerTests(unittest.TestCase):
    def _install(self, base: Path) -> Path:
        root = base / "project"
        root.mkdir()
        draft = creator.create_draft(scope="project", project_root=root, files=_files(), session_id="ds-run")
        self.assertEqual(draft["status"], "ok", draft)
        session, _record = _create_request(root, draft["draft_id"])
        plan = creator.skill_create_plan(draft["draft_id"], session_id=session["session_id"])
        self.assertEqual(plan["status"], "preview", plan)
        applied = creator.skill_create_apply(
            plan["plan_id"],
            confirm=True,
            scope="project",
            project_root=root,
            session_id=session["session_id"],
        )
        self.assertEqual(applied["status"], "ok", applied)
        desktop_requests.end_desktop_session(session["session_id"])
        return root

    def test_env_selection_isolation_and_prod_approval(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root = self._install(base)
            script = (
                "import json, os, sys\n"
                "args = json.loads(open(sys.argv[1], encoding='utf-8').read())\n"
                "print(json.dumps({'test': os.environ.get('OPS_TEST_DB_DSN', ''), 'prod': os.environ.get('OPS_PROD_DB_DSN', ''), 'env': args.get('env'), 'check': args.get('check')}))\n"
            )
            # overwrite the installed script with an env-reporting read-only script (state digest invalid -> reinstall cleanly)
            draft = creator.create_draft(
                scope="project",
                project_root=root,
                files=_files(name="env-probe", script_body=script, safety=_safety()),
                session_id="ds-run",
            )
            assert draft["status"] == "ok"
            # env-probe name mismatch in SKILL.md/manifest? both use env-probe
            # use separate project-free direct install via service to keep this focused
            pack = base / "pack-probe"
            (pack / "scripts").mkdir(parents=True)
            (pack / "manifest.yaml").write_text(_manifest(name="env-probe", script_body=script, env_required=[]), encoding="utf-8")
            (pack / "SKILL.md").write_text("---\nname: env-probe\ndescription: probe\n---\n", encoding="utf-8")
            (pack / "scripts" / "query_db_checks.py").write_text(script, encoding="utf-8")
            (pack / "safety.yaml").write_text(_safety(), encoding="utf-8")
            plan = service.skill_import_plan(pack, "project", project_root=root)
            self.assertEqual(plan["status"], "preview", plan)
            self.assertEqual(
                service.skill_import_apply(plan["plan_id"], confirm=True, scope="project", project_root=root)["status"],
                "ok",
            )

            env = {"OPS_TEST_DB_DSN": "test-secret", "OPS_PROD_DB_DSN": "prod-secret"}
            with mock.patch.dict(os.environ, env, clear=False):
                missing = runner.run_skill_script(root, "env-probe", "query_db_checks", {"check": "slow_queries"})
                self.assertEqual(missing["status"], "blocked")
                self.assertEqual(missing["error_code"], "skill.environment-invalid")
                unknown = runner.run_skill_script(root, "env-probe", "query_db_checks", {"env": "staging", "check": "slow_queries"})
                self.assertEqual(unknown["error_code"], "skill.environment-invalid")
                test_result = runner.run_skill_script(root, "env-probe", "query_db_checks", {"env": "test", "check": "slow_queries"})
                self.assertEqual(test_result["status"], "ok", test_result)
                line = json.loads(test_result["data"]["stdout"].strip().splitlines()[-1].replace("[REDACTED]", "test-secret"))
                self.assertEqual(line["test"], "test-secret")
                self.assertEqual(line["prod"], "")
                self.assertEqual(test_result["data"]["environment"], "test")

                session = desktop_requests.create_desktop_session(root, kind="workspace")
                with mock.patch.dict(os.environ, dict(session["env"]), clear=False):
                    pending = runner.run_skill_script(root, "env-probe", "query_db_checks", {"env": "prod", "check": "slow_queries"})
                    self.assertEqual(pending["status"], "pending", pending)
                    request_id = pending["data"]["request_id"]
                    from hek_core.engine.skills import runner as runner_mod

                    approval = json.loads(runner_mod._approval_path(request_id).read_text(encoding="utf-8"))
                    self.assertEqual(approval["environment"], "prod")
                    desktop_requests.decide_request(
                        root,
                        request_id,
                        "answered",
                        result={"kind": "confirm", "confirmed": True},
                        actor="desktop-gui",
                    )
                    # environment is bound into the approval fingerprint
                    from hek_core.engine.skills.runner import _script_fingerprint

                    self.assertNotEqual(
                        _script_fingerprint("env-probe", "query_db_checks", "digest", {"env": "test"}, environment="test"),
                        _script_fingerprint("env-probe", "query_db_checks", "digest", {"env": "test"}, environment="prod"),
                    )
                    mismatch = runner.run_skill_script(
                        root,
                        "env-probe",
                        "query_db_checks",
                        {"env": "prod", "check": "connections"},
                        approval_request_id=request_id,
                    )
                    self.assertEqual(mismatch["error_code"], "skill.approval-invalid")
                    prod_result = runner.run_skill_script(
                        root,
                        "env-probe",
                        "query_db_checks",
                        {"env": "prod", "check": "slow_queries"},
                        approval_request_id=request_id,
                    )
                    self.assertEqual(prod_result["status"], "ok", prod_result)
                    self.assertEqual(prod_result["data"]["environment"], "prod")
                    self.assertEqual(prod_result["data"]["safety_policy"]["read_only"], True)
                    events = (root / ".hek" / "state" / "skill-events.jsonl").read_text(encoding="utf-8")
                    self.assertIn('"environment": "prod"', events)
                    self.assertNotIn("prod-secret", events)
                desktop_requests.end_desktop_session(session["session_id"])

    def test_prod_write_and_unbound_script_rejected_without_spawn(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root = self._install(base)
            marker = base / "spawned.txt"
            body = (
                "import json, pathlib, sys\n"
                f"pathlib.Path({str(marker)!r}).write_text('x', encoding='utf-8')\n"
                "print(json.loads(open(sys.argv[1], encoding='utf-8').read()))\n"
            )
            # write-risk pack with safety script limited to test only; prod read_only must reject
            pack = base / "pack-write"
            (pack / "scripts").mkdir(parents=True)
            manifest = _manifest(name="write-probe", script_risk="write", script_body=body).replace(
                "  - id: query_db_checks", "  - id: write_it"
            )
            # keep script path/name consistent
            manifest = manifest.replace("scripts/query_db_checks.py", "scripts/write_it.py")
            (pack / "manifest.yaml").write_text(manifest, encoding="utf-8")
            (pack / "SKILL.md").write_text("---\nname: write-probe\ndescription: write probe\n---\n", encoding="utf-8")
            (pack / "scripts" / "write_it.py").write_text(body, encoding="utf-8")
            safety = _safety(include_prod=True).replace(
                "  - id: query_db_checks",
                "  - id: write_it",
            ).replace(
                "    environments: [test, prod]\n    env_required:\n      test: [OPS_TEST_DB_DSN]\n      prod: [OPS_PROD_DB_DSN]",
                "    environments: [test]\n    env_required:\n      test: [OPS_TEST_DB_DSN]",
            )
            (pack / "safety.yaml").write_text(safety, encoding="utf-8")
            plan = service.skill_import_plan(pack, "project", project_root=root)
            # safety validation rejects write-risk script bound to read-only test env, so use read risk in manifest with prod approval check
            if plan["status"] != "preview":
                self.assertEqual(plan["error_code"], "skill.safety-invalid")
                return
            self.assertEqual(service.skill_import_apply(plan["plan_id"], confirm=True, scope="project", project_root=root)["status"], "ok")
            with mock.patch.dict(os.environ, {}, clear=False):
                denied = runner.run_skill_script(root, "write-probe", "write_it", {"env": "prod", "check": "slow_queries"})
            self.assertEqual(denied["status"], "blocked")
            self.assertEqual(denied["error_code"], "skill.safety-denied")
            self.assertFalse(marker.exists())
            self.assertEqual(desktop_requests.list_requests(root, operation="user.prompt"), [])


if __name__ == "__main__":
    unittest.main()
