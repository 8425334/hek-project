## Why

当前 HEK 自有的 `engineering` 治理 Skill 存在三份副本：Core 安装资产（`hek-core/assets/engineering/**`）、全局物化目录（`~/.hek-desktop/skills/engineering/**`）与项目级平台 Skill 根（`.claude/skills/engineering/**` 等，随 Agent 平台变化）。三份副本带来以下问题：

- **重复与漂移**：`hek check` 的 `skills`（全局物化）与 `platform-skills`（项目注册）检查、修复、升级、重装、迁移与卸载逻辑都在对抗副本漂移，却没有单一权威读取通道。
- **违反 HEK ↔ Agent 边界**：`docs/refactor-baseline.zh.md` §2.5 与根级 `CLAUDE.md` 要求 Agent 与 HEK 的通信只走 HEK MCP Server，但 root entry、onboarding guide 与 handoff prompt 目前都让 Agent 读取 `~/.hek-desktop/skills/engineering/SKILL.md` 等文件路径；该路径位于项目根之外，受 Agent 沙箱与权限限制。
- **版本耦合**：Agent 读到的是项目上次同步的 Skill 版本，Core 升级后必须重装/修复才能刷新，且 Core 已暴露的 MCP resource `hek://skill/engineering`（`hek-core/src/hek_core/mcp/resources.py`）反而以全局文件为优先来源。
- **删除需求**：用户在目标项目中看到的 `.claude/skills/engineering`、`.agents/skills/engineering` 等副本应被删除，改由 HEK Core 统一托管，随运行中的 MCP Server 提供。

本次变更将 `engineering` Skill 收敛为“Core 安装资产唯一源 + HEK MCP Server 唯一读取通道”，不再向全局目录或项目 Skill 根写入 `engineering` 副本；OpenSpec 原生 `openspec-*` Skill、Claude `/opsx` 命令与 `openspec/schemas/harness-engineering/` 不属于 HEK 治理 Skill，保持项目级注册不变。

## What Changes

- **Core 托管工程 Skill（唯一源）**：`hek-core/assets/engineering/**` 作为唯一来源；删除 `~/.hek-desktop/skills/engineering/**` 的物化写入与项目级 `engineering/**` 注册；`ensure_guide()` 负责幂等清理全局遗留 `skills/engineering/` 目录。
- **MCP 完整托管通道**：扩展 HEK MCP resources 为 Skill 资源树（`hek://skill/engineering` → `SKILL.md`，`hek://skill/engineering/<相对路径>` → `manifest.yaml`、`profiles/*.yaml`、`references/*.md`），新增 `hek_skill_read(path?="SKILL.md")` MCP 工具供不支持 resources 或更习惯工具调用的 Agent 按需读取，返回 `version`、可用文件列表与内容；严格白名单校验，拒绝越界路径。
- **遗留副本清理（不兼容重构）**：onboarding 不再写入 `engineering` 平台文件；upgrade/reinstall/repair/migration 计划发现项目已知 Skill root 下存在 `engineering/**` 即生成 `remove` 动作无条件移除（走 `Plan → Confirm → Apply → Receipt`、备份与回滚），不保留“用户修改副本”、不做摘要兼容判断。旧收据 `managed_files` 中的工程 Skill 条目仍由 uninstall 摘要校验删除。
- **检查与诊断改造**：`skills` 检查只校验 Core 资产完整性（`core_ok`/`version`/文件数），不再要求全局目录物化；`platform-skills` 只校验 `openspec-*` Skill 与 `/opsx` 命令；新增 `skill-copies` 检查与诊断码 `onboarding.legacy-skill-copy`（阻塞，可修复），并更新 `contracts/diagnostics.yaml`。
- **提示语、Handoff 与 Desktop**：root 入口模板、onboarding guide 模板、`handoff()` prompt/instructions 改为指向 `hek://skill/engineering` 与 `hek_skill_read`，不再给出文件路径；`handoff` 返回字段 **BREAKING**：`engineering_skill`（文件路径）替换为 `engineering_skill_resource`（`hek://skill/engineering`）；Desktop onboarding prompt 与 i18n（English/简体中文）及 `core_i18n` 检查消息映射同步更新。
- **Skill 内容自描述改造**：`assets/engineering/SKILL.md` 与 `references/*.md` 中的相对文件读取说明改为 MCP resource URI / `hek_skill_read(path=...)`；`manifest.yaml` 版本 `2.0.0 → 2.1.0` 并声明 `hosting: mcp`。
- **兼容与收尾**：不改 `.hek/VERSION`、`kit-identity.json`、`onboarding.json` 的结构（仅 `managed_files` 不再含 engineering 项）；`collect_kit_assets()` 仍包含 `engineering` 资产用于 Core kit 指纹；按仓库规则用 `scripts/bump_version.py` 递增 `2.0.X`；同步 `README.md`、`CLAUDE.md`、`hek-core/README.md`、`docs/migration-manual.zh.md` 与 `docs/refactor-baseline.zh.md` 修订说明。

## Capabilities

### New Capabilities

- `engineering-skill-hosting`：HEK Core 对 `engineering` 治理 Skill 的唯一托管、MCP 资源树与读取工具、无项目/全局副本约束、遗留副本检测与事务化清理、提示语与 handoff 引用、检查/诊断与卸载兼容。

### Modified Capabilities

无。既有能力（`onboarding-migration-desktop`、`core-runtime-contracts` 等）的 GUI-only、Plan → Confirm → Apply → Receipt 与契约约束保持不变，本变更对 Skill 托管、检查与清理的规范增量由新能力 `engineering-skill-hosting` 承载。

## Impact

- **Core 模块**：
  - `hek-core/src/hek_core/engine/onboarding/`：`engineering_skill.py`、`guide.py`、`platform_skills.py`、`service.py`、`agent_state.py`、`legacy_refs.py`；
  - `hek-core/src/hek_core/mcp/`：`resources.py`、`tools.py`、`server.py`、`__init__.py`；
  - `hek-core/src/hek_core/engine/repair/`：`service.py`、`uninstall.py`；
  - `hek-core/src/hek_core/engine/migration/service.py`、`hek-core/src/hek_core/engine/hooks.py`、`hek-core/src/hek_core/engine/governance.py`；
  - `hek-core/src/hek_core/contracts/diagnostics.yaml`。
- **Core 资产**：`hek-core/assets/engineering/{SKILL.md,manifest.yaml,references/*.md}`、`hek-core/assets/templates/root/{agents,claude,gemini}.md.tmpl`、`hek-core/assets/guides/agent-onboarding.md.tmpl`。
- **Desktop**：`hek-desktop/src/hek_desktop/components/onboarding/wizard.py`、`i18n.py`、`services/core_i18n.py`。
- **API/MCP 影响**：MCP 新增资源树与 `hek_skill_read` 工具（向后兼容）；`onboarding.handoff` 响应字段 `engineering_skill` → `engineering_skill_resource`（BREAKING，Core 与 Desktop 同版本发布）；`hek_project_check` 检查项消息与诊断码更新。
- **数据/持久化**：项目 `.hek/state/onboarding.json` 的 `managed_files` 不再记录 `engineering` 平台文件；既有收据与备份结构不变，旧项目升级/修复时事务化无条件删除项目内遗留 engineering Skill 目录。
- **文档与测试**：`README.md`、`CLAUDE.md`、`hek-core/README.md`、`docs/migration-manual.zh.md`、`docs/refactor-baseline.zh.md` 修订说明；Core 单元测试（`test_mcp.py`、`test_agent_state.py`、`test_upgrade.py`、`test_adapters.py`、`test_onboarding.py`、`test_contracts.py` 等）与 Desktop 离屏测试更新。
- **用户可见变化**：新接入项目不再出现 `.claude/skills/engineering` 等工程 Skill 副本；旧项目升级/修复后该副本被移除（用户修改过的保留并提示）；Agent 通过 HEK MCP 读取工程 Skill。
