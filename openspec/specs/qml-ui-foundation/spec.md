# qml-ui-foundation Specification

## Purpose
定义 HEK Desktop QML 迁移的基础层：仅注册 Material 3 的桥接与主题契约、i18n/字体单一来源、Hek.Theme/Hek.Controls 门面与最小控件、开发预览器及验证/门禁基线。

## Requirements

### Requirement: QML 桥接包与设计主题注册表
`hek-desktop/src/hek_desktop/qml_bridge/` MUST 提供 `DesignThemeRegistry`（仅注册 `m3`，注册项含 `id`、`label_key`、`tokens`、`qml_module`）、`ThemeBridge`、`I18nBridge`、`FontBridge`、`AppBridge` 与 `app_context` 注册入口；`qml_bridge` 新代码 MUST NOT 直接 import `PySide6.QtWidgets`，且导入 `qml_bridge` 与创建 `QGuiApplication` 预览时 MUST NOT 通过 `theme/` 包传递加载 `PySide6.QtWidgets`。

#### Scenario: 仅 m3 已注册
- **WHEN** 应用/预览启动并构建默认 `DesignThemeRegistry`
- **THEN** `availableDesignThemes` 只包含 `m3` 一项，包含其 `id`、`label_key`、`qml_module`，且 `ThemeBridge.designTheme == "m3"`

#### Scenario: 导入桥接不依赖 QtWidgets
- **WHEN** 在无 QWidget 的新进程中执行 `python -c "import sys; import hek_desktop.qml_bridge; print('PySide6.QtWidgets' in sys.modules)"`
- **THEN** 输出 `False`，且 `qml_bridge` 源码中没有 `PySide6.QtWidgets` 导入

### Requirement: ThemeBridge 主题状态与 QSettings 契约
`ThemeBridge` MUST 暴露 `mode`、`designTheme`、`availableDesignThemes`、`palette`、`typography`、`shape`、`elevation`、`motion`、`scale` 属性并提供 `applyMode(mode)`；`mode` 对应 QSettings 键 `theme`（仅 `light`/`dark`，非法值归一化为 `light`），`designTheme` 对应 QSettings 键 `design_theme`（默认 `m3`，非法值归一化为 `m3`）；`setDesignTheme(id)` MUST 校验注册表，未注册 id 被拒绝且当前主题保持/回退 `m3`；`palette`/`typography`/`shape`/`elevation`/`motion` MUST 直接来自 `theme/tokens.py`（不复制第二份调色板），`applyMode` 切换 MUST 更新 palette 并发出变更通知供 QML 实时生效。

#### Scenario: 亮暗实时切换并持久化
- **WHEN** 调用 `applyMode("dark")` 后再调用 `applyMode("light")`
- **THEN** `mode` 依次变为 `dark`、`light`，每次 `palette` 与 `LIGHT_M3`/`DARK_M3` 对应一致并触发 `modeChanged`/`paletteChanged`，QSettings `theme` 键写入当前合法值

#### Scenario: 非法 mode 归一化
- **WHEN** QSettings `theme` 为未知值或调用 `applyMode("sepia")`
- **THEN** 归一化为 `light`，不抛异常，不产生第三种主题模式

#### Scenario: design_theme 默认值、归一化与拒绝未注册主题
- **WHEN** QSettings 无 `design_theme` 或值为非法字符串，或调用 `setDesignTheme("unknown-theme")`
- **THEN** 默认/回退/保持 `designTheme == "m3"`，非法持久化值归一化为 `m3`，未注册 id 的调用返回失败（False）且不写入未注册值

#### Scenario: token 唯一来源
- **WHEN** 检查 `ThemeBridge` 暴露的 palette/typography/shape/elevation/motion
- **THEN** 其键值与 `theme/tokens.py` 的 `LIGHT_M3`/`DARK_M3`/`TYPOGRAPHY`/`SHAPE`/`ELEVATION`/`MOTION` 一致，QML 侧不存在第二份调色板定义

### Requirement: i18n 与字体桥接保持单一来源
`I18nBridge` MUST 以 `i18n.py` 为唯一翻译源，暴露 `language`、`revision` 与 `t(key, args)`，切换语言时更新 QSettings `language` 键、触发 `revision` 变化并直接复用 `language_manager`；QML helper singleton `Tr.t(key, args)` MUST 读取 `I18nBridge.revision` 使文案在语言切换后自动重绑，不引入 QML `qsTr` 双源。`FontBridge` MUST 复用 `theme/font_manager.py` 的解析结果与 QSettings 键 `font`/`font_scale`，暴露 `family`/`scale`/`scaleMode` 等属性，并将缩放应用于 `ThemeBridge.typography` 与 `ThemeBridge.scale`。

#### Scenario: 语言切换自动重绑
- **WHEN** QML 通过 `Tr.t("qml_preview.title")` 显示文案后调用 `I18nBridge.setLanguage("zh-CN")` 再切回 `"en"`
- **THEN** `revision` 递增，`language` 与 QSettings `language` 更新，`Tr.t` 返回 `i18n.py` 中对应语言文本，QML 绑定自动刷新为新语言

#### Scenario: 缺失 key 行为确定
- **WHEN** `I18nBridge.t("does.not.exist")` 被调用
- **THEN** 返回原 key 字符串，不抛异常，不静默回退到硬编码英文句子

#### Scenario: 字体缩放联动主题排版
- **WHEN** `font_manager` 的缩放值变化（如 `font_scale` 切换）时创建/刷新 `FontBridge`
- **THEN** `FontBridge.scale` 反映当前缩放，`ThemeBridge.typography` 的字号/行高按同一缩放更新并通知 QML，`ThemeBridge.scale` 同步

### Requirement: Hek.Theme 与 Hek.Controls 门面及单框架约束
QML 层 MUST 提供 `Hek.Theme` 门面（`Theme` 与 `Tr` 单例）与 `Hek.Controls` 门面；`Hek.Controls/m3/` MUST 实现 `Button`、`IconButton`、`TextField`、`Card`、`Chip`、`Progress`、`ToolTip` 最小控件且仅页面依赖稳定门面；`QtQuick.Controls.Material` 导入/附加属性 MUST 只出现在 `Hek/Controls/m3/` 目录；QML 预览页面/模块 MUST NOT 硬编码颜色字面量（`#RRGGBB` 等）或用户可见硬编码文案（必须经 `Tr.t`）；组件只发意图信号（如 `clicked`、`textEdited`、`accepted`），不直接调用服务或持久化。

#### Scenario: 门面导入通过 qmllint
- **WHEN** 执行 `pyside6-qmllint src/hek_desktop/qml`
- **THEN** 命令以退出码 0 完成，所有 QML 模块 `qmldir` 与导入路径可解析

#### Scenario: Material 与硬编码门禁
- **WHEN** 运行单框架门禁静态检查 `python -m hek_desktop.tools.qml_gate_checks`
- **THEN** 任一新代码文件 import `PySide6.QtWidgets`、任一 `Hek/Controls/m3/` 之外文件 import/使用 `QtQuick.Controls.Material`、任一页面/预览 QML 出现硬编码颜色或硬编码用户文案时检查返回非零并报告文件与行号；当前变更应通过（零违规）

#### Scenario: 最小控件交互契约
- **WHEN** 预览页使用 `Button`、`IconButton`、`TextField`、`Card`、`Chip`、`Progress`、`ToolTip`
- **THEN** 按钮/图标按钮可触发 `clicked` 意图信号，输入框可编辑并发出 `textEdited`/`accepted`，Chip 可切换选中态，Progress 支持确定/不确定进度，ToolTip 可按文本显示；所有控件读取 `Theme` token/排版而非硬编码样式，并可随亮/暗与语言切换更新

### Requirement: 开发预览器与注入模式
`hek-desktop/src/hek_desktop/qml_preview.py` MUST 支持 `python -m hek_desktop.qml_preview --mock` 启动 dev 预览（`QGuiApplication` + `QQmlApplicationEngine`，注册 `Hek.Bridge` 单例、添加 `qml/` import path、设置 Material style），并支持 `--mock`（mock 数据）与 `--real`（真实桥接/服务适配）两种注入；预览入口 MUST NOT 注册为正式 `hek-desktop` 可执行脚本，不调用 `SingleInstanceGuard`/`ensure_guide` 等正式入口副作用，不修改旧 `app.py` 的 QApplication 入口；预览在亮/暗主题与中/英语言下均可加载且展示 7 个控件。

#### Scenario: mock 模式启动
- **WHEN** 执行 `python -m hek_desktop.qml_preview --mock`（可在离屏/软件后端下由冒烟/截图脚本驱动）
- **THEN** 进程创建 QGuiApplication、加载 `qml/preview/PreviewWindow.qml`、注册 `ThemeBridge`/`I18nBridge`/`FontBridge`/`AppBridge` 与预览数据，无 QML 加载错误退出

#### Scenario: real 模式注入
- **WHEN** 执行 `python -m hek_desktop.qml_preview --real`
- **THEN** 预览使用真实桥接对象与桌面常量/i18n/主题/字体解析数据，不要求启动正式主窗口或调用 `SingleInstanceGuard`

### Requirement: 验证脚本、单测与截图基线
仓库 MUST 新增 `hek-desktop/tests/`（`unittest` 可发现）覆盖 `DesignThemeRegistry`/`ThemeBridge` 持久化归一化与拒绝/`I18nBridge`/`FontBridge`/QML 门禁检查；MUST 新增 `hek-desktop/src/hek_desktop/tools/qml_screenshots.py` 生成亮/暗 × 中/英的预览/控件截图基线供后续对比；S1 验收命令 MUST 在仓库内可执行并记录结果。版本 bump MUST 仅针对 Desktop（`python scripts/bump_version.py --desktop`），不得修改 `hek-core` 版本。

#### Scenario: Python 单测通过
- **WHEN** 在 `hek-desktop` 目录执行 `python -m unittest discover -s tests -v`
- **THEN** 新增的 bridge/registry/门禁测试全部通过，不依赖真实桌面显示器（离屏可跑）且不修改真实项目数据

#### Scenario: 截图基线生成
- **WHEN** 执行 `python -m hek_desktop.tools.qml_screenshots --out tests/baseline/qml`（或脚本默认输出目录）
- **THEN** 生成 light/dark × en/zh-CN 的 PNG 与 manifest（含尺寸/哈希/时间/模式）并退出码 0；同一环境重复运行结构一致，构建产物/截图不依赖正式入口或单实例锁

#### Scenario: 单框架门禁规则登记
- **WHEN** 查阅 `docs/desktop-v2-ui.md` 的 S1.5 门禁章节
- **THEN** 可查到三条规则及对应当前检查命令：禁止新代码 import `PySide6.QtWidgets`（旧 UI 过渡文件除外）、禁止 `Hek/Controls/m3` 之外 import `QtQuick.Controls.Material`、禁止 QML 页面硬编码颜色/用户文案
