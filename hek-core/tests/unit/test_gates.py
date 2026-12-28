from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.support import (
    create_change,
    init_project,
    isolated_env,
    standard_approval_config,
)

from hek_core.contracts import validate
from hek_core.engine.approval import center as approval_center
from hek_core.engine.gates import service as gs
from hek_core.engine.gates.builtins import run_builtin
from hek_core.engine.gates.catalog import CatalogError, catalog, catalog_digest, detect_stacks, find_gate, manifests
from hek_core.engine.gates.config import config_digest, load_gates_config, load_preset, load_workspace_gates_config, plan_gates_config, resolve_effective, validate_config, workspace_gates_config_path, workspace_gates_root
from hek_core.engine.gates.runner import GatesRunCancelled, _execute_gate, run_gates, summarize, topological_order
from hek_core.engine.lifecycle.checks import check_gate_evidence, check_phase


def _python_project(directory: Path) -> Path:
    root = directory / "py-service"
    root.mkdir()
    init_project(root, unit_id="py-service", workspace_id="ws-py", facts={"name": "Py Service", "owner": "team", "commands": {"test": "true"}, "stack": ["python"]})
    (root / "pyproject.toml").write_text('[project]\nname = "py-service"\nversion = "1.0.0"\ndependencies = []\n', encoding="utf-8")
    src = root / "src" / "py_service"
    src.mkdir(parents=True)
    (src / "__init__.py").write_text("", encoding="utf-8")
    (src / "core.py").write_text('"""Core module."""\n\n\ndef add(left: int, right: int) -> int:\n    """Add two numbers."""\n    return left + right\n', encoding="utf-8")
    from tests.support import commit_all

    commit_all(root, "python fixture")
    return root


class GateCatalogTests(unittest.TestCase):
    def test_packages_and_full_gate_list(self) -> None:
        items = manifests()
        self.assertEqual(len(items), 76)
        self.assertEqual(len({item["id"] for item in items}), 76)
        by_group = {}
        for item in items:
            by_group.setdefault(item["domain"], []).append(item)
        self.assertEqual(len(by_group["common"]), 8)
        self.assertEqual(len(by_group["backend"]), 34)
        self.assertEqual(len(by_group["frontend"]), 34)
        java = [item for item in items if item["domain"] == "backend" and "java" in item["stacks"]]
        python_gates = [item for item in items if item["domain"] == "backend" and "python" in item["stacks"]]
        vue = [item for item in items if item["domain"] == "frontend" and "vue" in item["stacks"]]
        react = [item for item in items if item["domain"] == "frontend" and "react" in item["stacks"]]
        self.assertEqual((len(java), len(python_gates), len(vue), len(react)), (20, 14, 16, 18))
        for gate in items:
            self.assertEqual(validate("gate-manifest.v1", {key: value for key, value in gate.items() if key in (
                "id", "version", "title", "description", "domain", "stacks", "category", "status", "tier_default",
                "stages", "hard_gate_default", "configurable", "parameters", "path_scope", "runtime",
                "tool_requirements", "depends_on", "conflicts", "presets")}), [])

    def test_filters_and_unknown_fail_closed(self) -> None:
        payload = catalog(group="backend", stack="java")
        self.assertEqual(payload["groups"][0]["id"], "backend")
        self.assertEqual(payload["total_gates"], 20)
        self.assertTrue(all("java" in gate["id"] for gate in payload["groups"][0]["gates"]))
        common = catalog(group="common")
        self.assertEqual(common["total_gates"], 8)
        vue = catalog(group="frontend", stack="vue")
        self.assertTrue(all(gate["id"].startswith("frontend.vue.") for gate in vue["groups"][0]["gates"]))
        with self.assertRaises(CatalogError):
            catalog(group="unknown")
        with self.assertRaises(CatalogError):
            catalog(stack="cobol")
        with self.assertRaises(CatalogError):
            find_gate("common.does-not-exist")
        self.assertEqual(catalog_digest(), catalog_digest())
        self.assertIsNotNone(find_gate("common.sdd-quality")["runtime"]["entry"])

    def test_detect_stacks(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
            (root / "pom.xml").write_text("<project/>", encoding="utf-8")
            (root / "package.json").write_text(json.dumps({"dependencies": {"vue": "^3"}}), encoding="utf-8")
            detected = detect_stacks(root)
            pairs = {(item["domain"], item["stack"]) for item in detected["detected"]}
            self.assertEqual(pairs, {("backend", "python"), ("backend", "java"), ("frontend", "vue")})


class GateConfigTests(unittest.TestCase):
    def test_preset_and_defaults(self) -> None:
        preset = load_preset("standard")
        self.assertEqual(preset["defaults"]["coverage_minimum_percent"], 80)
        self.assertEqual(preset["defaults"]["java_max_parameters"], 4)
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _python_project(Path(directory))
            resolved = resolve_effective(root)
            self.assertFalse(resolved["blocked"])
            effective = resolved["effective"]
            ids = {gate["id"] for gate in effective["gates"] if gate["enabled"]}
            self.assertIn("common.sdd-quality", ids)
            self.assertIn("backend.python.syntax-compile", ids)
            self.assertNotIn("backend.java.compile-build", ids)
            coverage = next(gate for gate in effective["gates"] if gate["id"] == "backend.python.test-coverage")
            self.assertEqual(coverage["params"]["minimum_percent"], 80)
            self.assertTrue(effective["effective_config_digest"].startswith("sha256:"))

    def test_profile_stack_fallback_selects_java_gates(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "plain-java"
            root.mkdir()
            init_project(
                root,
                unit_id="plain-java",
                workspace_id="ws-java-plain",
                facts={"name": "Plain Java", "owner": "team", "commands": {"test": "true"}, "stack": ["java"]},
            )
            (root / "src").mkdir()
            (root / "src" / "Main.java").write_text("class Main {}\n", encoding="utf-8")
            effective = resolve_effective(root)["effective"]
            ids = {gate["id"] for gate in effective["gates"] if gate["enabled"]}
            self.assertIn("backend.java.requirement-governance", ids)
            self.assertIn("backend.java.compile-build", ids)
            from hek_core.engine.gates.builtins import java_requirement_governance

            result = java_requirement_governance({"root": str(root)})
            self.assertEqual(result["status"], "failed")
            self.assertIn("gates.governance-change-required", [item["code"] for item in result["diagnostics"]])

    def test_invalid_config_cases(self) -> None:
        errors = validate_config({"schema_version": 1, "preset": "standard", "gates": {}, "domains": {"backend": {"stack": "cobol"}}})
        self.assertTrue(any("unknown stack" in item for item in errors))
        errors = validate_config({"schema_version": 1, "preset": "nope", "gates": {}})
        self.assertTrue(errors)
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _python_project(Path(directory))
            unknown = resolve_effective(root, config={"schema_version": 1, "preset": "standard", "auto_detect": True, "gates": {"backend.python.nope": {"enabled": True}}})
            self.assertTrue(unknown["blocked"])
            self.assertIn("gates.unknown-gate", [item.code for item in unknown["diagnostics"]])
            bad_param = resolve_effective(root, config={"schema_version": 1, "preset": "standard", "auto_detect": True, "gates": {"backend.python.test-coverage": {"enabled": True, "params": {"minimum_percent": 150}}}})
            self.assertTrue(bad_param["blocked"])
            self.assertIn("gates.config-invalid", [item.code for item in bad_param["diagnostics"]])
            dependency = resolve_effective(
                root,
                config={
                    "schema_version": 1,
                    "preset": "standard",
                    "auto_detect": True,
                    "domains": {"frontend": {"stack": "vue"}},
                    "gates": {"frontend.vue.typecheck": {"enabled": False}},
                },
            )
            self.assertTrue(dependency["blocked"])
            self.assertTrue(any("depends on disabled" in item.message for item in dependency["diagnostics"]))

    def test_high_risk_gate_config_requires_gui_approval(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _python_project(Path(directory))
            config = {
                "schema_version": 1,
                "preset": "standard",
                "auto_detect": True,
                "gates": {"common.sdd-quality": {"enabled": False, "reason": "temporary"}},
            }
            resolved = resolve_effective(root, config=config)
            self.assertTrue(resolved["blocked"])
            self.assertIn("gates.approval-required", [item.code for item in resolved["diagnostics"]])
            self.assertTrue(resolved["high_risk"])
            planned = gs.gates_plan(root, config)
            self.assertEqual(planned["status"], "blocked")
            self.assertIn("gates.approval-required", [item["code"] for item in planned["diagnostics"]])
            digest = planned["config_digest"]
            with self.assertRaises(Exception):
                approval_center.approve_subject(root, scope="gate_config", subject_id="gates.yaml", approver_id="alice", requester="agent", channel="cli", digest=digest)
            approval_center.approve_subject(root, scope="gate_config", subject_id="gates.yaml", approver_id="alice", requester="agent", channel="desktop-gui", digest=digest)
            preview = gs.gates_plan(root, config)
            self.assertEqual(preview["status"], "preview")
            applied = gs.gates_apply(root, preview["plan_id"])
            self.assertEqual(applied["status"], "ok")
            self.assertEqual((root / ".hek/project/gates.yaml").exists(), True)
            self.assertIn("common.sdd-quality", (root / ".hek/project/gates.yaml").read_text(encoding="utf-8"))
            effective_after = resolve_effective(root)
            self.assertFalse(effective_after["blocked"])

    def test_relaxing_threshold_requires_approval(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _python_project(Path(directory))
            config = {
                "schema_version": 1,
                "preset": "standard",
                "auto_detect": True,
                "gates": {"backend.python.test-coverage": {"enabled": True, "params": {"minimum_percent": 50}}},
            }
            resolved = resolve_effective(root, config=config)
            self.assertTrue(resolved["blocked"])
            self.assertIn("relaxes parameter minimum_percent", json.dumps(resolved["high_risk"]))
            digest = config_digest(config)
            approval_center.approve_subject(root, scope="gate_config", subject_id="gates.yaml", approver_id="alice", requester="agent", channel="desktop-gui", digest=digest)
            after = resolve_effective(root, config=config)
            self.assertFalse(after["blocked"])

    def test_effective_digest_stable_and_sensitive(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _python_project(Path(directory))
            first = resolve_effective(root)["effective"]["effective_config_digest"]
            second = resolve_effective(root)["effective"]["effective_config_digest"]
            self.assertEqual(first, second)
            config = json.loads(json.dumps({"schema_version": 1, "preset": "standard", "auto_detect": True, "gates": {"backend.python.debug-log-cleanup": {"enabled": True, "tier": "normal"}}}))
            changed = resolve_effective(root, config=config)["effective"]["effective_config_digest"]
            self.assertNotEqual(first, changed)


class GateRunnerTests(unittest.TestCase):
    def test_hard_gate_failure_blocks_with_exit_code_2(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _python_project(Path(directory))
            (root / "src" / "py_service" / "broken.py").write_text("def broken(:\n", encoding="utf-8")
            outcome = run_gates(root, stage="review", tier="fast")
            self.assertEqual(outcome["status"], "blocked")
            self.assertEqual(outcome["exit_code"], 2)
            report = outcome["report"]
            self.assertEqual(validate("gate-report.v1", report), [])
            broken = next(item for item in report["gates"] if item["id"] == "backend.python.syntax-compile")
            self.assertEqual(broken["status"], "failed")
            self.assertEqual(report["summary"]["status"], "blocked")
            self.assertGreaterEqual(report["summary"]["hard_failures"], 1)
            self.assertEqual(outcome["report_path"], ".hek/state/gates/reports/" + Path(outcome["report_path"]).name)

    def test_soft_gate_failure_passes_with_warnings(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _python_project(Path(directory))
            failing = 'python -c "import sys; sys.exit(1)"'
            config = {
                "schema_version": 1,
                "preset": "standard",
                "auto_detect": True,
                "gates": {"backend.python.typecheck": {"enabled": True, "params": {"command": failing}}},
            }
            (root / ".hek/project/gates.yaml").write_text(
                "schema_version: 1\npreset: standard\nauto_detect: true\ngates:\n  backend.python.typecheck:\n    enabled: true\n    params:\n      command: 'python -c \"import sys; sys.exit(1)\"'\n",
                encoding="utf-8",
            )
            outcome = run_gates(root, stage="review", tier="normal")
            self.assertEqual(outcome["status"], "passed_with_warnings", outcome["report"]["gates"])
            self.assertEqual(outcome["exit_code"], 0)
            typecheck = next(item for item in outcome["report"]["gates"] if item["id"] == "backend.python.typecheck")
            self.assertEqual(typecheck["status"], "failed")
            self.assertFalse(typecheck["hard_gate"])
            self.assertEqual(outcome["report"]["summary"]["soft_failures"], 1)

    def test_skipped_and_missing_tool(self) -> None:
        result = summarize(
            [
                {"status": "passed", "hard_gate": True},
                {"status": "skipped", "hard_gate": True},
            ]
        )
        self.assertEqual(result, {"status": "passed", "hard_failures": 0, "soft_failures": 0, "skipped": 1})
        gate = {"id": "test.tool", "hard_gate": True, "tier": "fast", "runtime": {"type": "builtin"}, "tool_requirements": ["definitely-missing-tool-xyz"], "params": {}}
        with tempfile.TemporaryDirectory() as directory:
            outcome = _execute_gate(gate, Path(directory), "review")
        self.assertEqual(outcome["status"], "skipped")
        self.assertEqual(outcome["diagnostics"][0]["code"], "gates.tool-missing")

    def test_topological_order_and_cycle(self) -> None:
        gates = [
            {"id": "b", "depends_on": ["a"]},
            {"id": "a", "depends_on": []},
            {"id": "c", "depends_on": ["b"]},
        ]
        ordered, cycle = topological_order(gates)
        self.assertEqual([item["id"] for item in ordered], ["a", "b", "c"])
        self.assertEqual(cycle, [])
        cyclic = [{"id": "a", "depends_on": ["b"]}, {"id": "b", "depends_on": ["a"]}]
        _ordered, cycle = topological_order(cyclic)
        self.assertTrue(cycle)

    def test_custom_gate_command_and_pattern(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _python_project(Path(directory))
            config = {
                "schema_version": 1,
                "preset": "standard",
                "auto_detect": True,
                "custom_gates": [
                    {"id": "custom.hello", "title": "Hello", "command": 'python -c "print(\'HELLO\')"', "enabled": True, "tier": "fast", "hard_gate": True, "stages": ["review"]}
                ],
                "gates": {},
            }
            from hek_core.kernel.yaml import dump_yaml

            (root / ".hek/project/gates.yaml").write_text(dump_yaml(config), encoding="utf-8")
            outcome = run_gates(root, stage="review", tier="fast")
            custom = next(item for item in outcome["report"]["gates"] if item["id"] == "custom.hello")
            self.assertEqual(custom["status"], "passed")

    def test_cancelled_run(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _python_project(Path(directory))
            with self.assertRaises(GatesRunCancelled):
                run_gates(root, stage="review", tier="fast", cancel_check=lambda: True)

    def test_stack_builtins_java_vue_react(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            java_root = base / "java-service"
            java_root.mkdir()
            init_project(java_root, unit_id="java-service", workspace_id="ws-java", unit_kind="backend", facts={"name": "Java Service", "owner": "team", "commands": {"test": "true"}, "stack": ["java"]})
            (java_root / "pom.xml").write_text("<project><modelVersion>4.0.0</modelVersion></project>", encoding="utf-8")
            (java_root / "src/main/java/com/example").mkdir(parents=True)
            (java_root / "src/main/java/com/example/Demo.java").write_text(
                "package com.example;\n\n/** Demo class. */\npublic class Demo {\n    /** Add. */\n    public int add(int left, int right) {\n        return left + right;\n    }\n}\n",
                encoding="utf-8",
            )
            from tests.support import commit_all

            commit_all(java_root, "java fixture")
            java_outcome = run_gates(java_root, stage="review", tier="fast")
            self.assertEqual(java_outcome["summary"]["hard_failures"], 0, java_outcome["report"]["gates"])

            vue_root = base / "vue-app"
            vue_root.mkdir()
            init_project(vue_root, unit_id="vue-app", workspace_id="ws-vue", unit_kind="frontend", facts={"name": "Vue App", "owner": "team", "commands": {"test": "true"}, "stack": ["vue"]})
            (vue_root / "package.json").write_text(json.dumps({"name": "vue-app", "dependencies": {"vue": "^3.4.0"}}, ensure_ascii=False), encoding="utf-8")
            (vue_root / "src" / "views").mkdir(parents=True)
            (vue_root / "src" / "views" / "Home.vue").write_text(
                "<template><div><p v-if=\"loading\">Loading</p><p v-else-if=\"error\">Error</p><p v-else>Done</p></div></template>\n<script setup lang=\"ts\">const loading = false; const error = false;</script>\n",
                encoding="utf-8",
            )
            commit_all(vue_root, "vue fixture")
            vue_outcome = run_gates(vue_root, stage="review", tier="normal")
            self.assertEqual(vue_outcome["summary"]["hard_failures"], 0, vue_outcome["report"]["gates"])

            react_root = base / "react-app"
            react_root.mkdir()
            init_project(react_root, unit_id="react-app", workspace_id="ws-react", unit_kind="frontend", facts={"name": "React App", "owner": "team", "commands": {"test": "true"}, "stack": ["react"]})
            (react_root / "package.json").write_text(json.dumps({"name": "react-app", "dependencies": {"react": "^18.2.0"}}, ensure_ascii=False), encoding="utf-8")
            (react_root / "src" / "pages").mkdir(parents=True)
            (react_root / "src" / "pages" / "Home.tsx").write_text(
                "import { useEffect, useState } from 'react';\n\nexport function Home() {\n  const [loading, setLoading] = useState(false);\n  const error = null;\n  useEffect(() => { setLoading(false); }, []);\n  return <div>{loading ? 'Loading' : error ? 'Error' : 'Done'}</div>;\n}\n",
                encoding="utf-8",
            )
            commit_all(react_root, "react fixture")
            react_outcome = run_gates(react_root, stage="review", tier="normal")
            self.assertEqual(react_outcome["summary"]["hard_failures"], 0, react_outcome["report"]["gates"])


class RequirementGovernanceGateTests(unittest.TestCase):
    def _gate(self, outcome: dict, gate_id: str = "common.requirement-governance") -> dict:
        return next(item for item in outcome["report"]["gates"] if item["id"] == gate_id)

    def test_source_change_without_active_change_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _python_project(Path(directory))
            core = root / "src" / "py_service" / "core.py"
            core.write_text(core.read_text(encoding="utf-8") + "\n# ungoverned edit\n", encoding="utf-8")
            outcome = run_gates(root, stage="review", tier="normal")
            self.assertEqual(outcome["status"], "blocked")
            gate = self._gate(outcome)
            self.assertEqual(gate["status"], "failed")
            codes = [item["code"] for item in gate["diagnostics"]]
            self.assertIn("gates.governance-change-required", codes)
            self.assertIn("src/py_service/core.py", gate["message"])

    def test_source_change_requires_design_approval_when_configured(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _python_project(Path(directory))
            core = root / "src" / "py_service" / "core.py"
            core.write_text(core.read_text(encoding="utf-8") + "\n# governed edit\n", encoding="utf-8")
            create_change(root, "add-export")
            pending = run_gates(root, stage="review", tier="normal")
            self.assertEqual(pending["status"], "blocked")
            pending_gate = self._gate(pending)
            codes = [item["code"] for item in pending_gate["diagnostics"]]
            self.assertNotIn("gates.governance-change-required", codes)
            self.assertIn("approval.required", codes)

            preview = approval_center.preview_approval(
                root, scope="design", subject_id="add-export", requester="agent", change_id="add-export"
            )
            approval_center.approve_subject(
                root,
                scope="design",
                subject_id="add-export",
                approver_id="alice",
                requester="agent",
                channel="desktop-gui",
                change_id="add-export",
                expected_digest=preview["digest"],
            )
            outcome = run_gates(root, stage="review", tier="normal")
            gate = self._gate(outcome)
            self.assertEqual(gate["status"], "passed", gate["diagnostics"])
            self.assertNotEqual(outcome["status"], "blocked")

    def test_source_change_blocks_when_approval_config_missing(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _python_project(Path(directory))
            core = root / "src" / "py_service" / "core.py"
            core.write_text(core.read_text(encoding="utf-8") + "\n# governed edit\n", encoding="utf-8")
            create_change(root, "add-export")
            (root / ".hek" / "project" / "approval.yaml").unlink()
            outcome = run_gates(root, stage="review", tier="normal")
            self.assertEqual(outcome["status"], "blocked")
            gate = self._gate(outcome)
            codes = [item["code"] for item in gate["diagnostics"]]
            self.assertIn("approval.config-missing", codes)
            self.assertNotIn("gates.governance-change-required", codes)

    def test_incomplete_active_change_does_not_cover_source_change(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _python_project(Path(directory))
            core = root / "src" / "py_service" / "core.py"
            core.write_text(core.read_text(encoding="utf-8") + "\n# draft edit\n", encoding="utf-8")
            create_change(root, "draft-change", specs=(), include_design=False)
            outcome = run_gates(root, stage="review", tier="normal")
            self.assertEqual(outcome["status"], "blocked")
            gate = self._gate(outcome)
            codes = [item["code"] for item in gate["diagnostics"]]
            self.assertIn("governance.change-incomplete", codes)
            self.assertIn("gates.governance-change-required", codes)

    def test_clean_tree_reports_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _python_project(Path(directory))
            outcome = run_gates(root, stage="review", tier="normal")
            gate = self._gate(outcome)
            self.assertEqual(gate["status"], "skipped")
            self.assertEqual(gate["diagnostics"][0]["code"], "gates.skipped")

    def test_archived_change_covers_older_changes_only(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _python_project(Path(directory))
            core = root / "src" / "py_service" / "core.py"
            base = 1_700_000_000
            core.write_text(core.read_text(encoding="utf-8") + "\n# archived edit\n", encoding="utf-8")
            os.utime(core, (base, base))
            archived = root / "openspec" / "changes" / "archive" / "2026-01-01-old"
            archived.mkdir(parents=True)
            for relative, text in (
                ("proposal.md", "# old\n"),
                ("tasks.md", "- [x] done\n"),
                ("design.md", "# design\n"),
                ("specs/old/spec.md", "## old\n"),
            ):
                target = archived / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text, encoding="utf-8")
                os.utime(target, (base + 100, base + 100))
            covered = run_gates(root, stage="review", tier="normal")
            gate = self._gate(covered)
            self.assertEqual(gate["status"], "passed", gate["diagnostics"])
            self.assertIn("gates.archived-change", [item["code"] for item in gate["diagnostics"]])
            core.write_text(core.read_text(encoding="utf-8") + "\n# post-archive edit\n", encoding="utf-8")
            os.utime(core, (base + 200, base + 200))
            blocked = run_gates(root, stage="review", tier="normal")
            self.assertEqual(blocked["status"], "blocked")
            self.assertIn("gates.governance-change-required", [item["code"] for item in self._gate(blocked)["diagnostics"]])


class GateEvidenceTests(unittest.TestCase):
    def _project_with_change(self, directory: Path) -> Path:
        root = _python_project(directory)
        create_change(root, "add-export")
        return root

    def test_valid_report_passes_and_stale_or_forged_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = self._project_with_change(Path(directory))
            outcome = run_gates(root, stage="review", tier="fast", change_id="add-export")
            self.assertNotEqual(outcome["status"], "blocked", outcome["report"]["gates"])
            evidence = check_gate_evidence(root, "add-export", "review")
            self.assertTrue(evidence["ok"], evidence["diagnostics"])
            # Stale digest after config change
            report_path = root / "openspec" / "changes" / "add-export" / "evidence" / "gates-review.json"
            original = report_path.read_text(encoding="utf-8")
            (root / ".hek/project/gates.yaml").write_text(
                (root / ".hek/project/gates.yaml").read_text(encoding="utf-8").replace("preset: standard", "preset: standard\n"),
                encoding="utf-8",
            )
            # Change effective config digest by toggling a non-risk option (tier)
            from hek_core.kernel.yaml import dump_yaml, parse_yaml

            config = parse_yaml((root / ".hek/project/gates.yaml").read_text(encoding="utf-8"))
            config.setdefault("gates", {})["backend.python.debug-log-cleanup"] = {"enabled": True, "tier": "normal"}
            (root / ".hek/project/gates.yaml").write_text(dump_yaml(config), encoding="utf-8")
            stale = check_gate_evidence(root, "add-export", "review")
            self.assertFalse(stale["ok"])
            self.assertIn("gates.report-stale", [item["code"] for item in stale["diagnostics"]])
            # Restore config; forge summary/soft failure misreported as passed
            (root / ".hek/project/gates.yaml").write_text(dump_yaml({"schema_version": 1, "preset": "standard", "auto_detect": True, "gates": {}}), encoding="utf-8")
            rerun = run_gates(root, stage="review", tier="fast", change_id="add-export")
            self.assertNotEqual(rerun["status"], "blocked", rerun["report"]["gates"])
            forged_path = root / "openspec" / "changes" / "add-export" / "evidence" / "gates-review.json"
            forged = json.loads(forged_path.read_text(encoding="utf-8"))
            forged["gates"].append({"id": "backend.python.test-coverage", "status": "failed", "hard_gate": False, "tier": "normal", "duration_ms": 1, "exit_code": 1, "diagnostics": []})
            forged["summary"] = {"status": "passed", "hard_failures": 0, "soft_failures": 0, "skipped": forged["summary"]["skipped"]}
            forged_path.write_text(json.dumps(forged), encoding="utf-8")
            misreported = check_gate_evidence(root, "add-export", "review")
            self.assertFalse(misreported["ok"])
            codes = [item["code"] for item in misreported["diagnostics"]]
            self.assertIn("gates.report-invalid", codes)

    def test_legacy_report_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = self._project_with_change(Path(directory))
            evidence_dir = root / "openspec" / "changes" / "add-export" / "evidence"
            evidence_dir.mkdir(parents=True, exist_ok=True)
            (evidence_dir / "fitness-report.json").write_text(json.dumps({"kind": "fitness-report", "passed": True}), encoding="utf-8")
            result = check_gate_evidence(root, "add-export", "review")
            self.assertFalse(result["ok"])
            self.assertIn("gates.legacy-report-rejected", [item["code"] for item in result["diagnostics"]])

    def test_check_phase_requires_approval_and_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = self._project_with_change(Path(directory))
            create_change(root, "add-export")
            design_phase = check_phase(root, "add-export", "DESIGN")
            self.assertTrue(design_phase["ok"], design_phase["diagnostics"])
            execute_before = check_phase(root, "add-export", "EXECUTE")
            self.assertFalse(execute_before["ok"])
            self.assertIn("approval.required", [item["code"] for item in execute_before["diagnostics"]])
            preview = approval_center.preview_approval(root, scope="design", subject_id="add-export", requester="agent", change_id="add-export")
            approval_center.approve_subject(root, scope="design", subject_id="add-export", approver_id="alice", requester="agent", channel="desktop-gui", change_id="add-export", expected_digest=preview["digest"])
            execute_after = check_phase(root, "add-export", "EXECUTE")
            self.assertTrue(execute_after["ok"], execute_after["diagnostics"])
            review_missing = check_phase(root, "add-export", "REVIEW")
            self.assertFalse(review_missing["ok"])
            run_gates(root, stage="review", tier="fast", change_id="add-export")
            review_ok = check_phase(root, "add-export", "REVIEW")
            self.assertTrue(review_ok["ok"], review_ok["diagnostics"])


if __name__ == "__main__":
    unittest.main()


class GlobalGatesManagementTests(unittest.TestCase):
    def _soft_gate_id(self) -> str:
        for gate in manifests():
            if gate["domain"] == "backend" and "python" in gate.get("stacks", []) and not gate.get("hard_gate_default"):
                return str(gate["id"])
        raise AssertionError("no soft python gate in catalog")

    def test_global_layer_merge_sources_and_project_override(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _python_project(Path(directory))
            base = resolve_effective(root)
            self.assertFalse(base["blocked"])
            self.assertTrue(all(g.get("source") == "default" for g in base["effective"]["gates"]))
            soft_id = self._soft_gate_id()
            gate_def = find_gate(soft_id)
            global_config = {
                "schema_version": 1,
                "preset": "standard",
                "auto_detect": True,
                "gates": {soft_id: {"enabled": True, "tier": "fast", "hard_gate": False, "params": {}}},
            }
            planned = gs.global_gates_plan(global_config)
            self.assertEqual(planned["status"], "preview", planned.get("errors"))
            applied = gs.global_gates_apply(planned["plan_id"])
            self.assertEqual(applied["status"], "ok", applied.get("errors"))
            self.assertTrue((gs.global_gates_root() / "gates.yaml").is_file())
            after = resolve_effective(root)
            gate = next(g for g in after["effective"]["gates"] if g["id"] == soft_id)
            self.assertEqual(gate["source"], "global")
            self.assertEqual(gate["tier"], "fast")
            # Project override wins over global for the same gate.
            project_cfg = load_gates_config(root)
            project_cfg["gates"] = {soft_id: {"enabled": True, "tier": "normal", "hard_gate": False}}
            override = resolve_effective(root, config=project_cfg, require_approval=False)
            gate = next(g for g in override["effective"]["gates"] if g["id"] == soft_id)
            self.assertEqual(gate["source"], "project")
            self.assertEqual(gate["tier"], "normal")
            # Global config cannot define custom gates.
            bad = {"schema_version": 1, "preset": "standard", "custom_gates": [{"id": "custom.x"}]}
            blocked = gs.global_gates_plan(bad)
            self.assertEqual(blocked["status"], "blocked")
            self.assertTrue(any("custom_gates" in str(e) for e in blocked.get("errors", [])))
            # The gate catalog remains available and unchanged for the project.
            self.assertTrue(any(g["id"] == gate_def["id"] for g in manifests()))

    def test_global_high_risk_requires_desktop_gui_approval(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _python_project(Path(directory))
            config = {
                "schema_version": 1,
                "preset": "standard",
                "auto_detect": True,
                "gates": {"common.sdd-quality": {"enabled": False}},
            }
            blocked = gs.global_gates_plan(config)
            self.assertEqual(blocked["status"], "blocked")
            digest = blocked["config_digest"]
            self.assertTrue(blocked["high_risk"])
            self.assertTrue(any("gates.approval-required" in str(e) for e in blocked["errors"]))
            resolved_blocked = resolve_effective(root, global_config=config)
            self.assertTrue(resolved_blocked["blocked"])
            self.assertIn("gates.approval-required", [d.code for d in resolved_blocked["diagnostics"]])
            cli_attempt = gs.approve_global_gate_config(digest, "alice", channel="cli")
            self.assertEqual(cli_attempt["status"], "blocked")
            approved = gs.approve_global_gate_config(digest, "alice", channel="desktop-gui")
            self.assertEqual(approved["status"], "ok")
            preview = gs.global_gates_plan(config)
            self.assertEqual(preview["status"], "preview", preview.get("errors"))
            applied = gs.global_gates_apply(preview["plan_id"])
            self.assertEqual(applied["status"], "ok", applied.get("errors"))
            self.assertFalse(resolve_effective(root)["blocked"])

    def test_overview_and_report_history(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _python_project(Path(directory))
            outcome = gs.gates_run(root, stage="review", tier="fast")
            self.assertIn(outcome["status"], ("passed", "passed_with_warnings", "blocked"))
            overview = gs.gates_overview(root)
            self.assertEqual(overview["status"], "ok")
            self.assertIsInstance(overview["effective"]["gates"], list)
            self.assertTrue(any(g.get("source") for g in overview["effective"]["gates"]))
            self.assertIn("latest_reports", overview)
            reports = gs.list_gate_reports(root)
            self.assertTrue(reports)
            report_path = reports[0]["path"]
            read = gs.read_gate_report(root, report_path)
            self.assertEqual(read["status"], "ok")
            self.assertEqual(read["report"]["kind"], "gate-report")
            self.assertEqual(gs.read_gate_report(root, "../outside.json")["status"], "blocked")
            self.assertEqual(gs.global_gates_get()["status"], "ok")


class WorkspaceGatesLayerTests(unittest.TestCase):
    def _soft_gate_id(self) -> str:
        for gate in manifests():
            if gate["domain"] == "backend" and "python" in gate.get("stacks", []) and not gate.get("hard_gate_default"):
                return str(gate["id"])
        raise AssertionError("no soft python gate in catalog")

    def test_workspace_layer_storage_validation_and_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _python_project(Path(directory))
            soft_id = self._soft_gate_id()
            # Invalid workspace ids are rejected and cannot escape the global dir.
            bad_get = gs.workspace_gates_get("../escape")
            self.assertEqual(bad_get["status"], "blocked")
            self.assertIsNotNone(bad_get["error"])
            with self.assertRaises(gs.GatesConfigError):
                workspace_gates_root("../escape")
            with self.assertRaises(gs.GatesConfigError):
                workspace_gates_config_path("Bad_ID")
            self.assertEqual(gs.workspace_gates_plan("../escape", {"schema_version": 1})["status"], "blocked")
            # Default get shape.
            empty_get = gs.workspace_gates_get("ws-py")
            self.assertEqual(empty_get["status"], "ok")
            self.assertFalse(empty_get["present"])
            self.assertEqual(empty_get["config"]["gates"], {})
            self.assertTrue(empty_get["digest"].startswith("sha256:"))
            # custom_gates are rejected in the workspace layer.
            bad = {
                "schema_version": 1,
                "preset": "standard",
                "custom_gates": [{"id": "custom.ws"}],
            }
            blocked = gs.workspace_gates_plan("ws-py", bad)
            self.assertEqual(blocked["status"], "blocked")
            self.assertTrue(any("custom_gates" in str(e) for e in blocked.get("errors", [])))
            self.assertFalse(workspace_gates_config_path("ws-py").is_file())
            # Baseline without workspace_id is unchanged (defaults only).
            base = resolve_effective(root)
            self.assertFalse(base["blocked"])
            self.assertNotIn("workspace_config_digest", base)
            baseline_digest = base["effective"]["effective_config_digest"]
            # Workspace layer applies when workspace_id is passed.
            ws_config = {
                "schema_version": 1,
                "preset": "standard",
                "auto_detect": True,
                "gates": {soft_id: {"enabled": True, "tier": "fast", "hard_gate": False, "params": {}}},
            }
            planned = gs.workspace_gates_plan("ws-py", ws_config)
            self.assertEqual(planned["status"], "preview", planned.get("errors"))
            applied = gs.workspace_gates_apply("ws-py", planned["plan_id"])
            self.assertEqual(applied["status"], "ok", applied.get("errors"))
            config_path = workspace_gates_config_path("ws-py")
            self.assertTrue(config_path.is_file())
            self.assertEqual(load_workspace_gates_config("ws-py")["gates"][soft_id]["tier"], "fast")
            ws_resolved = resolve_effective(root, workspace_id="ws-py")
            self.assertFalse(ws_resolved["blocked"])
            self.assertIn("workspace_config_digest", ws_resolved)
            self.assertNotEqual(ws_resolved["effective"]["effective_config_digest"], baseline_digest)
            gate = next(g for g in ws_resolved["effective"]["gates"] if g["id"] == soft_id)
            self.assertEqual(gate["source"], "workspace")
            self.assertEqual(gate["tier"], "fast")
            # Global layer sits below workspace.
            global_config = {
                "schema_version": 1,
                "preset": "standard",
                "auto_detect": True,
                "gates": {soft_id: {"enabled": True, "tier": "deep", "hard_gate": False, "params": {}}},
            }
            g_plan = gs.global_gates_plan(global_config)
            self.assertEqual(g_plan["status"], "preview", g_plan.get("errors"))
            self.assertEqual(gs.global_gates_apply(g_plan["plan_id"])["status"], "ok")
            with_global = resolve_effective(root, workspace_id="ws-py")
            gate = next(g for g in with_global["effective"]["gates"] if g["id"] == soft_id)
            self.assertEqual(gate["source"], "workspace")
            self.assertEqual(gate["tier"], "fast")
            # Project layer overrides workspace.
            project_cfg = load_gates_config(root)
            project_cfg["gates"] = {soft_id: {"enabled": True, "tier": "normal", "hard_gate": False}}
            project_resolved = resolve_effective(
                root, config=project_cfg, workspace_id="ws-py", require_approval=False
            )
            gate = next(g for g in project_resolved["effective"]["gates"] if g["id"] == soft_id)
            self.assertEqual(gate["source"], "project")
            self.assertEqual(gate["tier"], "normal")
            # Overview/status expose workspace layer info only when workspace_id is passed.
            overview = gs.gates_overview(root, workspace_id="ws-py")
            self.assertEqual(overview["status"], "ok")
            self.assertIsNotNone(overview["workspace_config"])
            self.assertTrue(overview["workspace_config_digest"].startswith("sha256:"))
            plain_overview = gs.gates_overview(root)
            self.assertIsNone(plain_overview["workspace_config"])
            self.assertIsNone(plain_overview["workspace_config_digest"])
            status = gs.gates_status(root, workspace_id="ws-py")
            self.assertFalse(status["blocked"])
            self.assertIn("workspace_config_digest", status)
            run = gs.gates_run(root, stage="review", tier="fast", workspace_id="ws-py")
            self.assertIn(run["status"], ("passed", "passed_with_warnings", "blocked"))
            if run.get("report"):
                self.assertIsNotNone(run["report"].get("effective_config_digest"))

    def test_workspace_high_risk_requires_desktop_gui_approval(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _python_project(Path(directory))
            config = {
                "schema_version": 1,
                "preset": "standard",
                "auto_detect": True,
                "gates": {"common.sdd-quality": {"enabled": False}},
            }
            blocked = gs.workspace_gates_plan("ws-py", config)
            self.assertEqual(blocked["status"], "blocked")
            digest = blocked["config_digest"]
            self.assertTrue(digest and digest.startswith("sha256:"))
            self.assertTrue(blocked["high_risk"])
            self.assertEqual(blocked["high_risk"][0]["layer"], "workspace")
            self.assertTrue(any("gates.approval-required" in str(e) for e in blocked["errors"]))
            resolved_blocked = resolve_effective(root, workspace_id="ws-py", workspace_config=config)
            self.assertTrue(resolved_blocked["blocked"])
            self.assertIn("gates.approval-required", [d.code for d in resolved_blocked["diagnostics"]])
            self.assertIn("workspace_config_digest", resolved_blocked)
            # Non-GUI channels are rejected by the approval entry.
            cli_attempt = gs.approve_workspace_gate_config("ws-py", digest, "alice", channel="cli")
            self.assertEqual(cli_attempt["status"], "blocked")
            self.assertEqual(cli_attempt["error_code"], "gates.approval-channel")
            self.assertEqual(gs.approve_workspace_gate_config("bad id", digest, "alice")["status"], "blocked")
            approved = gs.approve_workspace_gate_config("ws-py", digest, "alice", channel="desktop-gui")
            self.assertEqual(approved["status"], "ok")
            self.assertEqual(approved["approval"]["subject_id"], "workspace-gates.yaml")
            # Approval is scoped to the workspace: another workspace is still blocked.
            other_blocked = gs.workspace_gates_plan("ws-other", config)
            self.assertEqual(other_blocked["status"], "blocked")
            preview = gs.workspace_gates_plan("ws-py", config)
            self.assertEqual(preview["status"], "preview", preview.get("errors"))
            applied = gs.workspace_gates_apply("ws-py", preview["plan_id"])
            self.assertEqual(applied["status"], "ok", applied.get("errors"))
            self.assertFalse(resolve_effective(root, workspace_id="ws-py")["blocked"])
            # Changing the digest invalidates the earlier approval.
            changed = dict(config)
            changed["gates"] = {
                "common.sdd-quality": {"enabled": False, "tier": "fast"},
            }
            changed_blocked = gs.workspace_gates_plan("ws-py", changed)
            self.assertEqual(changed_blocked["status"], "blocked")
            self.assertNotEqual(changed_blocked["config_digest"], digest)
            # Applying an unknown plan fails without writing.
            missing = gs.workspace_gates_apply("ws-py", "nonexistent-plan")
            self.assertEqual(missing["status"], "error")
            self.assertEqual(missing.get("error_code"), "operation.not-found")
