from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tests.support import create_change, init_project, isolated_env, write_execution_evidence

from hek_core.api.server import handle_message
from hek_core.contracts import validate
from hek_core.engine.gates.config import resolve_effective
from hek_core.engine.governance import (
    evaluate_requirement_governance,
    is_agent_protected_control_path,
)
from hek_core.engine.lifecycle import service as lifecycle_service
from hek_core.engine.workflow.profiles import resolve_workflow, workflow_view
from hek_core.engine.workflow.reflection import (
    reflection_digest,
    reflection_path,
    validate_reflection,
)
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
        encoded = ""
        if args[:2] == ["new", "change"]:
            change = Path(cwd) / "openspec" / "changes" / args[2]
            change.mkdir(parents=True, exist_ok=True)
            schema = "harness-engineering"
            if "--schema" in args:
                schema = args[args.index("--schema") + 1]
            (change / ".openspec.yaml").write_text(
                f"schema: {schema}\n" + ("skip_specs: true\n" if schema == "harness-quick" else ""),
                encoding="utf-8",
            )
            (change / "proposal.md").write_text("# proposal\n", encoding="utf-8")
            (change / "tasks.md").write_text("- [ ] 1.1 task\n", encoding="utf-8")
        elif args[:1] == ["archive"]:
            encoded = args[1]
        else:
            returncode = 1
            stderr = "unexpected"
        return SimpleNamespace(
            returncode=returncode,
            stdout=encoded if returncode == 0 else stderr,
            stderr=stderr,
            duration_ms=1,
            timed_out=False,
            cancelled=False,
            truncated=False,
            command=["openspec", *args],
        )

    def returned_stdout(self, args: list[str]) -> str:
        if args[:1] == ["archive"]:
            return json.dumps({"archived": args[1]})
        return ""


class _WrappedAdapter(_CreateAdapter):
    def run(self, *arguments, cwd, isolated=False, timeout=None, cancel_check=None):
        result = super().run(
            *arguments, cwd=cwd, isolated=isolated, timeout=timeout, cancel_check=cancel_check
        )
        if result.stdout and not result.stdout.startswith("{"):
            result.stdout = self.returned_stdout(list(arguments))
        return result


def _project(directory: str, name: str) -> Path:
    root = Path(directory) / name
    outcome = init_project(root, unit_id=name, workspace_id=f"ws-{name}", commit=True)
    assert outcome.get("status") == "ok", outcome
    return root


def _write_reflection(
    root: Path, change_id: str, stage: str, *, reviewed_digest: str | None = None
) -> Path:
    if reviewed_digest is None:
        reviewed_digest = reflection_digest(root, change_id, stage)
    payload = {
        "schema_version": 1,
        "kind": "reflection",
        "stage": stage,
        "change_id": change_id,
        "summary": f"{stage} reflection summary",
        "findings": [
            {
                "id": "F1",
                "category": "risk",
                "summary": "reviewed risk",
                "disposition": "accepted",
                "note": "accepted with evidence",
            }
        ],
        "acceptance_mapping": [
            {"criterion": "works", "verification": "unit tests"}
        ],
        "reviewed_digest": reviewed_digest,
    }
    path = reflection_path(root, change_id, stage)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _write_gate_report(root: Path, change_id: str, stage: str, tier: str) -> Path:
    effective = resolve_effective(root)["effective"]
    gates = []
    for gate in effective["gates"]:
        if not gate.get("enabled"):
            continue
        if stage not in gate.get("stages", []):
            continue
        gates.append(
            {
                "id": gate["id"],
                "status": "passed",
                "hard_gate": bool(gate.get("hard_gate")),
                "tier": gate.get("tier", "normal"),
                "duration_ms": 1,
                "exit_code": 0,
                "diagnostics": [],
            }
        )
    report = {
        "schema_version": 1,
        "kind": "gate-report",
        "stage": stage,
        "tier": tier,
        "change_id": change_id,
        "effective_config_digest": effective["effective_config_digest"],
        "started_at": "2026-01-01T00:00:00Z",
        "completed_at": "2026-01-01T00:00:01Z",
        "gates": gates,
        "summary": {"status": "passed", "hard_failures": 0, "soft_failures": 0, "skipped": 0},
    }
    path = root / "openspec" / "changes" / change_id / "evidence" / f"gates-{stage}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


class WorkflowProfileContractTests(unittest.TestCase):
    def test_workflow_and_reflection_schemas(self) -> None:
        workflow = {
            "profile": "standard",
            "selected_at": "2026-01-01T00:00:00Z",
            "selected_by": "desktop-gui",
            "history": [
                {"from": None, "to": "standard", "at": "2026-01-01T00:00:00Z", "actor": "desktop-gui"}
            ],
        }
        self.assertEqual(validate("workflow.v1", workflow), [])
        self.assertTrue(validate("workflow.v1", dict(workflow, profile="turbo")))
        governance = {"schema_version": 2, "change_id": "c1", "workflow": workflow}
        self.assertEqual(validate("governance.v2", governance), [])
        reflection = {
            "schema_version": 1,
            "kind": "reflection",
            "stage": "design",
            "change_id": "c1",
            "summary": "ok",
            "findings": [
                {
                    "id": "F1",
                    "category": "assumption",
                    "summary": "s",
                    "disposition": "resolved",
                    "note": "n",
                }
            ],
            "acceptance_mapping": [{"criterion": "c", "verification": "v"}],
            "reviewed_digest": "sha256:" + "a" * 64,
        }
        self.assertEqual(validate("reflection.v1", reflection), [])
        self.assertTrue(validate("reflection.v1", dict(reflection, findings=[])))

    def test_legacy_invalid_and_pin_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "resolve"
            change = create_change(root, "legacy", governance={"schema_version": 2, "change_id": "legacy"})
            legacy = resolve_workflow(change)
            self.assertTrue(legacy["valid"])
            self.assertEqual(legacy["profile"], "legacy")
            self.assertNotIn("approval_required", workflow_view(legacy))
            invalid = dict(governance := {"schema_version": 2, "change_id": "legacy", "workflow": {"profile": "turbo"}})
            (change / "governance.json").write_text(json.dumps(invalid), encoding="utf-8")
            resolved = resolve_workflow(change)
            self.assertFalse(resolved["valid"])
            self.assertIn("workflow.profile-invalid", [d["code"] for d in resolved["diagnostics"]])
            self.assertFalse(workflow_view(resolved)["valid"])


class WorkflowProfileLifecycleTests(unittest.TestCase):
    def test_simple_requirement_create_pin_and_phases(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _project(directory, "wf-simple")
            adapter = _WrappedAdapter()
            with patch.object(lifecycle_service, "OpenSpecAdapter", return_value=adapter):
                created = lifecycle_service.create_requirement(
                    root, "quick-fix", [], profile="simple", description="quick"
                )
            self.assertEqual(created["status"], "ok", created.get("errors"))
            self.assertEqual(adapter.calls[0][:2], ["new", "change"])
            self.assertIn("harness-quick", adapter.calls[0])
            governance = json.loads(
                (root / "openspec" / "changes" / "quick-fix" / "governance.json").read_text(encoding="utf-8")
            )
            self.assertEqual(governance["workflow"]["profile"], "simple")
            requirement = created["requirement"]
            self.assertEqual(requirement["workflow"]["profile"], "simple")
            self.assertEqual(requirement["workflow"]["active_phases"], ["PROPOSE", "EXECUTE", "ARCHIVE"])
            self.assertIsNone(requirement["next_phase"])
            # Inactive phase returns ok with informational diagnostic.
            design = lifecycle_service.check_requirement_phase(root, "quick-fix", "DESIGN")
            self.assertTrue(design["ok"], design["diagnostics"])
            codes = [d.get("code") for d in design["diagnostics"]]
            self.assertIn("workflow.phase-inactive", codes)
            # Design/specs/gates are not required for active simple phases.
            proposal = lifecycle_service.check_requirement_phase(root, "quick-fix", "PROPOSE")
            self.assertTrue(proposal["ok"], proposal["diagnostics"])
            execute = lifecycle_service.check_requirement_phase(root, "quick-fix", "EXECUTE")
            self.assertTrue(execute["ok"], execute["diagnostics"])
            archive = lifecycle_service.check_requirement_phase(root, "quick-fix", "ARCHIVE")
            self.assertTrue(archive["ok"], archive["diagnostics"])
            # Simple multi-repo is rejected before writing files.
            blocked = lifecycle_service.create_requirement(
                root, "quick-multi", [str(root)], profile="simple"
            )
            self.assertEqual(blocked["error_code"], "workflow.simple-multi-repo-unsupported")
            self.assertFalse((root / "openspec" / "changes" / "quick-multi").exists())

    def test_standard_reflection_gate_tier_and_digest_binding(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _project(directory, "wf-standard")
            change = create_change(root, "std-change")
            (change / "governance.json").write_text(
                json.dumps(
                    {
                        "schema_version": 2,
                        "change_id": "std-change",
                        "workflow": {
                            "profile": "standard",
                            "selected_at": "2026-01-01T00:00:00Z",
                            "selected_by": "desktop-gui",
                        },
                    }
                ),
                encoding="utf-8",
            )
            design_missing = lifecycle_service.check_requirement_phase(root, "std-change", "DESIGN")
            self.assertFalse(design_missing["ok"])
            self.assertIn("reflection.missing", [d["code"] for d in design_missing["diagnostics"]])
            _write_reflection(root, "std-change", "design")
            design_ok = lifecycle_service.check_requirement_phase(root, "std-change", "DESIGN")
            self.assertTrue(design_ok["ok"], design_ok["diagnostics"])
            execute = lifecycle_service.check_requirement_phase(root, "std-change", "EXECUTE")
            self.assertTrue(execute["ok"], execute["diagnostics"])
            self.assertNotIn("approval_required", execute["workflow"])
            # Task checkbox edits do not invalidate the design reflection.
            (change / "tasks.md").write_text("- [x] 1.1 task\n", encoding="utf-8")
            write_execution_evidence(root, "std-change", tasks=("1.1",))
            self.assertEqual(validate_reflection(root, "std-change", "design")["status"], "ok")
            # Fast gate report is below profile minimum normal.
            _write_gate_report(root, "std-change", "review", "fast")
            _write_reflection(root, "std-change", "review")
            below = lifecycle_service.check_requirement_phase(root, "std-change", "REVIEW")
            self.assertFalse(below["ok"])
            self.assertIn("gates.tier-below-profile", [d["code"] for d in below["diagnostics"]])
            # Normal gate report passes, but changing the gate report invalidates review reflection.
            _write_gate_report(root, "std-change", "review", "normal")
            stale_review = lifecycle_service.check_requirement_phase(root, "std-change", "REVIEW")
            self.assertFalse(stale_review["ok"])
            self.assertIn("reflection.stale", [d["code"] for d in stale_review["diagnostics"]])
            _write_reflection(root, "std-change", "review")
            review = lifecycle_service.check_requirement_phase(root, "std-change", "REVIEW")
            self.assertTrue(review["ok"], review["diagnostics"])
            # Editing design.md makes design reflection stale.
            (change / "design.md").write_text("# changed design\n", encoding="utf-8")
            stale_design = lifecycle_service.check_requirement_phase(root, "std-change", "DESIGN")
            self.assertFalse(stale_design["ok"])
            self.assertIn("reflection.stale", [d["code"] for d in stale_design["diagnostics"]])

    def test_strict_profile_and_governance_by_profile(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _project(directory, "wf-strict")
            change = create_change(root, "strict-change")
            (change / "governance.json").write_text(
                json.dumps(
                    {
                        "schema_version": 2,
                        "change_id": "strict-change",
                        "workflow": {
                            "profile": "strict",
                            "selected_at": "2026-01-01T00:00:00Z",
                            "selected_by": "desktop-gui",
                        },
                    }
                ),
                encoding="utf-8",
            )
            _write_reflection(root, "strict-change", "design")
            execute_ok = lifecycle_service.check_requirement_phase(root, "strict-change", "EXECUTE")
            self.assertTrue(execute_ok["ok"], execute_ok["diagnostics"])

            # Governance covers source edits with a complete active change in every profile.
            for profile in ("simple", "standard", "strict"):
                with tempfile.TemporaryDirectory() as sub:
                    project = _project(sub, f"gov-{profile}")
                    change = project / "openspec" / "changes" / f"gov-{profile}"
                    change.parent.mkdir(parents=True, exist_ok=True)
                    change.mkdir(exist_ok=True)
                    (change / "proposal.md").write_text("# p\n", encoding="utf-8")
                    (change / "tasks.md").write_text("- [ ] 1\n", encoding="utf-8")
                    if profile != "simple":
                        (change / "design.md").write_text("# d\n", encoding="utf-8")
                        spec = change / "specs" / "cap" / "spec.md"
                        spec.parent.mkdir(parents=True, exist_ok=True)
                        spec.write_text("## ADDED\n", encoding="utf-8")
                    (change / "governance.json").write_text(
                        json.dumps(
                            {
                                "schema_version": 2,
                                "change_id": change.name,
                                "workflow": {
                                    "profile": profile,
                                    "selected_at": "2026-01-01T00:00:00Z",
                                    "selected_by": "desktop-gui",
                                },
                            }
                        ),
                        encoding="utf-8",
                    )
                    source = project / "src" / "app.py"
                    source.parent.mkdir(parents=True, exist_ok=True)
                    source.write_text("print('x')\n", encoding="utf-8")
                    outcome = evaluate_requirement_governance(project)
                    self.assertNotEqual(outcome["status"], "failed", (profile, outcome))

            self.assertTrue(is_agent_protected_control_path("openspec/changes/x/governance.json"))
            self.assertTrue(is_agent_protected_control_path("openspec/changes/x/.openspec.yaml"))

    def test_run_pending_gates_runs_due_review_gates_once(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _project(directory, "wf-pending-gates")
            change = create_change(root, "gate-change")
            (change / "governance.json").write_text(
                json.dumps(
                    {
                        "schema_version": 2,
                        "change_id": "gate-change",
                        "workflow": {
                            "profile": "standard",
                            "selected_at": "2026-01-01T00:00:00Z",
                            "selected_by": "desktop-gui",
                        },
                    }
                ),
                encoding="utf-8",
            )
            _write_reflection(root, "gate-change", "design")
            # tasks.md still has an open task: EXECUTE is not finished, so no
            # review gate is run prematurely at the DESIGN boundary.
            early = lifecycle_service.run_pending_gates(root)
            self.assertEqual(early["status"], "skipped")
            self.assertEqual(early["runs"], [])
            (change / "tasks.md").write_text(
                "- [x] 1.1 First task\n- [x] 1.2 Second task\n", encoding="utf-8"
            )
            write_execution_evidence(root, "gate-change", tasks=("1.1", "1.2"))
            pending = lifecycle_service.run_pending_gates(root)
            self.assertEqual(pending["status"], "ok", pending.get("errors"))
            self.assertEqual(len(pending["runs"]), 1, pending)
            run = pending["runs"][0]
            self.assertEqual(
                (run["change_id"], run["stage"], run["tier"]),
                ("gate-change", "review", "normal"),
            )
            self.assertTrue(run["ok"], run)
            evidence = (
                root
                / "openspec"
                / "changes"
                / "gate-change"
                / "evidence"
                / "gates-review.json"
            )
            self.assertTrue(evidence.is_file())
            # Current evidence satisfies the phase: no gate is re-run.
            again = lifecycle_service.run_pending_gates(root)
            self.assertEqual(again["status"], "skipped")
            self.assertEqual(again["runs"], [])
            # Once review passes and reflection is written, sync becomes due.
            _write_reflection(root, "gate-change", "review")
            self.assertTrue(
                lifecycle_service.check_requirement_phase(root, "gate-change", "REVIEW")["ok"]
            )
            syncing = lifecycle_service.run_pending_gates(root)
            self.assertEqual(syncing["status"], "ok", syncing.get("errors"))
            self.assertEqual(len(syncing["runs"]), 1, syncing)
            self.assertEqual(syncing["runs"][0]["stage"], "sync")
            self.assertTrue(syncing["runs"][0]["ok"], syncing["runs"][0])

        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _project(directory, "wf-pending-simple")
            change = create_change(root, "simple-change")
            (change / "governance.json").write_text(
                json.dumps(
                    {
                        "schema_version": 2,
                        "change_id": "simple-change",
                        "workflow": {
                            "profile": "simple",
                            "selected_at": "2026-01-01T00:00:00Z",
                            "selected_by": "desktop-gui",
                        },
                    }
                ),
                encoding="utf-8",
            )
            # simple profile requires no gate stages at all.
            result = lifecycle_service.run_pending_gates(root)
            self.assertEqual(result["status"], "skipped")
            self.assertEqual(result["runs"], [])

    def test_upgrade_plan_apply_and_rejections(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _project(directory, "wf-upgrade")
            adapter = _WrappedAdapter()
            with patch.object(lifecycle_service, "OpenSpecAdapter", return_value=adapter):
                created = lifecycle_service.create_requirement(root, "up", [], profile="simple")
                self.assertEqual(created["status"], "ok", created.get("errors"))
                plan = lifecycle_service.plan_workflow_upgrade(root, "up", "standard")
                self.assertEqual(plan["status"], "preview", plan)
                applied = lifecycle_service.apply_workflow_upgrade(root, plan["plan_id"])
                self.assertEqual(applied["status"], "ok", applied)
            change = root / "openspec" / "changes" / "up"
            governance = json.loads((change / "governance.json").read_text(encoding="utf-8"))
            self.assertEqual(governance["workflow"]["profile"], "standard")
            self.assertEqual(governance["workflow"]["history"][-1]["from"], "simple")
            self.assertEqual(governance["workflow"]["history"][-1]["to"], "standard")
            openspec_yaml = (change / ".openspec.yaml").read_text(encoding="utf-8")
            self.assertIn("schema: harness-engineering", openspec_yaml)
            self.assertNotIn("skip_specs", openspec_yaml)
            downgrade = lifecycle_service.plan_workflow_upgrade(root, "up", "simple")
            self.assertEqual(downgrade["error_code"], "workflow.upgrade-invalid-transition")
            same = lifecycle_service.plan_workflow_upgrade(root, "up", "standard")
            self.assertEqual(same["error_code"], "workflow.upgrade-invalid-transition")
            strict_plan = lifecycle_service.plan_workflow_upgrade(root, "up", "strict")
            self.assertEqual(strict_plan["status"], "preview", strict_plan)
            strict_applied = lifecycle_service.apply_workflow_upgrade(root, strict_plan["plan_id"])
            self.assertEqual(strict_applied["status"], "ok", strict_applied)
            # Legacy change cannot be upgraded.
            legacy_change = create_change(root, "legacy-c")
            legacy_plan = lifecycle_service.plan_workflow_upgrade(root, "legacy-c", "standard")
            self.assertEqual(legacy_plan["error_code"], "workflow.upgrade-legacy-unsupported")

    def test_multi_repo_requirement_pins_profile_on_all_changes(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            api = base / "api"
            web = base / "web"
            init_project(api, unit_id="api", workspace_id="ws-multi-prof", primary=True, commit=True)
            init_project(web, unit_id="web", workspace_id="ws-multi-prof", primary=False, commit=True)
            adapter = _WrappedAdapter()
            with patch.object(lifecycle_service, "OpenSpecAdapter", return_value=adapter):
                created = lifecycle_service.create_requirement(
                    api, "multi-prof", [str(web)], profile="standard"
                )
            self.assertEqual(created["status"], "ok", created.get("errors"))
            for root, change_id in ((api, "multi-prof"), (web, "multi-prof-web")):
                payload = json.loads(
                    (root / "openspec" / "changes" / change_id / "governance.json").read_text(
                        encoding="utf-8"
                    )
                )
                self.assertEqual(payload["workflow"]["profile"], "standard", payload)
            self.assertEqual(created["requirement"]["workflow"]["profile"], "standard")

    def test_api_mcp_exposure_and_mcp_cannot_select_profile(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _project(directory, "wf-api")
            adapter = _WrappedAdapter()
            # Non-desktop profile selection is rejected.
            with patch.object(lifecycle_service, "OpenSpecAdapter", return_value=adapter):
                response = handle_message(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "lifecycle.requirement.create",
                        "params": {"path": str(root), "change_id": "api-c", "profile": "standard"},
                    }
                )
                assert response is not None
                self.assertIn("error", response)
                self.assertEqual(response["error"]["code"], -32001)
                response_desktop = handle_message(
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "lifecycle.requirement.create",
                        "params": {
                            "path": str(root),
                            "change_id": "api-c",
                            "profile": "simple",
                            "channel": "desktop",
                        },
                    }
                )
                assert response_desktop is not None
                self.assertEqual(response_desktop["result"]["status"], "ok", response_desktop)
            profile = call_tool("hek_workflow_profile", {"path": str(root), "change_id": "api-c"})
            self.assertEqual(profile["status"], "ok")
            self.assertEqual(profile["data"]["profile"], "simple")
            self.assertEqual(profile["data"]["workflow"]["active_phases"], ["PROPOSE", "EXECUTE", "ARCHIVE"])
            overview = call_tool("hek_requirement_overview", {"path": str(root)})
            requirement = overview["data"]["requirements"][0]
            self.assertEqual(requirement["workflow"]["profile"], "simple")
            self.assertIn("reflections", requirement)
            tools = {tool["name"]: tool for tool in list_tools()}
            self.assertIn("hek_workflow_profile", tools)
            self.assertIn("hek_requirement_propose", tools)
            self.assertNotIn("hek_requirement_create", tools)
            required_fields = tools["hek_requirement_propose"]["inputSchema"].get("required", [])
            self.assertIn("profile", required_fields)
            self.assertIn("confirm", required_fields)


if __name__ == "__main__":
    unittest.main()
