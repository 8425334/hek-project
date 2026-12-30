# Design

## Design Summary

本变更先以纯文档方式完成 `docs/qml-ui-migration.zh.md` 的 S0（冻结旧 UI 规则、建立功能等价清单、记录可重复基线），再按文档第 2 节的目标架构落地 S1：新增 `hek-desktop/src/hek_desktop/qml_bridge/`（QtCore/QtGui/QtQml 桥接与 `DesignThemeRegistry`，仅注册 `m3`）和 `hek-desktop/src/hek_desktop/qml/`（`Hek.Theme` 门面、`Hek.Controls/m3` 最小控件、开发预览页），并配套 `qml_preview.py`、`tools/qml_screenshots.py`、`tools/qml_gate_checks.py` 与 `hek-desktop/tests/`。主题 token 仍唯一来自 `theme/tokens.py`，i18n 仍唯一来自 `i18n.py`，字体仍由 `theme/font_manager.py` 解析；预览入口使用 `QGuiApplication + QQmlApplicationEngine`，不触碰旧 `app.py`/`services/`/`hek-core`。同时通过惰性导入 QtWidgets 解耦 `theme` 包，使 `qml_bridge` 与 QML 预览进程不加载 `PySide6.QtWidgets`，满足单框架门禁。

## Scope and Constraints

- In scope:
  - S0：`hek-desktop/CLAUDE.md`、`docs/desktop-v2-ui.md` 冻结规则；`docs/qml-migration-parity.zh.md` 功能等价清单；`docs/qml-migration-baseline.zh.md` 基线记录；`docs/qml-ui-migration.zh.md` 勾选 S0。
  - S1：`qml_bridge/` 包骨架与桥接；`theme/font_manager.py`/`theme/fonts.py` 的 QtWidgets 惰性导入解耦；`qml/Hek/Theme`、`qml/Hek/Controls`（含 `m3/` 7 个最小控件）、`qml/pages/preview/`、`qml/preview/PreviewWindow.qml`；`qml_preview.py`；`tools/qml_screenshots.py`、`tools/qml_gate_checks.py`；`hek-desktop/tests/`；`i18n.py` 追加预览/控件 i18n key；`docs/desktop-v2-ui.md` 门禁规则章节；`docs/qml-ui-migration.zh.md` 勾选 S1。
- Out of scope:
  - 不迁移/删除任何旧 QWidget 页面与 `app.py` 入口（S9 才切换）；不实现正式应用壳 `main.qml`（S3）；不实现完整 `Hek.Controls`（S2）；不接入 Workbench/Chat/Settings 业务页面（S5+）；不修改 `hek-core`、`services/` 业务逻辑、存储格式与 Core 契约；不引入 Vue/React/Electron/Tauri/第三方 QML 控件库/Node/Rust/C++ 构建；不新增运行时依赖。
- Constraints:
  - 旧 UI 冻结：不得新增 QWidget 页面/对话框/组件、不得扩展 `ui/style.py` QSS、不得新增 `QSettings` 外观相关 UI 控件。
  - `qml_bridge/`、`qml_preview.py`、`tools/` 新代码禁止直接 `import PySide6.QtWidgets`；`QtQuick.Controls.Material` 仅允许在 `qml/Hek/Controls/m3/` 内出现；QML 页面/预览不允许硬编码颜色或用户可见文案。
  - `theme/tokens.py` 是唯一调色板/typography/shape/elevation/motion 来源；`i18n.py` 是唯一翻译源，禁止 QML `qsTr` 双源；`theme/font_manager.py` 仍是字体/缩放管理者。
  - 工作区现有未提交改动（含 `i18n.py`、`hek-desktop/pyproject.toml`、`hek-desktop/src/hek_desktop/__init__.py`、`hek-core/**` 等）保留不动、不回退、不混入迁移提交；`hek_project_check` 因 `.hek/project/{agent-policy,profile}.yaml` 7 个占位符处于 blocked，由用户在 Desktop 补齐项目事实，不在本变更内改 `.hek/project/**`。
  - 只可 bump Desktop 版本（`python scripts/bump_version.py --desktop`），不得 bump Core。
- Assumptions:
  - 当前环境 Windows + Python 3.14.11 + PySide6 6.12.1，`pyside6-qmllint`、`PySide6.QtQuickControls2.QQuickStyle` 可用（已探测）。
  - S1 的"真实服务注入"在无页面业务逻辑的阶段仅指真实桥接（主题/i18n/字体/App 常量）与真实数据适配接口；完整业务 services 注入随 S5 页面接入，本阶段保留 `PreviewDataSource` 扩展缝合并用 `--real` 验证。
  - 截图基线允许使用 `QT_QPA_PLATFORM=offscreen` + `QT_QUICK_BACKEND=software` 生成，与 S10 CI 冒烟口径一致。

## Current State

- Entry points: `hek-desktop/src/hek_desktop/app.py` 仍创建 `QApplication` 并加载 `windows/main_window.py::MainWindow`（QtWidgets/QSS）；`python -m hek_desktop.qml_preview` 尚不存在。
- Current owners:
  - 主题 token：`hek-desktop/src/hek_desktop/theme/tokens.py`（`LIGHT_M3`/`DARK_M3`/`PALETTES`/`SHAPE`/`SPACE`/`ELEVATION`/`MOTION`/`TYPOGRAPHY`/`COLORS`）。
  - 主题状态：`theme/manager.py`（`theme` QSettings 键、`light|dark`、`normalize_theme`、`ThemeManager` 调用 `ui.style.refresh_app_style` 做 QSS 刷新）。
  - 字体/缩放：`theme/font_manager.py`（`KEY_FONT="font"`、`KEY_FONT_SCALE="font_scale"`、`resolve_font`、`FontManager`、`font_manager`；顶层 `from PySide6.QtWidgets import QApplication`）；`theme/fonts.py` 顶层也 import `QApplication`；`theme/__init__.py` 急切导入两者。
  - i18n：`hek-desktop/src/hek_desktop/i18n.py`（`KEY_LANGUAGE="language"`、`LanguageManager`、`language_manager`、`tr`，仅依赖 QtCore；当前工作区该文件已有未提交的 `workflow.agent.runtime_unavailable_reason` 两个 hunk）。
  - 应用标识：`hek-desktop/src/hek_desktop/constants.py`（`ORGANIZATION="HEK"`、`APPLICATION="HEK Desktop"`）；版本在 `hek_desktop/__init__.py`（当前工作区为 `2.0.211`，已非文档基线 `2.0.210`）。
  - 窗口默认/最小尺寸：`windows/main_window.py`（`DEFAULT_SIZE=(1180+2*28, 780+2*28)=(1236,836)`、`MINIMUM_SIZE=(960+2*28, 640+2*28)=(1016,696)`、`_SHADOW_MARGIN=28`、`_SHADOW_ELEVATION=3`），几何键 `window/geometry`、`window/splitter_sizes`，设置使用 `QSettings(ORGANIZATION, APPLICATION)`。
  - 现有 UI 规模（S0.2 盘点来源）：`windows/main_window.py`、`pages/*`（含 `workspace_chat_page.py` 与 11 个控制器/运行时）、`components/**`（gates/desktop_requests/lifecycle/onboarding/settings/skills 及通用组件）、`ui/{style.py,widgets.py,metrics.py,spinner.py,project_events.py,time_format.py}`；`hek-desktop/tests/` 当前不存在。
- Evidence:
  - `docs/qml-ui-migration.zh.md`（S0/S1 任务与验收命令、第 2 节目标架构与桥接规则）。
  - `hek-desktop/src/hek_desktop/theme/{tokens.py,manager.py,font_manager.py,fonts.py,__init__.py}`、`hek-desktop/src/hek_desktop/i18n.py`、`hek-desktop/src/hek_desktop/constants.py`、`hek-desktop/src/hek_desktop/windows/main_window.py`、`hek-desktop/pyproject.toml`。
  - `docs/desktop-v2-ui.md`、`hek-desktop/CLAUDE.md`（当前均无 QML/冻结规则条目）。
  - `git status --short` 显示工作区已有非 QML 未提交改动（`CLAUDE.md`、`hek-core/**`、`hek-desktop/pyproject.toml`、`hek-desktop/src/hek_desktop/__init__.py`、`i18n.py`、`pages/agent_session_controller.py`、`openspec/schemas/harness-engineering/schema.yaml` 等）与未跟踪文件（含 `docs/qml-ui-migration.zh.md`）。
- Limitations: `theme/__init__.py` 急切导入 `font_manager`/`fonts` 导致任何 `import hek_desktop.theme.*` 都会传递加载 `PySide6.QtWidgets`，与 QML 预览只使用 `QGuiApplication` 的目标冲突；当前无 QML 资源目录、无 `qml_bridge`、无 Desktop 单测目录、无 `design_theme` 键、无限定 QML 的 package-data。

## Architecture and Relationship Topology

目标边界：QML 视图只依赖 `Hek.Theme` 与 `Hek.Controls` 稳定门面；门面通过 `Hek.Bridge` 单例访问 Python 桥接；桥接读取 `theme/` token 与 `i18n.py`/`font_manager.py` 纯解析；`Hek.Controls/m3` 是唯一可使用 Material 附加属性与 Material 控件的目录；旧 QWidget UI 与 `app.py` 保持原样并在 S9 前不删除。

```mermaid
flowchart LR
    subgraph QML["QML layer (src/hek_desktop/qml)"]
        Preview["pages/preview/PreviewPage.qml\npreview/PreviewWindow.qml"]
        Controls["Hek.Controls facade\nqmldir -> m3/*.qml"]
        M3["Hek.Controls/m3\nButton, IconButton, TextField,\nCard, Chip, Progress, ToolTip"]
        Theme["Hek.Theme\nTheme.qml + Tr.qml"]
        Preview --> Controls
        Preview --> Theme
        Controls --> Theme
        Controls --> M3
        M3 --> Theme
    end

    subgraph Bridge["Python bridge (qml_bridge/, QtCore/QtGui/QtQml only)"]
        AppCtx["app_context.py\nengine + import path + singleton registration"]
        TB["ThemeBridge + DesignThemeRegistry(m3)"]
        IB["I18nBridge"]
        FB["FontBridge"]
        AB["AppBridge"]
        PD["PreviewDataProvider\n(mock | real)"]
    end

    subgraph Legacy["Existing sources (reused, no business change)"]
        Tokens["theme/tokens.py\nLIGHT_M3/DARK_M3/TYPOGRAPHY/..."]
        I18n["i18n.py\nlanguage_manager + _MESSAGES"]
        FontMgr["theme/font_manager.py\nresolve_font/current_families/current_scale"]
        Const["constants.py\nORGANIZATION/APPLICATION"]
    end

    subgraph PreviewEntry["qml_preview.py (dev only)"]
        QGui["QGuiApplication + QQuickStyle(Material)\n+ QQmlApplicationEngine"]
    end

    QGui --> AppCtx
    AppCtx --> TB
    AppCtx --> IB
    AppCtx --> FB
    AppCtx --> AB
    AppCtx --> PD
    Preview -. "context properties/singletons\nHek.Bridge" .-> TB
    Theme -.-> TB
    Theme -.-> IB
    Theme -.-> FB
    TB --> Tokens
    TB --> FB
    IB --> I18n
    FB --> FontMgr
    AB --> Const
    PD -. "real mode only" .-> TB
    PD -.-> IB
    PD -.-> AB
```

依赖方向严格为 `qml pages -> Hek.Controls/Hek.Theme -> Hek.Bridge -> theme tokens / i18n / font_manager / constants`；反向依赖（theme/i18n 调 QML 或旧 UI）禁止。`app_context.py` 不导入 `app.py`、`single_instance`、`ensure_guide` 或 `services`。

## Responsibilities

| Component / module | Responsibility | Depends on | Must not own | Change type |
|---|---|---|---|---|
| `docs/qml-migration-parity.zh.md` | 现有 UI 功能等价清单（入口/动作/快捷键/状态/主题/i18n/缩放/窗口/单实例/文件框/WebEngine） | 现有 `windows/pages/components/theme/ui/i18n.py` 盘点 | 任务顺序/阶段状态（唯一清单在迁移文档） | add |
| `docs/qml-migration-baseline.zh.md` | 环境/版本/尺寸/QSettings 键/静态规模与可重复测量方法、版本差异说明 | `git status`、`constants.py`、`main_window.py`、环境探测 | 业务代码改动、伪造未实测性能值 | add |
| `hek-desktop/CLAUDE.md`、`docs/desktop-v2-ui.md` | 旧 UI 冻结规则与 S1.5 单框架门禁规则登记 | 迁移文档第 1/3 节 | 新 QWidget 规范 | modify |
| `qml_bridge/design_themes.py` | `DesignTheme` dataclass 与 `DesignThemeRegistry`（仅注册 `m3`：`id/label_key/tokens/qml_module`），校验/归一化主题 id | `theme/tokens.py` | QSettings 读写、QML 渲染 | add |
| `qml_bridge/theme_bridge.py` | `ThemeBridge(QObject)`：读取/写入 QSettings `theme`/`design_theme`，暴露 `mode/designTheme/availableDesignThemes/palette/typography/shape/elevation/motion/scale`，`applyMode`/`setDesignTheme`，palette 整图替换通知 | `theme/tokens.py`、`DesignThemeRegistry`、可选 `FontBridge`、QtCore | 修改旧 `ThemeManager`/QSS、直接操作 QWidget、构建第二份颜色 | add |
| `qml_bridge/i18n_bridge.py` | `I18nBridge(QObject)`：`language/revision/t(key,args)`、`setLanguage` 持久化 `language`、复用 `language_manager` 并在 `language_changed` 时递增 revision | `i18n.py`、QtCore | 维护第二份翻译表、QML `qsTr` | add |
| `qml_bridge/font_bridge.py` | `FontBridge(QObject)`：加载/同步 `font`/`font_scale` 偏好，暴露 `family/families/scale/fontMode/scaleMode`，响应 `font_manager` 信号 | `theme/font_manager.py` 纯解析、QtCore/QtGui | 保存第二套字体偏好、import QtWidgets | add |
| `qml_bridge/app_bridge.py` | `AppBridge(QObject)`：`appName/appVersion/organization/platform/preview` 与 `quit()` 最小能力 | `constants.py`、`hek_desktop.__version__`、QtCore、`platform` | 窗口控制、单实例、onboarding/guide 副作用 | add |
| `qml_bridge/app_context.py` | `BridgeContext` 构建、`qmlRegisterSingletonInstance("Hek.Bridge",1,0,...)`、`engine.addImportPath(qml_root)`、加载 QML 字体（`QFontDatabase.addApplicationFont`）、Material style 由预览入口设置 | 上述 bridge、QtCore/QtGui/QtQml、`theme/fonts.py` 字体路径常量或等价实现 | 导入 QtWidgets、启动单实例/主窗口 | add |
| `theme/font_manager.py`、`theme/fonts.py` | 将 `PySide6.QtWidgets` 导入改为函数内惰性导入；`detect_screen_profile`/`available_font_codes` 使用 `QGuiApplication.instance()`；旧 QWidget 运行时行为保持不变 | PySide6.QtCore/QtGui | 改变字体/缩放解析结果 | modify |
| `qml/Hek/Theme/{qmldir,Theme.qml,Tr.qml}` | 稳定主题门面：`Theme.mode/designTheme/palette/typography/shape/elevation/motion/scale/fontFamily` 只读代理 `Hek.Bridge`；`Tr.t(key,args)` 读取 `I18n.revision` 后调用 `I18n.t` | `Hek.Bridge` 单例 | 颜色/字号常量、业务逻辑、`qsTr` | add |
| `qml/Hek/Controls/{qmldir,m3/qmldir,m3/*.qml}` | 7 个 M3 最小控件，统一属性/意图信号/可访问名称/键盘焦点；仅 `m3/*.qml` import `QtQuick.Controls.Material` | `Hek.Theme`、`QtQuick.Controls`/`Layouts`、`QtQuick.Controls.Material`（仅 m3） | 调用服务、持久化、硬编码文案/颜色 | add |
| `qml/pages/preview/PreviewPage.qml`、`qml/preview/PreviewWindow.qml` | 预览页：主题 mode 切换、design_theme 状态展示/拒绝未注册 id、语言切换、7 控件示例、mock/real 数据标注；所有文案 `Tr.t` | `Hek.Theme`、`Hek.Controls` | 直接访问 Python/QSettings/服务 | add |
| `qml_preview.py` | 开发预览 CLI：`--mock`/`--real`、参数 `--theme/--lang`（可选）、`QGuiApplication + QQuickStyle.setStyle("Material") + QQmlApplicationEngine` 加载 `PreviewWindow.qml`；提供可被截图脚本复用的 `create_preview_engine(context)` | `qml_bridge`、PySide6.QtGui/QtQml/QtQuickControls2、`QQuickStyle` | 正式入口注册（`[project.scripts]`）、`QApplication`/QWidget、单实例/guide 副作用、发布 | add |
| `src/hek_desktop/tools/qml_screenshots.py` | 离屏/软件后端生成 light/dark × en/zh-CN 预览 PNG 与 manifest（尺寸、sha256、模式、语言） | `qml_preview` 可复用构建函数、QtGui/QtCore | 正式入口依赖、修改业务数据 | add |
| `src/hek_desktop/tools/qml_gate_checks.py` | 扫描新代码：禁止直接 import `PySide6.QtWidgets`（允许列表仅旧 UI 文件）、`QtQuick.Controls.Material` 仅 `qml/Hek/Controls/m3/**`、QML 页面/preview 无硬编码颜色与硬编码 `text:` 字面量；输出违规并返回非零 | 文件系统/正则、标准库 | 自动修复、绕过 gates | add |
| `i18n.py` | 仅追加 `qml_preview.*` 等预览/控件文案 key 的 en 与 zh-CN 两条翻译（追加式，不触碰工作区已有 hunk） | 无 | 修改已有翻译语义 | modify |
| `hek-desktop/tests/` | `test_qml_bridge.py`（registry、ThemeBridge 默认/持久化/归一化/拒绝/token 对齐、I18n、Font）、`test_qml_gates.py`（门禁扫描正反例）、`test_qml_preview.py`（离屏加载/退出冒烟） | unittest、`qml_bridge`、`tools`、离屏 Qt | 依赖显示器、写入真实用户设置/项目文件 | add |

## Runtime Flows

主路径：预览启动与桥接/主题初始化（`python -m hek_desktop.qml_preview --mock` 或 `--real`）。

```mermaid
sequenceDiagram
    participant CLI as qml_preview.main
    participant App as QGuiApplication
    participant Ctx as app_context / BridgeContext
    participant EB as ThemeBridge
    participant IB as I18nBridge
    participant FB as FontBridge
    participant AB as AppBridge
    participant Eng as QQmlApplicationEngine
    participant QML as PreviewWindow/PreviewPage

    CLI->>App: 创建 QGuiApplication（setOrganizationName/ApplicationName）
    CLI->>CLI: QQuickStyle.setStyle("Material")（创建 engine 前）
    CLI->>Ctx: build_bridge_context(settings=QSettings(ORG, APP), preview=True)
    Ctx->>FB: 读取 font/font_scale -> font_manager 纯解析
    Ctx->>EB: 读取 theme/design_theme -> 归一化 light/m3，构建 palette/typography
    Ctx->>IB: 读取 language -> language_manager 同步
    Ctx->>AB: 绑定常量/版本
    Ctx->>Ctx: 注册 Hek.Bridge 单例（ThemeBridge/I18nBridge/FontBridge/AppBridge）
    CLI->>Eng: addImportPath(<pkg>/qml) + load PreviewWindow.qml
    Eng->>QML: 实例化 PreviewPage，绑定 Theme/Tr/Controls
    QML-->>CLI: 窗口可见（或离屏由截图脚本 grab）后事件循环
```

主题切换主路径与拒绝未注册主题失败分支：

```mermaid
sequenceDiagram
    participant UI as PreviewPage/QML
    participant TB as ThemeBridge
    participant Reg as DesignThemeRegistry
    participant Store as QSettings(theme/design_theme)
    participant Tok as theme/tokens.py

    UI->>TB: applyMode("dark")
    TB->>Store: setValue("theme","dark")
    TB->>Tok: palette = dict(DARK_M3)
    TB-->>UI: modeChanged("dark") + paletteChanged(new map)
    UI->>TB: setDesignTheme("future-theme")
    TB->>Reg: get("future-theme") -> None
    TB-->>UI: 返回 False（designTheme 保持/回退 m3，不写未知值）
    UI->>TB: setDesignTheme("m3")
    TB->>Reg: get("m3") -> DesignTheme(m3)
    TB->>Store: setValue("design_theme","m3")
    TB-->>UI: designThemeChanged("m3")
```

i18n 与字体缩放联动路径（异常/缺失分支）：

```mermaid
sequenceDiagram
    participant UI as PreviewPage/QML Tr.t
    participant IB as I18nBridge
    participant LM as i18n.language_manager
    participant FB as FontBridge
    participant FM as theme/font_manager.py
    participant TB as ThemeBridge

    UI->>IB: setLanguage("zh-CN")
    IB->>LM: set_language("zh-CN") -> language_changed
    IB->>IB: revision += 1 (languageChanged/revisionChanged)
    IB-->>UI: Tr.t 绑定重算
    UI->>IB: Tr.t("missing.key")
    IB-->>UI: 返回 "missing.key"（缺失不抛异常）
    FB->>FM: 读 font/font_scale 调用 resolve_font / current_scale
    FM-->>FB: families/scale
    FB->>TB: scaleChanged -> 重算 typography（size/lineHeight * scale）
    TB-->>UI: typographyChanged/scaleChanged -> 组件字号更新
```

## Interfaces and Data

- `DesignTheme`（frozen dataclass）：`id: str`（ASCII kebab，唯一）、`label_key: str`（i18n key）、`tokens: str`（`"m3"` 或 token 集标识）、`qml_module: str`（如 `"Hek.Controls.m3"`）。`DesignThemeRegistry`：`register(theme)`（重复 id 拒绝）、`get(id) -> DesignTheme | None`、`ids() -> list[str]`、`normalize(id) -> str`（不在注册表时回退 `m3`）、`available() -> list[dict]`（`id/labelKey/qmlModule`，用于 QML `QVariantList`）。默认单例仅含 `DesignTheme("m3", "settings.design_theme_m3", "m3", "Hek.Controls.m3")`。
- `ThemeBridge(QObject)`：
  - Properties（`Property(..., notify=...)`）：`mode: str`（`"light"|"dark"`，notify `modeChanged`）、`designTheme: str`（`"m3"`，notify `designThemeChanged`）、`availableDesignThemes: list[dict]`（notify `designThemesChanged`）、`palette: dict[str,str]`（notify `paletteChanged`，整图替换）、`typography: dict[str,dict]`（role -> `{size,lineHeight,weight}`，已乘 `scale` 并四舍五入，notify `typographyChanged`）、`shape: dict[str,int]`、`elevation: dict[str,list[int]]`、`motion: dict[str,int]`（notify 对应 changed）、`scale: float`（notify `scaleChanged`，来自 FontBridge/1.0 兜底）。
  - Slots：`applyMode(code: str) -> str`（归一化 `light|dark`，非法回退 `light`，写 `theme`、切换 palette、emit）；`setDesignTheme(id: str) -> bool`（仅接受注册表 id 且写入 `design_theme`；未知 id 返回 `False` 且不写、保持当前值；若启动读到未注册 `design_theme` 归一化为 `m3` 并写回）。签名允许注入 `settings: QSettings`、`registry: DesignThemeRegistry`、`fonts: FontBridge|None`、`settings_scope` 供测试使用临时 ini 文件（生产默认 `QSettings(ORGANIZATION, APPLICATION)`）。
  - Signals：`modeChanged(str)`、`paletteChanged()`、`designThemeChanged(str)`、`designThemesChanged()`、`typographyChanged()`、`shapeChanged()`、`elevationChanged()`、`motionChanged()`、`scaleChanged()`；错误通过返回值/状态暴露，不抛异常给 QML。
- `I18nBridge(QObject)`：properties `language: str`（notify `languageChanged`）、`revision: int`（notify `revisionChanged`）；slot `t(key: str, args: dict | None = None) -> str`（把 `args` 作为 `**kwargs` 调 `language_manager.translate`，缺失 key 返回 key 本身）；slot `setLanguage(code: str) -> str`（`normalize_language` 归一化，调用 `language_manager.set_language`，写 QSettings `language`，连接 `language_changed` 使 revision 自增）。构造允许 `settings` 注入与从 QSettings 读取初始语言。
- `FontBridge(QObject)`：properties `family: str`（`current_families()[0]`）、`families: list[str]`、`scale: float`、`fontMode: str`（`"auto"|...`）、`scaleMode: str`（`"auto"|...`）；notify `fontChanged()`、`scaleChanged()`。启动读取 QSettings `font`/`font_scale` 并调用 `font_manager.apply(mode, scale_mode=..., emit=False)`（无 QWidget 时只更新解析状态），并连接 `font_manager.font_changed`/`font_scale_changed`。不新增 QSettings 键。
- `AppBridge(QObject)`：properties `appName: str`、`appVersion: str`、`organization: str`、`platform: str`、`preview: bool`；slot `quit()` 调用 `QCoreApplication.quit()`。
- `qml_bridge/app_context.py`：`QML_IMPORT_PATH: Path`（=`<pkg>/qml`）；`BridgeContext` dataclass（`settings`、`theme`、`i18n`、`fonts`、`app`、`data`）；`build_bridge_context(*, settings=None, preview=False, data_source=None) -> BridgeContext`；`register_bridge_singletons(engine, context)` 使用 `qmlRegisterSingletonInstance("Hek.Bridge", 1, 0, "<Type>", obj)` 暴露 `ThemeBridge`/`I18nBridge`/`FontBridge`/`AppBridge`/`PreviewData`；`create_preview_engine(context) -> QQmlApplicationEngine` 添加 import path 并加载 `qml/preview/PreviewWindow.qml`；字体注册 `register_qml_fonts()` 用 `QFontDatabase.addApplicationFont` 加载 `assets/fonts/{MiSans-*.ttf,MaterialIcons-Regular.ttf}`（若存在）。
- 预览数据注入：`PreviewDataProvider(QObject)`（或 `PreviewData`）properties `mode: str`（`"mock"|"real"`）、`sampleItems: list[dict]`（仅含 i18n key/标识，不硬编码用户文案）；`--mock` 用固定样例 id/数量的 mock 数据，`--real` 用真实桥接/常量/当前 theme/i18n/font 状态构建摘要，保留后续替换为真实 Workbench services 的构造参数缝。`qml_preview.py` CLI：`argparse` 互斥参数 `--mock`/`--real`（默认 `--mock`），可选 `--theme light|dark`、`--lang en|zh-CN`；`main(argv=None) -> int` 创建 `QGuiApplication`，`QQuickStyle.setStyle("Material")`，构建 context、engine，`engine.load(...)`，失败返回非零并输出 QML 错误，否则 `app.exec()`。不注册 entry point。
- Persistence / schema: 仅读写既有 QSettings 键 `theme`、`design_theme`（新增，默认 `m3`）、`language`、`font`、`font_scale`；不改写旧 `window/*`、会话、Core 数据；`--mock` 预览不写入真实用户 QSettings（使用独立 `QSettings` 临时/预览 scope 或内存开关，避免测试/预览污染真实设置）。
- Compatibility: 旧 `theme/manager.py`、`ui/style.py`、`app.py` 行为保持不变；`theme/font_manager.py`/`fonts.py` 仅调整导入时机与 `QGuiApplication` 探测，不改变 `resolve_font`/`current_families`/`current_scale`/`make_font`/`register_fonts` 对 `QApplication` 的既有结果。
- QML component contracts（最小集合）：`Button { property string text; property string iconText; property bool outlined; property bool enabled; signal clicked(); property string accessibleName }`；`IconButton { property string iconText; property string tooltip; property string accessibleName; property bool enabled; signal clicked() }`；`TextField { property alias text; property string placeholderText; property string errorText; property bool invalid; signal textEdited(string); signal accepted() }`；`Card { default property alias content; property int padding; property int elevation }`；`Chip { property string label; property bool selected; property bool enabled; signal clicked() }`；`Progress { property real value (0..1); property bool indeterminate; property bool showLabel }`；`ToolTip { property string text; property bool visible; property Item target }`。控件不直接依赖 Python 服务；所有文案由页面传入（页面经 `Tr.t`）。

## Quality and Operations

- Security and permissions: QML 不加载远程 URL（仅本地 `qml/` 模块与本地资源）；`qml_preview.py` 不触碰项目文件/Core/单实例锁；门禁脚本拒绝新代码 `PySide6.QtWidgets` 与越界 Material import；QSettings 只写固定外观/语言/字体键；不记录 secrets。
- Reliability: 桥接 setter 对非法输入归一化/拒绝且不抛异常到 QML；缺失 token/i18n key 有确定回退（默认值/原 key）；`QSettings` 注入测试使用临时 ini；预览/截图模式使用独立设置 scope 或内存开关避免污染真实配置；`QGuiApplication` 无屏幕（离屏）时字体/缩放使用 `detect_screen_profile` 的既有默认值。
- Observability: `qml_preview.py` 加载失败输出 `engine.warnings()`/错误到 stderr 并返回非零；`qml_screenshots.py` 写 `manifest.json`（时间、平台、主题/语言/模式、尺寸、sha256）；`qml_gate_checks.py` 输出 `path:line: rule: message` 违规列表并返回非零；测试使用标准 `unittest` 输出。
- Performance and capacity: S1 预览仅 7 个轻量控件与一个页面，无流式列表；`ThemeBridge` palette/typography 为整图替换（避免 QML 逐 key 绑定开销），不引入高频刷新；S1 不执行 G1 性能门槛（S5 执行），但截图生成应在离屏/软件后端数秒内完成。
- UX / accessibility: 控件支持 `accessibleName`/`Accessible.name`、键盘焦点（Tab 顺序、Button Enter/Space、TextField Enter 触发 `accepted`、Escape 关闭 ToolTip），文本对比度来自 M3 token；亮/暗切换实时生效；中/英动态重绑；focus ring 颜色/宽度使用 `Theme.palette` token；预览页给出加载/错误/禁用/空值等控件状态展示；字号随 `FontBridge.scale` 变化并保持布局不溢出（Preview 页使用 Layout/ScrollView）。
- Packaging/version: S1 不改 `pyproject.toml` 的 `[project.scripts]`（预览器不发布）；QML package-data 按迁移文档 S9.4 实施（如源目录运行无需 package-data）；Desktop 版本 bump 按迁移文档在每个步骤完成时执行，但受本设计 C2 的脏工作区约束确认。

## Delivery and Rollback

- Implementation order:
  1. S0 文档任务（1.1 → 1.2 → 1.3 → 1.4），仅改文档并勾选迁移文档 S0 项；
  2. 确认 C1–C4（尤其 C2 脏文件/版本 bump 授权）后开始 S1；
  3. 2.1 `qml_bridge` 骨架 + `theme` QtWidgets 解耦 + 单元可测的 registry/bridges；
  4. 2.2 `Hek.Theme`/`Tr` 与 `Hek.Controls/m3` 最小控件；
  5. 2.3 `qml_preview.py` + 预览页 + i18n key（脏 `i18n.py` 仅追加）；
  6. 2.4 `hooks/tests`、截图脚本生成基线；
  7. 2.5 门禁检查脚本 + 文档登记；
  8. 2.6 S1 验收命令、勾选迁移文档 S1 项、记录验证结果/执行证据与版本 bump（按 C2 口径）。
- Migration / rollout: 无数据迁移、无运行时双 UI 开关；`qml_preview.py` 仅开发入口，正式 `app.py` 仍为 QWidget 直到 S9；现有旧 UI 冻结但可运行。
- Rollback: 删除新增的 `qml/`、`qml_bridge/`、`qml_preview.py`、`tools/qml_*.py`、`tests/` 与新增文档章节即可回到 S0 前状态；`theme/font_manager.py`/`fonts.py` 惰性导入与 `i18n.py` 追加 key 为小范围可逆 diff；不触碰 `hek-core`、不改旧 UI 行为，无持久化 schema 破坏；`design_theme` 新键仅影响未来设置，旧代码忽略它。
- Stop conditions: 若 C2 未授权对工作区已有未提交改动的 `i18n.py`/版本文件做追加或用户未先提交/暂存这些改动，则停止在 S1 执行前不写这些文件；若修改 `theme/font_manager.py`/`fonts.py` 导致旧 QWidget `register_fonts`/`make_font` 行为或 Core 测试回归，停止并回退；若 `pyside6-qmllint`/离屏冒烟/单测失败且无法在 S1 范围内修复，停止不进入 S2；若 `hek_project_check` 因占位符持续 blocked 影响项目命令声明，记录并按用户补齐项目事实后再继续正式验收（不篡改 `.hek/project/**`）。

## Decisions and Alternatives

### D1: QML 模块布局与 Hek.Bridge 单例注册

- Choice: `qml/Hek/Theme`（`Theme`/`Tr` 两个 QML singleton）与 `qml/Hek/Controls`（`qmldir` 映射到 `m3/*.qml`）作为稳定门面；Python 桥接通过 `qmlRegisterSingletonInstance("Hek.Bridge", 1, 0, "<Type>", obj)` 注册，`engine.addImportPath(<pkg>/qml)`；页面/preview 只 import `Hek.Theme`/`Hek.Controls`，门面内部绑定 `Hek.Bridge`。
- Reason: 符合迁移文档第 2 节与第 5 节未来主题扩展口径（页面零改动、模块带 `qmldir`、不写机器绝对路径）；`qmlRegisterSingletonInstance` 让 QML 对 QObject 的 Property/Slot 静态可检查，比 `setContextProperty` 更利于 `qmllint` 与后续多页面复用。
- Alternatives: 全部 `setContextProperty`（可运行但无类型信息、易与 QML 变量冲突，qmllint 无法校验）；在 QML 中直接 import `QtQuick.Controls.Material` 页面使用（违反单框架门禁）；QML 内复制 token map（违反 token 唯一来源）。
- Consequences: 需按 Qt 版本保持 `qmlRegisterSingletonInstance` 生命周期（Python 侧持有 BridgeContext 引用）；`Hek/Theme`/`Hek/Controls` 的 `qmldir` 必须随 package 存在于 S9 打包前已验证。
- Owner: `qml_bridge/app_context.py` + `qml/Hek/*`。

### D2: 复用 theme 包并解耦 QtWidgets 顶层依赖

- Choice: `ThemeBridge`/`FontBridge` 直接复用 `theme/tokens.py` 与 `theme/font_manager.py` 的纯解析函数；把 `theme/font_manager.py`（顶行 `from PySide6.QtWidgets import QApplication`）与 `theme/fonts.py` 的 QtWidgets 导入下沉到使用它的函数内，并在 `detect_screen_profile`/`available_font_codes` 使用 `QGuiApplication.instance()`，使 `import hek_desktop.qml_bridge` 不加载 `PySide6.QtWidgets`。
- Reason: 满足"token 唯一来源 + 字体仍由 font_manager 管理 + qml_bridge 禁止 QtWidgets"三项约束；旧 QWidget 运行时仍通过局部 `QApplication` 执行全部既有逻辑；改动小且可逆。
- Alternatives: 在 `qml_bridge` 复制颜色/字体常量（重复来源，被规范禁止）；让 `qml_bridge` 直接 `from ..theme import ...` 不处理传递依赖（导入即加载 QtWidgets，违反单框架门禁/增加 QML 进程 QWidget 栈）；只在门禁里忽略传递导入（掩盖风险，S9 前仍混用）。
- Consequences: 需回归旧入口字体注册/QSS 刷新路径（用 Core 全量测试或桌面 import 冒烟验证 `QApplication` 分支不受影响）；`theme/__init__.py` 的既有公开导出不变。
- Owner: `theme/font_manager.py`、`theme/fonts.py`、`qml_bridge/{theme_bridge,font_bridge}.py`。

### D3: DesignThemeRegistry 与 ThemeBridge 持久化/归一化契约

- Choice: `DesignThemeRegistry` 仅注册 `m3`（`DesignTheme(id="m3", label_key="settings.design_theme_m3", tokens="m3", qml_module="Hek.Controls.m3")`）；`ThemeBridge` 通过可注入 `QSettings` 读写 `theme`（默认 `light`，非法归一化 `light`）与 `design_theme`（默认 `m3`，非法/未注册归一化 `m3` 并写回），`setDesignTheme` 对未注册 id 返回 `False` 且不写、保持当前值；`availableDesignThemes` 由注册表生成，palette/typography 整图替换并 notify。
- Reason: 直接落地迁移文档第 1.4 节与 S1.2 验收；仅 `m3` 生效且为未来主题选择器提供自动列表；可注入 QSettings 使单测不污染真实用户配置。
- Alternatives: 接受任意 `design_theme` 字符串延迟报错（违反非法值归一化/拒绝未注册主题）；在 Python 硬编码第二份颜色表（违反唯一 token 来源）；把设置读写放 QML（页面不应直接持久化，QtQuick.Controls.Material 主题也不该被页面依赖）。
- Consequences: 启动时若读到非法 `design_theme` 会修正持久化值（符合"非法值归一化为 m3"）；未来主题切换若需重建 engine 由后续阶段在设置页提示（文档第 5 节）。
- Owner: `qml_bridge/design_themes.py`、`qml_bridge/theme_bridge.py`。

### D4: i18n 单一来源与 Tr helper singleton

- Choice: `I18nBridge` 复用 `i18n.py::language_manager`，暴露 `language`/`revision`/`t(key,args)` 与 `setLanguage`（写 `language` 键并触发 `language_changed`→revision 自增）；QML `Tr.t(key, args)` 内部先读取 `I18nBridge.revision`（通过 `Hek.Bridge` 的 `I18nBridge` 别名 `I18n`）再调用 `t`，页面不出现 `qsTr`；预览/控件新增 key 仅追加到 `i18n._MESSAGES` 的 en 与 zh-CN 两表。
- Reason: 保持 `i18n.py` 唯一翻译源，语言切换绑定自动重算；缺失 key 返回 key 便于测试发现漏翻；不引入 Qt i18n `.ts/.qm` 工具链。
- Alternatives: QML `qsTr` + Python `tr` 双源（被迁移文档明确拒绝）；在 QML 内维护翻译字典（重复且难测试）；仅用 `language` 属性绑定（需要逐处写绑定且易漏，`revision` 提供统一依赖）。
- Consequences: `i18n.py` 是脏文件，追加 hunk 需 C2 授权或用户先提交；`Tr` 在每次 `t()` 中读取 revision，用于建立 QML 依赖，成本可忽略。
- Owner: `qml_bridge/i18n_bridge.py`、`qml/Hek/Theme/Tr.qml`、`i18n.py`。

### D5: Hek.Controls/m3 最小控件门面与单框架门禁

- Choice: `Hek.Controls/qmldir` 将 `Button/IconButton/TextField/Card/Chip/Progress/ToolTip` 映射到 `m3/*.qml`；所有 `QtQuick.Controls.Material` import/附加属性只写在 `Hek/Controls/m3/*.qml`（使用 `Material.roundedScale`/`elevation` 或必要时 `Material` 样式）；控件样式全部来自 `Theme.palette/typography/shape/elevation/motion`，仅通过 props/intent signals 交互，不访问 `Hek.Bridge`/Python 对象；门禁脚本 `qml_gate_checks.py` 扫描新代码禁止直接/间接（import 语句文本）`PySide6.QtWidgets`、限制 Material import 目录、禁止页面 QML 硬编码 `#[0-9a-fA-F]{3,8}` 颜色与硬编码 `text:`/`label:`/`title:`/`placeholderText:` 字面量（必须为 `Tr.t(...)`、绑定或空串），并有正反例单测。
- Reason: 满足迁移文档第 1.2/1.3/3 节与 S1.5 要求，保证 S2 组件库建立在稳定门面上；静态门禁可本地运行并在 S10 接 CI。
- Alternatives: 让页面直接 import `QtQuick.Controls.Material` 并配置（破坏主题门面与未来主题扩展）；不写检查脚本只写文档（无法防止回归，不满足 S1.5 可执行验收）；在控件内硬编码中英文文案（违反 i18n 唯一源）。
- Consequences: m3 控件需要同时处理 Material 附加属性与显式 token 颜色；门禁对 QML 字面量的启发式检测需在测试中维护允许模式（如空串、`Tr.t` 调用、属性绑定），避免误报。
- Owner: `qml/Hek/Controls/**`、`src/hek_desktop/tools/qml_gate_checks.py`、`hek-desktop/tests/test_qml_gates.py`。

### D6: 预览器 mock/real 注入与隔离

- Choice: `qml_preview.py` 用 `QGuiApplication + QQuickStyle.setStyle("Material") + QQmlApplicationEngine`；`--mock`（默认）用 `MockPreviewData` 固定样例并通过独立 QSettings（临时/预览 scope）避免写真实用户配置；`--real` 使用真实 `ThemeBridge/I18nBridge/FontBridge/AppBridge` 与真实 QSettings scope 读取现有偏好并用真实常量/状态生成摘要；CLI 只作为 `hek_desktop.qml_preview:main` 开发入口，不加入 `pyproject.toml [project.scripts]`，不调用 `SingleInstanceGuard`/`ensure_guide`；提供 `create_preview_engine(context)` 供 `tools/qml_screenshots.py` 复用。
- Reason: 精确满足 S1.3 与验收命令；避免单实例锁/guide 副作用；可离屏驱动截图与单测；`--real` 在 S1 验证真实桥接与数据适配缝，后续 S5 复用同一入口注入真实业务 services。
- Alternatives: 直接把预览逻辑塞进 `app.py`（会破坏正式入口与单实例，且 S9 前禁止双 UI 切换）；只支持 mock（不满足"真实服务注入"要求）；让截图脚本直接硬编码 QML 字符串（与预览页漂移）。
- Consequences: 预览数据在 S1 仅主题/i18n/字体/常量级真实数据；若用户期望"真实服务"指完整 Chat/Settings 服务，需等到 S5 页面接入（已在范围中说明），不阻塞 S1 验收。
- Owner: `qml_preview.py`、`qml/pages/preview/**`、`qml/preview/PreviewWindow.qml`。

### D7: 截图基线、单测与验证入口

- Choice: `src/hek_desktop/tools/qml_screenshots.py` 设置 `QT_QPA_PLATFORM=offscreen`（若外部未设）与 `QT_QUICK_BACKEND=software`，复用 `qml_preview` 的 engine 构建，遍历 light/dark × en/zh-CN 通过 `QQuickWindow.grabWindow()` 输出 PNG（默认 `hek-desktop/tests/baseline/qml/`）+ `manifest.json`（sha256/尺寸/主题/语言/模式/时间），失败返回非零；单测 `python -m unittest discover -s tests -v` 在 `hek-desktop/` 下运行（`cd hek-desktop`），`test_qml_bridge.py` 用临时 QSettings 测纯桥接，`test_qml_gates.py` 用正反例测扫描器，`test_qml_preview.py` 仅做离屏加载/退出冒烟；`pyside6-qmllint -I src/hek_desktop/qml src/hek_desktop/qml`（确保直接不带 `-I` 的验收命令也可行，必要时通过 `qt.conf`/qmldir 解析）作为必跑检查。
- Reason: 提供可重复、可比较的 S1 基线并满足 S1.4 验收；离屏/软件后端避免依赖当前桌面会话/GPU；Python `unittest` 与仓库现有 Core 测试风格一致，不引入 pytest 依赖。
- Alternatives: 引入 pytest/PySide6 QML 测试框架（新依赖，超出范围）；不生成截图只手工检查（无法重复，不满足 S1 验收）；截图脚本依赖正式主窗口（受单实例锁/QWidget 影响）。
- Consequences: `hek-desktop/tests/` 是新建目录，需要 `tests/__init__.py` 或平铺 `test_*.py` 可被 `unittest discover -s tests` 发现；截图 PNG 产物是否入库需在任务中明确（基线生成到 `tests/baseline/qml/`，后续 S10 决定快照对比策略）；Windows 离屏软件渲染截图可能字体与实屏略有差异，但同一环境可重复。
- Owner: `src/hek_desktop/tools/qml_screenshots.py`、`hek-desktop/tests/**`。

### D8: S0 文档交付与脏工作区/版本口径

- Choice: S0 只新增/修改文档（`hek-desktop/CLAUDE.md`、`docs/desktop-v2-ui.md`、`docs/qml-migration-parity.zh.md`、`docs/qml-migration-baseline.zh.md`、`docs/qml-ui-migration.zh.md`）；基线记录实际工作区版本 `2.0.211`（并在文档中引用差异说明）而不是回退；对已存在的未提交非 QML 改动（含 `i18n.py`、`hek-desktop/pyproject.toml`、`hek-desktop/src/hek_desktop/__init__.py`、`hek-core/**` 等）不修改、不回退、不混入迁移提交；S1 若必须向脏 `i18n.py` 追加 key 或在脏 `pyproject.toml`/`__init__.py` 执行 Desktop 版本 bump，必须先获 C2 明确授权（推荐方案：S1 只对 `i18n.py` 做追加式修改、不触碰其既有 hunk；版本 bump 延后到用户提交现有改动后执行并记录为 S1 尾项偏差，或由用户先提交/暂存现有改动后按文档 bump）；QML package-data 按文档 S9.4 实施避免在本阶段触碰脏 `pyproject.toml`。
- Reason: 遵守用户已确认的"保留现有未提交改动不混入"选择与 S0 验收"无业务代码改动"，同时不让文档基线数值与真实工作区悄悄不一致。
- Alternatives: 强制要求用户先提交全部脏改动再开始（最干净但阻塞用户当前工作流）；把脏改动 stash/回退（用户已拒绝）；忽略脏文件直接按 `2.0.210` 记录（基线失真）；在 S1 内一并 bump（会混合用户改动，违背确认）。
- Consequences: S0 的 S0.4 检查结论是"迁移改动仅文档；已有非 QML 脏改动按既有状态保留并记录"；S1 的版本 bump 可能延后，需在交付说明中明确记录并由用户选择 C2 口径；`i18n.py` 追加需要小心 hunk 隔离，不改变用户已有 `workflow.agent.runtime_unavailable_reason` 内容。
- Owner: 文档任务（S0）+ `i18n.py`/版本收口任务（S1）。

## Verification Strategy

| Risk / acceptance criterion | Verification level | Exact command or evidence | Expected result |
|---|---|---|---|
| S0 冻结规则落地且仅文档改动 | manual / git | `git diff -- hek-desktop/CLAUDE.md docs/desktop-v2-ui.md docs/qml-ui-migration.zh.md` + `git status --short` 对照基线记录 | 冻结规则可查；S0 新增/修改仅文档文件，已有非文档脏改动未变化 |
| parity checklist 覆盖现有 UI 面 | manual review | 对照 `hek-desktop/src/hek_desktop/{windows,pages,components}` 文件清单与 `docs/qml-migration-parity.zh.md` | 清单覆盖所有现有 UI 文件/入口与验收维度，项可勾选 |
| 基线记录可重复且差异透明 | manual / shell | 按 `docs/qml-migration-baseline.zh.md` 的命令复跑静态指标；检查版本差异说明 | 静态指标与记录一致；版本差异、未实测项状态与复测步骤清楚 |
| qml_bridge 无 QtWidgets 依赖 | unit / import check | `python -c "import sys, hek_desktop.qml_bridge; print('PySide6.QtWidgets' in sys.modules)"`（在 `hek-desktop/src` 可导入环境） | 输出 `False`；`rg "PySide6\.QtWidgets" hek-desktop/src/hek_desktop/qml_bridge` 无结果 |
| DesignThemeRegistry 仅 m3 + 非法/未注册归一化拒绝 | unit | `cd hek-desktop && python -m unittest discover -s tests -v`（`test_qml_bridge.py`） | 全部用例通过：默认 m3、非法写回 m3、`setDesignTheme("unknown") is False`、available 仅 m3 |
| ThemeBridge 亮/暗与 QSettings 持久化、token 对齐 | unit | 同上；断言 `palette == LIGHT_M3/DARK_M3`、`typography/shape/elevation/motion` 键与 `tokens.py` 一致 | 全部通过；不使用真实用户设置文件 |
| I18nBridge/Tr 重绑与缺失 key 行为；FontBridge 缩放联动 | unit | 同上（`I18nBridge.setLanguage`/`revision`/`t`；`FontBridge.scale`/`ThemeBridge.typography`） | `revision` 递增、zh/en 文本来自 `i18n.py`、缺失 key 返回原 key、typography 随 scale 更新 |
| QML 模块与控件 qmllint | lint | `cd hek-desktop && pyside6-qmllint src/hek_desktop/qml`（必要时 `-I src/hek_desktop/qml`） | 退出码 0，无未解析模块/语法错误 |
| 单框架门禁规则（QtWidgets/Material/硬编码） | unit + script | `cd hek-desktop && python -m hek_desktop.tools.qml_gate_checks src/hek_desktop` + `test_qml_gates.py` | 当前代码零违规退出 0；反例测试能检出违规并返回非零 |
| 预览 mock 模式可启动/离屏冒烟 | smoke | `cd hek-desktop && python -m hek_desktop.qml_preview --mock`（交互窗口）或离屏由 `python -m hek_desktop.tools.qml_screenshots --out tests/baseline/qml`/`test_qml_preview.py` 驱动 | 加载 `PreviewWindow.qml` 无 QML 错误；`--mock`/`--real` 均能构建 context；无单实例副作用 |
| 截图基线生成 | script | `cd hek-desktop && python -m hek_desktop.tools.qml_screenshots --out tests/baseline/qml` | 输出 light/dark × en/zh-CN PNG 与 `manifest.json`（尺寸/哈希/时间/模式），退出 0 |
| 单框架验收命令集合 | full acceptance | `cd hek-desktop && python -m hek_desktop.qml_preview --mock`（手工可见）；`pyside6-qmllint src/hek_desktop/qml`；`python -m unittest discover -s tests -v`；`python -m hek_desktop.tools.qml_screenshots --out tests/baseline/qml`；`python -m compileall -q src/hek_desktop`；`python -m hek_desktop.tools.qml_gate_checks src/hek_desktop` | 全部通过；预览亮/暗正常、`design_theme` 仅 m3、截图基线生成 |
| 旧 UI 与 Core 不回归 | compatibility | `python -m unittest discover -s hek-core/tests -t hek-core -v`（Core 未改则确认通过）；`python -c "import hek_desktop.app"` 可导入（不在无显示环境启动） | Core 全部通过；旧入口可导入，`app.py` 未被改写为 QML 入口 |
| 版本 bump 仅 Desktop（按 C2 口径） | release | 若授权执行：`python scripts/bump_version.py --desktop`；`git diff -- hek-core` 不含版本改动 | 仅 Desktop patch 版本变化，Core 未变；若未授权则记录未 bump 偏差/待用户提交后执行 |

## Risks and Open Questions

| ID | Risk or question | Impact | Recommendation / mitigation | Blocks implementation? |
|---|---|---|---|---|
| R1 | 工作区已有未提交非 QML 改动与 `i18n.py`/`pyproject.toml`/`__init__.py` 等脏文件重叠；S1 需要向 `i18n.py` 追加 key，版本 bump 也需改版本文件 | 若不隔离会混合用户改动；若完全不动脏文件则 S1 文案/版本验收不完整 | 按 C2 确认：推荐允许对 `i18n.py` 做追加式修改（不动既有 hunk）并暂缓 bump；或用户先提交/暂存脏改动后再开始 S1 执行；package-data 延后 S9.4 | yes（需确认 C2） |
| R2 | 运行中的 Desktop 占用单实例锁，S0.3 的冷启动/首屏/对话切换/流式延迟/内存基线无法在本会话直接启动正式应用实测 | 基线动态性能项可能缺少数值，影响 S5 G1 对比 | 基线文档记录当前可采集静态指标与环境/版本差异，动态项给出可重复的隔离环境测量流程与待采集状态，不伪造数值；S5 前按流程补采并归档 | no（但需在验收说明中透明记录） |
| R3 | `theme/font_manager.py`/`fonts.py` 改为惰性 QtWidgets 导入可能影响旧 QWidget 启动时字体注册/QSS 刷新 | 旧 UI 回归风险 | 局部下沉 import、保持公开函数签名/解析逻辑不变；验证 `import hek_desktop.app`/Core 测试，必要时仅用 `QGuiApplication` 进行无 QWidget 的 screen 探测 | no（有兼容验证兜底） |
| R4 | `pyside6-qmllint` 对自定义模块 `Hek.Theme/Hek.Controls` 若未配置 import path 可能报未解析模块；文档验收命令未带 `-I` | 验收命令失败 | 通过 `qml/` 根目录放置 `qmldir`、脚本/README 记录 `-I src/hek_desktop/qml` 备选；如直接命令需 `-I` 才能解析，则在迁移文档验收记录注明实际命令或使用 `qt.conf`/环境变量配置 import path | no（可在实现中调整命令并记录） |
| R5 | Windows 离屏/软件渲染截图与真实桌面渲染可能有字体抗锯齿/高度细微差异 | 截图基线对比噪声 | 基线 manifest 记录后端与平台；后续 S10 采用同环境容差或功能对比；S1 只要求同环境可重复生成 | no |
| R6 | `hek_project_check` 当前因 `.hek/project` 7 个占位符 blocked，`agent-policy.yaml` 的 fast_test/test/build 未填 | 项目声明命令不完整，可能影响 gates/项目检查 | 不在本变更中改 `.hek/project/**`；验收命令直接按迁移文档执行并在报告注明 preflight 状态，提示用户在 Desktop 补齐项目事实 | no（已记录） |
| R7 | 门禁脚本对 QML "硬编码用户文案" 只能启发式检测（如 `text:` 字面量），可能漏检绑定表达式中的拼接字符串或误报 m3 组件内部 props 默认值 | 单框架门禁可信度 | 规则明确覆盖页面/preview 的 text/label/title/placeholder 等属性，允许 `Tr.t(...)`、属性绑定、空串；正反例单测固化；后续 S2/S10 可扩展 AST/规则 | no |

## Developer Confirmation

Implementation must not start until the developer explicitly confirms the material choices and all blocking questions are resolved.

- [ ] C1 Confirm the recommended architecture and component boundaries in D1–D7: `Hek.Bridge` singleton registration + `Hek.Theme`/`Hek.Controls` facades, `theme` package QtWidgets decoupling, `DesignThemeRegistry` only `m3`, `Hek.Controls/m3` Material isolation, dev-only `qml_preview.py` with `--mock`/`--real`, and `tools/qml_screenshots.py`/`qml_gate_checks.py` + `hek-desktop/tests/`.
- [ ] C2 Confirm dirty-worktree handling and version bump: allow additive edits to existing dirty `i18n.py` (append-only i18n keys, preserving existing hunks) and choose whether Desktop version bump (`python scripts/bump_version.py --desktop`, which touches dirty `hek-desktop/pyproject.toml` and `hek-desktop/src/hek_desktop/__init__.py`) is (a) deferred until user commits/stashes existing dirty changes (recommended to honor "保留不混入"), or (b) allowed on top of the dirty files; QML package-data is deferred to S9.4.
- [ ] C3 Confirm delivery/rollback and verification evidence: S0 docs-only first then S1 execution in task order, no `hek-core`/`services` changes, acceptance commands as listed (with `-I src/hek_desktop/qml` if qmllint requires), baseline records static data now and repeatable procedure for dynamic interactive metrics (R2), and no formal entry point or old UI removal in S1.
- [ ] C4 Resolve every item marked as blocking in Risks and Open Questions (currently R1/C2 blocking); confirm accepted residual risks R2–R7.
