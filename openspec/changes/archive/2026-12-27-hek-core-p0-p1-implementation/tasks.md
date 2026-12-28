## 1. 基座核验与契约冻结

- [x] 1.1 核验 hek_core 基座结构、Git 仓库、核心与 Desktop 客户端测试基线，记录当前通过项与缺口；验证：`python -m unittest discover -s hek-core/tests -t core -v` 与 `python -m unittest discover -s hek-desktop/tests -t desktop -v` 全部通过，并在变更证据中记录结果。
- [x] 1.2 冻结并补齐 `hek-core/src/hek_core/contracts/schemas/` 契约（identity.v2、governance.workspace.v2、approval.v2、approval-config.v1、gates-config.v1、gate-manifest.v1、gates-effective.v1、gate-report.v1、workspace-binding.v1、workspace-brief.v1、init-preset.v1、plan.v1、receipt.v1、diagnostic.v1、api-envelope.v1）；验证：契约单元测试覆盖必填字段/枚举/未知版本拒绝且 `python -m unittest discover -s hek-core/tests -t core -v` 通过。
- [x] 1.3 实现 `contracts/legacy/` reader 与版本拒绝策略（旧 identity/governance/approval 仅迁移路径可读；正常路径返回 `schema.unsupported` 或 `migration.required`）；验证：新增 legacy reader 单测并运行核心测试通过。
- [x] 1.4 统一诊断码目录与模板/文档一致性检查（`contracts/diagnostics.yaml` 覆盖 workspace/coordinator/approval/gates/migration 等新码；模板字段与 schema 对齐）；验证：契约测试断言全部新错误码可加载、模板占位符与 schema 字段一致。
- [x] 1.5 在 README 与 `docs/` 中补充基座现状、P0/P1 实施入口与 `docs/refactor-baseline.zh.md` 引用；验证：文档链接/路径检查无缺失，人工审阅通过。

## 2. Kernel、API 与 CLI 完善

- [x] 2.1 加固 `hek-core/src/hek_core/kernel/`（路径包含/符号链接/reparse point、Git 事实、SemVer/内容指纹、原子写入、操作锁）并补充边界用例；验证：`python -m unittest discover -s hek-core/tests -t core -v` 通过且新增边界测试覆盖越界、符号链接、并发锁。
- [x] 2.2 实现通用 Operation 执行器（Plan/Action/plan_id/目标快照、备份、逐项 apply、失败整体回滚、Receipt 写入）；验证：单测覆盖目标变更 `plan.changed`、中途失败回滚、备份恢复与幂等重跑。
- [x] 2.3 扩展 `adapters/openspec`：Node ≥ 20.19 / OpenSpec 1.12 检测、隔离 HOME、UTF-8、遥测关闭、超时/取消、输出截断与错误映射；验证：mock 与真实环境探测测试通过，缺失/版本不符返回对应诊断码。
- [x] 2.4 扩展 JSON-RPC 方法集（`project.inspect/check`、`onboarding.*`、`repair.*`、`uninstall.*`、`gates.*`、`approval.*`、`git.*`、`workspace.*`、`environment.*`、`progress`/`cancel`/`shutdown`）与统一错误码/超时/幂等/并发锁语义；验证：API 契约测试覆盖 envelope、方法错误、进度通知、取消与并发冲突。
- [x] 2.5 实现 `hek` Python CLI 非初始化命令（`check`、`doctor`、`repair`、`uninstall`、`gates`、`workspace`、`project`、`environment`、`api`）并移除占位提示；验证：CLI 冒烟脚本覆盖 `--help`、`--version`、`environment --json`、`project inspect --json`、`gates catalog --json`，无 `init` 命令。
- [x] 2.6 定义并验证独立 Python CLI 发行物（wheel/single-file executable/container 构建说明与版本/协议一致性）；验证：CI 中打包并运行 `hek --version` 与 `gates catalog --json`，输出 envelope 通过校验。

## 3. 门禁引擎（通用 / 前端 / 后端）与旧 Fitness 迁移

- [x] 3.1 将门禁目录升级为可扩展门禁包结构（`common` / `frontend/{vue,react}` / `backend/{java,python}`，预留其他语言包），实现 manifest 加载、校验与 catalog 过滤；验证：catalog 契约/过滤单测覆盖 group/stack/未知门禁 fail-closed。
- [x] 3.2 实现 `gates.yaml` 解析、与 `standard` 预设/manifest 默认值合并、参数校验与有效配置摘要；验证：配置解析单测覆盖预设、项目覆盖、冲突/非法参数与摘要稳定性。
- [x] 3.3 实现高风险配置保护（禁用默认硬门禁、放宽阈值/参数需 GUI 审批记录，未审批时 `gates.plan` blocked 且给出补救）；验证：审批缺失/存在两类测试通过，诊断码与补救文本正确。
- [x] 3.4 实现门禁执行器、依赖排序、超时/退出码/pattern 判定、`gate-report v1` 输出与硬/软门禁聚合；验证：夹具测试覆盖硬失败退出码 2、软失败 `passed_with_warnings`、跳过与工具缺失。
- [x] 3.5 实现首版完整门禁清单的核心内置/命令检查器：common 8 项、Java、Python、Vue、React，以及预留语言包脚手架；验证：`gates catalog` 与逐栈执行夹具通过，门禁结果可追溯到 `standard` 预设。
- [x] 3.6 实现旧 `.hek/fitness` 一次性迁移：规则/检查器/脚本映射为 gates 配置与 `custom.<name>`，归档旧执行器/规则，记录人工确认项并拒绝迁移后旧报告；验证：旧 1.x 夹具迁移计划/应用/后置检查/回滚测试通过。
- [x] 3.7 改造 `check_phase`/门禁证据校验，仅接受 `gate-report v1` 并校验 `effective_config_digest` 与硬门禁结果；验证：合法报告通过、伪造/过期摘要/软失败误报为通过均被阻断。

## 4. GUI-only 接入、修复、卸载与一次性迁移

- [x] 4.1 实现 onboarding 内部引擎（只读巡检、计划动作、apply 回滚、check 回执、多仓/工作区身份草稿），不暴露公开 init CLI；验证：引擎测试覆盖 fresh/partial/legacy/current/relayout 状态、占位符检查阻断与回滚。
- [x] 4.2 实现 `init-preset.v1` 校验、导出与 GUI 导入预填流程（拒绝绝对路径/可执行代码/密钥，不绕过预览/plan_id/备份/检查）；验证：预设有效/非法夹具测试通过，预设应用前后计划与回执可追溯。
- [x] 4.3 实现目标主版本一次性强制迁移引擎（identity v1→v2、governance/approval 迁移、fitness→gates、资产/模板/Skill、VERSION/指纹/迁移清单、gitignore 建议）与 preflight/备份/回滚/回执；验证：1.x 多场景夹具迁移成功、后置检查通过、失败回放回滚成功、旧格式活跃文件被拒绝。
- [x] 4.4 实现修复/诊断与卸载引擎（finding 分级、repair 逐项应用与重诊断、uninstall 回执驱动/摘要校验/保留项目事实/空目录裁剪）；验证：修复/卸载夹具测试通过，不覆盖项目事实、不重写受保护基线。
- [x] 4.5 实现 Desktop 核心页面：项目/工作区精简列表、项目详情、环境前置条件、初始化向导（页面五步+计划弹窗）、升级迁移向导、诊断维护；验证：`hev2-desktop` 可启动、页面与 Core 握手正常、Qt offscreen 冒烟与 API 契约测试通过。
- [x] 4.6 实现 Desktop 备份恢复与错误/诊断展示（备份列表、恢复确认、诊断卡片 remedio 复制、长任务进度/取消）；验证：恢复差异确认、失败回滚与取消测试通过。
- [x] 4.7 验证 Desktop 页面文案与密度：原型/实现页面无 `2.0`/`2.x` 字样，页面保持精简（核心表/表单 + 少量操作 + 必要弹窗）；验证：静态检索 0 命中、UI 评审与构建检查通过。

## 5. 审批中心、受保护控制面与 GUI 提交

- [x] 5.1 实现 `approval.yaml` 配置的 GUI `plan/apply`、校验、审计回执、备份与保护路径检查（Agent 不可直接编辑）；验证：配置变更计划/应用/非法修改拒绝测试通过。
- [x] 5.2 实现 GUI 审批中心 MVP 单人审批流程：审批人选择/角色/scope/非自审批校验、摘要重算、`approval.v2`（`approvers` 单元素、`approval_mode: single`、`channel: desktop-gui`、`attestation`）写入与契约变更失效；验证：审批集成夹具覆盖成功、摘要变化、越权/自批拒绝。
- [x] 5.3 将统一审批扩展到 design、coordinator、gate_config、fitness_change、production 五类并接入对应门禁/保护/生产检查；验证：五类审批夹具与 `check_fitness_protection`/`check_phase` 集成测试通过。
- [x] 5.4 实现旧 `FITNESS_CHANGE_APPROVAL_*` 环境变量的过渡期只读兼容与 `approval.legacy-env-deprecated` 警告，并准备后续主版本移除；验证：旧变量兼容/缺失/废弃提示测试通过。
- [x] 5.5 实现 GUI 各仓独立提交 API 与面板（`git.status/diff/commit`、文件选择、提交信息、hooks、作者配置、不自动 push/不 `--no-verify`）；验证：多仓提交夹具覆盖单仓成功、失败互不影响、hooks 与未提交状态刷新。

## 6. 工作区联邦与 Desktop 看板

- [x] 6.1 实现 identity v2（`workspaces[]` 多成员、`primary` 唯一性、v1 自动升级兼容）与多 workspace 投影/校验；验证：identity 契约/primary 缺失/重复/multi-workspace 夹具测试通过。
- [x] 6.2 实现本机 workspace 绑定、每仓 gitignored brief 生成/stale 检测/路径重定位与多 workspace 隔离；验证：绑定/brief/relink/多 workspace 夹具测试通过。
- [x] 6.3 实现主仓 coordinator 与 implementation 双 change 治理规范、`related_changes`/`integration` 校验、coordinator 完整性诊断与跨仓证据引用；验证：coordinator 夹具（缺失/多个/不完整/双 change 合法）测试通过。
- [x] 6.4 实现工作区会话：仅主仓启动、环境注入（`HEK_WORKSPACE_ID`/`HEK_WORKSPACE_BINDING`/`HEK_SESSION_SCOPE`）、guard 允许绑定成员仓并阻断仓外/嵌套/未绑定；验证：会话/guard 夹具覆盖允许与全部阻断诊断及退出码。
- [x] 6.5 实现工作区看板聚合 API 与 Desktop 看板（总体规划、成员仓、契约图、审批/门禁/提交状态、会话入口）；验证：看板数据来源聚合测试与 UI 冒烟通过，状态不引入第二权威。
- [x] 6.6 实现未接入项目“添加成员→初始化并关联”流程及成员/主仓变更计划；验证：未初始化项目关联夹具走初始化向导后再加入工作区，阻断/取消路径无副作用。
- [x] 6.7 在 handshake/brief/API 中预留 MCP/实时查询扩展位（`capabilities.workspace_mcp: false`、`extensions` 字段）；验证：契约与 API 兼容测试通过，MCP 未启用不影响基础链路。

## 7. 安全、供应链与性能

- [x] 7.1 编写并验证信任边界与威胁模型（Desktop↔Core stdio、本地绑定、guard 非沙箱、审批本地声明、OpenSpec 子进程、项目工具链输出、Git hooks）；验证：安全测试覆盖路径逃逸、符号链接、陈旧绑定、伪造审批、输出注入边界与日志脱敏。
- [x] 7.2 完善打包与供应链方案（PySide6/Desktop 安装器、Windows 签名/macOS 公证、资产清单/指纹、受管来源校验、版本/协议一致性）；验证：packaging 文档与 CI 打包冒烟通过，安装包版本/指纹可查询。
- [x] 7.3 实现看板实时性/性能与离线策略（事件通知、projection 缓存失效、分页/懒加载、后台门禁进度/取消、超时）；验证：大工作区夹具性能基线（投影/看板刷新）在预算内，取消/超时行为正确。
- [x] 7.4 实现结构化操作日志与脱敏支持包导出（operation/request_id/耗时/逐项结果/诊断码，不记录密钥/令牌/生产数据）；验证：日志脱敏与支持包内容测试通过。

## 8. 测试矩阵、CI 与迁移手册

- [x] 8.1 建立完整夹具集：1.x 升级/迁移（单仓/多仓/多 workspace/旧 approval/自定义 fitness/pre-0.6 布局）、门禁全栈示例、审批流、工作区会话/guard、看板/提交；验证：夹具可在临时目录重建并全部纳入测试运行。
- [x] 8.2 补充契约/单元/集成/端到端测试矩阵，覆盖 P0 所有决策与 P1 验收标准；验证：`python -m unittest discover -s hek-core/tests -t core -v`、`python -m unittest discover -s hek-desktop/tests -t desktop -v` 全部通过。
- [x] 8.3 配置跨平台 CI（Windows/macOS/Linux × Python 3.11/3.12；安装 Node/OpenSpec 运行生命周期测试；PySide6 offscreen GUI 冒烟；独立 CLI 打包 smoke）；验证：CI workflow 运行通过，无浏览器/HTML 测试依赖。
- [x] 8.4 编写迁移手册（旧版→目标主版本前提、GUI 向导步骤、转换规则、人工确认、备份/恢复/回滚、常见失败与验证命令）；验证：手册步骤在 1.x 夹具上实际演练通过。
- [x] 8.5 最终验收：运行 `openspec validate hek-core-p0-p1-implementation --type change --strict --no-interactive`、核心/桌面测试、CLI/API 冒烟与迁移回滚演练；记录证据并确认所有任务与验收标准通过。
