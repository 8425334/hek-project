# Design

## Design Summary

本设计为 `add-skill-review-workbench` 创建独立 P1 交互增强：在现有 `SkillDraftCard`/`SkillUpdateDialog`、`SkillService`、`skill.create`/`skill.update` 审核数据与事务边界之上，升级为**左右分栏的 Skill 审查工作台**（文件树/diff + 只读预览/风险/安全/诊断）、**版本绑定的编号批注**与**显式确认失效/刷新**交互。

借鉴 `D:\project-personal\linksense` 的 `skill-update-dialog.tsx`、`capability-risk-summary.tsx` 及交互式预览标注/版本冻结模式，但独立实现 PySide6/Python，不复制 CPAL-1.0 源码或 React 技术栈。审查工作台只展示/收集用户意图；风险/摘要/diff/revision 与最终 apply 仍由 Core `skill-risk.v1`、`creator`、`skill_update`、desktop 请求队列与 kernel 事务信任。

## Scope and Constraints

- In scope:
  - Desktop 分栏审查工作台（draft 与非内置 Skill update 两种 review）：文件树/diff/`base_revision→new_revision`、只读预览/风险摘要/安全/诊断、可访问分隔线、窄窗堆叠、状态保持、长内容滚动/复制。
  - 编号批注组件/状态：文件/行/预览选区批注、定位/编辑/删除/清空、批量发送、review key 绑定、冻结预览/revision、陈旧失效、成功清空/失败保留、草案 revise 对话流与更新本地审查笔记。
  - 显式确认/过期/取消/取消后失效、异步进度/错误/成功、`skills_changed` 刷新。
  - Core 审查只读数据字段/定位元数据的增量支持（如需要）；旧 draft/update/API 兼容。
- Out of scope:
  - 不实现 P0 配置向导、P2 推荐答案/等待策略、P3 统一输入草稿/IME 规范（由各自独立变更承载）；不新增独立侧聊/富内容卡片系统/浏览器标注引擎；不引入第三方 UI 依赖；不新增 Desktop UI 测试套件。
  - 不改变受保护审批/事务边界：确认仍走既有 `skill.create`/`skill.update` 的 Desktop 请求/plan/approval_reference/revision/`confirm=true`；批注不写入 Skill 包/计划/项目事实；不在批注发送时直接写 Skill 文件。
- Constraints:
  - Core Python 3.11+ 零第三方依赖；复用 `engine/skills/{creator,skill_update,risk,service}.py`、`engine/desktop_requests.py`、kernel apply/plan/rollback/operation lock，确保 `skill-risk.v1`/diff/revision/plan snapshot 行为不变。
  - Desktop 遵守 `docs/desktop-v2-ui.md` 分层：组件只依赖 Qt/theme/i18n/metrics 并发出意图信号；控制器编排/services Qt-free 懒调用 Core；`async_task.submit` + 单调序号；无硬编码文案、中英文 `retranslate()`；组件不直接写文件/计算 Core 权威数据。
  - 只读预览只加载已校验/bounded 的 draft/候选文件文本，不执行脚本、不返回凭据值；批注/预览选择不写入 Skill 文件；发送给 Agent 的批注内容限定为文件/行/用户要求，不泄露内部隐藏提示词/绝对路径/DOM 内部信息。
  - 版本/过期/取消/失败必须 fail-closed：旧确认/旧批注不能用于新内容；取消/失败不改已安装 Skill；成功后才刷新。
- Assumptions:
  - `harden-skill-lifecycle` 已提供 `skill-risk.v1`、`approval_reference`/`content_digest`/`expires_at`、`revision`/`changes` diff、`skill.create`/`skill.update` plan/apply、`skills_changed` 刷新链与 `SkillDraftCard`/`SkillUpdateDialog` 基线。
  - 现有 draft/update payload 已包含文件元数据/风险/安全/诊断；若预览正文未随 payload 返回，由 Core 只读接口按 bounded 规则提供或由已加载 draft/候选文件安全读取，不改变安装事务数据。
  - Android/Web 标注引擎（Selecto）不直接迁移到 PySide6；HEK 使用文件树/文本行/预览区块选择/批注列表等 Qt 原生交互实现等价语义。

## Current State

- Entry points:
  - `hek-core/src/hek_core/engine/skills/creator.py`：草案创建/校验/plan/apply，返回 `approval_reference`/`content_digest`/`risk_summary`/`expires_at`，草稿文件存储 `v2/skill-drafts/`；`skill-update.py` 计划返回 `mode`/`base_revision`/`new_revision`/`changes`/`risk_summary`/安全/诊断；`risk.py` 生成 `skill-risk.v1` 与 `skill_revision`。
  - `hek-core/src/hek_core/engine/skills/skill_update.py`：`skill.update.plan/apply` 使用 revision 乐观锁/文件 diff/staging/备份/回滚/回执；`creator.py`/`desktop_requests.py` 绑定 session/draft/request/approval reference/content digest/expiry。
  - `hek-desktop/src/hek_desktop/components/skills/skill_draft_card.py`：`SkillDraftCard` 纵向卡片展示风险摘要/审批引用/有效期/环境安全矩阵/文件列表只读预览/安装/继续修改/取消；`components/skills/skill_update_dialog.py`：`SkillUpdateDialog` 单栏编辑/替换表单、预览文本/确认/取消；`components/skills/skill_annotation.py` 尚不存在。
  - `hek-desktop/src/hek_desktop/pages/workspace_chat_controller.py`：轮询 `skill.create` 请求→`skill_draft` 事件/卡片；安装/继续修改/取消；`pages/skills_controller.py`/`services/skills_service.py`：更新对话框、`update_plan/apply`、`skills_changed`；`components/settings/skills_section.py` 更新按钮。
  - `hek-desktop/src/hek_desktop/pages/conversation_runtime.py`/`components/lifecycle/agent_dock.py`：`skill_draft` 事件持久化与卡片渲染；当前没有分栏工作台/编号批注/版本冻结批注流。
- Current owners: Core 拥有 risk/diff/revision/plan/apply/审批引用/事务权威；Desktop 组件负责展示与意图；`WorkspaceChatController` 拥有草案请求轮询/卡片事件/安装/继续修改编排；`SkillsController` 拥有设置页更新对话框与异步刷新；services 负责 Core 适配。
- Evidence: `openspec/changes/harden-skill-lifecycle/**`、`openspec/changes/add-skills-creator/**`、`docs/skill-packs.md`、`docs/desktop-v2-ui.md`、`hek-core/tests/unit/{test_skill_trust,test_skill_update,test_skill_creator,test_api}.py`、`hek-desktop/src/hek_desktop/components/skills/{skill_draft_card,skill_update_dialog}.py`、`hek-desktop/src/hek_desktop/pages/{workspace_chat_controller,skills_controller}.py`。

## Architecture and Relationship Topology

```mermaid
flowchart LR
    subgraph Desktop
        DraftEvent[skill_draft event / update plan]
        WB[SkillReviewWorkbench\nfile tree + diff | preview/risk/safety/diagnostics]
        Ann[SkillAnnotation\nnumbered local annotations]
        Confirm[Confirm / progress / expiry]
        ChatCtl[WorkspaceChatController\ndraft revise flow]
        SkillsCtl[SkillsController\nupdate plan/apply]
        Svc[SkillsService]
        WB --> Ann
        WB --> Confirm
        Confirm --> ChatCtl
        Confirm --> SkillsCtl
        ChatCtl --> Svc
        SkillsCtl --> Svc
        DraftEvent --> WB
    end
    subgraph Core
        Risk[risk.py\nskill-risk.v1 + revision]
        Creator[creator.py\nskill.create]
        Update[skill_update.py\nskill.update]
        Req[desktop_requests.py\nskill.create approval]
        Kernel[kernel apply/backup/receipt]
        Creator --> Risk
        Creator --> Req
        Update --> Risk
        Update --> Kernel
        Creator --> Kernel
    end
    Svc --> Creator
    Svc --> Update
```

边界：批注/选中行/文件预览为 Desktop 本地审查状态，不写入 Skill 包/计划/项目事实，不进入 Core 事务输入；Core 仅提供权威 diff/revision/risk/safety/diagnostics/审批引用/安装事务；发送批注走现有对话 revise 流程或本地更新笔记，不绕过显式确认。

## Responsibilities

| Component / module | Responsibility | Depends on | Must not own | Change type |
|---|---|---|---|---|
| `engine/skills/creator.py` / `skill_update.py` / `risk.py` | 维持/按需扩展审查只读 payload：bounded 候选文件/行号定位/风险/安全/诊断、approval reference/digest/revision 绑定；不执行脚本/不暴露 secret；保持 create/update plan/apply 事务语义 | `store`、`service`、kernel | UI 批注/持久化、直接写文件 | modify（如需） |
| `engine/skill_audit.py` / `contracts/diagnostics.yaml` | 审查/批注反馈/确认结果相关审计（无敏感内容/隐藏提示词）；如有新诊断登记 remedy | 现有审计 | 保存批注原文到不应写入处、保存 secret | modify |
| `api/server.py` / `mcp/tools.py` | 若审查只读候选/定位字段需经 API 返回，增量兼容现有 envelope/字段；不新增绕过 Desktop 确认的写入口 | `creator`、`skill_update` | 批注状态持久化、直接写 Skill | unchanged/modify |
| Desktop `components/skills/skill_review_workbench.py` | 分栏审查布局、文件树/diff/预览/风险/安全/诊断、可访问分隔线/窄窗堆叠/状态保持；只发意图信号 | Qt/theme/i18n/metrics、共享控件 | 调 Core/计算权威 diff/revision/写文件 | add |
| Desktop `components/skills/skill_annotation.py` | 编号批注模型/列表/定位/编辑/删除/清空/批量发送意图、review key 绑定展示、冻结/过期提示；只发意图信号 | Qt/theme/i18n/metrics | 调服务/发送 Agent/写文件 | add |
| Desktop `components/skills/skill_draft_card.py` / `skill_update_dialog.py` / `components/settings/skills_section.py` | 作为工作台入口/宿主或兼容回退；更新入口/调用流程保持；组件纯展示/意图 | Workbench/Annotation、Qt/theme/i18n | 计算 diff/risk/revision、调服务、写文件 | modify |
| Desktop `pages/workspace_chat_controller.py` | 草案 review key/事件/过期/取消/继续修改/批注反馈到现有 Skills Creator revise 流程、忙队列/预填、失败保留、确认/刷新 | `SkillsService`、`DesktopRequestService`、async_task | 批注持久化到 Skill/项目、直接写文件 | modify |
| Desktop `pages/skills_controller.py` / `services/skills_service.py` | 更新 review 的异步 plan/apply、批注本地笔记、过期/修订/preview 失效、确认/取消/错误/刷新；Qt-free 适配 | `SkillsService`、async_task、i18n | 直接调用引擎/写文件 | modify |
| `i18n.py` / `ui/style.py` | 工作台/批注/确认/错误/过期/进度等中英文文案与样式、`retranslate()` | language/theme | 外部 Skill 文案 | modify |

## Runtime Flows

### Draft review workbench and annotations

```mermaid
sequenceDiagram
    participant U as User
    participant ChatCtl as WorkspaceChatController
    participant WB as SkillReviewWorkbench
    participant Ann as Annotations
    participant Agent as Agent (Skills Creator revise)
    participant Svc as SkillsService

    ChatCtl->>WB: skill_draft event + files/risk/safety/diagnostics/ref/expiry
    U->>WB: select file/line/preview -> add numbered annotations
    Ann->>Ann: bind annotations to review_key(draft_id,request_id,digest)
    Ann->>WB: freeze preview/review key while pending annotation
    U->>WB: Send batch annotations / Continue editing
    WB->>ChatCtl: feedback_requested(review_key, annotations, text)
    ChatCtl->>ChatCtl: validate review_key still current; stale -> reject + prompt re-annotate
    alt conversation idle
        ChatCtl->>Agent: existing tag/revise prompt (user text + annotation context)
        Agent-->>ChatCtl: accepted/new draft via hek_skill_propose
        ChatCtl->>WB: clear submitted annotations + show new/updated state
    else busy/failure
        ChatCtl->>WB: queue/prefill or preserve annotations/error; no success clear
    end
    U->>WB: explicit Install on fresh preview
    WB->>ChatCtl: confirm_requested(current draft/plan/ref)
    ChatCtl->>Svc: skill.create.plan/apply + approval reference
    Svc-->>ChatCtl: progress/receipt/error
    ChatCtl-->>WB: result; success skills_changed; cancel/failure unchanged
```

### Update review workbench

```mermaid
sequenceDiagram
    participant U as User
    participant SkillsCtl as SkillsController
    participant Dlg as SkillReviewWorkbench(update)
    participant Svc as SkillsService

    U->>SkillsCtl: open update for non-builtin skill(revision)
    SkillsCtl->>Svc: read SKILL.md / current preview metadata
    U->>Dlg: edit content/description/version or choose source zip/folder
    U->>Dlg: Preview update
    Dlg->>SkillsCtl: preview_requested(payload)
    SkillsCtl->>Svc: skill.update.plan(revision, mode, source/edit)
    Svc-->>Dlg: plan {base/new revision, changes, risk, safety, diagnostics}
    U->>Dlg: add local review annotations / inspect diff/preview
    U->>Dlg: Confirm update
    Dlg->>SkillsCtl: confirm_requested(plan_id/revision)
    SkillsCtl->>Svc: skill.update.apply(confirm=true)
    alt success
        Svc-->>SkillsCtl: receipt/revision
        SkillsCtl->>Dlg: close/refresh skills_changed + reload
    else failure/stale/cancel
        Svc-->>Dlg: localized error/stale prompt; old skill intact
    end
```

失败分支：内容/源文件变化 → 重现 preview 前 confirm 禁用、旧批注 stale；过期/取消 draft 禁用安装；批注发送失败/忙保留；取消/失败不写目标 Skill；resize/tab/展开不丢批注/预览/编辑内容（按 review 会话）。

## Interfaces and Data

- Inputs / outputs:
  - Draft review 数据沿用 `skill_draft` 事件与 `api`/MCP `skill.create` payload：`draft_id/request_id/name/version/scope/description/summary/safety/risk_summary/approval_reference/content_digest/expires_at/diagnostics/files`（文件含 path/bytes/content；仅 draft/更新候选 bounded 文本，无凭据值）。
  - Update review 数据沿用 `skill.update.plan` 响应：`plan_id/skill/scope/mode/base_revision/new_revision/changes{added,modified,deleted,unchanged_count}/files/preview{name/version/description/scripts/actions/env_required/safety/risk_summary/env_status}/risk_summary/diagnostics`；如缺少候选文件只读内容，Core 可新增兼容只读字段（如 `preview_files`/`files[].content` bounded，不改变 `plan/apply` 必填/校验/事务）或由已校验候选文件安全提供。
  - Desktop 本地 annotation（仅内存/审查会话）：`{id, number, file, line?, side?, anchor_text?, text, created_at}`；review key：draft `{kind:"draft", draft_id, request_id, content_digest, expires_at}` 或 update `{kind:"update", skill, scope, base_revision, new_revision, mode, source_token}`；annotations 数量/单条长度有界（如 ≤100 条、每条 ≤4000 字符），不进入 Core Skill 包/计划/审计原文持久化。
  - Batch feedback 发送到草案 revise 流程：进入当前对话的 tag/继续修改消息，只包含用户要求 + 文件/行号/批注文本；不包含内部隐藏提示词/绝对本地路径/原始 DOM；成功产生新 draft/事件后再刷新。更新审查批注仅本地显示/取消丢弃。
  - Confirmation payload 继续使用既有 `draft_id/plan_id/scope/project_root/session_id/approval_reference/confirm=true`，不新增绕过它们的直写接口；旧无批注/旧请求保持兼容。
- Validation and errors:
  - 批注/反馈输入校验大小/数量/文件路径/行号范围/文本非空；review key 与当前内容/digest/revision/expiry 不匹配时返回/显示 stale 诊断并拒绝发送/确认；过期/取消/未知 plan/draft/approval 引用等沿用既有 `skill.approval-invalid`/`skill.draft-not-found`/`plan.changed`/`skill.update-conflict`/`operation.confirm-required` 等 blocked envelope/本地化错误。
  - 更新/草案审查只读数据校验 bounded/编码/路径，不执行脚本；错误不泄露 secret/内部绝对路径。
- Persistence / schema:
  - 不新增数据库/项目事实/Skill 包文件；不改变 `skill-drafts/`、`v2/skill-credentials.json`、plan store/backups/receipts schema（除非只读 preview 字段为向后兼容增量）。
  - Desktop 批注/预览选择/工作台布局仅审查会话局部状态（草案事件/更新对话框生命周期）；关闭/完成/取消清除对应审查状态；不跨设备同步。
- Compatibility:
  - 旧 `SkillDraftCard`/`SkillUpdateDialog`/`skill.create`/`skill.update`/API/MCP/resources/approval reference/revision 事务与旧请求保持兼容；旧客户端不发送批注字段；新工作台为增量展示/交互；不引入第三方依赖/UI 测试套件。

## Quality and Operations

- Security and permissions:
  - 批注/反馈只含用户可见文件/行/要求，不泄露隐藏提示词/绝对路径/Secret；只读预览不执行候选脚本；确认继续走显式用户动作+匹配审批引用/plan/revision；陈旧版本/过期/取消/跨会话 fail-closed；组件不直接写 Skill/项目文件；不把批注写入 Core 审计原文（仅计数/结果等元数据）。
  - 更新/草案事务保持现有备份/回滚/操作锁/回执/权限边界，不因 UI 展示读取降低任何校验。
- Reliability:
  - 布局/预览/批注/确认状态在 resize/tab/展开/语言切换下保持；发送失败/忙/取消保留批注；成功只在接受后清空已提交；新 preview 生成后旧确认/批注失效；陈旧异步响应按单调序号丢弃；失败回滚由 Core 保证。
- Observability:
  - Core 既有 plan/receipt/audit 继续记录 Skill/scope/revision/diff 计数/审批引用/结果；Desktop 仅本地展示/错误可定位当前 review/request/诊断；如需审计批注发送事件仅记录请求 id/review key/批注数量/结果，不记录内部提示词/秘密。
- Performance and capacity:
  - 文件树/预览/只读内容按 Core bounded draft/候选文件限制，按需展开/加载；diff 复用 Core hashes；批注数量/长度有界；不全量复制大文件/不常驻动画循环；长文本滚动/折叠渲染避免撑爆布局。
- UX / accessibility:
  - 左右分栏清晰、键盘可操作分隔线/文件树/标签/批注/按钮，焦点可见；窄窗口自动上下堆叠并保最小可用宽度；长路径/行号/译文换行不溢出；长预览可滚动/复制；中英文 i18n + `retranslate()`；加载/提交/成功/失败/过期/陈旧/禁用状态明确；reduced-motion 安全；组件只发意图信号。

## Delivery and Rollback

- Implementation order:
  1. Core review 只读数据/定位/审计/诊断增量（如有）+ 兼容/兼容性测试（`test_skill_update.py`、`test_skill_trust.py`、`test_skill_creator.py`、`test_api.py`）。
  2. Desktop `SkillReviewWorkbench` 分栏/文件树/diff/预览/风险/安全/诊断 + 分隔线/响应式/状态保持；接入 draft/update 数据。
  3. Desktop `SkillAnnotation`/编号批注、review key 冻结/陈旧拒绝、批量反馈到草案 revise/忙碌队列或预填、更新本地审查笔记；显式确认/过期/取消/刷新/failure 状态；i18n/style。
  4. 文案/文档、版本递增、全量测试、编译/离屏冒烟、OpenSpec 校验。
- Migration / rollout:
  - 无数据库/Skill 格式迁移；只读 preview 字段/批注 UI 为向后兼容增量；Core 先发布（若新增只读字段，默认兼容），Desktop 后发布；旧 Desktop 忽略新增只读字段，旧 Core 无新字段时工作台可降级为现有文件列表/摘要；回滚前无持久化批注数据需清理。
- Rollback:
  - Desktop 回滚到旧 `SkillDraftCard`/`SkillUpdateDialog`，已安装 Skill/草稿/更新计划/审批/凭据数据不变；批注仅会话内状态不存在持久化残留；Core 只读字段回滚为忽略/删除可选字段，恢复版本快照/文案/测试；不得回滚用户已确认的 Skill/项目事实。
- Stop conditions:
  - 若只读预览/批注能执行脚本、泄露凭据/隐藏提示词/绝对路径，或批注发送绕过显式确认/审批引用/plan/revision 写入目标文件 → 停止发布。
  - 若内容/revision/expiry 变化后旧批注/旧确认仍可发送/apply，或取消/失败后旧 Skill 被改写，或工作台组件直接调用 Core 引擎/写文件 → 停止发布。
  - 若旧 draft/update/API/MCP/事务行为回归或引入第三方依赖/UI 测试套件 → 停止发布。

## Decisions and Alternatives

### D1: 审查工作台用左右分栏组合现有 draft/update payload，复用 Core 权威 diff/revision/risk
- Choice: Desktop `SkillReviewWorkbench` 把 review 数据拆为左侧文件树/diff/变更文件与右侧只读预览/风险/安全/诊断；diff/revision/risk 以 Core 返回为准；布局、选择、批注、确认状态由工作台/控制器持有。
- Reason: 现有 `skill.update.plan`/draft payload 已提供大部分结构；分栏显著提升文件/差异可读性；不复制计算逻辑，避免权威漂移；符合 LinkSense 预览审查交互。
- Alternatives: 保留纵向单卡片/单栏对话框（文件多/diff 难读）；在前端重算 diff/risk（重复/不一致）；新增独立大型页面/第三套对话框（复杂度/重复）。
- Consequences: 需要响应式分栏/状态保持/组件组合；Core 可能需补 bounded 候选只读内容字段；旧 draft/update 组件可作为降级/兼容入口。
- Owner: `components/skills/skill_review_workbench.py`、`pages/{skills,workspace_chat}_controller.py`。

### D2: 批注仅存 Desktop 审查会话并绑定 review key，不写入 Skill/计划/Core 原始内容
- Choice: 新建 `SkillAnnotation` 本地状态/组件，批注绑定 draft/request/content_digest 或 update skill+scope+base/new revision/mode；冻结当前预览/revision；发送给草案 revise 只传文件/行号/文本/用户要求，更新审查批注仅本地。
- Reason: 批注是审查交互元数据，不属于 Skill 产物；review key 绑定能防止旧批注误用于新版本；避免把用户/内部批注泄露到 Skill 包/计划/日志。
- Alternatives: 把批注写入 `manifest`/Skill 文件/plan extra（污染产物/泄露/难清理）；让 Agent/预览直接修改源码（绕过显式确认/分层）；只做纯文本对话不做定位（反馈效率低）。
- Consequences: 需 review key 过期/stale/失败保留逻辑；更新 dialog 取消即弃；草案批注在对话忙时排队/预填；旧流程无批注仍兼容。
- Owner: `components/skills/skill_annotation.py`、`pages/workspace_chat_controller.py`、`pages/skills_controller.py`。

### D3: 显式确认基于新鲜 preview/plan/审批引用，UI 只发意图，不绕过既有事务
- Choice: 工作台 confirm 仅在当前未 stale/未过期且 preview/plan/revision/approval reference 匹配时启用；确认由 controller 调 `SkillsService`/`DesktopRequestService` 走既有 `skill.create`/`skill.update` 的 confirm=true/plan_id/approval_reference；取消/失败不写目标；成功 `skills_changed` 刷新。
- Reason: 保持 `Plan → Confirm → Apply → Receipt`、审批引用/内容摘要/修订锁与回滚边界；用户只在明确当前版本上确认；避免 UI 作为第二个事务实现。
- Alternatives: UI 直接写文件/直接调 Core 引擎（违反分层/绕过事务）；允许修改后沿用旧 preview/confirm（可能安装未审查内容）；取消后自动回退部分写入（破坏旧 Skill）。
- Consequences: 需要 preview 失效/过期/取消/确认状态管理、异步进度/错误与刷新；旧 `skill.create`/`skill.update` 行为不变；更新/草案审查无独立持久化状态。
- Owner: `pages/{skills,workspace_chat}_controller.py`、`services/skills_service.py`、Core `creator`/`skill_update`。

### D4: 无 Desktop UI 测试套件，采用纯逻辑/兼容单元测试 + compileall + 临时离屏脚本
- Choice: 既有 Core review/revision/plan/apply 测试加强；Desktop 使用 `compileall` 与 `QT_QPA_PLATFORM=offscreen` 临时脚本构造 `SkillReviewWorkbench`/批注/对话框验证布局、信号、stale 禁用、失败保留、刷新；人工冒烟关键流程。
- Reason: 仓库已移除 Desktop UI 测试目录且约定不新增 UI 套件；把权威逻辑放 Core/控制器便于纯 Python 测试；离屏脚本覆盖关键渲染/信号回归。
- Alternatives: 重新引入 UI 单测套件（违反约定/维护成本）；只靠编译（批注/stale/布局回归风险高）。
- Consequences: 需要维护临时验证脚本/文档记录；组件保持轻量/状态外置。
- Owner: Desktop components/controllers、Core tests、docs/desktop-v2-ui.md。

## Verification Strategy

| Risk / acceptance criterion | Verification level | Exact command or evidence | Expected result |
|---|---|---|---|
| 审查工作台文件树/diff/预览/风险/revision 与只读边界 | unit + offscreen | `python -m unittest hek-core/tests/unit/test_skill_update.py hek-core/tests/unit/test_skill_trust.py hek-core/tests/unit/test_skill_creator.py -v` + `python -m compileall -q hek-desktop/src/hek_desktop` + 临时 `SkillReviewWorkbench` 脚本 | 显示 revision/diff/风险/安全/诊断；预览只读不执行脚本；零目标写入 |
| 编号批注增删/批量发送/版本冻结/陈旧失效/失败保留 | unit + offscreen | 临时离屏脚本验证批注信号/stale/失败保留/成功清空 + Core 相关 review key/digest/revision 校验测试 | 旧版本批注拒绝；失败保留；成功仅清已提交；不写 Skill/项目 |
| 批注反馈到草案 revise/忙碌队列或预填/更新本地笔记 | unit + offscreen | 临时脚本构造 `WorkspaceChatController`/工作台验证空闲发送、忙保留/预填、更新取消无写入 | 不写文件；空闲进入 revise；忙不丢批注/不重复 turn；取消旧 Skill 不变 |
| 显式确认/过期/取消/计划 stale/成功进度与刷新 | unit + offscreen | `python -m unittest hek-core/tests/unit/test_skill_update.py hek-core/tests/unit/test_skill_trust.py hek-core/tests/unit/test_api.py -v` + 临时工作台/对话框脚本 | 内容修改后确认失效；过期/取消不 apply；失败旧 Skill 完整；成功 `skills_changed` 刷新 |
| Desktop 布局响应式/键盘/语言切换/长文本/旧流程兼容 | build/manual | `python -m compileall -q hek-desktop/src/hek_desktop` + 临时离屏脚本构造 `MainWindow`/工作台/对话框验证 resize/键盘/语言切换/旧 draft-card 回退 | 编译 0；无溢出/焦点可见/状态保留；旧流程兼容 |
| 现有 Skill 创建/更新/MCP/API/资源兼容 | unit | `python -m unittest hek-core/tests/unit/test_skills.py hek-core/tests/unit/test_skill_creator.py hek-core/tests/unit/test_skill_update.py hek-core/tests/unit/test_mcp.py hek-core/tests/unit/test_api.py hek-core/tests/unit/test_contracts.py -v` | 既有行为全部通过，旧无批注请求/旧字段兼容 |
| 版本/快照/OpenSpec | unit/contract | 按改动 `python scripts/bump_version.py --core`/`--desktop`（或 `--all`）后 `python -m unittest hek-core/tests/unit/test_versioning.py hek-core/tests/unit/test_version_snapshot.py -v`；`openspec validate add-skill-review-workbench --strict --no-interactive` | 版本一致、快照同步、OpenSpec valid |

## Risks and Open Questions

| ID | Risk or question | Impact | Recommendation / mitigation | Blocks implementation? |
|---|---|---|---|---|
| R1 | LinkSense 为 CPAL-1.0；复制源码/文案/样式存在许可证/归属风险 | 法律/合规 | 只借鉴交互形式/协议并独立 PySide6/Python 实现，不复制源码/测试/文案 | no |
| R2 | 批注/反馈可能意外携带隐藏提示词、绝对本地路径或内部信息 | 信息泄露 | 批注结构限定文件相对路径/行号/用户文本/要求；不包含隐藏提示词/绝对路径/DOM 内部数据；审计不存原文；测试检查 | no |
| R3 | 只读预览候选文件可能触发脚本/大文件/符号链接/Secret 读取 | 安全/性能 | 只读取 Core 已校验 bounded draft/候选文件文本，不执行；拒绝符号链接/大文件；不读取凭据文件/不返回 Secret；复用 limits | no |
| R4 | 批注/review key 与版本/digest/revision/expiry 同步复杂，可能出现旧批注误发/确认未失效 | 错用旧审查 | review key 明确绑定全部标识；内容/源/批注/过期变化重置 preview/确认/批注 stale；每次发送/apply 前 controller 校验；测试 stale/过期/竞争 | no |
| R5 | 审查工作台/分栏/批注组件复杂且无 Desktop UI 测试套件 | UI 回归/维护风险 | 组件只展示/意图，状态/校验/匹配放控制器/Qt-free service；compileall+临时离屏脚本覆盖 resize/语言/批注/失效；人工冒烟 | no |
| R6 | 草案批注发送可能打断运行中 Agent turn/重复 turn/丢失批注 | 体验/执行冲突 | 空闲才发送进入现有 revise；忙时排队或预填，不启动冲突 turn；失败保留；沿用 events/序列匹配 | no |
| R7 | 大文件/长 diff/大量批注导致 UI 卡顿或布局撑破 | 性能/可用性 | 按需加载/展开、滚动/折叠、批注数量/长度上限、复用 bounded 文件/哈希 diff；大文本不全部渲染进标签 | no |
| R8 | 就更新对话框取消/失败时本地批注/编辑状态处理不一致 | 数据丢失/困惑 | 明确更新审查批注本地笔记仅会话有效、取消无写入；失败保留批注/输入；成功清空/刷新；测试覆盖 | no |

## Developer Confirmation

Implementation must not start until the developer explicitly confirms the material choices and all blocking questions are resolved.

- [ ] C1 Confirm the recommended architecture and component boundaries in D1/D2/D3.
- [ ] C2 Confirm interface, data, compatibility, and migration choices in D1/D2/D3（含 review key/批注本地状态、只读 preview 字段兼容、确认继续绑定既有审批/事务）.
- [ ] C3 Confirm delivery, rollback, verification, and accepted residual risks in D1/D2/D3/D4/R1/R2/R3/R4/R5/R6/R7/R8.
- [ ] C4 Resolve every item marked as blocking in Risks and Open Questions（当前无阻断项）.
