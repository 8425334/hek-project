from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from hek_core.config import assets_root
from hek_core.contracts import available_schemas, ensure_valid, load_diagnostic_catalog, validate
from hek_core.contracts.legacy import (
    LegacyReadError,
    read_approval,
    read_governance,
    read_identity,
    schema_version,
    upgrade_approval_v1,
    upgrade_governance_v1,
    upgrade_identity_v1,
)
from hek_core.kernel.diagnostics import Diagnostic
from hek_core.kernel.yaml import dump_yaml


class ContractTests(unittest.TestCase):
    def test_required_schemas_are_present(self) -> None:
        schemas = set(available_schemas())
        for name in (
            "api-envelope.v1",
            "diagnostic.v1",
            "plan.v1",
            "receipt.v1",
            "identity.v1",
            "identity.v2",
            "governance.v1",
            "governance.v2",
            "governance.workspace.v2",
            "approval.v1",
            "approval.v2",
            "approval-config.v1",
            "gates-config.v1",
            "gate-manifest.v1",
            "gates-effective.v1",
            "gate-report.v1",
            "workspace-binding.v1",
            "workspace-brief.v1",
            "init-preset.v1",
            "requirement-draft.v1",
        ):
            self.assertIn(name, schemas)

    def test_envelope_validation(self) -> None:
        good = {
            "schema_version": 1,
            "operation": "app.handshake",
            "status": "ok",
            "data": {},
            "errors": [],
            "error_code": None,
            "exit_code": 0,
        }
        self.assertEqual(validate("api-envelope.v1", good), [])
        self.assertTrue(validate("api-envelope.v1", dict(good, status="nope")))
        self.assertTrue(validate("api-envelope.v1", dict(good, exit_code=-1)))
        self.assertTrue(validate("api-envelope.v1", {"schema_version": 9}))

    def test_unknown_schema_and_version_fail_closed(self) -> None:
        from hek_core.contracts import ContractError, load_schema

        with self.assertRaises(ContractError):
            load_schema("does-not-exist.v1")
        with self.assertRaises(ContractError):
            ensure_valid("identity.v2", {"schema_version": 99})
        self.assertTrue(validate("gate-report.v1", {"schema_version": 99}))

    def test_diagnostic_validation_matches_model(self) -> None:
        diagnostic = Diagnostic("identity.missing", "blocked", "missing identity", area="identity").to_dict()
        self.assertEqual(validate("diagnostic.v1", diagnostic), [])
        self.assertIn("identity.missing", load_diagnostic_catalog())
        self.assertTrue(validate("diagnostic.v1", {"code": "Bad Code", "level": "blocked", "area": "x", "message": "m"}))

    def test_diagnostic_catalog_covers_new_codes_and_templates(self) -> None:
        catalog = load_diagnostic_catalog()
        for code in (
            "workspace.primary-missing",
            "workspace.primary-duplicate",
            "workspace.binding-stale",
            "coordinator.missing",
            "coordinator.multiple",
            "coordinator.incomplete",
            "approval.digest-mismatch",
            "approval.self-approval",
            "approval.channel-forbidden",
            "approval.legacy-env-deprecated",
            "gates.approval-required",
            "gates.report-stale",
            "gates.legacy-report-rejected",
            "migration.required",
            "migration.postcheck-failed",
            "brief.stale",
            "boundary.outside-workspace",
            "schema.unsupported",
            "onboarding.skills-assets-missing",
            "onboarding.legacy-skill-copy",
            "requirement.draft-invalid",
            "requirement.draft-conflict",
            "requirement.create-forbidden",
        ):
            self.assertIn(code, catalog, code)
            self.assertIn(catalog[code]["level"], ("blocked", "warning", "info"))
            self.assertTrue(catalog[code].get("message"))
            self.assertTrue(catalog[code].get("remedy"))
        levels = {entry["level"] for entry in catalog.values()}
        self.assertEqual(levels, {"blocked", "warning", "info"})

    def test_identity_v2_requires_primary_membership(self) -> None:
        data = {
            "schema_version": 2,
            "kind": "harness-unit",
            "unit_id": "backend-api",
            "unit_kind": "backend",
            "workspaces": [{"workspace_id": "product-x", "primary": True}],
            "publishes": [],
            "consumes": [],
        }
        self.assertEqual(validate("identity.v2", data), [])
        data["workspaces"] = []
        self.assertTrue(validate("identity.v2", data))

    def test_governance_and_effective_schemas(self) -> None:
        workspace = {
            "schema_version": 2,
            "workspace_id": "product-x",
            "unit_id": "backend-api",
            "primary_unit_id": "backend-api",
            "role": "coordinator",
            "change_id": "plan",
            "related_changes": [],
        }
        self.assertEqual(validate("governance.workspace.v2", workspace), [])
        self.assertEqual(validate("governance.v2", {"schema_version": 2, "change_id": "plan", "workspace": workspace}), [])
        self.assertTrue(validate("governance.workspace.v2", dict(workspace, role="boss")))

    def test_gate_manifest_schema(self) -> None:
        manifest = {
            "id": "common.sample",
            "version": 1,
            "title": "Sample",
            "domain": "common",
            "stacks": [],
            "category": "lint",
            "tier_default": "fast",
            "stages": ["review"],
            "hard_gate_default": True,
            "configurable": True,
            "parameters": [],
            "runtime": {"type": "builtin"},
            "presets": ["standard"],
        }
        self.assertEqual(validate("gate-manifest.v1", manifest), [])
        self.assertTrue(validate("gate-manifest.v1", dict(manifest, runtime={"type": "bogus"})))

    def test_templates_align_with_schema_fields(self) -> None:
        templates = assets_root() / "templates"
        identity_template = (templates / "project" / "identity.yaml.tmpl").read_text(encoding="utf-8")
        identity_fields = set(json.loads((Path(__file__).resolve().parents[2] / "src/hek_core/contracts/schemas/identity.v2.json").read_text(encoding="utf-8"))["properties"])
        for placeholder in ("unit_id", "unit_kind", "workspace_id", "primary"):
            self.assertIn("{{" + placeholder + "}}", identity_template)
        self.assertTrue({"unit_id", "unit_kind", "workspaces"} <= identity_fields)
        governance_template = (templates / "workflow" / "governance.workspace.json.tmpl").read_text(encoding="utf-8")
        governance_fields = set(json.loads((Path(__file__).resolve().parents[2] / "src/hek_core/contracts/schemas/governance.workspace.v2.json").read_text(encoding="utf-8"))["properties"])
        for placeholder in ("workspace_id", "unit_id", "primary_unit_id", "role", "change_id", "derived_from", "related_changes"):
            self.assertIn("{{" + placeholder + "}}", governance_template)
            self.assertIn(placeholder, governance_fields)
        gates_template = (templates / "project" / "gates.yaml.tmpl").read_text(encoding="utf-8")
        gates_fields = set(json.loads((Path(__file__).resolve().parents[2] / "src/hek_core/contracts/schemas/gates-config.v1.json").read_text(encoding="utf-8"))["properties"])
        for placeholder in ("domains", "preset", "gates"):
            self.assertIn("{{" + placeholder + "}}", gates_template)
            self.assertIn(placeholder, gates_fields)


class LegacyReaderTests(unittest.TestCase):
    def test_identity_v1_upgrade(self) -> None:
        legacy = {
            "schema_version": 1,
            "kind": "harness-unit",
            "unit_id": "backend-api",
            "unit_kind": "backend",
            "workspace_id": "product-x",
        }
        upgraded = upgrade_identity_v1(legacy)
        self.assertEqual(upgraded["schema_version"], 2)
        self.assertEqual(upgraded["workspaces"], [{"workspace_id": "product-x", "primary": True}])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "identity.yaml"
            path.write_text(dump_yaml(legacy), encoding="utf-8")
            with self.assertRaises(LegacyReadError) as caught:
                read_identity(path)
            self.assertEqual(caught.exception.code, "migration.required")
            read = read_identity(path, migration=True)
            self.assertEqual(read["schema_version"], 2)
            self.assertEqual(schema_version(read), 2)

    def test_identity_unknown_version_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "identity.yaml"
            path.write_text(dump_yaml({"schema_version": 7, "kind": "harness-unit"}), encoding="utf-8")
            with self.assertRaises(LegacyReadError) as caught:
                read_identity(path)
            self.assertEqual(caught.exception.code, "schema.unsupported")

    def test_governance_and_approval_legacy(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            governance = {"schema_version": 1, "change_id": "c1", "workspace": {"workspace_id": "product-x"}}
            governance_path = root / "governance.json"
            governance_path.write_text(json.dumps(governance), encoding="utf-8")
            with self.assertRaises(LegacyReadError) as caught:
                read_governance(governance_path)
            self.assertEqual(caught.exception.code, "migration.required")
            upgraded = read_governance(governance_path, migration=True)
            self.assertEqual(upgraded["workspace"]["schema_version"], 2)
            upgraded_direct = upgrade_governance_v1(governance)
            self.assertEqual(upgraded_direct["schema_version"], 2)
            approval = {
                "schema_version": 1,
                "status": "approved",
                "actor": "alice",
                "source": "pr",
                "approval_id": "PR-1",
                "at": "2026-01-01",
                "artifacts": {"proposal.md": "sha256:x"},
            }
            approval_path = root / "approval.json"
            approval_path.write_text(json.dumps(approval), encoding="utf-8")
            with self.assertRaises(LegacyReadError) as caught:
                read_approval(approval_path)
            self.assertEqual(caught.exception.code, "migration.required")
            normalized = read_approval(approval_path, migration=True)
            self.assertEqual(normalized["approval_id"], "PR-1")
            self.assertEqual(upgrade_approval_v1(approval)["status"], "approved")

    def test_current_approval_v2_validation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "approval.json"
            path.write_text(json.dumps({"schema_version": 2, "status": "approved"}), encoding="utf-8")
            with self.assertRaises(LegacyReadError) as caught:
                read_approval(path)
            self.assertEqual(caught.exception.code, "approval.invalid")


if __name__ == "__main__":
    unittest.main()
