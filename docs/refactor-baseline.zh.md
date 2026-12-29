# HEK 重构基线文档：现有功能总结与新工程设计方案

> 注：审批功能（approval center、approval.yaml、approval.json v2、approval.* API/MCP 工具与审批门禁）已在后续重构中移除；本文档中的相关条目仅保留为历史设计记录。

> 用途：在开启新工程重构 Harness Engineering Kit（HEK）之前，完整固定当前项目的功能边界、架构、数据契约与已知问题，作为新工程的输入基线。
>
> 基线：`main` @ `3278ca0`，`VERSION=1.0.0`，包含 CHANGELOG `[Unreleased]` 中已落地的本地工作台、版本内容指纹、卸载、自修复、多仓初始化等能力。整理日期：2026-12-24。
>
> 依据：对仓库源码、模板、脚本、测试与文档的静态分析（未修改任何既有文件）。仓库共约 350 个受版本控制文件，核心实现约 2 万行（含测试/文档）。
>
> **增量章节**：§15 记录了用户提出的重构方向（本体 + 桌面 GUI + 可配置门禁体系 + 初始化仅通过 GUI），当前为 v14 草稿，用户描述尚未完毕，待继续补充。
>
> **文档效力范围（重要）**
> - **§1–§6、§14 为“重构前现状基线”**：描述当前 1.0.0 仓库的真实实现，因此会出现 `hek ui`、`hek ui serve`、Node CLI、npm 等现状名词，仅用于对照，**不是目标设计**。
> - **§7–§13 为早期建议**：其中运行时/分发/工作台部分已被 §15–§25 的最终决策取代。
> - **§15–§25 为重构目标设计**，与基线或早期建议冲突时**以 §15–§25 为准**：
>   - **不提供任何 HEK Node 命令**：无 `node`/`npm`/`npx` 入口、无 `bin/*.js`、无 `hek ui`/`hek ui serve`、无浏览器工作台；
>   - HEK 本体、CLI（`hek`）、工作台前端全部采用 **Python + PySide6/Qt**，`hek` 命令由 Python Core CLI 提供；
>   - OpenSpec 1.12 保留其 Node CLI 调用（第三方工具）：GUI 在初始化/生命周期前检测 Node 与 OpenSpec 是否存在；由 Python Core 管控调用（环境/隔离 HOME/超时/取消）。HEK 自身不提供 `node`/`npm`/`npx` 命令，也不替换 OpenSpec（详见 §27.2 P0-1）。

---

## 0. 一句话定位

**Harness Engineering Kit 是一套面向 AI 辅助软件变更的“仓库内控制系统”（repository-native control plane）。**

它把原本堆在超长根 Prompt 里的内容拆成可执行契约：

- **上下文**：根索引 `ai.json` + 按路径/关键词解析的 `AI.md`；
- **决策与审批**：OpenSpec 生命周期 + `governance.json` 旁路证据 + 摘要绑定的 `approval.json`；
- **验证与门禁**：`Fitness` 分层质量门禁与受保护控制面；
- **同步与归档**：delta spec → canonical spec 同步证据、归档证据、经验记忆闭环；
- **生产控制**：生产变更记录、灰度/回滚/观测关闭；
- **多工程协同**：无中心仓的“工作区联邦”模型；
- **工具面（重构前基线，非目标设计）**：`hek` CLI（npm 分发）、确定性 Python 脚本、本地浏览器工作台 `hek ui serve`；重构目标已删除 Node/npm 命令与 `hek ui`（见 §15–§25）。

核心设计原则（重构时应继承）：

1. **唯一权威**：共享事实住在它所描述的对象旁边；工作区层只做投影，不落盘为权威。
2. **OpenSpec 是生命周期唯一所有者**：HEK 只做治理旁路（evidence sidecar），不维护第二套状态机/任务图。
3. **Fail-closed**：缺失、非法、超预算、不可验证一律阻断（退出码 `2`）。
4. **证据优先**：版本号不等于内容一致；安装归属看证据不看目录名；批准绑定摘要。
5. **最小上下文**：索引路由、按需加载、硬字节/行数预算、稳定前缀缓存协议。
6. **受保护控制面**：`.hek/fitness/**` 不可被项目 Agent 修改，需摘要绑定的人工审批。
7. **不自动删除/覆盖项目事实**：安装、升级、修复只改 Kit 规范资源；删除只由 `uninstall` 执行且需摘要校验。

---

## 1. 仓库与运行形态（重构前现状基线）

### 1.1 分发与依赖

- npm 包名：`harness-engineering-kit`，版本 `1.0.0`；可执行名 `hek` 与 `harness-engineering-kit`。
- 零第三方运行时依赖；`bin/` 为 Node CommonJS（Node ≥ 18）。
- 目标项目控制脚本要求 Python ≥ 3.9（可用 `HARNESS_PYTHON` 指定解释器）。
- 完整生命周期能力依赖 `@fission-ai/openspec@1.12.0`（Node ≥ 20.19）。
- `package.json` 的 `files` 白名单发布：`bin/`、`core/`、`docs/`、`i18n/`、`scripts/**/*.py`、`scripts/init.sh`、`migrations/**/*.json`、`templates/**`（md/yaml/json/template）、`VERSION`、README/CHANGELOG/TRANSPLANT/LICENSE。

### 1.2 安装布局（0.6.0 起，1.0.0 延续）

除 `openspec/` 外，所有安装物都在目标仓库的单一 `.hek/` 下：

| 路径 | 归属 | 升级行为 |
| --- | --- | --- |
| `.hek/kit/`（core、scripts、change-templates、compaction、hooks） | Harness | 整体同步/替换 |
| `.hek/fitness/` | 共用 | 只替换/播种 Kit 自带规则；项目自建门禁不动；已有基线不重写 |
| `.hek/project/`（`agent-policy.yaml`、`profile.yaml`、`identity.yaml`、`production/`） | 项目 | 永不覆盖（`identity.yaml` 仅首次草拟） |
| `.hek/context/`（`ai.json`、镜像目录的 `AI.md`） | 项目 | 永不覆盖 |
| `.hek/state/`（回执、`kit-identity.json`、`lessons/`、`waivers/`、compat 证据、projection 缓存） | 生成物 | 回执/证据需提交；缓存忽略 |
| `.hek/VERSION` | Harness | 随安装写入 |
| `openspec/`（`config.yaml`、`schemas/harness-engineering/`、`changes/`、`specs/`） | 项目/OpenSpec | 保持仓库根 |
| 根入口 `CLAUDE.md` / `AGENTS.md` / `GEMINI.md` | 项目 | 已存在则保留 |
| 平台 Skill 目录（`.claude/skills/openspec-*` 等） | OpenSpec | 按 Agent 同步/校验；`engineering` Skill 由 HEK Core 通过 HEK MCP 托管（`hek://skill/engineering` / `hek_skill_read`），不再写入项目，遗留工程 Skill 副本由升级/修复删除 |

### 1.3 支持的 Agent 平台

| Agent id | 类型 | CLI 命令 | 原生根入口 | 项目 Skill 根 | OpenSpec tool |
| --- | --- | --- | --- | --- | --- |
| `claude` | terminal | `claude` | `CLAUDE.md` | `.claude/skills` | `claude` |
| `codex` | terminal | `codex` | `AGENTS.md` | `.agents/skills` | `codex` |
| `opencode` | terminal | `opencode` | `AGENTS.md` | `.opencode/skills` | `opencode` |
| `cursor` | desktop | `cursor` | `AGENTS.md` | `.cursor/skills` | `cursor` |
| `gemini` | terminal | `gemini` | `GEMINI.md` | `.gemini/skills` | `gemini` |
| `workbuddy` | manual | — | `AGENTS.md` | — | — |
| `trae-work` | manual | — | `AGENTS.md` | `.trae/skills` | `trae` |

`engineering` Skill 安装到上述 6 个平台的项目级 Skill 目录；WorkBuddy/Trae Work 无稳定 CLI 契约，走 `hek handoff` 复制提示词。

---

## 2. 现有功能全景（重构前现状基线）

### 2.1 功能域总表

| 功能域 | 核心能力 | 主要入口 | 主要实现 |
| --- | --- | --- | --- |
| 安装/升级/回滚保护 | plan/apply/check、分层安装、版本与内容漂移检测、旧布局迁移、计划 ID 竞态保护、回滚、符号链接防护、多仓初始化 | `hek init`、`hek plan`、`hek check` | `bin/harness-engineering-kit.js`、`scripts/onboard.py`、`scripts/versioning.py`、`scripts/project_operation.py`、`scripts/layout.py` |
| 卸载 | 回执驱动、摘要校验、保留项目事实/被改文件、裁剪空目录 | `hek uninstall` | `scripts/onboard.py` |
| 诊断/自修复 | 三类故障诊断（Skill、Python/脚本、控制面）、可修复/人工/信息分级、幂等修复、回执 | `hek doctor`、`hek repair` | `scripts/repair.py` |
| 生命周期治理 | OpenSpec 六阶段旁路门禁、设计评审、审批摘要绑定、执行/评审/同步/归档证据、生产变更关闭 | `scripts/check_phase.py` 等 | `scripts/check_*.py`、`scripts/approve_*.py`、`scripts/init_governance.py` |
| 上下文工程 | 根索引 + 路径详情、确定性加载顺序、上下文影响声明、稳定前缀指纹与缓存计量、预算门禁 | `resolve_context.py`、`context_cache.py` | `scripts/resolve_context.py`、`scripts/context_cache.py`、`scripts/check_context_docs.py`、`scripts/check_root_context.py` |
| Engineering Skill / 多 Agent | 自动隐式路由、三模式 Profile、设计确认、Apply 编排、证据与降级 | `templates/engineering/` | Skill 模板、`scripts/verify_skill.py`、`scripts/smoke_test_skills.py` |
| Fitness 质量门禁 | fast/normal/deep 三层、硬门禁、frontmatter 规则、统一执行器与报告、受保护控制面 | `.hek/fitness/scripts/fitness.py` | `templates/fitness/**`、`scripts/check_fitness_protection.py` |
| 经验记忆 / Self-Refine | 失败事件 → 候选 → 审批激活 → 预检检索；有界自反馈循环 | `record_failure.py` 等 | `scripts/*lesson*.py`、`scripts/preflight_lessons.py`、`scripts/record_failure.py`、`scripts/record_skill_event.py` |
| 工作区联邦 | 单元身份、契约发布/消费图、实时投影、边界门禁、兼容性校验、状态/版本 pin、工作区根路由 | `hek workspace <sub>` | `scripts/workspace.py`、`workspace_ctl.py`、`workspace_guard.py`、`check_identity.py`、`check_change_workspace.py` |
| CLI 与本地工作台 | 统一命令入口、交互式选择器、机器 JSON 协议、本地浏览器工作台、项目登记与批量维护 | `hek`、`hek ui`、`hek ui serve` | `bin/harness-engineering-kit.js`、`bin/ui.js`、`bin/workbench/*`、`scripts/ui_query.py` |
| 版本一致性与迁移 | Kit 内容指纹、`kit-identity.json`、同版本内容漂移、发布迁移清单 | `VERSION`、`migrations/releases.json` | `scripts/versioning.py`、`scripts/onboard.py`、`scripts/repair.py` |

---

### 2.2 安装 / 升级 / 卸载 / 修复

**现有机制总览（重构前基线）**

```mermaid
flowchart TD
    A["hek init (CLI)"] --> B["onboard.py: detect_status + version_relation"]
    B --> C["plan: actions + plan_id（绑定计划与目标快照）"]
    C --> D{"用户确认？"}
    D -->|否| E["取消 / 只读计划结束"]
    D -->|是| F["apply: 仓库锁 + 逐项执行 + 失败回滚 + onboarding.json"]
    F --> G["check: Kit 身份 / 上下文 / 策略 / Skill / Fitness 保护"]
    G --> H{"检查通过？"}
    H -->|否| I["返回 2：占位符 / 漂移 / 缺 Skill / 缺 OpenSpec"]
    H -->|是| J["初始化完成"]
    K["hek uninstall"] --> L["只读计划: 回执 + 摘要校验"]
    L --> M{"显式确认？"}
    M -->|否| N["取消，无变更"]
    M -->|是| O["删除可验证文件 + 裁剪空目录 + uninstall.json"]
    P["hek doctor / repair"] --> Q["诊断（只读）: findings 分级"]
    Q --> R{"--apply？"}
    R -->|否| S["报告 findings / remedy"]
    R -->|是| T["逐项修复 → 重新诊断 → repair.json"]
    T --> U["残余阻断项 → manual / 重试"]
```

#### 2.2.1 `hek init` 工作流

统一链路：

```text
只读计划(plan) → 用户确认 → 应用(apply) → 确定性检查(check) → 写回执
```

- **状态识别**：`fresh` / `partial` / `legacy` / `current` / `relayout`（0.6 前旧布局）。
- **版本关系**：`fresh` / `upgrade` / `same` / `downgrade`（阻断） / `unversioned`（阻断） / `invalid`（阻断） / `unknown-target`。
- **安装范围 Tier**：
  - Tier 1 轻量：核心控制面、最小 Fitness 执行器（`fitness.py` + `check_sdd_quality.py`）与 SDD 规则、生产控制模板、OpenSpec schema、Engineering Skill。
  - Tier 2 完整（默认）：额外安装全部 Fitness 规则/检查器/Java 扫描器、验证台账、经验记忆 README。
- **计划动作类型**：`create`、`preserve`、`sync`、`sync-tree`、`move`、`move-tree`、`remove`、`mkdir`、`create-empty`、`create-identity`、`openspec-init`、`report`、`record-identity`。
- **确认机制**：
  - 交互式 TTY：箭头选择仓库（可多选）、Tier、Agent、是否 `git add`（仅新建根入口，绝不提交）。
  - 非交互：必须 `--yes`/`--apply` 或 `--plan`；`--json` 不带 `--yes` 时输出计划并以 `2` 退出。
  - `--plan-id`：绑定“计划内容 + 目标文件快照”，预览后目标变更则 `plan.changed` 阻断。
- **安全与一致性**：
  - 文件操作按项记录并在失败时回滚已创建/覆盖内容。
  - 拒绝任何父路径经过符号链接/reparse point 的目标；拒绝逃逸项目根。
  - 目录级操作锁（`project_operation.py`，Windows `msvcrt` / POSIX `flock`）。
  - 目标不是 Git 仓库时拒绝 `--apply`。
  - 新项目占位符未填时 `check` fail-closed（退出码 `2`）。
  - `openspec` CLI 缺失时计划给 `openspec.missing` 警告，apply 前停止。
- **Agent 驱动接入**：`--agent <id>` 默认拉起所选 Agent 会话并传入单行提示词（Windows cmd 兼容），Agent 执行 plan → 用户确认 → apply → check → 填占位符；退出后 CLI 重新 check。
- **确定性安装**：`--direct` 忽略 `--agent`/`HEK_AGENT`，安装全部兼容入口；`--no-check` 可跳过检查（自动化脚手架场景）。
- **多仓初始化**：在多个平级 Git 仓的父目录运行：
  - 交互式列出直接子仓库及已安装版本，默认全选。
  - `--all --yes` 批量初始化所有直接子仓库，并生成工作区根路由文档。
  - `--unit-id <repo>=<value>`（多仓必须逐仓映射）、`--unit-kind <repo>=<kind>`、`--repo-url <repo>=<url>`、共享 `--workspace-id`。
  - 未指定 `--unit-id` 时按目录名推导 `unit_id`，按 `pom.xml/build.gradle` → backend、`package.json` → frontend、`pyproject.toml` → library 推导 `unit_kind`。
  - 工作区根只生成带 `<!-- hek-workspace-routing: managed -->` 标记的 `AI.md` 和所选 Agent 适配入口；无标记文件默认保留，`--force` 才覆盖。
  - 拒绝把工作区根容器直接作为 `--project-root`。

#### 2.2.2 旧布局迁移（relayout）

- 识别 0.6 前 `docs/methodology/**` + `docs/fitness/**` + 根 `ai.json`/`AI.md`。
- **证据化判定**：仅凭目录名不认定为 HEK 安装；必须存在 `.hek/VERSION`，或同时存在 `docs/methodology/scripts/` 与 `docs/methodology/core/` 且版本属于已发布集合 `0.1.0/0.3.0/0.4.0/0.5.0/0.5.1/0.6.0`；否则视为 `fresh` + `legacy.unverified` 警告（修复把无关产品误判为旧安装而产生 `downgrade` 阻断的问题）。
- 迁移动作：保留项目内容搬移（policy/profile/context/fitness/lessons/production）、重写 policy 与 `ai.json` 内部路径、删除被取代的 `docs/methodology/` 树；目标已存在不覆盖、计划后被改文件保留并报 `kept-modified`。
- 需要人工处理的事项写入 `release_migrations`（`.github/workflows/**` 需手工改 `.hek/fitness/**`、旧项目需改 context 限额）。

#### 2.2.3 `hek check`

依次执行并汇总失败：

1. Kit 内容身份校验（`kit-identity.json` 与当前 Kit 指纹、安装文件摘要）；
2. `check_root_context.py`（仅校验所选 Agent 的根入口，或全部）；
3. `check_context_docs.py`；
4. `check_agent_policy.py`；
5. `check_profile.py`；
6. `resolve_context.py .`；
7. `context_cache.py benchmark --iterations 1000`（要求命中率 ≥ 0.995）；
8. `check_fitness_protection.py`；
9. `check_change_workspace.py`；
10. 有 identity（或联邦模式）时 `check_identity.py`；
11. `verify_skill.py`（每个选中平台）；
12. 检查 7 个原生 OpenSpec Skill 文件存在。
13. `--read-only` 不更新 onboarding 回执。

#### 2.2.4 `hek uninstall`

- 默认只读计划；`--yes`/`--apply` 才执行；`--json` 无 `--yes` 退出码 `2`。
- 读取 `.hek/state/onboarding.json` 回执：
  - 只删除安装记录中且内容摘要仍一致的文件；
  - 保留安装前已存在、安装后被修改、项目事实、符号链接目标，并逐项列出；
  - 底向上裁剪变空目录；
  - 写 `.hek/state/uninstall.json`。
- `--keep-project-facts` 额外保留根入口、`ai.json`、根 `AI.md`、`agent-policy.yaml`、`profile.yaml`、`openspec/config.yaml`。
- 无回执时退化为“只删除仍与 Kit 源逐字节一致的文件”；无法验证的一律保留。

#### 2.2.5 `hek doctor` / `hek repair`

- 三类故障：Engineering Skill 缺失/过期/作用域不明；Python 运行时或控制脚本不可用；控制面不完整或漂移。
- 诊断只读（`--diagnose` 默认）；`--apply` 逐项幂等修复，写 `.hek/state/repair.json`。
- Finding 模型：`id`、`area`、`severity`（`repairable` / `manual` / `informational`）、示例、`remedy`。
- 代表性 finding：`skill-missing`、`skill-stale`、`skill-scope-unknown`、`control-plane-missing`、`control-plane-drift`、`control-script-broken`、`project-fact-missing`、`workspace-dir-missing`、`fitness-ledger-missing`、`fitness-change-requires-approval`、`openspec-skills-missing`、`python-unusable`、`version-downgrade`、`version-invalid`、`kit-identity-drift`、`kit-identity-missing`、`not-installed`。
- 不变量：不装解释器/依赖、不改已存在项目事实、不重写已有 Fitness 基线、不降级、不越出项目根、不猜测 Kit 源路径（默认用回执记录的路径）。
- Agent 作用域：`--agent` → onboarding 回执 → 已存在的 Skill 目录；仍未知则报 `skill-scope-unknown`。
- 修复只恢复规范资源并重建缺失控制面目录，OpenSpec CLI 可用时重新生成生命周期 Skill。

#### 2.2.6 `hek handoff` / `hek agents`

- `agents` 列出支持 Agent 与本机命令安装状态。
- `handoff --agent workbuddy|trae-work [--json]` 生成可复制交接载荷（schema_version、agent、project_root、source_root、prompt、plan、instructions）；不写项目文件、不启动未知应用。

---

### 2.3 生命周期与治理（OpenSpec 旁路）

#### 2.3.1 阶段与原生动作

```text
Explore → Propose → Apply → Verify → Sync → Archive
```

| OpenSpec 原生动作 | 入口 | HEK 治理 |
| --- | --- | --- |
| Explore | `openspec-explore` | 上下文解析、需求反思、经验预检、context-impact |
| Propose | `openspec-propose` / `openspec new change` | 设计评审、审批绑定、OpenSpec strict validate |
| Apply | `openspec-apply-change` | `execution-evidence.json`、聚焦验证、Fitness |
| Verify | `openspec-verify-change` | `review-evidence.json`、fitness review 报告、漂移/生产门禁 |
| Sync | `openspec-sync-specs` | 同步前快照、源/目标摘要、fitness sync 报告、`sync-evidence.json` |
| Archive | `openspec-archive-change` | `archive-evidence.json`、经验闭环、生产关闭 |

OpenSpec 的 `.openspec.yaml`、schema、artifact 图、`tasks.md` 复选框是唯一权威；HEK 不重写任务复选框、不维护并行任务图。

**创建前需求澄清（requirement draft）**：在 OpenSpec 变更实际创建前，Desktop 创建页运行只读讨论会话（`AgentSessionController`，`kind="requirement-draft"`，每轮注入 Desktop 维护的有界对话记录），Agent 仅可通过会话绑定 MCP 工具 `hek_requirement_propose` 提交 `requirement-draft.v1` 结构化草案（`change_id`、`description`、可选 `goal`、`summary`、非绑定档位建议、`member_paths`）。Core `validate_requirement_draft` / `lifecycle.requirement.draft` 只读复用创建校验并返回预览与诊断；`requirement.draft` 请求进入全局队列（`approved/rejected/failed/cancelled`）。用户编辑并确认后仍由 Desktop channel 调用 `create_requirement` 写入 OpenSpec 脚手架与 `governance.json`，随后将确认摘要 handoff 给需求详情 AgentDock；确认前草案仅保存在 Desktop 本地状态（`~/.hek-desktop/v2/requirement-drafts/`），仓库零写入。`lifecycle.requirement.create` 不再向非 Desktop 通道开放，MCP 不暴露 `hek_requirement_create`；创建不预写 OpenSpec 产物，`check_phase`/治理语义保持不变。

**Agent 管理归一化管线（由 MCP 编排）**：稳定覆盖 `claude`/`codex`/`opencode`/`cursor`/`gemini` 五个平台，`workbuddy`/`trae-work` 保留解析兼容但不参与归一化。`adapters/agents/registry.py` 成为 root entry 模板、Skill/command 路径、MCP 适配器、hooks 能力、launch 配方与探测命令的单一数据源，Desktop 消费描述符不再维护重复字面表。新增 `engine/agent_management/` 统一计算规范化漂移模型（findings/actions/fingerprint）与事务化 Plan → Confirm → Apply → Receipt；onboarding/upgrade/reinstall/repair/migration 全部复用；能力矩阵如实标注 hooks（仅 Claude 原生，其余 unsupported 不伪造配置），共享 `AGENTS.md` 去重，无 HEK 标记 root entry 保留，无效配置仅 manual finding。`agent.status`（只读）、`agent.normalize.plan`/`agent.normalize.apply`（仅 Desktop channel，`plan_id` 快照绑定 + `confirm`）与新增诊断码 `agent.drift-changed`/`agent.normalize-failed`/`agent.unsupported`；不新增持久化契约。MCP server 在 `initialize` 与节流后的 `tools/call` 后惰性检测漂移（无后台线程、fail-open、不写项目文件），按 drift fingerprint 去重/取代 pending/同 fingerprint 终态抑制，向全局队列生成项目级 `agent.normalize` 请求；MCP 仅暴露只读 `hek_agent_status`，无归一化写工具。Desktop 请求对话框按 Agent 分组展示 findings 并确认执行，`agent.normalized` 事件触发刷新，Agent 被禁止直接编辑受管理 Agent 配置文件。

#### 2.3.2 `governance.json` 旁路记录

由 `init_governance.py` 在 OpenSpec 创建 change 后挂载：

- 顶层：`schema_version`、`change_id`、`title`、`profile`、`risk`、`skill`、`mode`（backend/frontend/fullstack）、`trigger`（native-selection/explicit-selection/manual-fallback）、`delivery_scope`（technical/production）、`production_record`、`project_root`、`owner`、`created_at`、`updated_at`、`events`。
- `orchestration`：`change_id`、`lifecycle_owner: openspec`、`governance_provider: harness-engineering`、`workflows`、`governance`。
- 可选 `workspace`：联邦引用段（见 2.7）。

#### 2.3.3 阶段门禁 `check_phase.py <change-dir> <PHASE>`

阶段：`EXPLORE`、`SPEC`、`DESIGN`、`EXECUTE`、`REVIEW`、`SYNC`、`ARCHIVE`。所有阶段共同校验：

- `governance.json` 合法、`change_id` 与目录名一致、`project_root` 可定位；
- 事件存储（`events.jsonl`）合法；
- 需求反思记录（`requirement-reflection.json`）；
- `check_change_workspace.py`（当前仓库所有活跃 change 的注册/结构）；
- 上下文契约：`context-impact.json`、`context-pack.md`、`impact-analysis.md`；
- 阶段递进校验：
  - `EXPLORE`：经验预检 `lesson-preflight.json`；
  - `SPEC` 起：`proposal.md` + delta specs（SHALL/MUST、WHEN/THEN、每个 Requirement 至少一个 Scenario）；
  - `DESIGN` 起：`design.md` + `tasks.md` + `check_design.py` 设计包结构；
  - `DESIGN`：任务必须全部未勾选才可审批；
  - `EXECUTE` 起：`approval.json` 存在且摘要与当前契约一致；
  - `REVIEW` 起：`review-evidence.json` + 经验候选/决策；
  - `SYNC` 起：`sync-evidence.json`（当前模板 schema v3：目标源/目标摘要、同步前快照、检查项与证据摘要；兼容旧版本证据）；
  - `ARCHIVE`：`archive-evidence.json`（晚于 sync）、经验学习闭环、生产变更关闭（若 `delivery_scope=production`）。

#### 2.3.4 关键治理脚本

| 脚本 | 职责 |
| --- | --- |
| `check_design.py` | 校验 13 个必需设计章节、编号决策 `D1:`、编号确认项 `C1`、Mermaid 拓扑/流程、条件性关注点不静默省略 |
| `approve_design.py` | 绑定完整契约摘要（需求反思、上下文、proposal、specs、design、tasks 归一化）到 `approval.json`；已有 approval 拒绝重绑，契约变更需新 change 或显式删除旧审批 |
| `requirement_reflection.py` | 记录/校验 `requirement-reflection.json`（`status=passed`、`outcome=ready`、字段摘要） |
| `check_execution.py` | 校验 `execution-evidence.json` 与 OpenSpec `tasks.md` 勾选任务一一对应、命令退出码为 0、路径不逃逸、集成顺序、与 review 文件摘要一致 |
| `init_governance.py` | 初始化治理旁路；校验策略位置；根据 profile 推导 risk/证据要求 |
| `check_change_workspace.py` | 校验活跃/归档 change 的 schema 标记、`governance.json`、`governance.workspace` 引用合法性、本地/外部 spec 归属 |
| `check_production_readiness.py` | 校验生产变更记录字段、状态枚举、高风险要求、灰度循环、审计日志 |
| `change_state.py` | 生产记录状态机迁移（`INTAKE → … → CLOSED`），写入审计事件 |
| `record_skill_event.py` | 记录 `phase.started`、`skill.fallback`、`human.intervention` 事件到 JSONL |
| `skill_metrics.py` | 聚合活跃与归档 change 的事件/证据指标（采用率、并行、缓存等） |

#### 2.3.5 工作流证据模板（`templates/workflow/`，12 个）

`approval.json`、`archive-evidence.json`、`context-impact.json`、`execution-evidence.json`、`governance.json`、`lesson-candidate.json`、`lesson-decision.json`、`lesson-preflight.json`、`requirement-reflection.json`、`review-evidence.json`、`self-refine-evidence.json`、`sync-evidence.json`。

---

### 2.4 上下文工程

#### 2.4.1 两层上下文

| 产物 | 作用 | 硬边界 |
| --- | --- | --- |
| 根 `.hek/context/ai.json` | 机器可读初始化地图与路由 | ≤ 8192 字节；≤ 50 个 modules；只放摘要/路由，不放命令/权限/规则；必须有 `path: "."` 根模块 |
| 按路径 `.hek/context/**/AI.md` | 局部职责、边界、不变量、依赖、入口、契约、本地验证 | 每份 ≤ 800 行 / 65536 字节；必需章节 `Responsibilities` / `Boundaries` / `Local Verification` / `Navigation`；必须被 `ai.json` 索引 |

`ai.json` 顶层键固定：`schema_version`、`kind`、`project`、`summary`、`modules`、`entrypoints`；module 键：`path`、`summary`、`context`、`read_when`（1–8 个关键词）；entrypoint 键：`policy`、`lifecycle`。

#### 2.4.2 确定性加载顺序

`resolve_context.py --root <root> <target>... [--keyword ...]`：

- 顺序：策略 → 方法论 Profile → 根索引 → 命中的祖先 `AI.md` → 子级 `AI.md`（路径前缀匹配 + `read_when` 精确关键词）。
- Fail-closed：根路由缺失、目标逃出项目、关键词无路由、任一索引文档非法均报错。
- 联邦扩展：输出 `unit_id`、`cross_unit`；跨 harness 根时 fail-closed。
- 预算：单任务 `input_bytes` 上限 `MAX_INPUT_BYTES = 262144`（26.2 万字节），`check_context_budget.py` 校验。

#### 2.4.3 上下文影响契约

每个非平凡变更需 `context-impact.json`：

- 字段：`schema_version`、`analyzed_paths`、`signals`、`ai_json{required,paths,reason}`、`ai_md{required,paths,reason}`。
- 信号映射：
  - 需更新 `ai.json`：`project-summary`、`module-topology`、`context-route`、`entrypoint`；
  - 需更新 `AI.md`：`responsibility`、`boundary`、`invariant`、`dependency`、`contract`、`local-verification`；
  - `none` 只能单独出现，且两层均需给出理由。
- Review 文件摘要必须与 `analyzed_paths` 完全一致。

#### 2.4.4 上下文缓存协议

`context_cache.py`（宿主无关，不改宿主配置）：

- `fingerprint`：按解析出的精确加载顺序，对所有文件做 `sha256-length-prefixed-v1` 帧哈希，得到 `prefix_digest`，并统计 `input_bytes`。
- `record <change-dir> --request-id --prefix-digest --outcome hit|miss|bypass [--cache-layer provider|local|none] [--input-tokens] [--cached-tokens]`：每次上下文请求记录一条事件；只有 `hit`/`miss` 进入命中率分母，无遥测必须报 `bypass`。
- `report --minimum-hit-rate 0.995` / `benchmark --iterations 1000`：长程任务目标命中率 ≥ 99.5%。

**现有上下文解析与缓存流程（重构保留）**

```mermaid
flowchart LR
    A["目标路径 / 显式 read_when 关键词"] --> B["resolve_context.py"]
    B --> C["确定性加载顺序：policy → profile → ai.json → 祖先 AI.md → 子级 AI.md"]
    C --> D["context_cache fingerprint<br/>sha256-length-prefixed-v1"]
    D --> E["prefix_digest + input_bytes"]
    E --> F["宿主适配器记录 hit / miss / bypass"]
    F --> G["report / benchmark：命中率目标 ≥ 0.995"]
    B -.->|非法/逃逸/未索引/超预算| X["fail-closed: blocked(2)"]
```

---

### 2.5 Engineering Skill 与多 Agent

> 修订说明（变更 `core-host-engineering-skill`）：`engineering` Skill 由 HEK Core 资产唯一托管，经 HEK MCP 资源树（`hek://skill/engineering` 及子文件）与 `hek_skill_read` 工具读取，不再复制到全局 HEK 目录或项目 Skill 根；遗留的项目级/全局 engineering 副本由升级、重装、修复、迁移计划与 `ensure_guide()` 清理。下列历史设计中的平台 Skill 注册仅对 OpenSpec 原生 `openspec-*` Skill 与 `/opsx` 命令继续生效。

- `templates/engineering/SKILL.md`：唯一任务编排外壳（隐式调用必需），职责：Onboarding、Self-Repair、Requirement Reflection、Route、Design Confirmation、Lifecycle、Apply Orchestration、Evidence。
- `manifest.yaml`（可用性契约）：`name`、`version`、`entry`、`platforms`、`routes`、`modes`、`required_sections`、`capabilities`、`implicit_invocation`、`fallback`。
- 三个模式 Profile：

| Profile | 设计阶段 | 验证重点 | 关键规则 |
| --- | --- | --- | --- |
| `backend` | MODEL（RAM） | compile / unit-test / fitness-gate / boundary-check / api-contract | domain-purity、dependency-inversion、acl-mapping、permission-audit、mapper-xml-parity |
| `frontend` | DECOMPOSE（RAD） | typecheck / build / lint / accessibility / three-state / api-contract | layer-discipline、typed-contract、component-size、controlled-components、loading-empty-error |
| `fullstack` | MODEL_AND_DECOMPOSE | api-contract / enum-alignment / error-schema / auth-alignment / backend+frontend gates / integration-test | shared-contract-first、isolated-scopes、coordinator-merge、cross-agent-evidence |

- 参考文档：`references/backend.md`、`frontend.md`、`fullstack.md`、`context.md`、`onboarding.md`、`self-repair.md`。
- 平台边界：Skill 安装后由根入口明确声明“非平凡变更自动选择 engineering Skill，无需用户输入 `/engineering`”。
- `verify_skill.py`：校验 manifest 字段、必需章节、Skill 树与已安装摘要；`smoke_test_skills.py`（Kit 开发专用，不安装到目标项目）验证原生 OpenSpec 集成与治理外壳。

---

### 2.6 Fitness 质量门禁

#### 2.6.1 模型

- 三层：`fast`（<30s，保存/每次 Agent 循环）、`normal`（<5min，提交前）、`deep`（不限，CI/推送前）。
- 规则声明：`templates/fitness/rules/*.md.template` 的 YAML frontmatter：

```yaml
---
dimension: <维度>
weight: 10
tier: fast
metrics:
  - name: <指标名>
    command: <shell 命令>
    pattern: <可选输出正则>
    hard_gate: true|false
    tier: fast|normal|deep
    stages: [review|sync]   # 可选，默认 review
    timeout: 300
---
```

- 执行器 `templates/fitness/fitness.py.template`：零依赖、单文件；支持 `--dry-run`、`--tier fast|normal|deep`、`--stage review|sync`、`--change <id>`、`--report <path>`；输出机器可读回执供 `check_phase.py` 校验；Windows 下自动定位 Git Bash 并排除 WSL stub。
- 硬门禁失败 → 阻断（退出码 `2`）；普通指标失败降分不阻断。
- 42 个 Fitness 资源模板：26 个 `.py.template`（1 执行器 + 19 检查器 + 6 自测）、14 个规则模板、1 个 Java 参数扫描器模板、1 个 README；覆盖架构边界、DDD 合规、Java 文档/实现尺寸/参数限制、Magic Values、手工对象映射、Mapper SQL/XML 一致性、权限管理、需求治理、SDD 质量、安全基线、SQL 更新、测试覆盖率、调试日志清理、前端质量、文档质量等。
- Tier 1 仅安装 `fitness.py`、`check_sdd_quality.py`、`sdd-quality.md`；Tier 2 安装全部并创建空的 `verification-ledger.md`。

#### 2.6.2 受保护控制面

- `.hek/fitness/**` 只读可执行、不可由项目 Agent 修改；除首次规范化安装和可证明的既有 Python 语法修复外，任何增删改都需外部人工审批。
- `check_fitness_protection.py`：对比工作树与 `HEAD`/`--base`/`FITNESS_BASE_REF`；审批来自受保护环境变量：`FITNESS_CHANGE_APPROVED_BY`、`FITNESS_CHANGE_APPROVAL_SOURCE`、`FITNESS_CHANGE_APPROVAL_ID`、`FITNESS_CHANGE_APPROVAL_DIGEST`（绑定 base commit、完整变更路径集、状态和结果内容）。
- 脚本证明完整性而非审批人身份；依赖 CI 分支保护/权限防止 PR 代码伪造审批变量。

---

### 2.7 经验记忆与 Self-Refine

#### 2.7.1 经验记忆闭环

```text
Failure → Capture → Distill → Approve → Activate → Retrieve → Preflight → Verify
```

| 位置 | 含义 | 权威级别 |
| --- | --- | --- |
| `openspec/changes/<id>/evidence/failure-events.jsonl` | 不可变失败观察（fitness/phase/test/diff/production/manual） | 仅证据 |
| `lesson-candidate.json` | Agent 提议的模式、根因、预防、验证 | 待审 |
| `.hek/state/lessons/*.json` | 外部审批后的项目经验 | 咨询性 |
| Fitness/策略规则 | 对反复出现模式的确定性强制 | 规范控制 |

脚本：`record_failure.py`、`create_lesson_candidate.py`、`approve_lesson.py`（绑定候选摘要与审批引用，不改 Fitness）、`retrieve_lessons.py`、`preflight_lessons.py`（Explore 关闭前记录命中/无命中）。存在失败事件时 Archive 必须有候选或 `lesson-decision.json`（含来源事件与理由）。

#### 2.7.2 Self-Refine

- 循环：`Generate → Self-Critique → Refine → Re-check`，发生在 Explore/Spec/Design/Apply/Verify 内部。
- Profile 策略：`disabled` / `recommended` / `required` / `required-independent`；`max_iterations` 1–10。
- 证据：`self-refine-evidence.json`（迭代次数、逐 artifact 发现与解决、未覆盖风险、独立检查）；不替代审批/确定性门禁/生产控制。

---

### 2.8 工作区联邦

#### 2.8.1 概念模型

| 概念 | 位置 | 是否提交 | 说明 |
| --- | --- | --- | --- |
| unit | 一个可独立构建/验证/交付的 Git 仓 | — | 身份在自身仓内 |
| identity | `.hek/project/identity.yaml` | 是 | 只放身份与契约边 |
| workspace_id | identity 字段 | 是 | 同组一致；非路径；正则 `^[a-z0-9][a-z0-9-]{1,63}$` |
| projection | `hek workspace discover` 输出 / `.hek/state/workspace-projection.json` 缓存 | 否（缓存） | 实时聚合视图，非权威 |
| contract | provider 发布的机器可读产物（OpenAPI/proto/GraphQL/JSON Schema/static-manifest/custom） | 是 | 版本可寻址 |
| federation change set | 各 unit 的 `governance.json.workspace.related_changes` | 是 | 只保存引用，形成 N 份本地 spec |

**现有联邦运行机制（重构前进化基线，v8 起见 §24 修订）**

```mermaid
flowchart TD
    A["各 unit: .hek/project/identity.yaml（workspace_id / unit_id / 契约边）"] --> B["hek workspace discover / verify"]
    B --> C["workspace.py: find_repos → 嵌套检测 → identity 校验 → 契约图"]
    C --> D["Projection: units / contracts / diagnostics / digest"]
    D --> E[".hek/state/workspace-projection.json（缓存，非权威）"]
    D --> F["verify / status / compat / graph / run / pin"]
    D --> G["route: 工作区根 AI.md + 适配器文档"]
    D --> H["guard / exec / context<br/>基于 Git 事实判定会话边界"]
    F --> I["blocked(2) / pass(0)"]
    H --> J["blocked(2) / 允许写入"]
```

#### 2.8.2 `identity.yaml` 契约

字段：`schema_version: 1`、`kind: harness-unit`、`workspace_id`、`unit_id`、`unit_kind`（`backend|frontend|mobile|library|docs|infra`）、`repo_url`（可选，发布契约时必填）、`owner`（可选）、`publishes[]`、`consumes[]`。

- `publishes[]`：`contract`、`artifact`（unit 内归一化 POSIX 路径）、`format`、`version_source`（`openapi:info.version` 或 `file:<path>`）、`breaking_policy`（`additive-only|semver`）。
- `consumes[]`：`contract`、`provider_repo`、`version`（semver range）、`snapshot`（可选）、`verify`（可选命令）。
- 严格校验：未知顶层键报错、路径不得逃逸、semver range 合法、`identity.yaml` 必须被 Git 跟踪。

#### 2.8.3 已实现的不变量

| # | 不变量 |
| --- | --- |
| I1 | identity 存在且 schema 合法 |
| I2 | `workspace_id`/`unit_id` 正则合法且不含路径分隔符 |
| I3 | `harness_root == git top-level`，且含 `.hek/VERSION` 与 `agent-policy.yaml` |
| I4 | 不存在工程级嵌套（任一 unit 仓根不在另一 unit 仓根内；含 submodule 与 `.git` 文件/深层嵌套检测） |
| I5 | 每个 `consumes.contract` 恰好由一个可见 unit 发布，且 `provider_repo` 与 provider `repo_url` 一致（区分未 clone / 无人发布 / 地址不一致） |
| I6 | 契约图无环（含自消费） |
| I7 | 跨 unit 路径必须使用 `{unit, path}`；identity 内路径隐式归属本 unit |
| I8 | 同一 unit 的 `AI.md` 只存在于自身 harness root |
| I9 | breaking 契约变更必须带 `breaking: true`、弃用窗口与消费者验证证据 |
| I10 | 同一 `workspace_id` 内所有 unit 的 `.hek/VERSION` 一致 |
| I11 | 单任务上下文 `input_bytes ≤ 262144`，跨工程不加载无关 unit 的 L1 |
| I12 | `identity.yaml` 被 Git 跟踪 |
| I13 | 消费者声明版本范围必须接受 provider 已发布版本 |
| I14 | 写入目标 Git 仓根必须等于承载它的 harness 根（guard 使用会话根） |
| I15 | 每个参与 unit 有且仅有一个本地 change 引用且至少一份本地 spec；workspace 根禁止 spec/changes |

单仓兼容：仅一个 Git 仓且无 identity 时不进入联邦模式，跳过 I1–I7/I9–I13；I14 仍生效。

#### 2.8.4 `governance.json.workspace` 段

```json
{
  "workspace": {
    "workspace_id": "...", "unit_id": "...", "role": "provider|consumer|independent",
    "change_id": "...", "derived_from": "...",
    "related_changes": [{"unit": "...", "change_id": "...", "specs": [{"unit": "...", "path": "..."}]}],
    "contracts": [{"contract": "...", "provider": "...", "from_version": "...", "to_version": "...",
                   "breaking": false, "deprecated_until": "...",
                   "verification": {"unit": "...", "path": "..."}}]
  }
}
```

- 一个 unit 同时只能有一个声明了 workspace 段的本地 change（否则 `spec.duplicate`）。
- `related_changes` 必须包含本 unit 与每个参与 unit；每个成员至少一份 spec 且路径真实存在并位于所属 change 目录内。
- breaking 必须带 `derived_from`、ISO 日期 `deprecated_until`、`verification` 文件存在。

#### 2.8.5 `hek workspace` 子命令

| 子命令 | 作用 |
| --- | --- |
| `discover [--root <dir>]... [--depth N] [--refresh] [--read-only] [--json]` | 聚合投影、缓存（按内容 digest 失效）、诊断 |
| `verify [--root <dir>]... [--json]` | 校验不变量，blocked 退出码 2 |
| `route [--root ...] [--repo ...] [--agent <id>] [--write] [--force] [--json]` | 预览/写入工作区根路由文档（`AI.md` + 所选适配器），带 managed 标记，未标记文件需 `--force` |
| `context <path> [--keyword ...] [--json]` | 回答路径归属、上下文加载顺序、`cross_unit`、`input_bytes` |
| `exec <unit> -- <cmd...>` | 在 unit 根执行命令，注入 `HEK_UNIT`/`HEK_WORKSPACE`/`HEK_SESSION_ROOT`；projection blocked 时拒绝启动 |
| `guard --path <path> [--session-root <dir>] [--json]` / `guard --stdin [--json]` | 写前边界门禁；退出码 2 阻断；stdin 为宿主 hook 载荷入口 |
| `compat --contract <id>` / `--all [--json]` | 消费者侧兼容校验，产出 `.hek/state/compat-<id>.json`；校验版本范围 + snapshot 结构 diff |
| `graph [--json]` | 契约图邻接表 |
| `run <unit>\|all <fast_test\|test\|build\|fitness>` | 读取各 unit `agent-policy.yaml` 命令并聚合执行 |
| `pin [--version X] [--json]` | 记录/校验全体 unit 的 Kit 版本一致 |
| `status [--root ...] [--json]` | 报告未接入 unit、缺失 identity、consumer 版本滞后、harness 根等 |

#### 2.8.6 诊断码

- 聚合：`workspace.mixed`、`workspace.root`、`identity.missing`、`identity.schema`、`identity.duplicate`、`identity.untracked`、`unit.nested`、`unit.no-harness`、`contract.orphan`（warning/blocked）、`contract.provider-mismatch`、`contract.duplicate-provider`、`contract.cycle`、`contract.version`、`kit.version-mismatch`、`spec.missing`、`spec.reference`、`spec.duplicate`。
- guard：`nested.detected`、`boundary.cross-repo`、`harness.mismatch`、`harness.absent`（info）、`legacy.unverified`（warning）、`nesting.waived`（info）。
- context：`context.budget`、`context.missing`。

#### 2.8.7 嵌套门禁与豁免

- 四层执行点：会话入口 `hek workspace guard`、Engineering Skill preflight、宿主 hook 模板（`templates/hooks/deny-nested-write.json.template`）、CI `verify`。
- 判定只依据 Git/文件系统事实（`git rev-parse --show-toplevel`、`--show-superproject-working-tree`、`.git` 目录或指针文件、`harness root` = 第一个含 `.hek/VERSION` 的祖先目录且必须是 Git top-level）。
- 一次性拆分豁免位于 `.hek/state/waivers/nested-<id>.json`：需外部审批、绑定变更摘要、退出路径与截止时间；guard 返回 `nesting.waived` 放行，`verify` 仍 blocked。

---

### 2.9 CLI 与本地工作台（重构前现状；重构后已移除 Node CLI 与 HTML 工作台）

> 以下为 1.0.0 现状基线：当前 `hek` 由 Node `bin/harness-engineering-kit.js` 实现，并提供 `hek ui` / `hek ui serve` 浏览器工作台。**重构目标中这些全部删除**（见 §15.3、§17.3、§23.11）：不提供任何 HEK Node 命令/npm/npx/`bin/*.js`，`hek` 改为 Python Core CLI，UI 改为 PySide6/Qt 桌面端。

#### 2.9.1 `hek` 顶层命令

| 命令 | 说明 |
| --- | --- |
| `init` | 计划、确认、安装/升级、检查；支持 `--all` 多仓、身份映射、`--git-add`、`--agent`、`--open`、`--direct`、`--json` |
| `uninstall` | 回执驱动撤销接入 |
| `plan` | 只读 JSON 计划（委托 `onboard.py --plan --json`） |
| `check` | 执行确定性检查 |
| `doctor` | 只读诊断安装与环境 |
| `repair` | 诊断并自修复 |
| `handoff` | 为无 CLI 桌面 Agent 生成提示词/交接载荷 |
| `agents` | 列出支持 Agent 与安装状态 |
| `ui <operation>` | 版本化 JSON 接口（见下） |
| `ui serve` | 启动本地浏览器工作台 |
| `workspace <subcommand>` | 工作区联邦 11 个子命令 |

通用选项：`--project-root`、`--source-root`、`--tier 1|2`、`--agent`、`--plan-id`、`--plan`、`--read-only`、`--yes`、`--apply`、`--json`、`--force`、`--help`、`--version`；`HEK_AGENT` 作为 `--agent` 环境变量替代；`HARNESS_PYTHON` 指定 Python。

#### 2.9.2 重构前 `hek ui` 版本化 JSON 接口（已删除）

操作清单（17 个）：
`environment`、`projects`、`agents`、`doctor`、`check`、`workspace`、`workspace-status`、`changes`、`change`、`receipts`、`handoff`、`init-plan`、`init-apply`、`repair-plan`、`repair-apply`、`uninstall-plan`、`uninstall-apply`。

统一响应：

```json
{"schema_version":1,"operation":"...","status":"...","data":{},"errors":[],"exit_code":0}
```

- `status` 取值：`ok`、`preview`、`blocked`、`plan-changed`、`partially-applied`、`confirmation-required`、`cancelled`、`timeout`、`error`。
- 写入操作（`*-apply`）必须带 `--plan-id`（64 位十六进制），否则 `confirmation-required`、退出码 `2`。
- 涉及项目操作时必须显式 `--project-root` 且是 Git 仓库根。
- `init-plan` 返回 `data.plan_id` 与 `data.can_apply`（需未 blocked 且有可执行动作/成功）。
- `change` 返回 OpenSpec `status`、`taskProgress`、HEK `gate`（阶段错误）、`evidence` 条目（存在性）和 `remedies`（逐条发现 → 建议路径/动作）。
- `receipts` 读取 onboarding/repair/uninstall 回执摘要。
- `workspace` 输出无缓存写入的投影；`projects` 可由 `ui_query.py` 读取仓库列表/回执。
- 错误也遵循同一 JSON 结构，参数错误同样封装。

#### 2.9.3 重构前本地浏览器工作台 `hek ui serve`（已删除）

- 仅监听 `127.0.0.1` 随机端口，打印本机地址；`Ctrl+C` 优雅停止。
- 安全：每会话随机 token（`/api/session` 下发）、校验 `Host`/`Origin`/`Sec-Fetch-Site`、`X-Hek-Session`、`Content-Type: application/json`、CSP `default-src 'none'`、请求体 ≤ 8KB。
- 项目范围：启动目录本身/直属 Git 仓库 + 用户显式登记的外部 Git 仓库（登记保存在系统用户数据目录 `hek/workbenches/<scope-hash>/`，权限 `0600`/`0700`，仓库自身之外）。
- 防嵌套：添加外部项目时拒绝位于另一 Git 仓库内的路径。
- 写并发：同一仓库已有写操作时返回 `409`；批量操作逐仓执行，可“停止后续任务”。
- 首次“一键接入”：仅对 `fresh` 项目执行 Tier 1 计划+应用；已有项目走维护面板。
- 四个视图：
  - **仓库**：仓库清单、添加外部项目/添加并一键接入、选择仓库、项目接入/修复/卸载预览与应用、查看回执、批量。
  - **联邦**：调用 `workspace-status` 展示单元与契约边/版本滞后。
  - **变更治理**：选择仓库、列出 changes、按 change + phase 检查门禁、展示证据/补救。
  - **运行环境**：Node/Python/Git/OpenSpec/Agent 状态，`environment`、`agents`、`handoff`。
- 工作台本身随 npm 包分发，静态资源离线可用；浏览器回归测试 `npm run test:browser`（Playwright/Chromium）。

---

### 2.10 版本一致性与发布迁移

- 版本源：Kit `VERSION` → 目标 `.hek/VERSION`；SemVer；同版本仍检查内容。
- **内容指纹**：`source_fingerprint` = 对 `VERSION`、`bin/`、`core/`、`migrations/`、`scripts/`、`templates/` 的清单 SHA-256（排除 `scripts/smoke_test_skills.py`、`docs/`、tests、examples、缓存）。
- 每次成功 apply 写 `.hek/state/kit-identity.json`（版本、算法 `sha256-kit-manifest-v1`、指纹、文件数、时间戳）。
- plan / `hek check` / `hek doctor` 输出 `identity_relation`：
  - `match`：记录、当前 Kit checkout、已安装规范资源一致；
  - `drift`：版本相同但一方内容变化，或安装资源被改/缺失；`content_drift` 列出 `missing`/`modified`/`stale`；
  - `unknown`：缺少 `kit-identity.json`，下次 apply 记录。
- 同版本内容漂移：`version.same-content-drift` 警告；`check` 失败并提示用目标 Kit 重跑 apply；`repair` 报告 `kit-identity-drift` / `kit-identity-missing`；`stale` 文件只报告不删除。
- `migrations/releases.json`：按目标版本记录 exceptional 迁移（手工确认项），当前含 0.3.0 / 0.4.0 / 0.5.0 / 0.5.1 / 0.6.0 / 1.0.0。升级时按 `installed < release <= target` 收集并展示。

---

## 3. 架构与代码地图

### 3.1 运行架构

```mermaid
flowchart TD
    U[用户 / Agent] --> CLI[bin/harness-engineering-kit.js<br/>参数解析 · 交互 TUI · Agent 启动 · 编排]
    CLI -->|init/uninstall/plan/check| ONB[scripts/onboard.py]
    CLI -->|repair/doctor| REP[scripts/repair.py]
    CLI -->|workspace *| WCTL[scripts/workspace_ctl.py]
    CLI -->|ui *| UI[bin/ui.js]
    UI -->|query| UIQ[scripts/ui_query.py]
    UI -->|forward| CLI
    WB[bin/workbench/server.js + app.js] -->|内部调用| CLI
    ONB --> VER[versioning.py · project_operation.py · openspec_common.py]
    ONB --> LAY[layout.py]
    ONB --> SK[openspec CLI]
    WCTL --> WS[workspace.py]
    WCTL --> WG[workspace_guard.py]
    WCTL --> CI[check_identity.py]
    WCTL --> CD[check_context_budget.py 等 Fitness 检查]
    SK --> NS[7 个原生 OpenSpec Skill]
    REP --> ONB
    ONB -->|安装/同步| ASSETS[templates/** → .hek/kit · .hek/fitness · 平台 Skill]
    ONB -->|安装| CORE[core/*.md → .hek/kit/core]
    ONB -->|安装| SCRIPTS[scripts/*.py → .hek/kit/scripts]
    ONB -->|生成| OSS[openspec/schemas/harness-engineering]
    ONB -->|检查| CHK[check_root_context / check_context_docs / check_agent_policy / check_profile / resolve_context / context_cache / check_fitness_protection / check_change_workspace / verify_skill]
    LIFE[治理门禁 check_phase / approve_design / check_execution / init_governance ...] --> EVID[openspec/changes/{id}/*.json + evidence/]
    EVID --> LIFE
```

### 3.2 目录与文件职责

| 路径 | 行数/数量 | 职责 |
| --- | --- | --- |
| `bin/harness-engineering-kit.js` | 1,464 行 | CLI 参数解析、交互选择器、Agent 探测/启动/提示词、init/uninstall/repair/doctor/handoff 编排、workspace 转发、Python 定位 |
| `bin/ui.js` | 165 行 | `hek ui` 版本化 JSON 操作分发与状态映射 |
| `bin/workbench/server.js` | 303 行 | 本地 HTTP 服务、会话令牌、来源校验、仓库登记、操作转发、并发写锁 |
| `bin/workbench/app.js` + `index.html` + `style.css` | 408 行 JS | 无框架前端：仓库/联邦/变更治理/运行环境四视图 |
| `scripts/onboard.py` | 2,322 行 | 状态检测、动作计划/应用、回滚、布局迁移、版本升级、卸载、检查、身份草稿、git-add |
| `scripts/workspace.py` | 1,433 行 | 手写 YAML 解析、identity 校验、投影聚合、契约图/诊断、路由文档生成 |
| `scripts/workspace_ctl.py` | 853 行 | 联邦子命令 CLI |
| `scripts/workspace_guard.py` | 371 行 | Git/文件系统事实判定、嵌套/越界检测、豁免读取、hook 目标解析 |
| `scripts/repair.py` | 859 行 | 环境探测、finding 引擎、幂等修复、repair 回执 |
| `scripts/check_phase.py` | 893 行 | 七阶段治理门禁与全部证据格式/摘要校验 |
| `scripts/check_change_workspace.py` | 329 行 | change 注册/结构/联邦引用校验 |
| `scripts/context_cache.py` | 210 行 | 前缀指纹、事件记录、命中率报告、基准 |
| `scripts/resolve_context.py` | 169 行 | 确定性上下文加载顺序 |
| `scripts/check_context_docs.py` | 297 行 | `ai.json`/`AI.md`/上下文影响校验 |
| `scripts/versioning.py` | 153 行 | SemVer、版本关系、Kit 清单指纹 |
| `scripts/layout.py` | 258 行 | LEGACY/HEK 布局表、路径访问器、自定位项目根 |
| `scripts/project_operation.py` | 77 行 | 文件/目录快照、plan_id、跨进程操作锁、符号链接检测 |
| `scripts/check_fitness_protection.py` | 295 行 | 受保护 Fitness 变更检测与审批摘要 |
| `scripts/check_agent_policy.py` / `check_profile.py` / `check_root_context.py` / `check_identity.py` / `check_design.py` / `check_execution.py` / `check_production_readiness.py` | — | 各类项目/生命周期契约校验 |
| `scripts/approve_design.py` / `init_governance.py` / `requirement_reflection.py` / `record_skill_event.py` / `change_state.py` | — | 审批、治理初始化、需求反思、事件、生产状态迁移 |
| `scripts/record_failure.py` / `create_lesson_candidate.py` / `approve_lesson.py` / `retrieve_lessons.py` / `preflight_lessons.py` / `lessons_common.py` | — | 经验记忆闭环 |
| `scripts/skill_metrics.py` / `ui_query.py` / `verify_skill.py` / `smoke_test_skills.py` | — | 指标聚合、只读查询、Skill 可用性校验/冒烟 |
| `scripts/workspace_*`、`check_identity.py` | — | 工作区联邦 |
| `scripts/init.sh` | 6 行 | 旧入口占位/兼容脚本 |
| `core/*.md` | 23 篇 | 方法论权威文档（安装为 `.hek/kit/core/`） |
| `i18n/zh/core/*.md` | 23 篇 | 中文对应文档（不安装，供阅读） |
| `templates/engineering/` | 11 文件 | Engineering Skill、manifest、3 Profile、6 references |
| `templates/fitness/` | 42 文件 | 执行器、19 检查器、6 自测、14 规则、Java 扫描器、README |
| `templates/workflow/` | 12 个 | 治理/证据 JSON 模板 |
| `templates/openspec-schema/` | 5 个 | 安装到目标项目的 `harness-engineering` OpenSpec schema |
| `templates/compaction/` | 6 个 | 可移植上下文压缩/恢复模板（contract、save-state、settings-hooks、README） |
| `templates/hooks/` | 1 个 | 嵌套写入拦截 hook 模板 |
| `templates/ci/` | 1 个 | 消费者兼容性 CI workflow 模板 |
| `templates/production/` | 3 个 | 生产策略、README、变更记录模板 |
| `templates/` 根 | 10 个 | 根入口（AGENTS/CLAUDE/GEMINI）、agent-policy、profile、ai.json、path-document、identity、openspec config/readme |
| `openspec/` | — | 本仓自身的 `harness-engineering` schema、config、活跃 change 与归档 |
| `migrations/releases.json` | — | 发布迁移清单 |
| `tests/` | 7 个 Python 测试模块（约 226 用例）+ 5 个 Node 测试文件（约 63 用例） | 契约/集成/浏览器测试 |
| `docs/` | 原有 5 个（不含本文档） | 教程、UI、接入对话、联邦方案、版本化 |
| `examples/` | — | 示例项目（coil-backend-api 等） |
| `presentations/` | — | 全局导览 PPT 与生成脚本 |
| `_rewrite/` | — | 文章/图稿素材（非运行时） |

### 3.3 关键数据流

#### 安装/升级

```text
hek init
  → 解析参数/选择目标仓库（单仓/多仓）
  → onboard.py --plan --json（detect_status + source_actions + render_plan + plan_id）
  → 可选交互确认（Tier/Agent/git-add）
  → onboard.py --apply --json（校验 plan_id → 逐项执行 → 失败回滚 → 写 onboarding.json）
  → onboard.py --check --json（11+ 项校验）
  → 多仓时 workspace route --write 生成工作区根路由
```

#### 非平凡变更

```text
用户请求
  → Engineering Skill 隐式路由（resolve_context + workspace guard + requirement reflection + preflight_lessons）
  → openspec new change --schema harness-engineering
  → init_governance.py（挂载 governance.json）
  → Explore/Propose：context-impact、requirement-reflection、design.md、tasks.md
  → check_design.py + check_phase.py DESIGN → 开发者确认 → approve_design.py（绑定摘要）
  → Apply：原生 openspec-apply-change + 逐任务写 execution-evidence.json
  → Verify：openspec-verify-change + fitness.py --stage review → review-evidence.json
  → check_execution.py + check_phase.py REVIEW
  → Sync：快照 + openspec-sync-specs + fitness --stage sync → sync-evidence.json → check_phase SYNC
  → Archive：archive 证据 + 经验闭环 + 生产关闭 → check_phase ARCHIVE → openspec-archive-change
```

#### 工作区联邦

```text
各 unit identity.yaml + openspec + governance.workspace
  → workspace_ctl discover/verify
  → workspace.py: find_repos → 嵌套检测 → identity 读取/校验 → 图构建/契约诊断 → spec 引用诊断 → projection + 缓存
  → guard: git_toplevel + harness_root + session_root → 诊断
  → compat: provider artifact/snapshot 版本与结构比对 → .hek/state/compat-<id>.json
```

---

## 4. 对外接口与数据契约清单

### 4.1 退出码约定

- `0` 通过/成功；
- `2` 阻断/失败/参数错误/未确认（绝大多数脚本与 CLI）；
- `130` 用户中断（Ctrl+C）；
- 计划模式下 `--json` 无 `--yes` 返回 `2`。

> 注意：不同模块的人类输出状态词不一致（`PASS`/`BLOCKED`、`pass`/`blocked`、`ok`/`preview`/`blocked`）。

### 4.2 安装回执与状态文件（`.hek/state/`）

| 文件 | 写入者 | 关键内容 |
| --- | --- | --- |
| `onboarding.json` | apply | plan、`results[]`（逐项 kind/target/source/result）、check 结果、版本/指纹、agent、tier、git_staged、confirmed_at |
| `uninstall.json` | uninstall apply | `results[]`、保留项、`errors` |
| `repair.json` | repair apply | environment、findings、repairs、results、verification |
| `kit-identity.json` | apply / repair | version、algorithm、fingerprint、file_count、timestamp、files 摘要 |
| `workspace-projection.json` | discover 缓存 | projection（需 gitignore，不提交） |
| `compat-<contract>.json` | compat | 消费者兼容证据（需提交） |
| `lessons/*.json` | approve_lesson | 审批后的项目经验 |
| `waivers/nested-<id>.json` | 迁移豁免 | 审批、摘要、截止时间、退出路径 |

### 4.3 change 证据文件（`openspec/changes/<id>/`）

`governance.json`、`requirement-reflection.json`、`context-impact.json`、`context-pack.md`、`impact-analysis.md`、`design.md`、`approval.json`、`execution-evidence.json`、`review-evidence.json`、`sync-evidence.json`、`archive-evidence.json`、`lesson-candidate.json`、`lesson-decision.json`、`lesson-preflight.json`、`self-refine-evidence.json`、`evidence/{events.jsonl,failure-events.jsonl,fitness-review.json,fitness-sync.json,pre-sync/...}`。

### 4.4 项目事实文件

- `.hek/project/agent-policy.yaml`：唯一项目事实（项目信息、权威顺序、命令 `fast_test/test/build/fitness`、上下文限额、可读/可写/拒绝/保护路径、权限策略、交付引用、方法论引用、可选 workspace 指针）。
- `.hek/project/profile.yaml`：profile（light/standard/regulated/experimental）、project_risk、owner、non_trivial_definition、evidence、self_refine、exceptions、review；禁止复制项目事实（commands/permissions/stack/paths）。
- `.hek/project/identity.yaml`：联邦身份与契约边。
- `.hek/context/ai.json` + `AI.md`。
- `openspec/config.yaml`（schema + 上下文/规则/操作指引）。

### 4.5 诊断/错误码速查

- 安装：`identity.invalid`、`openspec.missing`、`plan.changed`、`operation.error`、`operation.cancelled`、`workspace.root`、`legacy.unverified`（warning）、`version.same-content-drift` / `identity.content-drift`（warning）、`identity.missing`（warning）。
- 联邦：见 2.8.6。
- `hek ui`：`query.failed`、`plan.changed`、`confirmation-required`、以及各命令返回的 `errors[]`。
- 脚本人类文本：`HARNESS BLOCKED`、`PHASE BLOCKED`、`APPROVAL BLOCKED`、`LESSON ... BLOCKED` 等。

---

## 5. 测试与工程保障现状

- 测试命令（`package.json`）：
  - `npm run test:node`：`test_cli.js`、`test_package.js`、`test_workspace_cli.js`、`test_workbench.js`
  - `npm run test:python`：`node tests/run_python.js unit`（unittest 发现全部 Python 测试）
  - `npm run test:skill`：`node tests/run_python.js skill`（Skill/生命周期冒烟，需 OpenSpec CLI）
  - `npm run test:browser`：Playwright/Chromium 工作台回归（可选依赖）
  - `npm test` = node + python；`npm run verify` = test + skill
- 覆盖重点：
  - 布局访问器与旧/新布局字面量一致；
  - onboarding：状态识别、计划/应用/回滚、幂等、符号链接、并发锁、占位符、OpenSpec 缺失、Tier、Agent 作用域、卸载保留/摘要校验/无回执退化、重布局迁移；
  - repair：健康诊断、漂移/缺失身份、Skill 修复、项目事实保护、Fitness 保护、降级阻断；
  - 生命周期/脚本：lesson 校验、生产记录状态、证据/门禁、审批不重绑、上下文影响、change workspace 扫描；
  - workspace：单仓兼容、pair/triple、嵌套/环/孤儿/版本不一致/未跟踪、混合 workspace、中央 spec 拒绝、spec 引用、guard、豁免、兼容校验、pin/status/exec/route/hook；
  - CLI：参数解析、交互选择器、multi-repo、handoff、JSON 契约、uninstall/repair/doctor；
  - 打包：npm pack 后在隔离项目安装运行，确保发布物自包含；
  - 工作台：仓库范围、登记、并发写锁、计划确认、批量停止/恢复、浏览器端到端。
- CI（`.github/workflows/ci.yml`）：
  - 跨平台矩阵：Ubuntu Node 20/22、macOS Node 22、Windows Node 22，安装 OpenSpec 1.12.0 后 `npm test`；
  - Node 18 独立 CLI 最小运行时；
  - Skill 契约与生命周期（`npm run test:skill`）；
  - Chromium 工作台浏览器测试。
- 测试夹具在临时目录中通过 `git init` + 最小 `.hek/` 骨架构造，不提交二进制夹具。

---

## 6. 重构动因：现状问题与风险清单

> 以下均为基于代码与文档的客观观察，按对重构的影响排序。部分是有意取舍（如双运行时、兼容旧布局），重构时需明确“保留/简化/移除”。

### P0：架构层面

1. **双运行时 + 多层进程递归，边界多、启动慢、平台适配成本高**
   - 调用链：`workbench/server.js → node CLI → bin/ui.js → node CLI → Python onboard.py → openspec(Node)`；`hek ui` 对 write 操作又经 Node CLI 调 Python。
   - Node CLI 承担了参数解析、TUI、Agent 启动、提示词构建、批量编排、Python 定位等 1,464 行逻辑；Python 侧 38 个脚本是真正逻辑源。
   - 多处平台 workaround：Windows 提示词压成单行、UTF-8 显式解码、`PATHEXT` 查找、`py -3`/`python3` 差异、`_resolve_shell` 排除 WSL stub。
   - 目标项目同时要求 Node（CLI/OpenSpec）与 Python（控制脚本），且二者版本下限不同（Node ≥18 vs OpenSpec ≥20.19）。
2. **单体脚本职责过重，难以独立测试与演进**
   - `onboard.py` 2,322 行混合状态检测、动作模型、布局迁移、版本/指纹、回滚、卸载、检查、身份草稿、git-add；
   - `workspace.py` 1,433 行混合 YAML 解析、身份校验、投影、契约图、spec 诊断、路由文档；
   - `check_phase.py` 893 行混合 7 个阶段与十几种证据格式；
   - `workspace_ctl.py` 853 行、`repair.py` 859 行、CLI 1,464 行。函数粒度大、隐式全局常量多，修改影响面难评估。

### P1：契约与数据一致性

3. **Schema 隐式分散，靠模板/解析器/测试多处手工保持一致**
   - `governance.json`、`approval.json`、`execution-evidence.json`、`review-evidence.json`、`sync-evidence.json`（schema v3 且兼容 v1）、`archive-evidence.json`、`context-impact.json`、`requirement-reflection.json`、`lesson-*.json`、`self-refine-evidence.json`、各类回执、`identity.yaml`、projection、`compat-*.json`、`agent-policy.yaml`、`profile.yaml`、`ai.json` 均无集中 Schema 定义；字段集合分散在 `check_*` 脚本、`ui_query.py`、模板与文档中。
   - 多处手写 YAML/ frontmatter 解析器：`workspace.py::parse_yaml`、`fitness.py::parse_frontmatter`、`verify_skill.py`、`check_profile.py` 正则取值、`check_agent_policy.py` 自定义解析；对复杂 YAML（多行、锚点、引号、注释）支持有限，且解析行为各自为政。
   - 版本化字段演进靠手工兼容分支（如 `sync-evidence` v1/v3、`workspace` 可选段）。
4. **文档/资源存在漂移风险**
   - `templates/openspec-schema/**` 与仓库自身 `openspec/schemas/harness-engineering/**` 是两份内容不同的 `harness-engineering` schema（前者为设计评审版，后者接近 OpenSpec 默认版）；
   - `core/design-review.md` 引用了不存在的 `templates/workflow/design.md.template`；
   - `layout.py` 头部注释仍写 “ACTIVE resolves to LEGACY until switched on”，与实际 `ACTIVE = HEK` 不符；
   - `core/*.md` 与 `i18n/zh/core/*.md` 为人工双语副本，无自动一致性检查；
   - Fitness 规则模板中的命令硬编码 `python3 .hek/...`、`test -d`、`echo`、`$FITNESS_CHANGE_ID`，在 Windows 依赖 Git Bash 与 `python3` 别名，和文档中的 `py -3` 提示不一致。
5. **错误/结果/状态模型不统一**
   - 脚本输出有人类文本与 JSON 混用，状态词 `PASS`/`BLOCKED`、`pass`/`blocked`、`ok`/`preview`/`blocked` 混用；`hek ui` 再做一层映射。
   - 退出码大多 0/2/130，但不同脚本对“诊断发现”是否算失败、`--plan` 是否算成功各有细节差异；JSON 外壳不统一（plan、receipt、projection、ui envelope、`{errors, error_code}`）。
   - 错误修复建议（remedy）在 `repair.py`、`ui_query.py`、UI 前端各有维护。

### P2：产品与工程能力

6. **语义质量仍依赖 Agent 遵循 Skill 文本**
   - 确定性门禁能校验结构、字段、摘要、路径、命令证据，但“设计是否充分、spec 是否描述真实行为、审批人是否真的确认、上下文影响是否恰当”仍依赖 Skill 指令与人类；这是设计边界，但文档/模板/提示词量大会增加维护成本。
   - `templates/engineering/SKILL.md` 与 `core/*.md`、`references/*.md`、`templates/workflow` 之间大量交叉引用与重复描述，改一处需多处同步。
7. **兼容与迁移逻辑长期存在**
   - `layout.py` 同时携带 `LEGACY`/`HEK` 两套布局；`onboard.py` 含旧布局搬移/删除/路径重写/`LEGACY_MARKERS`/`KNOWN_HEK_RELEASES`；每新增版本需在 `migrations/releases.json` 维护手工项。
   - 工作区联邦有 15 条不变量、17+ 诊断码、豁免通道、路由文档、多仓初始化参数映射；`workspace.py` 与 `check_change_workspace.py`、`check_phase.py`、`ui_query.py` 共享部分规则但实现分散。
8. **工作台与团队能力边界（文档已明确未完成）**
   - 当前仅本机单用户 loopback；无团队权限、执行环境隔离、审批来源整合、签名发行与更新渠道；
   - 目标平台干净机器验证（中文/空格路径、worktree、嵌套仓、过期计划阻断、批量部分失败与重试）仍需人工验收；
   - 客户端版本 / Kit 版本 / 各仓安装版本的独立查询已有基础，但发布治理未完成。
9. **性能与可观测性**
   - `hek check` 串行运行 10+ 子进程并执行 1000 次 benchmark；`hek ui` 每次操作重新拉起 Node+Python；`workspace discover` 对每个候选仓多次调用 `git`；`workspace run` 串行/聚合无缓存。证据文件丰富但缺少统一运行日志/耗时指标汇总（`skill_metrics.py` 仅聚合 change 证据）。
10. **打包与发布耦合**
    - `package.json files` 白名单、`templates` 92 个文件、`scripts` 38 个脚本、`core` 23 篇文档需手动保持清单完整；`test_package.js` 只覆盖关键路径；未来拆分多包/构建产物时升级/卸载的摘要校验需保持兼容。

---

## 7. 重构目标与原则

### 7.1 重构目标（建议）

1. **行为等价的新内核**：保持现有安装布局、非初始化 CLI 行为与退出码、证据/回执语义、联邦模型与安全不变量；初始化/UI/Node 入口按 §15–§25 重构移除；以测试与夹具做逐项对齐。
2. **单一事实源（契约优先）**：所有持久化 JSON/YAML 与 CLI/API 输出由集中 Schema 定义并双向校验；模板、文档引用、字段清单由 Schema/清单生成或校验。
3. **清晰分层与模块化**：把“状态检测/计划/应用/回执/诊断”抽象为通用 Operation 模型；拆分单体脚本；I/O、Git、OpenSpec、Agent、JSON-RPC 作为可替换适配器。
4. **控制复杂度**：隔离历史兼容（旧布局迁移、旧 schema 读取）到独立模块；统一解析器与错误模型；减少跨层跳转。
5. **可测试、可迁移、可观测**：纯函数内核 + 金标/契约/夹具测试；跨平台命令抽象；操作耗时与结果可汇总。
6. **保持边界红线**：不引入第二生命周期、不建中心仓/中央 spec、不以目录名判定归属、不静默降级安全门禁。

### 7.2 运行时选型（已由 §15.2/§17/§23.11 定稿）

**最终决策：单 Python 运行时（Core + CLI）+ PySide6/Qt 桌面端；HEK 自身零 Node 命令。**

- HEK Core、全部脚本、`hek` CLI、桌面 GUI 均为 Python/PySide6；不提供 `node`/`npm`/`npx`/`bin/*.js` 入口，不做 npm 分发，不保留 `hek ui`/`hek ui serve`/HTML 工作台。
- 桌面安装包内置 Python 运行时与 Core；`hek` 命令是 Python Core CLI 入口（由安装器注册，非 Node shim）。
- OpenSpec 1.12 保留其 Node CLI 调用（第三方工具）：GUI 检测 Node/OpenSpec 是否存在与版本，Python Core 管控调用；HEK 自身不提供 `node`/`npm`/`npx` 命令，也不替换 OpenSpec（§27.2 P0-1）。
- 目标项目的前端构建工具链（如 Vue/React 所需的 Node/npm/pnpm）属于**项目自身技术栈**，由门禁在项目环境中调用，不是 HEK 提供的 Node 命令。

---

## 8. 目标架构建议

### 8.1 目标分层

```text
hek/
├─ contracts/                 # 唯一契约层（JSON Schema / 生成类型 / 金标样例）
│  ├─ schemas/                # plan, receipt, diagnostics, identity, governance, evidence, projection, ui
│  └─ fixtures/               # 有效/无效样例，供所有语言共用测试
├─ kernel/                    # 纯领域内核（无 I/O 副作用或最小接口）
│  ├─ paths.py                # 项目根定位、归一化、包含性、符号链接/reparse 检测
│  ├─ git.py                  # git top-level/superproject/tracked 事实
│  ├─ versioning.py           # SemVer、版本关系、内容指纹
│  ├─ diagnostics.py          # Diagnostic/Result/Error 模型与稳定错误码
│  ├─ operation.py            # Plan/Apply/Receipt 抽象、plan_id 快照、幂等/回滚
│  └─ schema.py               # 统一校验入口（失败即 fail-closed）
├─ engine/                    # 用例编排（依赖 kernel 与端口接口）
│  ├─ onboarding/             # detect, actions, apply, check, uninstall, relayout
│  ├─ repair/                 # probes, findings, repairs
│  ├─ lifecycle/              # phases, design, approval, execution, review, sync, archive, production
│  ├─ context/                # index/AI.md validation, resolve, impact, cache
│  ├─ fitness/                # rule parser, runner, reporting, protection
│  ├─ lessons/                # failure events, candidates, activation, retrieval, preflight
│  └─ federation/             # identity, projection, contracts, compat, guard, routing, status
├─ adapters/                  # 外部适配器
│  ├─ cli/                    # Python CLI：参数解析、人类/JSON 输出、退出码
│  ├─ agents/                 # Agent 注册表、根入口/Skill 路径、交接提示词
│  ├─ openspec/               # OpenSpec 受管运行时封装与版本探测（内部调用）
│  ├─ assets/                 # 模板渲染、资源清单、指纹、安装映射
│  └─ api/                    # Desktop 内部 JSON-RPC（stdio）
├─ assets/                    # 被安装/分发的资源（单一来源）
│  ├─ core/                   # 方法论文档（中英文源 + 生成/校验）
│  ├─ templates/              # 项目模板、Workflow 证据、OpenSpec schema、Fitness、hooks、CI、production
│  └─ migrations/             # 发布迁移清单
├─ packaging/                 # Python 包 / 桌面安装器 / 受管运行时构建
└─ tests/                     # unit / contract / fixture / e2e（含 Desktop）
```

### 8.2 关键设计决策

1. **统一 Operation 模型**
   - 所有写操作统一为 `Plan → Confirm → Apply → Receipt`：
     - `Plan`：`id`（对 plan 内容 + 目标文件快照）、`blocked`、`warnings`、`actions[]`、`diagnostics[]`、`preconditions`；
     - `Apply`：校验 `plan_id` → 逐项执行 → 逐项结果 → 失败回滚 → `Receipt`；
     - `Receipt`：`operation`、`version`、`results[]`、`check`、`errors[]`、`generated_at`。
   - `onboarding（内部）/uninstall/repair/gates apply/workspace route/...` 全部复用该模型，减少重复实现与状态词不一致。
2. **Schema-first 与单一校验点**
   - 所有持久化与交换文件在 `contracts/schemas/` 定义；运行时所有读入/写出经过统一校验器（Python 实现，JSON Schema 为唯一契约，不引入 Node 校验端）。
   - 版本字段与兼容 reader 由 schema registry 管理；旧版本证据在一个 `legacy_readers` 模块中显式声明，不散落。
   - 模板变量与字段清单从 schema 派生或由测试校验（如“模板占位符 ⊆ schema 字段”）。
3. **资源清单与单一来源**
   - `assets/manifest.json` 由构建生成（路径、来源、是否可覆盖、归属层级 Tier、目标映射、摘要）；安装/升级/卸载/修复/指纹全部消费该清单，不再在 `onboard.py` 硬编码 `ROOT_FILES`/`source_actions` 分支。
   - `templates/openspec-schema` 与仓库自身 schema 合并为一份源，通过变量/构建生成；文档引用、模板存在性、双语一致性纳入测试。
4. **统一 YAML/解析**
   - 引入或实现一致的 YAML/frontmatter 子集解析（明确支持子集并 fail-closed），替换 `parse_yaml`、`parse_frontmatter`、正则取值等分散解析。
5. **平台与命令抽象**
   - 定义 `CommandRunner` 与 Python/Shell 解析策略；Fitness 规则模板改为声明式命令/内置检查器引用，不硬编码 `python3`/`test`/`echo`；生成时按目标平台渲染或由执行器统一解析。
6. **Agent 注册表数据化**
   - 一张表驱动：id、别名、类型、CLI、根入口、Skill 根、OpenSpec tool、交接方式；安装映射、路由文档、校验、handoff 全部读取同一注册表。
7. **历史兼容隔离**
   - `engine/onboarding/relayout/` 与 `legacy/` 模块只读旧布局、旧 schema、旧标记；新中心逻辑不感知历史。设定支持窗口（例如 2.x 后移除 pre-0.6 迁移），通过特性开关/版本判断启用。
8. **工作台与 API 分离**
   - Desktop 只调用 Core 的内部 JSON-RPC 操作接口（§23.9）；不内嵌业务规则；不使用 HTML/WebView/`hek ui`；API 响应统一 envelope。
9. **可观测性**
   - 每个操作记录结构化事件（operation、耗时、结果、错误码、子步骤耗时）到运行日志/证据；`skill_metrics` 聚合扩展为统一指标源。

### 8.3 不变量（新工程必须保持的红线）

- 安装布局：`.hek/{kit,fitness,project,context,state}` + `openspec/` 根 + 根入口；归属与升级规则不变。
- 权限与安全：fail-closed；符号链接/逃逸拒绝；操作锁；计划快照；受保护 `.hek/fitness/**`；审批摘要绑定；不自动删除/覆盖项目事实；不自动提交/推送。
- 生命周期：OpenSpec 唯一所有权；`tasks.md` 唯一任务源；证据文件语义与阶段门禁；审批后契约变更必须重新审批。
- 联邦：无中心仓/中央 spec；每 unit 本地 change+spec；投影不落盘为权威；I1–I15；guard/verify 语义区分；豁免仅限拆分迁移。
- 上下文：`ai.json`/`AI.md` 边界、确定性解析、上下文影响声明、稳定前缀协议与 99.5% 目标。
- 兼容：`hek` CLI 既有命令与 JSON 语义、退出码 `0/2/130`、回执/证据文件名与字段（至少主版本内）。

---

## 9. 兼容性边界（重构取舍）

| 类别 | 必须保留（1.x 兼容） | 可内部重设计 | 可在下一主版本调整 |
| --- | --- | --- | --- |
| 安装布局 | `.hek/**` 归属表、`openspec/` 根、根入口文件名、Tier 1/2 资源集合 | 内部模块划分、资源清单格式、脚本文件名（需保留兼容转发） | 旧布局 `docs/methodology` 迁移支持期限 |
| CLI | 仅保留非初始化命令：`hek check/doctor/repair/uninstall/gates/workspace`；`--json` 语义、退出码 | 参数解析实现、提示词实现 | `init/plan/ui/handoff/agents` 在 2.0 移除；由 Python Core CLI 提供，无 Node 命令 |
| 证据/回执 | 文件名、路径、核心字段与摘要校验规则、`plan_id` 绑定方式 | 内部校验架构、额外字段（向前兼容） | schema 升级策略需迁移 reader |
| 项目事实 | `agent-policy.yaml`、`profile.yaml`、`identity.yaml`、`ai.json` 结构与限额 | 解析实现、校验实现、生成工具 | 限额/字段在新主版本可调整但需迁移 |
| 联邦 | identity 契约、I1–I15、诊断码、`governance.workspace`、guard/verify 语义 | 投影/图算法实现、YAML 解析、路由生成 | 豁免通道与旧兼容策略可评审调整 |
| 生命周期 | 六阶段、原生 OpenSpec 入口、`governance.json` 旁路、关键证据 | 门禁校验模块结构、报告格式扩展 | 证据 schema 版本演进需兼容读取 |
| Fitness | `.hek/fitness/**` 保护模型、三层/硬门禁语义、执行器 CLI | 执行器内部、规则解析、检查器实现语言（若选单运行时） | 规则模板命令格式可改（需迁移） |
| 工作台 | Desktop 内部 JSON-RPC（§23.9） | PySide6/Qt 实现、主题与组件 | `hek ui`/HTML 工作台直接移除；团队版权限/执行隔离属新能力 |

---

## 10. 实施路线建议（新工程）

### Phase 0：基线与契约冻结
- 固化本仓库测试与夹具为“行为基线”；导出命令/脚本/错误码/证据字段清单；建立金标样例（plan/receipt/projection/projection diagnostics、各阶段 check 输出）。
- 已定运行时：Python 单运行时 + PySide6/Qt 桌面端（§15.2）；确认兼容支持窗口。
- 产出 `contracts/schemas/*` 初版与双向校验器。
- 验收：旧仓库 `npm run verify` 全绿可作为对照基线（仅旧仓库开发基线；新工程不保留 npm/Node 命令）；关键夹具输出可重放。

### Phase 1：Kernel + 资源清单 + CLI 外壳
- 抽取路径/符号链接/操作锁/plan_id/版本与指纹/诊断模型/Operation 模型。
- 资源清单生成器替代硬编码安装映射；统一模板渲染与指纹。
- 新 Python CLI 外壳只做解析与输出，调用引擎；非初始化命令兼容，无 Node/npm 入口。
- 验收：`hek check/uninstall/repair` 与迁移计划在全部 onboarding/repair/uninstall/relayout 夹具上与基线一致（逐文件结果与退出码）。

### Phase 2：Onboarding / Repair / Legacy 拆分
- 拆分 `onboard.py`、`repair.py` 为 detect/plan/apply/rollback/check/uninstall/relayout/repair 模块。
- 引入统一 YAML/frontmatter 解析与 Schema 校验；回执/计划输出格式对齐基线。
- 把 pre-0.6 relayout 与 legacy 证据判定隔离为独立模块。
- 验收：onboard/relayout/repair 全部用例通过；跨平台（Windows 中文路径/空格/符号链接）测试通过。

### Phase 3：生命周期、上下文、经验与 Fitness
- 拆分 `check_phase.py` 与各 `check_*`；统一证据 schema 与验证器；保留旧 schema reader。
- 上下文解析/缓存/预算模块化；`check_context_docs` 与 resolve 共用模型。
- Fitness 执行器与规则/检查器迁移到同一契约；命令执行平台抽象；模板去重与存在性测试。
- 验收：生命周期 smoke、脚本测试、Skill 契约测试全部通过；证据文件与门禁行为一致。

### Phase 4：工作区联邦
- 拆分 `workspace.py` 为 identity / projection / contracts / compat / guard / routing / status。
- 统一 `governance.workspace` 校验与投影校验的规则来源；YAML 解析统一。
- 验收：workspace 全部夹具与 CLI 测试一致；`guard --stdin`、豁免、多根/嵌套/版本滞后行为一致。

### Phase 5：CLI/Desktop/打包收口
- Desktop（PySide6/Qt）接入内部 JSON-RPC 操作协议；彻底移除 Node CLI、npm/npx、`hek ui`/`hek ui serve`、HTML 工作台与浏览器测试；统一错误/状态映射与 remedy 来源。
- 打包发布策略（桌面安装器 + Python Core 包/受管运行时）、版本/指纹、升级/卸载摘要兼容；CI 全矩阵与 Desktop 端到端回归。
- 验收：桌面安装包测试、Desktop e2e、跨平台矩阵、从 1.0.0 安装升级/修复/卸载/漂移场景全部通过。

### 迁移与共存策略
- 新旧实现可用“差分测试”并行运行：同一夹具分别调用旧/新实现，比较退出码、JSON（规范化后）、文件系统变更与回执关键字段。
- 对外仍发布同一 `hek` 命令与安装布局；内部模块切换对用户透明。
- 兼容窗口内保留 legacy 迁移；到期后以主版本升级移除，并在 `migrations/releases.json` 与迁移文档中说明。

---

## 11. 重构测试策略建议

1. **契约测试**：对 `contracts/schemas` 做有效/无效样例测试；所有写入文件与 JSON 输出校验收敛到单一校验器。
2. **金标/差分测试**：以当前仓库的夹具与临时工作区构造为基础，保存旧实现的规范化输出作为 golden；新实现逐项比对（忽略时间戳/哈希随机性以外的字段）。
3. **纯内核单测**：路径包含/逃逸/符号链接、plan_id 快照、锁、版本比较、semver range、YAML 子集、诊断排序等无需子进程。
4. **集成测试**：现有 Python 测试场景迁移至新 Core；补充性能基线（单次 `hek check`、Core API、Desktop 操作耗时上限）。
5. **跨平台矩阵**：Windows（含中文/空格路径、`py -3`、reparse point）、macOS、Linux；命令抽象统一后移除零散 workaround。
6. **资源一致性测试**：模板占位符 ↔ schema；文档引用文件存在性（如 design 模板）；双语 core 一致性；Fitness 规则引用脚本存在性；`assets/manifest.json` 完整性。
7. **安全测试**：路径逃逸、符号链接/目录联接、并发写锁、计划后篡改（`plan.changed`）、受保护 Fitness 审批、Desktop↔Core 通道校验、不可信仓库文本不成为指令。
8. **Desktop 端到端**：PySide6/Qt 交互测试与跨平台回归，覆盖预览→确认→应用→回执→失败重试→批量停止/恢复；不再保留浏览器/HTML 回归。

---

## 12. 风险与对策

| 风险 | 后果 | 对策 |
| --- | --- | --- |
| 重写引入行为漂移 | 门禁/安装细节回归 | 差分测试 + 金标 + 全量现有用例移植；按模块切换，不一次性替换 |
| 跨层协议膨胀 | 新“第二套状态机” | 协议只承载 Operation/Plan/Receipt/Diagnostic；Schema 单一来源；禁止在适配器写业务规则 |
| 历史兼容长期拖累 | 新内核被旧布局/schema 污染 | legacy 隔离目录、明确支持窗口、迁移清单与版本门控 |
| Schema 过度设计 | 校验成本高、模板难写 | Schema 聚焦持久化/交换契约；内部领域对象可用语言原生类型；生成便利接口 |
| 平台差异回归 | Windows 失败、命令不兼容 | 统一 CommandRunner/解释器解析；在模板与规则中不硬编码 shell/python3；CI 矩阵 |
| 文档/模板再次漂移 | 契约与实现不一致 | 资源清单 + 存在性/占位符/双语一致性测试纳入 CI |
| 工作台范围蔓延到团队版 | 安全/权限缺口 | 保持本地单用户边界；团队能力单独设计并做威胁建模 |
| 性能下降 | Agent 循环等待 | 内核纯函数、减少进程跳转、批量操作、耗时预算与回归基线 |
| 审批/安全语义弱化 | 未授权改动通过 | 保持 fail-closed、摘要绑定、受保护控制面、分支保护假设文档化 |

---

## 13. 待决策问题（建议默认值）

| # | 问题 | 选项 | 最终决策 |
| --- | --- | --- | --- |
| 1 | 运行时策略 | Python 核心 + 薄 Node / TS 单运行时 / 纯 Python | **单 Python 运行时（Core + CLI）+ PySide6/Qt**；HEK 零 Node 命令（§15.2、§23.11） |
| 2 | 分发形态 | npm 包 / pip / 单文件二进制 / 混合 | **桌面安装器（Win/macOS，内置 Python/Core）为主，无 npm/Node 分发** |
| 3 | 历史布局迁移支持期限 | 永久 / 保持 1–2 个主版本 | 新工程继续支持读取旧布局迁移，但设日落窗口并在 2.x/3.x 移除 |
| 4 | Schema 技术选型 | JSON Schema / 自定义轻量校验 / Pydantic 等 | JSON Schema（Python 校验）+ 轻量兼容校验，避免硬依赖 |
| 5 | YAML 支持范围 | 完整 YAML / 受限子集 fail-closed | 受限子集（与现有数据契约匹配）+ 明确报错；必要时可选完整解析器 |
| 6 | OpenSpec 耦合 | 锁定 1.12.0 / 适配多版本 | 适配层隔离版本探测与命令差异；保留 OpenSpec Node CLI 调用，GUI 检测 Node/OpenSpec，Python Core 管控（§27.2 P0-1） |
| 7 | Fitness 规则格式 | 保持现有 frontmatter / 新 DSL | 保持 frontmatter 兼容，解析与执行统一，新增内置检查器引用避免 shell 硬编码 |
| 8 | 工作台定位 | 保持本地单用户 / 增加团队版 | 本工程聚焦本地单用户 Desktop；团队版另立项 |
| 9 | i18n | 人工维护 / 单一源生成 / 仅保留英文 | 单一源 + 校验或按需生成；至少加入一致性测试 |
| 10 | 证据 schema 演进 | 保留旧 reader / 大版本清理 | 保留旧 reader 一个主版本，提供迁移器与明确弃用说明 |

---

## 14. 附录（重构前现状对照，非目标设计）

> 以下为 1.0.0 现有仓库的 CLI/脚本/资源清单，仅用于基线对照。重构目标中 **`hek init`/`hek plan`/`hek ui`/`hek ui serve`/`hek handoff`/`hek agents`、Node/npm/npx 入口、HTML 工作台均已删除**；`hek` 仅保留由 Python Core 提供的非初始化命令（见 §15.3、§17.3、§23.11）。

### 14.1 重构前 CLI 命令速查

```text
hek init [--project-root <p>] [--all] [--source-root <p>] [--tier 1|2]
         [--unit-id <id> | --unit-id <repo>=<id> ...] [--workspace-id <id>]
         [--unit-kind <kind>] [--repo-url <url>] [--plan-id <id>]
         [--agent <id>] [--open|--no-open] [--direct] [--prompt <text>]
         [--git-add] [--force] [--yes|--apply] [--plan] [--no-check] [--json]
hek uninstall [--project-root <p>] [--yes|--apply] [--plan] [--keep-project-facts] [--json]
hek plan | check | doctor | repair [options]
hek handoff --agent <id> [--json]
hek agents [--json]
hek workspace <discover|verify|route|context|exec|guard|compat|graph|run|pin|status> [options]
```

> 已移除项（重构后不存在）：`hek ui <operation>`、`hek ui serve`、`hek init`、`hek plan`、`hek handoff`、`hek agents`、所有 Node/npm/npx 入口与 `bin/*.js`。

### 14.2 脚本清单（38 个 Python + `init.sh`）

- 安装/修复/卸载：`onboard.py`、`repair.py`、`layout.py`、`versioning.py`、`project_operation.py`、`openspec_common.py`、`methodology_common.py`。
- 检查/门禁：`check_phase.py`、`check_design.py`、`check_execution.py`、`check_change_workspace.py`、`check_agent_policy.py`、`check_profile.py`、`check_context_docs.py`、`check_root_context.py`、`check_identity.py`、`check_fitness_protection.py`、`check_production_readiness.py`。
- 审批/治理：`init_governance.py`、`approve_design.py`、`requirement_reflection.py`、`record_skill_event.py`、`change_state.py`。
- 上下文：`resolve_context.py`、`context_cache.py`。
- 经验/自反馈：`record_failure.py`、`create_lesson_candidate.py`、`approve_lesson.py`、`retrieve_lessons.py`、`preflight_lessons.py`、`lessons_common.py`。
- 联邦：`workspace.py`、`workspace_ctl.py`、`workspace_guard.py`。
- Skill/指标/UI：`verify_skill.py`、`smoke_test_skills.py`、`skill_metrics.py`、`ui_query.py`。

### 14.3 安装资源映射（`onboard.py:source_actions`）

| 来源 | 目标 |
| --- | --- |
| `templates/AGENTS.md.template` / `CLAUDE.md.template` / `GEMINI.md.template` | 根入口（按 Agent 选择；已存在保留） |
| `templates/agent-policy.yaml.template` | `.hek/project/agent-policy.yaml` |
| `templates/methodology-profile.yaml.template` | `.hek/project/profile.yaml` |
| `templates/ai.json.template` | `.hek/context/ai.json` |
| `templates/path-document.md.template` | `.hek/context/AI.md` |
| `templates/openspec-config.yaml.template` / `openspec-readme.md.template` | `openspec/config.yaml` / `openspec/README.md` |
| `templates/identity.yaml.template` | `.hek/project/identity.yaml`（`--unit-id` 时草拟） |
| `core/*.md` | `.hek/kit/core/` |
| `scripts/*.py`（除 dev-only） | `.hek/kit/scripts/` |
| `templates/workflow/*.template` | `.hek/kit/change-templates/` |
| `templates/openspec-schema/**` | `openspec/schemas/harness-engineering/` |
| `templates/compaction/*` | `.hek/kit/compaction/` |
| `templates/hooks/*.template` | `.hek/kit/hooks/` |
| `templates/production/*` | `.hek/project/production/` |
| `templates/fitness/**` | `.hek/fitness/`（Tier 分层） |
| `templates/lessons/README.md.template` | `.hek/state/lessons/README.md`（Tier 2） |
| `templates/engineering/**` | `<平台 Skill 根>/engineering/` |
| `VERSION` | `.hek/VERSION` |
| 目录 | `.hek/project/production/{changes,audit}`、`.hek/state/lessons`、`openspec/{changes,specs}` |
| 记录 | `.hek/state/kit-identity.json`、`.hek/state/onboarding.json` |

### 14.4 常用环境变量

`HARNESS_PYTHON`（指定 Python）、`HEK_AGENT`（指定 Agent）、`HEK_UNIT`/`HEK_WORKSPACE`/`HEK_SESSION_ROOT`（`workspace exec` 注入）、`HEK_TEST_BROWSER`（浏览器测试）、`FITNESS_BASE_REF`、`FITNESS_CHANGE_APPROVED_BY`、`FITNESS_CHANGE_APPROVAL_SOURCE`、`FITNESS_CHANGE_APPROVAL_ID`、`FITNESS_CHANGE_APPROVAL_DIGEST`、`OPENSPEC_TELEMETRY=0`（内部调用）。

### 14.5 关键术语

- **unit**：可独立构建/验证/交付的工程（一个 Git 仓）。
- **projection**：由各 unit 自描述实时聚合的组级视图，可缓存但非权威。
- **federation change set**：跨 unit 变更中各 unit 本地 change/spec 的引用集合。
- **contract**：机器可读接口产物（OpenAPI/proto/GraphQL/JSON Schema/static-manifest/custom）。
- **Fitness**：仓库内可读可执行的质量规则与硬门禁。
- **Governance sidecar**：`governance.json` 及同目录证据文件，围绕 OpenSpec 生命周期补充治理事实。
- **Relayout**：0.6 前布局到 `.hek/` 单目录布局的迁移。
- **Identity relation**：安装记录、当前 Kit checkout、已安装资源三者内容关系（match/drift/unknown）。

---

*本文档由现有仓库事实整理，未修改任何既有代码或文档。重构决策（尤其是运行时选型、兼容支持窗口）需由项目负责人确认后再进入新工程实施。*

---

# 增量重构方案（v14 草稿，用户描述进行中）

> **状态：DRAFT / 未完成。** 以下按用户已描述的方向整理为结构化草案：重构分为两部分——**Part 1 Harness Engineering 本体**、**Part 2 GUI 桌面端**；GUI 舍弃 HTML/浏览器形态，改为 Windows/macOS 桌面应用；门禁分为**通用 / 前端 / 后端**三类，前端/后端再按 Java/Python/Vue/React 细分并预留语言扩展；门禁可通过 GUI 配置启用哪些门禁；**删除原 `hek init` 方式，目标仓库初始化全部由 GUI 完成**。用户尚未描述完毕，`[待确认]` 项待后续补充，本节将随描述持续更新。
>
> **增量变更记录**
> - v1：确定本体/GUI 两部分、桌面化、门禁分域分栈与 GUI 配置。
> - v2：删除 `hek init` 及其 CLI 初始化路径（含 `hek plan`、初始化参数、交互 TUI、`hek ui init-*` 等），初始化/升级入口收敛到桌面 GUI；Core 仅保留内部 `onboarding.*` API 供 Desktop 调用。
> - v3（§23）：核对现有安装/升级/卸载/修复实现，给出 GUI-only 初始化下的最佳接入方式：内置 Core、只读巡检、状态决策树、五步向导、升级/卸载/修复交互、API 提案与迁移顺序。
> - v4（定稿，§15–§23）：将最佳接入方式写入为最终设计并删除不合适/待定部分——选定 PySide6/Qt、stdio JSON-RPC、随包内置 Python/Core/受管 OpenSpec/Node；删除 `hek init`/`plan`/`ui`/`serve`/`handoff`/`agents`/HTML 工作台与本地 Kit 源 UI；明确备份恢复、门禁审批、无头初始化禁止等决策。
> - v5（§24，待决策）：跨目录/跨盘符多项目关联时让 Agent 知晓的方案——推荐“本机路径绑定 + 每仓 gitignored brief + Skill/CLI 读取”，不引入中心仓、不提交绝对路径、不放宽写入边界。
> - v6（§24 定稿）：按用户决策建立“主仓总体规划 + 单 Agent 跨仓会话 + 每仓本地 SDD + GUI 看板”模型；支持未接入项目引导初始化关联、同一项目加入多个 workspace、预留 MCP 扩展；修订 1.0.0 联邦的会话边界/不变量/身份模型。
> - v7（§24 补充）：主仓允许 coordinator + implementation 两个 change；审批在 GUI 内完成并配置审批人（`approval.yaml` + `approval.json` v2）；主仓标记写入 identity；工作区会话仅从主仓启动；各仓独立提交且 GUI 支持提交；门禁分为通用/前端/后端三类；契约对多 workspace 生效；v1 identity 自动升级 v2。
> - v8（§24.10）：审批中心 MVP 采用**单人审批**；`approval_mode`、`approvers[]`、`min_approvals`、`required_roles`、`scopes` 等口径保留，团队审批后续迭代时复用同一 schema/术语，不破坏现有记录。
> - v9（§25）：补充并校验全部 Mermaid 流程图/时序图/状态图（共 28 幅），覆盖现有基线机制与重构后运行机制（初始化、升级、卸载、修复、门禁、生命周期、上下文缓存、Desktop-Core 通信、工作区会话、SDD 协作、看板、审批、提交），并增加图表索引。
> - v10：明确重构目标**不保留任何 HEK Node 命令**：无 `node`/`npm`/`npx`、无 `bin/*.js`、无 npm 分发、无 `hek ui`/`hek ui serve`；`hek` 为 Python Core CLI，桌面端 PySide6/Qt；清理 §7–§14 早期建议中的 Node/`hek ui` 残留并标注基线效力范围。
> - v11（§26）：完整审视重构需求：需求覆盖矩阵、8 项 P0 缺口（OpenSpec/零 Node 调用面、无 Desktop 的 CLI 分发、Schema 契约、门禁/Fitness 迁移、coordinator 治理规范、GUI 审批与受保护控制面整合、无头初始化边界、2.0 迁移）、P1 缺口清单与建议决策顺序。
> - v12（§27）：按用户选型关闭 P0/P1：OpenSpec 保留 Node CLI（GUI 检测 Node/OpenSpec，Python Core 管控）；独立 Python CLI 发行；GUI-only + 初始化预设导入；统一 GUI 审批 + 旧环境变量 2.x 兼容；2.0 一次性强制迁移；完整门禁清单 + standard 预设；旧 Fitness 一次性迁移替换；补齐 P1 交付物。
> - v13（§28）：基于 prototype-ui-project-main 完成 HEK Desktop 交互原型 v1（12 个页面），通过交互确认：精简首页 + 项目详情页、初始化页面五步+计划弹窗、门禁三组 Tabs、工作区看板总体规划+成员/契约/会话优先；结果写入重构文档。
> - v14（§28）：第二轮原型交互结果：原型页面移除全部 `2.0` 字样；12 个页面整体精简（减少统计卡/长说明/重复弹窗）；记录各页面精简内容与验收结果。

## 15. 重构总体拆分

### 15.1 两部分边界

| 部分 | 名称 | 职责 | 不负责 |
| --- | --- | --- | --- |
| Part 1 | **HEK Core（本体）** | 确定性内核与控制面：初始化/升级/卸载/修复的引擎与内部 API、生命周期治理、上下文、经验记忆、Fitness/门禁引擎与门禁目录、工作区联邦、契约校验、非初始化 CLI、本地 API 服务 | 不包含任何页面/视图代码；不对外提供初始化 CLI；不直接读写 GUI 状态；不依赖浏览器 |
| Part 2 | **HEK Desktop（桌面端）** | Windows/macOS 桌面应用：**唯一初始化入口（接入/升级向导）**、项目/仓库管理、门禁目录浏览与配置、门禁执行与报告、联邦视图、变更治理视图、环境诊断、交接提示 | 不实现门禁判定逻辑；不绕过 Core 直接写项目文件；不复制生命周期规则 |

**核心原则（继承现有红线）**

1. **Core 是唯一事实与唯一写入者**：Desktop 所有写操作必须经 Core 的 `Plan → Confirm → Apply → Receipt` 流程，Desktop 只负责展示与确认。
2. **Desktop 是纯展示/交互层**：门禁可用性、参数校验、默认值、适用栈判断全部来自 Core 的 `gates.catalog` 与 schema。
3. **不再交付 HTML 工作台**：现有 `bin/workbench/`（`index.html`、`app.js`、`style.css`、浏览器 server）、`bin/ui.js` 及 `hek ui`/`hek ui serve` 全部移除，由桌面端替代。
4. **保持现有安装布局与安全不变量**：`.hek/` 归属、`openspec/` 根位置、计划快照、锁、回滚、受保护控制面、证据与回执语义继续成立。
5. **可扩展门禁**：新增语言/框架只增加门禁包与目录条目，不改 Core 内核。
6. **初始化唯一入口为 GUI（v2 新增）**：删除 `hek init` 及所有 CLI 初始化入口；初始化/升级只能通过桌面端向导发起。Core 的 `onboarding.*` 仅作为 Desktop 调用的内部 API 存在，不暴露为用户 CLI 命令。

### 15.2 桌面端技术选型（已定）

**选定：PySide6 / Qt（Qt Widgets，原生窗口控件）。**

- 与 Python Core 同语言栈，便于共用契约/校验代码与打包；不引入额外 .NET/Kotlin/JVM 工具链。
- 不包含 HTML/CSS/JS 页面与 WebView。
- 使用 PyInstaller / py2app（或 Qt 官方打包工具）生成 Windows 安装器与 macOS `.app/.dmg`，签名与可选公证。
- **已舍弃的方案**：Tauri / Electron（仍使用 HTML/WebView，违背“舍弃 HTML”）；Avalonia（.NET）、Compose Multiplatform（Kotlin）（引入额外运行时与跨语言 IPC，无必要）。
- Desktop 不直接读写项目文件；通过 stdio JSON-RPC 调用 Core（见 §17.2）。

### 15.3 初始化入口约束（v2 新增：删除 `hek init`，全部走 GUI）

**硬约束**：重构后不再存在用户可执行的 `hek init`；目标仓库的首次初始化、升级、多仓初始化、身份草稿与工作区根路由生成，全部由桌面 GUI 的初始化向导发起。

#### 15.3.1 删除/收缩的 CLI 入口

| 入口 | 处理 | 说明 |
| --- | --- | --- |
| `hek init` 命令及全部选项（`--project-root`、`--all`、`--tier`、`--agent`、`--open`/`--no-open`、`--direct`、`--prompt`、`--unit-id`/`--workspace-id`/`--unit-kind`/`--repo-url`、`--plan-id`、`--git-add`、`--force`、`--yes`/`--apply`、`--plan`、`--no-check`、`--json` 等） | **删除** | 不再是公开命令；选项语义迁入 GUI 向导表单与 `onboarding.*` API |
| `hek plan`（初始化只读计划） | **删除** | 计划仅作为 GUI 向导中的预览步骤（以及内部 API 返回） |
| CLI 交互式初始化 TUI（仓库多选、Tier/Agent 选择、`git add` 勾选、箭头选择器） | **删除** | 交互全部由桌面 GUI 承担 |
| `hek init` 的 Agent 驱动接入（`--agent <id> --open`、生成提示词后拉起 CLI Agent、退出后重新 check） | **删除 CLI 形态** | GUI 向导内完成 Agent 选择、提示词展示/复制、可选拉起 Agent 与结果刷新（`handoff` 内容由 GUI 生成） |
| `hek ui` / `hek ui init-plan` / `hek ui init-apply` / `hek ui serve` | **全部删除** | 不再保留 HTML/浏览器工作台与 `hek ui` 公共接口；Desktop 通过内部 JSON-RPC 调用 Core |
| `hek handoff` / `hek agents` | **删除 CLI 命令** | Agent 状态、交接提示词并入 Desktop 初始化/环境视图；内部能力通过 `onboarding.handoff`/`environment.*` 提供 |
| `scripts/onboard.py --plan/--apply/--check` 直接 CLI 用法 | **内部化** | 保留为 Core 引擎实现（被 API 调用与测试使用），不再作为文档化/支持的用户入口 |
| `scripts/init.sh` | **删除** | 旧入口无保留价值 |
| `npx ... hek init` 文档与安装说明 | **删除/重写** | 改为“安装 HEK Desktop → 打开 GUI → 初始化项目” |
| 非初始化命令 `hek check` / `hek doctor` / `hek repair` / `hek uninstall` / `hek gates` / `hek workspace` | **保留 CLI** | 供 Agent、CI 与脚本使用；与 GUI 共用 Core 引擎与 API，不提供初始化命令 |
| `scripts/onboard.py` 的 TTY/交互分支、`--direct`/`--open` 等 CLI 专用编排 | **移除** | 引擎不依赖 TTY；多仓与身份编排迁入 Core，由 Desktop 表单驱动 |

#### 15.3.2 新的初始化入口与启动方式

```text
安装 HEK Desktop（Windows 安装器 / macOS dmg）
  → 启动桌面应用
  → 选择目标：单个 Git 仓库 / 多仓库工作区（勾选直属子仓库）/ 外部仓库路径
  → 向导自动探测：Git 根、是否已安装 HEK、已装版本、内容漂移、项目栈（backend/frontend + 语言）
  → 配置：Tier（1 轻量 / 2 完整）、Agent、门禁选择（按栈推荐 + 可调整）、多仓 identity 映射、是否 git add 新建根入口
  → 预览计划：逐项动作（create/sync/preserve/move/remove/...）、阻断项、警告、手工迁移项、变化 diff
  → 用户确认 → 应用（校验 plan_id、加锁、失败回滚）
  → 自动检查（含占位符/门禁配置/Kit 身份）→ 展示结果与回执
  → 待填占位符/手工项：GUI 引导填写或打开/交接 Agent 继续
```

- **工具安装 ≠ 项目初始化**：HEK Desktop 通过 Windows 安装器 / macOS dmg 分发；“初始化”仅指把 HEK 控制面接入目标仓库，只能在 GUI 中进行。
- **随应用内置运行时**：安装包内置 PySide6/Qt 桌面运行时、HEK Core（引擎/脚本/模板/门禁目录）、Python 运行时；安装器仅注册非初始化 **Python `hek` CLI** 到 PATH（无 node/npm/npx）。**OpenSpec 保留 Node CLI 调用**：Node ≥ 20.19 与 OpenSpec 1.12.0 为外部前置，由 GUI 前置条件页检测、Python Core 管控调用（隔离 HOME、UTF-8、超时、取消）；缺失时阻断依赖 OpenSpec 的操作并给出安装指引，不静默安装。系统 Git 与门禁所需语言工具链同样由前置条件页检测并引导。
- **多仓初始化**：GUI 提供仓库复选列表（显示已安装版本）、逐仓 `unit_id`/`unit_kind`/`repo_url` 表单、共享 `workspace_id`、工作区根路由预览与覆盖确认（等价原 `--all`/逐仓映射能力的 GUI 化）。
- **自动化/无人值守**：不提供 `hek init --yes`、无头初始化 CLI 或公开自动化接口；初始化能力仅经 Desktop 会话通道调用。CI 仅用于非初始化命令（如 `hek check`、`hek gates run`）。
- **已有安装升级**：已用旧版 `hek init` 初始化的项目保持兼容，在新 Desktop GUI 中“打开项目 → 升级/修复”，无需重新初始化。
- **Agent 参与**：初始化仍遵循现有安全模型（只读计划 → 用户确认 → 应用 → 检查），只是触发和确认界面改为 GUI；GUI 可展示可复制的交接提示词（用户显式确认后可拉起所选 Agent），结果按回执刷新。

## 16. 项目结构

### 16.1 新工程 Monorepo 结构

```text
hek/
├─ core/                              # Part 1：HEK 本体（Python 包 + 资产 + CLI/API）
│  ├─ pyproject.toml
│  ├─ src/hek/
│  │  ├─ contracts/                   # JSON Schema / 版本登记 / 校验入口
│  │  │  ├─ schemas/                  # plan, receipt, diagnostic, identity, governance, evidence, gate-config, gate-report ...
│  │  │  └─ validate.py
│  │  ├─ kernel/                      # 无 UI、纯领域基础
│  │  │  ├─ paths.py                  # 项目根定位、归一化、包含性、符号链接/reparse 检测
│  │  │  ├─ git.py                    # git top-level / superproject / tracked 事实
│  │  │  ├─ versioning.py             # SemVer、版本关系、Kit 内容指纹
│  │  │  ├─ diagnostics.py            # Diagnostic / Result / 错误码
│  │  │  ├─ operation.py              # Plan / Apply / Receipt、plan_id、锁、回滚
│  │  │  └─ process.py                # CommandRunner、解释器/shell 解析（跨平台）
│  │  ├─ engine/                      # 用例编排
│  │  │  ├─ onboarding/               # detect、plan、apply、check、uninstall、relayout（仅内部 API，由 Desktop 调用）
│  │  │  ├─ repair/                   # probes、findings、repairs
│  │  │  ├─ lifecycle/                # phases、design、approval、execution、review、sync、archive、production
│  │  │  ├─ context/                  # ai.json / AI.md、resolve、impact、cache
│  │  │  ├─ lessons/                  # failure events、candidates、retrieval、preflight
│  │  │  ├─ federation/               # identity、projection、contracts、compat、guard、routing、status
│  │  │  └─ gates/                    # 门禁引擎（见 §18）
│  │  │     ├─ catalog.py             # 门禁目录加载/过滤/校验
│  │  │     ├─ resolver.py            # 根据项目栈+配置解析有效门禁
│  │  │     ├─ runner.py              # 执行、聚合、报告
│  │  │     ├─ config.py              # gates.yaml 读写/迁移/漂移
│  │  │     └─ protection.py          # 受保护门禁变更审批
│  │  ├─ adapters/
│  │  │  ├─ assets/                   # 模板渲染、资源清单、安装映射、指纹
│  │  │  ├─ openspec/                 # OpenSpec CLI 适配
│  │  │  ├─ agents/                   # Agent 注册表、Skill 路径、交接提示词
│  │  │  └─ storage/                  # 文件系统、状态目录
│  │  ├─ api/                         # 供 Desktop 调用的稳定协议层（JSON-RPC / stdio）
│  │  │  └─ onboarding 操作仅在本层暴露，不对应公开 CLI 命令
│  │  ├─ cli/                         # Python Core CLI（仅非初始化命令：check/doctor/repair/uninstall/gates/workspace；无 Node/npm）
│  │  └─ __main__.py
│  ├─ assets/                         # 安装/分发资源（单一来源）
│  │  ├─ core/                        # 方法论文档（中英文）
│  │  ├─ templates/                   # 根入口、policy/profile、workflow 证据、OpenSpec schema、hooks、production
│  │  ├─ gates/                       # 门禁包目录（见 §16.3）
│  │  ├─ migrations/                  # 发布迁移清单
│  │  └─ manifest/                    # 资产清单（归属、Tier、目标映射、摘要）
│  └─ tests/
│     ├─ unit/ contract/ fixtures/ e2e/
├─ desktop/                           # Part 2：桌面 GUI（Win/macOS，PySide6 / Qt Widgets）
│  ├─ src/hek_desktop/
│  │  ├─ app.py                       # 启动、Core 子进程生命周期、单实例、托管运行时定位
│  │  ├─ api_client.py                # 与 Core 的 JSON-RPC 客户端、进度/取消
│  │  ├─ state/                       # 应用状态存储、项目/操作/门禁状态
│  │  ├─ views/                       # 初始化向导（唯一初始化入口）、项目、门禁配置、门禁运行、联邦、变更治理、环境
│  │  ├─ components/                  # 列表、表格、计划 diff、诊断卡片、表单
│  │  ├─ i18n/                        # 中英文文案
│  │  └─ theme/
│  ├─ tests/                          # 视图模型/交互测试、桌面 e2e
│  └─ packaging/
│     ├─ runtime/                     # 内置 Python、Core 资产与版本清单（Node/OpenSpec 为外部前置）
│     ├─ windows/                     # 安装器、签名、快捷方式、PATH shim（hek CLI）
│     └─ macos/                       # .app/dmg、签名、公证、PATH shim
├─ runtime/                           # Python 打包与运行时构建脚本（Node/OpenSpec 外部前置检测）
├─ docs/
└─ ci/
```

### 16.2 目标项目安装布局（保持兼容 + 门禁新增）

```text
<target-repo>/
├─ CLAUDE.md / AGENTS.md / GEMINI.md           # 根入口（按 Agent 选择）
├─ openspec/
│  ├─ config.yaml
│  ├─ schemas/harness-engineering/
│  ├─ changes/<change-id>/                     # governance + 各阶段证据
│  └─ specs/
├─ .hek/
│  ├─ VERSION
│  ├─ kit/                                     # Kit 自有、整体同步
│  │  ├─ core/ scripts/ change-templates/ gates/ ...   # gates/ 为门禁目录与内置门禁包
│  │  └─ ...
│  ├─ fitness/                                 # 受保护控制面：执行器与已安装规则
│  │  ├─ scripts/fitness.py                    # 兼容入口：读有效门禁并执行（或委托 kit 引擎）
│  │  ├─ rules/<gate-id>.md                    # 每个启用门禁的人类可读规则（由配置生成）
│  │  └─ verification-ledger.md
│  ├─ project/                                 # 项目事实，永不覆盖
│  │  ├─ agent-policy.yaml
│  │  ├─ profile.yaml
│  │  ├─ identity.yaml
│  │  ├─ gates.yaml                            # 【新增】项目门禁选择与参数
│  │  └─ production/
│  └─ context/                                 # ai.json + AI.md
│  └─ state/                                   # 回执、kit-identity、gate-reports、lessons、waivers、缓存
```

### 16.3 门禁包目录结构

```text
core/assets/gates/
├─ catalog.yaml                              # 可选聚合索引；或由各包 manifest 扫描生成
├─ backend/
│  ├─ java/
│  │  ├─ architecture-boundary/
│  │  │  ├─ manifest.yaml                    # 门禁元数据、参数 schema、适用路径、依赖工具
│  │  │  ├─ rule.md                          # 人类可读规则说明（安装后渲染到 .hek/fitness/rules/）
│  │  │  ├─ check.py                         # 内置检查实现（或命令声明）
│  │  │  └─ test_check.py                    # 门禁自测（Kit 开发/契约测试）
│  │  ├─ ddd-compliance/ ...
│  │  └─ ...
│  ├─ python/ ...
│  └─ _shared/                               # 后端通用门禁（可按栈覆盖实现）
├─ frontend/
│  ├─ vue/ ...
│  ├─ react/ ...
│  └─ _shared/
├─ common/                                   # 领域无关门禁（SDD、上下文、安全、调试日志等）
└─ _template/                                # 新语言/框架门禁包脚手架（扩展用）
```

## 17. 系统拓扑与进程模型

### 17.1 逻辑拓扑

```mermaid
flowchart LR
    subgraph Desktop["Part 2 · HEK Desktop (Windows / macOS)"]
        UI[原生桌面窗口<br/>初始化向导（唯一初始化入口）<br/>项目 / 门禁 / 联邦 / 变更 / 环境]
        STATE[桌面状态与视图模型]
        CLIENT[Core API Client<br/>请求 · 进度 · 取消]
        UI --> STATE --> CLIENT
    end

    subgraph Core["Part 1 · HEK Core 本体"]
        API[API 门面<br/>JSON-RPC over stdio]
        ENG[Engine<br/>onboarding · repair · lifecycle · context<br/>federation · lessons · gates]
        KERNEL[Kernel<br/>路径 · Git · 版本 · Plan/Apply · 诊断 · 进程]
        ADAPTERS[Adapters<br/>assets · openspec · agents · storage]
        CLI[CLI · hek 命令<br/>仅非初始化命令：check/repair/gates/workspace/...]
        API --> ENG
        CLI --> ENG
        ENG --> KERNEL
        ENG --> ADAPTERS
    end

    subgraph Project["目标仓库"]
        HEK[.hek/<br/>kit · project/gates.yaml · fitness · state]
        OS[openspec/<br/>changes · specs · evidence]
        GIT[(Git 仓库)]
    end

    subgraph External["外部工具"]
        OPENSPEC[OpenSpec Node CLI（GUI 检测，Python 管控）]
        TOOLS[目标项目工具链<br/>Java · Python · Vue/React 构建工具等]
        AGENTS[AI Agent CLI]
    end

    CLIENT <-->|"JSON-RPC over stdio（无 HTTP/HTML）"| API
    ADAPTERS --> HEK
    ADAPTERS --> OS
    KERNEL --> GIT
    ADAPTERS --> OPENSPEC
    ENG -->|CommandRunner| TOOLS
    ADAPTERS --> AGENTS
```

### 17.2 进程模型

- Desktop 启动时拉起一个 **Core 子进程**（`hek api --stdio`），经 **stdio 上的换行分隔 JSON-RPC** 通信；退出时关闭。不监听端口、不使用 HTTP/HTML，天然避免 CSRF 与端口暴露。
- Core 内部保留现有操作锁（每仓库一把），Desktop 只允许同一仓库一个写操作；读请求可并发。
- CLI 与 Desktop 共用同一 `api` 门面，CLI 是本地直接调用/薄封装，保证非初始化行为一致。
- **初始化能力只注册到 Desktop 通道**：`onboarding.detect/plan/apply/check/handoff` 在 API 中标记为 desktop capability；CLI 不提供对应命令（无 `hek init` / `hek plan` / `hek ui`）。
- 取消：JSON-RPC 支持 `cancel(request_id)`，Desktop 批量操作可“停止后续任务”。
- 安装器注册的非初始化 `hek` CLI 是 **Python Core CLI**（由内置 Python 运行），不提供 Node/npm/npx 入口；OpenSpec 作为第三方受管组件由 Core 内部承载与调用，不向用户暴露 Node 命令。

### 17.3 兼容的外部入口

- **仅保留非初始化 CLI**：`hek check`、`hek doctor`、`hek repair`、`hek uninstall`、`hek gates`、`hek workspace`。由桌面安装器注册到 PATH 的 **Python Core CLI** 提供，供 Agent/CI/脚本使用；不承载初始化命令，**不提供 npm/npx/Node 启动器**。
- **移除 `hek ui` 与 `hek ui serve`**：不再提供 HTML 浏览器工作台和面向浏览器的 JSON CLI；Desktop 使用内部 JSON-RPC，2.0 删除 `bin/ui.js`、`bin/workbench/**`；**HEK 所有入口不再有 Node 命令**。
- **移除 `hek handoff` / `hek agents`**：Agent 状态与交接提示词由 Desktop 展示（内部 API `environment.*`、`onboarding.handoff`）。
- 初始化/升级/迁移/多仓向导仅 Desktop 提供。

## 18. 门禁体系重构

### 18.1 分类维度（v7：通用 / 前端 / 后端三类）

1. **一级：门禁大类（group）**：
   - `common`（**通用门禁**）：与语言/框架无关，适用于所有已接入项目（如 SDD 质量、上下文文档/预算、agent policy、Fitness 保护、契约 pin、需求治理、通用密钥扫描等）；GUI 中固定作为“通用门禁”分组展示与配置。
   - `frontend`（**前端门禁**）：适用于前端项目；
   - `backend`（**后端门禁**）：适用于后端项目。
   - 一个项目可同时拥有前端与后端（全栈），两类门禁分别按栈启用；通用门禁始终可用。
2. **二级：语言/框架（stack）**：
   - 后端：`java`、`python`，预留 `go`、`rust`、`kotlin`、`dotnet`、`php` 等；
   - 前端：`vue`、`react`，预留 `angular`、`svelte`、`flutter`、`swiftui` 等；
   - 通用门禁可不绑定 stack，或声明其支持的全部 stacks。
3. **三级：门禁类别（category）**：`build`、`typecheck`、`lint`、`format`、`test`、`coverage`、`architecture`、`ddd`、`security`、`documentation`、`sql-db`、`api-contract`、`accessibility`、`i18n`、`performance`、`debug-log`、`requirement`、`context`、`fitness-protection`、`custom`。
4. **四级：具体门禁（gate）**：每个门禁有稳定 ID：`common.<name>`、`frontend.<stack>.<name>`、`backend.<stack>.<name>`（如 `backend.java.architecture-boundary`、`frontend.vue.three-state`、`common.sdd-quality`）。
5. **执行维度**：`tier`（`fast` / `normal` / `deep`）、`stage`（`review` / `sync`）、`hard_gate`（阻断/仅报告）。

### 18.2 门禁元数据（manifest）草案

```yaml
id: backend.java.architecture-boundary       # <domain>.<stack>.<name>
version: 1
title: Java 架构边界检查
description: 校验分层依赖方向，禁止 domain 依赖 infrastructure/web
domain: backend
stacks: [java]
category: architecture
status: stable                              # stable | experimental | deprecated
tier_default: normal
stages: [review]                            # review | sync
hard_gate_default: true
configurable: true
parameters:
  - name: forbidden_imports
    type: list<string>
    default: []
  - name: max_file_lines
    type: integer
    default: 0                              # 0 表示不检查
path_scope: ["**/*.java", "**/*.xml"]
runtime:
  type: builtin                             # builtin | command
  entry: check_architecture_boundary.py     # 相对门禁包目录
  timeout: 300
tool_requirements: []                       # 如 jdk17、mvn、gradle、node、ruff、pytest
depends_on: []                              # 其他门禁 id（如 test 依赖 build）
conflicts: []
presets: [standard, regulated]              # 默认启用的 profile 集合
```

### 18.3 项目门禁配置 `gates.yaml` 草案

```yaml
schema_version: 1
# 项目声明的域/栈；缺省时由 Core 按仓库事实自动探测
# 通用门禁（common.*）自动对所有项目可用；此处声明前端/后端栈（全栈可同时声明两段）
domains:
  backend: {stack: java}
  frontend: {stack: vue}
# 自动探测结果与用户手动选择的冲突需显式确认
auto_detect: true

# 预设基线：light / standard / regulated / experimental（映射到 profile）
preset: standard

gates:
  backend.java.architecture-boundary:
    enabled: true
    tier: normal
    hard_gate: true
    params: {}
  backend.java.test-coverage:
    enabled: true
    tier: normal
    hard_gate: false
    params: { minimum_percent: 80 }
  frontend.vue.accessibility:
    enabled: false
    reason: "阶段一先关闭，待组件库整改后开启"
    approval:                          # 禁用默认硬门禁/高风险门禁需审批绑定
      actor: alice
      source: pull-request
      approval_id: PR-123
      digest: "sha256:..."

custom_gates: []                       # 项目自定义门禁（命令/脚本），受 Fitness 保护策略约束
```

### 18.4 门禁解析与执行规则

1. **探测**：Core 根据仓库文件事实（`pom.xml`/`build.gradle` → java，`pyproject.toml`/`requirements.txt` → python，`package.json` + 依赖/文件 → vue/react）给出候选栈与置信依据，Desktop 展示并允许确认/覆盖。
2. **目录加载**：读取 `.hek/kit/gates/**/manifest.yaml`，校验 manifest schema；未知/损坏门禁 fail-closed。
3. **过滤**：按项目声明的 domain/stack 选择适用门禁；通用门禁（`common.*`）始终加入；前端/后端门禁按栈选择。
4. **配置合并**：`preset/profile default` → `manifest defaults` → `.hek/project/gates.yaml` 覆盖；校验参数类型与范围。
5. **保护校验**：
   - 门禁实现文件（`.hek/fitness/**`、`.hek/kit/gates/**`）仍受 `check_fitness_protection` 保护；
   - `gates.yaml` 的任何变更都经 `gates.plan → 用户确认 → gates.apply` 并写回执；禁用默认硬门禁、将 `hard_gate` 从 true 改 false、放宽阈值/参数等高风险配置，额外要求摘要绑定的审批（写入 `gates.yaml` 的 `approval` 或独立审批记录），未带审批则计划 blocked。
6. **物化**：`gates apply` 生成/更新 `.hek/fitness/rules/<gate-id>.md` 与内部有效门禁清单（`.hek/state/gates-effective.json`），写回执。
7. **执行**：`gates run --stage <review|sync> --tier <fast|normal|deep> [--change <id>]`：
   - 解析有效门禁 → 按依赖拓扑排序 → 逐项执行（超时、退出码、输出模式）→ 汇总；
   - 硬门禁失败 ⇒ 总体 `blocked`（退出码 `2`）；软门禁失败 ⇒ `passed_with_warnings`，写入报告；
   - 报告 `.hek/state/gates-<stage>-<timestamp>.json` 或 `openspec/changes/<id>/evidence/gates-<stage>.json`，供 `check_phase` 校验。
8. **漂移**：若项目 `gates.yaml`、Kit 门禁目录版本、已安装规则摘要不一致 ⇒ `gates.status` 报 `drift`，GUI 高亮并要求重新 plan/apply。
9. **首版门禁与预设（已定）**：完整纳入 §18.5 通用/前端/后端门禁清单；默认启用项与阈值由 `presets/standard.yaml` 提供（阈值均可配置，如覆盖率 ≥80%、Java 方法参数 ≤4、Vue/React 组件 ≤300 行 / props ≤8、bundle budget JS gzip ≤512KB，最终以预设文件为准）；高风险修改经 GUI 审批中心生成摘要绑定审批记录。

```mermaid
flowchart TD
    A["gates.run(stage, tier, change?)"] --> B["读取 profile + 探测/声明 domain 与 stack"]
    B --> C["加载门禁 manifest：通用 common / 前端 frontend / 后端 backend"]
    C --> D["读取 .hek/project/gates.yaml 合并默认与覆盖"]
    D --> E{"配置合法？<br/>参数/未知门禁/高风险审批"}
    E -->|否| F["blocked(2)：诊断 + 修复建议"]
    E -->|是| G["按 stack/stage/tier 过滤 + 依赖拓扑排序"]
    G --> H["逐门禁执行：builtin / command；超时与 pattern"]
    H --> I{"硬门禁失败 / 超时 / 错误？"}
    I -->|是| J["汇总 blocked(2) + 报告"]
    I -->|否| K{"软门禁失败？"}
    K -->|是| L["passed_with_warnings(0) + 报告"]
    K -->|否| M["passed(0) + 报告"]
```

### 18.5 门禁矩阵（初版详细清单）

> 说明：首版**完整纳入以下通用/前端/后端全部门禁**（用户已确认）；标 `*` 为现有模板已有或直接对应者。默认值由 `presets/standard.yaml` 提供（默认阈值可配置，实际以该预设文件为准）；所有门禁均支持 `enabled`、`tier`、`hard_gate`、`params` 配置（除非 manifest 标记 `configurable: false`）。旧 `.hek/fitness` 在 2.0 升级时一次性迁移替换，不保留旧执行器或双跑（§27.2 P0-4/P0-8）。

#### 18.5.1 后端 · Java

| 门禁 ID | 类别 | 默认 tier | 默认硬门禁 | 检查内容 / 参数 |
| --- | --- | --- | --- | --- |
| `backend.java.compile-build` | build | fast | 是 | Maven/Gradle 编译；参数：构建命令、JDK 版本 |
| `backend.java.unit-test` | test | normal | 是 | 项目测试命令；参数：命令、失败阈值 |
| `backend.java.architecture-boundary` * | architecture | normal | 是 | 包/模块依赖方向、禁止分层越界；参数：禁止依赖映射、最大文件行数 |
| `backend.java.ddd-compliance` * | ddd | normal | 是/可配 | 领域纯度、值对象/实体/聚合约束、依赖倒置；参数：规则子项 |
| `backend.java.java-documentation` * | documentation | normal | 否 | Java 类/方法文档契约；参数：强制范围 |
| `backend.java.impl-size` * | architecture | fast | 否 | 类/方法长度阈值；参数：方法行数、类行数 |
| `backend.java.parameter-limit` * | architecture | fast | 是 | 方法参数个数上限；参数：`max_params`（默认 4） |
| `backend.java.magic-values` * | lint | normal | 是 | 魔法值检测与豁免清单；参数：允许常量、忽略路径 |
| `backend.java.manual-object-mapping` * | architecture | normal | 是 | 禁止手工逐字段对象映射，要求 MapStruct/转换器；参数：映射方法模式 |
| `backend.java.mapper-inline-sql` * | sql-db | normal | 是 | Mapper 内联 SQL 检查；参数：路径范围 |
| `backend.java.mapper-xml-parity` * | sql-db | normal | 是 | Mapper 接口与 XML 一致性；参数：配对目录 |
| `backend.java.permission-management` * | security | normal | 是 | Controller 访问控制注解/权限声明覆盖；参数：注解类型 |
| `backend.java.security-baseline` * | security | normal | 是 | 密钥硬编码、危险 API、基础 SAST；参数：忽略规则 |
| `backend.java.sql-updates` * | sql-db | normal | 是 | 更新语句/迁移脚本规范；参数：SQL 目录前缀 |
| `backend.java.test-coverage` * | coverage | normal | 否 | 行覆盖阈值；参数：`minimum_percent`、排除包 |
| `backend.java.debug-log-cleanup` * | debug-log | fast | 是 | 残留 `System.out/err`、`printStackTrace`；参数：允许的框架 logger |
| `backend.java.requirement-governance` * | requirement | normal | 是 | 需求治理证据/规则检查；参数：规则子项 |
| `backend.java.api-contract` | api-contract | deep | 是 | OpenAPI/接口契约与实现一致性、消费者兼容；参数：契约路径、schema |
| `backend.java.db-migration-safety` | sql-db | deep | 是 | 迁移可回滚/幂等/备份演练；参数：迁移目录、演练命令 |
| `backend.java.concurrency-check` | performance | deep | 否 | 事务边界/锁/并发风险启发式；参数：规则集 |

#### 18.5.2 后端 · Python

| 门禁 ID | 类别 | 默认 tier | 默认硬门禁 | 检查内容 / 参数 |
| --- | --- | --- | --- | --- |
| `backend.python.syntax-compile` | build | fast | 是 | `compileall` 或等价语法检查 |
| `backend.python.lint-format` | lint | fast | 是 | Ruff/Flake8/Black 检查；参数：工具、规则集、是否要求 format |
| `backend.python.typecheck` | typecheck | normal | 否 | mypy/pyright；参数：严格度、排除路径 |
| `backend.python.unit-test` | test | normal | 是 | pytest；参数：命令、标记、并行 |
| `backend.python.test-coverage` | coverage | normal | 否 | pytest-cov；参数：`minimum_percent`、排除 |
| `backend.python.architecture-boundary` | architecture | normal | 是 | 分层包/导入方向（import-linter 或内置 AST 规则）；参数：层定义、禁止依赖 |
| `backend.python.magic-values` | lint | normal | 否 | 魔法值/硬编码常量；参数：允许值、路径 |
| `backend.python.debug-log-cleanup` | debug-log | fast | 是 | 残留 `print()`、`breakpoint()`、`pdb`；参数：允许框架 logger |
| `backend.python.security-baseline` | security | normal | 是 | bandit 规则、依赖漏洞（pip-audit）；参数：忽略项、是否审计依赖 |
| `backend.python.api-contract` | api-contract | deep | 是 | FastAPI/Flask 等 OpenAPI 与契约/snapshot 对齐 |
| `backend.python.db-migration-safety` | sql-db | deep | 是 | Alembic/Django 等迁移升级/回滚演练；参数：迁移命令 |
| `backend.python.dependency-lock` | build | fast | 是 | 锁文件与依赖声明一致（pyproject/requirements/uv.lock/poetry.lock） |
| `backend.python.packaging` | build | normal | 否 | 构建 wheel/sdist 成功；参数：构建命令 |
| `backend.python.documentation` | documentation | normal | 否 | 公共 API docstring/文档覆盖；参数：强制范围 |

#### 18.5.3 前端 · Vue

| 门禁 ID | 类别 | 默认 tier | 默认硬门禁 | 检查内容 / 参数 |
| --- | --- | --- | --- | --- |
| `frontend.vue.typecheck` | typecheck | fast | 是 | `vue-tsc --noEmit`；参数：tsconfig、严格度 |
| `frontend.vue.build` | build | normal | 是 | Vite/Webpack 构建；参数：构建命令、环境 |
| `frontend.vue.lint` | lint | fast | 是 | ESLint（含 vue 规则）；参数：规则集、自动修复开关 |
| `frontend.vue.format` | format | fast | 否 | Prettier/格式检查 |
| `frontend.vue.unit-test` | test | normal | 是 | Vitest/Jest + Vue Test Utils；参数：命令 |
| `frontend.vue.layer-discipline` | architecture | normal | 是 | `views/components/api/store/utils` 分层与导入方向；参数：层定义、禁止跨层 |
| `frontend.vue.component-size` | architecture | normal | 否 | 单文件组件行数/模板/样式上限；参数：`max_lines`、`max_props` |
| `frontend.vue.controlled-components` | architecture | normal | 否 | `v-model`/props/emit 受控规则与命名；参数：规则子项 |
| `frontend.vue.three-state` | ux | normal | 是 | 页面/组件 loading / empty / error 三态覆盖；参数：检查范围 |
| `frontend.vue.accessibility` | accessibility | normal | 否 | a11y 静态检查/axe；参数：标准级别、排除 |
| `frontend.vue.api-contract` | api-contract | deep | 是 | API 类型与 OpenAPI/schema 对齐；参数：schema 路径 |
| `frontend.vue.route-check` | architecture | normal | 是 | 路由声明、权限与页面注册一致性；参数：路由目录、权限字段 |
| `frontend.vue.i18n-check` | i18n | normal | 否 | 文案 key 缺失/未使用/硬编码文案；参数：语言目录 |
| `frontend.vue.bundle-budget` | performance | deep | 否 | 产物体积预算；参数：JS/CSS/单 chunk 上限 |
| `frontend.vue.debug-log-cleanup` | debug-log | fast | 是 | 残留 `console.log/debugger`；参数：允许的 logger |
| `frontend.vue.security-baseline` | security | normal | 是 | `v-html` 风险、密钥硬编码、危险依赖；参数：忽略项 |

#### 18.5.4 前端 · React

| 门禁 ID | 类别 | 默认 tier | 默认硬门禁 | 检查内容 / 参数 |
| --- | --- | --- | --- | --- |
| `frontend.react.typecheck` | typecheck | fast | 是 | `tsc --noEmit`；参数：tsconfig、严格度 |
| `frontend.react.build` | build | normal | 是 | Vite/Webpack/Next build；参数：构建命令 |
| `frontend.react.lint` | lint | fast | 是 | ESLint（含 `react-hooks`、`jsx-a11y`）；参数：规则集 |
| `frontend.react.format` | format | fast | 否 | Prettier/格式检查 |
| `frontend.react.unit-test` | test | normal | 是 | Vitest/Jest + React Testing Library；参数：命令 |
| `frontend.react.layer-discipline` | architecture | normal | 是 | `pages/components/hooks/api/store` 分层与导入方向；参数：层定义 |
| `frontend.react.component-size` | architecture | normal | 否 | 组件行数/props 上限；参数：`max_lines`、`max_props` |
| `frontend.react.hooks-rules` | architecture | fast | 是 | Hooks 调用规则、依赖数组（`exhaustive-deps`）；参数：严格度 |
| `frontend.react.state-patterns` | architecture | normal | 否 | 受控/非受控、列表 `key`、effect 清理、状态归属；参数：规则子项 |
| `frontend.react.three-state` | ux | normal | 是 | loading / empty / error 三态覆盖；参数：检查范围 |
| `frontend.react.accessibility` | accessibility | normal | 否 | jsx-a11y/axe；参数：标准级别、排除 |
| `frontend.react.api-contract` | api-contract | deep | 是 | API 类型与 OpenAPI/schema 对齐；参数：schema 路径 |
| `frontend.react.route-check` | architecture | normal | 是 | 路由声明、权限与页面注册一致性；参数：路由目录 |
| `frontend.react.i18n-check` | i18n | normal | 否 | key 缺失/未使用/硬编码文案 |
| `frontend.react.bundle-budget` | performance | deep | 否 | 产物体积预算 |
| `frontend.react.debug-log-cleanup` | debug-log | fast | 是 | 残留 `console.log/debugger`；参数：允许 logger |
| `frontend.react.security-baseline` | security | normal | 是 | `dangerouslySetInnerHTML` 风险、密钥、危险依赖 |
| `frontend.react.ssr-hydration` | architecture | deep | 否 | SSR/水合一致性启发式检查（仅 SSR 项目适用） |

#### 18.5.5 通用门禁（common，适用所有项目）

| 门禁 ID | 类别 | 默认 tier | 默认硬门禁 | 说明 |
| --- | --- | --- | --- | --- |
| `common.sdd-quality` * | requirement | fast | 是 | OpenSpec 工作区/config/change 结构、sync 语义（按栈无关方式实现） |
| `common.context-docs` * | context | fast | 是 | `ai.json`/`AI.md` 合法性与预算 |
| `common.agent-policy` * | context | fast | 是 | `agent-policy.yaml` 合法、路径不越仓 |
| `common.fitness-protection` * | fitness-protection | fast | 是 | `.hek/fitness/**` 变更审批检查 |
| `common.contract-pin` * | api-contract | normal | 是 | 联邦消费契约版本/snapshot 一致性（按项目存在 identity 时启用） |
| `common.context-budget` * | context | normal | 是 | 单任务 `input_bytes ≤ 262144` |
| `common.secrets-scan` | security | normal | 是 | 通用密钥/凭证扫描（可被栈级 security 门禁复用） |
| `common.requirement-governance` | requirement | normal | 是 | 变更需求反思/审批/证据完整性（可与 lifecycle 门禁衔接） |

#### 18.5.6 预留语言 / 框架扩展

扩展无需改 Core：新增 `core/assets/gates/<domain>/<stack>/<gate-id>/` 包（`manifest.yaml` + `rule.md` + 实现/命令 + 自测），目录扫描自动发现；GUI 的门禁目录按 domain → stack → category 自动呈现。

首批预留（仅登记方向，不在本次实现）：
- 后端：`go`、`rust`、`kotlin`、`dotnet`、`php`、`ruby`；
- 前端/客户端：`angular`、`svelte`、`flutter`、`swiftui`、`jetpack-compose`；
- `_template/` 提供新门禁包脚手架、manifest 校验、契约测试模板。

### 18.6 CLI / API 命令（门禁域）

```text
hek gates catalog [--domain backend|frontend] [--stack java|python|vue|react] [--category ...] [--json]
hek gates detect [--project-root <p>] [--json]           # 探测域/栈与依据
hek gates status [--project-root <p>] [--json]           # 有效配置、漂移、缺失工具
hek gates plan [--project-root <p>] [options] [--json]   # 生成配置/安装计划（含 plan_id、diff、校验）
hek gates apply [--project-root <p>] --plan-id <id> [--json]
hek gates run --stage review|sync --tier fast|normal|deep [--change <id>] [--project-root <p>] [--json]
hek gates explain <gate-id> [--json]                     # 门禁说明、默认值、参数
```

对应 GUI API（JSON-RPC 方法）：`gates.catalog`、`gates.detect`、`gates.status`、`gates.plan`、`gates.apply`、`gates.run`、`gates.explain`、`gates.watch`（进度事件）；以及既有 `projects.*`、`onboarding.*`、`repair.*`、`uninstall.*`、`lifecycle.*`、`federation.*`、`receipts.*`、`environment.*`。

**初始化相关 API（v3）**：`onboarding.detect`、`onboarding.plan`、`onboarding.apply`、`onboarding.check`、`onboarding.handoff`、`onboarding.agent-prompt` 仅通过 Desktop 通道调用，**不提供** `hek init` / `hek plan` / `hek ui init-plan` / `hek ui init-apply` 等 CLI 入口；门禁选择作为 `onboarding.plan` 的输入之一。非初始化命令 `hek gates ...` 保留，与 GUI 调用同一门禁引擎。

## 19. 流程（Flows）

### 19.1 门禁配置流程（GUI 驱动）

```mermaid
sequenceDiagram
    participant U as 用户
    participant G as Desktop GUI
    participant C as HEK Core
    participant P as 目标仓库 .hek

    U->>G: 打开项目 → 门禁配置
    G->>C: gates.detect(project)
    C-->>G: 候选 domain/stack + 依据 + 已有配置
    G->>C: gates.catalog(domain/stack)
    C-->>G: 适用门禁清单（类别/默认 tier/硬门禁/参数/依赖工具）
    U->>G: 勾选启用/禁用、调整 tier/参数
    G->>C: gates.plan(project, 选择结果)
    C-->>G: 校验结果 + 动作清单 + 风险提示 + plan_id + diff
    U->>G: 确认应用
    G->>C: gates.apply(project, plan_id)
    C->>C: 校验 plan_id/权限/是否需审批
    C->>P: 写入 .hek/project/gates.yaml、生成规则、更新有效清单
    C-->>G: 回执（逐项结果、校验、漂移状态）
    G-->>U: 展示配置结果与待处理项（缺失工具等）
```

### 19.2 门禁执行流程

```mermaid
sequenceDiagram
    participant T as 触发方 Agent/CLI/GUI
    participant C as HEK Core
    participant R as Gate Resolver
    participant E as Gate Runner
    participant X as 语言工具链

    T->>C: gates.run(stage, tier, change?)
    C->>R: 解析有效门禁（profile + gates.yaml + manifest + 自动探测）
    R-->>C: 有序门禁列表（依赖拓扑、skip 原因）
    loop 每个门禁
        C->>E: 执行（builtin / command）
        E->>X: 调用工具（按平台解析命令）
        X-->>E: 输出/退出码/耗时
        E-->>C: GateResult(passed/failed/skipped/error/timeout, 诊断/补救)
    end
    C->>C: 聚合（硬门禁失败→blocked；软失败→passed_with_warnings）
    C-->>T: 报告 JSON + 退出码（0/2）
```

### 19.3 接入/升级流程（v2：GUI 唯一初始化入口，删除 CLI `hek init`）

```mermaid
sequenceDiagram
    participant U as 用户
    participant G as Desktop GUI 初始化向导
    participant C as HEK Core onboarding
    participant A as Agent 可选
    participant P as 目标仓库

    U->>G: 启动向导，选择单仓 / 多仓工作区 / 外部仓库
    G->>C: onboarding.detect(targets)
    C-->>G: 仓库清单、状态(fresh/partial/legacy/current/relayout)、版本/漂移、探测到的栈
    U->>G: 选择 Tier、Agent、门禁配置、逐仓 identity 映射、是否 git add
    G->>C: onboarding.plan(request)
    C-->>G: 统一计划(actions/diff/blocked/warnings/手工项) + plan_id
    U->>G: 确认计划
    G->>C: onboarding.apply(plan_id)
    C->>P: 执行动作（加锁、失败回滚）
    C-->>G: 应用回执
    G->>C: onboarding.check()
    C-->>G: 检查结果（占位符/门禁/Kit 身份等）
    alt 需要 Agent 继续填写/接入
        U->>G: 查看交接提示词或拉起所选 Agent
        G->>A: 展示/打开（可选）
        A->>P: 按提示词读取事实并补全项目配置
    end
    G-->>U: 展示结果、待办项与回执；刷新项目列表
```

流程要点：

- **无 CLI 替代路径**：不存在 `hek init`、`hek plan`、`hek ui init-plan/init-apply`；桌面向导是唯一发起入口。
- **步骤与旧 init 语义等价**：状态识别、版本关系、Tier、Agent 目标、门禁选择、多仓身份映射、`plan_id` 校验、计划确认、失败回滚、安装后检查、回执全部保留，只是交互搬到 GUI。
- **门禁选择嵌入向导**：探测栈 → 推荐门禁（按预设）→ 调整启用/阈值/参数 → 与安装动作合并为一个计划预览。
- **手工项与占位符**：GUI 展示待填项并提供表单或交接提示词；检查失败时保持阻断状态，不静默放行。
- **升级/修复/卸载**：已安装项目在 GUI 中打开，走相同的计划预览→确认→应用→检查流程；修复/卸载同时保留非初始化 CLI（供 Agent/CI 使用），均调用同一 Core 引擎。

### 19.4 生命周期治理流程（保持 OpenSpec 所有权）

```text
Explore → Propose → Apply → Verify → Sync → Archive
  Explore: resolve_context + requirement_reflection + preflight_lessons + context-impact
  Propose: design.md + tasks.md + check_design + check_phase DESIGN + 开发者确认（GUI 审批中心）+ approval 绑定摘要
  Apply:   openspec-apply-change + execution-evidence + 聚焦验证
  Verify:  openspec-verify-change + gates.run --stage review + review-evidence + check_execution + check_phase REVIEW
  Sync:    快照 + openspec-sync-specs + gates.run --stage sync + sync-evidence + check_phase SYNC
  Archive: archive-evidence + 经验闭环 + 生产关闭 + check_phase ARCHIVE
```

```mermaid
flowchart TD
    S["变更请求"] --> E["Explore<br/>resolve_context · requirement reflection · preflight_lessons · context-impact"]
    E --> P["Propose<br/>openspec propose：proposal / specs / design / tasks"]
    P --> D["Design Review<br/>check_design · check_phase DESIGN"]
    D --> AP{"GUI 审批中心确认？"}
    AP -->|修改/驳回| D
    AP -->|通过| AB["写入 approval.json（摘要绑定）"]
    AB --> A["Apply<br/>openspec-apply-change · execution-evidence · 聚焦验证"]
    A --> V["Verify<br/>openspec-verify-change · review-evidence"]
    V --> GR["gates.run --stage review<br/>通用 / 前端 / 后端门禁"]
    GR --> RG["check_execution · check_phase REVIEW"]
    RG -->|失败| A
    RG -->|通过| SY["Sync<br/>快照 → openspec-sync-specs → sync-evidence"]
    SY --> GS["gates.run --stage sync + check_phase SYNC"]
    GS -->|失败| SY
    GS -->|通过| AR["Archive<br/>archive-evidence · 经验闭环 · 生产关闭 · check_phase ARCHIVE"]
    AR --> END["openspec-archive-change 归档"]
    A -.->|契约漂移| D
```

## 20. 状态图（State Diagrams）

### 20.1 通用操作状态（Onboarding / Repair / Gates Apply / Uninstall）

```mermaid
stateDiagram-v2
    [*] --> Idle
    Idle --> Planning: 发起操作
    Planning --> Blocked: 预检失败 / 版本降级 / 缺依赖
    Planning --> PreviewReady: 计划生成 (plan_id)
    PreviewReady --> Cancelled: 用户取消
    PreviewReady --> Applying: 确认 + plan_id 匹配
    PreviewReady --> Planning: 参数修改 / 目标变更
    Applying --> RollingBack: 任一步失败
    Applying --> Verifying: 全部动作完成
    RollingBack --> Failed: 回滚完成
    Verifying --> Completed: 校验通过
    Verifying --> PartiallyApplied: 部分成功 / 校验失败
    Verifying --> ManualActionRequired: 需人工处理项
    Blocked --> [*]
    Cancelled --> [*]
    Completed --> [*]
    Failed --> [*]
    PartiallyApplied --> [*]
    ManualActionRequired --> [*]
```

### 20.2 Desktop 应用与 Core 连接状态

```mermaid
stateDiagram-v2
    [*] --> Launching
    Launching --> CoreStarting: 拉起 Core 子进程
    CoreStarting --> Ready: 握手成功
    CoreStarting --> Failed: 启动失败 / 版本不兼容
    Ready --> Busy: 写操作或长任务运行中
    Busy --> Ready: 操作完成 / 取消
    Ready --> Disconnected: Core 退出 / 崩溃
    Disconnected --> CoreStarting: 重连
    Failed --> [*]
    Disconnected --> [*]
```

### 20.3 项目门禁配置生命周期

```mermaid
stateDiagram-v2
    [*] --> Unconfigured
    Unconfigured --> Detected: 探测域/栈
    Detected --> Draft: 用户勾选门禁/参数
    Draft --> Validated: 参数与依赖校验通过
    Draft --> Draft: 校验失败 / 调整
    Validated --> PreviewReady: gates.plan 生成 plan_id
    PreviewReady --> Draft: 修改选择
    PreviewReady --> Applied: gates.apply 成功
    Applied --> Drifted: 配置/目录/规则/工具漂移
    Drifted --> Draft: 重新配置
    Applied --> Draft: 再次修改
    Applied --> Unconfigured: 卸载移除配置
```

### 20.4 单个门禁执行状态

```mermaid
stateDiagram-v2
    [*] --> Pending
    Pending --> Skipped: 未启用 / 不适用栈 / tier 过滤 / stage 不匹配
    Pending --> BlockedByDependency: 依赖门禁失败
    Pending --> Running: 开始执行
    Running --> Passed: 退出码 0 且匹配 pattern
    Running --> Failed: 退出码非 0 / pattern 不匹配
    Running --> TimedOut: 超时
    Running --> Error: 工具缺失 / 执行异常
    Passed --> [*]
    Failed --> [*]
    TimedOut --> [*]
    Error --> [*]
    Skipped --> [*]
    BlockedByDependency --> [*]
```

聚合判定：任一 `hard_gate=true` 的门禁为 `Failed`/`TimedOut`/`Error`/`BlockedByDependency` ⇒ 本次运行 `blocked`（退出码 `2`）；仅软门禁失败 ⇒ `passed_with_warnings`（退出码 `0`，报告记录）。

### 20.5 变更生命周期状态（OpenSpec + HEK 门禁）

```mermaid
stateDiagram-v2
    [*] --> EXPLORE
    EXPLORE --> SPEC: 预检通过 (lessons/context/requirement)
    SPEC --> DESIGN: proposal + specs 校验通过
    DESIGN --> ContractApproved: check_design + check_phase DESIGN + 开发者确认
    DESIGN --> DESIGN: 设计修订
    ContractApproved --> EXECUTE: GUI 审批绑定摘要
    EXECUTE --> EXECUTE: 逐任务执行 + execution-evidence
    EXECUTE --> ContractChanged: 发现契约漂移
    ContractChanged --> DESIGN: 更新产物并使旧审批失效
    EXECUTE --> REVIEW: 任务全部完成 + 自检
    REVIEW --> EXECUTE: 验证失败需修复
    REVIEW --> SYNC: 门禁/评审证据通过
    SYNC --> REVIEW: 同步/语义校验失败
    SYNC --> ARCHIVE: sync-evidence 通过
    ARCHIVE --> [*]: archive-evidence + 经验/生产关闭
    note right of DESIGN
      任何阶段门禁不通过
      均停留在当前状态并阻断
    end note
```

### 20.6 初始化向导状态（v2：唯一入口为 GUI）

```mermaid
stateDiagram-v2
    [*] --> SelectTarget
    SelectTarget --> Detecting: 选择单仓 / 多仓工作区 / 外部仓库
    SelectTarget --> Blocked: 非法目标 / 工作区根容器
    Detecting --> Configuring: 探测完成（状态/版本/栈/漂移）
    Configuring --> Planning: 提交 Tier / Agent / 门禁 / identity 映射
    Configuring --> SelectTarget: 返回修改目标
    Planning --> Blocked: 预检失败（降级/缺 OpenSpec/非法配置）
    Planning --> PlanPreview: 生成计划 + plan_id
    PlanPreview --> Configuring: 修改选项
    PlanPreview --> Cancelled: 取消
    PlanPreview --> Applying: 用户确认
    Applying --> RolledBack: 任一步失败（已回滚）
    Applying --> Checking: 全部动作完成
    Checking --> PlaceholderPending: 占位符/待填项/手工迁移项
    Checking --> Completed: 检查通过
    PlaceholderPending --> Checking: GUI 补全或 Agent 完成后重检
    PlaceholderPending --> ManualActionRequired: 需人工处理（环境/权限）
    RolledBack --> [*]
    Cancelled --> [*]
    Blocked --> [*]
    Completed --> [*]
    ManualActionRequired --> [*]
```

说明：任一状态均只能由桌面向导触发；不存在 CLI `hek init` 状态入口。打断/崩溃后重新打开向导，按项目状态（`fresh/partial/legacy/current/relayout`）与既有回执恢复。

## 21. 兼容与迁移影响（基于上述方向）

| 现有资产/行为 | 重构后的处理 | 兼容策略 |
| --- | --- | --- |
| `hek init` / `hek plan` 及全部初始化选项（`--all`、`--tier`、`--agent`、`--unit-id` 等） | **移除**，由 Desktop 初始化向导与 `onboarding.*` API 替代 | **2.0 破坏性变更**；不再提供 CLI 等价命令；已初始化项目不受影响 |
| CLI 交互式初始化 TUI（仓库多选、Tier/Agent/git-add 选择器） | **移除**，交互迁入桌面 GUI | 无兼容层 |
| `hek ui` / `hek ui init-plan` / `hek ui init-apply` / `hek ui serve` | **全部移除** | Desktop 改调内部 JSON-RPC `onboarding.*`；不再提供 `hek ui` 公共接口 |
| `scripts/onboard.py --plan/--apply/--check` 直接 CLI | 内部化为引擎实现，仅由 Core API/测试调用 | 不作为公开入口；旧脚本在 2.0 不再文档化 |
| `scripts/init.sh` 与 `npx ... hek init` 文档 | **删除/重写** | 改为“安装 HEK Desktop → GUI 初始化” |
| `hek handoff` / `hek agents` | **移除 CLI**；并入 Desktop 初始化向导/环境视图 | 内部 API `onboarding.handoff` / `environment.*` 提供同等信息 |
| `hek check` / `hek doctor` / `hek repair` / `hek uninstall` / `hek gates` / `hek workspace` | 保留为 Core 的非初始化 CLI | 供 Agent/CI/脚本使用；行为与 GUI 共用 API |
| `bin/workbench/**`（HTML 工作台） | 废弃，由 Desktop 替代 | 2.0 直接移除 |
| `bin/ui.js` + `hek ui <operation>` | **移除** | 无兼容层；客户端统一走 Desktop JSON-RPC |
| 工具分发 / 运行时 | Desktop 安装包内置 PySide6/Qt、Core、Python；安装器仅注册 Python `hek` CLI，不注册 node/npm/npx；OpenSpec 保留 Node CLI 调用，GUI 检测 Node/OpenSpec，Python Core 管控 | Agent/CI 使用 Python `hek` CLI；Node ≥20.19 与 OpenSpec 1.12 为外部前置，GUI 引导安装 |
| `templates/fitness/**` 规则/检查器 | 迁移为 `assets/gates/<domain>/<stack>/<id>/` 门禁包；保留旧规则文件读取适配 | 旧 `.hek/fitness/rules/*.md` 映射到 gate id；自定义规则映射为 `custom.<name>` |
| `.hek/fitness/scripts/fitness.py` 执行入口 | 保留兼容壳，内部委托新门禁引擎 | 现有规则命令与报告字段兼容一个主版本 |
| `check_phase.py` 的 Fitness 报告校验 | 增加 `gate_id`/有效配置摘要校验；兼容旧 report | 旧 report 格式可读 |
| `.hek/fitness/**` 保护 | 扩展到门禁配置改动（`gates.yaml` 高风险变更审批） | 沿用摘要绑定审批模型 |
| 现有 `agent-policy.yaml` 命令 | `gates.yaml` 可引用或派生命令；两处冲突时 fail-closed 提示 | 迁移时由 Core 生成初版 `gates.yaml` |
| 现有测试（Python/Node/浏览器） | 拆分/迁移：业务测试转 Core；init CLI 测试改为 `onboarding.*` API 与 Desktop 向导测试；浏览器测试删除，改 Desktop e2e | 见 §10 路线与测试策略 |
| `README` / `docs/onboarding-conversation.zh.md` / 帮助文本 | 重写初始化说明为 GUI 流程，移除 `hek init` 示例 | 文档版本随 2.0 更新 |
| 多仓 `hek init --all` / 逐仓 identity 映射 | GUI 仓库复选列表 + 逐仓表单 + 工作区路由预览 | 语义保留（默认推导、`workspace_id` 共享、managed 标记） |
| npm/Node 分发 | **移除**：不保留 npm 包、`npx` 启动器、`node` 命令或 `bin/*.js`；`hek` 为桌面安装器注册的 Python Core CLI | 桌面安装器为唯一分发渠道；无 Node 命令 |
| 2.0 迁移策略 | **一次性强制迁移**：identity/governance/approval/fitness/资产/指纹一次迁移；旧格式仅在迁移流程读取，2.x 运行期拒绝未迁移旧格式 | 不做长期双轨；提供备份/回滚/迁移手册（§27.2 P0-8） |
| 旧 Fitness | **一次性迁移替换**：规则/检查器/脚本映射为 gates.yaml 并归档，2.x 不保留旧执行器或双跑 | 完整映射表 `migrations/gates-v2.json`；`check_phase` 改用 gate-report v1 |

## 22. 已收敛决策与待补充项（v4 定稿）

> 接入/初始化/桌面端的关键决策已在 **§23.11** 明确，此处仅保留仍需用户后续描述的产品范围项。

**已收敛（详见 §23.11）**：桌面技术栈（PySide6/Qt）、Core 通信（stdio JSON-RPC）、初始化唯一入口（GUI）、`hek init`/`plan`/`ui`/`handoff`/`agents` 移除、非初始化 CLI 保留、内置 Python/Core 运行时（OpenSpec 保留 Node CLI 外部前置检测）、自动只读诊断、备份/恢复、无头初始化不提供（§27 进一步补充 CLI 分发/预设/迁移/审批等）。

**仍待用户后续描述**：

1. **门禁清单与默认值**：§18.5 中新增门禁（Python/React 各项、SQL 迁移安全、bundle budget 等）是否全部纳入？覆盖率/组件行数/参数上限/包体积等团队阈值默认值。`[待补充]`
2. **旧 Fitness 自定义规则迁移**：现有 `.hek/fitness` 自定义规则是否保留为 `custom.<name>` 命令式门禁？迁移策略。`[待补充]`
3. **桌面端功能范围**：除项目/门禁/联邦/变更治理/环境外，是否需要团队协作、远程仓库、外部审批系统/SSO 集成、自动更新？`[待补充]`
4. **多语言扩展优先级**：除 Java/Python/Vue/React 外，下一批优先支持哪些栈？`[待补充]`
5. **分发与签名细化**：Windows 安装器/签名、macOS dmg/公证、自动更新渠道的具体实现范围。`[待补充]`
6. **旧版用户迁移叙事**：旧 `npx hek init` 用户如何下载并切换到 Desktop（文档与升级提示文案）。`[待补充]`
7. **用户后续补充的其它需求**：`[待补充]`

---

## 23. 当前安装 / 升级 / 卸载 / 修复方式检查与 GUI 最佳接入方案（v4 定稿）

> 本节先核对现有实现（`bin/harness-engineering-kit.js`、`scripts/onboard.py`、`scripts/repair.py`、`scripts/versioning.py`、`scripts/project_operation.py`），再给出“初始化仅通过 GUI”约束下的最佳接入设计。

### 23.1 当前实现检查

| 操作 | 当前入口 | 核心流程与语义 | 对 GUI 化的关键影响 |
| --- | --- | --- | --- |
| **安装 / 初始化** | `hek init`（交互 TUI、Agent 驱动、`--direct`、`--all` 多仓）→ `onboard.py --plan/--apply/--check` | 状态检测 `fresh/partial/legacy/current/relayout`；版本关系 `fresh/upgrade/same/downgrade/unversioned/invalid`；`source_actions` 生成动作；`plan_id` 绑定计划+目标文件快照；`operation_lock` 仓库级锁；`apply_actions` 逐项执行、内存快照回滚、搬移回退、拒绝符号链接路径；`--git-add` 只暂存本次新建根入口；`openspec init` 在隔离临时 HOME 执行并校验 7 个原生 Skill；`record-identity` 记录 Kit 内容指纹；`onboarding.json` 记录逐项结果与检查结果 | GUI 无 TTY：所有交互参数必须改为表单/API；多仓编排与 Agent 启动逻辑目前主要在 Node CLI（`resolveIdentityTargets`、`selectInitProjects`、`buildAgentPrompt`、`openAgent`），应下沉到 Core；`plan/apply/check` 引擎可直接复用 |
| **安装后检查** | `onboard.py --check` / `hek check` | 校验 Kit 内容身份 + 根上下文 + 上下文文档 + policy + profile + 上下文解析 + 1000 次前缀缓存基准 + Fitness 保护 + change 注册 + identity（联邦）+ `verify_skill` + 7 个 OpenSpec Skill；检查失败（含占位符未填）返回 `2`，结果写回 `onboarding.json.check` | GUI 需要把检查结果分类展示，并提供占位符填写/Agent 交接/重检闭环；检查期间要有进度与取消 |
| **升级** | `hek init`（检测到已安装版本时） | 比较 `.hek/VERSION` 与 Kit `VERSION`：低→高同步规范资源；同版本仍比较 `source_fingerprint` 与 `kit-identity.json`，检测内容漂移；高→低 `downgrade` 阻断；`unversioned`/`invalid` 阻断；`migrations/releases.json` 展示需人工确认的发布迁移；升级不删除 stale 文件、不覆盖项目事实；`.hek/fitness` 现有文件不被重写 | 与安装共用向导，但入口应按状态自动切换为“升级”；需展示版本/指纹/漂移与发布迁移人工项；项目版本高于随应用版本时必须阻断并引导升级应用或切换 Kit 源 |
| **卸载** | `hek uninstall` → `onboard.py --uninstall` | 默认只读计划；读取 `onboarding.json` 逐项按摘要校验删除；保留安装前已存在/安装后被改/项目事实/符号链接；裁剪空目录；`--keep-project-facts` 额外保留根入口、`ai.json`、根 `AI.md`、policy、profile、`openspec/config.yaml`；无回执时退化为仅删除与 Kit 源逐字节一致的文件；写 `uninstall.json` | 属于破坏性操作：GUI 必须“预览 → 明确确认 → 应用”，展示保留原因与逐项清单；不做批量无确认卸载 |
| **诊断 / 修复** | `hek doctor`（只读）/ `hek repair` → `repair.py` | 探测 Python/Node/OpenSpec；读取 onboarding 回执/版本/Kit 身份；finding 分 `repairable/manual/informational`；修复仅恢复规范资源、重建缺失控制面目录、同步 Skill、必要时重新生成 OpenSpec Skill；逐项执行（某项失败不回滚已成功项）；写 `repair.json`（过程中状态 `applying`，结束后重诊断写 `verification`）；不重写已有 Fitness 基线、不安装解释器/包、不降级、不越出项目根 | GUI 适合作为“诊断面板 + 修复预览”；需注意其**逐项不回滚**语义与安装回滚不同；`not-installed`、`relayout-pending` 现有 remedy 文本仍指向 `hek init`，重构后必须改为 GUI 跳转动作；`repair` 与“升级/重新同步”职责有重叠，GUI 需用状态决策树选择正确动作 |
| **版本身份** | `versioning.py` / `kit-identity.json` / `VERSION` | `source_fingerprint` 覆盖 `VERSION/bin/core/migrations/scripts/templates`；`identity_relation` 为 `match/drift/unknown`；`content_drift` 列 `missing/modified/stale`；同版本内容漂移 `check` 失败 | GUI 需同时显示“桌面应用版本 / 内置 Core 版本与指纹 / 项目安装版本与指纹”三者关系 |

**检查中发现的 GUI 化注意点**

1. **状态检测依赖 Agent 参数**：`onboard.py::detect_status(root, agent=None)` 在未传 agent 时把 `.agents/skills/engineering/SKILL.md` 当作 `current` 的规范条件；一个只安装了 Claude（`.claude/skills`、`CLAUDE.md`）的项目若不传 agent 会被判定为 `partial`。`run_check` 会回退到回执记录的 agent，但 `detect_status` 不会。GUI 巡检必须读取 `onboarding.json` 的 `agent`（并允许用户覆盖），或在新 Core 中修正状态检测为“任一已记录/已存在平台的 Skill 即可判定 current”。
2. **`repair.py` 的错误引导仍引用 `hek init`**：`not-installed` 的 remedy 是 “Run `hek init`…”，`relayout-pending` 的 remedy 是 “Run `hek init --project --plan/--apply`”。删除 CLI init 后必须改为结构化 `action`（如 `open-onboarding-wizard`、`open-relayout-wizard`），由 GUI 直接路由。
3. **relayout 只能由安装/迁移计划完成**：`repair` 明确不搬移项目内容。GUI 必须保留等价于 `onboard.py` 旧布局迁移的计划预览（move/move-tree/remove/prune-empty/rewrite-policy/rewrite-index），不能把 `relayout` 误路由到“修复”。
4. **`repair` 逐项不回滚 vs `apply` 整体回滚**：两者失败语义不同，GUI 必须分别提示。
5. **多仓初始化编排在 Node CLI**：逐仓身份映射、默认单元 ID/类型推导、工作区根路由生成目前由 `bin/harness-engineering-kit.js` 完成；GUI-only 后应移入 Core `onboarding` 引擎，Desktop 只展示表单与计划。
6. **OpenSpec CLI 是初始化硬前置**：`onboard.py --apply` 在 `openspec` 缺失时写入前阻断；重构后保留 OpenSpec Node CLI 调用，GUI 检测 Node/OpenSpec 存在性，Python Core 管控调用；缺失时阻断并给出安装指引（不内置、不静默安装）。
7. **占位符导致检查失败是正常路径**：全新安装后 `check` 必然因 `{{...}}` 占位符失败（退出码 2）；GUI 需要内置“填写 → 校验 → 重检”或 Agent 交接步骤，而不是把失败当作安装失败。
8. **检查耗时**：`run_check` 串行执行多项子进程与 1000 次 benchmark，GUI 需要进度反馈、取消与分项超时/重试。
9. **版本源（Kit source）**：当前 CLI 默认使用安装包自身（`source_root`），`repair` 默认用 onboarding 回执记录的 `--source-root`。桌面端统一以**随应用内置 Core** 为唯一用户来源；本地 Kit checkout 仅保留为 Kit 维护者的隐藏开发开关，不在 GUI 暴露。

### 23.2 最佳接入模式：工具安装与项目接入分离

推荐采用 **“两层安装 + 一个只读巡检 + 一个计划驱动向导”** 模式：

```text
第一层：安装 HEK Desktop（工具自身）
  Windows 安装器 / macOS dmg（签名、公证、可选自动更新）
  └─ 随包内置：桌面 UI 运行时（PySide6/Qt）+ HEK Core（引擎/脚本/模板/门禁目录）
               + Python 运行时
  └─ 外部前置：Git、Node ≥ 20.19、OpenSpec 1.12.0（GUI 检测、Python Core 管控调用）
  └─ 安装器注册：仅非初始化 `hek` Python Core CLI（PATH）；不提供 node/npm/npx
  └─ 外部必需：Git；外部可选（仅门禁执行时按需）：语言/框架工具链、AI Agent CLI
  └─ 启动时握手：app 版本 / Core(KIT) 版本与 fingerprint / OpenSpec 版本 / 工具探测

第二层：打开项目/工作区（只读巡检，不写任何文件）
  └─ 读取 .hek/VERSION、.hek/state/{onboarding,kit-identity,repair,uninstall}.json、身份、栈探测、门禁配置
  └─ 生成“项目状态卡片 + 推荐动作”（见 23.3）
  └─ 用户点击唯一主操作，进入对应向导：初始化 / 升级 / 迁移 / 修复 / 卸载 / 配置门禁
```

**已定原则**

1. **Core 与受管运行时随桌面端分发**：默认且唯一用户来源 `source_root` = 内置 Core；不依赖系统预装 Python/Node/OpenSpec；安装器仅注册非初始化 **Python `hek` CLI**，不提供 node/npm/npx 命令；OpenSpec 由 Core 内部适配调用。外部仅 Git 必需；语言工具链与 Agent 由前置条件页检测并引导，不静默安装。本地 Kit checkout 仅作 Kit 维护者隐藏开发开关。
2. **打开即只读**：打开项目只做 `project.inspect`/`doctor` 等只读操作，绝不自动写文件；所有写入必须由用户点击“预览 → 确认 → 应用”。
3. **单一 Operation 模型**：安装、升级、迁移、修复、卸载、门禁配置全部复用 Core 的 `Plan(plan_id, actions, blocked, warnings, release_migrations, manual_items) → Apply(receipt)`；GUI 不做任何业务判断或文件操作。
4. **状态驱动路由**：由 Core 返回 `recommended_actions[]`（`initialize`、`upgrade`、`resync`、`repair`、`migrate-layout`、`uninstall`、`configure-gates`、`update-desktop`），GUI 只按返回渲染按钮，不在 UI 复制状态判断。
5. **不提供无头初始化**：不暴露 `hek init`/`onboarding.apply` 给 CLI、脚本或 CI；Core 的 `onboarding.*` 仅经 Desktop 会话通道调用；CI 仅可使用非初始化命令（`hek check`、`hek gates run` 等）。
6. **旧回执与安装完全兼容**：既有 `onboarding.json`/`kit-identity.json`/`repair.json`/`uninstall.json`、`.hek/` 布局与 Evidence 契约不变；2.0 的 GUI 直接读取旧版安装。
7. **每次变更默认可恢复**：升级/迁移/卸载/修复/门禁配置在应用前自动备份将触碰的目标文件与回执摘要到桌面用户数据目录，提供“恢复上一版本”入口；运行时失败仍由 `apply_actions` 回滚。

### 23.3 项目状态 → 推荐动作决策树

| 巡检结果（只读） | 推荐主操作 | GUI 流程 | 说明 |
| --- | --- | --- | --- |
| 目标不是 Git 仓库 / 工作区根被当作单项目 | 阻断并提示 | 重新选择目录 / `git init` 引导 | 沿用 `project_root` 三态判定（不是 unit 根不得当项目根） |
| 无 `.hek/`、无回执、非旧布局 | **初始化**（`fresh`） | 初始化向导 | 默认 Tier 2（可切 Tier 1）；含 Agent/门禁/多仓配置 |
| 有部分 `.hek/` 资产但无完整安装（`partial`） | **完成初始化/续装** | 初始化向导（`partial` 分支） | 计划会显示已有/缺失/保留项，不覆盖项目事实 |
| 存在旧布局 `docs/methodology` 且满足 HEK 证据（`relayout`） | **迁移布局** | 迁移向导弹窗 | 必须展示 moves/removals/kept-modified 与手工项；`repair` 不处理 |
| 存在 legacy 标记（旧 `ramer`/`fe-engineering`/`multi-agent` 等） | 提示并**升级/人工清理** | 升级向导或人工清单 | 不自动删除旧入口；`docs/sdd` 仅提示 |
| 已安装，`installed < bundled`（`upgrade`） | **升级** | 升级向导 | 展示逐文件新增/更新/保留、内容漂移、发布迁移人工确认项 |
| 已安装，`installed == bundled`，`identity_relation=match` | **健康**（可配置/检查/卸载） | 项目详情页 | 提供门禁配置、门禁运行、生命周期视图入口 |
| 已安装，同版本但 `drift`（`missing`/`modified`/`stale`） | **重新同步 / 修复** | 修复或升级向导（推荐重新同步） | `missing/modified` 导致 `check` 失败；stale 只报告不删除 |
| 已安装，`installed > bundled`（`downgrade`） | **阻断：升级 HEK Desktop** | 提示页（提供检查更新/下载入口） | 禁止降级；用户侧不接受本地 Kit 源覆盖；仅 Kit 维护者开发构建可显式切换 |
| 版本 `unversioned` / `invalid` | 引导确认/修复版本 | 人工确认 -> 记录版本 / 修复向导 | 不得为通过门禁而猜测 baseline |
| 缺少门禁工具链 / Agent（Git 缺失为阻断） | **前置条件** | 前置条件面板 | 显示检测结果、安装命令（复制）、重新检测；Core/Python/OpenSpec 由应用自带，无需用户安装 |
| 工作区中某 unit 缺 `identity.yaml` 或未跟踪 | **补齐身份** | 多仓初始化/身份表单 | 由 `onboarding.plan` 生成 `create-identity` 草稿；提示 `git add`（不自动提交） |
| 多个仓库（工作区父目录） | **工作区向导** | 多仓复选 + 逐仓表单 + 路由预览 | 汇总各仓状态/版本；逐仓 plan/apply/check 与回执；升级时可“全部升级”但逐仓确认结果 |
| 沙箱/无写权限/路径符号链接 | 阻断并提示原因 | 错误页 | 沿用 `ensure_safe_target`、操作锁与拒绝符号链接语义 |

### 23.4 GUI 初始化向导（最佳接入流程）

```mermaid
flowchart TD
    A[打开 HEK Desktop] --> B[选择/拖入 Git 仓库或工作区目录]
    B --> C[只读巡检 project.inspect]
    C --> D{状态与推荐动作}
    D -->|fresh / partial| W1[初始化向导]
    D -->|upgrade| W2[升级向导]
    D -->|relayout| W3[迁移向导]
    D -->|drift / broken| W4[修复向导]
    D -->|current| H[项目详情页]
    W1 --> S1[Step 1 前置条件]
    S1 --> S2[Step 2 选择范围与配置]
    S2 --> S3[Step 3 生成计划并预览]
    S3 -->|修改| S2
    S3 -->|确认| S4[Step 4 应用（进度/可取消/失败回滚）]
    S4 --> S5[Step 5 检查与收尾]
    S5 -->|占位符/手工项| S6[填写表单 或 复制/打开 Agent 交接]
    S6 --> S5
    S5 -->|通过| H
    S5 -->|阻断| S3
```

**Step 1 前置条件（只读）**
- 必需：Git 可用；目标为 Git 仓库根/工作区父目录；对目标目录有写权限（应用前校验写入）。
- 应用自带：Core/Kit 版本与指纹、Python 运行时；**外部前置**：Git（必需）、Node ≥ 20.19 与 OpenSpec 1.12.0（GUI 检测；由 Python Core 管控调用；缺失阻断依赖 OpenSpec 的操作并给出安装指引）。
- 外部引导：Agent CLI、所选门禁的语言/框架工具链（仅运行对应门禁时需要）。
- 展示“必需/应用自带/门禁依赖”三类状态；提供“复制安装命令”“重新检测”；缺失必需项时禁用“下一步”并说明原因；**不静默安装**。

**Step 2 选择范围与配置**
- 范围：
  - 单仓：显示路径、Git 根、已检测到的栈（backend/frontend + java/python/vue/react）；
  - 多仓/工作区：直属子仓库复选列表（状态、已安装版本），共享 `workspace_id`，逐仓 `unit_id`/`unit_kind`/`repo_url` 表单（按目录名/构建文件自动推导默认值，可编辑），工作区根路由文档预览（`AI.md` + 所选 Agent 适配器；无 managed 标记文件默认不覆盖，需显式覆盖确认）。
- 配置：
  - Tier：Tier 2 完整（推荐默认）/ Tier 1 轻量，附文件范围说明；
  - Agent：已检测 Agent + 无 CLI 的手动交接项；选择后只安装/校验该 Agent 的根入口与 Skill（沿用 `agent_target` 语义）；
  - 门禁：按探测栈展示推荐门禁（Tier/硬门禁/参数可调），等价于 §18 的 `gates.yaml` 配置；门禁选择会进入同一个 `onboarding.plan`；
  - Git 暂存：仅“本次新建的根入口文件（CLAUDE/AGENTS/GEMINI）”是否 `git add`，默认关闭，永不 commit/push；
  - 来源：固定使用随应用内置 Core，不在 GUI 暴露本地 Kit checkout；
  - 旧布局迁移：展示将搬移/删除/保留项（如已有 `docs/methodology` 与 `docs/fitness`），并说明手工项（CI 路径、context 限额等）。

**Step 3 计划预览（只读结果）**
- 顶部摘要：目标、当前状态、版本变化、Tier、Agent、门禁数量、预计动作统计（create/update/preserve/move/remove/...）。
- 分组明细：逐文件/目录动作 + 原因；`preserve` 高亮“不会覆盖”；`remove`/`move` 逐条列出；`warnings`（如 `legacy.unverified`、`version.same-content-drift`、`openspec.missing`）与 `release_migrations` 人工确认清单。
- 阻断项 `blocked/errors`（如 downgrade、unversioned、source preflight 失败）只展示不提供“确认应用”。
- 计划绑定：返回 `plan_id`；任何配置修改都会重新生成计划并使旧 `plan_id` 失效（复用 `plan_id` 快照语义）。
- 确认：用户点击“应用”后才调用 `onboarding.apply(plan_id)`；对有删除动作的迁移/升级需显式勾选确认。

**Step 4 应用**
- 通过 JSON-RPC 进度事件逐项更新（`progress{request_id, step, total, target, result}`）；按钮防重复；同仓库写锁（409/冲突提示）。
- 取消：仅在动作边界取消并触发回滚（沿用 `apply_actions` 回滚）；应用完成前不展示“成功”。
- 失败：展示回滚结果与错误，项目保持应用前状态；允许重新预览重试。

**Step 5 检查与收尾**
- 自动执行 `onboarding.check`（或用户可选跳过；GUI 默认执行），按类别展示：Kit 身份、根入口、上下文索引/详情、policy、profile、Skill/OpenSpec、Fitness 保护、联邦身份、门禁配置。
- 占位符/未填项：提供“在 GUI 填写项目事实”（表单映射 `agent-policy.yaml`/`profile.yaml` 的已知占位符，写入前预览）或“复制交接提示词 / 打开 Agent（需勾选确认）”；完成后“重新检查”。
- 成功：写入并展示 `onboarding.json` 回执、git 暂存文件列表；引导下一步（运行门禁检查 / 配置门禁 / 打开变更治理）。
- 中断恢复：向导草稿仅保存在桌面本地状态，不写入仓库；崩溃后重新打开按项目状态与回执恢复；不留下“半确认”状态。

**Agent 交互策略**
- 默认仅展示可复制提示词（沿用 `buildAgentPrompt` 的稳定前缀 + 动态尾部结构，避免中英转译）。
- 可选“在终端打开所选 Agent”：必须由用户显式点击/勾选；仅启动注册表中的已知命令；Windows 下提示词保持单行；结果返回后自动触发重检，但不自动应用任何未预览写入。
- 不复制 OpenSpec Skill 提示词；生命周期仍由原生 OpenSpec Skill 承担。

### 23.5 升级接入设计

- **入口自动化**：打开项目即比较 应用内置 Kit 版本 vs `.hek/VERSION` + `kit-identity.json` + `source_fingerprint`；项目卡片显示“可升级 / 已是最新 / 内容漂移 / 项目版本较新”。
- **前置**：同“前置条件”；OpenSpec 可用性检查（若需要重新生成 Skill）。
- **预览**：展示版本变化、逐文件动作（sync/create/preserve）、`content_drift`（missing/modified/stale）、需人工确认的 `release_migrations`；明确“不删除 stale、不覆盖项目事实、不重写已有 Fitness”。
- **发布迁移确认**：将 `migrations/releases.json` 中命中条目的 `manual_review` 转为勾选清单，未逐项确认不可应用。
- **升级 vs 修复选择**：
  - `installed < bundled` → 升级（同步全部规范资源并重记指纹）；若只想补齐缺失文件也可用修复，但默认推荐升级；
  - `installed == bundled` 且漂移 → 重新同步/修复；
  - `relayout` → 迁移向导（不是修复）；
  - `downgrade` → 阻断，提示升级桌面应用或选择更高版本 Kit 源。
- **多仓**：逐仓预览与独立 `plan_id`/回执；支持“升级所有选中仓库”，逐仓串行应用并展示每仓状态；失败仓库可单独重试；完成后可选运行 `workspace verify`/`pin` 检查版本一致性。
- **默认备份与恢复**：每次 `apply`（含升级、迁移、卸载、修复、门禁配置）前自动备份将触碰的目标文件与回执摘要到桌面用户数据目录（按仓库隔离，保留最近 N 次，不写入 Git），提供“恢复上一版本”入口；运行时失败仍由 `apply_actions` 回滚。
- **应用更新与项目升级解耦**：桌面应用自动更新只更新“工具/内置 Core”；项目升级必须用户主动触发，绝不随应用启动自动写入。

```mermaid
flowchart TD
    A["GUI 打开项目 → project.inspect"] --> B["读取 .hek/VERSION、kit-identity、VERSION、identity.yaml"]
    B --> C["classify_versions + identity_relation（match/drift/unknown）"]
    C --> D{"版本关系 / 内容状态"}
    D -->|fresh| E["初始化向导"]
    D -->|upgrade| F["升级向导：同步规范资源 + 重记指纹"]
    D -->|"same + match"| G["健康：可配置门禁 / 检查 / 修复 / 卸载"]
    D -->|"same + drift"| H["重新同步 / 修复向导"]
    D -->|downgrade| I["阻断：升级 HEK Desktop"]
    D -->|unversioned / invalid| J["人工确认 / 修复版本"]
    F --> K["展示 actions / diff / release_migrations / 手工项 → plan_id"]
    K --> L{"用户确认？"}
    L -->|否| M["取消"]
    L -->|是| N["备份目标 → apply（校验 plan_id / 加锁）"]
    N --> O{"应用成功？"}
    O -->|否| P["整体回滚 + 展示错误"]
    O -->|是| Q["onboarding.check + 更新回执与 kit-identity"]
    Q --> R["刷新看板与版本状态"]
```

### 23.6 卸载接入设计

- **入口**：仅对已安装项目显示“卸载”；破坏性操作使用独立确认对话框（展示将删除与将保留的完整清单、原因、数量）。
- **预览**（只读）：
  - 将删除：回执记录且摘要仍一致的文件/树（含 Engineering Skill、OpenSpec 生成 Skill、`.hek/kit`、`.hek/context` 中由 Kit 创建的资产、回执与 `kit-identity.json`）；
  - 将保留：安装前已存在、安装后被修改、项目事实、符号链接目标、无摘要的旧 OpenSpec Skill 目录；
  - 选项：“保留项目事实”（等价 `--keep-project-facts`：根入口、`ai.json`、根 `AI.md`、policy、profile、`openspec/config.yaml`）；
  - 无回执时明示“退化为仅删除与当前 Kit 源逐字节一致的文件，其余全部保留”。
- **确认**：显式勾选“我理解将删除以上文件”并输入/点击确认；绝不批量默认勾选。
- **应用与收尾**：写 `uninstall.json`，展示逐项结果与保留项；将项目标记为“未接入”（不自动从桌面项目列表移除，用户可手动移除登记）；绝不删除 Git 仓库、提交记录或用户自行创建的文件。
- **多仓**：逐仓计划与确认；可提供“批量预览”，但应用时仍需逐仓回执与结果展示。

```mermaid
flowchart TD
    A["GUI 项目 / 看板 → 卸载"] --> B["只读计划：读取 onboarding.json / 无回执退化"]
    B --> C["按摘要分类：将删除 / 将保留（修改/项目事实/符号链接/无摘要）"]
    C --> D["选项：保留项目事实（keep-project-facts）"]
    D --> E["展示破坏性确认清单"]
    E --> F{"用户显式确认？"}
    F -->|否| G["取消，无变更"]
    F -->|是| H["备份目标 → uninstall apply"]
    H --> I["删除可验证文件 → 裁剪空目录 → 写 uninstall.json"]
    I --> J["展示结果与保留项；标记未接入（不删 Git 仓库/提交）"]
```

### 23.7 修复 / 诊断接入设计

- **诊断（Doctor）**：只读，可由用户点击或项目打开时后台运行；按 `area`/`severity` 分组展示：
  - `repairable`：可修复项，展示目标与原因，提供“预览修复”；
  - `manual`：展示确切 remedy（可复制命令/说明）并提供“已处理，重新诊断”；
  - `informational`：折叠展示（如 user-level 旧 Skill、Node 提示）。
- **修复预览**：调用 `repair.diagnose` 获取 `plan_id` 与 `repairs[]`（逐项动作）；展示将恢复的文件与原因；用户确认后 `repair.apply(plan_id)`。
- **修复执行**：逐项进度；**明确提示“逐项应用、单项失败不回滚其他已成功项”**；应用后自动重新诊断，展示残余 findings 与 `repair.json` 回执。
- **权限与不变量**（保持现有）：不安装解释器/依赖、不覆盖项目事实、不重写已有 Fitness 基线（缺失受保护文件列为 `manual`，需人工审批）、不降级、不写项目根之外。
- **状态路由替换**：
  - `not-installed` → GUI 跳转初始化向导（不再显示 `hek init`）；
  - `relayout-pending` → GUI 跳转迁移向导；
  - `version-downgrade` → 提示升级桌面应用/选择更高版本 Kit 源；
  - `python-unusable`/`node-unusable`/`openspec-skills-missing` → 前置条件面板；若 OpenSpec 缺失则显示安装指引（或随应用提供受管运行时）；
  - `skill-scope-unknown` → GUI 中提供 Agent 选择器（默认读取回执）；
  - `control-plane-drift`/`kit-identity-drift`/`skill-stale`/`control-script-broken` → 可修复项；
  - `fitness-change-requires-approval`/`fitness-ledger-missing`（基线已存在时受保护缺失）→ `manual`，不提供自动修复按钮。
- **“一键修复”**：允许，但必须先展示预览/计划摘要，且仅对 `repairable` 项生效；修复后若仍有阻断项，保持项目状态“需处理”并列出补救。

```mermaid
flowchart TD
    A["GUI 打开项目 / 医生诊断"] --> B["repair.diagnose（只读）"]
    B --> C["findings 分组：repairable / manual / informational"]
    C --> D{"存在 repairable 项？"}
    D -->|否| E["展示 manual remedy / informational → 结束"]
    D -->|是| F["修复预览：repairs[] + plan_id"]
    F --> G{"用户确认？"}
    G -->|否| H["取消"]
    G -->|是| I["备份目标 → repair.apply（逐项执行）"]
    I --> J["重新诊断 → 写 repair.json + verification"]
    J --> K{"仍有阻断项？"}
    K -->|是| L["展示残余 findings / remedy；失败项可重试"]
    K -->|否| M["完成"]
    I -.->|单项失败不回滚已成功项| L
```

### 23.8 GUI / CLI / 内部 API 职责划分（已定）

| 能力 | Desktop GUI | CLI | 内部 API（Desktop 调用） |
| --- | --- | --- | --- |
| 初始化 / 升级 / 布局迁移 / 多仓接入 | **唯一用户入口** | **不提供**（已删 `init`/`plan`/`ui`/`handoff`/`agents`） | `onboarding.*` |
| 项目巡检/状态 | 展示（打开即只读巡检） | `hek check`（确定性检查）保留 | `project.inspect`、`project.check` |
| 修复 / 诊断 | 展示、预览、确认 | `hek doctor`/`hek repair` 保留（Agent/CI） | `repair.diagnose`/`repair.apply` |
| 卸载 | 展示、预览、确认 | `hek uninstall` 保留（Agent/CI） | `uninstall.plan`/`uninstall.apply` |
| 门禁浏览/配置/运行 | 配置与管理入口 | `hek gates ...` 保留 | `gates.*` |
| 生命周期治理 | 查看/触发门禁与证据 | 由 Agent/OpenSpec/脚本执行 | `lifecycle.*` |
| 工作区联邦 | 拓扑/状态/路由预览 | `hek workspace ...` 保留 | `federation.*` |
| 环境诊断/交接提示 | 展示/复制/可选打开 Agent | **不提供**（已移除 `hek agents`/`hek handoff`） | `environment.*`、`onboarding.handoff` |

> 核心约束：无论从 GUI 还是 CLI 进入，最终都调用同一 Core 引擎与同一份 Schema，禁止 GUI 侧复制安装/门禁/生命周期逻辑。

### 23.9 GUI ↔ Core 关键操作提案（JSON-RPC over stdio）

| 方法 | 作用 | 关键返回/事件 |
| --- | --- | --- |
| `app.handshake` | 启动握手 | `app_version`、`core_version`、`kit_fingerprint`、`source_root`、`capabilities`、平台 |
| `project.inspect` | 只读巡检（单仓/工作区/多仓） | `state`、`version_relation`、`identity_relation`、`content_drift`、`recorded_agent`、`stacks`、`gates_summary`、`prerequisites`、`receipts`、`recommended_actions[]` |
| `onboarding.detect` / `onboarding.plan` / `onboarding.apply` / `onboarding.check` | 初始化/升级/迁移/多仓计划与执行 | `plan_id`、`actions`、`blocked`、`warnings`、`release_migrations`、`manual_items`、`receipt`、`check` |
| `onboarding.handoff` / `onboarding.agent-prompt` | 生成交接载荷/提示词（不启动或仅在用户确认后启动） | prompt、plan、instructions |
| `repair.diagnose` / `repair.apply` | 诊断/修复 | `findings[]`、`repairs[]`、`plan_id`、`results[]`、`verification`、`receipt` |
| `uninstall.plan` / `uninstall.apply` | 卸载计划/执行 | `removals[]`、`plan_id`、`results[]`、`receipt` |
| `project.check` | 安装后确定性检查 | 分项结果、失败项、退出码语义 |
| `gates.*` | 门禁目录/配置/运行 | 见 §18.6 |
| `progress`（通知） | 长任务进度 | `{request_id, operation, step, total, target, result, status, message}` |
| `cancel`（请求） | 取消当前请求 | 仅在安全边界取消；返回 `cancelled`/`rolled_back` |

**通用约定**：所有响应用统一 envelope（`schema_version`, `operation`, `status`, `data`, `errors`, `error_code`, `exit_code` 语义）；所有写操作必须携带 `plan_id` 且服务端二次校验；客户端断连/进程退出时未完成写入由 Core 锁与回滚保证不半写入。

**Desktop ↔ Core 运行机制时序**

```mermaid
sequenceDiagram
    participant U as 用户
    participant G as HEK Desktop
    participant C as Core 子进程（hek api --stdio）
    U->>G: 启动应用 / 打开项目
    G->>C: 拉起子进程并握手 app.handshake
    C-->>G: app/core 版本、kit_fingerprint、capabilities
    G->>C: project.inspect(targets)
    C-->>G: 状态、版本关系、漂移、栈、前置条件、推荐动作
    U->>G: 发起初始化 / 升级 / 修复 / 卸载 / 门禁配置
    G->>C: *.plan(request)
    C-->>G: plan_id + actions + diff + blocked + warnings
    U->>G: 确认计划
    G->>C: *.apply(plan_id)
    loop 逐项执行
        C-->>G: progress 事件（step / target / result）
    end
    C-->>G: receipt（成功 / 失败回滚 / 部分结果）
    G->>C: project.check / *.check
    C-->>G: 检查结果与残余问题
    G-->>U: 看板/项目状态刷新
```

### 23.10 兼容、迁移与实施顺序

1. **先抽取 Core API**：将 `bin/harness-engineering-kit.js` 中的多仓/身份/Agent/请求编排下沉到 `core/engine/onboarding`，以现有 `onboard.py`/`repair.py`/`uninstall` 逻辑为后端暴露 `onboarding.*`/`repair.*`/`uninstall.*`；保持现有 CLI 行为不变并建立差分测试。
2. **修正现有引导与判定**：`repair.py` 的 `hek init` remedy 改为结构化动作；`detect_status` 支持读取回执 agent/任一平台 Skill；`onboard.py` 的命令行交互与 TTY 逻辑与引擎解耦（引擎不依赖 TTY）。
3. **实现 Desktop 初始化向导**：按 23.4 五步落地，先覆盖 fresh/partial/current/upgrade/relayout/uninstall/repair 主干，再补多仓与门禁配置；实现默认备份/恢复。
4. **删除 CLI 初始化与浏览器入口**：Desktop 流程稳定后，在 2.0 移除 `hek init`/`hek plan`/`hek ui`/`hek ui serve`/`hek handoff`/`hek agents`/TUI/`init.sh`/`bin/workbench/**`/`bin/ui.js`，重写 README/文档；`onboard.py` 降为内部实现。
5. **运行时与分发**：桌面安装包内置 Core/Python/PySide6；Node/OpenSpec 作为外部前置由 GUI 检测、Python Core 管控调用；安装器仅注册非初始化 Python `hek` CLI（无 node/npm/npx）；Skill/脚本中的 HEK 命令统一走 `hek`，OpenSpec 仍调用其 Node CLI。
6. **测试迁移**：原 `test_cli.js` 中 init 用例转为 `onboarding.*` API 契约测试 + Desktop 向导 e2e；保留非初始化 CLI 测试；新增状态决策树、备份恢复、运行时打包与错误恢复测试。
7. **风险控制**：先保留只读 `hek check` 与非初始化 CLI 供 Agent/CI 使用，避免一次性切断自动化；GUI 初始化期间保留旧版 CLI 行为作为对照。

### 23.11 接入方式已定决策（v4 定稿）

| # | 决策项 | 结论 |
| --- | --- | --- |
| 1 | 桌面端技术栈 | **PySide6 / Qt Widgets**；舍弃 Tauri/Electron（HTML/WebView）、Avalonia、Compose |
| 2 | Desktop ↔ Core 通信 | **stdio 子进程 JSON-RPC**；不监听端口、无 HTTP/HTML |
| 3 | 工具分发与内置范围 | 桌面安装包内置 PySide6/Qt、Core、Python 运行时；安装器仅注册非初始化 **Python `hek` CLI** 到 PATH；不提供 node/npm/npx。**OpenSpec 保留 Node CLI 调用**：Node ≥ 20.19 与 OpenSpec 1.12.0 由 GUI 检测、Python Core 管控（外部前置，不静默安装）；外部必需 Git，语言工具链与 Agent 按需检测引导 |
| 4 | Kit 来源 | 用户侧唯一来源为**随应用内置 Core**；本地 Kit checkout 仅 Kit 维护者隐藏开发开关，不在 GUI 暴露 |
| 5 | 初始化唯一入口 | **仅 Desktop GUI**；无 `hek init`/`hek plan`/无头初始化/公开自动化接口；`onboarding.*` 仅 Desktop 通道 |
| 6 | CLI 保留范围 | 保留非初始化命令：`hek check`、`hek doctor`、`hek repair`、`hek uninstall`、`hek gates`、`hek workspace`（**Python Core CLI**，非 Node）；移除 `hek init`/`hek plan`/`hek ui*`/`hek handoff`/`hek agents` |
| 7 | 浏览器与 HTML 工作台 | 移除 `bin/workbench/**`、`bin/ui.js`、`hek ui`、`hek ui serve`；2.0 直接删除，无兼容层 |
| 8 | 门禁配置审批 | 所有 `gates.yaml` 变更走 plan/confirm/apply 并写回执；禁用默认硬门禁、放宽硬门禁或阈值/参数需摘要绑定审批 |
| 9 | 备份与恢复 | 每次 apply（升级/迁移/卸载/修复/门禁配置）前默认备份到桌面用户数据目录，保留最近 N 次，提供恢复入口；运行时失败仍整体回滚 |
| 10 | 失败语义 | 保持 `apply` 整体回滚；`repair` 逐项应用、单项失败不回滚已成功项，但 UI 明确提示并可借助备份恢复 |
| 11 | 占位符填写 | 提供 **GUI 表单**（已知项目事实字段，写入前预览校验）与 **Agent 交接提示词** 两条路径，均需用户触发 |
| 12 | 打开项目诊断 | 打开项目自动做**只读巡检/诊断**（不写入）；完整 `doctor` 按需或后台只读运行，绝不自动修复 |
| 13 | 无头/CI | 初始化完全禁止无头/CI 方式；CI 只调用非初始化命令（如 `hek check`、`hek gates run`） |
| 14 | 旧用户迁移 | 旧版已初始化项目由新 Desktop 直接接管（升级/修复/卸载）；旧 CLI 文档移除，改为 Desktop 安装与 GUI 使用说明 |
| 15 | Node 命令策略 | **HEK 不再存在任何 Node 命令**：删除 `node`/`npm`/`npx` 入口、`bin/*.js`、npm 分发、`hek ui`/`hek ui serve` 与浏览器工作台；`hek` 为 Python Core CLI。**OpenSpec 保留其 Node CLI 调用**：GUI 检测 Node/OpenSpec 存在性，Python Core 管控；不替换 OpenSpec（§27.2 P0-1） |

**仍待用户后续描述的产品项**：门禁清单/默认阈值（§18.5）、旧 Fitness 自定义规则迁移、团队协作/远程仓库/审批集成/自动更新范围、多语言扩展优先级、Windows/macOS 签名与分发细节、其它新增需求。

---

## 24. 多仓协同模型（v8 定稿）：主仓总体规划 + 单 Agent 跨仓 + 看板

> **状态：按用户决策定稿（取代 v5 草案中“每 unit 独立会话 / 跨仓只读”的设计）。**
> 用户决策：
> 1. 多仓共同开发应在**一个 Agent 会话**下进行；每个参与仓分别在自身仓内创建/维护 SDD（OpenSpec）文档；设**主仓**用于总体规划。
> 2. GUI 使用**看板**呈现工作区协同状态。
> 3. 未接入 HEK 的项目在关联时必须**引导初始化**后再关联。
> 4. 允许**同一项目加入多个 workspace**。
> 5. 为后续 MCP/实时查询**预留扩展缺口**（本期不实现）。
>
> v7 补充决策：
> 6. 主仓允许同时拥有 coordinator change 与 implementation change。
> 7. 审批在 **GUI 内完成**，并在 GUI 内配置审批人信息。
> 8. 主仓标记写入成员 `identity.yaml` 的 membership（随代码提交）。
> 9. 工作区 Agent 会话**仅从主仓启动**。
> 10. 多仓提交保持各仓独立，但**允许在 GUI 内提交**。
> 11. 门禁分为**通用 / 前端 / 后端**三类。
> 12. unit 级契约对多 workspace 生效（不做 per-workspace 覆盖）。
> 13. v1 identity 首次升级/加入 workspace 时自动沿用原 `workspace_id` 升级为 v2 首条 membership。

### 24.1 概念模型

| 概念 | 定义 | 权威位置 |
| --- | --- | --- |
| Workspace（逻辑工作区） | 一组协同开发的 unit；成员可在任意目录/盘符/机器；不要求共同父目录 | 各成员 identity 的 membership + 主仓 coordinator change |
| Primary repo（主仓） | workspace 中承担**总体规划（coordinator）**的 unit；必须是已接入 HEK 的 Git 仓 | 成员 identity 的 `workspaces[].primary: true` |
| Unit repo（参与仓） | 工作区中的每个工程；各自拥有 `.hek/`、`openspec/`、门禁、审批与证据 | 自身仓内 |
| Workspace session（单 Agent 会话） | 从 GUI/主仓启动的跨仓会话，写范围覆盖当前绑定 workspace 的成员仓；仓外、未绑定仓、嵌套仓仍阻断 | 会话绑定 + 环境变量 / guard |
| Board（看板） | GUI 对 workspace 的只读聚合视图：总体规划、各仓 change/任务/门禁/契约/会话/诊断 | 聚合视图，不落盘为权威 |
| Local binding（本机绑定） | GUI 用户数据目录中的 `workspace_id → 成员本机路径` 映射；一台机器可含多个 workspace，项目可出现在多个绑定中 | 本机私有，不提交 |
| Brief（工作区简报） | 每个成员仓 `.hek/state/workspace/<workspace_id>/brief.{json,md}`（gitignored），由绑定 + identity + 契约生成 | 派生缓存，可重建、可 stale 检测 |

**边界原则（保留）**

- 仓库内提交的逻辑事实只有 `identity.yaml`、`openspec/` 与 `governance.json`；**绝对路径永不提交**。
- 不引入中心 workspace 仓或 workspace 根 spec；主仓是**真实 unit 仓**，总体规划以主仓内的 coordinator change 载体存在，仍属于主仓自身 OpenSpec 空间。
- 看板与 brief 都是派生视图，不成为第二状态机/第二任务源；`tasks.md` 仍是唯一任务进度来源，审批/证据仍以各仓文件为准。
- `.hek/fitness/**` 保护和 `apply` 回滚/备份等安全语义不变；workspace 会话不绕过任何仓级门禁。

### 24.2 身份与工作区数据模型（支持多 workspace）

#### 24.2.1 `identity.yaml` v2

项目可加入多个 workspace，主仓标记随成员关系提交：

```yaml
schema_version: 2
kind: harness-unit
unit_id: backend-api            # 项目级稳定唯一 id
unit_kind: backend              # backend | frontend | mobile | library | docs | infra
repo_url: ssh://git@example.com/coil/backend-api.git
owner: team-api

workspaces:                     # 允许加入多个 workspace；至少一条
  - workspace_id: product-x
    primary: true               # 该 workspace 的主仓（每个 workspace 恰好一个）
  - workspace_id: platform-y
    primary: false

publishes:
  - contract: backend-api-http
    artifact: dist/openapi.yaml
    format: openapi-3.1
    version_source: "openapi:info.version"
    breaking_policy: additive-only

consumes:
  - contract: backend-ui-static
    provider_repo: ssh://git@example.com/coil/backend-ui.git
    version: "^1.2.0"
    snapshot: .hek/project/contracts/backend-ui-static.snapshot.json
    verify: "hek workspace compat --contract backend-ui-static"
```

- **兼容 v1（自动升级）**：仅有 `workspace_id: X` 的旧 identity 读取为单条 membership；首次升级/加入 workspace 时由 GUI 迁移计划自动沿用原 `workspace_id` 作为第一条 membership 改写为 v2。`primary` 由 GUI 计划选择（已有主仓则跟随；尚无主仓时按用户选择写入；未确定前报 `workspace.primary-missing`），用户提交 identity 后生效。
- **主仓唯一性**：每个 `workspace_id` 在所有成员中必须恰好有一个 `primary: true`；缺失/多个分别产出诊断 `workspace.primary-missing` / `workspace.primary-duplicate`。
- **`unit_id`**：在单个 workspace 内唯一；同一项目加入多个 workspace 时保持同一 `unit_id`。
- **契约**：`publishes`/`consumes` 保持 unit 级，对该项目所属的**每个 workspace 生效**；本期不做 per-workspace 覆盖（预留后续扩展位）。
- **移除 membership / 更换主仓**：必须走 `plan/apply` 修改 identity；若移除的是主仓且其仍是 workspace 成员，先指定新主仓否则计划 blocked；不自动卸载项目。

#### 24.2.2 本机绑定（GUI 用户数据目录，可多个 workspace）

```json
{
  "schema_version": 1,
  "workspace_id": "product-x",
  "name": "Product X",
  "primary_unit_id": "backend-api",
  "units": [
    { "unit_id": "backend-api", "path": "E:/projects/api", "repo_url": "ssh://git@example.com/coil/backend-api.git" },
    { "unit_id": "backend-ui", "path": "D:/work/web", "repo_url": "ssh://git@example.com/coil/backend-ui.git" }
  ]
}
```

- `primary_unit_id` 必须与 identity 中的 `primary: true` 一致（不一致 → 诊断，要求重新同步/修改 identity）。
- 同一仓库可出现在多个 workspace 绑定中；GUI 项目详情展示“所属工作区”列表。
- 路径移动/更换机器：仅更新本机绑定并重新生成 brief，identity 不变。

#### 24.2.3 每仓简报（按 workspace 分目录，避免多 workspace 冲突）

`<repo>/.hek/state/workspace/<workspace_id>/brief.json`（及 `brief.md`，gitignored）：

```json
{
  "schema_version": 1,
  "workspace_id": "product-x",
  "current_unit_id": "backend-ui",
  "primary_unit_id": "backend-api",
  "binding_digest": "sha256:...",
  "generated_at": "2026-12-24T00:00:00Z",
  "membership": { "primary": false, "other_workspaces": ["platform-y"] },
  "units": [
    { "unit_id": "backend-api", "unit_kind": "backend", "primary": true, "local_path": "E:/projects/api", "repo_url": "...", "kit_version": "1.0.0" },
    { "unit_id": "backend-ui", "unit_kind": "frontend", "primary": false, "local_path": "D:/work/web", "repo_url": "...", "kit_version": "1.0.0" }
  ],
  "contracts": [
    {
      "contract": "backend-api-http", "provider": "backend-api", "consumers": ["backend-ui"],
      "version": "1.4.2", "artifact_path": "E:/projects/api/dist/openapi.yaml",
      "snapshot_path": ".hek/project/contracts/backend-api-http.snapshot.json",
      "verify": "hek workspace compat --contract backend-api-http"
    }
  ],
  "coordinator_change": {
    "unit_id": "backend-api",
    "change_id": "workspace-product-x-plan",
    "path": "openspec/changes/workspace-product-x-plan",
    "status": "in_progress"
  },
  "session": {
    "mode": "workspace",
    "writable_units": ["backend-api", "backend-ui"],
    "rules": "成员仓内可读写；仓外/未绑定仓/嵌套仓阻断；每个仓的 .hek 门禁、审批、fitness 保护与证据仍独立生效"
  },
  "extensions": {}
}
```

- `brief` 是派生缓存：`binding_digest`、identity 摘要、路径存在性、Kit 版本、主仓一致性任一变化 → `stale`，GUI 提示同步；Agent/CLI 不把 stale 路径当事实。
- **多 workspace 仓库**的 `brief.md` 可列出其他 workspace 摘要（`other_workspaces`），当前会话以激活的 `workspace_id` 为准。
- 远端/未 clone 成员：标记 `availability: "remote"`，只有 `repo_url` 与契约声明；看板显示不可本地编辑，Agent 无法写入。

#### 24.2.4 关联、绑定与 Agent 知晓流程

```mermaid
sequenceDiagram
    participant U as 用户
    participant G as Desktop GUI
    participant C as HEK Core
    participant B as 本机绑定（用户数据目录）
    participant R as 各成员仓 .hek/state/workspace
    participant A as Agent（主仓会话）

    U->>G: 新建/打开 workspace，添加任意目录项目
    G->>C: workspace.validate / plan
    C-->>G: 校验结果（是否已初始化 / identity / 主仓 / 契约 / 路径）与诊断
    U->>G: 确认应用关联
    G->>C: workspace.apply-binding
    C->>B: 写入本地 workspace 绑定（支持多 workspace）
    C->>R: 为每个成员生成 {workspace_id}/brief.json + brief.md（gitignored）
    C-->>G: 回执 + 看板刷新
    U->>G: 在主仓启动工作区 Agent
    G->>A: 启动并注入 HEK_WORKSPACE_ID / BINDING / SESSION_SCOPE / PRIMARY_UNIT
    A->>C: hek workspace brief --json
    C-->>A: 主仓/成员/契约/可写范围/coordinator 计划
    A->>C: hek workspace context {target}
    C-->>A: 目标所属 unit 的确定性 context 加载顺序
    A->>A: 按 Skill Route 读取主仓上下文与该目标 unit 上下文
```

### 24.3 单 Agent 跨仓会话

#### 24.3.1 启动与会话范围

- **工作区会话只能从主仓启动**：GUI 仅在 workspace 看板/主仓提供“**启动工作区 Agent**”，cwd/`HEK_SESSION_ROOT` = 主仓根；其他成员仓作为范围内读写目标。不在成员仓单独发起 workspace 会话（成员仓可做单仓会话）。
- 启动时 Core 注入：
  - `HEK_WORKSPACE_ID=<workspace_id>`
  - `HEK_WORKSPACE_BINDING=<本机绑定文件路径>`
  - `HEK_SESSION_SCOPE=workspace`
  - `HEK_SESSION_ROOT=<主仓根>`
  - `HEK_PRIMARY_UNIT=<primary_unit_id>`
  - 可选初始提示词摘要（workspace、主仓、成员列表与各自路径、契约、可写范围、待审批项）。
- **单元会话继续保留**：不注入 workspace 绑定（或用户单独打开某仓）时，沿用原有“仅本仓可写”模式，兼容既有用法与 CI。
- **Agent 启动后的事实来源**：Skill Route 首先运行 `hek workspace brief --json`（优先当前环境 workspace；无环境时由用户/GUI 指定）；随后对每个目标路径运行 `hek workspace context <path>`，逐步加载该目标所属 unit 的 policy/context；简报是索引，不一次性灌入所有 unit 的 `AI.md` 链。
- **上下文预算**：按目标 unit 加载上下文，单任务累计仍受 `MAX_INPUT_BYTES` 约束；workspace brief 作为路由索引，其字节计入规则与多仓上下文缓存前缀策略在实现时明确定义（见 §24.9 开放项）。

#### 24.3.2 Guard 与写入边界（修订 I14）

- 新增/修订判定：
  - **workspace 会话**（绑定 + `HEK_SESSION_SCOPE=workspace`）：目标路径的 Git top-level 必须是当前 workspace 的已绑定成员仓之一；目标不得位于另一 Git 仓内（嵌套阻断）；目标仓必须有合法 harness 根（`.hek/VERSION` + policy）。
  - **unit 会话**（无 workspace 绑定）：维持原规则——目标仓根必须等于会话根。
  - 无论哪种会话：`harness.mismatch`、`unit.nested`、policies 的 `writable_paths`、`.hek/fitness/**` 保护、计划快照/审批/门禁均继续生效。
- guard 诊断新增/调整：`boundary.outside-workspace`（blocked）、`workspace.binding-stale`（warning/blocked，按操作类型）、`workspace.primary-mismatch`（blocked）；原有 `boundary.cross-repo` 仅在 unit 会话或跨 workspace 会话时使用。
- 说明：guard 仍是防止误写的机械门禁，不是对抗本机恶意进程的安全沙箱；绑定文件由 GUI/用户控制，Core 校验其与 identity/路径事实一致。

```mermaid
flowchart TD
    A["Agent 工具写入目标路径 X"] --> B["hek workspace guard --path X --session-root 主仓根"]
    B --> C["读取 HEK_SESSION_SCOPE / HEK_WORKSPACE_BINDING / brief"]
    C --> D{"会话模式"}
    D -->|unit| E{"X 的 Git top-level == 会话根？"}
    E -->|否| F["blocked(2)：boundary.cross-repo / harness.mismatch"]
    E -->|是| OK["继续仓级策略 / 保护 / 审批 / 门禁校验"]
    D -->|workspace| G{"X 的 Git top-level ∈ 当前绑定成员仓？"}
    G -->|否| H["blocked(2)：boundary.outside-workspace"]
    G -->|是| I{"目标仓 harness 根合法？<br/>.hek/VERSION + agent-policy.yaml"}
    I -->|否| J["blocked(2)：harness.mismatch / unit.no-harness"]
    I -->|是| K{"路径位于成员仓内且非嵌套？"}
    K -->|否| L["blocked(2)：unit.nested"]
    K -->|是| OK
    OK --> M["允许写入（每仓独立门禁/审批/证据仍生效）"]
```

#### 24.3.3 多仓 SDD 文档与流程

```text
工作区总体规划（主仓 coordinator change；主仓可另有本地 implementation change）
  ├─ openspec/changes/<workspace-plan-id>/          # coordinator change
  │    proposal.md   # 总体范围、参与仓、契约与里程碑
  │    design.md     # 总体架构、跨仓契约、任务拓扑、风险与验证
  │    tasks.md      # 跨仓任务分组（引用/派生各仓任务）
  │    governance.json (workspace.role=coordinator, workspace_id, primary_unit_id, related_changes)
  │    approval.json # GUI 内完成的主仓总体计划审批（摘要绑定 coordinator 产物）
  │
  ├─ 主仓实现（如主仓也写代码/契约）：
  │    openspec/changes/<main-change>/              # implementation change（与 coordinator 并存）
  │      proposal/specs/design/tasks/approval/.../sync/archive
  │
  ├─ 参与仓 A：openspec/changes/<change-a>/ (proposal/specs/design/tasks/approval/execution/review/sync/archive)
  ├─ 参与仓 B：openspec/changes/<change-b>/ (...)
```

```mermaid
flowchart TD
    U["用户：在主仓启动工作区 Agent"] --> P["主仓 coordinator change<br/>总体规划 proposal / design / tasks"]
    P --> PA["主仓审批中心（MVP 单人审批）"]
    PA -->|通过| IMPL["同一 Agent 会话：按依赖跨仓实现"]
    IMPL --> A["参与仓 A：本地 OpenSpec change + spec"]
    IMPL --> B["参与仓 B：本地 OpenSpec change + spec"]
    IMPL --> M["主仓 implementation change（如主仓也实现）"]
    A --> GA["A 仓：审批 → gates（通用/前端/后端）→ sync/archive"]
    B --> GB["B 仓：审批 → gates → sync/archive"]
    M --> GM["主仓：审批 → gates → sync/archive"]
    GA --> CO["coordinator 检查所有成员完成 → 归档"]
    GB --> CO
    GM --> CO
    A -.->|"related_changes / derived_from"| P
    B -.->|"related_changes / derived_from"| P
    M -.->|"related_changes"| P
```

1. **主仓总体规划**：Agent 在工作区会话中于主仓创建 coordinator OpenSpec change（`role: coordinator`，`primary_unit_id` 指向主仓）；总体 plan 不要求行为 spec，可设 `skip_specs: true`。主仓允许同时拥有 **coordinator change + implementation change** 两个 change：总体计划放 coordinator，主仓自身代码/行为变更放 implementation（若主仓仅做协调可不建 implementation）。
2. **各仓本地 SDD**：每个参与实现/配置/测试/契约的 unit 在**自身仓**创建独立 implementation change，并至少一份本地 `specs/**/*.md`（保持现有 I15 精神）；每份 spec 只描述本仓行为边界；通过 `governance.workspace.related_changes` 引用 coordinator 与其他成员 change，`derived_from` 指向协调者/上游。
3. **审批（GUI 内）**：coordinator 总体计划在主仓审批；主仓 implementation 与每个成员 change 在各自仓审批；摘要各自绑定，互不替代。所有审批经 GUI 审批界面完成（审批人信息在 GUI 配置，详见 §24.10）；Agent/CLI 不提供直接写入审批的公开入口。
4. **Apply**：同一 Agent 会话按依赖顺序跨仓实现；每完成一个任务，在该任务所属仓写 `execution-evidence.json`；单仓内可并行/串行，跨仓集成由 coordinator 记录；每仓 gate/测试单独运行；不允许 fork/复制别仓 spec 替代本仓 spec。
5. **Verify / Sync / Archive**：每个参与仓独立完成 `REVIEW → SYNC → ARCHIVE`；主仓 coordinator change 仅在**所有参与仓全部达到门禁/归档条件**后归档（coordinator 看板/门禁检查 `governance.workspace.related_changes` 引用的各仓状态）。
6. **工作区根**：若成员仓有共同物理父目录，该目录仍不得出现 `openspec/`、`specs/`、`.hek/` 或 `workspace-spec.md`；总体规划只在主仓的 OpenSpec 空间内。
7. **契约变更**：provider 修改契约并递增版本/打 tag；consumer 更新 `consumes.version` 与 snapshot；协调者 change 记录 `contracts{from_version,to_version,breaking,deprecation_until,verification}`；breaking 仍需弃用窗口与验证证据（I9）。

#### 24.3.4 多仓提交策略（已定：各仓独立 + GUI 允许提交）

- **保持各仓独立提交**：不做跨仓原子提交、不自动 commit/push；每个成员仓的 Git 历史、hooks、分支独立。
- **GUI 内提交**（详见 §24.11）：Agent 工作区会话产生跨仓改动后，用户可在 GUI 看板/变更视图中按仓查看 diff、选择文件、填写提交信息并提交；也可只查看待提交状态。
- 提交操作仍遵循各仓 Git 配置/hooks；不绕过 `--no-verify`；不自动 push（push 不在本期范围，后续可扩展）。

### 24.4 对现有 1.0.0 联邦模型不变量/诊断的修订

| 原规则/不变量 | v6 修订 | 说明 |
| --- | --- | --- |
| “每个 unit 独立开启 Agent 会话，会话根必须是 unit 仓根” | 保留为默认/兼容模式；**新增显式 workspace 会话**，允许在绑定成员仓之间读写 | 由 GUI/绑定显式授权；不改变 unit 会话行为 |
| I14：目标路径 Git 根必须等于承载它的 harness 根（会话根） | workspace 会话下：目标仓根必须 ∈ 当前 workspace 已绑定成员；unit 会话仍要求等于会话根；嵌套/仓外始终 blocked | 新增 `boundary.outside-workspace` 等诊断 |
| I15：每个参与 unit 有且仅有一个本地 change 引用 + 至少一份本地 spec | 每个成员 unit 至多一个 **implementation change**（至少一份本地 spec）；**主仓允许额外有一个 coordinator change**（总体计划，可无 spec），即主仓可同时拥有 coordinator + implementation 两个 change | 已确认允许；校验需区分 role 并允许主仓双 change |
| identity 单一 `workspace_id` | v2 `workspaces[]` 成员列表；允许同一项目加入多个 workspace | 兼容 v1 单值读取并自动升级为 v2 首条 membership；主仓由 `primary: true` 标记写入 identity |
| `workspace.mixed`：一次调用只允许一个 workspace_id | 支持多 membership；`discover/verify/status/brief` 接收 `--workspace <id>` 或绑定自动选择；未指定时按成员关系分组或列出多个 workspace，不再简单 blocked | 多 workspace 成员按 workspace 投影 |
| 契约图按全量 unit 聚合 | 按 workspace 成员投影；unit 级 publishes/consumes 在各成员 workspace 生效 | 已确认对多 workspace 生效；per-workspace 覆盖不在本期 |
| `workspace route` 在父目录生成路由文档 | 保留同父目录场景；跨目录/主仓模式使用本机绑定 + brief + 看板，**不向 unit 仓根写路由文档** | 主仓本身是 unit，不覆盖其根入口 |
| 写入边界 = 单仓 | workspace 会话内可跨成员仓；每仓仍受 policy/审批/gates/fitness 保护 | 保护/审批不合并 |
| 看板/视图 | GUI 看板只读聚合 OpenSpec/证据/回执；不新增状态机或任务检查框 | `tasks.md` 仍是唯一任务进度源 |

**新增诊断码（草案）**：`workspace.primary-missing`、`workspace.primary-duplicate`、`workspace.primary-mismatch`、`workspace.membership-invalid`、`workspace.duplicate-membership`、`workspace.binding-stale`、`workspace.path-missing`、`boundary.outside-workspace`、`coordinator.missing`、`coordinator.multiple`、`coordinator.incomplete`、`brief.stale`。

### 24.5 GUI 看板（Board）设计

看板是选定 workspace 的聚合工作台，只读展示 + 触发计划/操作：

| 面板 | 内容 | 数据来源 |
| --- | --- | --- |
| 工作区头部 | workspace_id、主仓、成员数/健康状态、Kit 版本一致性、诊断（primary/identity/契约/路径/brief stale） | 投射/校验、本机绑定 |
| 总体规划 | 主仓 coordinator change 与主仓 implementation change 列表（proposal/design/tasks/审批/门禁/归档状态）、任务进度、打开按钮 | 主仓 OpenSpec + governance/evidence |
| 成员仓 | 每仓：Kit 版本、当前 changes（阶段/审批/任务进度/门禁）、门禁配置摘要（按通用/前端/后端分组）、路径状态、关联 identity 摘要 | 各仓 OpenSpec/回执/门禁报告 |
| 审批中心 | 待审批 change/设计包列表（含主仓 coordinator 与各仓 change）、审批人信息与当前审批状态、进入 GUI 审批界面；审批人配置入口；**MVP 为单人审批**，团队审批入口/模式保留口径后续迭代 | approval.json/governance/审批人配置 |
| 门禁视图 | 按 **通用 / 前端 / 后端** 三类展示各仓启用门禁、上次运行结果、失败项与补救；逐仓执行与汇总 | 各仓 gates 报告 + 门禁目录 |
| 契约图 | provider/consumer 拓扑、版本与声明范围、compat 状态、breaking 标记 | identity + projection + compat 证据 |
| 提交 | 各仓未提交变更摘要（文件数/分支/是否有待提交），每仓“查看 diff / 提交”入口；“全部已提交/待提交”分组 | 各仓 Git 状态 |
| 会话 | 当前/历史工作区 Agent 会话（绑定 workspace、启动仓=主仓、时间、状态）；“启动工作区 Agent（主仓）/ 在单仓启动 / 打开项目” | Core 会话记录（本地） |
| 操作 | 添加成员/初始化并关联、修改主仓、移除关联、重新定位路径、同步 brief、运行 workspace verify/compat/聚合门禁 | `plan → confirm → apply` 或只读命令 |

- **看板状态语义**：成员 `未接入/待初始化`、`已接入正常`、`版本滞后`、`路径缺失`、`漂移`；change 阶段直接取 OpenSpec/HEK 门禁结果；不引入看板私有状态。
- **聚合门禁**：看板可提供“运行工作区门禁”，实际逐仓调用各仓 `gates.run` 并按通用/前端/后端三类汇总结果（不合并门禁逻辑）；主仓额外检查 coordinator 关联完整性。
- **跨仓变更视图**：按 workspace 聚合各仓 change 与 related_changes，显示谁在等谁、缺失/漂移/未审批项、待提交文件；点击进入各仓详情。
- **审批与提交入口**：看板直接提供 GUI 审批（§24.10）与 GUI 提交（§24.11）入口，不跳转外部 CLI。

```mermaid
flowchart LR
    ID["各仓 identity.yaml + memberships"] --> CORE["Core workspace 聚合/校验"]
    BIND["本机绑定（多 workspace）"] --> CORE
    STATE[".hek 状态 / brief / 回执 / 门禁配置"] --> CORE
    OPS["openspec changes / tasks / governance / 证据"] --> CORE
    GATES["gates 报告 / compat 证据"] --> CORE
    GIT["各仓 Git status / diff"] --> CORE
    CORE --> BOARD["GUI 看板<br/>头部 / 总体规划 / 成员 / 审批 / 门禁 / 契约 / 提交 / 会话"]
    BOARD --> ACT["动作：主仓启动 Agent / 审批 / 提交 / 运行门禁 / 关联管理"]
    ACT --> CORE
```

### 24.6 未接入项目关联（引导初始化）

1. 在 GUI 工作区中“添加项目”选择任意目录 → Core 只读巡检：
   - 非 Git 仓库 → 阻断并引导选择正确目录/`git init`；
   - 未接入 HEK → 显示“未接入”，主按钮 **“初始化并关联”**：进入初始化向导（§23.4），预填：
     - `workspace_id` = 当前工作区；
     - `unit_id`（默认目录名/可改）、`unit_kind`（按构建文件推导/可改）；
     - `primary` 选项（若工作区尚无主仓，建议设为候选；已有主仓则默认 false）；
     - Tier/Agent/门禁配置；
     - 若是旧布局 → 先走迁移向导。
   - 初始化 `plan/apply/check` 成功后，写入 identity v2 membership 并生成本机绑定与 brief；若初始化被阻断/失败，项目保持“待初始化”，不加入 workspace 会话可写范围。
2. 已接入项目：校验 identity 兼容（v1 自动升级计划：沿用原 `workspace_id` 作为 v2 首条 membership，按用户选择设置 `primary`）→ 添加 membership（plan/apply，修改 identity 需用户提交）→ 写入绑定/简报。
3. 已在其他 workspace 的项目：保留既有 membership，新增一条 `workspace_id` 条目；若用户在另一个工作区设为主仓，不改变原 workspace 的主仓。
4. 不做“未接入的只读影子成员”：避免无 identity、无 guard、无门禁的假关联；项目列表可显示待初始化项，但 Agent workspace 会话不包含它。

### 24.7 多 Workspace 成员关系细节

- 一个项目（identity）可列多个 workspace；每个 workspace 独立维护主仓、绑定、brief、看板、契约投影、会话选择。
- Agent 会话一次只激活一个 workspace（`HEK_WORKSPACE_ID` / 绑定）；brief 可提示其他 workspace 存在，但不会自动扩大当前会话写范围。切换到其他 workspace 需从 GUI 打开对应看板/会话。
- 同一项目在不同 workspace 的 primary 标记互不影响；每个 workspace 恰好一个 primary。
- `unit_id` 全局稳定；若两个 workspace 需要隔离的显示名/角色，可在本机绑定中附加显示元数据（不进入 identity 权威）。
- 契约是 unit 级声明，对项目所属的**所有 workspace 生效**（已定）；本期不提供 per-workspace 覆盖，后续如需再扩展。

```mermaid
flowchart TD
    R["项目 repo: identity.yaml<br/>workspaces: product-x, platform-y"] --> L["GUI 本机绑定"]
    L --> BX["binding product-x<br/>（主仓=api，成员=web/api）"]
    L --> BY["binding platform-y<br/>（主仓=web，成员=web/ops）"]
    BX --> RX["web .hek/state/workspace/product-x/brief"]
    BX --> RY["api .hek/state/workspace/product-x/brief"]
    BY --> RWX["web .hek/state/workspace/platform-y/brief"]
    RX --> SX["Agent 会话（激活 product-x）<br/>可写 product-x 成员"]
    RWX --> SY["Agent 会话（激活 platform-y）<br/>可写 platform-y 成员"]
    SX -.->|一次仅激活一个 workspace| SCOPE["会话写范围互不扩大"]
    SY -.-> SCOPE
```

### 24.8 MCP / 实时查询扩展预留

本期**不实现** MCP 服务，只预留稳定扩展点：

- Core 同一 JSON-RPC API 是唯一逻辑源；未来新增 `adapters/mcp` 时只做只读工具包装（如 `workspace.brief`、`workspace.status`、`contracts.read`、`gates.status`、`change.status`），可选受控写操作仍走 `plan/apply`。
- `brief.json` 顶层保留 `extensions`（对象）与 `schema_version`，新增字段遵循向后兼容；Agent 仍以 Skill + CLI + 文件为基本链路，MCP 缺失时功能不降级。
- `app.handshake` 的 `capabilities` 预留 `workspace_mcp: false` 等能力位；GUI 后续可启动本地 MCP 进程并注入 Agent 配置，不改变身份/绑定/证据权威。
- 不把业务判定/门禁逻辑搬进 MCP 或 GUI。

### 24.9 决策记录与剩余开放项（v7）

**已定决策**

| # | 议题 | 结论 |
| --- | --- | --- |
| 1 | 主仓 coordinator change 形式 | 复用 OpenSpec change；主仓**允许同时拥有 coordinator change + implementation change** |
| 2 | 审批层级与方式 | coordinator 在主仓审批、各成员 change 在各自仓审批，互不替代；**审批在 GUI 内完成，审批人信息在 GUI 配置**（§24.10）；**MVP 先做单人审批**，团队审批后续迭代，保留同一口径（`approval_mode`/`approvers[]`/`min_approvals`/`required_roles`/`scopes`） |
| 3 | 主仓标记 | 写入各成员 `identity.yaml` 的 `workspaces[].primary: true`，随代码提交；更换主仓走 `plan/apply` |
| 4 | 工作区会话启动 | **仅从主仓启动**；单仓会话仍保留用于单仓任务 |
| 5 | 多仓提交 | 各仓独立提交；**允许在 GUI 内提交**；不自动提交/push（§24.11） |
| 6 | 门禁分类 | **通用 / 前端 / 后端**三类；前端/后端再按栈细分并预留扩展（§18.1） |
| 7 | 契约作用域 | unit 级契约对项目所属**所有 workspace 生效**；不做 per-workspace 覆盖 |
| 8 | v1 identity 迁移 | 自动升级为 v2，沿用原 `workspace_id` 作为第一条 membership；primary 按 GUI 选择写入 |

**剩余开放项（不影响主体实施）**

1. **远端成员**：未 clone 的成员在看板仅显示契约/只读信息，还是允许远程路径/容器内路径？默认仅只读声明、不可编辑。
2. **上下文预算与缓存**：workspace brief 的字节计入规则，以及多仓上下文切换时的稳定前缀/缓存命中策略。
3. **审批可信级别细化**：本地确认 / OS 重新认证 / 本地签名密钥 / 未来 SSO 的默认组合（见 §24.10 信任模型）。
4. **GUI 提交辅助**：是否提供统一分支命名建议、跨仓建议提交顺序或 commit message 模板（不改变各仓独立提交）。
5. **push 与远程操作**：本期不包含 push/pull/PR 创建；后续可评估。
6. **OpenSpec Node CLI（已定，非开放项）**：保留 OpenSpec 的 Node CLI 调用；GUI 检测 Node/OpenSpec 存在性；Python Core 管控。HEK 自身仍不提供 node/npm/npx 命令；详见 §27.2 P0-1。

### 24.10 GUI 内审批与审批人配置（v8：MVP 单人审批）

> **P0-6 定稿补充（§27.2）**：审批中心统一覆盖 `design`、`coordinator`、`gate_config`、`fitness_change`、`production` 五类；旧 `FITNESS_CHANGE_APPROVAL_*` 环境变量 2.x 只读兼容并输出弃用警告，3.0 移除；新审批只认 GUI 生成的摘要绑定 v2 记录。

#### 24.10.1 设计目标与 MVP 范围

- 审批**只在 GUI 内完成**；Agent/CLI 不能自批；审批结果仍是绑定摘要的 `approval.json` 证据，供 `check_phase` 校验。
- 审批人信息在 GUI 内配置（每个仓库/工作区可见），审批记录携带审批人身份、角色、时间、渠道与摘要。
- 多仓各自独立审批；主仓 coordinator 审批使用主仓审批人配置；看板统一展示待审批项与审批状态。
- **MVP（本期）采用单人审批**：每个审批对象（change/design/coordinator/生产等）只需 **1 位授权审批人**确认；审批人从已配置且启用的审批人中选择 1 人。
- **团队审批后续迭代**：多审批人/按角色组合/最小人数/会签或并行审批等后续实现；本期不实现多人收集 UI，但**保留口径**：`approval_mode`、`approvers[]`、`min_approvals`、`required_roles`、`scopes`、`approval_id`、`approver_config_digest` 等字段与术语从第一版沿用，后续不重命名、不破坏既有记录（详见 §24.10.6）。

#### 24.10.2 审批人配置

**仓库级配置文件（项目事实，随仓库提交）**：`.hek/project/approval.yaml`

```yaml
schema_version: 1
approval_mode: single          # MVP 仅支持 single；team 保留（后续迭代）
approvers:
  - id: alice
    name: Alice Zhang
    email: alice@example.com
    roles: [tech-lead, architect]
    scopes: [design, coordinator, gate_config, fitness_change, production]   # 可审批范围
    enabled: true
  - id: bob
    name: Bob Li
    email: bob@example.com
    roles: [security-lead]
    scopes: [fitness_change, production]
    enabled: true
policy:
  design:
    required_roles: [tech-lead]     # 保留口径：团队审批时按角色校验
    min_approvals: 1                # MVP 固定为 1；团队审批后续可 >1
    allow_self_approval: false
    require_local_reauth: true
  coordinator:
    required_roles: [architect]
    min_approvals: 1
    allow_self_approval: false
  gate_config:
    required_roles: [architect]     # 禁用默认硬门禁 / 放宽阈值等高风险配置
    min_approvals: 1
    allow_self_approval: false
  fitness_change:
    required_roles: [security-lead]
    min_approvals: 1
  production:
    required_roles: [tech-lead, security-lead]
    min_approvals: 1                # MVP 单人；团队迭代时设为所需人数并逐个收集
```

- **存放与修改**：每仓 `.hek/project/approval.yaml`（项目事实）；只能通过 GUI 的“审批人配置”经 `plan/apply` 修改并写回执/审计记录；项目 Agent 不得直接编辑（建议纳入受保护/治理路径校验，至少 `check_agent_policy`/工作流限制）。工作区看板可批量编辑/同步各仓配置，但逐仓应用与回执。
- **本机操作人绑定（GUI 用户数据，不提交）**：当前使用人/默认审批人 profile、可选的本地签名密钥或 OS 凭据引用；审批时只能选择已配置且 `enabled` 的审批人。
- **MVP 校验规则**：`approval_mode` 必须为 `single`；每个审批对象只选择 1 位审批人，校验该审批人已配置/启用、具备所需角色与 scope、非自审批（若 policy 禁止）、满足摘要与配置摘要一致；`min_approvals > 1` 或 `approval_mode: team` 在本期被 GUI 禁用并提示“团队审批后续迭代”，但配置字段与记录结构保留。
- **兼容**：`approval.yaml` 缺失时，GUI 引导先配置审批人（不能批准）；旧版本已有 `approval.json`（v1）仍可被 `check_phase` 读取（只读兼容），新审批一律写 v2（§24.10.3）。

#### 24.10.3 审批记录 `approval.json` v2

```json
{
  "schema_version": 2,
  "status": "approved",
  "approval_mode": "single",
  "channel": "desktop-gui",
  "approval_id": "gui-<uuid>",
  "at": "2026-12-24T10:00:00Z",
  "actor": "alice",
  "source": "hek-desktop",
  "approvers": [
    {
      "id": "alice",
      "name": "Alice Zhang",
      "email": "alice@example.com",
      "roles": ["tech-lead", "architect"],
      "scopes": ["design", "coordinator"]
    }
  ],
  "approver_config_digest": "sha256:...",
  "artifacts": {
    "requirement-reflection.json": "sha256:...",
    "context-pack.md": "sha256:...",
    "impact-analysis.md": "sha256:...",
    "context-impact.json": "sha256:...",
    "proposal.md": "sha256:...",
    "specs/<capability>/spec.md": "sha256:...",
    "design.md": "sha256:...",
    "tasks.md": "sha256:..."
  },
  "attestation": {
    "method": "local-confirm | os-reauth | signature",
    "signature": null,
    "device": "desktop-session-id",
    "note": "本地 GUI 确认；签名/SSO 为后续增强"
  }
}
```

- **MVP**：`approval_mode` 为 `single`，`approvers` 长度恒为 **1**；`actor` = `approvers[0].id`（兼容旧阅读器/审计）。团队审批迭代时 `approval_mode` 改为 `team`，`approvers[]` 承载多位审批人，`min_approvals` 对应所需人数，**不改变字段名与记录结构**。
- `check_phase.py` / `check_change_workspace.py` 校验：schema、`approval_mode` 与 policy 一致、`approvers` 数量满足 policy（MVP 必须恰好 1）、每位审批人来自配置且 `enabled`、具备所需角色/scope、非自审批、`approver_config_digest` 与当前配置一致、`artifacts` 摘要与当前产物一致；契约变化导致摘要不匹配 → 审批失效，需 GUI 重新审批。
- 保留 `actor`/`source`/`approval_id` 供既有阅读器与审计兼容；旧 v1 approval 读取兼容，新写入必须 v2 + `channel=desktop-gui`。

#### 24.10.4 GUI 审批流程（MVP 单人）

1. Agent 在会话中完成提案/设计/任务，运行 `check_design` 与阶段门禁自检；看板/变更详情显示“待审批”。
2. 用户在 **审批中心**（看板或仓库 change 详情）打开审批对话框：展示推荐方案、范围/非目标、拓扑/流程、接口数据、风险、编号确认项与当前产物摘要。
3. 用户选择**一位审批人**（默认 = 本机当前操作人；可切换为配置中其他授权审批人）→ GUI 校验审批人信息与 policy → 按策略要求执行本地确认/OS 重新认证/本地签名 → Core 服务端**重新计算摘要**并确认与对话框展示一致 → 写入 `approval.json` v2（`approvers` 单元素）、事件/审计记录 → 刷新门禁状态。
4. 任何产物修改（design/spec/tasks/context-impact 等）使摘要变化 → 审批自动失效（CONTRACT_CHANGED），必须重新经 GUI 审批。
5. `approve_design.py` 从公开 CLI 移除，降为 Core 内部实现（由 GUI 调用）；Agent/其他 CLI 通道不能创建新审批。

```mermaid
sequenceDiagram
    participant U as 用户
    participant A as Agent / 变更产物
    participant G as GUI 审批中心
    participant C as HEK Core（审批校验/摘要）
    participant P as 项目仓库 .hek

    A->>P: 生成 proposal / design / tasks / context-impact 等
    A->>C: check_design + check_phase DESIGN 自检
    C-->>G: 待审批项（产物摘要、确认项、审批人配置）
    U->>G: 打开发起审批，选择一位审批人（MVP）
    G->>C: approval.preview(change)
    C-->>G: 当前产物摘要 + policy 校验结果
    U->>G: 确认（可选 OS 重新认证 / 本地签名）
    G->>C: approval.apply(change, approver_id, attestation, plan_id)
    C->>C: 重算摘要；校验审批人 / policy / 非自审批 / 配置摘要
    C->>P: 写入 approval.json v2（approvers 单元素）+ 事件/回执
    C-->>G: 批准成功 / 摘要变化需重审
    G-->>U: 刷新审批状态与看板
```

#### 24.10.5 信任模型与边界

- GUI 审批是**本机桌面应用内的审批人声明 + 摘要绑定**；审批人信息来自配置并由用户选择，不天然等同于强身份认证。
- 中高风险（`regulated` / production / fitness 变更）建议在 GUI 配置中启用 `require_local_reauth: true` 与可选本地签名（如 OS keychain 保护的 Ed25519 密钥）；`attestation.method` 记录实际强度。
- 团队级 SSO/外部审批系统对接属后续扩展；脚本证明的是证据完整性与摘要一致，而非网络身份。团队审批迭代后，每位审批人可各自产生一条 attestation 记录并汇总到 `approvers[]`/`attestations[]`（扩展字段按口径保留）。

#### 24.10.6 团队审批后续迭代口径（保留）

- **保留术语**：审批中心、审批人信息、审批人配置（`approval.yaml`）、审批记录（`approval.json` v2）、审批模式（`approval_mode`）、审批人（`approvers[]`）、最小审批人数（`min_approvals`）、所需角色（`required_roles`）、审批范围（`scopes`）。
- **预留扩展**：`approval_mode: team`（后续启用）、`approvers[]` 多元素、按角色/人数策略、并行或顺序会签、每人独立 `attestation`（可扩展为 `attestations[]`）、审批人/角色来自同一目录与配置摘要；MVP 写入的记录可被团队版校验器原样读取。
- **后续迭代不改**：`schema_version` 内的既有字段名、审批摘要绑定方式、`approval.yaml` 配置结构、审批中心入口与看板/门禁展示口径。

### 24.11 GUI 内提交（v7）

- **范围**：仅工作区成员仓/已打开项目仓库；保持各仓独立提交，不做跨仓原子提交。
- **GUI 流程**：
  1. 看板/项目页展示各仓待提交状态（分支、已修改/未跟踪/已暂存文件数）。
  2. 打开“提交”对话框：按仓分栏；查看文件清单与 diff（可按文件选择是否纳入）；填写提交信息（可选模板/关联 change id）；显示作者身份（读取仓库 `git config user.name/email`，缺失时在 GUI 提示配置或使用本机 Git 设置）。
  3. 点击“提交此仓”→ Core 通过受管 Git 执行提交（尊重 hooks；不默认 `--no-verify`、不自动 amend/reset/force）→ 返回 commit hash 与结果；更新看板状态。
  4. 多仓时可依次分别提交（每仓独立 hash/结果），某仓失败不影响其他仓已提交结果，可重试失败仓。
- **不做**：自动提交、自动推送（push/PR 不在本期）、跨仓合并/回滚策略自动化；不代替各仓门禁/审批。
- **记录**：提交结果可在桌面本地会话日志/看板显示；不新增仓库内权威状态文件；若需要审计可记录事件（非必需）。
- **API**：`git.status`、`git.diff`、`git.commit`（单仓）、`workspace.commit.plan/summary`（聚合只读）；全部经 Core 校验成员范围与路径安全。

```mermaid
sequenceDiagram
    participant U as 用户
    participant G as GUI 提交面板 / 看板
    participant C as HEK Core（git.*）
    participant R as 成员仓 Git

    U->>G: 打开某仓提交面板
    G->>C: git.status / git.diff(repo)
    C->>R: git status / diff
    C-->>G: 分支、变更文件、作者配置
    U->>G: 选择文件 / 填写提交信息 → 提交此仓
    G->>C: git.commit(repo, files, message)
    C->>R: git add + commit（尊重 hooks；不 --no-verify / 不 push）
    R-->>C: commit hash 或错误
    C-->>G: 提交结果；刷新待提交状态
    G-->>U: 展示结果（多仓逐个独立提交）
```

## 25. Mermaid 图表索引

本文档包含以下 Mermaid 图（共 30 幅），覆盖现有基线机制与重构后的运行机制：

| # | 章节 | 图类型 | 内容 |
| --- | --- | --- | --- |
| 1 | §2.2 | flowchart | 现有初始化 / 升级 / 检查 / 卸载 / 修复机制总览 |
| 2 | §2.4.4 | flowchart | 现有上下文解析、缓存指纹与命中率流程 |
| 3 | §2.8.1 | flowchart | 现有工作区联邦投影与命令机制 |
| 4 | §3.1 | flowchart | 现有代码运行架构（CLI → 脚本 → OpenSpec/资产） |
| 5 | §17.1 | flowchart | 重构后 Desktop / Core / 目标仓库 / 外部工具逻辑拓扑 |
| 6 | §18.4 | flowchart | 门禁解析、过滤、执行与聚合判定 |
| 7 | §19.1 | sequenceDiagram | GUI 门禁配置流程（catalog → plan → apply） |
| 8 | §19.2 | sequenceDiagram | 门禁执行流程（resolver → runner → 聚合报告） |
| 9 | §19.3 | sequenceDiagram | GUI 唯一初始化入口的接入/升级流程 |
| 10 | §19.4 | flowchart | 生命周期治理流程（Explore → Archive + 门禁/证据） |
| 11 | §20.1 | stateDiagram-v2 | 通用操作状态（Onboarding/Repair/Gates/Uninstall） |
| 12 | §20.2 | stateDiagram-v2 | Desktop 与 Core 子进程连接状态 |
| 13 | §20.3 | stateDiagram-v2 | 项目门禁配置生命周期 |
| 14 | §20.4 | stateDiagram-v2 | 单个门禁执行状态 |
| 15 | §20.5 | stateDiagram-v2 | 变更生命周期状态（含契约漂移/审批失效） |
| 16 | §20.6 | stateDiagram-v2 | GUI 初始化向导状态 |
| 17 | §23.4 | flowchart | 桌面端打开项目与五步接入向导 |
| 18 | §23.5 | flowchart | 升级与版本/内容漂移判定流程 |
| 19 | §23.6 | flowchart | 卸载只读计划 → 确认 → 删除/保留流程 |
| 20 | §23.7 | flowchart | 诊断 → 修复预览 → 逐项修复 → 重诊断流程 |
| 21 | §23.9 | sequenceDiagram | Desktop ↔ Core 子进程 JSON-RPC 运行机制 |
| 22 | §24.2.4 | sequenceDiagram | 工作区关联、本机绑定、brief 生成与 Agent 知晓 |
| 23 | §24.3.2 | flowchart | 单仓/工作区会话的 guard 写入边界判定 |
| 24 | §24.3.3 | flowchart | 主仓 coordinator 与各仓本地 SDD 协作流程 |
| 25 | §24.5 | flowchart | 看板数据聚合与操作入口 |
| 26 | §24.7 | flowchart | 同一项目加入多个 workspace 的绑定/brief/会话隔离 |
| 27 | §24.10.4 | sequenceDiagram | GUI 审批流程（MVP 单人审批 + 摘要绑定） |
| 28 | §24.11 | sequenceDiagram | GUI 按仓独立提交流程 |
| 29 | §27.2 P0-1 | sequenceDiagram | GUI 检测 Node/OpenSpec + Python Core 管控 OpenSpec Node CLI |
| 30 | §27.2 P0-8 | flowchart | 2.0 一次性强制迁移流程（preflight → 备份 → 计划 → 应用 → 检查/回滚） |

> 说明：所有新增加图均使用 Mermaid 标准语法（flowchart / sequenceDiagram / stateDiagram-v2）；不含 HTML 页面或 WebView 渲染依赖。

---

## 26. 重构需求完整审视（v11；P0/P1 已在 §27 给出方案与选型）

> 说明：以下为审视时的原始缺口记录；P0/P1 的最终方案、用户选型与交付物见 §27。

> 本节对 §15–§25 的重构需求做纵向一致性审视，回答三个问题：**需求是否覆盖完整？文档是否存在冲突/遗漏？实施前还必须补什么？** 结论：大方向自洽，但仍有 **8 项 P0 级缺口** 必须在进入开发前关闭，尤其是 OpenSpec 与“零 Node”的调用面、无 Desktop 环境的 `hek` 分发、Schema/迁移契约和门禁链路切换。

### 26.1 需求覆盖矩阵

| # | 用户需求 | 文档落点 | 覆盖状态 | 尚存缺口 |
| --- | --- | --- | --- | --- |
| 1 | 拆分为 Part 1 本体 + Part 2 GUI 桌面端 | §15.1、§16、§17 | ✅ 覆盖 | Desktop 模块级交互/窗口规格未细化 |
| 2 | GUI 桌面化（Win/mac），舍弃 HTML | §15.2、§17.3、§23.11 | ✅ 覆盖 | 打包/签名/公证/自动更新细节待定 |
| 3 | 不再有 Node 命令 | 顶部效力范围、§7.2、§15.3、§17.3、§23.11 | ⚠️ 基本覆盖 | **OpenSpec 是 Node 工具**；内部承载 vs 彻底零 Node 未决（P0） |
| 4 | 明确项目结构、拓扑、流程、状态图 | §16、§17、§19、§20、§24、§25、§27（30 幅 Mermaid） | ✅ 覆盖 | 建议补 API 全量表与迁移流程图 |
| 5 | 门禁分通用/前端/后端，再按 Java/Python/Vue/React 细分，预留扩展 | §18.1–§18.6 | ✅ 框架覆盖 | 门禁清单/默认阈值未确认；与现有 Fitness 映射未逐项定义（P0） |
| 6 | GUI 配置采用哪些门禁 | §18.3–§18.4、§19.1、§24.5 | ✅ 覆盖 | CLI `hek gates` 与 GUI 同时改配置的审批/锁规则未细化 |
| 7 | 删除 `hek init`，全部 GUI 初始化 | §15.3、§19.3、§23 | ✅ 覆盖 | CI/无头自动化的边界需最终确认（P0） |
| 8 | 安装/升级/卸载/修复的最佳 GUI 接入 | §23（决策树、五步向导、升级/卸载/修复、备份） | ✅ 覆盖 | 占位符表单字段映射、错误恢复细节可再具体 |
| 9 | 多项目关联开发（跨目录）、单 Agent、主仓规划、看板 | §24.1–§24.9 | ✅ 覆盖 | 治理 Schema/跨仓证据/协调者校验未完整定义（P0） |
| 10 | 未接入项目引导初始化关联 | §24.6、§23.4 | ✅ 覆盖 | 与 identity v2 自动升级衔接需细化 |
| 11 | 同一项目加入多个 workspace | §24.2、§24.7 | ✅ 覆盖 | 契约共享/移除成员/更换主仓的边界已写，迁移细节待补 |
| 12 | 预留 MCP/实时查询扩展 | §24.8 | ✅ 覆盖 | 仅是扩展位，本期不做 |
| 13 | 审批在 GUI 内完成、GUI 配置审批人 | §24.10 | ✅ 覆盖 | 与现有 Fitness/CI 审批环境变量的关系、审批配置保护未定（P0） |
| 14 | 审批中心 MVP 单人审批，团队后续迭代保留口径 | §24.10.1、§24.10.6 | ✅ 覆盖 | 团队审批后续字段（attestations 等）已预留，策略细节后续 |
| 15 | 主仓允许 coordinator + implementation；仅主仓启动；各仓独立提交但 GUI 可提交 | §24.3.3、§24.3.4、§24.11 | ✅ 覆盖 | 跨仓提交与门禁/审批的先后约束、与 hooks/签名的集成 |
| 16 | 保留现有核心方法论能力 | 基线 §2 + 散落各节 | ⚠️ **未显式覆盖** | 缺少“现有能力 → 目标处理（保留/改造/删除）”完整矩阵（P1） |

### 26.2 发现的问题与缺口

#### P0：进入开发前必须解决

1. **OpenSpec 调用面与“零 Node 命令”存在结构性冲突**
   - 目标设计删除了 Node/`openspec` 命令，但生命周期仍以 OpenSpec 原生 7 个 Skill/CLI 为所有者；现有 Skill 文档、`check_phase` 证据命令、初始化 `openspec init` 生成 Skill、repair 重新生成 Skill 都依赖 OpenSpec CLI（Node 工具）。
   - 文档只写了“Core 内部调用受管 OpenSpec”，但没有定义 **Agent/CLI 如何完成 `openspec new change`、`status`、`validate`、`apply/sync/archive` 等操作**，也未定义原生 OpenSpec Skill 中命令的替代方式。
   - 需要三选一并写入契约：
     - **A（推荐若坚持 HEK 零 Node 命令）**：Core 提供 Python 包装子命令（如 `hek openspec ...` / `hek lifecycle ...`）代理全部 OpenSpec CLI，并改写 Skill 模板与生成流程；用户不接触 Node 命令。
     - **B**：保留受管 `openspec` 命令（运行时隐藏 Node），承认第三方 Node 命令存在，仅保证 HEK 自身无 Node 命令。
     - **C**：替换/重写 OpenSpec 生命周期能力，真正零 Node（工作量最大）。

2. **`hek` CLI 在无 Desktop 环境的安装与运行方式未定义**
   - 当前设计：Desktop 安装器内置 Python 并注册 `hek` 到 PATH。但 Agent 可能在服务器/CI/另一台开发机运行，需回答：如何获得 `hek` CLI 与 Python 运行时？是否提供独立 Python 包/单文件可执行/容器镜像？
   - 现有 Skill 模板大量写死 `python3 .hek/kit/scripts/*.py`、`hek workspace guard`；目标 Skill 需统一改成 `hek` CLI 或受管解释器，否则部署/CI 断链。
   - 建议：新增“CLI 独立发行物”（与 Desktop 内置 Core 同版本、同一协议），CI/Agent 通过包管理或容器安装；Skill 命令统一走 `hek`，不再假设系统 `python3`/Node。

3. **数据契约（Schema）变更尚未集中形式化**
   - 目前散落草案：`identity.yaml` v2（`workspaces[]` + `primary`）、`governance.workspace` 扩展（`role: coordinator`、`primary_unit_id`、coordinator/implementation 双 change）、`approval.yaml`、`approval.json` v2（MVP `approvers[]` 单元素）、`gates.yaml`、门禁 manifest/有效清单/报告、`brief.json`、本机 binding、Board/API 响应。
   - 缺少：统一 schema 版本策略、旧版本 reader/迁移、错误码/诊断码总表、现有 `check_identity.py` / `check_change_workspace.py` / `check_phase.py` / `check_fitness_protection.py` 的改造清单、模板同步清单（`templates/workflow/*.json.template`、`approval.json.template`、身份/门禁模板等）。
   - 没有这些，GUI/Core/CLI/脚本/测试会各自按理解实现，产生新的“第二契约”。

4. **门禁引擎与现有 Fitness/证据链路切换未闭环**
   - 现有 Skill/模板/证据使用 `fitness.py --stage review|sync`、`fitness-review.json`、`fitness-sync.json`、`.hek/fitness/rules/*.md`、26 个 `.py.template` 与 14 个规则；新设计改为 gates catalog/manifest/`gates.yaml`/`gates.run`/`gates-*.json`。
   - 缺少逐项映射：旧规则 → 新 gate ID；自定义规则 → `custom.<name>`；报告 schema 与 `check_phase` 校验；命令字符串迁移；`templates/fitness` 资产迁移；`check_fitness_protection` 保护范围如何覆盖新门禁目录/配置；旧项目升级兼容。
   - 需要“门禁迁移映射表 + 兼容壳/迁移脚本 + 对照测试”。

5. **主仓 coordinator 与多仓治理流程缺少完整规范**
   - `governance.workspace` 的 coordinator 字段、主仓 coordinator + implementation 双 change 的校验、`related_changes` 完整性与归档顺序、跨仓 `execution-evidence`/review/sync 的归属与集成证据、主仓 coordinator 审批与各仓审批的先后关系，目前只有文字描述。
   - 需要更新 `check_change_workspace.py` / `check_phase.py` 规则与 `governance.workspace` schema v2，并定义 `coordinator.missing/multiple/incomplete` 的精确判定。

6. **GUI 审批与现有受保护控制面/CI 审批的整合未定义**
   - 现有 `check_fitness_protection.py` 用 CI 环境变量（`FITNESS_CHANGE_APPROVAL_*`）绑定人工审批；新设计审批在 GUI 内完成，但未说明 Fitness/受保护路径、生产发布审批是否也要走 GUI，还是保留 CI 环境变量。
   - `approval.yaml` 自身是治理配置：由 GUI 经 `plan/apply` 修改时的保护级别、审批要求、审计/回执、备份恢复未定义；高风险（`regulated`/production）是否强制本地二次认证/签名未定。

7. **无头/CI 初始化与“全部 GUI 初始化”的边界**
   - 文档规定初始化完全禁止无头/CI；但企业脚手架、模板仓库、自动化测试如何准备初始状态？是永久禁止（需明确验收与手工成本），还是保留仅对可信内部工具开放的 `onboarding.*` API / 离线配置包？
   - 同时 CI 仍需运行 `hek check`、`hek gates run`，与第 2 项 CLI 分发相关。

8. **1.0.0 → 2.0 迁移路径未闭环**
   - 需明确清单：identity v1→v2、`governance.workspace` 旧格式→coordinator 扩展、`approval.json` v1 兼容/新审批 v2、`.hek/fitness` 旧规则/脚本→旧门禁兼容或迁移、`source_fingerprint` 纳入新 assets/gates、旧 `bin/`/`src` 文件移除、模板/Skill 命令更新、workspace root routing docs 保留策略、旧回执/证据可读性。
   - 还需 2.0 版本号/迁移清单条目（`migrations/releases.json`）、dry-run 计划、备份/回滚、旧夹具回归与升级验收。

#### P1：重要但可在详细设计阶段补齐

9. **缺少“现有能力保留矩阵”**：上下文工程/缓存协议、需求反思、Self-Refine、经验记忆、生产控制、OpenSpec 同步/归档证据、多 Agent 平台 Skill、compaction/hooks/CI 模板、联邦诊断/豁免等在目标设计中未逐项声明“保留/改造/删除”。建议补一张映射表，避免重构遗漏现有核心能力。
10. **Desktop 交互/产品规格不足**：窗口与信息架构、向导字段与校验、键盘/无障碍、i18n、错误页/日志导出、单实例/多窗口、崩溃恢复、大仓库性能、Windows/macOS 差异与打包签名流程。
11. **API 契约不完整**：§23.9 仅列核心方法；缺 `workspace.*`（validate/binding/brief/relink/commit summary）、`approval.*`、`git.*`、`environment.*`、`lifecycle.*` 的完整请求/响应 schema、错误码、进度/取消/幂等/超时语义；`hek gates` CLI 与 GUI 并发写配置时审批/锁规则缺失。
12. **看板实时性与性能**：刷新机制（轮询/事件）、大工作区多 change 聚合性能、离线/路径失效展示、审批/提交/门禁状态一致性。
13. **工作区会话的外部启动与授权**：仅 GUI 主仓启动，则终端/IDE/CI 如何进入 work区会话？环境变量/绑定如何注入？本地绑定是否可被手工伪造？guard 的信任边界需说明。
14. **多 workspace 细节**：契约跨 workspace 生效已定，但跨 workspace 更换主仓/移除成员/删除 workspace/并发 path 重定位/投影缓存失效需规则；`workspace.mixed` 等旧诊断码的替换策略。
15. **审批可信级别与团队迭代**：MVP 本地声明无强身份认证；对 `regulated`/production 是否强制本地 re-auth/签名/外部 IdP 未定；`approvals[]`/`attestations[]` 团队迭代策略（会签/顺序/过期/撤回）需后续细化。
16. **门禁清单与默认值**：§18.5 新增门禁（Python/React、SQL 迁移、bundle budget 等）是否全部纳入、阈值默认、common 与栈级重复项（如 requirement-governance/sdd-quality）去重、门禁依赖工具缺失时的跳过/阻断策略。
17. **运行时/性能/可观测性**：长任务（1000 次 benchmark、gates、openspec 调用、批量多仓）超时/取消/进度/重试；备份保留 N 与恢复冲突；运行日志/支持包脱敏导出；投影性能。
18. **测试与验收矩阵**：旧 Python 测试迁移、Desktop e2e、门禁/审批/提交/多 workspace/board/guard 新场景夹具；CI 镜像如何提供 Python/PySide6/受管 OpenSpec；跨平台（Windows 中文/空格路径、reparse point、macOS 路径/签名）。
19. **文档与版本标签清理**：§18.1/§24 等节标题仍带 v7/v8、§23.11 标 v4 定稿但含 v10 行 15、§14 为基线附录；最终定稿时应统一版本标签，并确保基线章节不被误读为目标设计（目前顶部效力说明已缓解）。
20. **安全/供应链**：受管 OpenSpec/Node/Java 扫描器来源与校验、Desktop 自动更新签名、macOS 沙箱/公证、Windows 长路径、Git 凭据/hooks 执行、审批日志脱敏、备份文件权限。

### 26.3 建议立即拍板的决策（按影响排序）

| 优先级 | 决策 | 推荐默认 | 影响 |
| --- | --- | --- | --- |
| 1 | OpenSpec 调用方式（A/B/C） | 若坚持零 Node 命令选 **A：Core 提供 Python 包装命令并改写 Skill**；若能接受第三方受管 `openspec` 命令选 B | 决定生命周期全部命令、Skill 模板、初始化/修复、CI |
| 2 | 无 Desktop 环境的 `hek` CLI 分发 | 独立 Python 包/单文件可执行/容器镜像，与 Desktop 共享协议与版本 | Agent/CI 能否运行 `hek check`/`hek gates` |
| 3 | 无头初始化边界 | 公开 CLI 不提供；若企业需要，保留仅可信内部工具调用的 `onboarding.*` API（需确认） | 自动化/模板/测试搭建方式 |
| 4 | 2.0 迁移支持窗口 | 保留 v1 identity/governance/approval 读取与旧 fitness 兼容一个主版本；提供迁移器与 dry-run | 升级路径与兼容成本 |
| 5 | 审批与受保护控制面整合 | Fitness/受保护路径生产审批统一纳入 GUI 审批中心；旧 CI 环境变量作为过渡兼容或废弃 | 安全模型、模板、CI |
| 6 | 门禁默认范围与阈值 | 先按 §18.5 清单 + 合理默认，锁定 `standard` 预设，后续按团队配置 | 门禁迁移与用户升级体验 |
| 7 | 保留能力矩阵 | 显式保留上下文/经验/自反馈/生产控制/多 Agent Skill/联邦能力 | 防止重构遗漏存量能力 |
| 8 | 本期不做项 | 团队审批、SSO、push/PR、远程成员编辑、自动更新渠道细化延后 | 控制首版范围 |

### 26.4 建议补充的文档章节/交付物

1. **契约 Schema 附录**：`identity` v1/v2、`governance.workspace` v1/v2、`approval` v1/v2、`approval.yaml`、`gates` manifest/config/effective/report、`brief`、本机 binding、API 全量方法、诊断码表。
2. **能力保留矩阵**：现有功能 → 目标处理（保留/改造/删除/新增）→ 验收方式。
3. **2.0 迁移手册**：从 1.0.0 安装升级的分步计划、自动迁移与人工项、dry-run、备份恢复、夹具回归。
4. **生命周期/OpenSpec/门禁适配器详细设计**：命令代理、Skill 改写、证据 schema、fitness 兼容壳。
5. **Desktop 信息架构与交互规格**：向导、看板、审批中心、提交面板、错误/恢复、i18n/无障碍。
6. **API 契约文档**：JSON-RPC 方法、事件、错误码、超时/取消/幂等、权限。
7. **CI/发布/供应链说明**：受管运行时、签名、公证、自动更新、离线/内网分发。
8. **安全威胁模型**：本地审批声明、绑定文件、Desktop↔Core 通道、受管运行时、Git 提交/钩子、日志脱敏。

### 26.5 总结

- 重构方向（本体 + PySide6 桌面、无 HTML/Node 命令、GUI 初始化、通用/前端/后端可配置门禁、主仓 + 单 Agent + 看板、多 workspace、GUI 审批 MVP 单人、GUI 提交、MCP 预留）**内部一致、覆盖了用户已提出的全部需求**，核心安全不变量（唯一权威、fail-closed、摘要绑定、受保护控制面、备份/回滚）保留。
- 但 **P0 的 1–8 项必须先在下一版文档闭环**，特别是：
  - OpenSpec（Node 工具）与“HEK 零 Node 命令”的调用面选择；
  - 无 Desktop 环境的 CLI 分发与 Skill 命令统一；
  - identity/governance/approval/gates 的 Schema 与 2.0 迁移契约；
  - 旧 Fitness 到新门禁的映射与生命周期证据兼容。
- 在完成这些定义和对应测试夹具前，不建议进入编码实现；可先做 Phase 0 契约冻结与迁移设计。

---

## 27. P0/P1 完善方案与已选决策（v12 定稿）

> 本节按用户 2026-12-24 的选型，把 §26 审视出的 P0/P1 缺口落实为可执行方案。后续实现以本节与 §15–§24 的决策为准。

### 27.1 选型结果与影响总表

| # | 议题 | 用户选型 | 关键影响章节/模块 |
| --- | --- | --- | --- |
| 1 | OpenSpec 与 Node | **保留 OpenSpec 的 Node CLI 调用；GUI 检测 Node/OpenSpec 是否存在；Python Core 管控调用**。HEK 自身不提供 `node`/`npm`/`npx` 命令，不替换 OpenSpec | §15.3、§17、§23.2/§23.4/§23.11、§24.9、§27.2 P0-1 |
| 2 | 无 Desktop 环境的 CLI 分发 | **A：独立 Python CLI 发行**（Python 包 / 单文件可执行 / 容器镜像，与 Desktop 同协议同版本） | §16、§23.2、§23.4、§27.2 P0-2 |
| 3 | 无头初始化边界 | **A：严格 GUI-only + 初始化预设（preset）导入/导出**；不提供公开无头 init API/CLI；实际写入仍由 GUI 预览确认 | §15.3、§23、§27.2 P0-7 |
| 4 | 审批整合 | **A：统一 GUI 审批**（设计/协调者/门禁配置/Fitness/生产）；旧 `FITNESS_CHANGE_APPROVAL_*` 仅兼容读取一个主版本（2.x）并标记废弃 | §24.10、§27.2 P0-6 |
| 5 | 2.0 迁移策略 | **B：2.0 一次性强制迁移**；旧格式仅在迁移流程中读取，不长期双轨；2.x 运行期不再接受未迁移的旧格式 | §21、§23.5、§27.2 P0-8 |
| 6 | 门禁目录首版范围 | **A：完整纳入 §18.5 通用/前端/后端清单**；采用 `standard` 预设默认阈值，阈值可配置 | §18.1–§18.5、§27.2 P0-4 |
| 7 | 旧 Fitness 迁移 | **B：一次性迁移替换**；2.0 升级时把旧 `.hek/fitness` 规则/检查器/脚本迁移为门禁配置并归档；2.x 不保留旧执行器或双跑 | §18、§21、§27.2 P0-4/P0-8 |
| 8 | P1 首版交付物 | **全选**：能力保留矩阵+迁移手册、Desktop 交互+API 全量契约、测试验收矩阵+CI、安全供应链+看板性能 | §27.3 |

### 27.2 P0 详细方案

#### P0-1 OpenSpec Node CLI 保留与 Python 管控

**边界**

- OpenSpec 仍是第三方 Node CLI（`@fission-ai/openspec@1.12.0`）；HEK **不重写/不替换** OpenSpec，也不把 OpenSpec 的 CLI 全部包成自定义协议。
- **HEK 自身零 Node 命令**：不提供 `node`/`npm`/`npx`、`bin/*.js`、npm 分发；`hek` 始终是 Python Core CLI。
- **GUI 前置条件检测**：桌面端在初始化、升级、修复、生命周期操作前检测：
  - Node 是否存在且 ≥ 20.19（解析 `node --version`）；
  - OpenSpec 是否存在且版本为 1.12.0（解析 `openspec --version` / 兼容 1.12.x 规则）；
  - 展示路径/版本/状态；缺失或版本不符时**阻断**依赖 OpenSpec 的操作（初始化生成 OpenSpec Skills、生命周期命令、repair 的 `openspec-skills-missing`），并给出可复制的安装指引；不静默安装。
- **Python Core 管控**：`adapters/openspec` 作为唯一调用入口：
  - 解析可执行路径与版本，缓存探测结果；
  - 管理子进程环境：`OPENSPEC_TELEMETRY=0`、UTF-8、临时隔离 HOME（`openspec init/update` 时防止修改开发者配置）、PATH 白名单；
  - 统一 `timeout`、取消、退出码/输出捕获与脱敏；禁止 shell 拼接；
  - 对外提供受控方法（`openspec.status/init/update/validate/...`）供 `onboarding`/`repair`/`lifecycle`/GUI 使用；
  - 记录调用摘要（命令、耗时、退出码）到操作日志，不复制完整敏感输出。
- **Agent/Skill 调用面**：
  - 原生 OpenSpec CLI 与 7 个原生 Skill 仍按 OpenSpec 约定调用 `openspec` 命令；它们由 GUI 前置检测 + Python Core 环境/版本管控保障可用；不要求用户安装 HEK 的 Node 命令。
  - HEK 的 `enginering` Skill 中与 HEK 治理相关的命令统一改为 `hek ...`（见 P0-2）；OpenSpec 动作仍调用 OpenSpec 原生 Skill/CLI，保持 OpenSpec 生命周期所有权。
- **诊断码（新增/统一）**：`node.missing`、`node.version-unsupported`、`openspec.missing`、`openspec.version-unsupported`、`openspec.exec-error`、`openspec.timeout`；与既有 `openspec.missing` 保持兼容语义。

```mermaid
sequenceDiagram
    participant U as 用户
    participant G as Desktop GUI
    participant C as HEK Core（Python）
    participant E as 环境探测
    participant O as OpenSpec Node CLI

    U->>G: 打开项目 / 初始化 / 生命周期操作
    G->>C: environment.probe / project.inspect
    C->>E: 检测 node --version / openspec --version
    E-->>C: 路径、版本、可用性
    alt Node/OpenSpec 缺失或版本不符
        C-->>G: 前置条件 blocked + 安装指引
        G-->>U: 阻断并展示复制命令（不静默安装）
    else 可用
        C-->>G: 前置条件就绪
        G->>C: onboarding.apply / lifecycle.*
        C->>O: 受控子进程（环境、HOME、UTF-8、超时、取消）
        O-->>C: 退出码 / stdout / stderr / 结果文件
        C-->>G: 结果 / 诊断
    end
```

#### P0-2 独立 Python CLI 发行与 Skill 命令收敛

**发行物（同一 Core 代码基线、版本、协议）**

1. **Python 包**：`hek-core` wheel（Python ≥ 3.11），console script `hek`；支持 `pip`/`pipx`/`uv tool install`，适用于开发机、服务器、CI。
2. **单文件可执行**：Windows `hek.exe`、macOS/Linux `hek`（PyInstaller/Nuitka 打包核心与资产）；无 Python 环境可直接运行。
3. **容器镜像**：`hek-cli:<version>`（可选内置 Git/Node/OpenSpec 或由 CI 挂载/安装）；用于 CI/容器化执行。
4. 所有发行物与 Desktop 内置 Core 使用同一 `contracts` 与 API 版本；`hek --version` 输出 `core_version`、`kit_version`、`source_fingerprint`、支持协议版本，Desktop 握手校验兼容性。

**命令收敛**

- Skill 模板、文档、证据命令从直接调用 `.hek/kit/scripts/*.py` 收敛到 `hek` 子命令；`.hek/kit/scripts/*.py` 保留为安装资产/内部实现，不再作为 Agent 文档入口：
  - `resolve_context.py` → `hek context resolve`
  - `context_cache.py` → `hek context cache fingerprint|record|report|benchmark`
  - `check_phase.py` → `hek lifecycle check-phase`
  - `check_design.py` / `check_execution.py` / `check_change_workspace.py` → `hek lifecycle check-design|check-execution|check-workspace`
  - `init_governance.py` → `hek lifecycle init-governance`
  - `preflight_lessons.py` / `record_failure.py` / `create_lesson_candidate.py` / `retrieve_lessons.py` / `approve_lesson.py` → `hek lessons ...`
  - `gates`/`fitness` 相关 → `hek gates ...`
  - `workspace` 相关 → `hek workspace ...`
  - `hek check`、`hek doctor`、`hek repair`、`hek uninstall` 保持
- `hek` CLI 从项目 `.hek/kit` 读取资产与版本信息（校验 `kit-identity`/版本一致性），但执行逻辑来自已发布的 Core；避免“装了两个版本”导致行为漂移。
- CI/Agent 使用独立 CLI 即可完成 `check`/`gates`/`workspace`；OpenSpec Node 仍按 P0-1 作为前置检测与管控。

#### P0-3 Schema 契约集中化

**目录与文件（`core/src/hek/contracts/schemas/`）**

| Schema | 用途 | 说明 |
| --- | --- | --- |
| `identity.v1.json` / `identity.v2.json` | 单元身份 | v2 支持 `workspaces[]` 与 `primary`；v1 仅迁移期读取 |
| `governance.v1.json` / `governance.v2.json` | 变更治理记录 | v2 支持 `workspace` 协调者/成员角色与集成引用 |
| `governance.workspace.v2.json` | 跨仓变更引用 | 见 P0-5 |
| `approval.v1.json` / `approval.v2.json` | 审批记录 | v1 仅迁移/历史读取；v2 见 §24.10 |
| `approval-config.v1.json` | `.hek/project/approval.yaml` | 审批人、政策、`approval_mode` |
| `gate-manifest.v1.json` | 门禁包元数据 | 通用/前端/后端、参数、依赖 |
| `gates-config.v1.json` | `.hek/project/gates.yaml` | 项目启用/覆盖/高风险审批 |
| `gates-effective.v1.json` | 有效门禁清单 | 解析结果 + 配置摘要 |
| `gate-report.v1.json` | 门禁执行报告 | 阶段/层级/结果/诊断 |
| `workspace-binding.v1.json` | 本机路径绑定 | 多 workspace/成员路径 |
| `workspace-brief.v1.json` | 每仓工作区简报 | 主仓/成员/契约/会话范围 |
| `init-preset.v1.json` | 初始化预设 | GUI 导入/导出，见 P0-7 |
| `plan.v1.json` / `receipt.v1.json` | 通用 Operation | 计划/回执/错误 |
| `diagnostic.v1.json` | 诊断模型 | 稳定 code/level/area/remedy |
| `api-envelope.v1.json` | JSON-RPC 响应外壳 | 统一 status/errors/exit_code 语义 |

**统一校验与迁移**

- 所有读写（Core、CLI、Desktop、脚本）经过 `contracts.validate(schema_id, data)`；未知/不支持的 `schema_version` fail-closed，诊断 `schema.unsupported`。
- 校验器按 schema 生成/维护字段清单；模板变量（`templates/workflow/*.template`）和文档字段表由测试锁定与 schema 一致。
- 迁移策略按用户选型 B：`contracts/legacy/` 仅在迁移子系统中使用；正常运行时拒绝未迁移的 v1 活跃文件（`migration.required`）；归档历史证据只读保留、不被改写。
- 诊断码总表集中在 `contracts/diagnostics.yaml`（新增 workspace/coordinator/approval/gates/migration 等全部 code，含级别/含义/remedy 模板）。
- 现有脚本/模板改造清单：`check_identity.py`（v2 membership/primary）、`check_change_workspace.py`（coordinator/related_changes）、`check_phase.py`（审批/门禁报告/governance v2）、`check_fitness_protection.py`（新保护范围/GUI 审批）、`onboard.py`/`repair.py`（v2 资产/迁移/Node 检测）、`workspace*.py`、`ui_query.py`、`templates/workflow/*`、`templates/engineering/*`、Skill 文本。

#### P0-4 门禁与旧 Fitness 的一次性迁移替换

**旧资产 → 新门禁映射（完整映射表由 `migrations/gates-v2.json` 维护）**

| 旧检查器/规则/模板 | 目标门禁 ID |
| --- | --- |
| `check_sdd_quality.py` + `sdd-quality.md` | `common.sdd-quality` |
| `check_context_budget.py` | `common.context-budget` |
| `check_contract_pin.py` | `common.contract-pin` |
| `check_req_governance.py` | `common.requirement-governance` |
| `check_architecture_boundary.py` | `backend.java.architecture-boundary`（另建 `backend.python.architecture-boundary` 实现） |
| `check_ddd_compliance.py` | `backend.java.ddd-compliance` |
| `check_java_documentation_contract.py` | `backend.java.java-documentation` |
| `check_java_impl_size.py` | `backend.java.impl-size` |
| `check_java_parameter_limit.py` | `backend.java.parameter-limit` |
| `check_magic_values.py` | `backend.java.magic-values` / `backend.python.magic-values`（按实现） |
| `check_manual_object_mapping.py` | `backend.java.manual-object-mapping` |
| `check_mapper_inline_sql.py` / `check_mapper_xml_parity.py` | `backend.java.mapper-inline-sql` / `backend.java.mapper-xml-parity` |
| `check_permission_management.py` | `backend.java.permission-management` |
| `check_security_baseline.py` | `backend.java.security-baseline` / `backend.python.security-baseline` + `common.secrets-scan` |
| `check_sql_updates.py` | `backend.java.sql-updates` |
| `check_debug_log_cleanup.py` | 各栈 `*.debug-log-cleanup` |
| `check_test_coverage.py` | 各栈 `*.test-coverage` |
| 前端相关规则/模板 | `frontend.vue.*` / `frontend.react.*`（按实现拆分） |
| 项目自定义规则 | `custom.<name>`（保留 command/pattern/hard_gate/作用域，迁移为项目自定义门禁） |
| `fitness.py` 执行器 | 迁移到新 gate runner；2.0 升级后旧执行器归档，不再作为活跃入口 |

**首版门禁清单与 `standard` 预设**

- 首版**完整纳入 §18.5 全部通用 / 前端 / 后端门禁**；每组按项目栈自动启用默认项，`presets/standard.yaml` 为唯一默认来源。
- 默认阈值示例（全部可配置，实际值以 `presets/standard.yaml` 为准）：
  - 测试覆盖率：行覆盖率 ≥ 80%（软门禁，可按项目收紧）；
  - Java 方法参数上限：4；Java 实现尺寸：按现有检查器默认值迁移；
  - Vue/React 组件行数 ≤ 300、props 数 ≤ 8（软门禁）；
  - bundle budget：单入口 JS gzip ≤ 512KB（软门禁）；
  - 硬门禁默认：构建/类型检查/单测/架构边界/安全基线/调试日志清理/三态等按 §18.5 表格默认值执行；未显式配置时用 manifest 默认。
- `gates.yaml` 高风险修改（禁用/放宽默认硬门禁、调整阈值）需经 GUI 审批中心生成摘要绑定审批记录（P0-6），未带审批则 `gates.plan` blocked。

**`gate-report v1` 与 `check_phase`**

```json
{
  "schema_version": 1,
  "kind": "gate-report",
  "stage": "review",
  "tier": "normal",
  "change_id": "add-export",
  "effective_config_digest": "sha256:...",
  "started_at": "2026-12-24T00:00:00Z",
  "completed_at": "2026-12-24T00:01:00Z",
  "gates": [
    {"id": "backend.java.architecture-boundary", "status": "passed", "hard_gate": true,
     "tier": "normal", "duration_ms": 420, "exit_code": 0, "diagnostics": []}
  ],
  "summary": {"status": "passed", "hard_failures": 0, "soft_failures": 0, "skipped": 0}
}
```

- `check_phase.py`（或 `hek lifecycle check-phase`）在 REVIEW/SYNC 阶段只接受新 `gate-report`，校验：阶段/层级匹配、`effective_config_digest` 对应当前 `gates.yaml`+Kit 门禁目录、所有启用的硬门禁为 passed、报告摘要与证据文件一致。
- 2.0 升级后不再执行/接受旧 `fitness.py` 报告（迁移期间旧报告仅用于迁移对照，不参与新门禁判定）。

**一次性迁移执行**

- 2.0 升级计划扫描旧 `.hek/fitness/**`（规则、脚本、ledger、README）与历史报告：
  - 已知规则/检查器 → 对应 gate ID 与参数；
  - 旧规则阈值/硬门禁语义 → `gates.yaml` 覆盖；
  - 自定义规则 → `custom.<name>`；无法映射的脚本/规则进入 `manual_review` 清单（不静默删除）；
  - 生成新 `.hek/project/gates.yaml`、`.hek/fitness/scripts/fitness.py` 归档到备份；旧 `.hek/fitness/rules`/`scripts` 从活跃目录移除；保留 `verification-ledger.md` 迁移/归档说明。
- 升级应用前自动备份；失败整体回滚；迁移完成后检查（gates 配置/报告/保护范围）通过才允许完成升级。
- `check_fitness_protection` 保护范围更新为：`.hek/fitness/**`（项目自定义门禁/配置/受保护文件）与 Kit 门禁目录（Kit 同步）；`gates.yaml` 高风险变更走审批；旧环境变量审批兼容见 P0-6。

#### P0-5 主仓 coordinator 治理规范

**`governance.json` 的 `workspace` v2 示例（主仓 coordinator change）**

```json
{
  "schema_version": 2,
  "change_id": "workspace-product-x-plan",
  "workspace": {
    "schema_version": 2,
    "workspace_id": "product-x",
    "unit_id": "backend-api",
    "primary_unit_id": "backend-api",
    "role": "coordinator",
    "change_id": "workspace-product-x-plan",
    "derived_from": null,
    "related_changes": [
      {"unit": "backend-api", "change_id": "workspace-product-x-plan", "role": "coordinator", "specs": []},
      {"unit": "backend-api", "change_id": "api-export", "role": "provider",
       "specs": [{"unit": "backend-api", "path": "openspec/changes/api-export/specs/export/spec.md"}]},
      {"unit": "web", "change_id": "web-export", "role": "consumer",
       "specs": [{"unit": "web", "path": "openspec/changes/web-export/specs/export-ui/spec.md"}]}
    ],
    "contracts": [
      {"contract": "backend-api-http", "provider": "backend-api",
       "from_version": "1.4.0", "to_version": "1.5.0", "breaking": false,
       "verification": {"unit": "web", "path": ".hek/state/compat-backend-api-http.json"}}
    ],
    "integration": {
      "status": "pending",
      "members": [
        {"unit": "backend-api", "change_id": "api-export", "evidence": "openspec/changes/api-export/evidence/events.jsonl"},
        {"unit": "web", "change_id": "web-export", "evidence": "openspec/changes/web-export/evidence/events.jsonl"}
      ],
      "verified_at": null,
      "actor": null
    }
  }
}
```

**规则**

1. **角色与数量**：`workspace.role ∈ {coordinator, provider, consumer, independent}`；coordinator change 必须位于主仓（`unit_id == primary_unit_id`），且 `skip_specs: true`（只做规划）；主仓自身代码/行为变更必须另建一个 implementation change；其他成员每仓至多一个 implementation change，且至少一份本地 spec。
2. **唯一性**：一个 workspace 同时最多一个活跃 coordinator change；缺失/多个/非主仓 → `coordinator.missing` / `coordinator.multiple` / `coordinator.invalid`（blocked）。
3. **关联完整性**：coordinator 的 `related_changes` 必须包含自身与所有参与实现的成员 implementation change；每个 implementation change 的 `related_changes` 必须引用 coordinator 并包含所有参与成员；`unit` 不得重复，`change_id`/spec 路径必须匹配对应仓；spec 路径只做引用，missing/不匹配沿用 `spec.missing` / `spec.reference`。
4. **证据归属**：每个仓只写自己的 `execution-evidence.json`/`review-evidence.json`/`sync-evidence.json`/`archive-evidence.json`；coordinator 的 `integration.members` 只记录 `{unit, change_id, evidence path}` 引用，不复制其他仓证据内容。
5. **审批顺序**：coordinator 总体计划在主仓经 GUI 审批；每个 implementation change 在自己仓经 GUI 审批；互不替代。成员 change 可在 coordinator 计划产出后并行推进；coordinator 归档前要求所有 `related_changes` 的 implementation change 均已归档（`coordinator.incomplete` blocked）。
6. **Sync/Archive**：各仓独立 `REVIEW → SYNC → ARCHIVE`；主仓 coordinator change 在所有成员完成后归档；workspace 根仍不得出现 `.hek/`、`openspec/`、`specs/`。
7. **校验改造**：`check_change_workspace.py` 校验 `governance.workspace` v2 结构/角色/关联；`check_phase.py` 校验 coordinator 角色、双 change、审批与归档前置；新诊断码纳入统一诊断表。

#### P0-6 统一审批与受保护控制面整合

**审批范围与记录**

| 审批对象 | 审批记录位置 | 校验者 | 说明 |
| --- | --- | --- | --- |
| change/design | `openspec/changes/<id>/approval.json` v2 | `check_phase` EXECUTE+ | 现有流程；MVP 单人审批 |
| coordinator 总体计划 | 主仓 coordinator change 的 `approval.json` v2 | `check_phase` / coordinator 校验 | 主仓审批，不替代成员仓 |
| 门禁配置高风险变更 | `.hek/state/approvals/gate-config-<digest>.json`（`gates.yaml` 记录 `approval_id` + `config_digest`） | `gates.apply` / `gates.run` | 禁用/放宽硬门禁、阈值等 |
| Fitness/受保护路径变更 | `.hek/state/approvals/fitness-<digest>.json` | `check_fitness_protection` | 覆盖 `.hek/fitness/**` 等受保护路径变更 |
| 生产发布/关闭 | 关联生产记录/审批引用 | `check_production_readiness` / `check_phase` | 生产范围审批统一进审批中心 |

- 所有审批由 GUI 审批中心发起：选择已配置且启用的一位审批人（MVP 单人），按策略做本地确认/OS 重认证/可选签名，Core 重算摘要并写入 v2 记录（`approvers` 数组、`approval_mode: single`、`approver_config_digest`、`attestation`）。
- `approval.yaml` 新增 `gate_config`、`fitness_change`、`production` 策略；审批人配置修改只能通过 GUI 的 `plan/apply`，需现有授权审批人/管理员确认并写审计回执与备份；项目 Agent 不得直接编辑（治理保护路径检查）。
- **旧 CI 环境变量兼容**：2.x 内 `check_fitness_protection` 仍可读取 `FITNESS_CHANGE_APPROVED_BY/SOURCE/ID/DIGEST`，但输出弃用警告 `approval.legacy-env-deprecated` 并要求后续改用 GUI 审批记录；3.0 起拒绝环境变量审批。新审批一律只写/只认 GUI v2 记录（`channel: desktop-gui`）；CLI/Agent 不能创建审批。
- 高风险/regulated/production 默认要求 `require_local_reauth: true`（可加本地签名）；MVP 单人审批口径与团队迭代字段保留（§24.10.6）。

#### P0-7 GUI-only 初始化与预设导入/导出

**预设 Schema（`init-preset.v1.json`）**

```json
{
  "schema_version": 1,
  "kind": "hek-init-preset",
  "name": "javascript-service-standard",
  "description": "Team default preset",
  "target": {
    "type": "single",
    "workspace_id": "team-default",
    "memberships": [{"workspace_id": "team-default", "primary": true}]
  },
  "units": [
    {"unit_id": "api", "unit_kind": "backend", "repo_url": "https://git.example.com/api.git"}
  ],
  "tier": 2,
  "agent": "claude",
  "gates": {
    "preset": "standard",
    "overrides": {
      "backend.python.test-coverage": {"enabled": true, "params": {"minimum_percent": 85}}
    }
  },
  "git_add": false,
  "project_facts": {
    "name": "Example Service",
    "owner": "team-api",
    "stack": ["Java"],
    "commands": {"fast_test": "...", "test": "...", "build": "...", "fitness": "..."},
    "readable_paths": ["."],
    "writable_paths": ["."],
    "denied_paths": [".env*", "secrets/**"]
  }
}
```

**规则**

- 预设只包含**声明式配置**：不含绝对路径、脚本/可执行代码、密钥、令牌、密码；`schema_version` 升级需兼容；导入时校验 schema 与敏感字段，非法则阻止。
- **GUI 导入流程**：打开项目/工作区 → 导入预设 → 校验 → 向导预填（所有字段可编辑，包括本地目标路径/仓库选择/身份映射/Agent/门禁）→ `onboarding.plan` 生成正常计划（`plan_id`）→ 预览 diff/阻断/警告 → 用户确认 → `onboarding.apply(plan_id)` → 检查/回执。
- **无头禁止**：不提供公开 `hek init`、`onboarding.apply` CLI 或外部 API；`onboarding.*` 仅 Desktop 会话通道与测试夹具内部使用；预设文件不能作为无头输入自动写入仓库。
- **导出**：GUI 可从已接入项目导出预设（脱敏：移除本机绝对路径/用户信息），用于团队共享与在 GUI 中复用。
- 预设与手动配置走完全相同的安全语义：`plan_id` 绑定、加锁、备份、失败回滚、检查、回执。

#### P0-8 2.0 一次性强制迁移

**版本与策略**

- 发布 `2.0.0`；1.x → 2.0 必须经 GUI 迁移向导完成一次性迁移；**不长期双轨**。迁移完成后，正常运行时不再接受未迁移的 v1 活跃配置/审批/门禁配置，诊断 `migration.required`（blocked）。
- 归档历史证据（如已归档的旧 change 中的 v1 approval/evidence）保持只读、不改写，供审计/历史指标使用；不参与新门禁/新审批判定。
- 旧布局 `relayout` 在 2.0 迁移计划中一并处理（如检测到 pre-0.6 布局，先执行/合并到一次性迁移计划）。

**迁移步骤（GUI 迁移向导）**

```mermaid
flowchart TD
    A["GUI 打开 1.x 项目"] --> B["迁移 preflight: 状态/版本/资产/依赖/备份空间"]
    B --> C{"可迁移？"}
    C -->|否| D["blocked + 原因（降级/缺失/占用/失败）"]
    C -->|是| E["生成一次性迁移计划（plan_id）"]
    E --> F["逐项展示：identity v1→v2 · governance v1→v2 · approval · fitness→gates · 资产/模板 · .gitignore"]
    F --> G{"用户确认？（人工项逐项确认）"}
    G -->|否| H["取消，无变更"]
    G -->|是| I["全量备份 → apply（加锁、失败整体回滚）"]
    I --> J["后置检查：新 schema / gates / identity / skills / check"]
    J -->|失败| K["恢复备份 / 报告阻断"]
    J -->|通过| L["写迁移回执 + VERSION 2.0.0 + kit-identity"]
```

**迁移内容清单**

| 对象 | 迁移动作 | 失败/人工处理 |
| --- | --- | --- |
| `identity.yaml` v1 | 自动改写 v2：沿用原 `workspace_id` 作为首条 membership；`primary` 由 GUI 选择/确认（单成员可自动） | 无法确定 workspace/primary → 人工确认 |
| `governance.workspace` v1 | 活跃 workspace change 改写 v2 字段；现有成员变更保留；需要 coordinator 的新规划由 GUI 引导创建；已归档 change 只读保留 | 关联不一致 → 人工修复清单 |
| `approval.json` v1（活跃 change） | 迁移到审批人配置；需 GUI 重新审批（v2）后才可继续 Apply；已归档只读保留 | 未配置审批人 → GUI 先配置 |
| `.hek/fitness/**` | 按 P0-4 映射为 `gates.yaml` + gate 配置；自定义 → `custom.<name>`；旧 `fitness.py`/规则/脚本归档并移出活跃目录；ledger 归档/迁移说明 | 无法映射规则 → 人工清单，不静默删除 |
| 资产/模板/Skill | 同步 2.0 `core/scripts/templates/gates/workflow/engineering`；更新 Skill 命令为 `hek ...`；根入口模板更新（workspace brief 提示） | — |
| 旧入口/Node | 移除已安装的旧脚本中废弃入口（如 `approve_design.py` 公开用法/`ui_query` 旧接口）；删除 `bin/`、`bin/ui.js`、`bin/workbench/**` 不进入安装；更新 README/帮助 | 旧 Node 命令不再可用 |
| 版本/指纹/迁移清单 | 写 `.hek/VERSION=2.0.0`；重算 `source_fingerprint`（纳入 gates/desktop assets）；记录 `migrations/releases.json` 2.0.0 人工确认项；写迁移回执 `.hek/state/migrations/2.0.0.json` | 校验失败回滚 |
| `.gitignore` | 建议加入 `.hek/state/workspace/`、`.hek/state/approvals/`（若为本地缓存）等精确条目；不提交本机绑定/brief | 引导用户提交 `.gitignore` |

**回滚与验收**

- 迁移前全量备份（桌面用户数据目录 + 摘要），失败整体回滚；GUI 提供“恢复备份”。
- 迁移测试夹具：1.0.0 安装（单仓/多仓/workspace/有自定义 fitness 规则/有 v1 approval/有 pre-0.6 relayout）→ 2.0 迁移计划 → 应用 → 后置检查 → 幂等重跑 → 回滚演练；旧归档证据保持字节不变；无数据丢失。
- 迁移后旧格式拒绝测试：未迁移项目执行 check/gates 返回 `migration.required`（blocked）并跳转迁移向导。

### 27.3 P1 交付物完善

#### P1-1 能力保留矩阵

| 现有能力（基线） | 目标处理 | 验收 |
| --- | --- | --- |
| `.hek/` 安装布局、回执、备份 | **保留**（新增 `gates.yaml`、`approval.yaml`、`workspace/`、`approvals/`、`migrations/`） | 升级/卸载/修复夹具与回执 |
| 安装/升级/卸载/修复引擎 | **保留引擎**，入口改 GUI；新增 2.0 一次性迁移 | §23/§27 迁移验收 |
| OpenSpec 生命周期与 7 个原生 Skill | **保留 OpenSpec 所有权与 Node CLI 调用**；HEK 侧命令改 `hek ...`；审批改 GUI；门禁报告切换 | 生命周期 smoke + OpenSpec 版本检测测试 |
| 上下文工程（ai.json/AI.md、resolve、cache、budget、impact） | **保留**，命令经 `hek context` | 现有上下文测试迁移 + 预算测试 |
| Requirement Reflection / Self-Refine / 经验记忆 | **保留**，命令经 `hek lifecycle/lessons`；模板同步 | 脚本契约测试 + 模板一致性 |
| 生产控制（记录/状态机/readiness） | **保留**，审批统一进 GUI 审批中心 | 生产记录/门禁测试 |
| Fitness 门禁 | **改造为 gates catalog/config/runner**；一次性迁移替换；保护模型保留并扩展 | §27 P0-4 映射/迁移/报告测试 |
| Engineering Skill 与多 Agent 平台 | **修订（`core-host-engineering-skill`）**：engineering Skill 由 HEK Core 资产唯一托管并经 HEK MCP（`hek://skill/engineering` 资源树 + `hek_skill_read` 工具）读取，不再写入项目 Skill 根或全局目录；`openspec-*` 原生 Skill、`/opsx` 命令与 schema 仍按 Agent 同步 | MCP 资源/工具测试、升级/修复清理测试、manifest |
| 工作区联邦 / 多 workspace | **改造**：identity v2、多 workspace、主仓 coordinator、单 Agent 会话、看板、guard 扩展 | §24 夹具与端到端 |
| CLI / 本地工作台 | **移除 Node CLI / HTML / `hek ui`**；新 Python CLI + PySide6 桌面 + 看板 | CLI 打包/桌面 e2e |
| 模板/压缩/hooks/CI 模板 | **保留并按新目录/命令更新** | 资源清单/存在性/占位符测试 |
| MCP | **预留扩展位，本期不实现** | handshake/API 兼容测试 |

#### P1-2 Desktop 信息架构与交互规格

- 导航：项目列表 →（初始化/升级/迁移/修复/卸载向导）→ 项目详情；工作区看板 → 总体规划/成员/审批中心/门禁视图/契约/提交/会话；全局设置（环境、审批人、Agent、Kit 版本、备份恢复）。
- 交互规范：所有写操作“只读计划 → 预览 diff/阻断 → 显式确认 → 进度 → 检查 → 回执”；进度/取消/错误/重试/恢复；大列表分页/延迟加载；键盘可达、焦点/无障碍标签；中英文 i18n；深浅主题。
- 运行：Windows Python 安装器 + macOS `.app/.dmg`；单实例/多窗口；关闭/崩溃恢复基于回执与绑定 state（草稿仅本地）；支持中文/空格路径、长路径、Git worktree、嵌套仓库拒绝；文件访问不要求提权（macOS hardened runtime + 用户选择目录/安全书签方案）。
- 错误呈现：统一诊断卡片（code/severity/area/remedy/复制命令/打开文档），支持导出脱敏支持包。

#### P1-3 JSON-RPC API 全量契约

- 传输：Desktop 启动 Core 子进程 `hek api --stdio`；JSON-RPC 2.0，换行分隔；无端口/无 HTTP/无 HTML；每个请求带 `request_id`，支持 `cancel`、`progress` 通知、超时。
- 响应 envelope：`{schema_version, operation, status, data, errors, error_code, exit_code}`；`status ∈ {ok, preview, blocked, plan-changed, partially-applied, confirmation-required, cancelled, timeout, error, conflict}`。
- 写操作：必须携带 `plan_id`；Core 二次校验快照；单仓/单工作区写锁（冲突返回 `conflict`）；幂等键可选；取消只在安全动作边界生效并回滚/返回部分结果。
- 方法清单（按域）：
  - `app.handshake` / `app.shutdown` / `app.capabilities`
  - `environment.probe` / `environment.agents`
  - `project.inspect` / `project.check` / `project.list`
  - `onboarding.detect` / `onboarding.plan` / `onboarding.apply` / `onboarding.check` / `onboarding.handoff` / `onboarding.agent-prompt`
  - `preset.validate` / `preset.export`
  - `repair.diagnose` / `repair.apply`
  - `uninstall.plan` / `uninstall.apply`
  - `gates.catalog` / `gates.detect` / `gates.explain` / `gates.status` / `gates.plan` / `gates.apply` / `gates.run` / `gates.watch`
  - `workspace.list` / `workspace.get` / `workspace.validate` / `workspace.create` / `workspace.update` / `workspace.remove` / `workspace.relink` / `workspace.apply-binding` / `workspace.brief` / `workspace.status` / `workspace.verify` / `workspace.compat` / `workspace.graph` / `workspace.run-gates` / `workspace.set-primary` / `workspace.set-membership` / `workspace.session-config`
  - `approval.config.get` / `approval.config.plan` / `approval.config.apply` / `approval.list` / `approval.preview` / `approval.apply`
  - `git.status` / `git.diff` / `git.commit` / `workspace.commit-summary`
  - `lifecycle.status` / `lifecycle.changes` / `lifecycle.change` / `lifecycle.evidence`
  - `receipts.list` / `receipts.read`
  - 通知：`progress`、`event`（workspace/board 变更、gate/receipt、approval 更新）；错误码表与诊断码统一在 `contracts/diagnostics.yaml`。

#### P1-4 测试验收矩阵与 CI 方案

- 测试分层：contract/schema 单元测试 → 内核纯函数 → 夹具集成（临时 Git/workspace）→ 旧版本迁移/差分 golden → Desktop 交互测试（pytest-qt/Qt Test）→ 端到端（真实目录、中文/空格、跨盘符）。
- 夹具：1.0.0 安装快照（单仓/多仓/workspace/自定义 fitness/旧 approval/旧布局）、2.0 全部门禁栈（Java/Python/Vue/React 示例）、审批流（MVP 单人/失效重审/旧环境变量兼容）、工作区（多 workspace/主仓/跨目录/guard/看板/提交）、迁移回滚。
- 旧测试映射：Python 业务用例迁移到 Core 新模块；`test_cli.js`/`test_workspace_cli.js`/`test_workbench*.js` 的初始化/UI/浏览器用例替换为 API 契约、Desktop e2e、workspace CLI 契约；`test_package.js` 改为 CLI 独立发行物打包测试；`smoke_test_skills.py` 改用 Python CLI 并检测 OpenSpec Node 前置。
- CI 矩阵：Ubuntu/macOS/Windows × Python 3.11/3.12；安装 Node（20.19+/22）与 OpenSpec 1.12 运行生命周期测试；PySide6 offscreen/真实桌面 runner；独立 CLI wheel/单文件/容器 smoke；不运行浏览器/HTML 测试。
- 验收门槛：全量契约/单元/集成通过；迁移演练（1.0.0→2.0→回滚）通过；门禁映射/报告校验通过；所有 P0 决策有对应测试用例；无 Node 命令/HTML 残留检查。

#### P1-5 安全、供应链与看板性能

- 信任边界：Desktop↔Core stdio 通道只接受本机子进程协议；workspace 绑定/审批配置为本地/项目治理数据，guard 是防误写护栏非恶意沙箱；审批为本地声明 + 摘要绑定（高风险 / regulated / production 强制本地重认证/签名）；OpenSpec/Node/项目工具链为外部不可信进程输出，须超时/捕获/截断/不执行其输出指令。
- 供应链：Desktop/CLI 安装包签名与校验和；macOS 公证/硬编码运行时；OpenSpec/Node 来源与版本检测（不自动静默安装；安装指引使用官方渠道）；受管 Java/检查器/模板来源写入资产清单与指纹；发布清单与 `source_fingerprint` 绑定；审批/日志脱敏，禁止记录 token/密钥/生产数据。
- 备份：所有写操作前备份到用户数据目录（每仓隔离、0600 权限、默认保留 5 次），支持恢复上一版本；运行失败仍由 `apply_actions` 回滚。
- 看板实时性/性能：Core 事件通知（文件/回执/审批/门禁更新）+ 手动刷新；后台增量构建 workspace 投影（缓存按 identity/路径/配置摘要失效）；大工作区分页/懒加载 change 详情；门禁执行后台任务 + 进度/取消；离线本地可用，无网络依赖；路径失效/远端成员明确标记。

#### P1-6 迁移手册

- 配套《HEK 2.0 迁移手册》：从 1.0.0 逐步到 2.0 的迁移前提、GUI 向导步骤、每项转换规则、人工确认清单、备份/恢复、回滚、常见失败（缺失 Node/OpenSpec、自定义 Fitness 规则无法映射、approval 无审批人配置、乐观锁/并发冲突）、迁移后验证命令与验收清单。由 §27.2 P0-8 与 §23.5 提供输入。

### 27.4 剩余开放项（延后，不阻塞首版设计）

1. 远端/未 clone 成员的远程编辑与容器路径策略（首版仅看板只读标记）。
2. workspace brief 的字节计入规则与多仓上下文缓存前缀策略。
3. 团队多人审批（`approval_mode: team`、`approvers[]` 多元素、`attestations[]`、会签顺序/过期）——口径已保留，后续迭代。
4. push/PR/远程仓库操作与统一分支命名辅助。
5. 多语言扩展的下一批优先级（Go/Rust/Kotlin/Flutter 等）与对应门禁包。
6. macOS App Store 沙箱分发、Windows 自动更新渠道、SSO/外部审批系统对接。


---

## 28. HEK Desktop 原型设计与交互结果（v13）

> 按用户要求，使用 `D:\develop\harness-engineering-kit\prototype-ui-project-main`（ProtoUI 配置驱动原型系统）完成 HEK Desktop 的交互原型 v1，并通过交互确认了 4 项界面设计决策。**ProtoUI 仅作为设计评审原型；目标产品仍为 Python Core + PySide6/Qt 桌面端，不交付 HTML 页面。**

### 28.1 原型工程与页面清单

原型代码位于：

```text
D:/develop/harness-engineering-kit/prototype-ui-project-main/prototype-ui-project-main/
├─ src/views/hek/ui/          # HEK 原型页面（JSON5，12 个页面）
├─ src/engine/PageRenderer.tsx      # 增加 navigate 动作支持（跨页跳转）
├─ src/components/ui/Tabs.tsx       # 支持可点击切换的 Tabs
└─ src/engine/renderers/shared.tsx  # Tabs 状态化封装（InteractiveTabs）
```

预览方式：在原型目录执行 `pnpm dev` 后打开 `http://127.0.0.1:3000/`，左侧导航选择 `hek` 项目。

| 模块 | 页面（文件） | 路由（hash） | 设计内容 |
| --- | --- | --- | --- |
| 总览 | 项目与工作区（`projects`） | `#/view/hek/总览/projects` | **精简列表**：项目清单 + 工作区清单 + 快速入口；详细状态进入项目详情 |
| 总览 | 项目详情（`project-detail`） | `#/view/hek/总览/project-detail` | 单项目状态、身份/版本、门禁摘要、维护操作、最近回执 |
| 总览 | 环境与前置条件（`environment`） | `#/view/hek/总览/environment` | Git/Python/Node/OpenSpec/工具链/Agent 探测；OpenSpec Node CLI 管控说明；缺失阻断态 |
| 接入 | 初始化向导（`onboarding`） | `#/view/hek/接入/onboarding` | **页面五步 + 计划弹窗**：前置→配置→计划预览→应用进度→检查/交接 |
| 接入 | 升级迁移向导（`migration`） | `#/view/hek/接入/migration` | 一次性强制迁移：preflight、迁移清单、人工确认、备份/回滚说明（页面不出现版本号字样） |
| 接入 | 诊断与维护（`maintenance`） | `#/view/hek/接入/maintenance` | doctor 只读发现、修复预览/结果、卸载预览/确认 |
| 门禁 | 门禁配置（`gates-config`） | `#/view/hek/门禁/gates-config` | **三组 Tabs 切换**（通用/前端/后端）+ 项目覆盖 + 高风险审批提示 |
| 门禁 | 门禁运行（`gates-run`） | `#/view/hek/门禁/gates-run` | 通用/后端/前端分组结果、硬/软门禁、gate-report 摘要 |
| 协同 | 工作区看板（`workspace-board`） | `#/view/hek/协同/workspace-board` | **总体规划 + 成员/契约/会话优先**：主仓 coordinator、成员仓、契约图、会话、关联维护 |
| 协同 | 审批中心（`approval-center`） | `#/view/hek/协同/approval-center` | MVP 单人审批、审批人配置、design/coordinator/gate_config/fitness_change 审批弹窗、旧 CI 兼容说明 |
| 协同 | 提交面板（`commit-panel`） | `#/view/hek/协同/commit-panel` | 各仓独立状态、diff 预览、按仓提交确认与结果 |
| 设置 | 设置与恢复（`settings`） | `#/view/hek/设置/settings` | 应用/Core/Kit/项目版本、备份恢复、偏好设置 |

原型交互能力：左侧项目/模块/页面树导航；`navigate:` 跨页跳转；`openModal` / `closeModal` 弹窗（计划预览、审批、提交、迁移、修复、卸载等）；可点击切换的 Tabs；构建通过 `tsc -b` + `vite build`，12 个 JSON5 均通过解析与弹窗/路由引用检查。

### 28.2 本轮交互结果（已确认）

| # | 设计点 | 用户选择 | 原型落地 |
| --- | --- | --- | --- |
| 1 | 首页信息结构与密度 | **精简列表** | `projects.json5` 改为仅项目表 + 工作区表 + 少量入口；新增 `project-detail.json5` 承载详细状态与维护操作 |
| 2 | 初始化/升级向导形态 | **页面五步 + 计划弹窗** | 保持 `onboarding` 独立页面（时间线五步 + 配置/摘要/门禁推荐），计划预览、应用进度、检查结果、Agent 交接以弹窗呈现 |
| 3 | 门禁配置页交互组织 | **三组 Tabs 切换** | `gates-config` 改为「通用门禁 (8) / 前端门禁 (16) / 后端门禁 (16)」Tabs；每个 Tab 内为对应门禁表与操作；下方保留项目覆盖与审批说明；扩展 Tabs 组件支持点击切换 |
| 4 | 工作区看板首屏重点 | **总体规划 + 成员/契约/会话** | `workspace-board` 保持主仓 coordinator 总体规划卡、契约图、成员仓、会话与关联维护为首屏核心 |
| 5 | 页面版本文案 | **不出现任何 2.0 字样** | 全部原型页面移除 `2.0`/`2.0.0`/`2.x` 文案：版本统一显示为“当前版本 / Kit 一致 / 旧版 / 升级后”，迁移页标题改为“升级迁移向导” |
| 6 | 页面信息密度 | **页面尽量精简** | 12 个页面统一瘦身：移除大部分统计卡、长说明与重复弹窗；每页保留核心表格/表单 + 1–2 个关键操作与必要弹窗（如计划预览、审批、提交确认） |

### 28.3 第二轮交互结果（页面精简与文案）

- **无 2.0 字样**：原型 `src/views/hek/ui/**` 已全量移除 `2.0`/`2.x`/`2.0.0` 文本（含版本标签、迁移页标题、完成提示）；OpenSpec 版本展示为 `1.12`（避免子串歧义），项目版本状态使用“与 Kit 一致 / 旧版 / 升级后”。
- **页面精简**：12 个页面均做了收敛：
  - 首页：仅保留项目表 + 工作区表与 3 个关键入口；
  - 项目详情：状态摘要 + 维护按钮 + 最近回执，移除大块统计栅格；
  - 环境：依赖表 + Agent 表，删除重复说明卡；
  - 初始化：步骤时间线 + 核心配置 + 计划/交接/应用弹窗；
  - 升级迁移：迁移清单表 + 人工确认 + 计划/完成弹窗；
  - 诊断维护：发现表 + 卸载摘要 + 修复/卸载预览弹窗；
  - 门禁配置：三组 Tabs（每 Tab 5 行代表门禁）+ 项目覆盖摘要；
  - 门禁运行：单表按通用/后端/前端列结果 + 运行/报告弹窗；
  - 工作区看板：总体规划/契约并排 + 成员仓表 + 会话卡；
  - 审批中心：待审批表 + 审批人表 + 审批/配置/兼容说明弹窗；
  - 提交面板：各仓状态表 + 单仓 diff 预览 + 确认/完成弹窗；
  - 设置：版本与同步 + 备份表 + 精简偏好。
- 原型验收：`tsc -b`、`vite build` 通过；12 个 JSON5 页面解析与弹窗/路由引用检查通过；全量检索 `2.0`/`2.x` 为 0 命中。

### 28.4 与重构文档的关系

- 原型确认的 4 项交互决策纳入 §23（Desktop 接入）与 §24（工作区协同/看板/审批/提交）的界面实现约束：
  - 首页只做精简清单，详细状态/操作收敛到项目详情页；
  - 初始化/升级保持“页面五步 + 计划预览弹窗”模式，不改为全屏模态；
  - 门禁配置采用通用/前端/后端三组 Tabs，减少页面长度；
  - 工作区看板首屏固定为主仓总体规划 + 成员/契约/会话，弱化其他信息的首屏占比。
- 原型文件、页面路由与上述交互结果仅用于设计与验收对照，不改变 §27 已确定的后端/API/迁移/审批/门禁实现边界。
- 后续如继续交互，新增结论追加到本节并同步对应原型页面。


---

*§15–§28 为进行中的增量重构方案（v14 草稿），将随用户后续描述继续修订；最终实施前需与 §7–§13 的总体目标、兼容边界和路线合并评审。*
