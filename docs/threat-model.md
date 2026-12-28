# HEK v2 信任边界与威胁模型

> 对应任务：`openspec/changes/hek-core-p0-p1-implementation/tasks.md` 7.1。
> 适用范围：`hek-core`（Python Core、CLI、JSON-RPC API、MCP server）与 `hek-desktop`（PySide6 Desktop）。
> 设计约束来自 `docs/refactor-baseline.zh.md` 与仓库 `CLAUDE.md` 的 Non-negotiable boundaries。

## 1. 资产与安全目标

| 资产 | 位置 | 安全目标 |
|---|---|---|
| 用户项目仓库 | 工作区内的 Git 仓库（源码、`.hek/project/*`、`openspec/**`） | 机密性（不被越界读写）、完整性（写入必须经过 Plan/Apply/Receipt，项目事实不被静默覆盖） |
| HEK 受保护控制面 | `.hek/project/approval.yaml`、`.hek/fitness/**`、`.hek/state/approvals/**`、`openspec/changes/*/approval.json` | 仅 Desktop GUI 审批中心或 HEK plan 可写；Agent 不可直接编辑 |
| 审批记录与证据 | `approval.v2` JSON、`gate-report.v1`、`receipt.v1`、`.hek/state/approvals/audit.jsonl` | 不可伪造、不可被摘要失配后继续生效、可审计 |
| 工作区绑定与 brief | `~/.hek-desktop/workspaces/<workspace_id>.json`、各仓 `.hek/state/workspace/<ws>/brief.json` | 只做投影，非第二权威；陈旧/越界绑定必须阻断 |
| 全局 HEK 目录 | `~/.hek-desktop/{guides,skills,backups}`（`HEK_GLOBAL_DIR` 可覆盖） | 不与项目仓库混放；备份在仓库外且受限权限 |
| 凭据与运行数据 | 环境变量、Git/工具链输出、操作日志、支持包 | 不落盘明文、日志/支持包必须脱敏 |
| Agent 会话边界 | 只读/可写路径、workspace session env、guard | 只允许写绑定成员仓；不得越界、嵌套或伪造绑定 |

## 2. 信任边界

```mermaid
flowchart LR
    User[本地用户 / Desktop 操作员] --> Desktop[HEK Desktop (PySide6)]
    Agent[本地 Agent / MCP 客户端] --> MCP[hek mcp / JSON-RPC stdio]
    Desktop -->|JSON-RPC over stdio| API[hek API server]
    MCP --> API
    CLI[hek CLI] --> Core[hek_core engines]
    API --> Core
    Core -->|Plan/Apply/Receipt + backup| Repo[用户项目仓库]
    Core -->|bindings / backups / guides| Global[~/.hek-desktop]
    Core -->|受控子进程: isolated HOME / PATH 白名单 / timeout| OpenSpec[OpenSpec Node CLI]
    Core -->|无 shell 参数数组 / timeout / 截断 / 脱敏| Gates[项目工具链 & 静态门禁]
    Git[git 子进程 + 仓库 hooks] --> Repo
    Desktop -->|GUI-only: init / 审批 / approval.yaml| Repo
```

信任级别：

- **可信**：本地用户、Desktop 主进程、`hek_core` 源码与安装资产。
- **半可信（必须校验）**：Agent / MCP 客户端、本地 HTTP/stdio 调用方（可能被提示词注入或脚本滥用）、项目仓库内容（`agent-policy.yaml`、路径输入、OpenSpec 产物）。
- **不可信数据（只作为数据，不作为指令）**：OpenSpec CLI 输出、项目工具链/门禁命令输出、Git hooks 输出、仓库内任意文件文本、外部路径输入。

## 3. 威胁与控制矩阵

| ID | 威胁 | 边界 | 控制措施（实现位置） | 残余风险 / 假设 | 验证测试 |
|---|---|---|---|---|---|
| T1 | 路径穿越 / 绝对路径 / 盘符注入 | 所有文件写入、计划 Action、卸载、备份恢复 | `kernel/paths.py`：`normalize_posix` 拒绝 `..`/绝对路径/盘符，`ensure_within` 限定仓库根，`ensure_safe_target` 逐段拒绝符号链接/reparse point；`kernel/apply.py` 执行每个 Action 前重新校验 | 同一 OS 用户对仓库文件有完全权限，不防本地同用户恶意进程 | `test_paths.py::test_normalize_posix_rejects_escapes`、`test_ensure_within_and_safe_target`、`test_symlink_in_target_path_is_rejected`、`test_resolve_input_path_contained` |
| T2 | 计划篡改 / 预览后目标被修改 / 部分写入 | Plan → Confirm → Apply | `bind_plan` 将 `plan_id` 绑定到计划内容与目标文件快照；apply 前校验快照不一致返回 `plan.changed`；操作锁串行化写入；apply 前创建仓外备份，失败整体回滚；写入 receipt 可追溯 | 未授权进程可在锁外修改仓库，会被快照检测拒绝而非静默覆盖 | `test_operation.py`、`test_onboarding.py::test_plan_changed_and_rollback_on_apply_failure`、`test_migration_*` |
| T3 | 伪造审批 / 自批 / 非 GUI 渠道 / 摘要失配 | 审批中心、CLI、API、MCP | `engine/approval/center.py` 只接受 `channel="desktop-gui"`；校验审批人启用状态、role/scope、非自审批；重算产物 digest 并与 `expected_digest`/记录比对，产物变化即失效；`hek approval apply` 固定返回 `approval.channel-forbidden`；MCP 只有 `hek_desktop_request_approval`（排队请求），不暴露审批决定工具；API `approval.config.plan/apply` 与 `approval.apply` 要求 Desktop 上下文，CLI 不能审批 | 审批是本地 GUI 声明（本地用户为信任根），不是密码学远程签名；依赖 OS 账户安全 | `test_approval.py::test_single_approver_design_approval_and_invalidation`、`test_self_approval_and_authorization_checks`、`test_disabled_approver_team_mode_and_missing_config`、`test_approver_config_change_invalidates_record`、`test_config_plan_apply_validation_and_protection` |
| T4 | 越界写入 / 嵌套仓库 / 陈旧或伪造工作区绑定 | Agent 写入目标、workspace guard、session | `federation/binding.py`：`validate_binding` 校验 workspace_id/unit 路径/primary 唯一性；`federation/session.py::guard_path` 检查目标属于绑定成员仓、非嵌套 Git 仓、非符号链接目标、绑定与 identity 一致（`workspace.binding-stale`/`boundary.*`/`unit.nested`）；session 仅允许从 primary 仓启动并注入 `HEK_WORKSPACE_ID`/`HEK_WORKSPACE_BINDING`/`HEK_SESSION_SCOPE` 等 | **guard 不是操作系统沙箱**：有 shell 权限的 Agent 仍可绕过 guard 直接写文件；治理依赖 Skill + Claude Code hook + 项目策略，不提供容器隔离 | `test_federation.py::test_guard_allows_bound_members_and_blocks_violations`、`test_binding_validation_brief_relink_and_multi_workspace`、`test_session_primary_only_and_env_injection`、`test_multi_workspace_projection_and_primary_diagnostics` |
| T5 | Desktop 与 Core 之间的 stdio 边界被滥用（无头初始化、绕过审批、非法请求） | Desktop ↔ Core JSON-RPC stdio / CLI / MCP | 统一 `api-envelope.v1`；`_require_desktop` 标记 GUI-only 方法（`onboarding.plan/apply`、审批创建等）；无公开 `hek init`；输入参数校验缺失字段/类型返回 blocked（exit 2 fail-closed）；不暴露 shell/eval 类方法；MCP 工具表显式白名单 | JSON-RPC stdio 为本机进程间通道，信任本机启动的 Desktop 进程 | `test_api.py`、`test_mcp.py`、`test_cli_full.py`（无 `init` 子命令、`approval apply` 拒绝） |
| T6 | OpenSpec Node CLI 子进程读取/写入用户环境、注入环境变量、无限挂起、输出污染 | Core → OpenSpec 子进程 | `adapters/openspec/adapter.py`：探测 Node ≥ 20.19 / OpenSpec 1.12；运行时 UTF-8、`OPENSPEC_TELEMETRY=0`、`NO_COLOR=1`、`isolated_home()` 隔离 HOME/XDG；可选 PATH 白名单；超时/取消/进程树终止；输出截断并脱敏；失败映射为稳定诊断码 | OpenSpec 仍是以本地用户权限运行的 Node 进程；仅通过环境与超时约束 | `test_runtime_security.py::test_environment_isolation_and_whitelist`、`test_controlled_run_maps_errors_timeouts_cancel_truncation`、`test_probe_diagnostics_codes` |
| T7 | 门禁/项目工具链输出被当作指令（提示注入）、shell 注入、输出淹没/泄密 | Core → 门禁内置/命令、`kernel/process.py`、门禁报告/UI | 子进程统一走 `run_command`：`shell=False` 参数数组、`timeout`/取消、输出上限截断、`redact=True` 脱敏、stdin 关闭；门禁报告将输出视为不可信 data，不执行其中文本；Desktop 只展示本地化文本；自定义门禁命令由项目配置显式声明，路径先经 `_validated_files` 拒绝 `-` 开头参数与 `.git/**` | 项目配置中的自定义门禁命令本身可执行任意本地代码（属用户显式授权）；需信任仓库配置 | `test_runtime_security.py::test_gate_output_is_untrusted_data`、`test_run_command_timeout_truncation_and_no_shell` |
| T8 | Git commit 绕过 hooks、自动 push、提交 `.git` 内部或路径注入、参数注入 | Desktop Git 提交面板 / `gitops` | `engine/gitops.py::git_commit`：仅提交用户勾选的相对路径，`_validated_files` 拒绝 `..`、绝对路径、`-` 开头参数、`.git/**`；要求 `user.name/user.email`；`git commit -m <msg> -- <files>` 不传 `--no-verify`，hooks 正常执行；从不 push；多仓 `commit_many` 单仓失败不影响其他仓；输出错误回传 UI | 仓库 hooks 由本地用户安装，可执行任意本地代码（Git 本身语义）；需信任仓库 hooks | `test_gitops.py::test_status_diff_commit_one_repo`、`test_commit_many_isolates_failures`、`test_commit_validation_and_errors`（源码断言无 `push`/`--no-verify`） |
| T9 | 凭据/令牌泄露到日志、支持包、门禁输出 | 操作日志、support bundle、脱敏层 | `kernel/redact.py`：敏感键名（token/secret/password/api_key/credential/authorization/cookie/private_key）与模式（Bearer/token、sk-/ghp_/AKIA、PEM 私钥）替换为 `[REDACTED]`；`run_command(redact=True)`；`engine/oplog.py` 支持包导出前脱敏 | 自定义密钥格式不在模式内时可能漏检；支持包仍包含本地路径 | `test_runtime_security.py::test_redaction_helpers`、`test_operation_log_and_support_bundle_redaction` |
| T10 | Agent 直接编辑受保护控制面（approval.yaml、approval 记录、fitness 规则、HEK 状态） | Agent 工具写入 / Claude Code hook / fitness protection | `engine/governance.py::is_agent_protected_control_path` + `engine/hooks.py` PreToolUse 拦截对 `.hek/project/approval.yaml`、`.hek/state/approvals/**`、`.hek/fitness/**`、`openspec/changes/*/approval.json` 的写入；`approval/protection.py::check_fitness_protection` 与 `changed_protected_paths` 对受保护路径变更要求 GUI 审批（legacy env 仅过渡警告）；`approval.yaml` 仅通过 Desktop `ApprovalConfigController`（plan → confirm → apply + backup + receipt）修改 | Hook 只约束被安装 hook 的 Agent 运行时；若 Agent 运行时未加载 hook，仍依赖 Skill/策略与 `hek gates run`（`common.requirement-governance`/fitness protection 会报错） | `test_agent_hooks.py`（PreToolUse 拦截受保护路径）、`test_approval.py::test_config_plan_apply_validation_and_protection`、`test_gui_fitness_approval_and_legacy_env` |
| T11 | 旧格式/伪造身份绕过新契约 | legacy readers、迁移路径、identity v2 | 正常路径拒绝 v1 identity/governance/approval（`schema.unsupported`/`migration.required`）；legacy reader 仅在一次性迁移流程使用；门禁证据只接受 `gate-report.v1` 并校验 `effective_config_digest` 与硬门禁汇总 | 迁移向导本身需要人工确认；旧归档证据只读保留 | `test_onboarding.py::test_unmigrated_legacy_rejected`、`test_migration_plan_apply_postcheck_rollback`、`test_gates.py::GateEvidenceTests` |
| T12 | Desktop 展示不可信文本导致命令/路径误操作 | Desktop UI | 页面/组件仅渲染本地化文本与校验后的路径；所有写操作走 Core plan/apply 或显式确认弹窗（restore diff、approval preview、git diff）；无任何"点击输出即执行"路径；输入路径经 Core 校验并返回诊断 | 本地用户主动在终端中执行输出内容属用户行为，HEK 不代执行 | `test_gui_offscreen.py` 全部 113 项（含维护/审批/看板/提交/统一工作区测试） |

## 4. 关键不变量

1. 所有 HEK 写入遵循 **Plan → Confirm → Apply → Receipt**：`plan_id` 绑定目标快照，apply 前备份到仓库外，失败回滚，写入 receipt。
2. 审批只能由 Desktop GUI 在 `channel="desktop-gui"` 下创建，绑定产物 digest；任何产物变化使既有审批失效；CLI/API/MCP 不能直接批准。
3. 无公开无头初始化：`hek init` 不存在；`onboarding.plan/apply`、审批配置 plan/apply 等标记为 Desktop-only。
4. Agent 对受保护控制面的直接写入被 hook 与门禁双重拦截；Agent 只能通过 MCP 请求 Desktop 确认。
5. 所有外部子进程输出（OpenSpec、项目工具链、门禁命令、Git hooks）一律视为不可信数据：无 shell、限时、截断、脱敏、不执行其中内容。
6. 工作区 guard 是逻辑边界而非 OS 沙箱；文档与 UI 必须明确该限制，不得宣称提供进程级隔离。

## 5. 已验证范围与残余风险

验证命令（2026-12-27 本地执行）：

```bash
# 定向安全测试（hekgitops + 路径 + 运行时安全 + 审批 + hooks + 联邦 guard）
(cd hek-core && python -m unittest tests.unit.test_paths tests.unit.test_runtime_security \
  tests.unit.test_approval tests.unit.test_gitops tests.unit.test_agent_hooks tests.unit.test_federation)
# Desktop 全量离屏测试
(cd hek-desktop && python -m unittest tests.test_gui_offscreen)
```

- `test_paths / test_runtime_security / test_approval / test_gitops`：22 tests OK。
- `test_agent_hooks / test_federation`：25 tests OK。
- Desktop 全量离屏：113 tests OK（涵盖 5.1/5.5/6.5/4.6 新 UI）。
- 平台相关跳过：`test_symlink_in_target_path_is_rejected` 在无法创建符号链接的账户下会 skip，CI 三平台覆盖该场景。

已知残余风险与未覆盖项：

| 风险 | 说明 | 缓解 / 后续 |
|---|---|---|
| R1 本地同用户恶意进程 | HEK 不防御同一 OS 账户下的任意进程（可读密钥、改仓库） | 依赖操作系统账户/磁盘加密与最小权限；不属于本工具边界 |
| R2 guard 非沙箱 | Agent 通过 shell 可绕过 guard 直接写仓外文件 | 通过 Skill/CLAUDE.md 约束、Claude Code PreToolUse/Stop hook 拦截；如需强隔离需外部容器/沙箱 |
| R3 审批为本地 GUI 声明 | `approval.v2` 记录是本地文件，不防拥有写权限的用户手工伪造 | 设计取舍（本地单人 MVP）；多用户场景依赖 OS 权限或后续团队审批/签名（见未来版本） |
| R4 仓库内 hooks/自定义门禁命令 | Git hooks 与 `gates.yaml` 自定义命令按设计执行本地代码 | 视为用户显式授权；仓库配置审查属于代码评审范围 |
| R5 打包与供应链 | Windows 签名、macOS 公证、受管安装包校验尚未实现（任务 7.2） | 已在 7.2/2.6/8.3 跟踪 |
| R6 敏感模式覆盖 | 脱敏依赖正则/键名，未知令牌格式可能不被识别 | 支持包导出前人工复核；扩展模式需更新 `kernel/redact.py` 与测试 |
