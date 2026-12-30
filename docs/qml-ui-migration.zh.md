# HEK Desktop QML UI 迁移方案（单框架 / M3）

- 状态：进行中（S0–S1 已完成，REVIEW/SYNC 门禁通过并归档；下一步 S2）
- 日期：2026-12-30
- 适用范围：`hek-desktop` UI 层（Window / Page / Dialog / Component / Theme 绑定）
- 不适用范围：`hek-core` 业务逻辑、服务层 `services/` 的业务行为、存储格式、Core 契约
- 执行入口：切换到 Build 代理后，从 **S0** 开始逐项勾选执行；本文件是唯一迁移任务清单，不另起第二套 UI 任务列表
- 落库位置：`docs/qml-ui-migration.zh.md`（执行 S10 时同步把 `docs/desktop-v2-ui.md` 改为目标 QML 规范）

---

## 1. 硬约束与冻结规则

1. **立即冻结旧前端页面开发**（自本文件确认起）：
   - 禁止新增 `QWidget` 页面/对话框/组件、禁止扩展 `ui/style.py` QSS 规则、禁止新增 `QSettings` 外观相关 UI 控件。
   - 旧 UI 仅接受**阻断性缺陷/安全修复**；所有修复需在完成记录中标注「旧 UI 冻结期例外」，且不新增界面。
   - 新 UI 需求直接从 QML 目标开始，不再先做 Widget 版本。
2. **UI 唯一框架 = QML（Qt Quick / QML + PySide6）**：
   - 迁移完成后，UI 层不保留任何 QML+QWidget 混用形式（禁止 `QQuickWidget` 嵌 QWidget、禁止 QWidget 页面里嵌 QML 页面）。
   - 不引入 Vue/React、Electron/Tauri、多套 Controls 风格并用。
   - 允许的 Qt 配套模块：`QtQuick`、`QtQuick.Controls`、`QtQuick.Layouts`、`QtQuick.Dialogs`、`QtQuick.Effects`、`QtQuick.Shapes`、`QtQuick.VectorImage`、`QtWebEngine`（仅 Markdown 阅读器 QML `WebEngineView`），以及现有 `PySide6-WebEngine`。
3. **主题语言固定为 Material 3（M3）**：
   - 设计 token 唯一来源继续是 `hek-desktop/src/hek_desktop/theme/tokens.py` 中的 `LIGHT_M3`/`DARK_M3` 及排版/形状/高度/动效 token；迁移只增加 QML 桥接，不复制第二份调色板到 QML 页面。
   - QML 基础控件使用 Qt Quick Controls 的 Material Style，但**页面禁止直接依赖 `QtQuick.Controls.Material` 附加属性或硬编码颜色/字号**；页面只依赖稳定的 `Hek.Theme` / `Hek.Controls` 门面。
4. **主题设置预留切换口径**：
   - 现有外观模式 `theme = light | dark` 保留（QSettings 键 `theme`）。
   - 新增设计主题键 `design_theme`（QSettings，默认 `m3`，非法值归一化为 `m3`）。
   - 引入 `DesignThemeRegistry`：注册项 `{id, label_key, tokens, qml_module}`，当前只注册 `m3`。`ThemeBridge` 向 QML 暴露 `mode`、`designTheme`、`availableDesignThemes`、`palette`、`typography`、`shape`、`elevation`、`motion`、`scale`。
   - 主题设置在 S6 加入「设计主题」选择器，选项来自 registry；当前只有 Material 3（单选项不可选/显示当前值）。未来新增主题 = 注册 token 集 + 同门面 QML 模块 + i18n 名称，设置 UI 自动出现，无需改页面。若切换需要重建 QML 引擎/重启窗口，在设置页提示并在实现中允许。
5. **后端原样复用**：23 个 Qt-free services 不改业务逻辑；现有 controllers 拆为 Python 桥接/Model + QML 视图。`async_task.submit` 单调序列 token 机制保留。
6. **版本**：只改 Desktop 时用 `python scripts/bump_version.py --desktop`；不得 bump Core。
7. **无并行 UI 运行**：开发期用 QML 预览器（mock/真实服务均可）验证页面，正式包在任一时刻只运行一种 UI；切换时一次性替换并删除旧页面，不做运行时双 UI 开关。

---

## 2. 目标架构

### 2.1 目录

```text
hek-desktop/src/hek_desktop/
  app.py                         # 切到 QGuiApplication + QQmlApplicationEngine（S9）
  qml_bridge/                    # 新：Python → QML 桥接
    app_context.py               # engine 启动、注册上下文/单例、theme 选择
    theme_bridge.py              # ThemeBridge + DesignThemeRegistry
    i18n_bridge.py               # 现有 i18n.py 包装
    font_bridge.py               # 现有 font_manager 包装
    models/                      # QAbstractListModel 适配器
    controllers/                 # 旧 controllers 的桥接/状态编排
  qml/
    main.qml                     # ApplicationWindow 壳
    Hek/Theme/                   # Hek.Theme：主题门面与 M3 实现
    Hek/Controls/                # Hek.Controls：统一业务组件门面
    Hek/Controls/m3/             # M3 实现（唯一允许出现 Material 附加属性的目录）
    pages/workspace_chat/        # 工作台
    pages/settings/              # 设置
    pages/onboarding/            # 初始化向导
    dialogs/                     # 请求/确认/知识/技能/Gates 对话框
    resources/                   # 图标、SVG、字体（复用现有 assets）
  qml_preview.py                 # 开发预览器（仅开发，不是正式入口）
  tools/qml_screenshots.py       # 可选：离屏/截图脚本（S1 起）
  assets/                        # 现有字体/图标/WebEngine Markdown 资源保留
```

- `pyproject.toml` 增加 QML 资源 package-data（`qml/**/*.qml`、`qmldir`、QML 主题模块资源），不引入 C++/CMake 构建。
- 每个 QML 模块带 `qmldir`；通过 `engine.addImportPath(qml_root)` 导入，不在 QML 里写机器绝对路径。

### 2.2 桥接规则

- Python 侧：`qml_bridge/` 只使用 `PySide6.QtCore`/`QtQml`/`QtGui`（必要），**禁止 import `PySide6.QtWidgets` 新代码**；`services/` 保持不变。
- 注册方式：优先 `setContextProperty`/`qmlRegisterSingletonInstance` 暴露 `Theme`、`I18n`、`Font`、`App`、各 controllers 与 models；接口用 `@Slot`/`Property(..., notify=...)`、`Signal`。
- 列表数据：统一 `QAbstractListModel` + roles 增量更新；禁止每次刷新 `model = []` 重置或把整颗列表 dict 给 QML；delegates 的 `modelData` 用 role。
- 高频流式（聊天/agent 输出）：Python 侧按 **~50ms 合并批量**一次 `dataChanged`/角色更新，禁止逐 token 触发；不可见面板/页面用 `Loader` 延迟创建。
- 异步：沿用 `async_task.submit` + 单调 `seq`；桥接对象在结果返回时检查 `seq`，过期丢弃；`on_leave`/切换取消逻辑保留。
- 纯 QML 视图不调用服务；组件只发意图信号（如 `send_requested`、`retry_requested`）；导航/持久化/服务调用由 Python controllers 或页面桥接负责。
- Markdown 富阅读：使用 QML `WebEngineView`（`QtWebEngine` QML 模块，`QtWebEngineQuick.initialize()` 按 Qt 要求初始化）；离屏冒烟不实例化 WebEngine。禁止 `QQuickWidget`/`QWebEngineView` QWidget。

### 2.3 i18n / 字体 / 主题

- **i18n**：继续以 `hek-desktop/src/hek_desktop/i18n.py` 为唯一翻译源；新增 `I18nBridge(QObject)` 暴露 `language`、`revision`、`t(key)`。QML 使用 helper singleton `Tr`，`Tr.t("key")` 内部读取 `I18nBridge.revision`，切换 `language` 时触发 revision 改变从而自动重绑；不接受 QML `qsTr` 与 Python i18n 双源。禁止用户可见文案硬编码（预览用 key 也要过 i18n）。
- **字体/缩放**：继续由 `theme/font_manager.py` 管理；`FontBridge` 暴露 family/scale 并绑定到 `Theme.typography`/组件字号；不在 QML 页面硬编码像素，统一通过 `Hek.Theme`/`Hek.Font`。
- **M3 token**：`ThemeBridge` 从 `theme/tokens.py` 生成 QML 可读的 `palette`（`QVariantMap`，整图替换触发 notify）、`typography`、`shape`、`elevation`、`motion`；颜色 role 名沿用现有 token 键，不新增 M3 之外的颜色体系。
- **主题门面**：`Hek.Theme` 只暴露语义 token；`Hek.Controls` 内的组件读取 `Theme`，M3 实现目录内允许使用 `QtQuick.Controls.Material` 的 `Material.roundedScale`/`elevation`/样式配置。M3 初始由 `QQuickStyle.setStyle("Material")`/Material 导入生效。
- **未来源主题**：`DesignThemeRegistry` 当前仅 `m3`；`ThemeBridge.setDesignTheme(id)` 校验后写入 `design_theme`（后续切换可要求重建 engine）。`Hek.Controls` 是稳定门面，未来主题实现同门面模块，页面零改动。

---

## 3. 迁移步骤（逐项勾选）

每个步骤完成时：只 bump Desktop 版本（`python scripts/bump_version.py --desktop`），并运行该步骤验收命令。

### S0 冻结与基线（0.5–1 天）

- [x] S0.1 在仓库落地本迁移文档（`docs/qml-ui-migration.zh.md`），并在 `hek-desktop/CLAUDE.md`/`docs/desktop-v2-ui.md` 写明冻结规则：旧 UI 仅阻断缺陷/安全修复；新 UI 只写 QML。（2026-12-30 完成：两处文档均新增「QML UI migration freeze / 旧 UI 冻结规则」章节，含禁止新增 QWidget/QSS 扩展、旧 UI 仅阻断缺陷/安全修复并标注「旧 UI 冻结期例外」、新 UI 只写 QML、S9 前不删除旧 UI、唯一 token/i18n 来源与单框架门禁）
- [x] S0.2 盘点所有现有 UI 文件（QWidget 页面/对话框/组件/控制器/主题/i18n）并建 **功能等价清单（parity checklist）**：入口、按钮动作、快捷键、空/错/加载态、主题、语言、字号缩放、窗口几何、单实例参数、原生文件框、WebEngine 阅读器。（2026-12-30 完成：清单见 `docs/qml-migration-parity.zh.md`，覆盖 `windows/` 2、`pages/` 12、`components/` 43、`theme/` 6、`ui/` 7 与 `i18n.py`，并按 E/A/K/S/T/L/F/G/I/D/W 维度逐项可勾选；阶段顺序仍以本文档为唯一任务清单）
- [x] S0.3 记录基线：当前 Desktop 版本 `2.0.210`；冷启动耗时、首屏可交互耗时、对话切换、流式输出延迟、内存、窗口默认/最小尺寸、安装包大小、亮/暗截图（Windows + macOS；至少当前平台 + 对照）。基线写入检出/临时记录路径并在后续对比；不修改 Core。（2026-12-30 完成：基线见 `docs/qml-migration-baseline.zh.md`；实采工作区版本为 `2.0.211`，已在基线文档记录与 `2.0.210` 的差异来源（已有未提交非 QML 改动，保留不回退）；静态指标与环境/尺寸/QSettings 键已采集并可复跑，因运行中 Desktop 占用单实例锁，动态性能与亮/暗截图项标明「待采集」与可重复复测步骤，未伪造数值；Core 未改）
- [x] S0.4 冻结检查：`git status` 只含文档；后续 PR 模板/检查提醒「旧前端页面冻结，新 UI 用 QML」。（2026-12-30 完成：S0 轮次新增/修改仅文档文件 `hek-desktop/CLAUDE.md`、`docs/desktop-v2-ui.md`、`docs/qml-ui-migration.zh.md`、`docs/qml-migration-parity.zh.md`、`docs/qml-migration-baseline.zh.md`；工作区原有非 QML 未提交改动（`hek-core/**`、`i18n.py`、`pyproject.toml`、`__init__.py`、`agent_session_controller.py`、`schema.yaml` 等）按原样保留、不混入迁移改动；后续变更/PR 需在说明中提醒冻结规则）

**S0 验收**：冻结规则可查（`hek-desktop/CLAUDE.md`、`docs/desktop-v2-ui.md`）、parity checklist 完整（`docs/qml-migration-parity.zh.md`）、基线数据可重复（`docs/qml-migration-baseline.zh.md`，含版本差异与动态项待采集说明）；无业务代码改动。

---

### S1 QML 基础设施 + 主题/桥接骨架（2–3 天）

- [x] S1.1 新建 `qml/` 与 `qml_bridge/` 包骨架；`ThemeBridge`、`DesignThemeRegistry`（仅 `m3`）、`I18nBridge`、`FontBridge`、`AppBridge`（窗口信息/退出等最小能力）；注册到独立 QML 预览入口。（2026-12-30 完成：`qml_bridge/{design_themes,theme_bridge,i18n_bridge,font_bridge,app_bridge,app_context}.py` + `qml/Hek/Theme`、`qml/Hek/Controls/m3`、`qml/pages/preview`、`qml/preview`；`theme/font_manager.py`/`fonts.py` 改为函数内惰性 QtWidgets 导入并使用 `QGuiApplication` 探测，`import hek_desktop.qml_bridge` 不加载 `PySide6.QtWidgets`；注意 PySide6 6.12 下 `qmlRegisterSingletonInstance` 须在创建 `QQmlApplicationEngine` 前调用，已在 `create_preview_engine`/`app_context.py` 落实）
- [x] S1.2 移植主题门面：`Hek.Theme`（M3 tokens）+ `Hek.Controls/m3` 最小控件（Button、IconButton、TextField、Card、Chip、Progress、ToolTip）；亮/暗切换通过 `ThemeBridge.applyMode` 实时生效；`QSettings` 键 `design_theme` 默认 `m3` 读写与归一化；未注册主题 id 被拒绝并回退 `m3`。（2026-12-30 完成：`Theme`/`Tr` 门面与 7 个 m3 控件；仅 `m3` 注册，`applyMode` 写 `theme` / `setDesignTheme` 校验注册表并写 `design_theme`，非法持久化值归一写回 `m3`，未注册 id 返回 False 不写入；控件支持 `accessibleName`/键盘焦点/禁用态与意图信号，Material 附加属性仅在 `Hek/Controls/m3/`）
- [x] S1.3 开发预览器 `hek_desktop/qml_preview.py`（`python -m hek_desktop.qml_preview --mock` 可跑），支持 mock 数据与真实服务两种注入；开发预览器不是正式入口、不发布。（2026-12-30 完成：`python -m hek_desktop.qml_preview --help` 退出 0；`--mock` 使用独立预览 QSettings scope 与 mock 数据，`--real` 使用真实桥接/常量/i18n/主题/字体数据（S5 再接入业务 pages/services）；未注册正式 script、不触碰 `app.py`/单实例/`ensure_guide`；`i18n.py` 仅追加 `qml_preview.*`/`settings.design_theme_m3` 中英 key，保留既有 hunk）
- [x] S1.4 QML lint/测试脚本：`pyside6-qmllint` 检查 `qml/`；Python 侧单元测试 bridge/registry；截图脚本（如 `tools/qml_screenshots.py`）生成组件/主题基线；离线 CI 冒烟计划在 S10 接入。（2026-12-30 完成：`pyside6-qmllint -I src/hek_desktop/qml <全部 .qml 文件>` 退出 0；`python -m unittest discover -s tests -v` 25 项通过；`python -m hek_desktop.tools.qml_screenshots --out tests/baseline/qml` 生成 light/dark × en/zh-CN 4 张 PNG + `manifest.json`，同环境重复运行 sha256 一致）
- [x] S1.5 登记单框架门禁规则（后续 CI/审查使用）：禁止新代码 import `PySide6.QtWidgets`（仅旧 UI 过渡期已有文件）；禁止 `Hek.Controls/m3` 之外 import `QtQuick.Controls.Material`；禁止 QML 页面硬编码颜色/用户文案。（2026-12-30 完成：`tools/qml_gate_checks.py` + `tests/test_qml_gates.py`；`docs/desktop-v2-ui.md` 新增「S1.5 单框架门禁规则」章节；当前实现 0 违规，反例可检出）

**S1 验收命令/检查**：
```bash
cd hek-desktop
python -m hek_desktop.qml_preview --mock
pyside6-qmllint src/hek_desktop/qml
python -m unittest discover -s tests -v   # 若尚无 tests，添加并说明
```
- 预览窗口在亮/暗下正常，`design_theme` 设置可存取且仅 `m3` 生效；截图基线生成。

**S1 验收记录（2026-12-30）**：
- 预览 smoke：交互窗口命令在当前无头 Agent 环境未手工目视；由 `tests/test_qml_preview.py` 与截图脚本在 `QT_QPA_PLATFORM=offscreen` + `QT_QUICK_BACKEND=software` 下驱动 `--mock`/`--real` 上下文并 `grabWindow()` 验证（无 QML 警告、亮/暗与 en/zh-CN 切换正常）。`python -m hek_desktop.qml_preview --help` 退出 0。
- qmllint：本机 `pyside6-qmllint`（Qt 6.12）不接受目录参数（对 `src/hek_desktop/qml` 报 `Failed to open file`）；实际执行 `pyside6-qmllint -I src/hek_desktop/qml <全部 .qml 文件>`（PowerShell 枚举 `Get-ChildItem -Recurse src/hek_desktop/qml -Filter *.qml`）退出 0，仅有自定义模块/未限定访问警告（`Hek.Bridge` 为 Python 动态单例、未生成 qmltypes）。已记录为 design R4 口径。
- 单测：`cd hek-desktop && python -m unittest discover -s tests -v` → 25 tests OK；`python -m unittest tests.test_qml_gates -v` → 4 tests OK。
- 截图基线：`tests/baseline/qml/{preview-light-en,preview-light-zh-CN,preview-dark-en,preview-dark-zh-CN}.png` + `manifest.json`；两次运行 sha256 一致。
- 静态/门禁：`python -m compileall -q src/hek_desktop` 退出 0；`python -m hek_desktop.tools.qml_gate_checks src/hek_desktop` 0 违规退出 0；`python -c "import sys; import hek_desktop.qml_bridge; print('PySide6.QtWidgets' in sys.modules)"` 输出 `False`。
- Core 回归：`python -m unittest discover -s hek-core/tests -t hek-core -v` → 425 tests OK，`hek-core` 未改动；`python -c "import hek_desktop.app"` 可导入。
- 版本 bump（design C2 推荐口径）：工作区当前 `python scripts/bump_version.py --show` 一致——Desktop `2.0.211`（相对 HEAD `2.0.210` 已 bump），Core `2.0.129`（由工作区已有并发非 QML 改动带入，非本变更执行）；`hek-desktop/pyproject.toml` 与 `src/hek_desktop/__init__.py` 已含 `2.0.211`，本变更不再重复执行 `--desktop`（否则会跳到 `2.0.212`）；QML package-data 按文档 S9.4 延后；本轮未改 `hek-core` 版本。
- REVIEW/SYNC 与归档（2026-12-30）：`hek_gates_run(stage=review, tier=normal, change_id=qml-ui-migration-s1)` 与 `stage=sync` 均 `status=passed`（`hard_failures=0`；`common.secrets-scan` 在 `.hek/project/gates.yaml` 应用 `changed_only: true` 后通过；13 条 `common.diff-quality` 软告警）；`review-reflection.json` 的 `reviewed_digest` 已核对与最终评审报告摘要绑定（`sha256:0dad50bf...`）；delta specs 已同步到 `openspec/specs/qml-migration-freeze`、`openspec/specs/qml-ui-foundation`，变更已归档到 `openspec/changes/archive/2026-12-30-qml-ui-migration-s1/`。

---

### S2 设计系统与通用组件（2–3 天）

- [ ] S2.1 建 `Hek.Controls` 完整基础组件：Dialog/Popup、Menu、Tabs、ComboBox、CheckBox/RadioButton/Switch、Slider、ScrollBar、Divider、Badge、Tag、Tooltip、Toast/Snackbar、空/加载/错误状态、文件/目录选择（`QtQuick.Dialogs` 或 Python 调原生）。
- [ ] S2.2 建业务基础组件（无服务依赖，只附加属性/意图）：推送按钮、图标、标题栏、页头、卡片、列表行、状态徽标、表单行、终端无（桌面无终端）。
- [ ] S2.3 组件画廊 `qml/gallery/`（开发用）与截图；键盘焦点/Tab 顺序/Escape/Enter 行为、中文/英文文案 key、亮/暗、字号缩放通过。
- [ ] S2.4 校验资源复用：现有字体、图标（SVG/PNG）、`assets/fonts` 仍可用；不新增第三方 QML 组件库依赖（除非单独决策并写入本文件，禁止混用 Controls 风格）。

**S2 验收**：画廊在 Windows/macOS（至少当前平台）渲染正常、`pyside6-qmllint` 通过、组件无硬编码文案/颜色、无 `QWidget` 依赖。

---

### S3 应用外壳（2 天）

- [ ] S3.1 重写应用壳 `main.qml`：无边框窗口阴影/圆角（M3 elevation 3 等效）、自定义标题栏拖动/双击最大化、最小化/最大化/关闭、窗口图标、窗口尺寸/位置/最大化状态持久化（`QSettings`）。
- [ ] S3.2 工作台顶栏：工作区标题、状态/版本文本、刷新（含 spinner）、操作栏（Markdown 文档切换、Settings）；侧栏折叠按钮/动画宽度；状态栏。
- [ ] S3.3 `AppBridge`：`handle_external_args`、单实例消息转发、窗口控制动作；`single_instance.py` 保留；`platform_support.py` 保留。macOS 标题栏/菜单在没有原生支持前提供最小等效。
- [ ] S3.4 从预览器验证最大/最小/恢复、1366×768、1080p、1440p@150%、4K 下的字号缩放与最小窗口约束。

**S3 验收**：窗口操作用例等价；截图对比；不引入 `QWidget`。

---

### S4 Gates / 只读输出 / 通用对话框基础（1–2 天）

- [ ] S4.1 `OutputLogPanel` 等效 QML 组件（`ListView`/`TextArea` 只读、可展开）；供 onboarding/upgrade 复用。
- [ ] S4.2 `ConfirmDialog`（替代 `QMessageBox`，返回意图信号）；通用 Popup/Dialog 定位、焦点、Esc、遮罩、语言切换。
- [ ] S4.3 `GatesPanel`/`GatesRunPanel`/`CatalogText`/信息/参数/自定义 gate 对话框 QML 化；保持现有 `GatesController` 逻辑。
- [ ] S4.4 `MarkdownReader` 的 QML `WebEngineView`：加载 `render_rich_markdown()` 的 HTML 与 `assets/markdown/rich-viewer.css/js`，具备文件抽屉、缩放、外部链接、相对链接导航、加载/空/错状态；`QTextBrowser` 回退不再使用 QWidget（可保留 WebEngine 不可用时纯文本降级 QML `Text`）。

**S4 验收**：Gates/输出日志/确认对话框/阅读器等价清单逐项通过；阅读器 GFM、高亮、KaTeX、Mermaid、TOC、图片灯箱、复制按钮行为对照旧版。

---

### S5 工作台（最高风险，5–7 天分三小步）

- [ ] S5.1 工作台布局：左侧会话列表（按项目分组、展开/收起动画、折叠 rail、右键菜单、Delete+Confirm）、中间 AgentDock feed、右侧 SessionWorkspacePanel；`ConversationListModel`、`ChatFeedModel`、`SessionInsightModel`；`Loader` 延迟页面；宽度/持久化设置复用现有 key。
- [ ] S5.2 对话与 Bridge 接入：预览器可注入真实 services；切换会话/后台 turn/回放事件/AgentDock 各类卡片（user/agent/activity/question/gate/stream/error/thinking）与 SessionWorkspacePanel 分页/过滤/折叠状态；复制旧版行为并核 parity 清单；性能修复：增量模型 + 50ms 流式合并 + delegate 不调用 Python 循环。
- [ ] S5.3 Composer 与交互：四行输入、发送/停止、权限模式切换、Agent selector、`+` 技能/HEK/权限分类 accordion（动作目录、标签、搜索/选择）、pending permission prompt 内嵌 composer、回复 Markdown 渲染（会话内 Markdown 用 QML 富文本或降级方案，明确与阅读器差异）；`+` 目录从 `chat_actions_service` 异步加载、过期丢弃、语言切换重载。
- [ ] S5.4 New conversation dialog：默认工作区/已有项目/目录浏览/Agent/权限模式/首条消息、错误态、异步、`create_requested(dict)`、Plan→Confirm→Apply 行为保持；`ConfirmDialog` 复用。
- [ ] S5.5 **性能卡点 G1**：真实服务 + 真实聊天流对比 S0 基线（冷启动、切页、首条流式内容出现、持续流式帧/卡顿、内存）；若启动/切页/流式不达标，先修模型/刷新合并，禁止扩大后续页面范围。记录结果到迁移文档/PR。

**S5 验收**：工作台全量交互 parity checklist 通过；G1 性能达到 S0 约定预算（默认不劣于基线，流式延迟不高于基线 +20ms，内存不高于基线 +10%；例外需记录批准）；无 QWidget 页面。

---

### S6 设置与知识/技能管理（3–4 天）

- [ ] S6.1 设置对话框 QML：左侧导航 + 章节切换；Global（语言、外观 light/dark、**预留设计主题 `designTheme` 选择器**、字体/字号缩放）、Workspace、Gates、Skills、Knowledge 章节；所有设置持久化与实时生效保持（`theme`/`design_theme`/font/language 的 QSettings 行为对齐）。
- [ ] S6.2 Skills：内置/导入列表、启停、移除确认、导入流程（zip/folder → plan 预览 → apply 回执 → reload）、环境变量表单/保存/启用/禁用、draft 卡（skill_draft 事件）、更新对话框（编辑/替换、diff/预览/确认）、Skill 状态与错误显示；保持 `SkillsController` 异步序列语义与 Skills 变更通知。
- [ ] S6.3 Knowledge：列表/搜索/过滤、详情/元数据/正文 Markdown 预览、编辑器（实时预览/校验）、保存确认、全局/项目 scope 切换；保持 `KnowledgeController` 异步序列与知识条目行为。
- [ ] S6.4 Gates 设置章节与保留的 Workspace 只读提示；技能/知识/设置对话框全部 `Dialog`/`Popup` 语义，焦点陷阱、Esc、Tab 顺序、中文/英文动态重绑。
- [ ] S6.5 主题设置契约实现核对：切换亮/暗实时生效；`design_theme` 仅 `m3` 生效；后续主题注册步骤写入文档（供未来）。

**S6 验收**：设置全部条目/操作 parity；导入/更新/保存/删除走现有 Plan/Confirm/Apply/Receipt 行为未变；切换语言后所有 QML 弹窗文案即时更新（无残留旧语言）。

---

### S7 请求宿主、Desktop 请求与结构化提示（2 天）

- [ ] S7.1 `ChoiceDialog`/结构化请求对话框（`confirm`/`single`/`multi`，min/max、自定义输入、`allow_custom`、校验/超时/取消）QML 化；`kind` 扩展注册表保持。
- [ ] S7.2 `PromptHost`/Onboarding 相关的请求过滤与显示：按会话过滤、同会话最多一个、answered/cancelled/expired 写回、永不自动选择；与 `DesktopRequestService` 对接。
- [ ] S7.3 `agent.normalize` 对话框（按 agent/category/status/target 分组、Confirm/Ignore、忽略仅当前版本说明）：全部 QML。
- [ ] S7.4 复用 S2 对话框组件，保持 controller 逻辑不变；性能不显著增加启动时间（懒加载）。

**S7 验收**：请求语义/权限/自定义输入/过期/取消 parity；操作后回执/状态与旧版一致。

---

### S8 Onboarding 向导与初始化/升级流程（2–3 天）

- [ ] S8.1 Onboarding Wizard（步骤：inspect/configure/review/integrating/complete 的 UI 与状态机）QML 重写；Stepper、AgentRunMonitor、OutputLogPanel、错误/重试/取消、状态持久化与 `onboarding_service` 对接。
- [ ] S8.2 Onboarding 各步骤对应 `AgentRunMonitor` 流式事件与用户 prompt 宿主复用 S7；完成跳转/接收方行为保持。
- [ ] S8.3 盘点并迁移其他仍存在的 QWidget 向导/结果页（升级、修复、卸载、维护），在 S0 parity 清单中标明；若无 UI 仅服务，记录「无 UI 需迁移」并关闭项。
- [ ] S8.4 检查 `main_window` 之外旧 Windows 代码：窗口几何、`QSettings` 键、图标应用、单实例保证全部在 QML 入口保留。

**S8 验收**：新项目 onboarding 全流程手动等价走通（在临时项目/隔离环境，不改真实项目）；状态文件/Core 调用/错误展示一致；不使用旧 Widget 向导。

---

### S9 一次性切换、删除旧 UI（1–2 天）

- [ ] S9.1 `app.py` 切到 `QGuiApplication` + `QQmlApplicationEngine`；按 Qt WebEngine Quick 初始化顺序设置（若用到），加载 `qml/main.qml`；应用图标/组织名/应用名/字体注册/`ensure_guide()`/单实例守卫语义保持。
- [ ] S9.2 删除旧 QWidget UI 代码与资源：`windows/main_window.py` 旧壳、`windows/` 旧窗口、`components/**` 旧 QWidget、`pages/workspace_chat_page.py` 等 QWidget 页面、`ui/style.py`、`ui/widgets.py`、QSS 样式与旧 `theme/` 中仅 QSS 使用的部分、废弃的 `markdown_message.py`/`markdown_reader.py` 中 QWidget 版本（按实际 import 核对）一起删除；保留 services、tokens/fonts/icons、markdown 渲染与资源、platform/single_instance/async_task。
- [ ] S9.3 清理 `theme/manager.py` 对 QSS refresh 的调用，统一通过 `ThemeBridge` 通知；旧 `ui/` 仅保留不依赖 QWidget 的纯 Python 工具（若有），否则删除。
- [ ] S9.4 `pyproject.toml` 增加 QML package-data；安装/打包（PyInstaller 等现有脚本）确保 QML 模块、qmldir、字体/SVG/资源被收集；不引入新运行时依赖/不新增 Node/Rust/C++ 构建。
- [ ] S9.5 验证去除 `PySide6.QtWidgets` import（迁移后除兼容旧入口遗留 0 处）：全套 UI QML 加载、预览器不再需要、单实例场景、两平台窗口构建。

**S9 验收**：同一构建中只有 QML UI；`python -c "import hek_desktop.app"` 无 QWidget 页面导入；不再存在可启动的旧 UI；安装/打包包含 QML 资源；版本 bump。

---

### S10 验证体系、CI 与规范固化（1 天）

- [ ] S10.1 更新 CI desktop-gui 任务：安装依赖后 `pyside6-qmllint src/hek_desktop/qml`；Python bridge 单测；离屏 QML 窗口冒烟（`QT_QPA_PLATFORM=offscreen` + 软件后端如 `QT_QUICK_BACKEND=software`，验证加载 `main.qml` 和关键上下文；WebEngine 不纳入离屏冒烟或需单独平台验证）；退出/退出后无崩溃。
- [ ] S10.2 新旧对比验收：S0 parity checklist 全项、性能基线对比、安全（QML 不加载远程 URL/不暴露任意文件访问；bridge 入参校验沿用现有服务边界）、可访问性基础（焦点/Tab/文本对比度）记录为完成证据。
- [ ] S10.3 文档：把 `docs/desktop-v2-ui.md` 重写为 QML 分层规则（Theme / `Hek.Controls` 组件 / Pages / Bridges / Services；组件 emit 意图信号；页面不调用服务；无硬编码文案/颜色；模型增量更新；Loader 延迟；`Hek.Theme` 唯一主题门面与未来主题注册步骤）；更新根 `CLAUDE.md` 中 Desktop 架构/规则描述（i18n 绑定、async、无 QWidget、主题设置预留）；保留迁移记录。
- [ ] S10.4 清理临时预览/截图 fixture 的发布风险（仅开发）；检查仓库无残留旧 QSS/废弃资源引用；Core 测试仍全部通过。
- [ ] S10.5 最终版本 bump：`python scripts/bump_version.py --desktop`；检查 Core 未变。

**S10 验收命令**：
```bash
python -m unittest discover -s hek-core/tests -t hek-core -v
python -m compileall hek-desktop/src/hek_desktop
pyside6-qmllint hek-desktop/src/hek_desktop/qml
# + 新增 bridge 单测
# + CI 离屏 QML 窗口冒烟脚本命令（S10 写入 CI 后可直接本地运行）
```

---

## 4. 每步通用验收口径

- **功能等价**：S0 parity checklist 对应项勾选；任何未解释的行为差异不得进入 S9 切换。
- **主题**：所有页面亮/暗 + 语言切换（zh/en）+ 字号缩放 + 至少 1366×768 与当前主屏尺寸检查；无硬编码用户文案/颜色/字号。
- **性能**：S0 基线；页面加入后测启动/切页/流式/内存；不达标先在 QML 侧修复（模型增量、合并刷新、Loader、减少绑定循环），不退回 Widget 混用。
- **单框架门禁**：`PySide6.QtWidgets` 新代码 0；`QtQuick.Controls.Material` 仅在 `Hek.Controls/m3` 内；QML 无 React/Vue/第三方组件库静默引入。
- **服务不动**：不修改 `hek-core`；Desktop 仅改 UI 与桥接；每步 bump Desktop 版本。
- **安全**：QML 不加载远程 URL；文件访问通过现有 services 边界与参数校验；WebEngine 设置沿用本地内容/禁新窗口口径。

## 5. 主题切换预留实现步骤（S6 写入，未来执行）

1. 新建主题目录 `qml/Hek/Controls/<id>/` 与 token 集，注册到 `DesignThemeRegistry`（含 `label_key`）。
2. 保持 `Hek.Controls`/`Hek.Theme` 门面 API 不变；新增主题翻译键。
3. `ThemeBridge.setDesignTheme(id)` 校验白名单；启动读取 `design_theme` 选择主题模块/Controls 风格，必要时重建 QML 引擎或提示重启窗口。
4. 设置页设计主题选择器自动列出 registry 选项；不修改任何页面。

## 6. 执行顺序

`S0 → S1 → S2 → S3 → S4 → S5(G1) → S6 → S7 → S8 → S9 → S10`

每个步骤必须在验收通过后再进入下一步；G1（S5.5）不通过时停止并修复，不推进到设置/向导；S9 前不得删除旧 UI 源码（避免不可回退），但旧 UI 编辑受 S0 冻结规则约束。
