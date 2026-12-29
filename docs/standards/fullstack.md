# Fullstack 规范：契约先行的 SDD

同时涉及后端与前端/Desktop 的变更仍只有一套 OpenSpec SDD 生命周期，RAMER（后端）与 RADIR（前端/Desktop）在同一次变更内协同：

## 阶段映射

| SDD 阶段 | 后端（RAMER） | 前端/Desktop（RADIR） |
| --- | --- | --- |
| EXPLORE / PROPOSE | READ 上下文与架构事实 | READ 技术栈与现有 UI 约定 |
| DESIGN | ANALYZE + MODEL：契约、错误码、权限、数据边界 | ANALYZE + DECOMPOSE：组件分解、状态/数据流、接口消费 |
| EXECUTE | 按 `tasks.md` 实现后端任务 | 按 `tasks.md` 实现前端/Desktop 任务 |
| REVIEW / SYNC | 后端测试 + `hek_gates_run` | 前端验证 + `hek_gates_run`，双端契约对齐 |

## 强制要求

- 共享契约（API 端点/字段/枚举/错误结构/权限）在 DESIGN 阶段一次定义并写入 `design.md` / `specs/**/*.md`，两端都以此为准；契约变更需重新确认。
- 工作拆分为 `tasks.md` 中的依赖顺序任务，可并行时仅拆分互不重叠写范围的任务；否则顺序执行并记录原因。
- REVIEW 前校验：字段对齐、枚举一致、错误/权限一致、路由同步、双端项目门禁与 `hek_project_check` / `hek_gates_run` 通过。
- 仅修改 Core 时 bump `--core`，仅修改 Desktop 时 bump `--desktop`，两者都改时分别按所属包递增（不要强行同版本）。
