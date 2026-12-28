# Design

## Design Summary

在现有门禁引擎之上补齐两层用户级/项目级配置管理与完整 Desktop 交互，而不是重写门禁执行器：

1. 复用 `engine/gates` 的目录、解析、校验、高风险检测、Plan/Apply、执行与 `gate-report.v1` 能力；
2. 在 Core 增加可选「全局通用门禁」配置层（`<global HEK dir>/gates-config/gates.yaml`），与项目 `.hek/project/gates.yaml` 合并并标注来源；未配置全局层时行为与现状完全一致；
3. 在 Desktop 设置窗口增加第 3 个导航页「通用门禁」，在 Project Detail 增加门禁入口与「项目自定义门禁」管理对话框；两者共用 `GatesService`、门禁表格/参数编辑/差异预览/运行报告组件，但控制器和保存根目录分离；
4. 所有配置修改继续走 `Plan → Confirm → Apply → Receipt`：项目层复用既有项目根与 `gates.plan/apply`，全局层以全局 gates 配置根为事务根；
5. 配置写入保持 Desktop GUI only，MCP 继续只有只读与运行工具；高风险变更必须绑定「拟议配置摘要」的人工审批；
6. 运行页支持 stage/tier/change_id、实时进度、取消与历史报告查看，通过现有 `AsyncTaskSignals` 扩展进度信号，不引入轮询定时器。

## Scope and Constraints

- In scope：
  - Core：全局通用门禁配置层与合并、启停/依赖校验、`gates.overview`、报告历史/读取、拟议摘要审批、项目 `gates.updated` 事件、全局层事务化 plan/apply、审批记录辅助；
  - Desktop：`services/gates_service.py`；设置窗口「通用门禁」页；Project Detail「项目自定义门禁」入口/对话框/控制器；内置门禁启停、tier、hard_gate、参数编辑、恢复默认、差异预览、应用与高风险审批；`custom_gates` 完整增删改与启停；门禁运行、实时进度、取消、结果/诊断、历史报告；
  - 中英文文案、主题适配、事件刷新、README、Core/Desktop 测试与版本 bump。
- Out of scope：
  - 不新增 MCP 配置写入工具，不允许 Agent 直接修改 `gates.yaml` 或全局门禁配置；
  - 不改变 76 个内置门禁清单、manifest 结构、`gate-report.v1` / `gates-effective.v1` 契约（除非为来源元数据做可选扩展）；
  - 不改造生命周期/看板已有门禁摘要与 `check_phase` 治理逻辑，仅保证兼容并复用新解析结果；
  - 不做工作区级“一次运行全部仓库”的批量运行（门禁配置与运行仍以单仓库/项目为单位；全局通用门禁自动作用于所有仓库）；
  - 不实现任意 shell/脚本门禁编辑器以外的远程门禁包安装。
- Constraints：
  - Core 运行时零第三方依赖（Python 3.11+）；Desktop 使用 PySide6；
  - `docs/refactor-baseline.zh.md` §18.1–§18.6、§19.1/§19.2、§20.3/§20.4 是门禁分类、配置草案、GUI 流程与状态设计依据；
  - Desktop V2 分层：pages 只定义 Page 子类、components 只发 intent signals、services 不依赖 Qt、无硬编码用户文案（English + 简体中文）、异步使用 `async_task.submit` + 单调 seq token、无轮询；
  - `.hek/project/gates.yaml` 属于项目事实与受保护控制路径（`engine/onboarding/service.py:56`、`engine/governance.py:59`），Agent 不得直接修改；
  - 每次代码改动按仓库规则用 `python scripts/bump_version.py` 递增 `2.0.X` 并保证版本一致性测试通过。
- Assumptions：
  - 「通用门禁」定义为：设置中的全局默认层，管理内置门禁（`common` 通用门禁组 + `frontend`/`backend` 分组）的全局默认 preset/auto_detect/启停/tier/hard_gate/params，对用户本机所有项目生效；项目 `gates.yaml` 中已有/显式的同名覆盖保留更高优先级；
  - 「项目自定义门禁」定义为：Project Detail 中的项目级门禁配置，核心是 `custom_gates` 完整增删改与启停，同时允许项目级内置门禁覆盖；
  - 全局层不含 `custom_gates`；自定义门禁只存在于项目配置；
  - 高风险全局配置无项目级 `approval.yaml` 可绑定，采用「Desktop Settings 显式确认 + 本地 Desktop 用户 attestation + 拟议全局配置 digest 绑定记录」，记录存放在全局 gates 配置根下，仅响应 `desktop-gui` 通道写入；项目层继续使用项目 `approval.yaml` 与审批中心。

## Current State

- Entry points：
  - Core 门禁：`hek-core/src/hek_core/engine/gates/config.py`（`GATES_CONFIG_REL=".hek/project/gates.yaml"`、`resolve_effective`、`plan_gates_config`、`config_digest`、`effective_summary`）、`service.py`（`gates_plan`、`gates_apply`、`gates_status`、`gates_run`）、`runner.py`（`run_gates`、`_report_path`、`latest-{stage}.json`）、`catalog.py`（`catalog()` 分组标题含「通用门禁」）；
  - Core API：`hek-core/src/hek_core/api/server.py:516-626`（`gates.catalog/detect/explain/status/plan/apply/run/watch`）；
  - Core MCP：`hek-core/src/hek_core/mcp/tools.py:543-567`（仅 `hek_gates_catalog/status/explain/run`）；
  - Desktop：`pages/project_detail_page.py`（仅生命周期 `run_requirement_gates`/看板摘要，无门禁管理入口）、`windows/settings_window.py` + `components/settings/{nav,global_section,workspace_section}.py`（仅 2 个导航项）、`components/approval_config_dialog.py` + `pages/approval_config_controller.py`（可作为配置 Dialog/控制器参考）、`ui/project_events.py`（`ProjectEventHub` 单一事件源）。
- Current owners：
  - 门禁解析/规划/执行：`engine/gates/*`；
  - 审批：`engine/approval/{center,config,protection}.py`；
  - 事件：`engine/events.py` + Desktop `ui/project_events.py`；
  - 项目事实生命周期：`engine/onboarding/service.py`、`engine/upgrade`、`engine/repair/*`、`engine/migration/service.py`；
  - Desktop 页面/设置组合：`windows/main_window.py`、`windows/settings_window.py`、`pages/project_detail_page.py`。
- Evidence：
  - `config.py:271-510`：解析有效配置、依赖校验、高风险识别、`gates.approval-required` 阻塞与 `config_digest`；
  - `config.py:513-531`：`effective_summary` 含 `effective`，但 `service.py:75-77` 的 `gates_status` 调用后 `pop("effective")`，Desktop 无法拿到有效门禁明细；
  - `approval/center.py:110-115`：`gate_config` 默认摘要取当前 `gates.yaml` 摘要，而不是拟议配置摘要；`approve_subject`/`preview_approval` 已支持显式 `digest` 与 `channel` 校验，`_record_path`（`:143-152`）把记录存放于 `root/.hek/state/approvals/`；
  - `governance.py:59`：`.hek/project/gates.yaml` 在 `PROTECTED_CONTROL_PATHS`；`onboarding/service.py:56,516` 将其列为项目事实并创建默认配置；`repair/service.py:227,458-469` 检查 gates 配置；`migration/service.py:32,283-285` 从旧 Fitness 生成 `gates.yaml`；卸载默认保留项目事实；
  - `runner.py:234-245,313-320`：报告写入 `openspec/changes/<id>/evidence/gates-<stage>.json` 或 `.hek/state/gates/reports/<stage>-<stamp>.json`，并更新 `.hek/state/gates/latest-<stage>.json`；
  - `desktop/tests/test_gui_offscreen.py` 的 `test_pages_define_only_page_classes` 与 `test_i18n_default_english_and_switchable_in_settings` 约束分层、i18n 与设置窗口导航；
  - `openspec/specs/gates-engine/spec.md`、`openspec/specs/approval-and-commit/spec.md` 为既有能力契约。

## Architecture and Relationship Topology

```mermaid
flowchart LR
    subgraph Desktop["HEK Desktop (PySide6)"]
        Settings["SettingsWindow 通用门禁页"]
        ProjDetail["ProjectDetailPage 项目自定义门禁入口"]
        GatesUI["components/gates/* 共享组件"]
        GlobalCtrl["GatesGlobalController"]
        ProjCtrl["GatesController"]
        Service["services/gates_service.py"]
        Events["ui/project_events.py ProjectEventHub"]
    end
    subgraph Core["HEK Core (stdlib)"]
        API["api/server.py gates.*"]
        MCP["mcp/tools.py 只读/运行"]
        Svc["engine/gates/service.py"]
        Cfg["engine/gates/config.py 解析/合并/校验"]
        Runner["engine/gates/runner.py 执行/报告"]
        Kernel["kernel plan_store / apply / backup"]
        Approval["engine/approval/center.py"]
        EventsCore["engine/events.py"]
    end
    Settings --> GatesUI
    ProjDetail --> GatesUI
    Settings --> GlobalCtrl --> Service
    ProjDetail --> ProjCtrl --> Service
    ProjDetail --> Events --> EventsCore
    Service --> API
    API --> Svc
    MCP --> Svc
    Svc --> Cfg
    Svc --> Runner
    Svc --> Kernel
    Cfg --> Approval
    Svc --> EventsCore
```

边界说明：
- Desktop 只通过 `GatesService` 调用 Core（直接 lazy import Core 模块或经 API 封装，与 `LifecycleService`/`ApprovalConfigService` 一致）；组件不直接访问服务或文件。
- 全局配置根与项目根严格分离：`<global HEK dir>/gates-config/`（全局）与 `<project>/.hek/project/gates.yaml`（项目）；两者都不被对方写入。
- MCP 层只保留只读/运行；API 新增的全局写方法与项目 plan/apply 保持审批与 Desktop channel 约束。

## Responsibilities

| Component / module | Responsibility | Depends on | Must not own | Change type |
|---|---|---|---|---|
| `engine/gates/config.py` | 读取/校验全局与项目配置，层合并，来源元数据，高风险识别，摘要计算，全局/项目 plan 构造 | `kernel/plan_store`、`approval/center`、`kernel/yaml` | Desktop UI 状态、文件直接写盘（除 plan action） | modify |
| `engine/gates/service.py` | `gates_overview`、`gates_plan`/`gates_apply`（项目）、全局 plan/apply、`gates_run`、报告历史/读取封装 | `config.py`、`runner.py`、`kernel`、`events.py` | 审批 UI 交互、Desktop 展示 | modify |
| `engine/gates/runner.py` | 按合并后的有效配置执行门禁、进度/取消回调、报告写入 | `config.py`、`kernel/process` | 配置编辑、审批 | unchanged（仅在需要时补充报告历史辅助） |
| `engine/approval/center.py` | 项目审批记录与摘要验证；全局 `gate_config` 确认记录写入/验证辅助 | `approval/config.py`、`kernel` | 门禁解析规则 | modify |
| `engine/events.py` | 写入 `gates.updated` 等事件 | 全局事件日志 | UI 订阅逻辑 | modify（注册事件类型/调用点） |
| `api/server.py` | 暴露 `gates.overview`、`gates.global.*`、`gates.reports*` 等，保持现有方法兼容 | `gates/service.py` | 直接操作 Desktop 设置 | modify |
| `mcp/tools.py` + 资源 | 保持只读/运行工具，不新增写工具；必要时补充说明/只读字段 | API/service | 配置写入 | unchanged / docs |
| `services/gates_service.py` | Desktop Qt-free 适配：overview/plan/apply/run/reports/approval digest | Core modules | 组件状态、对话框 | add |
| `services/desktop_request_service.py` | 审批 preview/approve 支持显式 `subject_id`/`digest` | `engine/approval/center` | 门禁配置规则 | modify |
| `components/settings/nav.py` + `gates_section.py` | 设置第 3 页导航与通用门禁视图 | `components/gates/*` | 调用服务/写盘 | modify/add |
| `components/gates/*` | 门禁目录/表格/参数编辑/自定义门禁/差异预览/运行结果组件 | i18n/theme/style | 调用服务/导航/写盘 | add |
| `pages/gates_controller.py` / `gates_global_controller.py` | 异步加载/规划/审批/应用/运行/取消/报告；seq 校验；dialog 生命周期 | `GatesService`、`async_task`、`DesktopRequestService` | 业务解析规则（委托 Core） | add |
| `pages/project_detail_page.py` | 门禁入口按钮、注入 service/事件刷新、离开清理 | controller、`ProjectEventHub` | 配置解析/执行细节 | modify |
| `windows/settings_window.py` | 组合第 3 节、绑定控制器与 settings 持久化/刷新 | `GatesGlobalController`、section | 门禁业务规则 | modify |

## Runtime Flows

### 项目自定义门禁保存流程（含高风险审批）

```mermaid
sequenceDiagram
    participant U as 用户
    participant UI as GatesManagerDialog/Controller
    participant S as GatesService
    participant C as Core gates.service
    participant A as Core approval.center
    participant F as .hek/project/gates.yaml
    U->>UI: 编辑自定义门禁/项目覆盖
    UI->>S: plan(root, draft_config)
    S->>C: gates_plan
    C->>C: validate/resolve/high_risk
    alt 校验失败或依赖冲突
        C-->>UI: blocked + diagnostics
        UI-->>U: 显示字段/诊断错误，不生成可应用计划
    else 高风险且无拟议摘要审批
        C-->>UI: blocked(gates.approval-required)+config_digest+high_risk
        UI-->>U: 展示高风险原因与审批入口
        U->>UI: 选择审批人并确认
        UI->>S: approve_local(root, scope=gate_config, subject_id=gates.yaml, digest=config_digest)
        S->>A: preview/approve(expected_digest=config_digest, channel=desktop-gui)
        A-->>S: approval record
        UI->>S: plan(root, draft_config) 重试
        C-->>UI: preview + plan_id
        UI-->>U: 展示差异
    else 普通预览
        C-->>UI: preview + plan_id + diff + warnings
    end
    U->>UI: 确认应用
    UI->>S: apply(root, plan_id)
    S->>C: gates_apply
    C->>F: atomic write + backup + receipt
    C->>C: emit gates.updated
    C-->>UI: applied + receipt/backup
    UI-->>U: 成功提示并刷新 overview/effective
```

### 全局通用门禁保存与审批流程

```mermaid
sequenceDiagram
    participant U as 用户
    participant UI as Settings 通用门禁页
    participant S as GatesService
    participant C as Core gates.service
    participant R as global gates config root
    U->>UI: 修改内置门禁启停/tier/参数
    UI->>S: global_plan(draft_global_config)
    S->>C: validate + resolve_effective(global_layer)
    alt 高风险
        C-->>UI: blocked + high_risk + global config_digest
        UI-->>U: 显式确认（Desktop GUI）
        U->>UI: 确认
        UI->>S: approve_global_gate_config(digest, approver=desktop-user)
        S->>C: write global gate_config approval record in R
        UI->>S: global_plan(draft) 重试
    end
    C->>C: Plan bound to R/gates.yaml
    C-->>UI: preview + plan_id
    U->>UI: 确认应用
    UI->>S: global_apply(plan_id)
    C->>R: write gates-config/gates.yaml + backup + receipt
    C-->>UI: applied
    UI-->>U: 成功并刷新（项目在下次加载/运行时使用新全局层）
```

### 门禁运行流程（进度/取消）

```mermaid
sequenceDiagram
    participant U as 用户
    participant UI as RunView/Controller
    participant W as Worker(QRunnable)
    participant C as Core gates_run
    U->>UI: 选择 stage/tier/(change_id) 并运行
    UI->>W: submit(token, run_fn)
    W->>C: gates_run(on_progress=cb, cancel_check=event)
    loop 每个门禁
        C-->>W: progress(payload)
        W-->>UI: queued progress(token, payload)
        UI-->>U: 更新进度/当前门禁
    end
    U->>UI: 取消运行（可选）
    UI->>W: cancel_event.set()
    C-->>W: cancelled partial / timeout / report
    W-->>UI: finished(token, result)
    UI-->>U: 展示 blocked/passed/cancelled 与逐门禁诊断、报告路径
```

## Interfaces and Data

- **全局配置路径与 schema**
  - Root：`<global HEK dir>/gates-config/`（根目录通过 `config.global_dir()` 解析，可用 `HEK_GLOBAL_DIR` 覆盖）；
  - 文件：`gates.yaml`，使用 `gates-config.v1` 子集：`schema_version: 1`、`preset`、`auto_detect`、`domains`、`gates`；非空 `custom_gates` 在全局校验中拒绝并报 `gates.config-invalid`（或 `gates.global-custom-disallowed`）；
  - Plan/状态目录：沿用 kernel `plan_store`/`backup`/receipt 布局，根为上述全局 root（`.hek/state/plans`、`.hek/state/receipts`、备份按 root key 存储）；不写入任何项目目录。
- **Merge 规则**
  - `preset`：全局配置存在且显式设置时覆盖项目 `preset`；否则使用项目 `preset`（默认 `standard`）；保持无全局配置时与现状一致；
  - `auto_detect` / `domains`：项目显式声明优先；否则继承全局；再否则自动探测（沿用 `_active_stacks`）；
  - 内置门禁覆盖：manifest/preset 默认 < 全局 `gates[gate_id]` < 项目 `gates[gate_id]`；字段级合并（`enabled/tier/hard_gate` 后代覆盖前代；`params` 按 key 合并，项目值优先）；
  - `custom_gates`：仅来自项目配置，追加到有效门禁列表并标记 `source: "custom"`；重复/非法 id fail-closed；
  - 每个有效门禁新增可选来源标记 `source`（`default`/`global`/`project`/`custom`）与覆盖字段列表，保持 `gates-effective.v1` 的其余字段与 `effective_config_digest` 计算包含合并后的有效结果。
- **配置摘要与审批**
  - `config_digest(config)` 继续用于每层拟议配置摘要；
  - 项目高风险审批：现有 `gate_config` scope + 项目根 `approvals`，显式传 `subject_id="gates.yaml"`、`digest=proposed_config_digest`、`channel="desktop-gui"`；`preview_approval`/`approve_subject` 已支持显式 digest，只需 Desktop service/controller 传参并保证 digest 变化后失效；
  - 全局高风险审批：`record_global_gate_config_approval(global_root, digest, approver_id, requester, channel)` 仅允许 `desktop-gui`，写入 `global_root/.hek/state/approvals/gate-config-<hex_digest>.json`，记录包含 `approval.v2` 兼容字段（scope=`gate_config`、subject=`global-gates.yaml`、digest、approver、attestation=`local-confirm`、timestamp）；`verify_global_gate_config_approval` 校验摘要、通道与非空审批人；MCP/非 GUI 通道拒绝。
- **Core 新/改 API（建议名）**
  - `gates.overview`：请求 `{path}`；响应新增 `data`：`project_config`、`global_config`、`effective`（含 gates/source/digests）、`detected`、`active_domains`、`missing_tools`、`diagnostics`、`high_risk`、`blocked`、`config_digest`（项目）、`global_config_digest`、`latest_reports`（摘要列表）；只读、不写盘；
  - `gates.reports`：请求 `{path}`；返回最近 review/sync 报告与已知 change evidence 报告（`stage`、`tier`、`summary`、`timestamp`、`path`、`change_id?`），路径限定项目根内并通过 `gate-report.v1` 校验；
  - `gates.report.read`：请求 `{path, report_path}`（相对项目根、路径包含校验）；返回解析后的 `gate-report.v1`；
  - `gates.global.get` / `gates.global.plan` / `gates.global.apply`（或等价 Desktop 直接调用 Core 方法）：全局读取/plan/apply；plan/apply 限制 `_require_desktop`，状态/错误码沿用 envelope；`gates.plan/apply` 项目方法保持原参数兼容，新增 `overview` 不破坏 `gates.status`；
  - 事件：项目 apply 成功后 `emit_event(root, "gates.updated", {"action": "applied", "scope": "project", "config_digest": ..., "plan_id": ...})`；全局 apply 写入全局 root 的 receipts 并返回结果，Desktop Settings 本地刷新；项目页依靠 `gates.updated` / `project.updated` 刷新。
  - MCP：工具集合不变（`hek_gates_catalog/status/explain/run`）；`hek_gates_status` 保持兼容，不新增写工具。
- **Desktop Service/Controller 接口**
  - `GatesService`：`overview(root)`、`catalog()`、`explain(gate_id)`、`plan(root, config)`、`apply(root, plan_id)`、`run(root, stage, tier, change_id, on_progress, cancel_check)`、`reports(root)`、`read_report(root, report_path)`、`global_get()`、`global_plan(config)`、`global_apply(plan_id)`、`approve_project_gate_config(root, digest, approver_id, requester)`、`approve_global_gate_config(digest, approver_id, requester)`；
  - `AsyncTaskSignals` 扩展可选 `progress = Signal(int, object)`（或在 `async_task.py` 增加 `ProgressTaskSignals`），保持现有 `submit/finished/failed` 调用兼容；控制器持有 `threading.Event` 作为 `cancel_check`；所有响应按单调 token 过滤，dialog 关闭/新请求令旧 token 过期。
- **Validation 与错误映射**
  - 复用 Core `validate_config`/`resolve_effective` 错误：`gates.config-invalid`、`gates.unknown-gate`、`gates.approval-required`、`gates.tool-missing`、`gates.noop`；Desktop 通过 `services/core_i18n.py` 本地化诊断并提供可读原因；
  - UI 字段校验：custom gate id `^custom\.[a-z0-9][a-z0-9._-]*$`、重复 id、num 参数类型/min/max、依赖门禁禁用、空命令/非法 pattern 等；前端校验失败不调用 plan/apply；
  - 过期/已消费 `plan_id` 返回既有 Core 错误（`operation.conflict`/`operation.not-found`），UI 提示重新预览。
- **Compatibility / 迁移**
  - 未创建全局配置时 `resolve_effective`/`gates.status`/报告摘要保持一致；已有项目 `gates.yaml` 继续有效；
  - `.hek/project/gates.yaml` 仍由 onboarding 在初始化时创建（默认配置），属于 `PROJECT_FACT_FILES` 与 `PROTECTED_CONTROL_PATHS`；upgrade/repair/uninstall/migration 的既有处理保持不变；
  - 已存在的 `gates.yaml` 若含内联 `approval` 或旧项目级覆盖，继续按现有合并与高风险规则兼容读取。

## Quality and Operations

- Security and permissions：
  - 配置写入仅 Desktop GUI 可达；项目层审批绑定项目 `approval.yaml` 的合格审批人与 `desktop-gui` channel；全局层要求 Settings 显式确认与本地 attestation，记录存放在全局 gates root；MCP/CLI 无配置写入工具；
  - 自定义门禁 command 由本地用户在 GUI 明确填写并经预览/确认后执行，不经过 shell（继续使用 `run_command` 无 shell + 超时 + 输出截断/脱敏；Windows 分词沿用已修复的 `_split_command`），`path_scope` 限制并展示风险；
  - 报告/配置读取路径必须通过 `ensure_safe_target`/项目根包含校验，拒绝越界路径；全局配置根与项目根隔离。
- Reliability：
  - 所有写操作走 `Plan`（plan_id 绑定快照）→ apply（备份/回执/失败回滚）；并发修改导致 plan 冲突时 fail-closed；重复 apply 已消费 plan 失败；
  - 全局/项目 plan/apply 分别锁定各自目标；审批摘要变更后旧批准不满足新草案；运行取消通过 `cancel_check` 传入 Core，确保已取消运行不标记 `passed`；
  - 事件驱动刷新（`ProjectEventHub`），不新增轮询定时器。
- Observability：
  - 复用 `engine/events.py` 的 `gates.updated` 与 `operation.log`/receipt；plan/apply/run 结果带 plan_id/receipt/backup/report_path；
  - 全局 apply 写全局 receipts/operation log（全局 root），便于审计；审批记录文件可按摘要定位。
- Performance and capacity：
  - 内置门禁 76 项（8 common/34 backend/34 frontend）；UI 使用列表模型/延迟过滤，不一次性创建昂贵控件；overview 仅做文件解析与轻量探测，按需加载详细报告；
  - 全局配置读取为单文件 YAML；报告历史仅列有限数量（最新 + change evidence），避免遍历大目录。
- UX / accessibility：
  - 加载/空态/错误/阻塞/运行中/取消/成功状态齐全；所有图标按钮有 tooltip/accessibleName；键盘可操作、筛选输入清晰；中英文实时切换保留草稿；暗/亮主题 QSS token 适配；长门禁 ID/title 允许换行或 tooltip；破坏性禁用/删除经确认；高风险项显示具体原因与影响范围。

## Delivery and Rollback

- Implementation order：
  1. Core 全局配置层、合并与 overview、审批 digest/全局审批、事件与报告 helper（带单元测试）；
  2. Desktop `GatesService` + `AsyncTaskSignals` 进度/取消支持；
  3. Settings「通用门禁」页与控制器（目录/配置/预览/审批/应用）；
  4. Project Detail「项目自定义门禁」入口/对话框/控制器（overview、项目覆盖、custom gates CRUD、启停、审批、应用）；
  5. 运行/进度/取消/报告历史 UI；
  6. i18n、README、全量测试与版本 bump。
- Migration / rollout：
  - 无全局配置文件时零行为变化；首次在 Settings 保存全局配置后立即对所有项目加载生效（除项目显式同名覆盖）；不需要数据迁移；
  - 现有项目 `gates.yaml` 新自定义门禁/覆盖需通过 UI 预览应用，Core 自动校验依赖/高风险；
  - 现有 API/MCP/CLI 调用保持原签名和语义。
- Rollback：
  - 项目配置 apply 失败由 kernel 回滚到备份；用户可在 UI 恢复默认/删除自定义门禁并重新 plan/apply；
  - 全局配置可通过删除/清空全局 `gates.yaml` 或重新应用默认配置回退（需经同一 plan/apply/审批流程）；全局 root 的 backups/receipts 保留可审计恢复记录；
  - 代码回滚仅移除 Desktop 入口与新 API，核心旧 `gates.*` 与解析逻辑保持兼容；已存在的全局配置文件在旧版本中被忽略，不影响项目行为。
- Stop conditions：
  - Core 全局合并导致无全局配置时既有 gates tests 失败；
  - 高风险配置可在无 GUI 审批记录情况下被 apply；
  - 出现直接写 `gates.yaml`/绕过 plan 的路径；
  - Desktop 分层/i18n 测试失败或版本一致性失败。

## Decisions and Alternatives

### D1: 两个入口与职责边界
- Choice：设置窗口第 3 个导航页「通用门禁」管理内置门禁全局默认配置；Project Detail 门禁入口管理项目自定义门禁（`custom_gates` 完整 CRUD/启停）及项目级覆盖。
- Reason：配置归属清晰：全局层跨项目生效，项目自定义门禁属于项目事实；符合用户决策 1 与 §18.1 的「通用门禁」分组定位。
- Alternatives：单一项目页管理全部配置（被用户否决）或仅做只读目录页（无法满足启停/CRUD）。
- Consequences：需要新增全局配置层与两层审批/读取接口；两处 UI 共享组件但控制器/根目录分离。
- Owner：`engine/gates`、`windows/settings_window.py`、`pages/project_detail_page.py`。

### D2: 全局通用门禁存储与合并优先级
- Choice：全局配置存放于 `<global HEK dir>/gates-config/gates.yaml`，事务根为 `<global HEK dir>/gates-config/`；合并顺序为 manifest/preset 默认 < 全局层 < 项目 `gates.yaml`（项目覆盖字段级合并）；全局层拒绝 `custom_gates`；无全局文件时行为完全兼容。
- Reason：不污染任何项目仓库；复用 kernel 的 plan/backup/receipt 机制；项目级自定义门禁保持项目自治。
- Alternatives：存入 QSettings（不可审计/无事务）或写入每个项目的 gates.yaml（违反项目事实隔离）。
- Consequences：全局 preset/auto_detect 会对所有项目生效（项目显式字段按既定规则）；需记录 `source` 便于 UI 解释。
- Owner：`engine/gates/config.py`、`config.py:global_dir`。

### D3: 配置修改 GUI-only 与两层高风险审批模型
- Choice：MCP 保持只读/运行；项目高风险继续使用项目审批中心 `gate_config` + `desktop-gui` + 拟议 `config_digest`；全局高风险使用 Settings 显式确认 + 本地 Desktop 用户 attestation 记录于全局 root 的 `.hek/state/approvals/`，同样按拟议全局 `config_digest` 绑定且仅 `desktop-gui` 可写。
- Reason：符合用户决策 2、CLAUDE.md「Approvals GUI only / Protected Fitness controls human-approved」；全局层没有项目 `approval.yaml`，本地 GUI 确认是最小可行且可审计的人工审批。
- Alternatives：允许 MCP `gates.plan/apply`（被否决）；全局高风险不设审批（不符合 Fitness 保护约束）；为全局层引入完整 approver 配置体系（超出本期范围）。
- Consequences：全局审批不经过项目审批人配置，记录格式保持可审计；若未来需要团队级全局审批，可在全局 root 增加 approver 配置后升级验证。
- Owner：`engine/approval/center.py`、`services/desktop_request_service.py`、`pages/gates_global_controller.py`。

### D4: 事务化写入与报告/事件复用
- Choice：项目层继续复用现有 `gates.plan`/`gates.apply` 与项目根；全局层复用 kernel plan/apply，根为全局 gates root；项目 apply 发出 `gates.updated`；新增只读 `gates.overview` 与报告历史/读取 helper；不改 `gates.status` 返回契约。
- Reason：最小化对现有 API/CLI/测试的破坏；`gates_status` 当前移除 effective 明细（`service.py:75-77`），新增 overview 比修改 status 更安全。
- Alternatives：直接修改 `gates.status`（可能破坏现有调用方/tests）；Desktop 直接读 YAML/报告文件（违反 Desktop 不直接读写项目文件约束）。
- Consequences：Core 需要新增只读 API 与事件；Desktop 通过 service 适配。
- Owner：`engine/gates/service.py`、`api/server.py`、`services/gates_service.py`。

### D5: Desktop 组件/控制器结构
- Choice：`components/gates/` 提供无服务依赖的展示与编辑组件；`pages/gates_controller.py`（项目）与 `pages/gates_global_controller.py`（设置）承担异步、seq、审批与应用流程；`services/gates_service.py` 不依赖 Qt；设置导航新增第 3 项；Project Detail 顶部添加门禁图标入口；事件通过现有 `ProjectEventHub` 订阅。
- Reason：遵循 Desktop V2 分层与已有 ApprovalConfig/LifecycleController 模式；复用组件减少重复实现。
- Alternatives：在 SettingsWindow 内直接堆叠所有逻辑（违反分层与测试约束）或把项目门禁嵌入 Project Detail 卡片（用户明确指定入口为 Project Detail 对话框/入口）。
- Consequences：新增文件较多，需要同步 `test_pages_define_only_page_classes` 与 i18n 测试。
- Owner：`components/gates/*`、`pages/gates_controller.py`、`windows/settings_window.py`。

### D6: 运行进度、取消与报告历史
- Choice：扩展 `async_task.AsyncTaskSignals`（可选 `progress = Signal(int, object)`）或提供兼容的 `ProgressTaskSignals`，worker 将 Core `on_progress` 回调经 Qt queued signal 发送到 UI；控制器用 `threading.Event` 作为 `cancel_check`；结果展示来自 `gate-report.v1`，历史列表读取 `.hek/state/gates/reports/`、`.hek/state/gates/latest-*.json` 与 change evidence 报告。
- Reason：Core `gates_run` 已有 `on_progress/cancel_check`（`runner.py:245-275`），Desktop `async_task` 已提供线程池/queued 信号机制，避免新增线程模型或轮询。
- Alternatives：在 UI 线程同步运行（会卡界面）；仅显示不确定进度不带取消（不满足用户决策 4）。
- Consequences：`async_task` 需向后兼容扩展；取消后结果标记 `cancelled` 且不写成功状态。
- Owner：`async_task.py`、`services/gates_service.py`、`pages/gates_controller.py`。

## Verification Strategy

| Risk / acceptance criterion | Verification level | Exact command or evidence | Expected result |
|---|---|---|---|
| 全局配置层与合并优先级/启停/依赖校验 | unit | `cd hek-core && python -m unittest tests.unit.test_gates -v` | 新增用例通过且既有 gates 测试不回归 |
| API/MCP/审批摘要契约兼容 | unit/contract | `cd hek-core && python -m unittest tests.unit.test_api tests.unit.test_mcp tests.unit.test_lifecycle_service -v` | 既有 API/MCP 测试通过；MCP 无配置写工具；proposed digest 审批生效 |
| 项目事实与生命周期兼容 | unit | `cd hek-core && python -m unittest tests.unit.test_onboarding tests.unit.test_upgrade tests.unit.test_api -v` | `gates.yaml` 创建/保留/修复与 API 兼容不被破坏 |
| 版本一致性 | unit | `python scripts/bump_version.py` 后 `cd hek-core && python -m unittest tests.unit.test_versioning -v` | 4 项通过，四个位置版本一致 |
| Settings 通用门禁 UI 行为 | integration offscreen | `python -m unittest discover -s hek-desktop/tests -t hek-desktop -k test_gates -v` | 导航第 3 页、筛选/编辑/预览/高风险审批/应用/本地化测试通过 |
| Project Detail 项目自定义门禁 CRUD/启停/审批 | integration offscreen | `python -m unittest discover -s hek-desktop/tests -t hek-desktop -k test_gates -v` | 入口显隐、overview、CRUD、校验、审批、事件刷新、回滚测试通过 |
| 运行进度/取消/报告历史 | integration offscreen | `python -m unittest discover -s hek-desktop/tests -t hek-desktop -k test_gates_run -v` | 进度信号、取消、blocked 失败展示、历史报告列表测试通过 |
| Desktop 分层/i18n/全量回归 | test suite | `python -m unittest discover -s hek-desktop/tests -t hek-desktop -v` | 全量 Desktop 测试通过（含 page layering、i18n 中英文 parity、事件无轮询） |
| 手工端到端与截图检查 | manual | 启动 `hek-desktop`，分别在 Settings/Project Detail 打开门禁页面、应用普通与高风险变更、运行/取消门禁、切换中英文与明暗主题 | UI 无截断/无空白，审批链接正确，运行结果与报告路径一致 |

## Risks and Open Questions

| ID | Risk or question | Impact | Recommendation / mitigation | Blocks implementation? |
|---|---|---|---|---|
| R1 | 「通用门禁」被理解为仅 `common` 组而不是全部内置门禁全局层 | UI 范围偏差 | 设计 D1/D2 以全内置门禁分组展示（通用组置顶）；C2 确认该语义 | no |
| R2 | 全局 preset/auto_detect 覆盖项目默认值导致既有项目行为变化 | 既有项目门禁结果改变 | 仅当全局配置显式存在时生效；无全局文件完全兼容；UI 预览展示受影响项目层值；C2 确认 | no |
| R3 | 项目既有 `gates.yaml` 内联 `approval`/字段覆盖与全局层合并冲突 | 高风险识别错误 | 字段级合并 + source 元数据；高风险按每层拟议配置摘要分别校验；补充回归测试 | no |
| R4 | 全局审批记录不经过项目 `approval.yaml` 角色体系 | 审计/团队治理弱化 | 仅本地 Desktop GUI 确认 + 明确本地 attestation + digest 绑定 + 审计记录；未来可扩展全局 approver 配置；C2 确认 | no |
| R5 | 自定义门禁 command 执行风险/Windows 路径解析 | 命令执行安全/失败误判 | 保持无 shell 执行、超时、输出截断脱敏、`_split_command` Windows 路径修复、path_scope 展示与确认；仅本地 GUI 配置 | no |
| R6 | 生命周期/看板/onboarding/repair/migration 对 gates.yaml 的既有逻辑被全局层影响 | 检查/迁移回归 | 保持 `gates.yaml` 不变、全局层只在解析器合并；补充 onboarding/upgrade/repair/migration 回归用例 | no |
| R7 | 76 个门禁的 Desktop 渲染性能/状态管理复杂（draft 变更、审批后 replan、取消并发） | 界面卡顿/过期响应 | 列表延迟过滤、单调 token 丢弃过期响应、取消 `threading.Event`、仅一个运行任务；离屏性能与并发测试 | no |
| R8 | 全局配置变更后已打开的项目详情/看板不会即时刷新 | 用户看到旧状态 | 项目页在打开/重新加载与 `gates.updated`/`project.updated` 时刷新；Settings 完成后提示；如需实时联动可在后续把全局事件纳入 `ProjectEventHub` | no |
| R9 | `approval.center` 默认 `gate_config` 摘要取当前配置而非拟议配置（`center.py:110`） | 审批绑定错误摘要 | Desktop 流程显式传 `digest=proposed config_digest`，Core 测试覆盖摘要变化失效；不依赖默认摘要 | no |
| R10 | 多仓工作区中门禁配置按仓库独立，用户可能期待工作区统一配置 | 操作次数/预期偏差 | 每个 Project Detail 独立管理；全局通用门禁天然跨仓库生效；工作区批量运行列为 out of scope 并写入文档 | no |

## Developer Confirmation

Implementation must not start until the developer explicitly confirms the material choices and all blocking questions are resolved.

- [x] C1 Confirm the recommended architecture and component boundaries in D1.
- [x] C2 Confirm interface, data, compatibility, and migration choices (including global general gates scope, precedence, global approval model).
- [x] C3 Confirm delivery, rollback, verification, and accepted residual risks.
- [x] C4 Resolve every item marked as blocking in Risks and Open Questions (none currently marked blocking).
