# qml-migration-freeze Specification

## Purpose
定义 HEK Desktop QML 迁移期间的旧 UI 冻结规则、现有前端功能等价清单与可重复迁移基线，确保迁移期间无新增 QWidget 页面开发且后续阶段可逐项验收。

## Requirements

### Requirement: 旧 UI 冻结规则必须落地到仓库文档
仓库 MUST 在 `hek-desktop/CLAUDE.md` 与 `docs/desktop-v2-ui.md` 中明确记录迁移期旧 UI 冻结规则，包括：禁止新增 QWidget 页面/对话框/组件、禁止扩展 `ui/style.py` QSS 规则、旧 UI 仅接受阻断性缺陷/安全修复且需标注「旧 UI 冻结期例外」、新 UI 需求只写 QML、迁移完成前不删除旧 UI 源码。

#### Scenario: 开发者查阅冻结规则
- **WHEN** 开发者在 `hek-desktop` 目录查看 `CLAUDE.md` 或查阅 `docs/desktop-v2-ui.md`
- **THEN** 文档中可直接找到旧 UI 冻结范围、唯一允许的例外类型、QML 唯一框架约束与暂不删除旧 UI 源码的说明

#### Scenario: 冻结规则不引入业务代码改动
- **WHEN** S0 任务完成并检查本阶段改动范围
- **THEN** `git status --short` 中由本阶段新增/修改的文件仅为文档（`hek-desktop/CLAUDE.md`、`docs/desktop-v2-ui.md`、`docs/qml-ui-migration.zh.md`、`docs/qml-migration-parity.zh.md`、`docs/qml-migration-baseline.zh.md`），工作区原有非文档改动保持原样

### Requirement: 必须提供现有 UI 功能等价清单
仓库 MUST 提供 `docs/qml-migration-parity.zh.md`，按现有 QWidget UI 的实际文件盘点页面、对话框、组件、控制器、主题与 i18n，并为每项列出迁移目标阶段、入口、按钮动作、快捷键、空/错/加载态、主题、语言、字号缩放、窗口几何、单实例参数、原生文件框与 WebEngine 阅读器等需要逐项核对的等价项；清单中每项 MUST 可勾选以作为后续 S2–S9 验收依据。

#### Scenario: 清单覆盖现有 UI 面
- **WHEN** 依据 `hek-desktop/src/hek_desktop/{windows,pages,components,theme,ui}` 与 `i18n.py` 盘点现有 UI 文件
- **THEN** `docs/qml-migration-parity.zh.md` 至少覆盖 `windows/main_window.py`、`pages/workspace_chat_page.py` 及其控制器、`components/lifecycle/{agent_dock,conversation_list,new_conversation_dialog}.py`、`components/markdown_reader.py`、`components/session_workspace.py`、`components/desktop_requests/*`、`components/gates/*`、`components/settings/*`、`components/skills/*`、`components/onboarding/*`、`components/{confirm_dialog,output_log,window_title_bar}.py`、`theme/manager.py`、`theme/font_manager.py`、`i18n.py`

#### Scenario: 等价项可跟踪且不形成第二套任务清单
- **WHEN** 后续阶段完成某个页面/对话框的 QML 迁移
- **THEN** 可在 parity 清单对应行勾选核对结果，而阶段/任务顺序仍以 `docs/qml-ui-migration.zh.md` 为唯一任务清单

### Requirement: 必须记录可重复的迁移基线
仓库 MUST 提供 `docs/qml-migration-baseline.zh.md`，记录当前 Desktop 实际版本、运行环境（Python/PySide6/平台）、窗口默认/最小尺寸与阴影边距、相关 QSettings 键、现有 UI 静态规模、基线测量方法/命令与已采集结果，并显式记录迁移文档中 `2.0.210` 与实际工作区版本（如 `2.0.211` 且含未提交改动）的差异及处理口径；在运行中的 Desktop 占用单实例锁而无法实测的交互性能项 MUST 标明状态与可重复的复测步骤，不得伪造数值。

#### Scenario: 基线记录可复现
- **WHEN** 审阅者按 `docs/qml-migration-baseline.zh.md` 中列出的命令重新采集静态指标
- **THEN** 可在同一环境下得到与记录一致的版本、尺寸/键列表或文件规模数据，且文档注明采集时间与工作区 git 状态

#### Scenario: 基线差异透明
- **WHEN** 文档记录的版本/工作区状态与 `docs/qml-ui-migration.zh.md` 的 `2.0.210` 基线描述不一致
- **THEN** 基线文档明确说明差异来源（工作区已有未提交非 QML 改动）与后续对比采用的口径，且本轮不修改、不回退这些已有改动
