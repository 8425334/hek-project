## Why

HEK v2（`hek_core`）已经完成基础项目骨架（Core 包、契约种子、stdio JSON-RPC、Desktop 客户端与最小 CLI），但重构文档 `docs/refactor-baseline.zh.md` 中的 P0/P1 缺口尚未实现：Schema 迁移与 legacy reader、门禁引擎与旧 Fitness 一次性迁移、GUI-only 初始化/升级/修复/卸载与迁移向导、统一审批中心、GUI 独立提交、工作区联邦（主仓 coordinator / 单 Agent 跨仓 / 多 workspace / 看板）以及测试、CI、安全和供应链配套。需要通过一个受 OpenSpec 管控的变更，把这些工作拆解为可验证、按依赖顺序推进的实施计划。

## What Changes

- **基座与契约**：冻结并扩展 `hek-core/src/hek_core/contracts/schemas/`（identity、governance、approval、approval-config、gates-config、gate-report、workspace-brief、init-preset、plan、receipt、diagnostic、api-envelope），加入 legacy reader 与统一诊断目录。
- **Kernel / API / CLI**：加固路径、Git、版本指纹、Plan/Apply/Receipt、备份/回滚与操作锁；把 OpenSpec Node CLI 保留为外部前置并由 Python Core 管控；扩充非初始化 CLI 与 JSON-RPC API；提供独立 Python CLI 发行物。
- **门禁引擎**：实现通用/前端/后端（Java/Python/Vue/React 及预留扩展）门禁目录、`gates.yaml` 配置解析、`standard` 预设、门禁执行器与 `gate-report` v1；旧 `.hek/fitness` 规则与检查器一次性迁移替换并归档。
- **GUI-only 接入与迁移**：实现初始化/升级/修复/卸载引擎与 Desktop（PySide6/Qt）向导/页面；初始化预设的导入/导出；目标主版本一次性强制迁移（identity/governance/approval/fitness/资产/指纹）及备份/回滚。
- **审批与提交**：统一 GUI 审批中心覆盖 design / coordinator / gate_config / fitness_change / production；MVP 单人审批，保留团队审批口径；旧 CI 环境变量过渡兼容；各仓独立提交且允许在 GUI 内提交。
- **工作区联邦**：identity v2（多 workspace + primary）、本机绑定/brief/重定位、主仓 coordinator 与 implementation 双 change、工作区会话仅从主仓启动与 guard 范围修订、看板与成员初始化关联；预留 MCP 扩展位。
- **配套**：迁移手册、能力保留矩阵、API 全量契约、测试验收矩阵与 CI、安全/供应链、看板性能与离线方案；实现文档与原型结论的验收对齐。

## Capabilities

### New Capabilities

- `core-runtime-contracts`: 核心契约、Kernel、API/CLI、OpenSpec Node CLI 管控与独立 CLI 发行。
- `gates-engine`: 通用/前端/后端门禁目录、配置、执行、报告、预设与旧 Fitness 一次性迁移。
- `onboarding-migration-desktop`: GUI-only 初始化/升级/修复/卸载、初始化预设、目标主版本一次性迁移与 Desktop 交互约束。
- `approval-and-commit`: 统一 GUI 审批中心（MVP 单人审批）、受保护控制面审批与 GUI 分仓提交。
- `workspace-federation`: 多 workspace 身份、主仓 coordinator、单 Agent 跨仓会话、边界 guard、看板与扩展预留。

### Modified Capabilities

无（`hek_core` 为新工程；现有设计约束来自 `docs/refactor-baseline.zh.md`，不修改其他 OpenSpec 能力）。

## Impact

- 代码与资产：`core/`（contracts、kernel、engine、adapters、api、cli、assets、tests）、`desktop/`（api_client、views、state、i18n、theme、tests、packaging）、`docs/`、`ci/`、`.github/workflows/`。
- 外部依赖：OpenSpec CLI 1.12（Node CLI，由 GUI 检测、Python Core 管控；HEK 不提供 node/npm/npx 命令）；Git；门禁所需项目工具链（Java/Python/Node/前端框架）。
- 兼容性：旧安装格式仅在一次性迁移流程读取；迁移完成后不再接受未迁移旧格式；历史归档证据只读保留。
- 安全与运行：Plan/Apply/Receipt、plan_id 校验、备份/回滚、受保护控制面审批、路径包含与符号链接防护、本地 GUI 审批声明与高风险重认证。
- 交付：先契约与 Kernel，再门禁与接入流程，再审批/联邦与 Desktop 页面，最后完成迁移矩阵、CI 与发布验收。
