from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tests.support import create_change, init_project, isolated_env, write_execution_evidence

from hek_core.engine.context import (
    cache_stats,
    context_fingerprint,
    load_context_index,
    record_cache_event,
    resolve_context,
    validate_context_impact,
)
from hek_core.engine.lessons import (
    approve_lesson_candidate,
    create_lesson_candidate,
    preflight_lessons,
    record_failure,
    record_lesson_decision,
    retrieve_lessons,
    validate_lesson_closure,
)
from hek_core.engine.lifecycle import service as lifecycle_service
from hek_core.engine.lifecycle.execution import validate_execution_evidence
from hek_core.engine.gates.runner import run_gates
from hek_core.engine.workflow.reflection import reflection_digest, reflection_path
from hek_core.engine.workflow.self_refine import (
    load_self_refine_policy,
    validate_self_refine,
)
from hek_core.mcp import call_tool


def _project(directory: str, name: str) -> Path:
    root = Path(directory) / name
    outcome = init_project(root, unit_id=name, workspace_id=f"ws-{name}", commit=True)
    assert outcome.get("status") == "ok", outcome
    return root


class ContextEngineTests(unittest.TestCase):
    def test_resolve_context_orders_modules_and_enforces_budget(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _project(directory, "ctx-project")
            index_path = root / ".hek" / "context" / "ai.json"
            index = json.loads(index_path.read_text(encoding="utf-8"))
            for relative in ("src/py/AI.md", "src/py/service/AI.md", "src/web/AI.md"):
                target = root / ".hek" / "context" / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(f"# {relative}\n", encoding="utf-8")
            index["modules"] = [
                {"path": ".", "summary": "root", "context": ".hek/context/AI.md", "read_when": []},
                {"path": "src/py", "summary": "python", "context": ".hek/context/src/py/AI.md", "read_when": ["payment"]},
                {"path": "src/py/service", "summary": "service", "context": ".hek/context/src/py/service/AI.md", "read_when": ["service"]},
                {"path": "src/web", "summary": "web", "context": ".hek/context/src/web/AI.md", "read_when": ["ui"]},
            ]
            index_path.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
            resolved = resolve_context(root, targets=["src/py/service/order.py"], keywords=["ui"])
            self.assertEqual(resolved["status"], "ok", resolved["diagnostics"])
            paths = [item["path"] for item in resolved["files"]]
            self.assertEqual(paths[0], ".hek/context/AI.md")
            self.assertLess(paths.index(".hek/context/src/py/AI.md"), paths.index(".hek/context/src/py/service/AI.md"))
            self.assertIn(".hek/context/src/web/AI.md", paths)
            self.assertGreater(resolved["input_bytes"], 0)
            self.assertTrue(load_context_index(root)["ok"])
            # Budget violation fails closed.
            index["budget"]["max_input_bytes"] = 10
            index_path.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
            over = resolve_context(root, targets=["src/py/service/order.py"])
            self.assertEqual(over["status"], "blocked")
            self.assertIn("context.budget", [item["code"] for item in over["diagnostics"]])
            # Invalid module (missing root module, escaping path) fails validation.
            index["modules"] = [{"path": "../escape", "summary": "bad", "context": ".hek/context/AI.md", "read_when": []}]
            index_path.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
            self.assertFalse(load_context_index(root)["ok"])

    def test_fingerprint_and_cache_stats(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _project(directory, "cache-project")
            first = context_fingerprint(root)
            second = context_fingerprint(root)
            self.assertEqual(first["prefix_digest"], second["prefix_digest"])
            ai_md = root / ".hek" / "context" / "AI.md"
            ai_md.write_text(ai_md.read_text(encoding="utf-8") + "\n- extra\n", encoding="utf-8")
            self.assertNotEqual(first["prefix_digest"], context_fingerprint(root)["prefix_digest"])
            record_cache_event(root, "hit", prefix_digest=first["prefix_digest"])
            record_cache_event(root, "miss", prefix_digest=first["prefix_digest"])
            record_cache_event(root, "bypass")
            stats = cache_stats(root)
            self.assertEqual(stats["counts"], {"hit": 1, "miss": 1, "bypass": 1})
            self.assertAlmostEqual(stats["hit_rate"], 0.5)
            self.assertFalse(stats["meets_target"])
            with self.assertRaises(ValueError):
                record_cache_event(root, "unknown")

    def test_context_impact_validation(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _project(directory, "impact-project")
            change = create_change(root, "impact-change")
            valid = {
                "schema_version": 1,
                "analyzed_paths": ["src/py/main.py"],
                "signals": ["responsibility"],
                "ai_json": {"required": False, "paths": [], "reason": "index unchanged"},
                "ai_md": {"required": True, "paths": [".hek/context/AI.md"], "reason": "owner changed"},
            }
            (change / "context-impact.json").write_text(json.dumps(valid), encoding="utf-8")
            result = validate_context_impact(root, "impact-change")
            self.assertTrue(result["ok"], result["diagnostics"])
            invalid = dict(valid, signals=["none", "responsibility"])
            invalid["ai_md"] = {"required": False, "paths": [], "reason": ""}
            (change / "context-impact.json").write_text(json.dumps(invalid), encoding="utf-8")
            broken = validate_context_impact(root, "impact-change")
            self.assertFalse(broken["ok"])
            self.assertIn("context.invalid", [item["code"] for item in broken["diagnostics"]])
            # Absent file is allowed (optional contract).
            (change / "context-impact.json").unlink()
            self.assertEqual(validate_context_impact(root, "impact-change")["status"], "missing")


class SelfRefineTests(unittest.TestCase):
    def test_self_refine_policy_and_evidence_validation(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _project(directory, "refine-project")
            change = create_change(root, "refine-change")
            default = load_self_refine_policy(root)
            self.assertEqual(default["policy"], "recommended")
            self.assertTrue(default["ok"])
            profile = root / ".hek" / "project" / "profile.yaml"
            profile.write_text(
                profile.read_text(encoding="utf-8").replace(
                    "self_refine:\n  policy: recommended\n  max_iterations: 3",
                    "self_refine:\n  policy: required\n  max_iterations: 2",
                ),
                encoding="utf-8",
            )
            policy = load_self_refine_policy(root)
            self.assertEqual((policy["policy"], policy["max_iterations"]), ("required", 2))
            missing = validate_self_refine(root, "refine-change")
            self.assertFalse(missing["ok"])
            self.assertEqual(missing["status"], "missing")
            evidence = {
                "schema_version": 1,
                "status": "passed",
                "actor": "agent",
                "at": "2026-01-01T00:00:00Z",
                "policy": "required",
                "iterations": 2,
                "artifacts": [
                    {"path": "design.md", "findings": "weak boundary", "resolution": "added port"}
                ],
                "uncovered_risks": [],
                "independent_check": {"status": "not-required", "actor": "", "evidence": ""},
            }
            path = change / "self-refine-evidence.json"
            path.write_text(json.dumps(evidence), encoding="utf-8")
            ok = validate_self_refine(root, "refine-change")
            self.assertTrue(ok["ok"], ok["diagnostics"])
            evidence["iterations"] = 3
            path.write_text(json.dumps(evidence), encoding="utf-8")
            over = validate_self_refine(root, "refine-change")
            self.assertFalse(over["ok"])
            self.assertIn("self-refine.invalid", [item["code"] for item in over["diagnostics"]])
            # required-independent needs a filled independent check.
            profile.write_text(
                profile.read_text(encoding="utf-8").replace("policy: required", "policy: required-independent"),
                encoding="utf-8",
            )
            evidence["iterations"] = 1
            path.write_text(json.dumps(evidence), encoding="utf-8")
            independent_missing = validate_self_refine(root, "refine-change")
            self.assertFalse(independent_missing["ok"])
            evidence["independent_check"] = {
                "status": "passed",
                "actor": "reviewer",
                "evidence": "review-123",
            }
            path.write_text(json.dumps(evidence), encoding="utf-8")
            self.assertTrue(validate_self_refine(root, "refine-change")["ok"])


class LessonMemoryTests(unittest.TestCase):
    def test_lesson_closed_loop(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _project(directory, "lesson-project")
            create_change(root, "lesson-change")
            recorded = record_failure(
                root,
                "lesson-change",
                rule="backend.python.debug-log-cleanup",
                category="gate",
                message="leftover print in service",
                paths=["src/app/service.py"],
            )
            self.assertTrue(recorded["ok"], recorded)
            self.assertTrue((root / recorded["path"]).is_file())
            candidate = create_lesson_candidate(
                root,
                "lesson-change",
                pattern="leftover debug print",
                root_cause="forgot cleanup after debugging",
                prevention="run debug-log-cleanup gate before review",
                verification="gate passes and no print remains",
                paths=["src/app/service.py"],
                source_failure_ids=[recorded["event"]["id"]],
            )
            self.assertTrue(candidate["ok"], candidate)
            lesson_id = candidate["candidate"]["id"]
            # Approval without approver or after tampering fails closed.
            self.assertFalse(approve_lesson_candidate(root, "lesson-change", approver="")["ok"])
            candidate_path = root / candidate["path"]
            tampered = json.loads(candidate_path.read_text(encoding="utf-8"))
            tampered["prevention"] = "changed after review"
            candidate_path.write_text(json.dumps(tampered), encoding="utf-8")
            self.assertFalse(approve_lesson_candidate(root, "lesson-change", approver="reviewer")["ok"])
            # Recreate the valid candidate and approve it.
            candidate = create_lesson_candidate(
                root,
                "lesson-change",
                pattern="leftover debug print",
                root_cause="forgot cleanup after debugging",
                prevention="run debug-log-cleanup gate before review",
                verification="gate passes and no print remains",
                paths=["src/app/service.py"],
                source_failure_ids=[recorded["event"]["id"]],
            )
            lesson_id = candidate["candidate"]["id"]
            approved = approve_lesson_candidate(
                root, "lesson-change", approver="reviewer", reference="PR-1"
            )
            self.assertTrue(approved["ok"], approved)
            self.assertTrue((root / ".hek" / "state" / "lessons" / f"{lesson_id}.json").is_file())
            again = approve_lesson_candidate(root, "lesson-change", approver="reviewer", reference="PR-1")
            self.assertTrue(again["ok"])
            self.assertTrue(again.get("idempotent"))
            matched = retrieve_lessons(root, keywords=["debug"])
            self.assertEqual(matched["count"], 1, matched)
            self.assertEqual(matched["lessons"][0]["id"], lesson_id)
            by_path = retrieve_lessons(root, paths=["src/app/service.py"])
            self.assertEqual(by_path["count"], 1)
            none = retrieve_lessons(root, keywords=["unrelated"])
            self.assertTrue(none["no_match"])
            preflight = preflight_lessons(root, "lesson-change", keywords=["cleanup"])
            self.assertTrue(preflight["ok"], preflight)
            self.assertEqual(preflight["count"], 1)
            self.assertTrue((root / preflight["path"]).is_file())
            record = json.loads((root / preflight["path"]).read_text(encoding="utf-8"))
            self.assertEqual(record["matched_ids"], [lesson_id])

    def test_lesson_mcp_tools_require_confirmation_for_approval(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _project(directory, "lesson-mcp")
            create_change(root, "mcp-change")
            recorded = call_tool(
                "hek_lesson_record_failure",
                {
                    "path": str(root),
                    "change_id": "mcp-change",
                    "rule": "rule-x",
                    "category": "test",
                    "message": "failed check",
                },
            )
            self.assertEqual(recorded["status"], "ok", recorded)
            proposed = call_tool(
                "hek_lesson_propose",
                {
                    "path": str(root),
                    "change_id": "mcp-change",
                    "pattern": "pattern",
                    "root_cause": "cause",
                    "prevention": "prevent",
                    "verification": "verify",
                },
            )
            self.assertEqual(proposed["status"], "ok", proposed)
            denied = call_tool(
                "hek_lesson_approve",
                {"path": str(root), "change_id": "mcp-change", "approver": "user"},
            )
            self.assertEqual(denied["status"], "blocked")
            self.assertEqual(denied["error_code"], "confirmation.required")
            approved = call_tool(
                "hek_lesson_approve",
                {"path": str(root), "change_id": "mcp-change", "approver": "user", "confirm": True},
            )
            self.assertEqual(approved["status"], "ok", approved)
            preflight = call_tool(
                "hek_lesson_preflight",
                {"path": str(root), "change_id": "mcp-change", "keywords": ["pattern"]},
            )
            self.assertEqual(preflight["status"], "ok", preflight)
            self.assertEqual(preflight["data"]["count"], 1)


def _write_reflection(root: Path, change_id: str, stage: str) -> None:
    payload = {
        "schema_version": 1,
        "kind": "reflection",
        "stage": stage,
        "change_id": change_id,
        "summary": f"{stage} reflection",
        "findings": [
            {
                "id": "F1",
                "category": "risk",
                "summary": "reviewed risk",
                "disposition": "accepted",
                "note": "accepted",
            }
        ],
        "acceptance_mapping": [{"criterion": "works", "verification": "tests"}],
        "reviewed_digest": reflection_digest(root, change_id, stage),
    }
    path = reflection_path(root, change_id, stage)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


class ExecutionEvidenceTests(unittest.TestCase):
    def test_execution_evidence_validation_and_review_requirement(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _project(directory, "exec-project")
            change = create_change(root, "exec-change")
            (change / "governance.json").write_text(
                json.dumps(
                    {
                        "schema_version": 2,
                        "change_id": "exec-change",
                        "workflow": {
                            "profile": "standard",
                            "selected_at": "2026-01-01T00:00:00Z",
                            "selected_by": "desktop-gui",
                        },
                    }
                ),
                encoding="utf-8",
            )
            _write_reflection(root, "exec-change", "design")
            missing = validate_execution_evidence(root, "exec-change")
            self.assertEqual(missing["status"], "missing")
            # Standard REVIEW requires execution evidence.
            before = lifecycle_service.check_requirement_phase(root, "exec-change", "REVIEW")
            self.assertFalse(before["ok"])
            self.assertIn("execution.invalid", [d["code"] for d in before["diagnostics"]])
            # Complete all tasks and record a sequential execution.
            (change / "tasks.md").write_text(
                "- [x] 1.1 First task\n- [x] 1.2 Second task\n", encoding="utf-8"
            )
            write_execution_evidence(root, "exec-change", tasks=("1.1", "1.2"))
            valid = validate_execution_evidence(root, "exec-change")
            self.assertTrue(valid["ok"], valid["diagnostics"])
            # Invalid variants fail closed.
            evidence_path = change / "execution-evidence.json"
            original = json.loads(evidence_path.read_text(encoding="utf-8"))
            broken = json.loads(json.dumps(original))
            broken["task_runs"][0]["commands"][0]["exit_code"] = 1
            broken["integration"]["order"] = ["1.1"]
            evidence_path.write_text(json.dumps(broken), encoding="utf-8")
            invalid = validate_execution_evidence(root, "exec-change")
            self.assertFalse(invalid["ok"])
            messages = " ".join(d["message"] for d in invalid["diagnostics"])
            self.assertIn("exit_code=0", messages)
            self.assertIn("integration order", messages)
            evidence_path.write_text(json.dumps(original), encoding="utf-8")
            # Full flow: gate report + review reflection + execution evidence -> REVIEW passes.
            outcome = run_gates(root, stage="review", tier="normal", change_id="exec-change")
            self.assertNotEqual(outcome["status"], "blocked", outcome["report"]["gates"])
            _write_reflection(root, "exec-change", "review")
            review = lifecycle_service.check_requirement_phase(root, "exec-change", "REVIEW")
            self.assertTrue(review["ok"], review["diagnostics"])


class LessonDecisionTests(unittest.TestCase):
    def test_archive_requires_lesson_closure_after_failures(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _project(directory, "closure-project")
            create_change(root, "closure-change")
            record_failure(
                root,
                "closure-change",
                rule="rule-x",
                category="test",
                message="failed",
            )
            closure = validate_lesson_closure(root, "closure-change")
            self.assertFalse(closure["ok"])
            self.assertEqual(closure["status"], "missing")
            decision = record_lesson_decision(
                root,
                "closure-change",
                decision="not-generalizable",
                reason="one-off fixture",
                actor="reviewer",
            )
            self.assertTrue(decision["ok"], decision)
            closed = validate_lesson_closure(root, "closure-change")
            self.assertTrue(closed["ok"], closed["diagnostics"])
            # MCP decision tool works and invalid decisions are rejected.
            create_change(root, "closure-mcp")
            record_failure(
                root, "closure-mcp", rule="rule-y", category="test", message="failed again"
            )
            denied = call_tool(
                "hek_lesson_decide",
                {
                    "path": str(root),
                    "change_id": "closure-mcp",
                    "decision": "generalizable",
                    "reason": "x",
                    "actor": "reviewer",
                },
            )
            self.assertEqual(denied["status"], "blocked")
            ok = call_tool(
                "hek_lesson_decide",
                {
                    "path": str(root),
                    "change_id": "closure-mcp",
                    "decision": "deferred",
                    "reason": "needs more samples",
                    "actor": "reviewer",
                },
            )
            self.assertEqual(ok["status"], "ok", ok)
            self.assertTrue(validate_lesson_closure(root, "closure-mcp")["ok"])


class ProductionControlTests(unittest.TestCase):
    def _record(self, change_id: str) -> dict:
        return {
            "schema_version": 1,
            "kind": "production-record",
            "change_id": change_id,
            "title": "Release feature",
            "environment": "production",
            "profile": "standard",
            "risk": "medium",
            "owner": "team",
            "service": "py-service",
            "state": "INTAKE",
            "technical_done": True,
            "operational_done": True,
            "evidence": {
                "spec": "openspec/changes/change/specs/cap/spec.md",
                "tests": ["tests passed"],
                "gates": ["gate-report v1 review/sync passed"],
                "review": "review-reflection.json",
                "threat_model": "n/a",
                "audit": "n/a",
            },
            "observability": {
                "dashboard": "dash",
                "alerts": ["error-rate > 1%"],
                "baseline": "baseline",
                "correlation": change_id,
                "observation_window_minutes": 30,
            },
            "rollout": {
                "strategy": "canary",
                "stages": ["10%", "100%"],
                "stop_conditions": ["error rate"],
                "operator": "release-eng",
            },
            "rollback": {
                "strategy": "revert",
                "runbook": "rollback.md",
                "owner": "release-eng",
                "tested_at": "2026-01-01",
                "data_plan": "n/a",
                "target_minutes": 15,
            },
            "approvals": {"reviewer": "user", "approved_at": "2026-01-01T00:00:00Z"},
            "audit_log": ".hek/state/production/audit/change.jsonl",
            "events": [],
        }

    def test_production_transitions_and_archive_requirement(self) -> None:
        from hek_core.engine.lifecycle import production

        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _project(directory, "prod-project")
            change = create_change(root, "prod-change")
            (change / "governance.json").write_text(
                json.dumps(
                    {
                        "schema_version": 2,
                        "change_id": "prod-change",
                        "workflow": {
                            "profile": "standard",
                            "selected_at": "2026-01-01T00:00:00Z",
                            "selected_by": "desktop-gui",
                        },
                    }
                ),
                encoding="utf-8",
            )
            profile = root / ".hek" / "project" / "profile.yaml"
            profile.write_text(
                profile.read_text(encoding="utf-8").replace(
                    "production:\n  required: false",
                    "production:\n  required: true",
                ),
                encoding="utf-8",
            )
            archive = lifecycle_service.check_requirement_phase(root, "prod-change", "ARCHIVE")
            self.assertFalse(archive["ok"])
            self.assertIn("production.invalid", [d["code"] for d in archive["diagnostics"]])
            record = self._record("prod-change")
            record_path = change / "production-record.json"
            record_path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
            for state in (
                "CLASSIFIED",
                "CONTEXT_READY",
                "CONTRACT_READY",
                "PLAN_APPROVED",
                "IMPLEMENTING",
                "VERIFYING",
                "REVIEW_REQUIRED",
            ):
                result = production.transition_production_record(
                    root, "prod-change", state, actor="agent"
                )
                self.assertTrue(result["ok"], (state, result))
            # Rollout stages must be deployed in order and require evidence.
            bad = production.transition_production_record(
                root, "prod-change", "RELEASE_READY", actor="agent"
            )
            self.assertFalse(bad["ok"])
            released = production.transition_production_record(
                root, "prod-change", "RELEASE_READY", actor="agent", evidence="release-check"
            )
            self.assertTrue(released["ok"], released)
            wrong_stage = production.transition_production_record(
                root, "prod-change", "DEPLOYED", actor="agent", rollout_stage="100%", evidence="dash"
            )
            self.assertFalse(wrong_stage["ok"])
            for stage in ("10%", "100%"):
                deployed = production.transition_production_record(
                    root, "prod-change", "DEPLOYED", actor="agent", rollout_stage=stage, evidence="dash"
                )
                self.assertTrue(deployed["ok"], (stage, deployed))
            self.assertTrue(
                production.transition_production_record(
                    root, "prod-change", "OBSERVING", actor="agent", evidence="obs"
                )["ok"]
            )
            self.assertTrue(
                production.transition_production_record(
                    root, "prod-change", "CLOSED", actor="agent", evidence="closure"
                )["ok"]
            )
            validated = production.validate_production_record(root, "prod-change")
            self.assertTrue(validated["ok"], validated["diagnostics"])
            # MCP tool validates the closed record.
            via_mcp = call_tool(
                "hek_production_record",
                {"path": str(root), "change_id": "prod-change", "action": "validate"},
            )
            self.assertEqual(via_mcp["status"], "ok", via_mcp)
            self.assertEqual(via_mcp["data"]["status"], "passed")


class LegacyDocsSddTests(unittest.TestCase):
    def test_docs_sdd_reported_as_warning(self) -> None:
        from hek_core.engine.migration import service as migration_service
        from tests.support import git_repo

        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "docs-sdd-project")
            (root / "docs" / "sdd").mkdir(parents=True)
            (root / "docs" / "sdd" / "readme.md").write_text("# legacy sdd\n", encoding="utf-8")
            legacy = migration_service.detect_legacy(root)
            self.assertTrue(legacy["docs_sdd"])
            preflight = migration_service.preflight(root)
            self.assertTrue(
                any(d["code"] == "legacy.docs-sdd" for d in preflight["diagnostics"]),
                preflight["diagnostics"],
            )


class SkillAuditTests(unittest.TestCase):
    def test_verify_skill_assets_and_record_metrics(self) -> None:
        from hek_core.engine import skill_audit

        verified = skill_audit.verify_engineering_skill()
        self.assertTrue(verified["ok"], verified["diagnostics"])
        self.assertEqual(verified["status"], "ok")
        self.assertGreater(verified["file_count"], 15)
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _project(directory, "skill-audit")
            for event, change in (("loaded", "c1"), ("verified", "c1"), ("completed", "c1"), ("loaded", "c2")):
                recorded = skill_audit.record_skill_event(
                    root, event, version="2.2.6", change_id=change, actor="agent"
                )
                self.assertTrue(recorded["ok"], recorded)
            metrics = skill_audit.skill_metrics(root, skill="engineering")
            self.assertEqual(metrics["total"], 4)
            self.assertEqual(metrics["by_event"], {"loaded": 2, "verified": 1, "completed": 1})
            self.assertEqual(metrics["changes"], 2)
            self.assertEqual(metrics["by_version"], {"2.2.6": 4})
            bad = skill_audit.record_skill_event(root, "unknown")
            self.assertFalse(bad["ok"])
            self.assertEqual(bad["error_code"], "skill.event-invalid")


class SyncEvidenceTests(unittest.TestCase):
    def test_pre_sync_snapshot_and_sync_evidence_validation(self) -> None:
        import hashlib

        from hek_core.engine.lifecycle.sync_evidence import (
            capture_pre_sync_snapshot,
            validate_sync_evidence,
        )

        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _project(directory, "sync-project")
            change = create_change(root, "sync-change", specs=("cap",))
            canonical = root / "openspec" / "specs" / "cap" / "spec.md"
            canonical.parent.mkdir(parents=True, exist_ok=True)
            canonical.write_text("## cap\n\nOld canonical.\n", encoding="utf-8")
            captured = capture_pre_sync_snapshot(root, "sync-change")
            self.assertTrue(captured["ok"], captured)
            snapshot = change / "evidence" / "pre-sync" / "cap" / "spec.md"
            self.assertTrue(snapshot.is_file())
            target = captured["manifest"]["targets"][0]
            self.assertEqual(target["source"], "specs/cap/spec.md")
            self.assertEqual(target["destination"], "openspec/specs/cap/spec.md")
            self.assertNotEqual(target["before_sha256"], "absent")
            # Simulate sync updating canonical spec, then write sync evidence.
            canonical.write_text("## cap\n\nNew canonical synced.\n", encoding="utf-8")
            source_path = change / "specs" / "cap" / "spec.md"

            def sha(path: Path) -> str:
                return hashlib.sha256(path.read_bytes()).hexdigest()

            evidence = {
                "schema_version": 3,
                "actor": "agent",
                "at": "2026-01-01T00:00:00Z",
                "targets": [
                    {
                        "source": "specs/cap/spec.md",
                        "destination": "openspec/specs/cap/spec.md",
                        "source_sha256": sha(source_path),
                        "destination_sha256": sha(canonical),
                        "before_snapshot": "evidence/pre-sync/cap/spec.md",
                        "before_sha256": target["before_sha256"],
                    }
                ],
                "checks": [
                    {"id": "openspec_validate_specs", "command": "openspec validate --specs", "status": "passed", "exit_code": 0, "evidence": "log"}
                ],
            }
            (change / "sync-evidence.json").write_text(json.dumps(evidence), encoding="utf-8")
            valid = validate_sync_evidence(root, "sync-change")
            self.assertTrue(valid["ok"], valid["diagnostics"])
            # Changing canonical spec after recording invalidates destination digest.
            canonical.write_text("## cap\n\nTampered.\n", encoding="utf-8")
            invalid = validate_sync_evidence(root, "sync-change")
            self.assertFalse(invalid["ok"])
            self.assertIn("sync-evidence.invalid", [d["code"] for d in invalid["diagnostics"]])


if __name__ == "__main__":
    unittest.main()
