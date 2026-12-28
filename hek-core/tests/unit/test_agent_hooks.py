from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tests.support import (
    commit_all,
    create_change,
    git_repo,
    init_project,
    isolated_env,
)

from hek_core.engine import hooks
from hek_core.engine.approval import center as approval_center
from hek_core.engine.onboarding.agent_hooks import (
    CLAUDE_PRE_TOOL_COMMAND,
    CLAUDE_SETTINGS_REL,
    CLAUDE_STOP_COMMAND,
    inspect_claude_hooks,
)
from hek_core.engine.onboarding.service import check_installation
from hek_core.engine.repair import service as repair_service


def _hook_project(directory: Path) -> Path:
    root = git_repo(directory / "hook-project")
    outcome = init_project(
        root,
        unit_id="hook-project",
        workspace_id="ws-hook",
        facts={"name": "Hook Project", "owner": "team", "commands": {"test": "true"}, "stack": ["python"]},
    )
    assert outcome.get("status") == "ok", outcome
    src = root / "src" / "app"
    src.mkdir(parents=True)
    (src / "core.py").write_text("print('ok')\n", encoding="utf-8")
    commit_all(root, "fixture")
    return root


def _approve_design(root: Path, change_id: str) -> None:
    preview = approval_center.preview_approval(
        root, scope="design", subject_id=change_id, requester="agent", change_id=change_id
    )
    approval_center.approve_subject(
        root,
        scope="design",
        subject_id=change_id,
        approver_id="alice",
        requester="agent",
        channel="desktop-gui",
        change_id=change_id,
        expected_digest=preview["digest"],
    )


def _pre_tool_payload(root: Path, file_path: str, tool: str = "Write") -> str:
    return json.dumps({"cwd": str(root), "tool_name": tool, "tool_input": {"file_path": file_path}})


class ClaudeHookInstallTests(unittest.TestCase):
    def test_onboarding_installs_hooks_and_preserves_user_settings(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "hook-install")
            settings = root / ".claude" / "settings.json"
            settings.parent.mkdir(parents=True)
            settings.write_text(
                json.dumps(
                    {
                        "permissions": {"allow": ["Bash(ls)"]},
                        "hooks": {
                            "PreToolUse": [
                                {"matcher": "Bash", "hooks": [{"type": "command", "command": "echo other-hook"}]}
                            ]
                        },
                    }
                ),
                encoding="utf-8",
            )
            outcome = init_project(root, unit_id="hook-install", agent="claude")
            self.assertEqual(outcome.get("status"), "ok", outcome)
            payload = json.loads(settings.read_text(encoding="utf-8"))
            self.assertEqual(payload["permissions"]["allow"], ["Bash(ls)"])
            pre_groups = payload["hooks"]["PreToolUse"]
            self.assertTrue(any(group.get("matcher") == "Bash" for group in pre_groups))
            commands = [
                hook["command"]
                for group in pre_groups
                for hook in group.get("hooks", [])
                if isinstance(hook, dict)
            ]
            self.assertIn("echo other-hook", commands)
            self.assertIn(CLAUDE_PRE_TOOL_COMMAND, commands)
            stop_commands = [
                hook["command"]
                for group in payload["hooks"]["Stop"]
                for hook in group.get("hooks", [])
                if isinstance(hook, dict)
            ]
            self.assertIn(CLAUDE_STOP_COMMAND, stop_commands)

            info = inspect_claude_hooks(root, "claude")
            self.assertTrue(info["current"], info)
            check = check_installation(root)
            self.assertTrue(check["ok"], check["diagnostics"])
            agent_hooks = [item for item in check["checks"] if item["name"] == "agent-hooks"][0]
            self.assertEqual(agent_hooks["status"], "passed")

            # Remove our hooks but keep user permissions -> check fails, repair restores.
            settings.write_text(json.dumps({"permissions": {"allow": ["Bash(ls)"]}}), encoding="utf-8")
            missing = check_installation(root)
            self.assertFalse(missing["ok"])
            self.assertIn("onboarding.hooks-missing", [item["code"] for item in missing["diagnostics"]])
            diag = repair_service.diagnose(root)
            self.assertIn("agent-hooks-missing", {item["id"] for item in diag["findings"]})
            repair = repair_service.apply_repair(root, diag["plan_id"])
            self.assertEqual(repair["status"], "ok", repair.get("errors"))
            restored = json.loads(settings.read_text(encoding="utf-8"))
            self.assertEqual(restored["permissions"]["allow"], ["Bash(ls)"])
            self.assertTrue(inspect_claude_hooks(root, "claude")["current"])
            self.assertTrue(check_installation(root)["ok"])

            # Invalid JSON is never clobbered and is reported as manual.
            settings.write_text("{not json", encoding="utf-8")
            invalid = check_installation(root)
            self.assertFalse(invalid["ok"])
            self.assertIn("onboarding.hooks-invalid", [item["code"] for item in invalid["diagnostics"]])
            diag_invalid = repair_service.diagnose(root)
            finding = next(item for item in diag_invalid["findings"] if item["id"] == "agent-hooks-invalid")
            self.assertEqual(finding["severity"], "manual")
            self.assertNotIn(CLAUDE_SETTINGS_REL, [action["target"] for action in diag_invalid["repairs"]])
            self.assertEqual(settings.read_text(encoding="utf-8"), "{not json")

    def test_non_claude_agent_has_no_hook_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "codex-project")
            outcome = init_project(root, unit_id="codex-project", agent="codex")
            self.assertEqual(outcome.get("status"), "ok", outcome)
            self.assertFalse((root / CLAUDE_SETTINGS_REL).exists())
            check = check_installation(root)
            self.assertTrue(check["ok"], check["diagnostics"])
            self.assertFalse(check["agent_hooks"]["applicable"])


class ClaudeHookRuntimeTests(unittest.TestCase):
    def test_pre_tool_blocks_source_edit_without_active_change(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _hook_project(Path(directory))
            source = root / "src" / "app" / "core.py"
            code, _out, err = hooks.run_claude_pre_tool(_pre_tool_payload(root, str(source)))
            self.assertEqual(code, 2)
            self.assertIn("gates.governance-change-required", err)
            self.assertIn("openspec-propose", err)
            # Relative path and other write tools are also covered.
            relative = json.dumps({"cwd": str(root), "tool_name": "Edit", "tool_input": {"file_path": "src/app/core.py"}})
            self.assertEqual(hooks.run_claude_pre_tool(relative)[0], 2)
            # Non-source, HEK-managed, and outside-project paths are allowed.
            self.assertEqual(hooks.run_claude_pre_tool(_pre_tool_payload(root, str(root / "README.md")))[0], 0)
            self.assertEqual(hooks.run_claude_pre_tool(_pre_tool_payload(root, str(root / ".claude" / "settings.json")))[0], 0)
            self.assertEqual(hooks.run_claude_pre_tool(_pre_tool_payload(root, str(root / ".claude" / "hooks" / "helper.py")))[0], 0)
            self.assertEqual(hooks.run_claude_pre_tool(_pre_tool_payload(root, str(Path(directory) / "outside.py")))[0], 0)
            read_payload = json.dumps({"cwd": str(root), "tool_name": "Read", "tool_input": {"file_path": str(source)}})
            self.assertEqual(hooks.run_claude_pre_tool(read_payload)[0], 0)

    def test_pre_tool_requires_complete_change_and_approval(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _hook_project(Path(directory))
            source = root / "src" / "app" / "core.py"
            create_change(root, "add-feature", specs=(), include_design=False)
            incomplete = hooks.run_claude_pre_tool(_pre_tool_payload(root, str(source)))
            self.assertEqual(incomplete[0], 2)
            self.assertIn("gates.governance-change-required", incomplete[2])

            create_change(root, "add-feature")
            pending = hooks.run_claude_pre_tool(_pre_tool_payload(root, str(source)))
            self.assertEqual(pending[0], 2)
            self.assertIn("approval.required", pending[2])

            _approve_design(root, "add-feature")
            allowed = hooks.run_claude_pre_tool(_pre_tool_payload(root, str(source)))
            self.assertEqual(allowed[0], 0, allowed[2])

            # Editing approved artifacts invalidates the approval digest.
            design = root / "openspec" / "changes" / "add-feature" / "design.md"
            design.write_text(design.read_text(encoding="utf-8") + "\n# changed after approval\n", encoding="utf-8")
            stale = hooks.run_claude_pre_tool(_pre_tool_payload(root, str(source)))
            self.assertEqual(stale[0], 2)
            self.assertIn("approval.required", stale[2])

    def test_pre_tool_fails_closed_when_approval_config_is_missing_or_invalid(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _hook_project(Path(directory))
            source = root / "src" / "app" / "core.py"
            create_change(root, "add-feature")
            approval_yaml = root / ".hek" / "project" / "approval.yaml"
            approval_yaml.unlink()
            missing = hooks.run_claude_pre_tool(_pre_tool_payload(root, str(source)))
            self.assertEqual(missing[0], 2)
            self.assertIn("approval.config-missing", missing[2])
            # Stop hook also fails closed instead of silently skipping approval.
            source.write_text(source.read_text(encoding="utf-8") + "# direct edit\n", encoding="utf-8")
            stop = hooks.run_claude_stop(json.dumps({"cwd": str(root)}))
            self.assertEqual(stop[0], 2)
            self.assertIn("approval.config-missing", stop[2])
            source.write_text("print('ok')\n", encoding="utf-8")

            approval_yaml.write_text("schema_version: 1\napprovers: []\n", encoding="utf-8")
            invalid = hooks.run_claude_pre_tool(_pre_tool_payload(root, str(source)))
            self.assertEqual(invalid[0], 2)
            self.assertIn("approval.config-invalid", invalid[2])

    def test_pre_tool_blocks_agent_edits_to_hek_control_files(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _hook_project(Path(directory))
            create_change(root, "add-feature")
            _approve_design(root, "add-feature")
            for relative in (
                ".hek/project/approval.yaml",
                ".hek/state/approvals/audit.jsonl",
                ".hek/state/approvals/design-deadbeef.json",
                ".hek/state/kit-identity.json",
                ".hek/state/onboarding.json",
                ".hek/state/agent-onboarding.json",
                ".hek/project/gates.yaml",
                ".hek/fitness/rules/custom.md",
                "openspec/changes/add-feature/approval.json",
            ):
                code, _out, err = hooks.run_claude_pre_tool(_pre_tool_payload(root, str(root / relative)))
                self.assertEqual(code, 2, relative)
                self.assertIn("governance.control-path-protected", err, relative)

    def test_stop_hook_reports_ungoverned_source_changes(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _hook_project(Path(directory))
            payload = json.dumps({"cwd": str(root), "hook_event_name": "Stop"})
            self.assertEqual(hooks.run_claude_stop(payload)[0], 0)
            source = root / "src" / "app" / "core.py"
            source.write_text(source.read_text(encoding="utf-8") + "# direct edit\n", encoding="utf-8")
            code, _out, err = hooks.run_claude_stop(payload)
            self.assertEqual(code, 2)
            self.assertIn("gates.governance-change-required", err)
            create_change(root, "fix-issue")
            _approve_design(root, "fix-issue")
            self.assertEqual(hooks.run_claude_stop(payload)[0], 0)

    def test_hooks_are_noop_outside_hek_projects(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "main.py"
            target.write_text("print(1)\n", encoding="utf-8")
            self.assertEqual(hooks.run_claude_pre_tool(_pre_tool_payload(root, str(target)))[0], 0)
            self.assertEqual(hooks.run_claude_stop(json.dumps({"cwd": str(root)}))[0], 0)
            self.assertEqual(hooks.run_claude_pre_tool("not-json")[0], 0)
            self.assertEqual(hooks.dispatch_claude_hook("claude-pre-tool", "")[0], 0)
            self.assertEqual(hooks.dispatch_claude_hook("unknown", "")[0], 1)

    def test_cli_parser_wires_hook_commands(self) -> None:
        from hek_core.cli.main import build_parser

        parser = build_parser()
        pre = parser.parse_args(["hook", "claude-pre-tool"])
        self.assertEqual(pre.hook_command, "claude-pre-tool")
        stop = parser.parse_args(["hook", "claude-stop"])
        self.assertEqual(stop.hook_command, "claude-stop")
        self.assertTrue(callable(pre.handler))


if __name__ == "__main__":
    unittest.main()
