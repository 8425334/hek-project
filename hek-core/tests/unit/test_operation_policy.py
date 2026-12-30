from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tests.support import isolated_env

from hek_core.engine import hooks, operation_policy
from hek_core.engine.agent_runtime import DesktopPermissionBroker, PermissionRequest, default_permission_options


def _enable_policy(deny_patterns: list[str] | None = None) -> Path:
    path = operation_policy.policy_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "schema_version: 1",
        "enabled: true",
        "rules:",
        "  read: allow",
        "  test: allow",
        "  local_write: allow",
        "  commit: ask",
        "  merge: ask",
        "  deploy: deny",
    ]
    if deny_patterns:
        lines.append("deny_patterns:")
        lines.extend(f'  - "{item}"' for item in deny_patterns)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


class OperationPolicyTests(unittest.TestCase):
    def test_classifies_tool_calls_into_six_tiers(self) -> None:
        cases = [
            ("Read", {"file_path": "a.py"}, "read"),
            ("Bash", {"command": "ls -la"}, "read"),
            ("Bash", {"command": "pytest tests -q"}, "test"),
            ("Bash", {"command": "npm test"}, "test"),
            ("Write", {"file_path": "a.py"}, "local_write"),
            ("Bash", {"command": "npm install"}, "local_write"),
            ("Bash", {"command": "git commit -m x"}, "commit"),
            ("Bash", {"command": "git rebase main"}, "merge"),
            ("Bash", {"command": "git push origin main"}, "deploy"),
            ("Bash", {"command": "kubectl apply -f x.yaml"}, "deploy"),
            ("Bash", {"command": "git status && git push"}, "deploy"),
            ("Bash", {"command": "echo hi > out.txt"}, "local_write"),
            ("CustomTool", {"foo": "bar"}, "local_write"),
        ]
        for tool_name, tool_input, expected in cases:
            with self.subTest(tool=tool_name, input=tool_input):
                self.assertEqual(
                    operation_policy.classify_tool_call(tool_name, tool_input),
                    expected,
                )

    def test_disabled_policy_does_not_block_anything(self) -> None:
        with isolated_env():
            outcome = operation_policy.evaluate_policy("Bash", {"command": "rm -rf /"})
            self.assertFalse(outcome["enabled"])
            self.assertEqual(outcome["decision"], "allow")
            self.assertEqual(outcome["rule"], "disabled")

    def test_enabled_policy_defaults_and_deny_precedence(self) -> None:
        with isolated_env():
            _enable_policy(deny_patterns=["pytest*"])
            allow = operation_policy.evaluate_policy("Bash", {"command": "git status"})
            self.assertEqual((allow["decision"], allow["tier"]), ("allow", "read"))
            ask = operation_policy.evaluate_policy("Bash", {"command": "git commit -m x"})
            self.assertEqual((ask["decision"], ask["tier"]), ("ask", "commit"))
            deploy = operation_policy.evaluate_policy("Bash", {"command": "git push"})
            self.assertEqual((deploy["decision"], deploy["tier"]), ("deny", "deploy"))
            pattern = operation_policy.evaluate_policy("Bash", {"command": "pytest tests"})
            self.assertEqual((pattern["decision"], pattern["rule"]), ("deny", "deny_pattern"))
            dangerous = operation_policy.evaluate_policy("Bash", {"command": "rm -rf /"})
            self.assertEqual((dangerous["decision"], dangerous["rule"]), ("deny", "builtin_dangerous"))
            safe_rm = operation_policy.evaluate_policy("Bash", {"command": "rm -rf /tmp/x"})
            self.assertEqual(safe_rm["decision"], "allow")

    def test_invalid_policy_fails_loudly(self) -> None:
        with isolated_env():
            path = operation_policy.policy_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("schema_version: 1\nenabled: true\nrules:\n  deploy: maybe\n", encoding="utf-8")
            with self.assertRaises(operation_policy.OperationPolicyError):
                operation_policy.load_policy()

    def test_broker_applies_policy_before_desktop_queue(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env() as base:
            _enable_policy()
            root = base / "project"
            root.mkdir(parents=True, exist_ok=True)
            del directory
            broker = DesktopPermissionBroker(
                root,
                session_id="ds-test-session",
                session_token="token",
            )
            allowed = broker(
                PermissionRequest(
                    tool_name="Bash",
                    title="Run shell command",
                    input={"command": "git status"},
                    options=default_permission_options(),
                )
            )
            self.assertTrue(allowed.allowed)
            denied = broker(
                PermissionRequest(
                    tool_name="Bash",
                    title="Run shell command",
                    input={"command": "git push"},
                    options=default_permission_options(),
                )
            )
            self.assertFalse(denied.allowed)
            self.assertIn("operation policy", denied.message)
            log = (root / ".hek" / "state" / "operation.log").read_text(encoding="utf-8")
            entries = [json.loads(line) for line in log.splitlines() if line.strip()]
            policy_entries = [item for item in entries if item.get("operation") == "agent.permission.policy"]
            self.assertEqual(len(policy_entries), 2)
            decisions = {item["extra"]["decision"] for item in policy_entries}
            self.assertEqual(decisions, {"allow", "deny"})

    def test_claude_pre_tool_hook_blocks_policy_denied_command(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            _enable_policy()
            payload = json.dumps(
                {"cwd": str(Path(directory)), "tool_name": "Bash", "tool_input": {"command": "rm -rf /"}}
            )
            code, _out, err = hooks.run_claude_pre_tool(payload)
            self.assertEqual(code, 2)
            self.assertIn("operation policy denied", err)


if __name__ == "__main__":
    unittest.main()
