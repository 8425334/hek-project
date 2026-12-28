## Why

Desktop 创建需求目前只有一个单步对话框：名称、单行描述、流程档位与成员仓；用户在创建前没有机会与 Agent 讨论真实意图，Agent 既不知道用户想做什么，也无法先调研项目、澄清范围或建议受影响仓库与流程档位。与此同时，`CreateChangeDialog` 的输入模型与现有 `AgentDock` 完全割裂：Agent 会话只在需求创建后存在，且每条消息都以一次性 CLI 进程运行、没有对话历史，无法承担多轮澄清。

此外，如果先创建空壳需求再讨论，会立即在仓库中生成活跃的 `openspec/changes/<id>/`（真实 OpenSpec CLI `new change` 只生成 `.openspec.yaml` 与 `README.md`），需求立刻因缺少 `proposal.md`/`tasks.md` 处于阻塞态并触发 governance 诊断；`change_id`、成员仓与档位也在讨论前被钉死（档位只能升级不能降级），取消讨论还会留下需要手工清理的目录与 `governance.json`。

因此需要在创建前增加一个 **需求澄清（explore/draft）** 阶段：用户与 Desktop 托管的 Agent 在只读讨论中厘清意图，Agent 只能提交结构化需求草案，用户在桌面端编辑并确认后才由现有 Desktop 创建通道写入 OpenSpec 与治理旁路，随后进入需求生命周期。

## What Changes

- 新增需求草案契约 `requirement-draft.v1`（`contracts/schemas/requirement-draft.v1.json`）：`schema_version`、`kind`、建议 `change_id`、`description`、可选 `goal`、`summary`、可选建议 `profile`、`workspace_id` 与 `member_paths`；由 Core 校验字段、长度与形状。
- 新增只读校验/预览 `validate_requirement_draft` 与 API 方法 `lifecycle.requirement.draft`：复用 `validate_change_id`、档位规则、工作区成员/身份校验、OpenSpec 就绪检查与目标目录冲突预检，返回规范化预览（effective schema、coordinator/member change id、成员计划）与诊断；不写任何项目文件。
- `desktop_requests` 新增会话绑定的 `requirement.draft` 操作：仅有效 Desktop 会话可提交（复用 `HEK_DESKTOP_SESSION_ID/TOKEN` 校验），记录进入全局请求队列；支持 `approved`/`rejected`/`failed` 决策与结果校验、同会话未决草案去重、会话结束取消未决草案与事件通知。
- 新增 MCP 工具 `hek_requirement_propose`：先调用只读校验，校验通过后把草案提交为当前 Desktop 会话的 `requirement.draft` 请求并返回 pending，由桌面端确认；Agent 不能自行创建需求。
- 收紧创建通道边界（**BREAKING**）：移除 MCP 工具 `hek_requirement_create`；`lifecycle.requirement.create` 的 Desktop channel 校验对无 `profile` 的 legacy 创建同样生效；`profile` 仍只能由 Desktop 选择并以 `selected_by: desktop-gui` 钉住，草案里的 `profile` 仅为非绑定建议。`create_requirement` 新增可选 `goal` 并透传给 `create_change`。
- Desktop 新增 `PageKey.REQUIREMENT_CREATE` 创建前澄清页与 `RequirementCreateController`：左侧为可编辑草案表单（`change_id`、多行描述、`goal`、档位选择器、成员仓列表、草案摘要与诊断），右侧为参数化的 `AgentDock` 讨论区与终端入口；工作区概览“新建需求”改为导航到该页；页内表单同时承担无 Agent/跳过讨论的直接创建路径，原 `CreateChangeDialog` 主入口退役。
- 抽取可复用的 Agent 会话控制器：讨论期间保持同一个 Desktop 会话（`kind="requirement-draft"`）跨多轮不变；每轮仍调用一次性 CLI，但由 Desktop 维护有界对话记录并注入 prompt 提供上下文；增加发送繁忙保护、停止与会话/终端清理；`RequirementDetailController` 复用该控制器并保持既有行为。
- 草案提案消费：Desktop 轮询/监听会话绑定的 pending `requirement.draft`，展示建议摘要与字段；用户“采用建议”后写入可编辑表单（不自动创建、不静默覆盖已编辑内容），确认创建时先只读校验再调用 `create_requirement`（Desktop channel），成功把请求标记 `approved`（含创建结果），拒绝标记 `rejected`，创建失败保持 draft 可重试并展示诊断。
- 新增 Desktop 本地草稿存储 `requirement-draft`（`~/.hek-desktop/v2/requirement-drafts/<key>.json`，权限 `0600`）：保存对话事件与表单值以支持离开页面/重启后恢复，仅在本地、绝不写入项目仓库；创建成功或显式丢弃后清除。
- 创建成功后导航到需求详情页并把已确认草案摘要作为 handoff（初始活动卡 + 预填继续 prompt），由 Agent 按当前档位与 OpenSpec 产物图补齐 `proposal.md` 等产物；创建时不预写 `tasks.md` 等 OpenSpec 产物，`check_phase` 与 governance 现有语义及 legacy 行为保持不变。
- 同步 Agent 指引与文档：engineering Skill 新增 `references/requirement-draft.md`（并加入 `SKILL_REQUIRED_FILES` 与 manifest）、root 模板、onboarding guide 模板、MCP `INSTRUCTIONS`/工具描述、hooks/governance remedy 文案，以及 `docs/desktop-v2-ui.md`、`README.md`、`docs/refactor-baseline.zh.md` 相关流程章节。
- 诊断目录新增需求草案/创建相关诊断码（`requirement.draft-invalid`、`requirement.draft-conflict`、`requirement.create-forbidden`），补齐中英文 i18n、Core 单测与 Desktop 离屏测试；Core 与 Desktop 按规则各自 bump 版本。

## Capabilities

### New Capabilities

- `requirement-draft`: 创建前需求澄清与结构化草案契约、只读校验/预览、会话绑定草案请求队列、MCP 提案工具、创建通道收紧、Agent 指引与创建后交接。

### Modified Capabilities

- `workspace-scope`: 新增“需求创建讨论流程”要求：工作区概览新建需求入口导航到独立创建页，页内结合 Agent 讨论与可编辑草案表单完成确认创建，支持本地草稿恢复、失败保留与创建后交接需求详情。

## Impact

- Core：`hek-core/src/hek_core/contracts/schemas/requirement-draft.v1.json`、`contracts/diagnostics.yaml`、`engine/lifecycle/draft.py`（新增只读校验）与 `engine/lifecycle/service.py`、`engine/desktop_requests.py`、`mcp/tools.py`、`mcp/server.py`、`api/server.py`、`assets/engineering/SKILL.md` 与 `references/requirement-draft.md`、`assets/guides/agent-onboarding.md.tmpl`、`assets/templates/root/*.tmpl`、`engine/onboarding/engineering_skill.py`、`engine/governance.py`、`engine/hooks.py`、相关 tests。
- Desktop：`src/hek_desktop/navigation.py`、`windows/main_window.py`、`pages/workspace_overview_page.py`、`pages/requirement_create_page.py`（新增）、`pages/requirement_create_controller.py`（新增）、`pages/agent_session_controller.py`（抽取）、`pages/lifecycle_controller.py`、`pages/requirement_detail_page.py`、`components/lifecycle/agent_dock.py`、`components/lifecycle/create_dialog.py`（退役/回收）、`components/lifecycle/*`（新草案表单/提案卡）、`services/lifecycle_service.py`、`services/desktop_request_service.py`、`services/requirement_draft_store.py`（新增）、`i18n.py`、`tests/test_gui_offscreen.py`、`tests/test_*` 新增单测。
- 数据：全局 HEK 目录 `<global>/requests/<project-key>/req-*.json` 新增 `requirement.draft` 请求记录；Desktop 本地目录 `~/.hek-desktop/v2/requirement-drafts/*.json`；确认前不写入项目仓库；创建成功仍只产生原有 OpenSpec 脚手架与 `governance.json`。
- 兼容性：**BREAKING** 移除 MCP `hek_requirement_create`，外部依赖该工具的直接创建改为“提交草案 + Desktop 确认”；`lifecycle.requirement.create` 无 Desktop channel 的 JSON-RPC 调用被拒绝；legacy 需求在没有 `profile` 时仍可由 Desktop 直接创建，阶段检查与治理语义不变。
- 用户与运营：用户可在创建前与 Agent 多轮讨论、预览并编辑草案；无 Agent CLI 时表单仍可直接创建；取消/离开讨论不产生仓库残留。
