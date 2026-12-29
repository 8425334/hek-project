from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tests.support import commit_all, git_repo, init_project, isolated_env

from hek_core.api.server import handle_message
from hek_core.engine.federation.binding import get_binding
from hek_core.engine.federation.coordinator import validate_governance_change
from hek_core.engine.lifecycle import service as lifecycle_service
from hek_core.mcp import call_tool, list_tools


class _CreateAdapter:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def diagnostics(self):
        return []

    def run(self, *arguments, cwd, isolated=False, timeout=None, cancel_check=None):
        args = list(arguments)
        self.calls.append(args)
        returncode = 0
        stderr = ""
        if args[:2] == ["new", "change"]:
            change = Path(cwd) / "openspec" / "changes" / args[2]
            change.mkdir(parents=True, exist_ok=True)
            (change / ".openspec.yaml").write_text(
                "schema: harness-engineering\n", encoding="utf-8"
            )
        else:
            returncode = 1
            stderr = "unexpected"
        return SimpleNamespace(
            returncode=returncode,
            stdout="" if returncode == 0 else stderr,
            stderr=stderr,
            duration_ms=1,
            timed_out=False,
            cancelled=False,
            truncated=False,
            command=["openspec", *args],
        )


class _ValidateAdapter:
    def __init__(self) -> None:
        self.calls: list[tuple[list[str], str]] = []

    def diagnostics(self):
        return []

    def run(self, *arguments, cwd, isolated=False, timeout=None, cancel_check=None):
        args = list(arguments)
        self.calls.append((args, str(cwd)))
        stdout = json.dumps(
            {
                "items": [{"id": args[1], "type": "change", "valid": True, "issues": []}],
                "summary": {"totals": {"items": 1, "passed": 1, "failed": 0}},
            }
        )
        return SimpleNamespace(
            returncode=0,
            stdout=stdout,
            stderr="",
            duration_ms=1,
            timed_out=False,
            cancelled=False,
            truncated=False,
            command=["openspec", *args],
        )


def _scaffold_artifacts(api: Path, web: Path) -> None:
    coord = api / "openspec" / "changes" / "add-search"
    (coord / "proposal.md").write_text("# add-search Proposal\n", encoding="utf-8")
    (coord / "tasks.md").write_text("- [ ] design requirement\n", encoding="utf-8")
    member = web / "openspec" / "changes" / "add-search-web"
    (member / "proposal.md").write_text("# add-search-web Proposal\n", encoding="utf-8")
    (member / "design.md").write_text("# add-search-web Design\n", encoding="utf-8")
    (member / "tasks.md").write_text("- [x] first\n- [ ] second\n", encoding="utf-8")
    spec = member / "specs" / "web" / "spec.md"
    spec.parent.mkdir(parents=True, exist_ok=True)
    spec.write_text("## ADDED Requirements\n", encoding="utf-8")


class RequirementServiceTests(unittest.TestCase):
    def _workspace(self, directory: str):
        base = Path(directory)
        api = base / "api"
        web = base / "web"
        init_project(api, unit_id="api", workspace_id="ws-req", primary=True, commit=True)
        init_project(web, unit_id="web", workspace_id="ws-req", primary=False, commit=True)
        return api, web

    def test_create_requirement_overview_and_operations(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            api, web = self._workspace(directory)
            adapter = _CreateAdapter()
            with patch.object(lifecycle_service, "OpenSpecAdapter", return_value=adapter):
                created = lifecycle_service.create_requirement(
                    api, "add-search", [str(web)], description="search across repos"
                )
            self.assertEqual(created["status"], "ok", created.get("errors"))
            self.assertEqual(created["requirement_id"], "add-search")
            self.assertEqual(
                created["members"],
                [
                    {
                        "unit_id": "web",
                        "change_id": "add-search-web",
                        "project_path": str(web.resolve()),
                    }
                ],
            )
            self.assertTrue(created["binding_synced"])
            binding = get_binding("ws-req")
            self.assertIsNotNone(binding)
            self.assertEqual(binding["primary_unit_id"], "api")
            self.assertEqual(
                sorted(unit["unit_id"] for unit in binding["units"]), ["api", "web"]
            )
            coordinator = api / "openspec" / "changes" / "add-search"
            member = web / "openspec" / "changes" / "add-search-web"
            self.assertTrue((coordinator / "governance.json").is_file())
            self.assertTrue((member / "governance.json").is_file())
            coord_governance = json.loads((coordinator / "governance.json").read_text(encoding="utf-8"))
            self.assertEqual(coord_governance["workspace"]["role"], "coordinator")
            self.assertTrue(coord_governance["workspace"]["skip_specs"])
            coord_config = (coordinator / ".openspec.yaml").read_text(encoding="utf-8")
            self.assertIn("skip_specs: true", coord_config)
            self.assertIn("schema: harness-engineering", coord_config)
            member_config = (member / ".openspec.yaml").read_text(encoding="utf-8")
            self.assertNotIn("skip_specs", member_config)
            member_governance = json.loads((member / "governance.json").read_text(encoding="utf-8"))
            self.assertEqual(member_governance["workspace"]["derived_from"], "add-search")
            self.assertEqual(member_governance["workspace"]["unit_id"], "web")
            self.assertTrue(validate_governance_change(api, "add-search")["ok"])

            _scaffold_artifacts(api, web)
            self.assertTrue(validate_governance_change(web, "add-search-web")["ok"])

            overview = lifecycle_service.requirement_overview(api)
            self.assertTrue(overview["multi_repo"])
            self.assertEqual(overview["workspace_id"], "ws-req")
            self.assertEqual(overview["primary_unit_id"], "api")
            self.assertEqual(overview["linked_change_ids"], ["add-search"])
            self.assertEqual(len(overview["requirements"]), 1)
            requirement = overview["requirements"][0]
            self.assertEqual(requirement["requirement_id"], "add-search")
            self.assertEqual(requirement["coordinator"]["change_id"], "add-search")
            self.assertEqual(requirement["members"][0]["change_id"], "add-search-web")
            self.assertEqual(requirement["members"][0]["status"], "active")
            self.assertEqual(requirement["tasks"], {"total": 3, "completed": 1, "pending": 2})
            self.assertEqual(requirement["next_phase"], "REVIEW")
            self.assertNotIn("approval_ok", requirement)
            self.assertTrue(requirement["governance_ok"])
            phases = {row["phase"]: row for row in requirement["phases"]}
            self.assertTrue(phases["DESIGN"]["ok"])
            self.assertTrue(phases["EXECUTE"]["ok"])
            self.assertFalse(phases["REVIEW"]["ok"])
            self.assertEqual(len(phases["REVIEW"]["results"]), 2)

            # Member project page sees the same requirement with its linked change.
            web_overview = lifecycle_service.requirement_overview(web)
            self.assertEqual(web_overview["linked_change_ids"], ["add-search-web"])
            self.assertEqual(
                web_overview["requirements"][0]["requirement_id"], "add-search"
            )

            design = lifecycle_service.check_requirement_phase(api, "add-search", "DESIGN")
            self.assertEqual(design["status"], "ok", design.get("diagnostics"))
            self.assertEqual(len(design["results"]), 2)
            execute = lifecycle_service.check_requirement_phase(api, "add-search", "EXECUTE")
            self.assertEqual(execute["status"], "ok", execute.get("errors"))
            self.assertEqual(len(execute["results"]), 2)

            validate_adapter = _ValidateAdapter()
            with patch.object(
                lifecycle_service, "OpenSpecAdapter", return_value=validate_adapter
            ):
                validated = lifecycle_service.validate_requirement(api, "add-search")
            self.assertEqual(validated["status"], "ok", validated.get("errors"))
            self.assertEqual(len(validated["results"]), 2)
            self.assertEqual(
                {(call[1], call[0][1]) for call in validate_adapter.calls},
                {(str(api.resolve()), "add-search"), (str(web.resolve()), "add-search-web")},
            )

            gate_calls: list[tuple[str, str]] = []

            def fake_gates_run(root, *, stage, tier, change_id=None, **kwargs):
                gate_calls.append((str(root), str(change_id)))
                return {
                    "status": "ok",
                    "report_path": f"openspec/changes/{change_id}/evidence/gates-{stage}.json",
                }

            with patch.object(
                lifecycle_service.gate_service, "gates_run", side_effect=fake_gates_run
            ):
                gates = lifecycle_service.run_requirement_gates(api, "add-search")
            self.assertEqual(gates["status"], "ok", gates.get("errors"))
            self.assertEqual(len(gates["results"]), 2)
            self.assertEqual(
                gate_calls,
                [(str(api.resolve()), "add-search"), (str(web.resolve()), "add-search-web")],
            )

            unconfirmed = lifecycle_service.archive_requirement(api, "add-search")
            self.assertEqual(unconfirmed["error_code"], "confirmation.required")

            archive_calls: list[tuple[str, str, bool]] = []

            def fake_archive(root, change_id, *, confirm=False, skip_specs=False):
                archive_calls.append((str(root), change_id, bool(skip_specs)))
                return {"status": "ok", "change_id": change_id, "archived": True}

            with patch.object(lifecycle_service, "archive_change", side_effect=fake_archive):
                archived = lifecycle_service.archive_requirement(
                    api, "add-search", confirm=True
                )
            self.assertEqual(archived["status"], "ok", archived.get("errors"))
            self.assertEqual(
                archive_calls,
                [
                    (str(web.resolve()), "add-search-web", False),
                    (str(api.resolve()), "add-search", True),
                ],
            )

            # A member archive failure stops before the coordinator is archived.
            archive_calls.clear()

            def failing_archive(root, change_id, *, confirm=False, skip_specs=False):
                archive_calls.append((str(root), change_id, bool(skip_specs)))
                return {
                    "status": "blocked",
                    "error_code": "lifecycle.phase-blocked",
                    "errors": ["gate evidence missing"],
                    "diagnostics": [],
                }

            with patch.object(lifecycle_service, "archive_change", side_effect=failing_archive):
                failed = lifecycle_service.archive_requirement(
                    api, "add-search", confirm=True
                )
            self.assertEqual(failed["status"], "blocked")
            self.assertEqual(len(archive_calls), 1)
            self.assertEqual(archive_calls[0][1], "add-search-web")

    def test_single_project_requirement_operations(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "single-req")
            init_project(root, unit_id="single-req", workspace_id="ws-single", commit=True)
            with patch.object(
                lifecycle_service, "OpenSpecAdapter", return_value=_CreateAdapter()
            ):
                created = lifecycle_service.create_requirement(root, "local-req", [])
            self.assertEqual(created["status"], "ok", created.get("errors"))
            self.assertEqual(created["requirement_id"], "local-req")
            self.assertEqual(created["members"], [])
            self.assertFalse(created["binding_synced"])
            self.assertTrue((root / "openspec" / "changes" / "local-req").is_dir())

            change = root / "openspec" / "changes" / "local-req"
            (change / "proposal.md").write_text("# Proposal\n", encoding="utf-8")
            (change / "design.md").write_text("# Design\n", encoding="utf-8")
            (change / "tasks.md").write_text("- [ ] task\n", encoding="utf-8")
            spec = change / "specs" / "core" / "spec.md"
            spec.parent.mkdir(parents=True, exist_ok=True)
            spec.write_text("## ADDED Requirements\n", encoding="utf-8")

            overview = lifecycle_service.requirement_overview(root)
            self.assertEqual(len(overview["requirements"]), 1)
            requirement = overview["requirements"][0]
            self.assertEqual(requirement["requirement_id"], "local-req")
            self.assertTrue(requirement["local"])
            self.assertEqual(len(requirement["projects"]), 1)
            self.assertEqual(requirement["projects"][0]["role"], "local")
            self.assertEqual(requirement["next_phase"], "REVIEW")
            self.assertEqual(requirement["tasks"], {"total": 1, "completed": 0, "pending": 1})

            with patch.object(
                lifecycle_service, "OpenSpecAdapter", return_value=_ValidateAdapter()
            ):
                validated = lifecycle_service.validate_requirement(root, "local-req")
            self.assertEqual(validated["status"], "ok", validated.get("errors"))
            self.assertEqual(validated["requirement_id"], "local-req")
            self.assertEqual(len(validated["results"]), 1)

            design = lifecycle_service.check_requirement_phase(root, "local-req", "DESIGN")
            self.assertEqual(design["status"], "ok", design.get("diagnostics"))
            self.assertEqual(len(design["results"]), 1)
            execute = lifecycle_service.check_requirement_phase(root, "local-req", "EXECUTE")
            self.assertEqual(execute["status"], "ok", execute.get("errors"))

            gate_calls: list[tuple[str, str]] = []

            def fake_gates(root_path, *, stage, tier, change_id=None, **kwargs):
                gate_calls.append((str(root_path), str(change_id)))
                return {"status": "ok", "report_path": "openspec/changes/local-req/evidence/gates-review.json"}

            with patch.object(
                lifecycle_service.gate_service, "gates_run", side_effect=fake_gates
            ):
                gates = lifecycle_service.run_requirement_gates(root, "local-req")
            self.assertEqual(gates["status"], "ok")
            self.assertEqual(gate_calls, [(str(root.resolve()), "local-req")])

            unconfirmed = lifecycle_service.archive_requirement(root, "local-req")
            self.assertEqual(unconfirmed["error_code"], "confirmation.required")
            archive_calls: list[tuple[str, str, bool]] = []

            def fake_archive(root_path, change_id, *, confirm=False, skip_specs=False):
                archive_calls.append((str(root_path), change_id, bool(skip_specs)))
                return {"status": "ok", "change_id": change_id, "archived": True}

            with patch.object(lifecycle_service, "archive_change", side_effect=fake_archive):
                archived = lifecycle_service.archive_requirement(
                    root, "local-req", confirm=True
                )
            self.assertEqual(archived["status"], "ok")
            self.assertEqual(
                archive_calls, [(str(root.resolve()), "local-req", False)]
            )

    def test_create_requirement_validation_errors(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            api, web = self._workspace(directory)
            other = git_repo(Path(directory) / "other")
            init_project(other, unit_id="other", workspace_id="ws-other", primary=True)
            wrong_ws = lifecycle_service.create_requirement(
                api, "add-search", [str(other)]
            )
            self.assertEqual(wrong_ws["error_code"], "workspace.membership-invalid")
            with patch.object(
                lifecycle_service, "OpenSpecAdapter", return_value=_CreateAdapter()
            ):
                created = lifecycle_service.create_requirement(
                    api, "add-search", [str(web)]
                )
            self.assertEqual(created["status"], "ok")
            duplicate = lifecycle_service.create_requirement(
                api, "add-search", [str(web)]
            )
            self.assertEqual(duplicate["error_code"], "spec.exists")

    def test_validate_requirement_draft_preview_is_read_only(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            api, web = self._workspace(directory)
            adapter = _CreateAdapter()
            single = {
                "change_id": "draft-single",
                "description": "single project draft",
                "goal": "ship draft",
                "summary": "discussed scope",
                "profile": "standard",
            }
            with patch.object(lifecycle_service, "OpenSpecAdapter", return_value=adapter):
                preview = lifecycle_service.validate_requirement_draft(api, single)
            self.assertEqual(preview["status"], "ok", preview.get("errors"))
            self.assertEqual(preview["change_id"], "draft-single")
            self.assertEqual(preview["mode"], "single")
            self.assertEqual(preview["effective_schema"], "harness-engineering")
            self.assertFalse((api / "openspec" / "changes" / "draft-single").exists())

            multi = {
                "change_id": "draft-multi",
                "description": "multi project draft",
                "summary": "discussed scope across repos",
                "profile": "strict",
                "workspace_id": "ws-req",
                "member_paths": [str(web)],
            }
            with patch.object(lifecycle_service, "OpenSpecAdapter", return_value=adapter):
                multi_preview = lifecycle_service.validate_requirement_draft(api, multi)
            self.assertEqual(multi_preview["status"], "ok", multi_preview.get("errors"))
            self.assertEqual(multi_preview["mode"], "multi")
            self.assertEqual(multi_preview["coordinator"]["change_id"], "draft-multi")
            self.assertEqual(
                multi_preview["member_changes"],
                [
                    {
                        "unit_id": "web",
                        "change_id": "draft-multi-web",
                        "path": str(web.resolve()),
                    }
                ],
            )
            self.assertFalse((api / "openspec" / "changes" / "draft-multi").exists())
            self.assertFalse((web / "openspec" / "changes" / "draft-multi-web").exists())

            invalid_cases = [
                ({**single, "change_id": "中文需求"}, "requirement.draft-invalid"),
                ({**single, "change_id": "archive"}, "requirement.draft-invalid"),
                ({**single, "change_id": "bad..id"}, "requirement.draft-invalid"),
                ({**single, "profile": "turbo"}, "requirement.draft-invalid"),
                ({**single, "unknown": 1}, "requirement.draft-invalid"),
                ({k: v for k, v in single.items() if k != "summary"}, "requirement.draft-invalid"),
                ({**single, "description": "x" * 2001}, "requirement.draft-invalid"),
                (
                    {**single, "profile": "simple", "member_paths": [str(web)]},
                    "workflow.simple-multi-repo-unsupported",
                ),
                (
                    {
                        "change_id": "draft-bad-member",
                        "description": "bad member",
                        "summary": "scope",
                        "member_paths": [str(Path(directory) / "missing")],
                    },
                    "project.root-missing",
                ),
            ]
            with patch.object(lifecycle_service, "OpenSpecAdapter", return_value=adapter):
                for draft, expected_code in invalid_cases:
                    with self.subTest(code=expected_code, draft=draft):
                        blocked = lifecycle_service.validate_requirement_draft(api, draft)
                        self.assertEqual(blocked["status"], "blocked")
                        self.assertEqual(blocked["error_code"], expected_code, blocked.get("errors"))

            conflict_dir = api / "openspec" / "changes" / "taken-draft"
            conflict_dir.mkdir(parents=True)
            with patch.object(lifecycle_service, "OpenSpecAdapter", return_value=adapter):
                conflict = lifecycle_service.validate_requirement_draft(
                    api,
                    {
                        "change_id": "taken-draft",
                        "description": "conflict",
                        "summary": "scope",
                    },
                )
            self.assertEqual(conflict["status"], "blocked")
            self.assertEqual(conflict["error_code"], "requirement.draft-conflict")

            uninitialized = git_repo(Path(directory) / "draft-uninit")
            with patch.object(lifecycle_service, "OpenSpecAdapter", return_value=adapter):
                uninit = lifecycle_service.validate_requirement_draft(
                    uninitialized,
                    {"change_id": "draft-x", "description": "d", "summary": "s"},
                )
            self.assertEqual(uninit["error_code"], "project.not-initialized")

            with patch.object(lifecycle_service, "OpenSpecAdapter", return_value=adapter):
                response = handle_message(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "lifecycle.requirement.draft",
                        "params": {"path": str(api), **single},
                    }
                )
            assert response is not None
            self.assertEqual(response["result"]["status"], "ok", response)
            self.assertEqual(response["result"]["data"]["change_id"], "draft-single")
            self.assertFalse((api / "openspec" / "changes" / "draft-single").exists())

            # Goal is forwarded to OpenSpec scaffold creation.
            create_adapter = _CreateAdapter()
            with patch.object(lifecycle_service, "OpenSpecAdapter", return_value=create_adapter):
                created = lifecycle_service.create_requirement(
                    api, "goal-draft", [], description="desc", goal="goal text"
                )
            self.assertEqual(created["status"], "ok", created.get("errors"))
            self.assertIn("--goal", create_adapter.calls[0])
            self.assertIn("goal text", create_adapter.calls[0])

    def test_requirement_propose_mcp_tool_creates_requirement_from_desktop_chat(self) -> None:
        from hek_core.engine import desktop_requests as dr

        with tempfile.TemporaryDirectory() as directory, isolated_env():
            api, web = self._workspace(directory)
            adapter = _CreateAdapter()
            args = {
                "path": str(api),
                "change_id": "mcp-created",
                "description": "draft from agent",
                "summary": "agreed scope",
                "profile": "standard",
                "workspace_id": "ws-req",
                "member_paths": [str(web)],
            }
            with patch.object(lifecycle_service, "OpenSpecAdapter", return_value=adapter):
                with patch.dict(os.environ, {}, clear=False):
                    os.environ.pop("HEK_DESKTOP_SESSION_ID", None)
                    os.environ.pop("HEK_DESKTOP_SESSION_TOKEN", None)
                    denied = call_tool(
                        "hek_requirement_propose", {**args, "confirm": True}
                    )
                self.assertEqual(denied["status"], "blocked")
                self.assertEqual(denied["error_code"], "desktop.channel-unavailable")
                session = dr.create_desktop_session(api, kind="workspace")
                env = {
                    "HEK_DESKTOP_SESSION_ID": session["session_id"],
                    "HEK_DESKTOP_SESSION_TOKEN": session["token"],
                }
                with patch.dict(os.environ, env, clear=False):
                    unconfirmed = call_tool("hek_requirement_propose", args)
                    self.assertEqual(unconfirmed["status"], "blocked")
                    self.assertEqual(unconfirmed["error_code"], "confirmation.required")
                    no_profile = call_tool(
                        "hek_requirement_propose",
                        {k: v for k, v in args.items() if k != "profile"}
                        | {"confirm": True},
                    )
                    self.assertEqual(no_profile["status"], "blocked")
                    self.assertEqual(
                        no_profile["error_code"], "requirement.profile-required"
                    )
                    created = call_tool(
                        "hek_requirement_propose", {**args, "confirm": True}
                    )
                    self.assertEqual(created["status"], "ok", created.get("errors"))
                    payload = created["data"]
                    self.assertEqual(created["operation"], "requirement.create")
                    self.assertEqual(payload["requirement_id"], "mcp-created")
                    self.assertEqual(payload["profile"], "standard")
                    self.assertEqual(payload["validation"]["mode"], "multi")
                    self.assertEqual(
                        [item["change_id"] for item in payload["members"]],
                        ["mcp-created-web"],
                    )
                    duplicate = call_tool(
                        "hek_requirement_propose", {**args, "confirm": True}
                    )
                    self.assertEqual(duplicate["status"], "blocked")
                    self.assertEqual(
                        duplicate["error_code"], "requirement.draft-conflict"
                    )
            self.assertTrue((api / "openspec" / "changes" / "mcp-created").is_dir())
            self.assertTrue(
                (web / "openspec" / "changes" / "mcp-created-web").is_dir()
            )
            coordinator = (
                api / "openspec" / "changes" / "mcp-created" / "governance.json"
            )
            self.assertTrue(coordinator.is_file())
            governance = json.loads(coordinator.read_text(encoding="utf-8"))
            self.assertEqual(governance["workflow"]["profile"], "standard")
            # No obsolete Desktop requirement draft request is queued.
            self.assertEqual(dr.list_requests(api, status="pending"), [])

    def test_requirement_api_and_mcp_tools(self) -> None:
        tool_names = {item["name"] for item in list_tools()}
        for name in (
            "hek_requirement_overview",
            "hek_requirement_propose",
            "hek_requirement_check_phase",
        ):
            self.assertIn(name, tool_names)
        for removed in (
            "hek_requirement_create",
            "hek_requirement_validate",
            "hek_requirement_run_gates",
            "hek_requirement_archive",
        ):
            self.assertNotIn(removed, tool_names)
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            api, web = self._workspace(directory)
            with patch.object(
                lifecycle_service, "OpenSpecAdapter", return_value=_CreateAdapter()
            ):
                denied = handle_message(
                    {
                        "jsonrpc": "2.0",
                        "id": 0,
                        "method": "lifecycle.requirement.create",
                        "params": {
                            "path": str(api),
                            "change_id": "add-search",
                            "member_paths": [str(web)],
                        },
                    }
                )
                assert denied is not None
                self.assertEqual(denied["error"]["code"], -32001)
                response_create = handle_message(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "lifecycle.requirement.create",
                        "params": {
                            "path": str(api),
                            "change_id": "add-search",
                            "member_paths": [str(web)],
                            "channel": "desktop-gui",
                        },
                    }
                )
                assert response_create is not None
                self.assertEqual(response_create["result"]["status"], "ok", response_create)
            overview_tool = call_tool("hek_requirement_overview", {"path": str(api)})
            self.assertEqual(overview_tool["status"], "ok")
            self.assertEqual(len(overview_tool["data"]["requirements"]), 1)
            response = handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "lifecycle.requirement.overview",
                    "params": {"path": str(web)},
                }
            )
            assert response is not None
            self.assertEqual(response["result"]["status"], "ok")
            self.assertEqual(
                response["result"]["data"]["linked_change_ids"], ["add-search-web"]
            )


if __name__ == "__main__":
    unittest.main()
