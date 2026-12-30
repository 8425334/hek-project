# 需求草稿：Gate 配置自服务与 Secrets 扫描基线默认

- 状态：需求草稿（已落盘，待后续立项开发；当前不改代码）
- 记录日期：2026-12-30
- 关联变更：`qml-ui-migration-s1`（归档时暴露的缺口）
- 关联文档：`docs/qml-ui-migration.zh.md`

## 1. 背景与问题

`qml-ui-migration-s1` 在 REVIEW/ARCHIVE 阶段暴露了两个相互关联的缺口：

1. **Gate 配置对 Agent 不可自服务**
   - `.hek/project/gates.yaml` 是受保护控制面，按治理规则只能由 Desktop GUI 进行 Plan → Confirm → Apply；Agent 不能直接编辑。
   - 当前 HEK MCP 工具集只提供 `hek_gates_run`（不含参数覆盖/preview/apply），没有 gate 配置的 plan/apply 或 Desktop 请求入口。
   - 结果是：Agent 发现某个 gate 需要项目级覆盖（本次为 `common.secrets-scan` 的 `changed_only: true` + `baseline: HEAD`）时，只能中断流程请用户手工在 Desktop 配置；本次临时通过 Core 事务 CLI `hek gates plan` / `hek gates apply` 落盘（plan_id `7171ac77c1b11a21fb8297a0f9805739f6727f43bdf23514454c272134e49c84`），但这不是可持续的 Agent 流程。
2. **`common.secrets-scan` 默认扫描全仓，历史夹具误报会阻塞新变更**
   - `hek-core/src/hek_core/engine/gates/builtins.py` 的 `common_secrets_scan` 在 `changed_only` 未开启时遍历全仓文本文件；仓库中未改动的历史测试夹具（`hek-core/tests/unit/test_*.py`）含密钥样式文本，会被判定为硬失败。
   - 即使本次变更的 52/75 个改动文件没有任何密钥命中，标准 profile 的 REVIEW 仍因历史文件失败而无法归档；需要手工给项目级 `gates.yaml` 增加 `common.secrets-scan.params.changed_only = true`、`baseline: HEAD`。
   - 新建/初始化项目默认 `gates.yaml` 为 `gates: {}`，没有针对上述场景的安全默认或可发现提示。

## 2. 需求目标

1. **Agent 可通过受确认的正式链路管理 gate 配置**
   - 在 HEK MCP 提供 gate 配置能力（或统一 Desktop 请求队列）：
     - `plan`：校验目标 gate override（含 schema 必填字段如 `enabled`），返回配置差异、config digest、高风险提示，不写文件；
     - `apply`：必须经用户在 HEK Desktop 明确确认后执行，沿用 Plan → Confirm → Apply → Receipt、快照绑定、备份和审计事件；
     - 拒绝/超时/未确认时配置保持不变；Agent 永远不能绕过确认直接写 `.hek/project/gates.yaml`。
   - 支持 `common.secrets-scan` 等内置 gate 的 `params` 覆盖（至少 `enabled`、`changed_only`、`baseline`），并在发现高影响修改（如关闭硬门禁）时要求显式高风险确认。
2. **Secrets 扫描的默认行为不因未改动历史文件阻塞新变更**
   - 为 `common.secrets-scan` 提供安全的基线语义：在 REVIEW/SYNC（或项目 preset 默认）下默认只扫描相对基线的改动文件，即 `changed_only: true`、`baseline: HEAD`；
   - 任何**被改动文件**中的密钥样式文本仍必须硬失败，不因开启 changed-only 而漏检；
   - 仍保留显式全仓扫描能力（例如 audit/deep 模式或 `changed_only: false` 参数）；
   - 初始化/预设生成的 `gates.yaml` 或 gate 状态展示中应体现该默认，避免用户/Agent 只知道失败而不知道可配置项。
3. **可验证、可审计**
   - plan 的校验错误（如 `missing required field 'enabled'`）返回结构化诊断与修复建议；
   - apply 写入 receipt/backup，并记录 `gates.updated` 事件；
   - 现有 `hek_gates_run` 报告中的 `effective_config_digest` 能反映覆盖后的配置。

## 3. 非目标

- 不允许 Agent 无需 Desktop 确认直接修改 `.hek/project/gates.yaml` 或任何受保护控制面。
- 不削弱 changed-only 模式对改动文件的扫描或隐藏/忽略真实密钥。
- 不自动放宽 REVIEW/SYNC 门禁或自动归档变更。
- 不需要在本需求中迁移 QML UI 或修改 Desktop 的 QML 迁移范围。

## 4. 验收标准

1. **误报不阻塞新变更**：存在未改动历史测试夹具含密钥样式文本的仓库中，一个只改动干净文件的 standard 变更在默认配置下通过 REVIEW/SYNC，无需人工添加项目级 `gates.yaml` override。
2. **不漏检**：同一仓库中，任一新改动文件包含密钥样式文本时，`common.secrets-scan` 仍硬失败并给出文件诊断。
3. **可显式全仓扫描**：配置 `changed_only: false` 或对应模式仍能扫描全仓并报告命中的文件。
4. **确认链路**：Agent 通过 MCP/Desktop 请求发起 gate 配置 plan 时得到 preview/diff/digest；在 Desktop 确认前不落盘；确认后产生 receipt/backup 并更新 `gates.yaml`，拒绝或超时不改变文件；高风险（如禁用硬门禁）需额外确认。
5. **校验与诊断**：缺少 `enabled`、未知 gate、非法 baseline、无效 YAML 等在 plan 阶段被阻断并返回结构化诊断。
6. **测试覆盖**：Core 单测覆盖 changed-only 命中/未命中/历史误报/非法 baseline，以及 gate plan/apply 的确认、回滚、备份、审计行为；Desktop/MCP 路径覆盖确认与拒绝场景。

## 5. 风险与待确认项

- **默认扫描范围取舍**：将 `changed_only: true` 设为默认会改变未改动历史文件的安全可见性；需在设计阶段确认全仓扫描的保留入口（audit/deep/定时检查）及文档提示，避免安全姿态下降。
- **基线语义**：`baseline: HEAD` 对已提交改动不生效（只比较工作区相对 HEAD）；需要确认已提交分支/CI 场景应如何指定 baseline 或由 gate runner 提供目标引用。
- **多仓/Workspace 层**：本次为单仓项目级 override；是否需要 workspace/global gate 配置的 Agent 确认链路需在设计阶段明确范围。
- **工作流 profile 选择**：立项时仍由用户在 HEK Desktop 选择（本需求草稿不预设 profile）。
