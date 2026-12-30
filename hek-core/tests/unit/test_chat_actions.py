from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tests.support import isolated_env

from hek_core.engine import chat_actions
from hek_core.engine.skills import catalog, service, store

from tests.unit.test_skills import _make_pack


def _install_pack(base: Path, *, name: str, version: str = "1.0.0", actions: list[dict]) -> None:
    manifest = {
        "schema_version": 1,
        "name": name,
        "version": version,
        "description": "External skill",
        "entry": "SKILL.md",
        "actions": actions,
    }
    pack = _make_pack(base / f"pack-{name}", name=name, version=version, manifest_override=manifest)
    plan = service.skill_import_plan(pack, "global")
    assert plan["status"] == "preview", plan
    applied = service.skill_import_apply(plan["plan_id"], confirm=True)
    assert applied["status"] == "ok", applied


class ChatActionsCatalogTests(unittest.TestCase):
    def test_default_catalog_has_four_builtin_actions(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "project"
            root.mkdir()
            result = chat_actions.catalog_chat_actions(root, locale="en")
            self.assertEqual(result["status"], "ok")
            actions = result["actions"]
            self.assertEqual(
                [item["id"] for item in actions],
                [
                    "skills-creator.create_skill",
                    "workspace-actions.requirement_create",
                    "workspace-actions.requirement_explore",
                    "workspace-actions.code_analysis",
                ],
            )
            self.assertEqual([item["order"] for item in actions], [5, 10, 20, 30])
            self.assertEqual(
                [item["icon"] for item in actions],
                ["auto_fix_high", "add_task", "explore", "code"],
            )
            creator = actions[0]
            self.assertEqual(creator["skill"], "skills-creator")
            self.assertEqual(creator["source"], "builtin")
            self.assertEqual(creator["kind"], "prompt")
            self.assertEqual(creator["title"], {"i18n_key": "workspace.chat.aux_skill_creator"})
            self.assertEqual(creator["description"], {"i18n_key": "workspace.chat.aux_skill_creator_desc"})
            self.assertEqual(creator["prompt_i18n_key"], "workspace.chat.prompt_skill_creator")
            self.assertIsNone(creator["prompt"])
            self.assertEqual(creator["reference"], "references/pack-format.md")
            self.assertEqual(actions[1]["skill"], "workspace-actions")
            self.assertEqual(actions[1]["source"], "builtin")
            self.assertEqual(actions[1]["kind"], "prompt")
            self.assertEqual(actions[1]["title"], {"i18n_key": "workspace.chat.aux_requirement_create"})
            self.assertEqual(actions[1]["description"], {"i18n_key": "workspace.chat.aux_requirement_create_desc"})
            self.assertEqual(actions[1]["prompt_i18n_key"], "workspace.chat.prompt_requirement_create")
            self.assertIsNone(actions[1]["prompt"])
            self.assertEqual(actions[1]["reference"], "references/requirement-create.md")

    def test_imported_action_merges_by_order_and_respects_disable(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root = base / "project"
            root.mkdir()
            _install_pack(
                base,
                name="internal-troubleshoot",
                actions=[
                    {
                        "id": "investigate",
                        "labels": {"title": {"en": "Troubleshoot", "zh-CN": "问题排查"}},
                        "icon": "bug_report",
                        "order": 5,
                        "prompt": {"en": "Investigate {project_name}", "zh-CN": "排查 {project_name}"},
                    },
                    {
                        "id": "wrap_up",
                        "labels": {"title": {"en": "Wrap up"}},
                        "order": 50,
                        "prompt": {"en": "Summarize findings"},
                    },
                ],
            )
            result = chat_actions.catalog_chat_actions(
                root,
                locale="zh-CN",
                context={"project_name": "demo", "root": str(root), "workspace": "ws"},
            )
            ids = [item["id"] for item in result["actions"]]
            self.assertEqual(
                ids,
                [
                    "internal-troubleshoot.investigate",
                    "skills-creator.create_skill",
                    "workspace-actions.requirement_create",
                    "workspace-actions.requirement_explore",
                    "workspace-actions.code_analysis",
                    "internal-troubleshoot.wrap_up",
                ],
            )
            investigate = result["actions"][0]
            self.assertEqual(investigate["source"], "global")
            self.assertEqual(investigate["title"], {"i18n": {"en": "Troubleshoot", "zh-CN": "问题排查"}})
            self.assertEqual(investigate["prompt"], "排查 demo")
            self.assertIsNone(investigate["prompt_i18n_key"])
            wrap_up = result["actions"][-1]
            self.assertEqual(wrap_up["prompt"], "Summarize findings")

            # disable action override hides only that action
            plan = service.skill_set_enabled_plan(
                scope="global",
                action_id="internal-troubleshoot.wrap_up",
                enabled=False,
            )
            self.assertEqual(service.skill_set_enabled_apply(plan["plan_id"], confirm=True)["status"], "ok")
            ids_after = [item["id"] for item in chat_actions.catalog_chat_actions(root, locale="en")["actions"]]
            self.assertNotIn("internal-troubleshoot.wrap_up", ids_after)
            self.assertEqual(len(ids_after), 5)

            # disabling the imported skill removes all its actions
            skill_plan = service.skill_set_enabled_plan(
                scope="global",
                skill="internal-troubleshoot",
                enabled=False,
            )
            self.assertEqual(service.skill_set_enabled_apply(skill_plan["plan_id"], confirm=True)["status"], "ok")
            ids_disabled = [item["id"] for item in chat_actions.catalog_chat_actions(root, locale="en")["actions"]]
            self.assertEqual(
                ids_disabled,
                [
                    "skills-creator.create_skill",
                    "workspace-actions.requirement_create",
                    "workspace-actions.requirement_explore",
                    "workspace-actions.code_analysis",
                ],
            )

    def test_prompt_variables_and_locale_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root = base / "project"
            root.mkdir()
            _install_pack(
                base,
                name="var-skill",
                actions=[
                    {
                        "id": "vars",
                        "labels": {
                            "title": {"en": "English title", "zh-CN": "中文标题"},
                            "description": {"en": "English description"},
                        },
                        "prompt": {
                            "en": "Project {project_name} root {root} ws {workspace} lang {language}: {input}",
                            "zh-CN": "项目 {project_name} 根目录 {root} 工作区 {workspace} 语言 {language}：{input}",
                        },
                    }
                ],
            )
            context = {
                "project_name": "demo-project",
                "root": str(root),
                "workspace": "ws-1",
            }
            result = chat_actions.catalog_chat_actions(root, locale="en", context=context)
            action = next(item for item in result["actions"] if item["id"] == "var-skill.vars")
            self.assertEqual(
                action["prompt"],
                f"Project demo-project root {root} ws ws-1 lang en: {{input}}",
            )
            self.assertEqual(action["title"], {"i18n": {"en": "English title", "zh-CN": "中文标题"}})
            self.assertEqual(action["description"], {"i18n": {"en": "English description"}})
            zh = chat_actions.catalog_chat_actions(root, locale="zh-CN", context=context)
            zh_action = next(item for item in zh["actions"] if item["id"] == "var-skill.vars")
            self.assertIn("项目 demo-project", zh_action["prompt"])
            self.assertIn("语言 zh-CN", zh_action["prompt"])
            # unknown locale falls back to en, then first sorted key
            self.assertEqual(chat_actions.pick_locale_text({"en": "E", "zh-CN": "Z"}, "fr-FR"), "E")
            self.assertEqual(chat_actions.pick_locale_text({"zh-CN": "Z", "ja": "J"}, "ja-JP"), "J")
            self.assertEqual(chat_actions.pick_locale_text({"zh-CN": "Z", "ja": "J"}, "fr"), "J")
            self.assertEqual(
                chat_actions.render_prompt("x {project} y {input} z {language}", {"project": "P", "language": "en"}),
                "x P y {input} z en",
            )

    def test_when_conditions_filter_actions(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root = base / "project"
            root.mkdir()
            _install_pack(
                base,
                name="conditional-skill",
                actions=[
                    {
                        "id": "needs_openspec",
                        "labels": {"title": {"en": "Needs openspec"}},
                        "prompt": {"en": "check openspec"},
                        "when": {"project_markers": ["openspec"]},
                    },
                    {
                        "id": "claude_only",
                        "labels": {"title": {"en": "Claude only"}},
                        "prompt": {"en": "claude"},
                        "when": {"agent": ["claude"]},
                    },
                    {
                        "id": "zh_only",
                        "labels": {"title": {"en": "Chinese only"}},
                        "prompt": {"en": "zh"},
                        "when": {"language": ["zh-CN"]},
                    },
                    {
                        "id": "always",
                        "labels": {"title": {"en": "Always"}},
                        "prompt": {"en": "always"},
                    },
                ],
            )
            ids = lambda payload: [item["id"] for item in payload["actions"]]  # noqa: E731
            base_actions = chat_actions.catalog_chat_actions(
                root, locale="en", context={"agent": "opencode"}
            )
            self.assertNotIn("conditional-skill.needs_openspec", ids(base_actions))
            self.assertNotIn("conditional-skill.claude_only", ids(base_actions))
            self.assertNotIn("conditional-skill.zh_only", ids(base_actions))
            self.assertIn("conditional-skill.always", ids(base_actions))

            (root / "openspec").mkdir()
            matched = chat_actions.catalog_chat_actions(
                root, locale="zh-CN", context={"agent": "claude"}
            )
            self.assertIn("conditional-skill.needs_openspec", ids(matched))
            self.assertIn("conditional-skill.claude_only", ids(matched))
            self.assertIn("conditional-skill.zh_only", ids(matched))

            # marker via symlink is not followed
            other = base / "other"
            other.mkdir()
            (other / "openspec").mkdir()
            link_root = base / "link-project"
            link_root.mkdir()
            try:
                (link_root / "openspec").symlink_to(other / "openspec")
            except (OSError, NotImplementedError):
                pass
            else:
                linked = chat_actions.catalog_chat_actions(link_root, locale="en")
                self.assertNotIn("conditional-skill.needs_openspec", ids(linked))

    def test_action_kind_run_rejected_at_validation(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            manifest = {
                "schema_version": 1,
                "name": "run-skill",
                "version": "1.0.0",
                "description": "Direct run actions are not supported yet",
                "entry": "SKILL.md",
                "actions": [
                    {
                        "id": "direct",
                        "kind": "run",
                        "labels": {"title": {"en": "Direct"}},
                        "prompt": {"en": "run"},
                    }
                ],
            }
            pack = _make_pack(base / "pack", name="run-skill", manifest_override=manifest)
            plan = service.skill_import_plan(pack, "global")
            self.assertEqual(plan["status"], "blocked")
            self.assertEqual(plan["error_code"], "skill.action-kind-unsupported")
            self.assertFalse((store.global_plugins_dir() / "run-skill").exists())

    def test_catalog_blocks_when_root_invalid_and_diagnostics_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root = base / "project"
            root.mkdir()
            # corrupt unmanaged directory alongside a valid builtin catalog
            bad = store.global_plugins_dir() / "bad-pack"
            bad.mkdir(parents=True)
            (bad / "SKILL.md").write_text("---\nname: bad-pack\ndescription: x\n---\nbody\n", encoding="utf-8")
            result = chat_actions.catalog_chat_actions(root)
            self.assertEqual(result["status"], "ok")
            self.assertEqual(len(result["actions"]), 4)
            self.assertIn("skill.state-missing", [item["code"] for item in result["diagnostics"]])


if __name__ == "__main__":
    unittest.main()
