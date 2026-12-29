"""Tests for the automatic HEK preflight/update coordinator."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from hek_desktop.services.preflight_service import PreflightService


class _FakeOnboarding:
    def __init__(self, detection: dict, *, plan: dict | None = None, apply: dict | None = None) -> None:
        self.detection = detection
        self.plan_result = plan or {"status": "preview", "plan_id": "onb-1"}
        self.apply_result = apply or {"status": "ok"}
        self.calls: list[tuple] = []

    def detect(self, root):
        self.calls.append(("detect", str(root)))
        return dict(self.detection)

    def plan(self, root, params):
        self.calls.append(("plan", str(root), dict(params)))
        return dict(self.plan_result)

    def apply(self, root, plan_id):
        self.calls.append(("apply", str(root), plan_id))
        return dict(self.apply_result)


class _FakeUpgrade:
    def __init__(self, *, planned: dict | None = None, applied: dict | None = None) -> None:
        self.planned = planned or {"status": "preview", "plan_id": "up-1"}
        self.applied = applied or {"status": "ok"}
        self.calls: list[tuple] = []

    def plan(self, root, mode="upgrade"):
        self.calls.append(("plan", str(root), mode))
        return dict(self.planned)

    def apply(self, root, plan_id):
        self.calls.append(("apply", str(root), plan_id))
        return dict(self.applied)


class _FakeMigration:
    def __init__(self, *, preflight: dict | None = None) -> None:
        self.preflight_result = preflight or {"ok": True, "diagnostics": []}
        self.calls: list[tuple] = []
        self.plan_calls = 0

    def preflight(self, root):
        self.calls.append(("preflight", str(root)))
        return dict(self.preflight_result)

    def plan(self, root, *, confirmations=None, primary=True, agent=None):
        self.calls.append(("plan", str(root), list(confirmations or [])))
        self.plan_calls += 1
        if self.plan_calls == 1 and not confirmations:
            return {
                "status": "confirmation-required",
                "manual_items": [{"id": "identity-upgrade"}],
                "missing_confirmations": ["identity-upgrade"],
            }
        return {"status": "preview", "plan_id": "mig-1"}

    def apply(self, root, plan_id):
        self.calls.append(("apply", str(root), plan_id))
        return {"status": "ok"}


class _FakeRepair:
    def __init__(self, *, plan_id: str = "") -> None:
        self.plan_id = plan_id
        self.calls: list[tuple] = []

    def diagnose(self, root):
        self.calls.append(("diagnose", str(root)))
        return {"plan_id": self.plan_id or None, "findings": []}

    def apply_repair(self, root, plan_id):
        self.calls.append(("apply_repair", str(root), plan_id))
        return {"status": "ok"}


class _FakeNormalize:
    def __init__(self, *, planned: dict | None = None, applied: dict | None = None) -> None:
        self.planned = planned or {
            "status": "ok",
            "up_to_date": True,
            "plan_id": None,
        }
        self.applied = applied or {"status": "ok"}
        self.calls: list[tuple] = []

    def plan_normalize(self, root, agents=None, *, expected_fingerprint=None):
        self.calls.append(("plan", str(root), list(agents or []), expected_fingerprint))
        return dict(self.planned)

    def apply_normalize(self, root, plan_id, *, confirm=False):
        self.calls.append(("apply", str(root), plan_id, confirm))
        return dict(self.applied)


class PreflightServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "repo"
        self.root.mkdir()

    def _service(self, onboarding, upgrade=None, migration=None, repair=None, normalize=None):
        return PreflightService(
            onboarding_service=onboarding,
            upgrade_service=upgrade or _FakeUpgrade(),
            migration_service=migration or _FakeMigration(),
            normalize_module=normalize or _FakeNormalize(),
            repair_module=repair or _FakeRepair(),
        )

    def test_fresh_project_auto_onboards_with_defaults(self) -> None:
        onboarding = _FakeOnboarding({"state": "fresh", "status": "fresh"})
        service = self._service(onboarding)
        outcome = service.run(self.root, workspace_id="ws-demo")
        self.assertEqual(outcome["status"], "ok", outcome)
        self.assertTrue(outcome["updated"])
        self.assertEqual(
            [step["action"] for step in outcome["steps"]], ["onboarding"]
        )
        plan_call = next(call for call in onboarding.calls if call[0] == "plan")
        params = plan_call[2]
        self.assertEqual(params["agent"], "claude")
        self.assertEqual(params["tier"], 2)
        self.assertEqual(params["workspace_id"], "ws-demo")
        self.assertEqual(params["primary"], True)
        self.assertEqual(params["project_facts"]["name"], "repo")
        self.assertIn(("apply", str(self.root), "onb-1"), onboarding.calls)

    def test_fresh_project_respects_policy_agent(self) -> None:
        (self.root / ".hek" / "project").mkdir(parents=True)
        (self.root / ".hek" / "project" / "agent-policy.yaml").write_text(
            "schema_version: 1\nagent: codex\n", encoding="utf-8"
        )
        onboarding = _FakeOnboarding({"state": "fresh", "status": "fresh"})
        service = self._service(onboarding)
        outcome = service.run(self.root, workspace_id="ws-demo")
        self.assertEqual(outcome["status"], "ok", outcome)
        plan_call = next(call for call in onboarding.calls if call[0] == "plan")
        self.assertEqual(plan_call[2]["agent"], "codex")

    def test_upgrade_state_auto_upgrades_then_repairs_and_normalizes(self) -> None:
        onboarding = _FakeOnboarding({"state": "upgrade", "status": "upgrade"})
        upgrade = _FakeUpgrade()
        repair = _FakeRepair(plan_id="rep-1")
        normalize = _FakeNormalize(
            planned={"status": "preview", "plan_id": "norm-1"}
        )
        service = self._service(
            onboarding, upgrade=upgrade, repair=repair, normalize=normalize
        )
        outcome = service.run(self.root, workspace_id="ws-demo", agent="claude")
        self.assertEqual(outcome["status"], "ok", outcome)
        self.assertTrue(outcome["updated"])
        self.assertEqual(
            [step["action"] for step in outcome["steps"]],
            ["upgrade", "repair", "agent-normalize"],
        )
        self.assertIn(("plan", str(self.root), "upgrade"), upgrade.calls)
        self.assertIn(("apply", str(self.root), "up-1"), upgrade.calls)
        self.assertIn(("apply_repair", str(self.root), "rep-1"), repair.calls)
        self.assertIn(("apply", str(self.root), "norm-1", True), normalize.calls)

    def test_legacy_state_migrates_with_automatic_confirmations(self) -> None:
        onboarding = _FakeOnboarding({"state": "legacy", "status": "legacy"})
        migration = _FakeMigration(preflight={"ok": True, "diagnostics": []})
        service = self._service(onboarding, migration=migration)
        outcome = service.run(self.root, workspace_id="ws-demo", agent="claude")
        self.assertEqual(outcome["status"], "ok", outcome)
        self.assertEqual(outcome["steps"][0]["action"], "migration")
        plans = [call for call in migration.calls if call[0] == "plan"]
        self.assertEqual(len(plans), 2)
        self.assertEqual(plans[1][2], ["identity-upgrade"])
        self.assertIn(("apply", str(self.root), "mig-1"), migration.calls)

    def test_current_healthy_project_is_noop(self) -> None:
        onboarding = _FakeOnboarding({"state": "current", "status": "current"})
        upgrade = _FakeUpgrade()
        repair = _FakeRepair()
        normalize = _FakeNormalize()
        service = self._service(
            onboarding, upgrade=upgrade, repair=repair, normalize=normalize
        )
        outcome = service.run(self.root, workspace_id="ws-demo")
        self.assertEqual(outcome["status"], "ok", outcome)
        self.assertFalse(outcome["updated"])
        self.assertEqual(outcome["steps"], [])
        self.assertEqual(upgrade.calls, [])
        self.assertEqual(repair.calls, [("diagnose", str(self.root))])

    def test_blocked_detection_and_downgrade_fail_closed(self) -> None:
        blocked = self._service(
            _FakeOnboarding(
                {
                    "state": "blocked",
                    "status": "blocked",
                    "diagnostics": [
                        {"level": "blocked", "message": "not a git repository"}
                    ],
                }
            )
        )
        outcome = blocked.run(self.root)
        self.assertEqual(outcome["status"], "error")
        self.assertIn("not a git repository", outcome["errors"])

        downgrade = self._service(
            _FakeOnboarding({"state": "downgrade", "status": "downgrade"})
        )
        outcome = downgrade.run(self.root)
        self.assertEqual(outcome["status"], "error")
        self.assertIn("newer than HEK Core", outcome["errors"][0])

    def test_upgrade_and_normalize_failures_return_errors(self) -> None:
        onboarding = _FakeOnboarding({"state": "upgrade", "status": "upgrade"})
        upgrade = _FakeUpgrade(applied={"status": "blocked", "errors": ["apply nope"]})
        outcome = self._service(onboarding, upgrade=upgrade).run(self.root)
        self.assertEqual(outcome["status"], "error")
        self.assertIn("apply nope", outcome["errors"])

        current = _FakeOnboarding({"state": "current", "status": "current"})
        normalize = _FakeNormalize(
            planned={"status": "preview", "plan_id": "norm-1"},
            applied={"status": "blocked", "errors": ["normalize nope"]},
        )
        outcome = self._service(current, normalize=normalize).run(self.root)
        self.assertEqual(outcome["status"], "error")
        self.assertIn("normalize nope", outcome["errors"])


if __name__ == "__main__":
    unittest.main()
