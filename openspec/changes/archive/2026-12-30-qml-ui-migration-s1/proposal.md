## Why

HEK Desktop 当前 UI 全部由 QWidget/QSS 构建，已决定迁移到单一 QML（Qt Quick / QML + PySide6）+ Material 3 框架（见 `docs/qml-ui-migration.zh.md`）。迁移文档要求按 `S0 → S1 → … → S10` 逐阶段验收，但 S0（冻结旧 UI、功能等价清单、基线）与 S1（QML 基础设施、主题门面、桥接骨架、开发预览器、lint/测试/截图基线）尚未开始；在缺少冻结规则、可重复基线与 `Hek.Theme`/`Hek.Controls` 门面的情况下直接开发后续页面会造成 QWidget/QML 混用、主题硬编码和无法对照的性能回归。

本变更以 `docs/qml-ui-migration.zh.md` 为唯一任务清单，先补齐 S0 冻结与基线前置，再交付 S1 的 QML 基础设施与主题/桥接骨架，为 S2+ 页面迁移建立可验证的地基。

## What Changes

- **S0 冻结与基线（仅文档，无业务代码改动）**：
  - 在 `hek-desktop/CLAUDE.md` 与 `docs/desktop-v2-ui.md` 登记旧 UI 冻结规则（禁止新增 QWidget 页面/对话框/组件、禁止扩展 `ui/style.py` QSS、旧 UI 仅接受阻断性/安全例外修复；新 UI 只写 QML）。
  - 新增功能等价清单 `docs/qml-migration-parity.zh.md`：盘点现有 QWidget 页面/对话框/组件/控制器/主题/i18n 的入口、按钮动作、快捷键、空/错/加载态、主题、语言、字号缩放、窗口几何、单实例参数、原生文件框、WebEngine 阅读器。
  - 新增可重复的基线记录 `docs/qml-migration-baseline.zh.md`：记录当前 Desktop 实际版本/环境/窗口默认与最小尺寸/QSettings 键/静态资源规模与可重复测量方法，并显式说明工作区已有未提交非 QML 改动导致与文档基线版本 `2.0.210` 的差异。
  - 在迁移文档中勾选 S0 项并记录冻结检查结果（工作区已有非 QML 未提交改动保留不动、不混入迁移改动）。
- **S1 QML 基础设施（不改 hek-core、不改 services 业务逻辑）**：
  - 新建 `hek-desktop/src/hek_desktop/qml_bridge/`：`design_themes.py`（`DesignThemeRegistry` 仅注册 `m3`）、`theme_bridge.py`（`ThemeBridge` 暴露 `mode`/`designTheme`/`availableDesignThemes`/`palette`/`typography`/`shape`/`elevation`/`motion`/`scale`，`applyMode` 实时切换亮/暗，`design_theme` QSettings 键默认 `m3`、非法值归一化、未注册主题拒绝并保持/回退 `m3`）、`i18n_bridge.py`（`I18nBridge` 暴露 `language`/`revision`/`t`，复用 `i18n.py` 唯一翻译源）、`font_bridge.py`（`FontBridge` 暴露 `family`/`scale` 等并复用 `theme/font_manager.py`）、`app_bridge.py`（`AppBridge` 最小窗口信息/退出能力）、`app_context.py`（engine 创建、`Hek.Bridge` 单例注册、import path、QML 字体注册）。
  - 将 `theme` 包对 `PySide6.QtWidgets` 的顶层依赖改为惰性/仅旧控件运行路径使用（`theme/font_manager.py`、`theme/fonts.py`），使 `qml_bridge` 与 `qml_preview` 在 `QGuiApplication` 下不加载 QtWidgets 即可复用 token 与字体解析。
  - 新建 `hek-desktop/src/hek_desktop/qml/`：
    - `Hek/Theme/`：`Theme.qml`（`pragma Singleton` 门面，只暴露语义 token/模式/字体缩放）、`Tr.qml`（helper singleton，`Tr.t(key, args)` 读取 `I18n.revision` 自动重绑）、`qmldir`。
    - `Hek/Controls/` 与 `Hek/Controls/m3/`：M3 实现的最小控件 `Button`、`IconButton`、`TextField`、`Card`、`Chip`、`Progress`、`ToolTip`，页面只依赖 `Hek.Controls` 门面；`QtQuick.Controls.Material` 附加属性只允许出现在 `Hek/Controls/m3/`。
    - `pages/preview/` 与 `preview/PreviewWindow.qml`：开发预览页面，演示亮/暗实时切换、语言切换、`design_theme` 读取/拒绝未注册主题及 7 个基础控件；全部用户可见文案通过 `Tr.t`（新增 i18n key，禁止硬编码）。
  - 新建 `hek-desktop/src/hek_desktop/qml_preview.py`：`python -m hek_desktop.qml_preview --mock` 可运行，支持 `--mock`（mock 数据）与 `--real`（真实桥接/常量数据）两种注入；仅开发预览、不是正式入口、不发布。
  - 新建 `hek-desktop/tests/`（Python `unittest`）：bridge/registry 单测（默认值、持久化、亮暗切换、非法/未注册主题归一化/拒绝、palette 与 tokens 对齐、I18n revision、FontBridge）、QML 单框架门禁静态检查测试；`pyside6-qmllint src/hek_desktop/qml` 通过。
  - 新建 `hek-desktop/src/hek_desktop/tools/qml_screenshots.py` 生成亮/暗 × 中/英组件与主题截图基线（离屏/软件后端可用），新建 `hek-desktop/src/hek_desktop/tools/qml_gate_checks.py` 实现单框架门禁扫描（禁止新代码 import `PySide6.QtWidgets`、禁止 `Hek/Controls/m3` 之外 import `QtQuick.Controls.Material`、禁止 QML 页面硬编码颜色/用户文案）。
  - 在 `docs/desktop-v2-ui.md` 登记 S1.5 单框架门禁规则（供后续 CI/审查使用）。
  - 更新 `docs/qml-ui-migration.zh.md` 勾选 S0/S1 对应项并记录验收结果。

## Capabilities

### New Capabilities

- `qml-migration-freeze`: S0 旧 UI 冻结规则、功能等价清单（parity checklist）与可重复基线记录。
- `qml-ui-foundation`: S1 QML 桥接/主题门面/M3 控件门面/开发预览器/lint、单测与截图基线、单框架门禁规则。

### Modified Capabilities

<!-- 无既有 spec 能力的行为变更；本变更只新增上述两个能力。 -->

## Impact

- 影响项目：仅 `hek-project`（单仓）；`hek-core`、`services/` 业务逻辑与 Core 契约不变。
- 影响模块：`hek-desktop/src/hek_desktop/{qml/,qml_bridge/,qml_preview.py,tools/,theme/font_manager.py,theme/fonts.py,i18n.py}`；`hek-desktop/tests/`（新建）；`hek-desktop/CLAUDE.md`、`docs/desktop-v2-ui.md`、`docs/qml-ui-migration.zh.md`、新增 `docs/qml-migration-parity.zh.md`、`docs/qml-migration-baseline.zh.md`。
- 依赖：继续使用现有 PySide6（QtQuick/QtQuick.Controls/QtQuick.Layouts/QtQuick.Controls.Material），不引入新运行时依赖、不引入 Node/Rust/C++ 构建、不引入第三方 QML 控件库。
- 兼容与风险：工作区已有未提交的非 QML 代码改动（含 `i18n.py`、`hek-desktop/pyproject.toml`、`hek-desktop/src/hek_desktop/__init__.py` 等），本轮保留不动、不混入迁移提交；若 S1 必须追加到这些脏文件或执行 Desktop 版本 bump，需在 design 确认项 C2 中明确授权方式，否则停止执行前请用户先提交/暂存现有改动。
- 旧 UI：不删除、不改行为；`app.py` 在 S1 仍使用旧 QWidget 入口，`qml_preview.py` 是独立开发入口。
