# Design

## Design Summary

把 HEK 自有的 `engineering` 治理 Skill 收敛为「Core 安装资产唯一源 + HEK MCP Server 唯一读取通道」，删除全局目录与项目 Skill 根中的 `engineering` 副本，并让旧项目的事务化清理、检查与诊断、提示语和 Desktop 文案同步收敛：

1. **唯一源**：`hek-core/assets/engineering/**` 是资产唯一来源；`engineering_skill.py` 只保留 Core 资产访问与完整性检查，删除全局物化与目录比较逻辑。
2. **MCP 托管**：扩展 `mcp/resources.py` 为 Skill 资源树（入口 `hek://skill/engineering` + `hek://skill/engineering/<相对路径>`），并在 `mcp/tools.py` 新增 `hek_skill_read(path?="SKILL.md")` 工具；资源与工具均只读 Core 资产，严格白名单校验。
3. **停止写入 + 旧副本清理（不兼容重构）**：`platform_skill_files()` 只保留 `openspec-*` 原生 Skill 与 Claude `/opsx` 命令；onboarding 不再写入 engineering 平台文件；onboarding/upgrade/reinstall/repair/migration 对项目 Skill root 下的 `engineering/**` 生成无条件 `remove` 动作；`ensure_guide()` 幂等移除全局 `skills/engineering/`。
4. **检查与诊断**：`skills` 检查只验证 Core 资产完整性；`platform-skills` 只验证 OpenSpec 原生 Skill；新增 `skill-copies` 检查（阻塞诊断 `onboarding.legacy-skill-copy`）。
5. **提示语与 handoff**：root 模板、guide 模板、`handoff()` prompt/instructions、hooks 阻断文案、Desktop prompt/i18n 全部改为引用 MCP 资源 URI 与 `hek_skill_read`；`handoff` 字段 `engineering_skill` 改为 `engineering_skill_resource`。
6. **Skill 自描述改造**：`SKILL.md` 与 `references/*.md` 改为通过 MCP URI / 工具参数读取子文档；`manifest.yaml` 版本递增并声明 `hosting: mcp`。

## Scope and Constraints

- In scope:
  - Core：`engine/onboarding/{engineering_skill,guide,platform_skills,service,agent_state,legacy_refs}.py`、`engine/repair/{service,uninstall}.py`、`engine/migration/service.py`、`engine/hooks.py`、`engine/governance.py`、`mcp/{resources,tools,server,__init__}.py`、`contracts/diagnostics.yaml`；
  - 资产：`assets/engineering/{SKILL.md,manifest.yaml,references/*.md}`、`assets/templates/root/{agents,claude,gemini}.md.tmpl`、`assets/guides/agent-onboarding.md.tmpl`；
  - Desktop：`components/onboarding/wizard.py`、`i18n.py`、`services/core_i18n.py`；
  - 文档：`README.md`、`CLAUDE.md`、`hek-core/README.md`、`docs/migration-manual.zh.md`、`docs/refactor-baseline.zh.md` 修订说明；
  - 测试：Core 单测与 Desktop 离屏测试、版本 bump。
- Out of scope:
  - 不删除 `openspec-*` 原生 Skill、Claude `/opsx` 命令与 `openspec/schemas/harness-engineering/` 的项目级注册（属于 OpenSpec 原生工作流，不是 HEK 治理 Skill）；
  - 不删除/迁移 `~/.hek-desktop/guides/agent-onboarding.md`（本次仅清理 `~/.hek-desktop/skills/engineering/`）；
  - 不改变 `.hek/VERSION`、`.hek/state/kit-identity.json`、`.hek/state/onboarding.json` 的 schema 结构（仅 `managed_files` 内容减少 engineering 项）；
  - 不改变 `collect_kit_assets()` 对 `engineering` 资产的 kit 指纹/清单跟踪（资产仍在 Core 发行包内）；
  - 不新增 MCP 写入工具；不修改审批/门禁/生命周期协议；不提供 `hek init`。
- Constraints:
  - Core 运行时零第三方依赖（Python 3.11+）；Desktop 使用 PySide6；所有项目写操作必须走 `Plan → Confirm → Apply → Receipt`（`plan_id` 快照绑定、备份/回滚）；
  - HEK ↔ Agent 通信只走 HEK MCP Server（`hek mcp`，stdio）；项目配置由 `agent_mcp.py` 注册；
  - `docs/refactor-baseline.zh.md` §2.5（Engineering Skill 与多 Agent）与 `CLAUDE.md` 的 MCP-only 边界是设计依据；
  - Desktop V2 分层与 i18n 规则：无硬编码用户文案（English + 简体中文），组件不导航/不调服务，异步使用 `async_task.submit` + 单调 seq token；
  - 每次代码改动按仓库规则运行 `python scripts/bump_version.py` 递增 `2.0.X`，由 `hek-core/tests/unit/test_versioning.py` 校验一致性。
- Assumptions:
  - 项目级 `engineering` 副本只由 HEK 生成（onboarding/upgrade/reinstall/repair/migration），用户手工改动视为用户所有内容，清理时保留；
  - 所有平台的 `skill_root`（`.claude/skills`、`.agents/skills`、`.opencode/skills`、`.cursor/skills`、`.gemini/skills`、`.trae/skills`）下的 `engineering/**` 均视为待删除的遗留副本（不兼容重构，不再区分来源或摘要）；
  - 支持多 Agent 平台的 `skill_root`（`.claude/skills`、`.agents/skills`、`.opencode/skills`、`.cursor/skills`、`.gemini/skills`、`.trae/skills`）都可能存在遗留副本，检测时优先使用 `onboarding.json` 记录的 agent，缺失时扫描全部已知 `skill_root`。

## Current State

- Entry points:
  - 资产与物化：`hek-core/src/hek_core/engine/onboarding/engineering_skill.py`（`engineering_skill_source/dir/entry/files`、`inspect_engineering_skill`、`ensure_engineering_skill`）；
  - 项目级注册：`hek-core/src/hek_core/engine/onboarding/platform_skills.py`（`platform_skill_files`、`inspect_platform_skills`、`managed_skill_manifest`）；
  - 引导与清扫触发：`hek-core/src/hek_core/engine/onboarding/guide.py`（`ensure_guide` → `ensure_engineering_skill`），由 `hek-desktop/src/hek_desktop/app.py`、`engine/onboarding/agent_state.py`（`begin/show/set`）与 `engine/onboarding/service.py::handoff` 调用；
  - MCP 资源与工具：`hek-core/src/hek_core/mcp/resources.py`（`GUIDE_URI`、`SKILL_URI="hek://skill/engineering"`、`_skill_text` 先读 `engineering_skill_entry()` 再回落 Core 源）、`mcp/tools.py`（`_register` 与自定义 handler）、`mcp/server.py`（`resources/list/read`、`tools/list/call`、`INSTRUCTIONS`）；
  - 计划/检查/交接：`engine/onboarding/service.py`（`build_plan` 模板值 `platform_skill`/`engineering_skill`、`platform_files`、`managed_skill_manifest`、`check_installation` 的 `skills` 与 `platform-skills` 检查、`handoff`）；
  - 修复/卸载/迁移：`engine/repair/service.py`（`diagnose` 中 platform-skills finding + sync 动作）、`engine/repair/uninstall.py`（收据 `managed_files` 摘要校验删除）、`engine/migration/service.py`（`template_values`、`{**openspec_schema_files(), **platform_skill_files(...)}`）、`engine/onboarding/legacy_refs.py`（`PATH_REPLACEMENTS` 指向 `~/.hek-desktop/skills/engineering/SKILL.md`）；
  - Desktop 提示：`hek-desktop/src/hek_desktop/components/onboarding/wizard.py`（`engineering_skill` 回落 `~/.hek-desktop/skills/engineering/SKILL.md`）、`i18n.py`（`onboarding.agent_prompt_rules`、`core.check_msg.skills_*`、`platform_skills_*`）、`services/core_i18n.py`（检查消息正则映射）；
  - 模板与资产：`assets/engineering/SKILL.md`（V2 Boundaries 声明项目 Skill root 注册与全局目录）、`assets/templates/root/*.md.tmpl`（`{{platform_skill}}`、`{{engineering_skill}}`）、`assets/guides/agent-onboarding.md.tmpl`（`{{engineering_skill_path}}`）。
- Current owners:
  - Core 资产与 Skill 内容：`hek-core/assets/engineering/**`；
  - 平台 Skill 注册与 Receipt 管理文件清单：`engine/onboarding/platform_skills.py`；
  - 全局物化与 guide：`engine/onboarding/{engineering_skill,guide}.py`；
  - 项目检查/修复/升级/迁移/卸载：`engine/{onboarding,repair,migration}/**`；
  - MCP 协议资源与工具：`hek-core/src/hek_core/mcp/**`；
  - Desktop 提示与本地化：`hek-desktop/src/hek_desktop/{components/onboarding/wizard.py,i18n.py,services/core_i18n.py}`。
- Evidence:
  - `hek-core/src/hek_core/engine/onboarding/platform_skills.py:73-92`：`platform_skill_files` 把 `engineering_skill_files()` 拼入 `<skill_root>/engineering/**` 并附加 `openspec-*` 与 `/opsx`；
  - `hek-core/src/hek_core/engine/onboarding/service.py:553-563,587-588,649,661`：模板占位符、`platform_files` 与 `managed_skill_manifest`；
  - `hek-core/src/hek_core/engine/onboarding/service.py:1208-1238,1288-1311`：`skills`（全局目录）与 `platform-skills`（项目注册）检查；
  - `hek-core/src/hek_core/engine/onboarding/service.py:1353-1446`：`handoff` prompt/instructions、`engineering_skill` 字段、`mcp.resources`/`mcp.tools`；
  - `hek-core/src/hek_core/engine/repair/service.py:280-341`：repair 的 platform-skills finding 与 sync 动作；
  - `hek-core/src/hek_core/engine/migration/service.py:324-367`：迁移计划的模板值与 platform skill/schema 写入；
  - `hek-core/src/hek_core/engine/repair/uninstall.py:44-60`：旧收据 `managed_files` 摘要校验删除；
  - `hek-core/src/hek_core/kernel/apply.py:181-186`：`delete`/`remove` 动作支持文件与目录删除并有快照回滚；
  - `hek-core/src/hek_core/mcp/resources.py:36-60`：`_skill_text` 优先读全局目录；
  - `hek-core/tests/unit/test_agent_state.py:272-315,375`、`test_upgrade.py:139-145`、`test_mcp.py:160-173`、`hek-desktop/tests/test_gui_offscreen.py:2480`：现有断言依赖工程 Skill 文件副本；
  - `hek-core/src/hek_core/contracts/diagnostics.yaml:26-27`：`onboarding.skills-missing` / `onboarding.skills-stale` 现用于平台 Skill。

## Architecture and Relationship Topology

目标边界：Core 资产是唯一来源；MCP Server 是唯一运行时读取通道；项目与全局目录不再持有 engineering 副本。`openspec-*` 平台 Skill 链路保持不变。

```mermaid
flowchart LR
    subgraph Core["HEK Core (stdlib)"]
        Assets["assets/engineering/** 唯一源"]
        SkillMod["engine/onboarding/engineering_skill.py"]
        Guide["guide.py ensure_guide + 清理全局 skills/engineering"]
        Plat["platform_skills.py 仅 openspec-*"]
        Svc["onboarding/repair/migration service"]
        Check["check_installation / diagnose"]
        Kernel["kernel plan/apply/backup"]
        MCPRes["mcp/resources.py 资源树"]
        MCPTool["mcp/tools.py hek_skill_read"]
        MCP["mcp/server.py hek mcp"]
    end
    subgraph Project["目标项目"]
        RootDoc["CLAUDE.md / AGENTS.md / GEMINI.md"]
        MCPCfg[".mcp.json 等 HEK MCP 注册"]
        OpenSpecSkills["openspec-* Skills + opsx 命令 + schema"]
        Legacy["遗留 .claude/skills/engineering/**（待清理）"]
    end
    Global["~/.hek-desktop（guides + 旧 skills/engineering）"]
    Agent["Agent (Claude/Codex/OpenCode/Cursor/Gemini/Trae)"]

    Assets --> SkillMod
    Assets --> MCPRes
    Assets --> MCPTool
    SkillMod --> Check
    SkillMod --> Svc
    MCPRes --> MCP
    MCPTool --> MCP
    MCP --> Agent
    RootDoc --> Agent
    MCPCfg --> Agent
    Agent -->|"hek_skill_read / hek://skill/engineering"| MCP
    Plat --> Svc
    Svc --> Kernel
    Legacy -->|"无条件 remove 动作"| Kernel
    Guide --> Global
    Svc --> OpenSpecSkills
    Agent -->|"原生 Skill 调用"| OpenSpecSkills
```

边界说明：
- `mcp/resources.py` 只从 `engineering_skill_source()` 读取，禁止回落全局目录或项目文件。
- `engine` 层不能 import `mcp`（`mcp` 依赖 `engine`）；MCP 资源 URI 常量定义在 `engine/onboarding/engineering_skill.py`（如 `ENGINEERING_SKILL_URI`），由 `mcp/resources.py` 与 `service.py` 共同引用，避免循环依赖。
- `platform_skills.py` 与 `openspec_schema_files()` 负责 OpenSpec 原生 Skill 与 schema，本次不改变其职责。
- Desktop 只通过 Core `handoff` 返回值渲染 prompt，不直接读取 Skill 文件。

## Responsibilities

| Component / module | Responsibility | Depends on | Must not own | Change type |
|---|---|---|---|---|
| `engine/onboarding/engineering_skill.py` | Core 资产访问、`ENGINEERING_SKILL_URI`、资产完整性检查、白名单路径解析 | `config.assets_root` | 全局/项目目录物化、平台 Skill 注册 | modify |
| `mcp/resources.py` | `hek://skill/engineering` 资源树列举与读取、`hek://guide/onboarding` | `engineering_skill.py`、`guide.py` | 全局目录回落、项目文件读取 | modify |
| `mcp/tools.py` | 注册 `hek_skill_read` 工具与 envelope 错误 | `engineering_skill.py` | 项目路径读取、写操作 | modify |
| `mcp/server.py` | 协议处理与 `INSTRUCTIONS` 文案 | `resources.py`、`tools.py` | 业务 Skill 规则 | modify |
| `engine/onboarding/guide.py` | 生成/刷新全局 guide，幂等清理 `skills/engineering/` | `engineering_skill.py`、`config.global_dir` | 写入 engineering 副本、清理 `skills/` 其他条目 | modify |
| `engine/onboarding/platform_skills.py` | 仅 `openspec-*` Skill/命令与 schema 文件预期、遗留 engineering 副本检测辅助 | `adapters.agents.registry`、`engineering_skill.py` | 工程 Skill 注册/修复 | modify |
| `engine/onboarding/service.py` | onboarding/upgrade/reinstall 计划（remove 旧副本）、检查语义、handoff 资源引用 | `engineering_skill.py`、`platform_skills.py`、`kernel` | 直接实现 MCP 协议 | modify |
| `engine/repair/service.py` | 遗留 engineering 副本的 repairable/manual 诊断与 remove 动作 | `platform_skills.py`、`kernel` | 重建 engineering 副本 | modify |
| `engine/repair/uninstall.py` | 旧收据 `managed_files` 摘要校验删除（行为不变，新增测试覆盖） | `kernel` | 全局目录清理 | unchanged（测试覆盖） |
| `engine/migration/service.py` + `legacy_refs.py` | 迁移计划不再写入 engineering；旧引用改写为 MCP URI；移除匹配旧副本 | `platform_skills.py`、`engineering_skill.py` | OpenSpec schema/Skill 迁移之外的治理逻辑 | modify |
| `engine/hooks.py` + `engine/governance.py` | 阻断/修复文案指向 MCP 资源 | `engineering_skill.py` 常量 | 文件/资源读取 | modify |
| `contracts/diagnostics.yaml` | 新增/更新诊断码目录 | — | 业务判断 | modify |
| `assets/engineering/**` + root/guide 模板 | Skill 内容自描述、manifest 版本、提示语改为 MCP 引用 | — | 项目路径硬编码 | modify |
| `desktop wizard.py` / `i18n.py` / `core_i18n.py` | prompt 与检查消息使用资源 URI 与新增文案 | Core handoff 字段 | 直接读取/写入 Skill 文件 | modify |

## Runtime Flows

### 1. Agent 读取工程 Skill（成功路径与失败分支）

```mermaid
sequenceDiagram
    participant User as 用户
    participant Root as 项目 CLAUDE.md/AGENTS.md
    participant Agent as Agent
    participant MCP as HEK MCP Server (hek mcp)
    participant Core as Core 资产 (assets/engineering)
    User->>Agent: 非平凡代码变更请求
    Agent->>Root: 读取根入口指引
    Root-->>Agent: 调用 hek_skill_read / 读 hek://skill/engineering
    Agent->>MCP: tools/call hek_skill_read {"path":"SKILL.md"}
    MCP->>MCP: 校验 path 在 engineering_skill_files() 白名单
    alt 合法路径
        MCP->>Core: 读取相对路径字节
        Core-->>MCP: 内容
        MCP-->>Agent: envelope ok {skill,version,path,content,files}
        Agent->>MCP: hek_skill_read {"path":"references/backend.md"}
        MCP-->>Agent: 对应模式参考文档
    else 非法路径
        MCP-->>Agent: envelope error（skill.path-invalid），不返回内容
    end
```

### 2. 旧项目升级/修复清理遗留副本（含回滚）

```mermaid
sequenceDiagram
    participant GUI as Desktop GUI / MCP hek_repair_apply
    participant Svc as onboarding/repair/migration service
    participant Plat as platform_skills legacy detector
    participant Kernel as kernel plan/apply/backup
    participant FS as 项目文件系统
    GUI->>Svc: build_plan / diagnose
    Svc->>Plat: legacy_engineering_skill_dirs(root)
    Plat->>FS: 检查已知 skill_root 下的 engineering 目录
    Plat-->>Svc: legacy dirs[]（存在即列入）
    Svc->>Kernel: save_plan(actions = remove actions + openspec sync)
    Kernel-->>GUI: plan_id + 预览（blocked 诊断若存在遗留副本）
    GUI->>Kernel: apply(plan_id)（经确认）
    Kernel->>FS: 备份快照 → 递归删除 engineering 目录 → 写 receipt
    alt apply 失败
        Kernel->>FS: 按快照回滚
        Kernel-->>GUI: partially-applied / error
    else 成功
        Kernel-->>GUI: receipt ok；check 通过
    end
```

### 3. `ensure_guide()` 清理全局副本

```mermaid
sequenceDiagram
    participant Trigger as Desktop 启动 / handoff / agent_state MCP
    participant Guide as guide.py ensure_guide
    participant Global as ~/.hek-desktop
    Trigger->>Guide: ensure_guide()
    Guide->>Global: 写/刷新 guides/agent-onboarding.md（仅在内容变化时原子替换）
    Guide->>Global: 若 skills/engineering 存在则 rmtree；若 skills/ 为空可一并移除
    Guide-->>Trigger: guide 路径
```

## Interfaces and Data

- Inputs and outputs:
  - MCP resources：`hek://skill/engineering`（→ `SKILL.md`）与 `hek://skill/engineering/<relative>`（`relative` ∈ `engineering_skill_files()` 的键：`SKILL.md`、`manifest.yaml`、`profiles/{backend,frontend,fullstack}.yaml`、`references/{backend,frontend,fullstack,context,onboarding,self-repair}.md`）；`resources/list` 返回 `{uri, name, description, mimeType}`；`resources/read` 返回 `{"contents":[{"uri","mimeType":"text/markdown","text"}]}`（保持与现有 `read_resource` 结构一致）。
  - MCP 工具 `hek_skill_read`：`inputSchema` `{type:"object", properties:{path:{type:"string", description:"Skill 内相对路径，默认 SKILL.md"}}, additionalProperties:false}`（如 schema 生成允许）；返回 envelope `status:"ok"`，`data:{skill:"engineering", kit_version, version, path, content, files:[相对路径...]}`；错误使用 `envelope_error("skill.read", message, error_code="skill.path-invalid", status="error", exit_code=2)`（非法 path/未知文件/资产缺失分别给出明确消息）。
  - `handoff()` 响应：新增 `engineering_skill_resource: "hek://skill/engineering"`；移除 `engineering_skill`（文件路径）；`guide` 仍为 guide 路径；`mcp.resources` 保持 `["hek://guide/onboarding", "hek://skill/engineering"]`；`mcp.tools` 增加 `"hek_skill_read"`。
  - `check_installation()` 返回：`skills` 字段改为 `{core_ok, core_files, version, missing_required, hosted_by:"mcp", resource:"hek://skill/engineering"}`；保留 `platform_skills` 字段（仅 OpenSpec 文件）；新增 `skill_copies` 字段 `{legacy: [相对路径...]}`；`checks` 增加 `skill-copies` 项；`diagnostics` 使用新诊断码。
  - `contracts/diagnostics.yaml` 新增/更新：`onboarding.skills-assets-missing`（blocked，Core 缺 engineering 资产）、`onboarding.skills-missing`/`onboarding.skills-stale`（保留给 OpenSpec 平台 Skill）、`onboarding.legacy-skill-copy`（blocked，存在遗留 engineering Skill 副本）。
- Validation and errors:
  - 资源/工具路径解析：先 `normalize_posix`/拒绝绝对路径、`..`、反斜杠与空段，再检查 `relative in engineering_skill_files()`；任何不在白名单的请求 fail-closed。
  - Core 资产缺失（`SKILL_REQUIRED_FILES` 不全）：`inspect_engineering_skill()` `core_ok: false`；`skills` 检查 failed；MCP 读取返回错误（不回落全局目录），`hek_skill_read` 返回 error envelope。
  - 清理校验：`legacy_engineering_skill_dirs()` 只匹配已知 `AgentSpec.skill_root` 下的 `engineering` 目录并整目录移除；uninstall 对旧收据 `managed_files` 仍按 `sha256:<hex>` 摘要校验删除。
  - 计划状态：onboarding/upgrade/reinstall/repair/migration 存在遗留副本时计划包含 `remove` 动作（受 `plan_id` 快照绑定）；`hek check` 在清理前返回 blocked `onboarding.legacy-skill-copy`。
- Persistence / schema:
  - 不新增 JSON schema 文件；`.hek/state/onboarding.json` 结构不变，仅 `managed_files` 不再含 `.claude/skills/engineering/**` 等路径。
  - 项目文件变更通过 `kernel/apply.py` 的 `remove` 动作与备份机制落盘；`~/.hek-desktop/skills/engineering/` 由 `ensure_guide()` 直接删除（Core 自有目录，不属于项目事务根）。
- Compatibility:
  - `onboarding.handoff` 的 `engineering_skill` 字段为 **BREAKING**：Core 与 Desktop 同包发布同步修改；若外部脚本读取该字段需改用 `engineering_skill_resource`。
  - MCP 协议与资源为增量扩展（`resources/list` 资源数增加，`tools/list` 增加工具），旧客户端忽略未知资源/工具即可。
  - 旧收据 `managed_files` 兼容：uninstall 继续摘要校验删除旧工程 Skill 路径；upgrade/reinstall/migration 无条件移除项目内 legacy engineering 目录。
  - `openspec-*` 平台 Skill、schema、hooks、MCP 注册与项目事实文件的行为保持不变。

## Quality and Operations

- Security and permissions:
  - MCP 资源/工具只暴露 Core 安装包内 `engineering_skill_files()` 白名单文件，不读取任意文件系统路径；路径穿越、绝对路径、符号链接（`engineering_skill_files` 已跳过 symlink）全部拒绝。
  - 旧副本删除仅针对项目内已知 `AgentSpec.skill_root` 下的 `engineering` 目录（递归删除，apply 前备份）；不触碰受保护控制面路径（`.hek/project/*`、`.hek/fitness/**` 等）与其他用户文件。
  - 全局删除仅限 `~/.hek-desktop/skills/engineering/` 目录（Core 物化目录），不影响 `skills/` 其他条目。
- Reliability:
  - 读取操作幂等只读；`ensure_guide()` 写入与清理幂等（内容相同不替换、目录不存在直接返回）。
  - 清理走 `Plan → Confirm → Apply → Receipt`，`plan_id` 绑定目标快照；apply 中任一 `remove` 失败按 `kernel/apply.py` 快照回滚。
  - `hek_skill_read` 与 resources 读取在资产缺失时返回确定性错误，不崩溃 MCP 服务。
- Observability:
  - 诊断码进入统一目录与 `hek_project_check` / `hek_repair_diagnose` 输出；Desktop 审批/操作回执沿用现有 receipt 机制记录 removed targets。
  - `handoff` 返回 `engineering_skill_resource` 便于 Desktop 与测试诊断。
- Performance and capacity:
  - Skill 树共 11 个文件（约 213 行），`resources/list` 动态生成开销可忽略；`hek_skill_read` 每次按需读取单文件，不做缓存，保持与 Core 版本一致。
- UX / accessibility:
  - Desktop prompt 使用 i18n key（English + 简体中文）展示 `hek://skill/engineering` 与 `hek_skill_read`；检查详情在现有检查卡片中展示 `skills`、`platform-skills`、`skill-copies` 的中英文消息。

## Delivery and Rollback

- Implementation order:
  1. MCP 托管层（`engineering_skill.py` 常量/资产访问、`mcp/resources.py` 资源树、`mcp/tools.py` `hek_skill_read`、`mcp/server.py` INSTRUCTIONS、`mcp/__init__.py` 导出）+ `test_mcp.py`；先增量合入、不改变既有文件行为。
  2. 资产改写（`SKILL.md`、`references/*.md`、`manifest.yaml`、root 模板、guide 模板、hooks/governance 文案、diagnostics 目录）。
  3. Core 引擎收敛（`guide.py` 去物化 + 全局清理、`platform_skills.py` 仅 openspec + 遗留检测、`onboarding/service.py` 计划/检查/handoff、`repair/service.py`、`migration/service.py`、`legacy_refs.py`）+ Core 单测更新。
  4. Desktop 更新（`wizard.py`、`i18n.py`、`core_i18n.py`）+ 离屏测试更新。
  5. 文档同步、`scripts/bump_version.py` 版本 bump 与全量回归。
- Migration / rollout:
  - 新项目 onboarding 直接不产生 engineering 副本；旧项目在下次 upgrade/reinstall/repair/migration 计划中无条件移除遗留副本；全局目录在下次 `ensure_guide()` 触发时清理。
  - 不需要数据迁移脚本或格式版本升级；随 Core/Desktop 正常 patch 升级发布（`2.0.X`）。
- Rollback:
  - 代码回滚到上一 `2.0.X` 版本即可恢复旧行为；项目侧旧副本删除有 apply 前备份与 receipt 可恢复；全局目录旧副本会由旧版本 `ensure_ensure_engineering_skill()` 重新物化，无数据丢失。
  - 单次 apply 失败自动按 `kernel/apply.py` 快照回滚，不产生半清理状态。
- Stop conditions:
  - `test_contracts.py` 诊断目录校验失败或 `diagnostics.yaml` 新码未登记时不得合入；
  - `test_versioning.py` 版本不一致或未 bump 时不得结束；
  - 若 apply 删除遗留 engineering 目录失败，按 `kernel/apply.py` 快照回滚并停止发布验收。

## Decisions and Alternatives

### D1: Core 唯一源 + HEK MCP 托管，不再写入全局/项目 engineering 副本

- Choice: 以 `hek-core/assets/engineering/**` 为唯一源，通过 HEK MCP Server 的 resources 树与 `hek_skill_read` 工具提供；删除全局物化与项目级 `engineering/**` 注册。
- Reason: 消除三份副本与漂移检查；满足 HEK ↔ Agent 只走 MCP 的既有边界；避免项目外文件读取的沙箱/权限问题；Agent 读取版本始终与运行中的 Core 一致（`docs/refactor-baseline.zh.md` §2.5、`CLAUDE.md` 全局目录与 MCP 注册约束）。
- Alternatives:
  - 仅保留 `~/.hek-desktop/skills/engineering` 全局副本：仍依赖项目外文件读取、仍需 `skills` 漂移检查、不同 Agent 无统一全局 Skill 目录 → 否决。
  - 维持项目级副本由 Core 每次重写：不满足“删除”目标且保留双重写入 → 否决。
- Consequences: 失去 Agent 原生 Skill 自动发现（`description` 隐式触发）；通过根入口文档、handoff prompt、hooks 阻断文案三处强制指引 + `hek_skill_read` 工具弥补；SKILL.md 内部相对链接需同步改造。
- Owner: `hek-core/src/hek_core/mcp/` + `engine/onboarding/engineering_skill.py`。

### D2: 资源树 URI 采用 `hek://skill/engineering` 与 `hek://skill/engineering/<相对路径>`

- Choice: 入口 URI 保持不变（兼容已有客户端/测试），子文档通过追加相对路径暴露；`resources/list` 由 `engineering_skill_files()` 动态生成。
- Reason: 与现有 `SKILL_URI = "hek://skill/engineering"` 和资源读取结构兼容；相对路径即资产布局，便于渐进披露（按 mode 只读一个 reference）。
- Alternatives: 每个子文件独立 scheme（`hek://skill/engineering/references/backend`）不带扩展名；或把整个 Skill 打包成单个资源。前者增加映射规则，后者破坏渐进披露与上下文预算 → 否决。
- Consequences: URI 包含 `.md`/`.yaml` 后缀，但白名单来自实际资产文件，安全且确定。
- Owner: `hek-core/src/hek_core/mcp/resources.py`。

### D3: 同时提供 MCP resources 与 `hek_skill_read` 工具

- Choice: resources 树作为规范 URI；新增 `hek_skill_read(path?="SKILL.md")` 工具作为所有 MCP 客户端均可调用的读取入口，并加入 `handoff().mcp.tools`。
- Reason: 部分 Agent 客户端对 MCP resources 支持较弱或不会主动列资源，而 tools 是 MCP 基础能力；工具返回 envelope 与错误码符合 HEK 统一响应契约，便于 Agent 明确判断读取失败。
- Alternatives: 仅 resources（兼容性风险大）；仅工具（丢失规范资源形态，旧 `SKILL_URI` 测试/客户端失效）。两者并存成本低 → 都保留。
- Consequences: `resources/list` 资源数量增加与 `tools/list` 增加工具，需要更新 `test_mcp.py` 断言；工具 schema 需做路径白名单校验。
- Owner: `hek-core/src/hek_core/mcp/{resources,tools,server}.py`。

### D4: 遗留工程 Skill 副本无条件 `remove`（不兼容重构，不做摘要保留）

- Choice: 检测所有已知 `AgentSpec.skill_root` 下的 `engineering/**` 目录；存在即通过 onboarding/upgrade/reinstall/repair/migration 计划中的 `remove` 动作无条件移除（`kernel/apply.py` 的 `delete/remove` 动作递归删除目录并支持快照回滚）；不保留“用户修改副本”，不做摘要兼容判断。
- Reason: 用户明确要求“原 skills 完全剔除、不兼容重构”；无条件删除实现最简单、语义最清晰，避免旧摘要匹配逻辑与残留态；仍保留事务化（备份/回滚/回执）以保证失败可恢复。
- Alternatives: 摘要校验并保留修改副本（需要旧收据兼容与人工提示，不符合“不兼容重构”）；只在 `hek check` 报错不自动清理（用户需手工删除）；在 `ensure_guide()` 中直接删项目文件（绕过 Plan/Apply 事务）→ 否决。
- Consequences: 旧项目升级/修复会直接删除项目内 `engineering` Skill 副本（apply 前备份可恢复）；旧收据 `managed_files` 仍由 uninstall 摘要校验删除；`hek check` 在清理前返回阻塞诊断 `onboarding.legacy-skill-copy`。
- Owner: `engine/onboarding/platform_skills.py`、`engine/{onboarding,repair,migration}/service.py`。

### D5: 检查语义拆分：`skills`（Core 资产）/`platform-skills`（OpenSpec）/`skill-copies`（遗留副本）

- Choice: `skills` 检查只验证 Core 资产完整性（消息 `engineering Skill {version} hosted by HEK Core ({count} files)` / `engineering Skill assets missing from Core`）；`platform-skills` 只覆盖 `openspec-*` 与 `/opsx` 命令；新增 `skill-copies` 检查与阻塞诊断 `onboarding.legacy-skill-copy`（Core 资产缺失使用 `onboarding.skills-assets-missing`）。
- Reason: 原 `skills` 检查的全局物化语义已不存在；把遗留副本检测独立成检查项便于 Desktop 检查卡片与修复动作对应，且诊断码语义清晰。
- Alternatives: 合并进 `platform-skills`（把两类问题混在一起，remedy 不同）；直接删除 `skills` 检查（失去 Core 资产完整性可视性）→ 否决。
- Consequences: Desktop `core_i18n.py` 正则与 `i18n.py` 文案、`diagnostics.yaml` 目录与契约测试需同步更新；`check_installation` 返回保留 `skills`/`platform_skills` 键并新增 `skill_copies`。
- Owner: `engine/onboarding/service.py`、`contracts/diagnostics.yaml`、`hek-desktop/src/hek_desktop/{i18n.py,services/core_i18n.py}`。

### D6: `handoff` 以 `engineering_skill_resource` 替换 `engineering_skill`（BREAKING）

- Choice: `handoff()` 响应移除 `engineering_skill` 文件路径字段，新增 `engineering_skill_resource: "hek://skill/engineering"`；所有 prompt/instructions 改用 URI 与 `hek_skill_read`；Desktop `wizard.py`、i18n 与 offscreen 测试同步。
- Reason: 文件路径不再存在（全局/项目副本被删），保留路径字段会误导 Agent 读取不存在的文件；Core 与 Desktop 同仓库同版本发布，改名成本可控。
- Alternatives: 保留 `engineering_skill` 字段但值改为 URI（字段名与语义不符）；双字段并存（增加冗余且需长期维护）→ 否决。
- Consequences: 外部脚本/测试读取 `engineering_skill` 需迁移到新字段；在 proposal 中标记 BREAKING。
- Owner: `engine/onboarding/service.py`、`hek-desktop/src/hek_desktop/components/onboarding/wizard.py`。

### D7: 全局目录清理放在 `ensure_guide()`，项目文件清理走计划事务

- Choice: `ensure_guide()` 负责写/刷新全局 guide 并幂等移除 `~/.hek-desktop/skills/engineering/`（`skills/` 为空时可移除空目录）；项目内遗留副本清理只走 upgrade/reinstall/repair/migration 计划。
- Reason: `ensure_guide()` 已在 Desktop 启动、handoff、agent_state MCP 工具调用路径执行（`app.py`、`agent_state.py`、`service.py`），覆盖旧环境；全局目录属于 Core 自有文件系统，无需项目事务；项目文件必须可备份回滚。
- Alternatives: 在 `hek check` 中直接清理全局目录（检查应只读）；在 uninstall 中清理全局目录（越界，用户其他项目仍在使用且由 `ensure_guide` 统一负责）→ 否决。
- Consequences: 首次触发 `ensure_guide()` 后全局旧副本消失；未触发前 check 不依赖全局状态，不影响通过。
- Owner: `engine/onboarding/guide.py`。

### D8: 保留 `openspec-*` 原生 Skill 与 schema 的项目级注册

- Choice: `platform_skill_files()` 继续返回 `openspec-*` SKILL.md 与 Claude `/opsx` 命令；`openspec/schemas/harness-engineering/` 继续由 Core 资产写入项目。
- Reason: 这些是 OpenSpec 原生工作流 Skill，Agent 通过原生 Skill 名称调用，且 OpenSpec CLI/生命周期依赖，不属于 HEK `engineering` 治理 Skill；本次范围是删除 HEK engineering 副本。
- Alternatives: 一并删除所有平台 Skill 注册：会破坏 OpenSpec 原生 Skill 调用与既有 `platform-skills` 检查/repair 流程 → 否决。
- Consequences: `platform_skills.py` 仍保留但只管理 OpenSpec 资产；`hek check` 的 `platform-skills` 消息文案需从“engineering and OpenSpec Skills”改为 OpenSpec 专属表述。
- Owner: `engine/onboarding/platform_skills.py`。

### D9: Skill 资产自描述改造与 manifest 版本递增

- Choice: `SKILL.md` V2 Boundaries 改写为 Core 托管 + MCP 读取；`Route` 等处的 `references/<mode>.md` 改为 `hek_skill_read(path="references/<mode>.md")` / `hek://skill/engineering/references/<mode>.md`；`references/self-repair.md` 删除全局路径与 `.claude/skills/engineering`/`platform-skills` 旧触发项；`manifest.yaml` 版本 `2.0.0 → 2.1.0` 并新增 `hosting: mcp`（保留 `platforms` 作为兼容信息）。
- Reason: Agent 不再有本地 Skill 目录上下文，Skill 内容必须指向 MCP 通道；版本递增便于资产检查与升级追踪。
- Alternatives: 仅改代码不改 Skill 文案（Agent 会按旧相对路径读取不存在的文件）→ 否决。
- Consequences: `inspect_engineering_skill()` 解析的 `version` 变为 `2.1.0`，检查消息与测试断言相应更新；`manifest.yaml` 仍保持 `required_sections` 一致。
- Owner: `hek-core/assets/engineering/**`。

## Verification Strategy

| Risk / acceptance criterion | Verification level | Exact command or evidence | Expected result |
|---|---|---|---|
| MCP 资源树与工具读取 Core 资产、拒绝非法路径 | unit | `python -m unittest hek-core/tests/unit/test_mcp.py -v` | 资源列表/读取、`hek_skill_read` 正常与非法路径测试通过 |
| 新装项目不写 engineering 副本、openspec 保持注册 | unit/integration | `python -m unittest hek-core/tests/unit/test_agent_state.py -v` | `.claude/skills/engineering` 不存在，`openspec-*` 存在，check 通过 |
| 升级/修复无条件清理遗留副本 | unit/integration | `python -m unittest hek-core/tests/unit/test_upgrade.py hek-core/tests/unit/test_agent_state.py -v` | plan 含 remove 动作；apply 后 `engineering/` 目录被删除且 check 通过 |
| 检查消息/i18n 映射与诊断目录完整 | contract/unit | `python -m unittest hek-core/tests/unit/test_contracts.py -v`；Desktop 离屏测试 | 诊断码存在且引用消息可翻译；Desktop 测试通过 |
| handoff/prompt 不再出现文件路径 | unit/offscreen | `python -m unittest hek-core/tests/unit/test_agent_state.py hek-desktop/tests/test_gui_offscreen.py -v` | prompt 含 `hek://skill/engineering`/`hek_skill_read`，不含 `~/.hek-desktop/skills/engineering/SKILL.md` |
| 全量回归（Core + Desktop offscreen） | full | `python -m unittest discover -s hek-core/tests -t hek-core -v`；`python -m unittest discover -s hek-desktop/tests -t hek-desktop -v` | 全部通过（无 PySide6 时 Desktop 用例按既有规则跳过） |
| 版本号一致 | contract | `python scripts/bump_version.py` 后 `python -m unittest hek-core/tests/unit/test_versioning.py -v` | 版本同步为新的 `2.0.X` 且校验通过 |

## Risks and Open Questions

| ID | Risk or question | Impact | Recommendation / mitigation | Blocks implementation? |
|---|---|---|---|---|
| R1 | Agent 失去原生 Skill 自动发现（`description` 隐式匹配） | 可能不主动读取 Skill | root 入口（CLAUDE.md/AGENTS.md/GEMINI.md）必有指令 + handoff prompt + PreToolUse 阻断文案三处强制指引；`hek_skill_read` 工具显式可调用；保留 `description` frontmatter 供资源客户端展示 | no |
| R2 | 部分 MCP 客户端 resources 支持弱 | 无法通过 URI 读取 | 同时提供工具 `hek_skill_read`（MCP 基础能力），并在 handoff `mcp.tools` 中列出 | no |
| R3 | 旧项目存在用户修改过的 engineering 副本 | 无条件删除可能丢失用户改动 | 用户已确认不兼容重构；删除仍走 Plan/Apply 事务并生成 apply 前备份，可从备份恢复；旧收据 uninstall 仍摘要校验删除 | no |
| R4 | `onboarding.handoff` 字段改名影响外部脚本 | 兼容性破坏 | Core/Desktop 同版本发布同步更新；proposal/design 标记 BREAKING；旧字段在测试中断言不存在 | no |
| R5 | 诊断目录校验或 Desktop i18n 漏改导致 check 显示原始英文 | 体验/契约问题 | `diagnostics.yaml` 与 `core_i18n.py` 映射纳入任务验收；`test_contracts.py` 与离屏 i18n 测试作为门禁 | no |
| R6 | 全局 `~/.hek-desktop/skills/` 下存在用户其他 skill | 误删风险 | 只删除 `skills/engineering/` 目录；仅当 `skills/` 为空时才移除空父目录，不触碰其他子目录 | no |

## Developer Confirmation

Implementation must not start until the developer explicitly confirms the material choices and all blocking questions are resolved.

- [ ] C1 Confirm the recommended architecture and component boundaries in D1（Core 唯一源 + HEK MCP 托管，删除全局与项目 engineering 副本）。
- [ ] C2 Confirm interface, data, compatibility, and migration choices in D2/D3/D4/D6（资源树 URI、`hek_skill_read`、无条件清理遗留副本、`handoff` 字段 BREAKING 替换）。
- [ ] C3 Confirm delivery, rollback, verification, and accepted residual risks in D5/D7/D8/D9（检查语义与诊断码、`ensure_guide()` 全局清理、保留 `openspec-*`、Skill 内容与 manifest 改造）。
- [ ] C4 Confirm that there are no blocking items in Risks and Open Questions（R1–R6 均为 no）。
