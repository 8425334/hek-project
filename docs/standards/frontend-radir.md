# 前端 / Desktop 规范：RADIR 内嵌于 SDD

RADIR（READ → ANALYZE → DECOMPOSE → IMPLEMENT → VERIFY）是 OpenSpec SDD 生命周期在前端/桌面实现中的方法步骤，不是独立流程。生命周期、工件与门禁仍由 OpenSpec + HEK 管理。

## 阶段映射

| RADIR 步骤 | SDD 阶段 | 产物 |
| --- | --- | --- |
| READ | EXPLORE / PROPOSE | 技术栈与路径文档、现有 UI/主题/文案约定 |
| ANALYZE | DESIGN（现状诊断） | 现有组件/状态/依赖与问题清单 |
| DECOMPOSE | DESIGN | 组件分解、状态/事件/数据流、契约与 `design.md` |
| IMPLEMENT | EXECUTE（Apply） | 按 `tasks.md` 实现，遵守 4 铁律 |
| VERIFY | REVIEW / SYNC | typecheck/build/i18n/可访问性/门禁证据 |

## READ（EXPLORE / PROPOSE）

- 检测技术栈：HEK Desktop 为 Python + PySide6/Qt（Material 3）；其他项目可能是 Vue/React。不要套用不存在的 JS 工具链。
- 读取：根 `CLAUDE.md`、`docs/desktop-v2-ui.md`、`docs/standards/README.md`、`theme/tokens.py`、`i18n.py`、现有组件与控制器、OpenSpec 工件。
- 确认目标路径所属层（`theme/` → `ui/` → `components/` → `pages/` → `windows/`）与已有交互模式。

## ANALYZE（DESIGN 现状诊断）

- 列出现有组件职责、信号/槽连接、状态归属、异步任务与生命周期（销毁后回调防护）。
- 识别硬编码文案、样式越界、服务直连、重复代码与响应式/字体缩放风险。
- 明确用户可见的加载 / 空 / 错误态与无障碍要求。

## DECOMPOSE（DESIGN 组件分解）

- 组件分解：页面只做组合（`Page` 子类），控制器/服务负责流程与数据，组件只发意图信号（`option_selected` 等），不导航、不直接调用服务。
- 状态/事件/数据流：说明状态持有者、信号契约、异步提交（`async_task.submit` + 单调序号 token）与失败回退。
- 设计系统：复用 `theme/` 令牌与 `ui/style.py` / `ui/widgets.py` 组件，不自造颜色/圆角/字号；缩放通过 `metrics` 与 QSS 统一处理。
- 文案：所有用户可见文本通过 i18n（English + 简体中文，`retranslate()`），不硬编码。
- 写入 `design.md` / `specs/**/*.md` / `tasks.md`；standard/strict 档完成 `requirement-reflection.json`。

## IMPLEMENT（Apply，4 铁律强制）

1. **分层铁律**：`theme/` → `ui/` → `components/` → `pages/` → `windows/`，禁止反向或跨层依赖；组件不得导入页面；服务层保持 Qt-free（惰性导入 `hek_core`）。
2. **页面铁律**：页面文件只定义 `Page` 子类，业务编排放在控制器/服务；组件不得导航。
3. **意图信号铁律**：组件只通过信号表达用户意图，不调用服务、不持有跨页面状态。
4. **文案与尺寸铁律**：无硬编码用户文案（中英文键对齐）；尺寸/字号/间距统一走 `metrics`/`QSS` 缩放与全局字体管理，不写死像素。

其他实现要求：
- 异步任务使用 `async_task.submit` + 单调序号防抖，销毁后回调必须安全。
- 不修改受保护/自动生成资产（如 `assets/markdown/vendor/**`）；新增依赖需同步 `pyproject.toml` 打包配置。

## VERIFY（REVIEW / SYNC）

- 确认 `tasks.md` 中所有任务已实现并勾选后再运行 review 门禁（实现未完成前不运行 review/sync 门禁）。
- 对目标项目运行其声明的 typecheck/build/test/lint；Vue/React 项目按项目脚本执行。
- HEK Desktop 仓库当前无桌面测试目录，验证以以下内容为准：
  - `python -m compileall` 修改文件与相关模块；
  - 离屏导入与 `MainWindow` 创建冒烟（`QT_QPA_PLATFORM=offscreen`）；
  - i18n 中英文键集合严格对齐（`_MESSAGES["en"]` 与 `_MESSAGES["zh-CN"]`）；
  - QSS 大括号平衡检查；样式相关修改做浅/暗主题离屏渲染核对；
  - 调用 `hek_project_check` / `hek_gates_run`（已初始化项目，standard/strict 的 review/sync 阶段 tier ≥ normal）；门禁报告绑定配置摘要与 `inputs_digest`（工件 + 受治理源码变化），若之后修改工件或源码需重跑门禁；
  - 写 review reflection 并通过 `hek_requirement_check_phase`；设计阶段产出需满足 `common.design-review` 结构门禁。
- 核心方法参考（Core 托管）：`references/frontend-architecture.md`、`references/design-review.md`、`references/debug-log-discipline.md`、`references/requirement-reflection.md`、`references/methodology-governance.md`。
- 修改 Desktop 后执行 `python scripts/bump_version.py --desktop`（仅动 Desktop 版本）。

## 禁止事项

- 不新增第二生命周期/状态文件；不硬编码文案；不绕过 gates 或 workflow profile。
- 不直接编辑 HEK 管理的 Agent 配置（`.mcp.json`、`.claude/settings.json`、Skill/schema 等）。
- 不依赖旧 `docs/methodology/` 或旧 `fe-engineering` 外部脚本。
