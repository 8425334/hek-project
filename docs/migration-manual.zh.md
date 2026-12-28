# HEK 1.x → 2.x 一次性迁移手册

> 对应任务：`openspec/changes/hek-core-p0-p1-implementation/tasks.md` 8.4。
> 迁移是 **Desktop GUI / Core Desktop 通道专用**的一次性强制流程：不存在无头迁移 CLI（`hek init` 同样不存在），旧格式只在迁移路径中被读取，迁移后仍保留旧格式活跃文件的项目会被 `hek check` 以 `migration.required` 拒绝。

## 1. 前提条件

| 条件 | 检查方式 | 不满足时的处理 |
|---|---|---|
| 目标是 Git 仓库根目录 | `git -C <repo> rev-parse --show-toplevel` 与项目路径一致 | 选择仓库根；子目录/非 Git 目录会在预检返回 `project.not-git-repo` |
| 已安装 HEK Desktop 2.x（`hek --version` 为 2.x） | `hek --version`、`hek environment` | 先安装/升级 Desktop 2.x；若 PATH 命中旧版 `hek 1.0.0`，按 `hek environment` 的 `hek.legacy_shadow` 提示调整 PATH |
| 项目版本不高于当前 Core | 预检 `kit-version` 比较 | 项目版本比 Core 新时 `kit.version-mismatch` 阻断（禁止降级），先升级 Desktop |
| 备份目录可写 | `<HEK_BACKUP_ROOT 或 ~/.hek-desktop/backups>` 写探针 | 修正权限或设置 `HEK_BACKUP_ROOT`，否则预检 `migration.preflight-failed` |
| Node ≥ 20.19 与 OpenSpec 1.12 | 预检会给出 `node.missing` / `openspec.missing` **warning** | 建议安装（供迁移后的生命周期命令使用）；缺失不会阻断迁移本身 |
| 理解迁移影响并备份 | 第 3 步的 preflight 会检测 legacy 文件、Fitness 资产、active change 的 v1 governance/approval、pre-0.6 布局 | 迁移 apply 前 Core 会自动创建仓外全量备份；也可先 `git` 提交当前工作区 |

### 何时需要迁移

满足任一条件时判定为 `needs_migration`（`hek-core/src/hek_core/engine/migration/service.py::detect_legacy`）：

- 存在活跃旧格式文件：`.hek/project/identity.yaml`（`schema_version: 1`）、`.hek/project/*` 旧结构、活跃 change 的 v1 `governance.json` / `approval.json`；
- `.hek/fitness/` 下存在规则、脚本、`verification-ledger.md` 或旧执行器 `scripts/fitness.py`；
- pre-0.6 布局：`docs/methodology/` 或 `docs/fitness/`；
- 已安装版本低于当前 Core 且主版本更低（例如 `1.0.0 → 2.x`）。

识别入口：`hek project inspect --path <repo>` / `hek check --path <repo>`（会报告 `migration.required` 或 legacy 文件）；Desktop 工程详情页发现 legacy 时会显示页头“迁移 HEK”（`upgrade` 图标，`projectMigrateButton`）按钮。

## 2. Desktop GUI 迁移步骤

1. **打开工程**：启动 `hek-desktop` → 在工作区列表进入工作区 → 在工作区概览点击目标工程行进入**工程详情页**。
2. **打开迁移向导**：点击页头 “Migrate HEK / 迁移 HEK” 图标，打开 `MigrationDialog`。
3. **查看预检（Preflight）**：
   - 自动调用 Core `migration.preflight`，显示 `Preflight passed / 预检通过` 或 `Preflight blocked / 预检被阻断` 以及诊断列表（warning/blocked）。
   - blocked 时“Plan migration”按钮禁用；按诊断提示处理后点击右上角刷新图标重新预检。
   - 长任务可点击 Cancel 取消（丢弃在途结果，可再刷新）。
4. **生成计划（Plan）**：
   - 点击 **Plan migration**。Core `plan_migration(root)` 无 confirmations 时先返回 `confirmation-required` 与**人工确认项**清单（见第 3 节）。
   - 在 “Manual confirmations / 人工确认项” 中**逐项勾选**所有确认项；未全部勾选时 “Confirm & Plan” 按钮保持禁用。
   - 点击 **Confirm & Plan**，Core 生成绑定计划（`plan_id` 绑定目标快照）并返回预览：`Migration plan <plan_id> · <from> → <to> · N action(s)` 及动作列表（超过 12 条折叠为 `… (+K)`）。
5. **应用迁移（Apply）**：
   - 点击 **Apply migration**。Core 执行 `apply_migration(root, plan_id)`：加锁 → 预迁移备份 → 逐项 apply → 后置检查 `post_check`。
   - 成功：对话框显示 `Migration applied · backup <backup_id>`、后置检查清单（`version`、`no-active-legacy`、`identity-v2`、`legacy-fitness-archived`、`kit-identity`、`gates-config`、`migration-record`）与最终结果；随后工程页自动刷新，“迁移 HEK”按钮消失。
   - 后置检查失败：Core 自动从本次备份回滚，对话框提示 `Post-check failed; changes were rolled back: <原因>`，项目保持 1.x 状态。
6. **回退（Rollback）**：
   - 迁移成功后对话框提供 **Rollback** 按钮，调用 Core `migration.rollback_migration(root, backup_id)` 从本次迁移备份恢复预迁移状态；回滚完成后工程页刷新，legacy 状态恢复，迁移按钮重新出现。
   - 备份位置：`<HEK_BACKUP_ROOT 或 ~/.hek-desktop/backups>/<repo-key>/<backup-id>/`（`manifest.json` + `files/`），与仓库分离。
7. **迁移后验证**：
   ```bash
   hek --version                 # 2.x
   hek check --path <repo>       # 应无 migration.required；identity v2、kit-files 等通过
   hek doctor --path <repo>      # 仅剩人工项（如 approval.yaml 未配置、版本漂移等）
   hek gates catalog --json      # 确认 gates 目录可用
   ```
   Desktop 工程详情页的 HEK 状态应显示当前版本，迁移按钮不再出现。

> 说明：Core API 同样暴露 `migration.preflight / migration.plan / migration.apply / migration.rollback`，但 `plan/apply/rollback` 标记为 Desktop-only（`channel: desktop`）。CLI 故意不提供迁移命令。

## 3. 人工确认项（Manual Confirmations）

`plan_migration` 在存在需要人工确认的内容时返回 `confirmation-required`，Desktop 向导逐项展示为复选框；只有全部勾选（把对应 `id` 作为 `confirmations` 传入）才会生成 `plan_id`。常见项：

| 人工项 ID 示例 | 触发条件 | 含义 / 迁移后动作 |
|---|---|---|
| `approval:<change_id>` | 活跃 OpenSpec change 使用 `approval.json` v1 | 旧审批记录会归档到 `.hek/state/migrations/archive/approvals/<change_id>/approval.json`，不会自动转换为 v2 审批；迁移后需在 Desktop 审批中心重新审批（design/coordinator scope） |
| `fitness-rule:<rule>` / `fitness-script:<name>` | `.hek/fitness/rules/*.md` 或脚本无法自动完全映射到内置门禁 | 已知规则映射为 `gates.yaml` 内置门禁或 `custom.<name>`；未映射项需人工复核 |
| `relayout` | 存在 `docs/methodology/` 或 `docs/fitness/`（pre-0.6 布局） | 原目录归档到 `.hek/state/migrations/archive/relayout/`，旧文档路径需按新文档结构引用 |
| `identity-*` | identity 不可读或 schema 版本不支持 | 需先手工修复 `.hek/project/identity.yaml`（v1 可自动升级 v2，v2 多 workspace 保持不动） |
| `agent-hooks-invalid` 等 | `.claude/settings.json` 等 Agent 配置无法合并 | 按提示修复 Agent 配置后重新规划 |

## 4. 转换规则（1.x → 2.x）

| 对象 | 1.x | 迁移后 2.x | 归档 / 说明 |
|---|---|---|---|
| 版本 | `.hek/VERSION` = `1.x` | 写入当前 `KIT_VERSION`（2.x） | 迁移记录 `.hek/state/migrations/<version>.json`（status/applied_at/plan_id/backup_id/receipt_path/post_checks） |
| identity | `schema_version: 1`（`workspace_id` 单值） | `schema_version: 2`，`workspaces: [{workspace_id, primary: true}]`；多仓按 `primary` 参数分别生成 `primary: true/false` | 已是 v2 的多 workspace identity 不会被改写；不可读/不支持版本进入人工项 |
| 活跃 change governance | `governance.json` `schema_version: 1` | 升级为 v2 workspace/legacy 结构 | 保留 change 目录与证据 |
| 活跃 change approval | `approval.json` v1（`schema_version: 1`） | **不自动转换**；归档原文件 | 归档至 `.hek/state/migrations/archive/approvals/<change_id>/approval.json`，迁移后需在 Desktop 重新审批 |
| Fitness 资产 | `.hek/fitness/rules/*.md`、`scripts/*`、`scripts/fitness.py`、`verification-ledger.md` | 映射到 `.hek/project/gates.yaml`：已知 checker/rule 按 `hek-core/assets/migrations/gates-v2.json` 映射到内置 gate id，其余生成 `custom.<name>`；写入 `.hek/fitness/README.md` 说明 | 旧执行器/规则归档到 `.hek/state/migrations/archive/fitness/`；可自动映射的参数（阈值等）写入配置，无法映射项进入人工确认 |
| pre-0.6 布局 | `docs/methodology/`、`docs/fitness/` | 移除并归档 | `.hek/state/migrations/archive/relayout/{methodology,fitness}/` |
| 旧 HEK v1 引用 | `CLAUDE.md`/`AGENTS.md`/`GEMINI.md`/context/policy 中的 `.hek/kit/**` 等旧路径 | 重写为 Core 资产/全局路径引用 | `migrate_references`（同步资产、工具与规则一致性） |
| Kit 资产 | 项目内 `.hek/kit/**`（旧 `kit_storage: project`） | 资产只驻留 Core 安装路径（`kit_storage: core`）；项目仅保留 `.hek/VERSION`、`.hek/state/kit-identity.json`、`.hek/state/onboarding.json` | 不复制 `.hek/kit/**` 进项目；`kit-identity` 指纹与 manifest 刷新 |
| Agent 集成 | 旧 Skills/命令/规则 | 注册 OpenSpec 原生 Skills（7 个 `openspec-*` + Claude `/opsx` 命令）、`openspec/schemas/harness-engineering/`、Claude Code PreToolUse/Stop hooks（`.claude/settings.json` 合并保留用户设置）、Agent MCP 配置（`.mcp.json` 等）；`engineering` Skill 由 HEK Core 通过 MCP（`hek://skill/engineering` / `hek_skill_read`）托管，不再写入项目或全局目录，遗留副本由升级/修复移除 | 见 `platform_skills.py`、`agent_hooks.py`、`agent_mcp.py`、`mcp/{resources,tools}.py` |
| 其它 | — | 建议 `.hek/.gitignore`（`migration.gitignore-suggested` warning）、刷新 onboarding/kit 状态 | 项目事实文件（`agent-policy.yaml`、`profile.yaml`、`approval.yaml`、`gates.yaml` 中用户自定义项、`ai.json`）不被静默覆盖 |

## 5. 备份、恢复与回滚

- **自动备份**：`apply_migration` 经 `apply_stored_plan` 在写入前对全部目标创建备份，返回 `backup_id`；备份存于仓库外 `<backup_root>/<repo_key>/<backup_id>/`，含 `manifest.json`（每个目标是否原本存在、sha256、操作、plan_id、创建时间）与 `files/` 内容。
- **失败自动回滚**：apply 中途失败由 apply 引擎回滚；写完后 `post_check` 失败时 `apply_migration` 自动 `restore_backup(root, backup_id)`，返回 `status: error`、`rolled_back: true`、`errors`，不写入迁移记录。
- **手动回滚**：迁移成功后在 Desktop 对话框点击 **Rollback**（或 Core `migration.rollback_migration(root, backup_id)`）。回滚按 manifest 恢复所有原文件/目录、删除迁移新建的目标、清理 apply receipt 与空目录；`.hek/VERSION` 回到 1.x，legacy 文件与 `docs/methodology` 恢复，`hek check` 重新提示 `migration.required`。
- **迁移后备份**：滚动保留最近 5 份（`keep=5`）；需要长期保留时在迁移后手动复制备份目录。

## 6. 常见失败与处理

| 现象 / 错误码 | 原因 | 处理 |
|---|---|---|
| 预检 `project.not-git-repo` / `project.root-missing` | 目标不是 Git 仓库根或目录不存在 | 在仓库根目录打开工程（含 `.git` 的根） |
| `kit.version-mismatch`（项目版本比 Core 新） | 禁止降级 | 升级 HEK Desktop/Core 到不低于项目版本 |
| `migration.preflight-failed: backup directory not writable` | 备份根不可写 | 修复 `~/.hek-desktop/backups` 权限或设置可写的 `HEK_BACKUP_ROOT` 后刷新预检 |
| `confirmation-required`（缺 confirmations） | 未勾选全部人工确认项 | 逐项核对并勾选后重新 “Confirm & Plan” |
| `migration.postcheck-failed`（rolled_back 提示） | 后置检查失败（如 `gates.yaml` 解析失败、identity 未升级、遗留 legacy 文件） | 项目已自动回滚到迁移前；按返回的检查项逐条修复（常见为手工修改过的 `gates.yaml` 或不可自动升级的 identity），重新预检→规划→应用 |
| 迁移后 `hek check` 仍报 `migration.required` / legacy files | 项目仍含未迁移旧格式（可能手动回滚过或只执行了部分步骤） | 重新运行 Desktop 迁移向导；不能用正常流程绕过（旧格式仅在迁移路径可读） |
| `migration.postcheck-failed` 后 `backup.not-found` | 回滚引用了已清理/保留期外的备份 | 使用迁移前 Git 提交或自行备份恢复；不要手工删除备份目录 |
| `node.missing` / `openspec.missing` warning | 缺少 Node ≥ 20.19 或 OpenSpec 1.12 | 安装后重试；不影响迁移写入本身，但会影响迁移后生命周期命令 |
| `identity-invalid` / `identity-upgrade` 人工项 | identity.yaml 无法解析或无法从 v1 升级 | 按提示修复 `.hek/project/identity.yaml`（参考 `identity.v2` schema），再重新规划 |
| Agent hooks invalid（`.claude/settings.json` 非合法 JSON） | 无法合并 governance hooks | 修复 JSON 后重试；迁移不会覆盖非法配置文件 |

## 7. 验证命令

```bash
# 版本与环境（确认使用 HEK v2，不是 legacy hek 1.0.0）
hek --version
hek environment

# 项目状态与确定性检查
hek project inspect --path <repo> --json
hek check --path <repo>
hek doctor --path <repo>

# 门禁目录（确认迁移后的 gates.yaml 可解析/执行）
hek gates catalog --group backend --stack java --json
hek gates run --stage review --tier fast --path <repo>
```

Desktop 验证：工程详情页 HEK 状态显示迁移后的 2.x 版本，“迁移 HEK”按钮消失；维护对话框（诊断）不再出现 `migration.required` / `legacy-formats` 阻断项。

## 8. 1.x 夹具演练记录（2026-12-27）

使用 `hek-core/tests/support.py::write_legacy_project` 构造 1.x 夹具（`version: 1.0.0`、identity v1、活跃 change `legacy-change` 含 v1 governance/approval、`.hek/fitness` 自定义规则 `my-custom.md` + 脚本 `extra.py`、pre-0.6 `docs/methodology/`），通过 Desktop `MigrationService`（同一 Core 引擎，与 Desktop 对话框同一调用序列）执行：

1. `needs_migration(root)` → `True`。
2. `preflight(root)` → `ok: True`，诊断：`warning legacy.relayout`。
3. `plan(root)`（无 confirmations）→ `status: confirmation-required`，人工项：`['approval:legacy-change', 'fitness-rule:my-custom', 'fitness-script:extra', 'relayout']`。
4. `plan(root, confirmations=全部人工项)` → `status: preview`，生成 `plan_id`，`1.0.0 → 2.x`，共 21 个动作。
5. `apply(root, plan_id)` → `status: ok`，生成 `backup_id`；后置检查全部通过：`version / no-active-legacy / identity-v2 / legacy-fitness-archived / kit-identity / gates-config / migration-record`；`.hek/VERSION` 为当前 `KIT_VERSION`，identity 为 v2，`gates.yaml` 含 `custom.my-custom`，旧 fitness/approval/methodology 均已归档到 `.hek/state/migrations/archive/...`，迁移记录存在，`needs_migration` 变为 `False`。
6. `rollback(root, backup_id)` → `status: ok`；`.hek/VERSION` 回到 `1.0.0`，legacy fitness 与 `docs/methodology` 恢复，`needs_migration` 重新为 `True`。
7. 回滚后 `check_project(root)` → `ok: False`，诊断包含 `migration.required`（旧格式被正常拒绝，需重新迁移）。

自动化覆盖：
- Core：`test_onboarding.py::test_migration_plan_apply_postcheck_rollback`、`test_migration_postcheck_failure_rolls_back`、`test_unmigrated_legacy_rejected`、`test_multi_repo_migration_and_non_primary_membership`。
- Desktop：`test_gui_offscreen.py::test_project_migration_dialog_confirm_plan_apply_and_rollback`、`test_project_migration_preflight_blocked_cancel_and_postcheck_failure`（预检、人工确认、预览、应用、回滚、预检阻断、取消、后置失败提示）。
