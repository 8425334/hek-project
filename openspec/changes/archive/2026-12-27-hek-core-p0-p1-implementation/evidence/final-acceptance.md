# Final acceptance evidence — 2.0.48

- 日期：2026-12-27
- 平台：Windows 10 · Python 3.11.8
- 版本：core/kit `2.0.48` · desktop `2.0.48` · api_schema_version `1`
- source_fingerprint：`a050593c4e5564367e0c5b17e3d5eb093caf2407c947514e3acd81a4b894ab71`
- 外部前置：Node.js 24.24.0 · OpenSpec 1.12.0（`@fission-ai/openspec@1.12.0`）· Git

## 1. OpenSpec 校验

| 变更 | 命令 | 结果 |
|---|---|---|
| `hek-core-p0-p1-implementation` | `openspec validate hek-core-p0-p1-implementation --type change --strict --no-interactive` | valid |
| `unify-workspace-scope-overview` | `openspec validate unify-workspace-scope-overview --type change --strict --no-interactive` | valid |

## 2. 测试套件

| 套件 | 命令 | 结果 |
|---|---|---|
| Core 全量 | `python -m unittest discover -s hek-core/tests -t hek-core` | **190 tests OK**（416.373s，exit 0） |
| Desktop 全量（offscreen） | `(cd hek-desktop && python -m unittest tests.test_gui_offscreen)` | **115 tests OK**（79.118s） |
| 真实 OpenSpec 集成 | `(cd hek-core && python -m unittest tests.unit.test_openspec_integration)` | 1 test OK（create/validate/duplicate/empty-change 阻断） |
| 安全定向 | `test_paths / test_runtime_security / test_approval / test_gitops / test_agent_hooks / test_federation` | 22 + 25 tests OK |

## 3. CLI / API / MCP 冒烟

CLI（`hek ... --json` 输出经 `api-envelope.v1` 校验）：

| 命令 | status | operation | exit_code |
|---|---|---|---|
| `hek --version --json` | ok | app.version | 0 |
| `hek environment --json` | ok | environment.probe | 0 |
| `hek gates catalog --json` | ok | gates.catalog | 0 |
| `hek gates explain common.sdd-quality --json` | ok | gates.explain | 0 |
| `hek gates detect --path . --json` | ok | gates.detect | 0 |
| `hek project list --json` | ok | project.list | 0 |
| `hek project inspect --path . --json` | blocked（hek-project 本身不是 git repo，fail-closed 预期） | project.inspect | 2 |

JSON-RPC stdio（`hek api --stdio`）：`app.handshake` / `app.capabilities` / `gates.catalog` 均返回 `status=ok` envelope。  
MCP stdio（`hek mcp`）：`initialize` → server `hek 2.0.48`，`tools/list` 46 个工具，`resources/list` 2 个资源。

## 4. 迁移与回滚演练（1.x 夹具）

夹具：`write_legacy_project(version=1.0.0, fitness_rules={'custom-rule.md': ...}, relayout=True)`，经 Desktop `MigrationService`（与 `MigrationDialog` 相同 Core 调用序列）：

1. `preflight` → `ok: True`
2. 无确认 `plan` → `confirmation-required`，人工项 `approval:legacy-change` / `fitness-rule:custom-rule` / `relayout`
3. 全部确认 `plan` → `preview`（20 个动作）
4. `apply` → `ok`，后置检查全通过，`.hek/VERSION` = `2.0.48`
5. `rollback(backup_id)` → `ok`，`.hek/VERSION` 回到 `1.0.0`
6. 回滚后 `check_project` → blocked，诊断含 `migration.required`；`needs_migration` 重新为 `True`

## 5. 打包与发行冒烟

- `python scripts/build_release.py --single-file`（2.0.48）：生成
  - `dist/hek_core-2.0.48-py3-none-any.whl`
  - `dist/hek_desktop-2.0.48-py3-none-any.whl`
  - `dist/single/hek.exe`
  - `dist/release-manifest.json`、`dist/SHA256SUMS`
- 自动校验：Core wheel 与 single-file 的 `app.version` / `gates.catalog` envelope 均 `ok`，门禁数 76，`source_fingerprint` 一致。
- 威胁模型：`docs/threat-model.md`；迁移手册：`docs/migration-manual.zh.md`。

## 6. 结论与归档

- `hek-core-p0-p1-implementation` 46/46 任务完成；P0/P1 验收标准、测试、CLI/API/MCP 冒烟、迁移回滚演练与打包冒烟均通过。
- 仓库 `hek-project` 本身不是 HEK 接管项目（无 `.hek/` sidecar 与 approval.yaml），因此变更生命周期按仓库约定由 OpenSpec 收口：`openspec doctor` healthy，`openspec archive --yes` 依次归档 `unify-workspace-scope-overview` → `2026-12-27-unify-workspace-scope-overview`（+5 requirements）与 `hek-core-p0-p1-implementation` → `2026-12-27-hek-core-p0-p1-implementation`（+19 requirements），主 specs 已同步到 `openspec/specs/`，当前无活跃 change。
