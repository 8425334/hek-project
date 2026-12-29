# 后端规范：RAMER 内嵌于 SDD

RAMER（READ → ANALYZE → MODEL → EXECUTE → REVIEW）是 OpenSpec SDD 生命周期在后端实现中的方法步骤，不是独立流程。生命周期、工件、任务进度与阶段门禁仍由 OpenSpec + HEK 管理。

## 阶段映射

| RAMER 步骤 | SDD 阶段 | 产物 |
| --- | --- | --- |
| READ | EXPLORE / PROPOSE | 上下文与路径文档阅读结论、范围与约束 |
| ANALYZE | DESIGN（分析部分） | 模块边界、依赖方向、CRUD/DDD/Hexagonal 判定、风险 |
| MODEL | DESIGN | `design.md`、`specs/**/*.md`、契约定义（先契约后实现） |
| EXECUTE | EXECUTE（Apply） | 按 `tasks.md` 顺序实现与单测，记录执行证据 |
| REVIEW | REVIEW / SYNC | 测试/构建/门禁报告、review reflection、sync 与归档证据 |

## READ（EXPLORE / PROPOSE）

- 读根 `CLAUDE.md`、`hek-core/CLAUDE.md`（或目标项目适用指令）、`docs/standards/README.md`、OpenSpec 现有工件与相关路径文档。
- 判断现有架构风格：layered / hexagonal-DDD / hybrid。HEK Core 的既有分层：`kernel`（纯域原语）→ `contracts` → `adapters` → `engine` → `api` / `cli`。
- 收集事实：现有符号、入口、诊断码、契约 schema、门禁与测试命令；不猜测命令或权限。

## ANALYZE（DESIGN 分析）

- 明确模块边界与所有权：谁拥有契约、谁实现、谁消费；跨层依赖只能指向内层。
- 识别不变量、事务边界（Plan → Confirm → Apply → Receipt）、失败与回滚路径、并发/幂等要求。
- 列出改动文件、兼容性影响（API envelope、schema、CLI 输出、MCP 工具）与风险。
- 若为 HEK Core / Desktop 变更，确认是否影响版本号规则（Core/Desktop 独立 2.0.X）。

## MODEL（DESIGN 契约优先）

- 抽象优先、契约先于实现：先定义/更新 `contracts/schemas/*.json`、诊断码（`contracts/diagnostics.yaml`）、请求/响应形状与接口边界，再写实现。
- 领域建模：聚合/值对象/端口适配器/领域服务；纯域逻辑放 `kernel/`，外部交互放 `adapters/`，编排放 `engine/`。
- 写入 OpenSpec 工件：`design.md`、`specs/**/*.md`、`tasks.md`；standard/strict 档在本阶段完成 `requirement-reflection.json`（reviewed_digest 绑定当前工件）。
- 设计需开发者确认后才能进入实现；契约变更需重新确认。

## EXECUTE（Apply）

- 严格按 `tasks.md` 执行，不维护第二份任务清单；修改前做范围漂移检查，不扩大范围。
- 所有核心写操作走 `Plan → Confirm → Apply → Receipt`，失败回滚、plan_id 快照绑定、操作锁。
- 补充/更新单元测试（`hek-core/tests/unit`），优先覆盖新增分支、错误路径与版本/契约约束。
- 代码约束：公共函数/类补 docstring（含门禁 `backend.python.documentation` 要求）；避免魔法值、调试 print、密钥硬编码、`shell=True` 与越界路径。

## REVIEW（Verify / Sync / Archive）

- 确认 `tasks.md` 中所有任务已实现并勾选后再运行 review 门禁（实现未完成前不运行 review/sync 门禁，保持 Verify 在 Apply 之后）。
- 运行目标项目声明的测试/构建命令；HEK 仓库运行 Core 测试与 `compileall`。
- 调用 `hek_project_check` 与 `hek_gates_run`（standard/strict 至少 `review`/`sync` 阶段、tier `normal` 及以上），修复报告中的失败项；门禁报告绑定配置摘要与 `inputs_digest`（工件 + 受治理源码变化），若之后修改工件或源码需重跑门禁。
- 写 review reflection（reviewed_digest 包含 gate report），通过 `hek_requirement_check_phase`；同步/归档前确认所有硬门禁通过（含 `common.design-review` 设计包结构门禁）。
- 核心方法参考（Core 托管）：`references/abstraction-first.md`、`references/ddd-modeling.md`、`references/design-review.md`、`references/debug-log-discipline.md`、`references/requirement-reflection.md`、`references/methodology-governance.md`。
- 修改 Core 后执行 `python scripts/bump_version.py --core`，并确保版本一致性测试通过。

## 禁止事项

- 不创建第二套状态机/任务图；不绕过 gates 或 workflow profile。
- 不手工编辑受保护控制面文件（`.hek/project/gates.yaml`、`governance.json`、`.openspec.yaml`、`.hek/state/**`）。
- 不把旧 `docs/methodology/`、旧 `fitness.py` 报告或 `hek 1.0.0` Node CLI 流程带入 HEK v2。
