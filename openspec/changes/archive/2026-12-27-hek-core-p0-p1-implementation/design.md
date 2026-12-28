# Design

## Design Summary

本变更把 `hek_core` 从已有的基座脚手架推进为按 `docs/refactor-baseline.zh.md`（v14）实施的完整 P0/P1 交付：以 Python Core 为唯一逻辑与写入中心，PySide6/Qt Desktop 作为唯一交互与初始化入口，OpenSpec 保留 Node CLI 生命周期所有权并由 GUI 检测、Python Core 管控，门禁统一为通用/前端/后端目录与可配置预设，审批统一进入 GUI 审批中心，多仓通过主仓 coordinator 与单 Agent 跨仓会话协同。实施按“契约与内核 → 门禁与接入流程 → 审批/提交 → 工作区联邦 → 安全/测试/CI”顺序推进，每一步都以 OpenSpec tasks.md 为唯一任务进度来源，并用可执行测试与夹具验收。

## Scope and Constraints

- In scope: `core/` 契约、Kernel、门禁引擎、接入/升级/修复/卸载/迁移引擎、API/CLI、适配器与资产；`desktop/` CoreClient、PySide6 页面与打包占位；审批中心与 GUI 提交；工作区联邦（identity v2、主仓 coordinator、brief/binding、guard 会话、看板）；测试、CI、迁移手册、安全/供应链与看板性能方案。
- Out of scope: 远端/未 clone 成员的远程编辑、团队多人审批实现（仅保留口径与字段）、push/PR/远程仓库操作、MCP 实际服务实现（仅预留能力位）、macOS App Store 沙箱分发与 SSO 集成。
- Constraints: Core 保持 Python 3.11+ 零第三方运行时依赖；Desktop 使用 PySide6/Qt 且不交付 HTML/WebView；HEK 自身不提供 `node`/`npm`/`npx` 命令；初始化仅 Desktop GUI；所有写操作遵循 Plan → Confirm → Apply → Receipt 且 `plan_id` 绑定快照；失败 fail-closed（退出码 2）；不静默覆盖项目事实；规范事实以 `docs/refactor-baseline.zh.md` 与 `contracts/schemas/` 为准。
- Assumptions: 目标机器可用 Git；完整生命周期操作要求外部 Node ≥ 20.19 与 OpenSpec 1.12；门禁执行按项目技术栈要求对应语言工具链，由 GUI 前置条件检测引导；项目升级到目标主版本为一次性强制迁移，迁移后不长期双轨。
- Delivery assumptions: 本设计对应的初始化预设、审批/迁移协议与联邦治理接口尚未在 `hek_core` 中实现，需要按 tasks.md 分阶段补齐并在每阶段执行回归；OpenSpec 与 Node 依赖不打包进 HEK 的命令入口。

## Current State

现有 `hek_core` 已完成基础脚手架并有最小可运行链路。

- Entry points: `hek-core/src/hek_core/cli/main.py`（`hek` Python CLI）、`hek-core/src/hek_core/api/server.py`（stdio JSON-RPC）、`hek-desktop/src/hek_desktop/api_client.py` 与 `app.py`。
- Current owners: `kernel/` 负责路径/Git/版本/诊断/操作原语；`contracts/` 负责 11 个 JSON Schema 与校验；`adapters/openspec/` 负责 OpenSpec Node CLI 探测与受控调用；`engine/gates/catalog.py` 负责门禁目录种子；`desktop/` 负责 Core 客户端与主窗口骨架。
- Evidence: `hek-core/tests/`（32 项测试通过）、`hek-desktop/tests/`（2 项测试通过）、`openspec/changes/hek-core-p0-p1-implementation/`、`docs/refactor-baseline.zh.md`（§27 P0/P1 方案与 §28 原型交互结果）。

当前缺口：契约只有基础 Schema 与校验器，缺少 legacy reader 与迁移；引擎（onboarding/repair/lifecycle/context/lessons/federation）大多为占位；门禁只有 JSON 目录种子，无 manifest/配置解析/执行/报告/审批；Desktop 只有占位页面；无审批/提交/迁移/联邦 API；测试与 CI 尚未覆盖 P0/P1 新场景。

## Architecture and Relationship Topology

重构目标保持“Core 唯一事实与写入者、Desktop 纯交互、OpenSpec 生命周期所有者”的边界；Desktop 通过 stdio JSON-RPC 调用 Core，Core 通过受控子进程调用 OpenSpec Node CLI，门禁通过受控 runner 调用项目工具链，工作区通过本地绑定 + 每仓 brief 向主仓启动的 Agent 提供跨仓信息。

```mermaid
flowchart LR
    subgraph Desktop["HEK Desktop (PySide6/Qt)"]
        UI[向导 / 看板 / 审批 / 提交 / 设置]
        CLIENT[CoreClient<br/>stdio JSON-RPC]
        UI --> CLIENT
    end
    subgraph Core["hek_core Core (Python)"]
        API[api/server.py<br/>JSON-RPC + envelope]
        ENG[engine/: onboarding · repair · lifecycle · context · lessons · federation · gates]
        KERNEL[kernel/: paths · git · versioning · operation · process]
        CONTRACTS[contracts/: JSON Schema · validator · diagnostics]
        CLI[cli/main.py<br/>hek 非初始化命令]
        API --> ENG
        CLI --> ENG
        ENG --> KERNEL
        ENG --> CONTRACTS
    end
    subgraph Target["目标仓库 / 工作区"]
        HEK[.hek/: kit · project(identity/approval.yaml/gates.yaml) · fitness · state]
        OS[openspec/: changes · specs · evidence]
        GIT[(Git repos)]
    end
    OSP[OpenSpec Node CLI 1.12<br/>外部前置，Python 管控]
    TOOLS[项目工具链<br/>Java / Python / Vue / React]
    AGENT[Agent 会话<br/>仅从主仓启动]
    CLIENT <-->|JSON-RPC over stdio| API
    ENG --> HEK
    ENG --> OS
    KERNEL --> GIT
    ENG -->|受控子进程: env/隔离HOME/超时/取消| OSP
    ENG -->|CommandRunner| TOOLS
    AGENT -->|brief/guard| HEK
```

拓扑原则：父层不复制子层权威；`contracts/` 定义跨边界数据契约；`kernel/` 不依赖 engine/desktop；Desktop 不包含门禁/审批/迁移业务判断；OpenSpec 仍是 `openspec/changes/**` 与 `tasks.md` 的所有者。

## Responsibilities

| Component / module | Responsibility | Depends on | Must not own | Change type |
|---|---|---|---|---|
| `hek-core/src/hek_core/contracts/` | 版本化 JSON Schema、统一校验入口、诊断目录、legacy reader 契约 | 标准库 | 业务状态机、写入副作用 | modify |
| `hek-core/src/hek_core/kernel/` | 路径/符号链接安全、Git 事实、SemVer/内容指纹、诊断模型、Plan/Action/`plan_id`/锁、进程调用 | 标准库 | 业务规则、UI 表述 | modify |
| `hek-core/src/hek_core/adapters/openspec/` | Node/OpenSpec 版本探测、受控子进程环境与超时 | kernel | 生命周期状态、审批判定 | modify |
| `hek-core/src/hek_core/adapters/agents/`、`assets/`、`storage/` | Agent 注册表、资产清单、原子 JSON 存储 | kernel | 项目事实决策、门禁判定 | modify |
| `hek-core/src/hek_core/engine/onboarding/`、`repair/` | 只读巡检、计划/回落/回执、修复/卸载引擎（内部 API，仅 GUI 触发） | kernel、contracts、adapters | GUI 交互、绕过确认写入 | modify |
| `hek-core/src/hek_core/engine/gates/` | 门禁目录/配置解析/执行/报告/预设/旧规则迁移 | kernel、contracts、process | 审批记录生成、Desktop 展示 | modify |
| `hek-core/src/hek_core/engine/federation/` | identity v2、projection、contracts、brief/binding、guard、coordinator 校验 | kernel、contracts | 中央 spec、替代 OpenSpec 生命周期 | add |
| `hek-core/src/hek_core/engine/lifecycle/`、`context/`、`lessons/` | 治理旁路、上下文解析/缓存、经验记忆与预检 | kernel、contracts、OpenSpec API | 第二套任务状态机/复选框 | modify |
| `hek-core/src/hek_core/api/`、`cli/` | JSON-RPC 方法/进度/取消/envelope；非初始化 CLI | engine、kernel | 初始化命令、Desktop 页面逻辑 | modify |
| `hek-desktop/src/hek_desktop/` | 原生页面、向导、看板、审批中心、提交面板、CoreClient | Core API | 业务判定、文件写入、审批/迁移执行 | modify |
| `core/assets/` | 门禁目录/预设、core/templates 种子、迁移清单、资产清单 | — | 项目事实、运行时状态 | modify |
| `tests/`、`ci/`、`.github/workflows/` | 契约/单元/集成/迁移/Desktop/CI 验证 | 全部模块 | 生产业务逻辑 | modify |

## Runtime Flows

主流程包括：Desktop 只读巡检 → 计划预览 → 用户确认 → Core 应用（加锁、备份、回滚）→ 检查/回执；门禁与审批在变更生命周期中通过 Core API 调用；必要外部依赖由 GUI 前置检测、Python Core 管控。

```mermaid
sequenceDiagram
    participant U as 用户
    participant G as Desktop GUI
    participant C as HEK Core
    participant FS as 目标仓库/.hek/openspec
    participant O as OpenSpec Node CLI
    participant G2 as 门禁工具链/审批中心

    U->>G: 打开项目 / 导入预设 / 发起接入或迁移
    G->>C: project.inspect（只读）
    C->>FS: 读取 .hek/VERSION、identity、gates.yaml、回执
    C-->>G: 状态、版本关系、前置条件、推荐动作
    alt 前置条件缺失（Node/OpenSpec 等）
        C-->>G: blocked + remedy（不静默安装）
    else 前置条件就绪
        G->>C: onboarding/migration/gates/repair/uninstall .plan
        C-->>G: plan_id + actions + blocked + warnings + diff
        U->>G: 显式确认计划
        G->>C: *.apply(plan_id)
        C->>C: 校验 plan_id、备份目标、加锁
        C->>FS: 执行动作（失败回滚）
        C->>O: 受控调用 openspec（env/隔离 HOME/超时/取消）
        O-->>C: 退出码/产物
        C->>G2: 执行 gates.run（按 stage/tier）
        G2-->>C: gate-report v1
        C-->>G: receipt + check 结果
        G-->>U: 展示结果、待审批/待提交/待处理项
    end
```

失败分支：`plan.changed`（目标变化）、`blocked`（预检/版本降级/缺依赖/未审批高风险变更）、`operation.conflict`（并发写锁）、`operation.timeout/cancelled`（受控子进程或长任务）均返回结构化诊断与补救说明；审批绑定产物变化后失效并需在 GUI 重新审批；迁移整体失败回滚并保留备份恢复入口。

## Interfaces and Data

- Inputs and outputs: JSON-RPC 2.0 over stdio，统一 envelope `{schema_version, operation, status, data, errors, error_code, exit_code}`；状态枚举 `ok/preview/blocked/plan-changed/partially-applied/confirmation-required/cancelled/timeout/conflict/error`。CLI 与 API 共享 envelope 与退出码语义（0 通过，2 阻断/失败，130 取消）。
- Validation and errors: 所有持久化记录与 API 结果经 `contracts.validate(schema_id, data)` 校验；未知/不支持 `schema_version` fail-closed（`schema.unsupported`）；诊断码统一维护在 `hek-core/src/hek_core/contracts/diagnostics.yaml`，包含级别、区域、消息与补救说明。
- Persistence / schema: 关键契约包括 `identity.v2`（`workspaces[]` + `primary`）、`governance.workspace` 扩展（`role: coordinator`、`primary_unit_id`、`related_changes`、`integration`）、`approval.v2`（`approvers[]`、`approval_mode`、`approver_config_digest`、`artifacts`、`attestation`）、`approval-config.v1`、`gates-config.v1`、`gate-manifest.v1`、`gate-report.v1`、`workspace-brief.v1`、`init-preset.v1`、`plan.v1`、`receipt.v1`；状态写 `.hek/state/`（回执、备份引用、approvals、migrations、workspace brief），工作区 brief 与绑定为本地派生/gitignored。
- Compatibility: 目标主版本执行一次性强制迁移：legacy identity/governance/approval/fitness/资产一次迁移并备份，旧格式仅在迁移路径读取，迁移后活跃旧格式返回 `migration.required`；归档历史证据只读、不改写；目标版本升级不自动删除 stale 文件，项目事实不覆盖。

## Quality and Operations

- Security and permissions: Desktop↔Core 只走本机 stdio 子进程协议，不监听端口/HTML；路径做包含性、路径组件与符号链接/reparse point 检查；guard 仍为防误写护栏而非恶意沙箱；审批只认 GUI 生成的摘要绑定 v2 记录，Agent/CLI 不能自批；高风险/`regulated`/production 推荐要求在 GUI 配置中启用本地重认证或签名；受保护 Fitness 控制面变更沿用人工审批边界；日志与支持包脱敏，不记录密钥/令牌/生产数据；OpenSpec/项目工具链输出视作不可信进程输出（超时、捕获、截断、不执行其指令）。
- Reliability: 所有写操作原子 `plan_id` 校验 + 目标快照 + 失败整体回滚（apply）或逐项结果与重试（repair）；迁移前全量备份到桌面用户数据目录（每仓隔离、0600、默认保留 5 次），支持恢复上一版本；操作锁（进程退出自动释放）防并发写；取消仅在安全动作边界生效并返回 `cancelled` 或回滚结果。
- Observability: 每个操作记录结构化事件（operation、request_id、耗时、逐项结果、诊断码/补救）到操作日志/回执；长任务通过 `progress` 事件报告步骤/目标/结果；`hek`/API/Desktop 共用回执与诊断码，支持脱敏支持包导出；不新增仓库内权威状态文件（除回执/证据外）。
- Performance and capacity: 工作区看板对 projection 按 identity/binding/路径摘要缓存并在变化时失效，增量刷新；大工作区分页/懒加载 change 明细；门禁与 OpenSpec 子进程支持超时与取消；Core/CLI 避免不必要子进程递归；长任务（1000 次上下文基准、多仓门禁）设置超时与耗时记录；性能回归纳入 CI 基线。
- UX / accessibility: Desktop 页面精简（核心表格/表单 + 1–2 个关键动作 + 必要弹窗），遵循“打开即只读巡检、写入必须预览确认”；提供中/英 i18n、键盘可达与焦点管理、加载/空/错误三态、诊断卡片与补救复制、脱敏支持包导出；原型页面禁止出现 `2.0`/`2.x` 等特定版本字样，使用“当前版本 / Kit 一致 / 旧版 / 升级后”等表述。

## Delivery and Rollback

- Implementation order: 
  1. 契约冻结与 legacy reader（`contracts/`）；
  2. Kernel 安全原语、Operation 备份/回滚、OpenSpec 管控与独立 CLI 发行；
  3. 门禁目录/配置/执行/报告/预设与旧 Fitness 一次性迁移；
  4. Onboarding/升级/修复/卸载/迁移引擎与初始化预设；
  5. GUI 审批中心、受保护控制面审批与 GUI 分仓提交；
  6. 工作区联邦（identity v2、主仓 coordinator、brief/binding、guard、看板）与成员初始化关联；
  7. Desktop 全页面与交互收口、安全/供应链、测试与 CI 矩阵、迁移手册与发布验收。
- Migration / rollout: 目标主版本升级由 GUI 强制迁移向导执行：preflight → 全量备份 → 一次性迁移计划（plan_id）→ 人工项确认 → apply（加锁/回滚）→ 后置检查（新 schema/gates/identity/skills）→ 写迁移回执与版本/指纹；旧格式仅迁移路径可读；历史归档只读保留；不提供无头初始化/迁移 CLI。
- Rollback: 运行时 apply 失败由 `apply_actions` 整体回滚（快照恢复文件、移回搬移内容、删除新建文件/目录）；迁移前备份可恢复上一版本；未完成迁移阻断并路由迁移向导；禁止降级（项目版本高于内置 Core 时提示升级 Desktop）；修复逐项失败不回滚已成功项但 UI 明示并可用备份恢复。
- Stop conditions: 前置条件缺失（Git/Node/OpenSpec 等）且无补救；计划 `blocked` 或 `plan.changed`；未审批高风险配置/受保护控制面变更；写入冲突（并发锁）；迁移后置检查失败；保存/写入回执失败；审批摘要与当前产物不一致；任何破坏性操作未获得显式确认。

## Decisions and Alternatives

### D1: Python Core + PySide6 Desktop, no HEK Node/HTML commands

- Choice: Core/CLI/API 使用 Python 3.11+（零第三方运行时依赖），Desktop 使用 PySide6/Qt native 窗口；删除/不提供 Node/npm/npx 与 HTML 工作台。
- Reason: 与已验证的 Python 实现及既有测试一致，降低重写风险；满足“舍弃 HTML、桌面化 Win/macOS、HEK 无 Node 命令”的关键约束。
- Alternatives: Node/Electron/Tauri（仍使用 HTML/WebView，且引入额外运行时）；Avalonia/Compose（引入额外语言工具链与 IPC）；纯 CLI（不满足 GUI-only 初始化与桌面体验）。
- Consequences: 需维护 PySide6 打包/签名与跨平台窗口实现；CLI/API 仍需与 Desktop 共享契约；已有 Python 生态可直接复用。
- Owner: `core/`、`desktop/`。

### D2: Preserve OpenSpec Node CLI, GUI detects and Python Core controls

- Choice: OpenSpec 保留其 Node CLI 调用与原生 Skill 所有权；GUI 检测 Node ≥ 20.19 与 OpenSpec 1.12；Python Core 通过受控子进程管理环境（UTF-8、隔离 HOME、遥测关闭、超时、取消）。
- Reason: 不重写 OpenSpec 生命周期，保持生态兼容；用户明确选择保留 Node CLI 并由 GUI 检测、Python 管控；HEK 自身仍不暴露 Node 命令。
- Alternatives: Core 用 Python 包装代理全部 OpenSpec 命令并改写原生 Skill（更多适配/维护）；替换/重写 OpenSpec（工作量与风险最高）；完全不检测（缺失时失败不可预期）。
- Consequences: 目标机器需安装 Node/OpenSpec（由 GUI 前置检查与安装指引引导）；OpenSpec 输出/退出码需统一封装为诊断；跨平台进程调用（Windows cmd/编码/隔离 HOME）需测试覆盖。
- Owner: `adapters/openspec/`、`api/`、`desktop/`。

### D3: Contract-first JSON Schema and Plan/Apply/Receipt

- Choice: 所有持久化/交换数据由 `contracts/schemas/` 的版本化 JSON Schema 定义，经统一校验入口 fail-closed；所有写入走 Plan/Action/plan_id/Receipt 与备份/回滚/锁。
- Reason: 避免 GUI/CLI/脚本/测试各自解释字段；确保写操作可预览、可校验、可恢复，满足不可静默覆盖项目事实与摘要绑定审批。
- Alternatives: 各模块自行 dataclass/正则校验（已证明漂移风险高）；直接调用 OpenSpec/文件写入（无法统一审计/回滚）。
- Consequences: 初期 Schema 维护成本；需提供 legacy reader/迁移与模板一致性测试；所有新字段须版本化。
- Owner: `hek-core/src/hek_core/contracts/`、`kernel/operation.py`。

### D4: Unified Gate Catalog and One-Time Fitness Migration

- Choice: 门禁分为 `common`/`frontend`/`backend`，前端按 Vue/React、后端按 Java/Python 细分并预留扩展包；完整门禁清单进入首版 `standard` 预设，阈值可配置；旧 `.hek/fitness` 规则/检查器/脚本在目标主版本一次性迁移替换并归档，不保留双跑。
- Reason: 满足用户“门禁分通用/前端/后端并细分语言、GUI 配置启用哪些门禁”的要求；统一报告/配置摘要与审批；避免两套门禁语义长期漂移。
- Alternatives: 只迁移现有检查器/规则（覆盖面不足）；最小核心集（不满足完整清单要求）；新旧双跑（复杂且报告/审批语义冲突）。
- Consequences: 需要完成旧资产 → gate ID 完整映射表与迁移夹具；自定义规则需映射 `custom.<name>` 或人工确认；门禁依赖项目工具链需在前置条件检测。
- Owner: `engine/gates/`、`core/assets/gates/`、`assets/migrations/`。

### D5: GUI-Only Initialization, Presets and One-Time Forced Migration

- Choice: 公开 CLI/API 不提供初始化；Desktop 初始化向导是唯一入口；支持声明式初始化预设导入/导出（不绕过预览、plan_id、备份、检查）；目标主版本一次性强制迁移，旧格式仅迁移路径读取并在迁移后拒绝活跃旧格式，历史归档只读保留。
- Reason: 用户要求“删除原 init 方式，全部 GUI 初始化”与“一次性强制迁移”；预设解决团队模板/脚手架复用且不破坏 GUI-only 约束。
- Alternatives: 保留无头 init API/CLI（违背约束）；长期双轨兼容（维护成本与歧义）；手工逐项配置（无法团队复用）。
- Consequences: 迁移向导需覆盖身份/治理/审批/Fitness/资产/版本指纹与备份回滚；需要迁移测试夹具与手册；预设校验须防绝对路径/密钥/可执行代码。
- Owner: `engine/onboarding/`、`engine/repair/`、`desktop/`。

### D6: Coordinator + Single Workspace Agent + Multi-Workspace + Unified GUI Approval

- Choice: 每 workspace 恰一主仓 coordinator 总体规划、各成员仓本地 change+至少一份本地 spec；主仓允许 coordinator + implementation 双 change；工作区 Agent 仅从主仓启动并可读写绑定成员仓，guard 扩展范围；同一项目可加入多个 workspace（identity v2 memberships + primary）；审批统一进 GUI（MVP 单人、团队口径保留），旧 CI 环境变量仅过渡兼容；各仓独立提交且允许 GUI 内提交。
- Reason: 满足用户“多仓共同开发单 Agent、主仓总体规划、看板、多 workspace、GUI 审批/提交”等明确决策，同时保留单仓会话与 fail-closed 边界。
- Alternatives: 每 unit 独立会话/跨仓只读（不满足单 Agent 协同）；中心 workspace 仓/中央 spec（违反唯一权威）；立即团队多人审批/SSO（可后续迭代，MVP 单人已足够）；自动跨仓提交（不可能原子且违背独立提交）。
- Consequences: 需扩展治理 schema/校验（coordinator 完整性、related_changes、integration 引用）、guard 会话范围与信任边界、看板聚合与权限说明；审批中心需覆盖五类审批；文档/模板/测试同步演进。
- Owner: `engine/federation/`、`engine/lifecycle/`、`api/`、`desktop/`。

## Verification Strategy

| Risk / acceptance criterion | Verification level | Exact command or evidence | Expected result |
|---|---|---|---|
| Contracts and API envelope stay valid | unit / contract | `python -m unittest discover -s hek-core/tests -t core -v` | 所有现有及新增单测通过，11+ Schema 契约测试通过 |
| Desktop CoreClient ↔ Core 通信稳定 | integration | `python -m unittest discover -s hek-desktop/tests -t desktop -v` | 握手、能力、目录、项目巡检测试通过 |
| CLI 无初始化命令且非初始化命令可用 | CLI smoke | `PYTHONPATH=hek-core/src python -m hek_core --version && PYTHONPATH=hek-core/src python -m hek_core gates catalog --json` | 输出版本 0.1.0 与合法 JSON envelope；无 init 命令 |
| OpenSpec 管控与计划可校验 | OpenSpec | `openspec validate hek-core-p0-p1-implementation --type change --strict --no-interactive` | 严格校验通过，无错误 |
| 门禁硬/软语义与报告 | integration | `hek gates catalog --group backend --stack java --json`; 后续 gate runner 夹具测试 | Java/Python/Vue/React 过滤正确；硬失败退出 2，软失败仅告警 |
| 迁移前备份、失败回滚、旧格式拒绝 | integration / migration | 迁移夹具：旧 identity/approval/fitness + preflight → apply → 后置检查 → 回滚演练 | 迁移成功写回执；归档证据不变；未迁移活跃旧格式返回 `migration.required` |
| 审批摘要绑定与单点审批 | integration | 审批夹具：产物→审批→改产物→失效；GUI/CLI/Agent 不能自批 | 单审批人记录 v2 合法；摘要变化后失效；非法审批被拒 |
| 工作区联邦与 guard 边界 | integration | workspace 夹具：多 workspace、主仓 coordinator、绑定/未绑定/嵌套/跨仓写入 | 合法成员写入通过；仓外/嵌套/未绑定退出 2；coordinator 完整性阻断 |
| Desktop 页面精简且无特定版本字样 | static / UI | 原型页面检索 `2.0`/`2.x` 为 0；`tsc -b && vite build`；Desktop offscreen 冒烟 | 页面通过构建与引用检查；无 2.0 文案；窗口可创建 |
| 跨平台与 CI 矩阵 | CI | `.github/workflows/ci.yml`：Windows/macOS/Linux × Python | 核心与 Desktop 客户端测试通过；GUI 依赖安装后可导入/创建窗口 |

## Risks and Open Questions

| ID | Risk or question | Impact | Recommendation / mitigation | Blocks implementation? |
|---|---|---|---|---|
| R1 | OpenSpec Node CLI 版本/可用性依赖外部环境，目标机器可能缺失 | 生命周期/初始化 Skill 生成被阻断 | GUI 前置条件检测 + 安装指引；Core 受控调用与超时/取消；测试覆盖缺失/版本不符 | yes（需在实现前保持探测与阻断） |
| R2 | 旧资产（identity/governance/approval/fitness）迁移映射缺失或误删 | 项目配置/门禁/审计丢失 | 一次性迁移计划 + 全量备份 + 回滚 + 人工确认项；测试夹具覆盖 1.x 场景；归档证据只读 | yes（迁移测试通过前不发布） |
| R3 | 门禁全量清单与各语言/框架检查器实现量大 | 交付周期延长、门禁行为不一致 | 分栈交付：先契约/目录/预设/执行器 + common/Java/Python/Vue/React 核心门禁，再扩充；完整映射表与 fixtures | no（可迭代但需按任务验收） |
| R4 | GUI 审批为本地声明，无法证明真实网络身份 | 高风险审批可信度受限 | MVP 单人 + 本地重认证/可选签名；保留团队审批与 SSO 后续扩展；高风险/regulated 默认要求更强认证 | no |
| R5 | 单 Agent 跨仓会话与本地绑定可能被用户/进程篡改 | 越界写入风险 | guard 按 Git/绑定事实 fail-closed；工具链/绑定校验；文档明确非恶意沙箱；测试覆盖越界/嵌套/陈旧绑定 | no |
| R6 | 看板/投影在大型多仓工作区性能下降 | UI 卡顿、超时 | 缓存 projection + 事件/增量刷新 + 分页/懒加载 + 超时与取消；性能基线纳入 CI | no |
| R7 | 平台打包/签名/公证与 PySide6 运行环境差异 | 安装失败或安全告警 | 分平台 packaging 任务 + CI offscreen 冒烟 + 签名/公证步骤文档化；明确 PySide6 依赖安装 | no |
| R8 | 文档与实现漂移（Schema/模板/任务） | 契约不一致 | contracts 单一校验 + 模板/文档存在性与一致性测试 + OpenSpec 严格校验纳入 CI | no |

## Developer Confirmation

Implementation must not start until the developer explicitly confirms the material choices and all blocking questions are resolved.

- [ ] C1 Confirm the recommended architecture and component boundaries in D1.
- [ ] C2 Confirm interface, data, compatibility, and migration choices.
- [ ] C3 Confirm delivery, rollback, verification, and accepted residual risks.
- [ ] C4 Resolve every item marked as blocking in Risks and Open Questions.
