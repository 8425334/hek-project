## 1. 描述符单一数据源与运行时归一化

- [x] 1.1 扩展 `hek-core/src/hek_core/adapters/agents/registry.py`：为五个稳定 Agent（claude/codex/opencode/cursor/gemini）补齐描述符字段（`managed`、root entry 模板映射、skill/command 路径、MCP 配置适配器类型与路径、hooks 能力与设置路径、launch argv 配方、probe 命令）；`workbuddy`/`trae-work` 保留别名解析但 `managed=false`；提供描述符序列化辅助供 API/Desktop 使用。验收：字段齐全、别名解析兼容、未管理 Agent 标记正确。验证：`python -m unittest discover -s hek-core/tests -t hek-core -k "adapters" -v`

- [x] 1.2 扩展 `hek-core/src/hek_core/api/server.py` 的 `environment.agents` 返回描述符/能力/launch（保留旧字段与含义）；更新 `hek-core/tests/unit/test_api.py`、`test_adapters.py` 断言新旧字段。验证：`python -m unittest discover -s hek-core/tests -t hek-core -k "api or adapters" -v`

- [x] 1.3 归一化 Desktop 运行时 Agent 表：`services/agent_cli.py`（`agent_argv`/`agent_label`）、`services/environment_service.py`（`OPTIONAL_AGENT_TOOLS` 从描述符派生）、`services/onboarding_service.py`、`components/onboarding/wizard.py`、`pages/agent_session_controller.py` 改为消费 Core 描述符/`environment.agents`（懒加载 `hek_core` 或缓存 API，未知 id 安全 fallback）；`components/tool_icons.py` 仅保留 id→图标映射并加 fallback；补充离屏测试断言不再存在重复 Agent 字面表且 launch 配方与旧行为等价（cursor 桌面模式、opencode `run`、其他 prompt）。验证：`cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "agent or environment or onboarding or wizard" -v`

## 2. Core 统一归一化引擎与漂移模型

- [x] 2.1 新增 `hek-core/src/hek_core/engine/agent_management/`（`model.py`、`adapters/`、`service.py`）：实现目标 Agent 集合解析（显式列表/证据检测：记录的受支持 agent ∪ 有证据的受支持 agent；`agent.unsupported` 对未管理/未知 fail-closed）、能力矩阵、证据收集与只读漂移检测（root entry、platform Skills/Claude commands、OpenSpec schemas、MCP、hooks 按能力矩阵仅 native、legacy engineering Skill、无效配置 manual finding；共享 `AGENTS.md` 去重；无 HEK 标记 root entry 保留；无证据不建配置）与确定性 `fingerprint`（排序输入 + findings + `KIT_VERSION` + 期望资产摘要）；不写文件/不产生请求/事件。验收：多 Agent 去重、能力矩阵、保留策略、fingerprint 确定性。验证：`python -m unittest discover -s hek-core/tests -t hek-core -k "agent_normalize or agent_management" -v`

- [x] 2.2 实现归一化 Action 生成与 plan/apply 封装（`plan.py`）：把漂移 findings 映射为 `kernel.operation.Action`（create/sync/remove，路径经 `normalize_posix`/`ensure_within`/`ensure_safe_target`），复用现有合并器（MCP JSON/TOML、Claude hooks、Skills/schema、root entry 模板与标记）；`plan(root, agents=None, expected_fingerprint=None)` 重新检测并在 fingerprint 不匹配时返回 `agent.drift-changed`，通过 `save_plan(operation="agent.normalize")` 保存快照绑定计划；`apply(root, plan_id, confirm=True)` 经 `apply_stored_plan`（锁/备份/回滚/回执）并在成功时发出 `agent.normalized` 事件（plan_id/receipt_id/agents/fingerprint）；补写失败回滚、过期 plan、无漂移 no-op、诊断码测试与 `contracts/diagnostics.yaml`（`agent.drift-changed`、`agent.normalize-failed`、`agent.unsupported`）。验证：`python -m unittest discover -s hek-core/tests -t hek-core -k "agent_normalize or contracts" -v`

- [x] 2.3 新增 API：`agent.status`（`path`、可选 `agents`，只读返回漂移模型与能力摘要）、`agent.normalize.plan`、`agent.normalize.apply`（均 `_require_desktop`，apply 要求 `plan_id` + `confirm=true`）；补充 `test_api.py` 覆盖非 Desktop 通道拒绝、只读性、plan/apply 成功、漂移变化 `agent.drift-changed`、无写入。验证：`python -m unittest discover -s hek-core/tests -t hek-core -k "api" -v`

## 3. 安装/维护流程接入统一管线

- [x] 3.1 先建立等价性矩阵测试（R4）：记录当前 `onboarding.build_plan`、`repair.diagnose`、migration 对五个稳定 Agent 的 Agent 相关 action/finding id/code/target/reason 与 plan 输出结构（含无标记 root entry、无效 MCP/hooks JSON、遗留 Skill 清理、共享 root entry），作为改造前后对比基线。验证：`python -m unittest discover -s hek-core/tests -t hek-core -k "onboarding or repair or upgrade or migration or agent_mcp or agent_hooks" -v`

- [x] 3.2 改造 `engine/onboarding/service.py::build_plan`、`engine/repair/service.py::diagnose`、`engine/migration/service.py::build_migration_plan` 改为调用统一归一化引擎计算 Agent 期望文件与 findings/actions，删除重复拼装逻辑；保留 `agent_mcp.py`/`agent_hooks.py`/`platform_skills.py`/`_root_entry_file`/`_root_entry_template` 等公开 helper 的薄导出兼容；保持既有 plan/finding/behavior 与等价矩阵一致并跑全量相关回归。验证：`python -m unittest discover -s hek-core/tests -t hek-core -k "onboarding or repair or upgrade or migration or agent_mcp or agent_hooks or adapters" -v`

- [x] 3.3 更新 `engine/onboarding/service.py::check_installation` / handoff 与 `repair` 文案以引用统一引擎的漂移/能力结果（不改变既有 check 项名称与通过条件；非 Claude hooks unsupported 不产生失败项）。验证：`python -m unittest discover -s hek-core/tests -t hek-core -k "onboarding or upgrade or agent_state" -v`

## 4. MCP 编排器自动发现与请求生成

- [x] 4.1 扩展 `hek-core/src/hek_core/engine/desktop_requests.py`：`OPERATIONS` 增加 `agent.normalize`；实现严格参数校验（`agents` 仅五个稳定 id、`fingerprint` sha256 格式、`findings` 最多 50 条且每项 `{agent, category, code, status, target}` 长度受限、无文件内容）；保持项目级非会话绑定（`end_desktop_session` 不取消）；`decide_request` 对 approved 校验并记录 `{plan_id, receipt_id, agents}` 摘要；提供按项目/fingerprint 查询 pending 与任意状态请求的辅助函数；补充 `test_desktop_requests.py` 覆盖参数越界/非法 agent、状态机、去重查询。验证：`python -m unittest discover -s hek-core/tests -t hek-core -k "desktop_requests" -v`

- [x] 4.2 在 `hek-core/src/hek_core/mcp/server.py` 实现惰性编排器（可放独立模块供测试）：`initialize` 与 `tools/call` 完成后从参数 `path`/`project_root`/`repo` 或 cwd 推断候选根；跳过非目录；仅对已安装（`.hek/VERSION` 存在）且非 legacy（`migration.required`/relayout 不触发）项目检测；per-process per-root 节流默认 300s（可注入 clock/interval），对 `hek_project_check`/`hek_onboarding_check`/`hek_repair_diagnose`/`hek_upgrade_apply`/`hek_repair_apply`/`hek_agent_status` 强制检测；存在 repairable findings 且队列中无同 fingerprint 任意状态请求时，若存在不同 fingerprint 的 pending `agent.normalize` 则先取消（actor `mcp-orchestrator`）再以 `requester="mcp-orchestrator"` 创建请求；同 fingerprint 终态（rejected/cancelled/failed/approved）不重复创建；所有异常 fail-open 且不影响协议/工具响应；不写项目文件。验证：`python -m unittest discover -s hek-core/tests -t hek-core -k "mcp" -v`

- [x] 4.3 在 `hek-core/src/hek_core/mcp/tools.py` 注册只读工具 `hek_agent_status`（`path` 必填，可选 `agents`；返回漂移模型、能力摘要、相关 pending `agent.normalize` 请求摘要），确认不暴露任何归一化写工具；更新 `mcp/server.py` instructions 说明 Agent 不得直接编辑受 HEK 管理的 Agent 配置文件、漂移由 MCP 上报并由 Desktop 确认、可用 `hek_agent_status` 查看；更新 `test_mcp.py` 覆盖工具 schema/只读/编排触发（initialize、节流、强制工具、去重/取代/终态抑制、fail-open）。验证：`python -m unittest discover -s hek-core/tests -t hek-core -k "mcp" -v`

## 5. Desktop 确认执行与请求流

- [x] 5.1 扩展 `hek-desktop/src/hek_desktop/services/desktop_request_service.py`：新增 `agent.normalize` 分支，`decide/execute` 通过 Core `agent.normalize.plan`（透传请求 fingerprint 作为 `expected_fingerprint`）与 `agent.normalize.apply(confirm=true)` 执行事务，成功 `decide_request(approved, result={plan_id, receipt_id, agents})`，漂移变化/失败 `decide_request(failed, error=...)` 且不写文件；补充服务层测试（可 mock Core 返回）。验证：`cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "desktop_request or agent_normalize" -v`

- [x] 5.2 扩展 `components/desktop_requests/dialog.py` 与 `pages/request_flow.py`：识别并展示 `agent.normalize` 请求（按 Agent 分组 findings 类别/目标/级别与动作摘要，不显示原始文件内容），Confirm 触发异步执行（序号令牌/进度/取消），失败显示诊断（含 `agent.drift-changed` 提示），成功刷新 scope；中英文 i18n 与 `retranslate()` 补齐；补充离屏测试覆盖展示、确认路径、漂移变化失败刷新、拒绝/取消。验证：`cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "request or agent" -v`

## 6. 指引、文档与回归收尾

- [x] 6.1 新增 `hek-core/assets/engineering/references/agent-normalization.md` 并更新 `SKILL.md` 路由、`engine/onboarding/engineering_skill.py` 的 `SKILL_REQUIRED_FILES`、`manifest.yaml`；更新 `assets/guides/agent-onboarding.md.tmpl`、`assets/templates/root/*.md.tmpl`、`mcp/server.py` instructions、`onboarding.handoff` 提示与 `engine/hooks.py` 阻断提示：Agent 不得直接修改受管理 Agent 配置、漂移由 MCP 自动上报、可用 `hek_agent_status` 查看、等待 Desktop 确认；补充 `test_agent_state.py`/`test_mcp.py` 断言。验证：`python -m unittest discover -s hek-core/tests -t hek-core -k "engineering or agent_state or mcp" -v`

- [x] 6.2 更新 `README.md`（Agent 归一化管线、MCP 编排请求、`agent.*` API/`hek_agent_status`、`agent.normalized` 事件）、`docs/refactor-baseline.zh.md`（对应 Agent/适配器章节）、`docs/desktop-v2-ui.md`（请求对话框 `agent.normalize` 展示与规则）；人工核对文档与代码路径一致。验证：人工检查

- [x] 6.3 运行 Core 全量测试 `python -m unittest discover -s hek-core/tests -t hek-core -v`、Desktop 全量离屏测试 `cd hek-desktop && python -m unittest tests.test_gui_offscreen -v`、`openspec validate add-agent-normalization-pipeline --strict --no-interactive`；修复所有回归后按规则执行 `python scripts/bump_version.py --core` 与 `python scripts/bump_version.py --desktop`，并运行 `python -m unittest discover -s hek-core/tests -t hek-core -k versioning -v`。验证：上述命令全部通过
