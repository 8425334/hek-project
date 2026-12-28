from __future__ import annotations

import json
import shutil
import tempfile
import time
import unittest
from pathlib import Path

from tests.support import (
    commit_all,
    coordinator_governance,
    create_change,
    git_repo,
    implementation_governance,
    init_project,
    isolated_env,
)

from hek_core.contracts import validate
from hek_core.engine import gitops
from hek_core.engine.approval import center as approval_center
from hek_core.engine.federation import service as fed
from hek_core.engine.federation.binding import get_binding, make_binding, save_binding, update_binding_name, validate_binding
from hek_core.engine.federation.board import board, board_run_gates
from hek_core.engine.federation.brief import brief_paths, brief_status, generate_brief, relink_workspace
from hek_core.engine.federation.compat import check_workspace_compat
from hek_core.engine.federation.coordinator import (
    check_coordinator_archive,
    validate_governance_change,
    validate_workspace_coordination,
)
from hek_core.engine.federation.identity import (
    add_membership,
    contract_graph,
    project_workspace,
    write_identity,
    load_identity,
)
from hek_core.engine.federation.membership import (
    add_member_plan,
    apply_member_plan,
    apply_remove_member,
    remove_member_plan,
    set_primary_apply,
    set_primary_plan,
)
from hek_core.engine.federation.session import build_session, guard_path
from hek_core.engine.lifecycle.checks import check_phase
from hek_core.kernel.git import run_git


def _member(path: Path, unit_id: str, workspace_id: str = "product-x", *, primary: bool = False, kind: str = "backend") -> Path:
    init_project(path, unit_id=unit_id, workspace_id=workspace_id, primary=primary, unit_kind=kind, commit=True)
    return path


class IdentityTests(unittest.TestCase):
    def test_multi_workspace_projection_and_primary_diagnostics(self) -> None:
        api = {
            "unit_id": "backend-api",
            "unit_kind": "backend",
            "workspaces": [{"workspace_id": "product-x", "primary": True}, {"workspace_id": "platform-y", "primary": False}],
            "publishes": [{"contract": "api-http", "artifact": "dist/openapi.yaml"}],
            "consumes": [],
        }
        web = {
            "unit_id": "web",
            "unit_kind": "frontend",
            "workspaces": [{"workspace_id": "product-x", "primary": False}, {"workspace_id": "platform-y", "primary": True}],
            "publishes": [],
            "consumes": [{"contract": "api-http", "version": "^1.2.0", "snapshot": ".hek/project/contracts/api-http.snapshot.json"}],
        }
        projection = project_workspace([api, web])
        self.assertFalse(projection["blocked"])
        self.assertEqual(projection["projections"]["product-x"]["primary_unit_id"], "backend-api")
        self.assertEqual(projection["projections"]["platform-y"]["primary_unit_id"], "web")
        self.assertEqual(projection["projections"]["product-x"]["contracts"][0]["consumers"], ["web"])

        missing = project_workspace([{**api, "workspaces": [{"workspace_id": "product-x", "primary": False}]}])
        self.assertTrue(missing["blocked"])
        self.assertIn("workspace.primary-missing", [item["code"] for item in missing["diagnostics"]])
        duplicate = project_workspace(
            [
                {**api, "workspaces": [{"workspace_id": "product-x", "primary": True}]},
                {**web, "workspaces": [{"workspace_id": "product-x", "primary": True}]},
            ]
        )
        self.assertIn("workspace.primary-duplicate", [item["code"] for item in duplicate["diagnostics"]])
        duplicate_membership = project_workspace(
            [{**api, "workspaces": [{"workspace_id": "product-x", "primary": True}, {"workspace_id": "product-x", "primary": False}]}]
        )
        self.assertIn("workspace.duplicate-membership", [item["code"] for item in duplicate_membership["diagnostics"]])

    def test_contract_graph_diagnostics(self) -> None:
        orphan = contract_graph([{"unit_id": "web", "publishes": [], "consumes": [{"contract": "missing"}]}])
        self.assertIn("contract.orphan", [item["code"] for item in orphan["diagnostics"]])
        duplicate = contract_graph(
            [
                {"unit_id": "a", "publishes": [{"contract": "same"}], "consumes": []},
                {"unit_id": "b", "publishes": [{"contract": "same"}], "consumes": []},
            ]
        )
        self.assertIn("contract.duplicate-provider", [item["code"] for item in duplicate["diagnostics"]])
        cycle = contract_graph(
            [
                {"unit_id": "a", "publishes": [{"contract": "ca"}], "consumes": [{"contract": "cb"}]},
                {"unit_id": "b", "publishes": [{"contract": "cb"}], "consumes": [{"contract": "ca"}]},
            ]
        )
        self.assertIn("contract.cycle", [item["code"] for item in cyclic_diags(cycle)])


def cyclic_diags(result):
    return result["diagnostics"]


class BindingAndBriefTests(unittest.TestCase):
    def test_binding_validation_brief_relink_and_multi_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            api = _member(base / "api", "backend-api", primary=True)
            web = _member(base / "web", "web", kind="frontend")
            ops = _member(base / "ops", "ops", workspace_id="platform-y", primary=True, kind="infra")
            # Make web a member of platform-y as well (multi-workspace).
            identity = add_membership(load_identity(web), "platform-y", primary=False)
            write_identity(web, identity)
            direct = make_binding("product-x", "Product X", "backend-api", [{"unit_id": "backend-api", "path": api}, {"unit_id": "web", "path": web}])
            save_binding(direct)
            result = fed.create_workspace("platform-y", "Platform Y", "ops", [{"unit_id": "ops", "path": ops}, {"unit_id": "web", "path": web}])
            self.assertEqual(result["status"], "ok", result.get("diagnostics"))
            briefs = fed.workspace_brief("product-x")
            self.assertEqual(briefs["status"], "ok")
            json_path, md_path = brief_paths(web, "product-x")
            self.assertTrue(json_path.is_file() and md_path.is_file())
            brief = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(validate("workspace-brief.v1", brief), [])
            self.assertEqual(brief["current_unit_id"], "web")
            self.assertEqual(brief["primary_unit_id"], "backend-api")
            self.assertEqual(set(brief["session"]["writable_units"]), {"backend-api", "web"})
            self.assertEqual(brief["extensions"], {})
            self.assertTrue((json_path.parent / ".gitignore").is_file())
            # Multi-workspace isolation: platform-y brief lives in its own dir.
            other = web / ".hek/state/workspace/platform-y/brief.json"
            self.assertTrue(other.is_file())
            self.assertEqual(json.loads(other.read_text(encoding="utf-8"))["primary_unit_id"], "ops")
            # Stale detection after identity change.
            changed = add_membership(load_identity(web), "team-z", primary=False)
            write_identity(web, changed)
            stale = brief_status(web, "product-x")
            self.assertTrue(stale["stale"])
            self.assertIn("brief.stale", [item["code"] for item in stale["diagnostics"]])
            # Relink after moving web path.
            moved = base / "web-moved"
            shutil.move(str(web), str(moved))
            ok = relink_workspace("product-x", "web", str(moved))
            self.assertTrue(ok["ok"], ok)
            self.assertEqual(Path(get_binding("product-x")["units"][1]["path"]), moved.resolve())
            self.assertFalse(brief_status(moved, "product-x")["stale"])

            # Primary mismatch detection.
            bad = make_binding("product-x", "Product X", "web", [{"unit_id": "backend-api", "path": api}, {"unit_id": "web", "path": moved}])
            validation = validate_binding(bad)
            self.assertFalse(validation["ok"])
            self.assertIn("workspace.primary-mismatch", [item["code"] for item in validation["diagnostics"]])

    def test_update_binding_name_preserves_other_fields(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            api = _member(base / "api", "backend-api", primary=True)
            web = _member(base / "web", "web", kind="frontend")
            fed.create_workspace("product-x", "Product X", "backend-api", [{"unit_id": "backend-api", "path": api}, {"unit_id": "web", "path": web}])
            before = get_binding("product-x")
            result = update_binding_name("product-x", "  Renamed Product  ")
            self.assertTrue(result["ok"], result)
            self.assertTrue(result["updated"])
            self.assertIsNone(result["error"])
            self.assertTrue(Path(result["path"]).is_file())
            self.assertEqual(Path(result["path"]).name, "product-x.json")
            after = get_binding("product-x")
            self.assertEqual(after["name"], "Renamed Product")
            self.assertEqual(after["workspace_id"], before["workspace_id"])
            self.assertEqual(after["primary_unit_id"], before["primary_unit_id"])
            self.assertEqual(after["units"], before["units"])
            self.assertEqual(validate("workspace-binding.v1", after), [])
            # Missing binding is not created.
            missing = update_binding_name("missing-ws", "Whatever")
            self.assertEqual(
                missing,
                {"ok": False, "updated": False, "path": None, "error": "binding not found"},
            )
            self.assertIsNone(get_binding("missing-ws"))
            # Empty name and invalid/escaping workspace id are rejected without writing.
            self.assertFalse(update_binding_name("product-x", "   ")["ok"])
            self.assertEqual(get_binding("product-x")["name"], "Renamed Product")
            escape = update_binding_name("../escape", "Bad")
            self.assertFalse(escape["ok"])
            self.assertFalse(escape["updated"])

    def test_remove_workspace_cleans_briefs_and_binding(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            api = _member(base / "api", "backend-api", primary=True)
            web = _member(base / "web", "web", kind="frontend")
            fed.create_workspace("product-x", "Product X", "backend-api", [{"unit_id": "backend-api", "path": api}, {"unit_id": "web", "path": web}])
            self.assertTrue((web / ".hek/state/workspace/product-x/brief.json").is_file())
            result = fed.remove_workspace("product-x")
            self.assertEqual(result["status"], "ok")
            self.assertIsNone(get_binding("product-x"))
            self.assertFalse((web / ".hek/state/workspace/product-x/brief.json").exists())


class CoordinatorTests(unittest.TestCase):
    def _dual_change_project(self, directory: Path) -> Path:
        root = _member(directory / "coord-repo", "backend-api", primary=True)
        related = [
            {"unit": "backend-api", "change_id": "workspace-plan", "role": "coordinator", "specs": []},
            {
                "unit": "backend-api",
                "change_id": "api-export",
                "role": "provider",
                "specs": [{"unit": "backend-api", "path": "openspec/changes/api-export/specs/export/spec.md"}],
            },
        ]
        create_change(root, "workspace-plan", specs=(), include_design=False, governance=coordinator_governance("product-x", "backend-api", "workspace-plan", related))
        create_change(
            root,
            "api-export",
            specs=("export",),
            governance=implementation_governance("product-x", "backend-api", "backend-api", "api-export", "workspace-plan"),
        )
        return root

    def test_dual_change_valid_and_archive_completeness(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = self._dual_change_project(Path(directory))
            self.assertTrue(validate_governance_change(root, "workspace-plan")["ok"])
            self.assertTrue(validate_governance_change(root, "api-export")["ok"])
            coordination = validate_workspace_coordination("product-x", {"backend-api": root})
            self.assertTrue(coordination["ok"], coordination["diagnostics"])
            archive_before = check_coordinator_archive(root, "workspace-plan")
            self.assertFalse(archive_before["ok"])
            self.assertIn("coordinator.incomplete", [item["code"] for item in archive_before["diagnostics"]])
            # Archive the implementation change and verify coordinator can archive.
            impl = root / "openspec/changes/api-export"
            archive_dir = root / "openspec/changes/archive"
            archive_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(impl), str(archive_dir / "2026-01-01-api-export"))
            archive_after = check_coordinator_archive(root, "workspace-plan")
            self.assertTrue(archive_after["ok"], archive_after["diagnostics"])
            # check_phase ARCHIVE requires coordinator approval + completeness.
            preview = approval_center.preview_approval(root, scope="coordinator", subject_id="workspace-plan", requester="agent", change_id="workspace-plan")
            approval_center.approve_subject(root, scope="coordinator", subject_id="workspace-plan", approver_id="alice", requester="agent", channel="desktop-gui", change_id="workspace-plan", expected_digest=preview["digest"])
            phase = check_phase(root, "workspace-plan", "ARCHIVE")
            self.assertTrue(phase["ok"], phase["diagnostics"])

    def test_coordinator_missing_multiple_invalid_and_spec_missing(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _member(Path(directory) / "no-coord", "backend-api", primary=True)
            missing = validate_workspace_coordination("product-x", {"backend-api": root})
            self.assertFalse(missing["ok"])
            self.assertIn("coordinator.missing", [item["code"] for item in missing["diagnostics"]])
            create_change(root, "plan-1", specs=(), include_design=False, governance=coordinator_governance("product-x", "backend-api", "plan-1"))
            create_change(root, "plan-2", specs=(), include_design=False, governance=coordinator_governance("product-x", "backend-api", "plan-2"))
            multiple = validate_workspace_coordination("product-x", {"backend-api": root})
            self.assertIn("coordinator.multiple", [item["code"] for item in multiple["diagnostics"]])
            shutil.rmtree(root / "openspec/changes/plan-2")
            invalid = coordinator_governance("product-x", "backend-api", "plan-1", skip_specs=False)
            (root / "openspec/changes/plan-1/governance.json").write_text(json.dumps(invalid), encoding="utf-8")
            invalid_result = validate_governance_change(root, "plan-1")
            self.assertIn("coordinator.invalid", [item["code"] for item in invalid_result["diagnostics"]])
            # Implementation change missing local spec and coordinator reference.
            bad_impl = implementation_governance("product-x", "backend-api", "backend-api", "impl-bad", "plan-1")
            bad_impl["workspace"]["related_changes"] = []
            create_change(root, "impl-bad", specs=(), governance=bad_impl)
            impl_result = validate_governance_change(root, "impl-bad")
            codes = [item["code"] for item in impl_result["diagnostics"]]
            self.assertIn("spec.missing", codes)
            self.assertIn("coordinator.invalid", codes)
            reference = implementation_governance(
                "product-x",
                "backend-api",
                "backend-api",
                "impl-ref",
                "plan-1",
                related=[{"unit": "backend-api", "change_id": "plan-1", "role": "coordinator", "specs": []}],
            )
            change = create_change(root, "impl-ref", specs=("feature",), governance=reference)
            governance = json.loads((change / "governance.json").read_text(encoding="utf-8"))
            governance["workspace"]["related_changes"].append(
                {"unit": "backend-api", "change_id": "impl-ref", "role": "provider", "specs": [{"unit": "backend-api", "path": "openspec/changes/impl-ref/specs/feature/missing.md"}]}
            )
            (change / "governance.json").write_text(json.dumps(governance), encoding="utf-8")
            missing_spec = validate_governance_change(root, "impl-ref")
            self.assertIn("spec.reference", [item["code"] for item in missing_spec["diagnostics"]])

    def test_multi_repo_coordinator_archive_uses_binding(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            api = _member(base / "api", "backend-api", primary=True)
            web = _member(base / "web", "web", kind="frontend")
            fed.create_workspace("product-x", "Product X", "backend-api", [{"unit_id": "backend-api", "path": api}, {"unit_id": "web", "path": web}])
            related = [
                {"unit": "backend-api", "change_id": "workspace-plan", "role": "coordinator", "specs": []},
                {
                    "unit": "web",
                    "change_id": "web-export",
                    "role": "consumer",
                    "specs": [{"unit": "web", "path": "openspec/changes/web-export/specs/ui/spec.md"}],
                },
            ]
            create_change(api, "workspace-plan", specs=(), include_design=False, governance=coordinator_governance("product-x", "backend-api", "workspace-plan", related))
            create_change(
                web,
                "web-export",
                specs=("ui",),
                governance=implementation_governance(
                    "product-x",
                    "web",
                    "backend-api",
                    "web-export",
                    "workspace-plan",
                    related=[{"unit": "backend-api", "change_id": "workspace-plan", "role": "coordinator", "specs": []}],
                    role="consumer",
                ),
            )
            blocked = check_coordinator_archive(api, "workspace-plan")
            self.assertFalse(blocked["ok"])
            archive_dir = web / "openspec/changes/archive"
            archive_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(web / "openspec/changes/web-export"), str(archive_dir / "2026-01-01-web-export"))
            ok = check_coordinator_archive(api, "workspace-plan")
            self.assertTrue(ok["ok"], ok["diagnostics"])


class SessionGuardTests(unittest.TestCase):
    def _workspace(self, base: Path):
        api = _member(base / "api", "backend-api", primary=True)
        web = _member(base / "web", "web", kind="frontend")
        other = git_repo(base / "other")
        (other / "readme.txt").write_text("x", encoding="utf-8")
        commit_all(other, "other")
        result = fed.create_workspace("product-x", "Product X", "backend-api", [{"unit_id": "backend-api", "path": api}, {"unit_id": "web", "path": web}])
        self.assertEqual(result["status"], "ok", result.get("diagnostics"))
        return api, web, other

    def test_session_primary_only_and_env_injection(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            api, web, _other = self._workspace(base)
            blocked = build_session("product-x", root=web)
            self.assertEqual(blocked["status"], "blocked")
            self.assertEqual(blocked["code"], "workspace.primary-mismatch")
            session = build_session("product-x", root=api)
            self.assertEqual(session["status"], "ok")
            env = session["env"]
            self.assertEqual(env["HEK_WORKSPACE_ID"], "product-x")
            self.assertEqual(env["HEK_SESSION_SCOPE"], "workspace")
            self.assertTrue(env["HEK_WORKSPACE_BINDING"].endswith("product-x.json"))
            self.assertEqual(env["HEK_SESSION_ROOT"], str(api.resolve()))
            self.assertEqual(env["HEK_PRIMARY_UNIT"], "backend-api")
            self.assertEqual(set(session["writable_units"]), {"backend-api", "web"})
            missing = build_session("not-bound")
            self.assertEqual(missing["code"], "workspace.binding-stale")

    def test_guard_allows_bound_members_and_blocks_violations(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            api, web, other = self._workspace(base)
            session = build_session("product-x", root=api)
            env = session["env"]
            allowed = guard_path(web / "src" / "new-file.ts", env=env)
            self.assertTrue(allowed["allowed"], allowed)
            self.assertEqual(allowed["unit_id"], "web")
            # Unbound repository.
            unbound = guard_path(other / "readme.txt", env=env)
            self.assertFalse(unbound["allowed"])
            self.assertEqual(unbound["code"], "boundary.outside-workspace")
            self.assertEqual(unbound["exit_code"], 2)
            # Path outside any repository.
            loose = base / "loose.txt"
            loose.write_text("x", encoding="utf-8")
            outside = guard_path(loose, env=env)
            self.assertFalse(outside["allowed"])
            self.assertEqual(outside["code"], "boundary.outside-workspace")
            # Nested repository inside a bound member.
            nested = web / "nested"
            git_repo(nested)
            nested_result = guard_path(nested / "file.ts", env=env)
            self.assertFalse(nested_result["allowed"])
            self.assertEqual(nested_result["code"], "unit.nested")
            # Member repository without harness.
            bare = git_repo(base / "bare-member")
            (bare / "x.txt").write_text("x", encoding="utf-8")
            binding = dict(get_binding("product-x"))
            binding["units"] = [*binding["units"], {"unit_id": "bare", "path": str(bare)}]
            save_binding(binding)
            regenerated = fed.regenerate_briefs("product-x", binding=binding)
            self.assertTrue(regenerated["ok"], regenerated)
            harness = guard_path(bare / "x.txt", env=env)
            self.assertFalse(harness["allowed"])
            self.assertIn(harness["code"], ("unit.no-harness", "harness.mismatch"))
            # Unit session boundary checks.
            cross = guard_path(web / "src" / "file.ts", session_root=api, env={})
            self.assertFalse(cross["allowed"])
            self.assertEqual(cross["code"], "boundary.cross-repo")
            inner = git_repo(api / "inner")
            nested_unit = guard_path(inner / "f.ts", session_root=api, env={})
            self.assertEqual(nested_unit["code"], "unit.nested")
            unit_ok = guard_path(api / "src" / "f.py", session_root=api, env={})
            self.assertTrue(unit_ok["allowed"])
            # Stale binding (identity changed after brief generation) blocks writes.
            changed = add_membership(load_identity(web), "team-z", primary=False)
            write_identity(web, changed)
            stale = guard_path(web / "src" / "new-file.ts", env=env)
            self.assertFalse(stale["allowed"])
            self.assertEqual(stale["code"], "workspace.binding-stale")
            # Missing binding path blocks.
            missing_env = dict(env, HEK_WORKSPACE_BINDING=str(base / "nope.json"))
            missing = guard_path(api / "src" / "f.py", env=missing_env)
            self.assertFalse(missing["allowed"])
            self.assertEqual(missing["code"], "workspace.binding-stale")


class BoardAndMembershipTests(unittest.TestCase):
    def _workspace(self, base: Path, changes: int = 0, with_coordinator: bool = True):
        api = _member(base / "api", "backend-api", primary=True)
        web = _member(base / "web", "web", kind="frontend")
        if with_coordinator:
            related = [{"unit": "backend-api", "change_id": "workspace-plan", "role": "coordinator", "specs": []}]
            for index in range(changes):
                cid = f"impl-{index:03d}"
                create_change(api, cid, specs=("feature",), governance=implementation_governance("product-x", "backend-api", "backend-api", cid, "workspace-plan"))
                related.append({"unit": "backend-api", "change_id": cid, "role": "provider", "specs": [{"unit": "backend-api", "path": f"openspec/changes/{cid}/specs/feature/spec.md"}]})
            create_change(api, "workspace-plan", specs=(), include_design=False, governance=coordinator_governance("product-x", "backend-api", "workspace-plan", related))
            if changes == 0:
                commit_all(api, "coordinator fixture")
            else:
                commit_all(api, "changes fixture")
        result = fed.create_workspace("product-x", "Product X", "backend-api", [{"unit_id": "backend-api", "path": api}, {"unit_id": "web", "path": web}])
        self.assertEqual(result["status"], "ok", result.get("diagnostics"))
        return api, web

    def test_board_aggregation_cache_invalidation_pagination(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            api, web = self._workspace(base, changes=3)
            (api / "pending.txt").write_text("dirty", encoding="utf-8")
            first = board("product-x", page=1, page_size=2)
            self.assertEqual(first["status"], "ok")
            data = first["data"]
            self.assertFalse(data["cached"])
            self.assertEqual(data["primary_unit_id"], "backend-api")
            self.assertEqual(data["changes_total"], 4)
            self.assertTrue(data["pagination"]["has_more"])
            self.assertEqual(data["coordinator_change"]["change_id"], "workspace-plan")
            self.assertEqual(data["sessions"]["primary_unit_id"], "backend-api")
            self.assertEqual(data["extensions"], {})
            units = {unit["unit_id"]: unit for unit in data["units"]}
            self.assertEqual(units["backend-api"]["git"]["pending_count"], 1)
            self.assertEqual(set(units["web"]["brief"].keys()), {"stale", "missing"})
            second = board("product-x", page=2, page_size=2)
            self.assertTrue(second["data"]["cached"])
            self.assertEqual(second["data"]["pagination"]["page"], 2)
            self.assertFalse(second["data"]["pagination"]["has_more"])
            # Changes invalidate cache.
            (api / "pending2.txt").write_text("dirty2", encoding="utf-8")
            third = board("product-x", page=1, page_size=50)
            self.assertFalse(third["data"]["cached"])
            # Board does not write into OpenSpec change artifacts.
            before = sorted((path.relative_to(api).as_posix(), path.stat().st_mtime_ns) for path in (api / "openspec").rglob("*") if path.is_file())
            board("product-x", force_refresh=True)
            after = sorted((path.relative_to(api).as_posix(), path.stat().st_mtime_ns) for path in (api / "openspec").rglob("*") if path.is_file())
            self.assertEqual(before, after)

    def test_board_performance_cache_baseline(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            api, _web = self._workspace(base, changes=40)
            started = time.monotonic()
            first = board("product-x", page=1, page_size=20, force_refresh=True)
            first_elapsed = time.monotonic() - started
            started = time.monotonic()
            second = board("product-x", page=1, page_size=20)
            cached_elapsed = time.monotonic() - started
            self.assertEqual(first["status"], "ok")
            self.assertTrue(second["data"]["cached"])
            self.assertLess(first_elapsed, 20.0)
            self.assertLess(cached_elapsed, 1.5)
            self.assertLess(cached_elapsed, first_elapsed + 0.5)

    def test_workspace_run_gates_and_commit_summary(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            api, web = self._workspace(base, changes=0)
            progress: list[dict] = []
            outcome = board_run_gates("product-x", stage="review", tier="fast", on_progress=progress.append)
            self.assertEqual(len(outcome["units"]), 2)
            self.assertTrue(progress)
            summary = fed.board_commit_summary("product-x")
            self.assertEqual(summary["status"], "ok")
            self.assertEqual(len(summary["units"]), 2)
            (web / "dirty.txt").write_text("x", encoding="utf-8")
            git_status = gitops.git_status(web)
            self.assertGreaterEqual(git_status["pending_count"], 1)
            self.assertIn("dirty.txt", [item["path"] for item in git_status["files"]])

    def test_add_member_routes_uninitialized_then_associates(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            api = _member(base / "api", "backend-api", primary=True)
            fed.create_workspace("product-x", "Product X", "backend-api", [{"unit_id": "backend-api", "path": api}])
            fresh = git_repo(base / "fresh-member")
            routing = add_member_plan("product-x", fresh)
            self.assertEqual(routing["status"], "onboarding-required")
            self.assertEqual(routing["next_action"], "initialize-and-associate")
            self.assertEqual(routing["prefill"]["workspace_id"], "product-x")
            self.assertFalse((fresh / ".hek").exists())
            self.assertEqual(len(get_binding("product-x")["units"]), 1)
            # Initialize then associate through plan/apply.
            init_project(fresh, unit_id="fresh-member", workspace_id="other-ws", primary=False, commit=True)
            plan = add_member_plan("product-x", fresh)
            self.assertEqual(plan["status"], "preview")
            applied = apply_member_plan("product-x", fresh, plan["plan_id"])
            self.assertEqual(applied["status"], "ok", applied)
            identity = load_identity(fresh)
            self.assertTrue(any(item["workspace_id"] == "product-x" for item in identity["workspaces"]))
            self.assertTrue(any(unit["unit_id"] == "fresh-member" for unit in get_binding("product-x")["units"]))
            self.assertTrue((fresh / ".hek/state/workspace/product-x/brief.json").is_file())
            duplicate = add_member_plan("product-x", fresh)
            self.assertEqual(duplicate["status"], "blocked")
            self.assertIn("workspace.duplicate-membership", [item["code"] for item in duplicate["diagnostics"]])

    def test_set_primary_and_remove_member(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            api, web = self._workspace(base, changes=0)
            plan = set_primary_plan("product-x", "web")
            self.assertEqual(plan["status"], "preview")
            self.assertEqual(len(plan["child_plans"]), 2)
            outcome = set_primary_apply("product-x", plan["plan_id"])
            self.assertEqual(outcome["status"], "ok", outcome)
            self.assertTrue(any(item["workspace_id"] == "product-x" and item["primary"] for item in load_identity(web)["workspaces"]))
            self.assertFalse(any(item["workspace_id"] == "product-x" and item["primary"] for item in load_identity(api)["workspaces"]))
            self.assertEqual(get_binding("product-x")["primary_unit_id"], "web")
            # Removing primary without selecting a new primary is blocked.
            blocked_remove = remove_member_plan("product-x", "web")
            self.assertEqual(blocked_remove["status"], "blocked")
            self.assertIn("workspace.primary-missing", [item["code"] for item in blocked_remove["diagnostics"]])
            remove_plan = remove_member_plan("product-x", "backend-api")
            self.assertEqual(remove_plan["status"], "preview")
            removed = apply_remove_member("product-x", remove_plan["plan_id"])
            self.assertEqual(removed["status"], "ok", removed)
            self.assertEqual([unit["unit_id"] for unit in get_binding("product-x")["units"]], ["web"])

    def test_workspace_compat(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            api = _member(base / "api", "backend-api", primary=True)
            web = _member(base / "web", "web", kind="frontend")
            api_identity = load_identity(api)
            api_identity["repo_url"] = "https://git.example.com/api.git"
            api_identity["publishes"] = [{"contract": "api-http", "artifact": "dist/openapi.yaml", "version": "1.3.0"}]
            write_identity(api, api_identity)
            web_identity = load_identity(web)
            web_identity["consumes"] = [{"contract": "api-http", "provider_repo": "https://git.example.com/api.git", "version": "^1.2.0", "snapshot": ".hek/project/contracts/api-http.snapshot.json"}]
            write_identity(web, web_identity)
            (web / ".hek/project/contracts").mkdir(parents=True, exist_ok=True)
            (web / ".hek/project/contracts/api-http.snapshot.json").write_text("{}", encoding="utf-8")
            fed.create_workspace("product-x", "Product X", "backend-api", [{"unit_id": "backend-api", "path": api}, {"unit_id": "web", "path": web}])
            compat = check_workspace_compat("product-x")
            self.assertTrue(compat["ok"], compat["diagnostics"])
            (web / ".hek/project/contracts/api-http.snapshot.json").unlink()
            missing_snapshot = check_workspace_compat("product-x")
            self.assertFalse(missing_snapshot["ok"])
            self.assertIn("contract.version", [item["code"] for item in missing_snapshot["diagnostics"]])
            web_identity["consumes"][0]["provider_repo"] = "https://git.example.com/other.git"
            write_identity(web, web_identity)
            mismatch = check_workspace_compat("product-x")
            self.assertIn("contract.provider-mismatch", [item["code"] for item in mismatch["diagnostics"]])

    def test_mcp_extension_reserved(self) -> None:
        from hek_core.adapters.environment import capabilities, handshake_data

        caps = capabilities()
        self.assertFalse(caps["workspace_mcp"])
        self.assertIn("extensions", caps)
        self.assertIn("extensions", handshake_data())


if __name__ == "__main__":
    unittest.main()
