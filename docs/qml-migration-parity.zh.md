# HEK Desktop 现有 UI 功能等价清单（Parity Checklist）

- 状态：S0.2 已建立（2026-12-30）
- 依据：`docs/qml-ui-migration.zh.md`（唯一迁移任务清单，阶段顺序以该文档为准；本文件只跟踪「等价项是否核对」，不形成第二套阶段任务列表）
- 盘点范围：`hek-desktop/src/hek_desktop/{windows,pages,components,theme,ui}` 与 `i18n.py`（盘点到 2026-12-30 工作区 HEAD `dd8a95a` + 已有未提交改动）
- 使用方式：后续每个阶段完成对应页面/对话框/组件迁移后，逐项核对并勾选对应条目；未勾选或未解释的差异不得进入 S9 切换。

## 验收维度代码

| 代码 | 维度 |
| --- | --- |
| E | 入口/导航路径 |
| A | 按钮/动作与意图信号 |
| K | 快捷键（Quit、Enter/Escape、Tab 焦点顺序） |
| S | 空 / 错误 / 加载态 |
| T | 主题（light/dark，token 来自 `theme/tokens.py`） |
| L | 语言（en / zh-CN，动态重绑，文案来自 `i18n.py`） |
| F | 字号缩放（`font` / `font_scale` + 分辨率分级，`theme/font_manager.py`） |
| G | 窗口几何（默认/最小尺寸、阴影边距、持久化键） |
| I | 单实例参数（`single_instance.py`、外部参数转发） |
| D | 原生文件/目录选择框（`QFileDialog`） |
| W | WebEngine 阅读器（`WebEngineView`、GFM/高亮/KaTeX/Mermaid/TOC/图片灯箱/复制） |

每个条目以 `- [ ]` 勾选，格式：`文件` — 目标阶段；入口/动作/快捷键；状态；维度备注。

## 1. Windows（窗口壳与生命周期）

- [ ] `windows/main_window.py` — 目标阶段 S3（窗口壳/标题栏/顶栏/状态栏）+ S9（入口切换）
  - E/A：应用启动后直接进入工作台（`PageKey.WORKSPACE_CHAT`）；窗口标题栏自定义（最小化/最大化/还原/关闭、拖动、双击最大化）；Quit 动作（`QKeySequence.StandardKey.Quit`，Ctrl+Q）；无 File 菜单/无 logo；顶栏刷新、Markdown 文档、Settings、侧栏折叠/工作台/会话面板切换；状态栏。
  - K：Quit（StandardKey.Quit）；标题栏按钮点击；Escape 关闭对话框由组件各自处理。
  - S：preflight 进行中禁用聊天并显示重试错误；窗口最大化/全屏时阴影边距为 0。
  - T/L/F/G：主题由 `theme_manager` + QSS 刷新，迁移后改 `ThemeBridge`；启动读取 `language`/`theme`/`font`/`font_scale`/`agent_language`/`last_workspace_id`；字号缩放应用到窗口默认/最小尺寸并 clamp 到可用屏幕；`window/geometry`、`window/splitter_sizes` 持久化；`DEFAULT_SIZE=(1236,836)`、`MINIMUM_SIZE=(1016,696)`、`_SHADOW_MARGIN=28`、`_SHADOW_ELEVATION=3`。
  - I/D/W：启动参数/单实例转发由 `app.py` + `single_instance.py` 处理，S9 时在 QML 入口保留；本文件不直接调 `QFileDialog`/WebEngine（由页面承载）。
- [ ] `windows/__init__.py` — 目标阶段 S9（随旧窗口壳删除，确认无公开导出依赖）

## 2. Pages（页面与控制器）

- [ ] `pages/workspace_chat_page.py` — 目标阶段 S5（工作台布局/工作区面板宽度持久化）
  - E/A：工作台唯一堆叠页：左侧会话历史、中间 `AgentDock`、右侧 `SessionWorkspacePanel`，右侧 Markdown 阅读器；侧栏折叠/展开、右侧面板宽度拖动（280–540 设计 px、聊天区至少 360、悬停/拖动 pill、折叠时隐藏手柄）。
  - K：Tab 焦点顺序、Enter 发送/确认、Escape 关闭弹出菜单；文本输入框不吞 IME。
  - S：空会话/空历史、preflight 失败重试、加载 spinner、删除会话确认。
  - T/L/F/G：亮/暗切换与语言切换后 `retranslate()`；字号缩放联动；`window/workspace_panel_width` 持久化；1366×768/1080p/1440p@150%/4K 最小宽度约束。
  - D/W：无直接文件框；打开 Markdown 阅读器时承载 WebEngine（转由 `markdown_reader.py` 核对）。
- [ ] `pages/base_page.py` — 目标阶段 S5/S9（`Page` 生命周期 `on_enter`/`on_leave` 语义保留到 QML 页面桥接，旧类随 S9 删除）
- [ ] `pages/workspace_chat_controller.py` — 目标阶段 S5.2/S5.3/S5.4（会话创建/切换/回放、发送/停止、权限模式、Agent 选择、`+` 动作目录、Markdown 渲染调度、异步序列 token）
  - A：新建会话（默认工作区/已有项目/目录浏览/Agent/权限模式/首条消息）；发送/停止；权限模式切换（`approve-all`/`approve-reads`/`deny-all`）与 Agent 选择（`agent.select.plan/apply`）；`+` 技能/HEK/权限分类目录（异步、过期丢弃、语言切换重载）；删除会话确认；附件/预览打开。
  - K：Enter 发送、Shift+Enter 换行、Escape 取消编辑/关闭菜单；D：`QFileDialog.getExistingDirectory` 选择项目目录。
  - S：preflight 未成功时禁用聊天、积压首条消息并失败重试释放；异步加载/错误/空列表态。
  - T/L/F/G：会话内 Markdown 富文本随主题/字号更新；语言切换后动作目录与错误文案重载；右侧面板宽度持久化。
- [ ] `pages/project_hub_controller.py` — 目标阶段 S5/S8（preflight 编排、`ProjectEventHub` 绑定、全局会话存储与默认工作区解析）
  - A：自动 HEK preflight（迁移→onboarding→kit 升级→repair→active-agent 规范化）、工作区 scope 解析、默认工作区目录创建、已存在项目发现；单例/多仓库计划形态；不做 UI 文案硬编码。
  - S：preflight 失败错误态与重试；加载态；无项目/未初始化项目空态。
  - I：`last_workspace_id` 恢复；工作区绑定同步；不启动额外进程或单实例副作用。
- [ ] `pages/agent_session_controller.py` — 目标阶段 S5.2/S7（结构化 Agent 会话控制器）
  - A：创建 Desktop session、运行 turn、轮询 `user.prompt`/`agent.permission` 请求、流式输出、应用 `TurnResult` 最终回答；工具调用/权限请求渲染；取消/停止语义。
  - S：驱动不可用/超时/错误/空回复文案（`workflow.agent.runtime_unavailable_reason` 等）；加载/运行中状态。
  - T/L/F/G：无直接 UI；经 `AgentDock`/`SessionWorkspacePanel` 呈现，语言切换随宿主重绑。
- [ ] `pages/conversation_runtime.py` — 目标阶段 S5.2（每会话独立 `ConversationDock` 状态，切换会话不停止后台 turn，切换回复放事件/恢复 live 输出块）
- [ ] `pages/gates_controller.py` — 目标阶段 S4.3（保留逻辑，UI 由 QML Gates 页面承接）
  - A：全局/项目 gate 管理、catalog、自定义 gate 增删改、参数编辑、运行 gate 与报告历史；Plan/Confirm/Apply 语义。
  - S：加载/空/错误/运行中状态；失败诊断展示。
- [ ] `pages/settings_dialog_controller.py` — 目标阶段 S6.1/S6.5（设置持久化与实时生效）
  - A：语言（`language` + `agent_language`）、外观 `theme`、字体 `font`、`font_scale` 写入 QSettings 后刷新；Skills/Knowledge/Gates 章节异步加载与重载；技能/知识变更信号。
  - T/L/F/G：设置对话框打开/关闭；语言与外观实时生效；字体缩放实时刷新；不写未知值。
- [ ] `pages/skills_controller.py` — 目标阶段 S6.2（Skills 导入/更新/环境变量/草稿/回执）
  - A：`skill.import.plan/apply`、`skill.create.plan/apply`、`skill.update.plan/apply`、`skill_env_save/toggle`、启用/禁用、移除确认；D：`QFileDialog.getExistingDirectory`/`getOpenFileName`（zip/folder 导入与更新替换）；K：Enter 确认、Escape 取消；S：加载/空/错误/回执态。
- [ ] `pages/knowledge_controller.py` — 目标阶段 S6.3（知识列表/搜索/过滤/详情/编辑器/保存确认/scope 切换；异步序列 token；加载/空/错/保存态）
- [ ] `pages/request_flow.py` — 目标阶段 S7.2（Desktop 请求过滤、持久化、Plan/Confirm/Apply、宿主对接；加载/过期/取消/错误态）
- [ ] `pages/__init__.py` — 目标阶段 S9（随旧页面清理核对导出）

## 3. Components（通用与业务组件）

### 3.1 通用组件

- [ ] `components/confirm_dialog.py`（`ConfirmDialog`）— 目标阶段 S4.2（替代 `QMessageBox` 的意图信号对话框）
  - A：确认/取消按钮、破坏性动作样式、焦点默认；K：Enter 确认、Escape 取消、Tab；S：标题/正文/确认文案 i18n；T/L/F/G：主题/语言/缩放；不调用服务。
- [ ] `components/output_log.py`（`OutputLogView`、`OutputLogPanel`）— 目标阶段 S4.1（只读日志视图 + 可折叠面板）
  - A：展开/收起；S：空/流式追加；K：Tab 聚焦、复制；T/L/F/G：等宽字体、主题、缩放、i18n 标题。
- [ ] `components/window_title_bar.py`（`WindowTitleBar`）— 目标阶段 S3.1/S3.2（自定义标题栏）
  - A：最小化/最大化/还原/关闭、拖动、双击最大化、侧栏折叠按钮/分隔线动画；K：双击、按钮焦点；S：最大化时阴影边距归零；T/L/F/G：主题 token、缩放、窗口几何。
- [ ] `components/markdown_message.py`（`MarkdownMessageView`）— 目标阶段 S5.3（自动高度 Markdown 消息视图）
  - A：无按钮；S：空消息/渲染错误降级；T/L/F/G：chat Markdown（标题/表格/任务列表/高亮代码）随主题/缩放；不使用 WebEngine（QWidget 文本视图在 S9 前保留）。
- [ ] `components/markdown_reader.py`（`MarkdownView`、`MarkdownReaderPanel`）— 目标阶段 S4.4（**WebEngine 阅读器**）
  - E/A：右侧可调整宽度阅读器；文件抽屉列出项目 `.md`/`.markdown`；点击文件渲染；相对链接面板内导航、外部链接系统浏览器；缩放；复制按钮；图片灯箱；TOC/滚动进度。
  - K：缩放快捷键/按钮、Escape 关抽屉、Tab 焦点；S：文件列表空/错、加载中、渲染失败、WebEngine 不可用时 `QTextBrowser` 回退（QML 改纯文本降级）；T/L/F/G：亮/暗跟随主题、语言切换界面文案、`setZoomFactor(current_scale())`；W：GFM、代码高亮、KaTeX、Mermaid、TOC、图片灯箱、复制按钮、禁新窗口/本地内容限制。
- [ ] `components/settings_dialog.py`（`SettingsDialog`）— 目标阶段 S6.1/S6.4（模态设置对话框，左侧导航 + 章节）
  - A：导航切换 Global/Workspace/Gates/Skills/Knowledge；关闭/Escape；K：Tab 焦点陷阱、Escape 关闭；S：加载/错误；T/L/F/G：主题/语言/缩放；不直接调服务。
- [ ] `components/session_workspace.py`（`SessionWorkspacePanel`）— 目标阶段 S5.2（右侧 Session Workspace）
  - E/A：折叠/展开、拖动手柄（宽度范围与持久化、聊天区最小宽度）、Overview/Workflow/Gates 标签、Process 过滤（含 pending 卡片、pending question/permission 卡片单选/多选+自定义输入+Submit）、工具调用/已解决问答/gate 事件折叠行、Markdown 流式展开、复制；K：Tab/Enter/Escape；S：空/加载/错误/pending；T/L/F/G：主题/语言/缩放；无 WebEngine（Markdown 用 `MarkdownMessageView`）。
- [ ] `components/__init__.py` — 目标阶段 S9（导出清理核对）

### 3.2 Desktop 请求（S7）

- [ ] `components/desktop_requests/choice_dialog.py`（`ChoiceDialog`）— 目标阶段 S7.1（结构化 `confirm`/`single`/`multi` 请求：min/max、自定义输入 `allow_custom`、校验/超时/取消；`kind` 扩展注册；K/Escape/Tab；T/L/F/G）
- [ ] `components/desktop_requests/dialog.py`（`RequestDialog`）— 目标阶段 S7.1（确认/拒绝 MCP Desktop-only 请求 dialog；Plan/Confirm/Apply；S 错误态；T/L/F/G）
- [ ] `components/desktop_requests/prompt_host.py`（`PromptHost`）— 目标阶段 S7.2（按会话过滤、同会话最多一个、answered/cancelled/expired 写回、永不自动选择；与 `DesktopRequestService` 对接）
- [ ] `components/desktop_requests/__init__.py` — 目标阶段 S9（导出清理核对）

### 3.3 Gates（S4.3）

- [ ] `components/gates/catalog_text.py` — 目标阶段 S4.3（gate 标题/描述/用途本地化文本，复用或迁入 i18n；保持 zh-CN/en）
- [ ] `components/gates/custom_gate_dialog.py`（`CustomGateDialog`）— 目标阶段 S4.3（自定义 gate 创建/编辑；A 保存/取消/Escape/Tab；S 校验错误；T/L/F/G）
- [ ] `components/gates/info_dialog.py`（`GateInfoDialog`）— 目标阶段 S4.3（gate 说明弹窗；A 关闭/Escape；T/L/F/G）
- [ ] `components/gates/manager_dialog.py`（`GatesManagerDialog`）— 目标阶段 S4.3（管理对话框：自定义 gate/覆盖/运行；A 增删改与确认；T/L/F/G）
- [ ] `components/gates/panel.py`（`GateRowWidget`、`GatesConfigPanel`）— 目标阶段 S4.3（共享 gate 配置面板：列表、开关、覆盖、参数、运行入口；S 加载/空/错；T/L/F/G）
- [ ] `components/gates/params_dialog.py`（`GatesParamsDialog`）— 目标阶段 S4.3（基于 manifest 参数定义的强类型参数编辑；S 校验错误；T/L/F/G）
- [ ] `components/gates/run_panel.py`（`GatesRunPanel`）— 目标阶段 S4.3（门禁运行控制与结果/报告历史；A 运行/重跑/中止；S 运行中/空/错误；T/L/F/G）
- [ ] `components/gates/__init__.py` — 目标阶段 S9（导出清理核对）

### 3.4 工作台生命周期组件（S5）

- [ ] `components/lifecycle/agent_dock.py`（`AgentDock` 等）— 目标阶段 S5.2/S5.3
  - E/A：对话 feed（user/agent/activity/gate/question/stream/error/thinking 卡片）；composer 输入（四行输入区、发送/停止、权限模式切换、Agent 选择器）、`+` 动作目录 accordion（动作目录/标签/搜索/选择）、pending permission prompt 内嵌 composer、回复 Markdown 渲染、快捷键 Enter/Shift+Enter/Escape/Tab、复制/重试等意图信号；技能草稿卡（`skill_draft_*_requested` 转发）。
  - S：空对话/加载/流式中/错误/禁用态；T/L/F/G：主题 token、语言切换重绑、字号缩放；无 WebEngine。
- [ ] `components/lifecycle/conversation_list.py`（`ConversationList` 等）— 目标阶段 S5.1
  - E/A：按项目分组会话列表（展开/收起动画、chevron/文件夹图标/计数 pill、accent indicator、标题+最近消息预览）；右键动作菜单（Delete+ConfirmDialog）；顶部新建会话按钮；侧栏折叠为 0 宽并恢复 276px 动画；K：右键菜单/Escape/Enter；S：空历史、未分组；T/L/F/G：主题、语言、缩放、宽度持久化。
- [ ] `components/lifecycle/new_conversation_dialog.py`（`NewConversationDialog`）— 目标阶段 S5.4
  - A：默认工作区预选、已有项目选择、目录浏览（原生文件框）、Agent 选择（config-only agent 禁用并 tooltip）、权限模式、首条消息可选、错误态、异步；`create_requested(dict)`；Plan→Confirm→Apply 行为；K：Enter 确认/Escape 取消/Tab；T/L/F/G。
- [ ] `components/lifecycle/__init__.py` — 目标阶段 S9（导出清理核对）

### 3.5 Onboarding 与升级（S8）

- [ ] `components/onboarding/wizard.py`（`OnboardingWizard`）— 目标阶段 S8.1/S8.2（步骤 inspect/configure/review/integrating/complete 状态机；Stepper、AgentRunMonitor、OutputLogPanel、错误/重试/取消、状态持久化与 `onboarding_service` 对接；单/多仓库）
- [ ] `components/onboarding/inspect_step.py`（`InspectStep`）— 目标阶段 S8.1（只读项目检查步骤；加载/错误/重试）
- [ ] `components/onboarding/configure_step.py`（`ConfigureStep`）— 目标阶段 S8.1（Agent/tier/unit id/workspace id 配置；校验错误）
- [ ] `components/onboarding/review_step.py`（`ReviewStep`）— 目标阶段 S8.1（生成计划、警告与错误审阅；确认/返回）
- [ ] `components/onboarding/integrating_step.py`（`IntegratingStep`）— 目标阶段 S8.1/S8.2（apply + 自动 agent + 检查；嵌入 `OutputLogPanel`、`AgentRunMonitor` 流式事件、错误/重试/取消）
- [ ] `components/onboarding/complete_step.py`（`CompleteStep`）— 目标阶段 S8.1（完成/验证结果；嵌入 OutputLogPanel；跳转/接收方行为）
- [ ] `components/onboarding/stepper.py`（`OnboardingStepper`）— 目标阶段 S8.1（水平步骤指示）
- [ ] `components/onboarding/agent_monitor.py`（`AgentRunMonitor`）— 目标阶段 S8.2/S4.1（结构化 agent 监控：追加 turn 事件到 OutputLogPanel、`turn_finished` 信号）
- [ ] `components/onboarding/__init__.py` — 目标阶段 S9（导出清理核对）

### 3.6 Settings 章节与技能组件（S6）

- [ ] `components/settings_dialog.py` 见 3.1；以下为设置各章节：
- [ ] `components/settings/nav.py`（`SettingsNav`）— 目标阶段 S6.1/S6.4（左侧导航：Global/Workspace/Gates/Skills/Knowledge；选中态；键盘 Tab/Enter；T/L/F/G）
- [ ] `components/settings/global_section.py`（`GlobalSettingsSection`）— 目标阶段 S6.1/S6.5（语言、agent_language、外观 light/dark、预留设计主题 `designTheme`、字体与字号缩放；live 分辨率/推荐信息行；设置持久化与实时生效；S6 加入设计主题选择器，仅 `m3`）
- [ ] `components/settings/workspace_section.py`（`WorkspaceSettingsSection`）— 目标阶段 S6.4（工作区知识库管理、只读提示、scope 切换；S 空/错/加载）
- [ ] `components/settings/gates_section.py`（`GatesSettingsSection`）— 目标阶段 S6.1/S4.3（全局 gate 默认值设置章节，复用 Gates 组件）
- [ ] `components/settings/skills_section.py`（`SkillsImportPreviewDialog`、`SkillsSettingsSection`）— 目标阶段 S6.2（内置/导入列表、启停、移除确认、导入计划预览/回执、环境变量表单保存/启用/禁用、草稿卡、更新对话框、状态/错误显示；异步序列语义与变更通知；S 加载/空/错/冲突）
- [ ] `components/settings/knowledge_section.py`（`KnowledgeSettingsSection`）— 目标阶段 S6.3（列表/搜索/过滤、详情元数据/正文 Markdown 预览、scope 切换；异步序列；S 空/错/加载）
- [ ] `components/settings/knowledge_editor_dialog.py`（`KnowledgeEditorDialog`）— 目标阶段 S6.3（知识条目创建/编辑：实时预览/校验/保存确认；K Enter/Escape/Tab；S 校验错误）
- [ ] `components/settings/__init__.py` — 目标阶段 S9（导出清理核对）
- [ ] `components/skills/skill_draft_card.py`（`SkillDraftCard`）— 目标阶段 S6.2/S7（只读 Skill 草稿评审卡：风险矩阵、动作、脚本、env 变量名、校验诊断、文件预览、install/edit/cancel 意图信号；过期/取消/不匹配禁用；T/L/F/G）
- [ ] `components/skills/skill_update_dialog.py`（`SkillUpdateDialog`）— 目标阶段 S6.2（Skill 更新预览/确认对话框：编辑 SKILL.md/description/version 或替换 zip/folder、diff/风险/诊断预览、显式 Confirm；K/Escape/Tab；S 错误/校验）

## 4. Theme（主题、字体、图标）

- [ ] `theme/tokens.py` — 目标阶段 S1（唯一 token 来源，`ThemeBridge` 直接读取；不复制第二份调色板；light/dark、typography/shape/elevation/motion 键一致）
- [ ] `theme/manager.py` — 目标阶段 S1/S6/S9（旧 `ThemeManager`/QSS 刷新保留到 S9；S1 新增 `ThemeBridge` QSettings `theme` 归一化；S9 清理 QSS 调用）
- [ ] `theme/font_manager.py` — 目标阶段 S1/S9（`FontBridge` 复用解析结果与 `font`/`font_scale` 键；S1 将 QtWidgets 导入改为惰性且屏幕探测用 `QGuiApplication`；旧 QWidget 行为保持）
- [ ] `theme/fonts.py` — 目标阶段 S1/S9（S1 惰性 QtWidgets 导入与 QML 字体注册可复用路径；`make_font`/`icon_font`/`register_fonts`/`apply_app_palette` 行为保持）
- [ ] `theme/icons.py` — 目标阶段 S2/S9（图标路径/资源复用：app icon 与 SVG/PNG 资源）
- [ ] `theme/__init__.py` — 目标阶段 S1/S9（既有公开导出不破坏；`import hek_desktop.qml_bridge` 不传递加载 QtWidgets）

## 5. UI 基础（S2/S3/S9）

- [ ] `ui/style.py` — 目标阶段 S2/S9（QSS 规则冻结：禁止扩展；S2 起新样式只进 QML/Theme；S9 删除）
- [ ] `ui/widgets.py` — 目标阶段 S2/S9（通用控件 `FitListWidget`/`MaterialComboBox`/`MaterialLineEdit`/`MaterialSearchField`/`ElidedLabel` 由 `Hek.Controls` 对应组件替代后删除）
- [ ] `ui/metrics.py` — 目标阶段 S3/S6/S9（缩放 layout metrics 语义迁移到 QML 布局/Theme 缩放；S9 前保留）
- [ ] `ui/spinner.py` — 目标阶段 S2/S3/S9（`RingSpinner` 由 QML 进度/加载组件替代）
- [ ] `ui/project_events.py` — 目标阶段 S5/S9（`ProjectEventWatcher`/`ProjectEventHub` 文件监听保留逻辑，不涉及 UI 外观；桥接到 QML 模型）
- [ ] `ui/time_format.py` — 目标阶段 S5（共享时间显示格式 `format_time` 复用）
- [ ] `ui/__init__.py` — 目标阶段 S9（清理核对）

## 6. i18n 与全局维度

- [ ] `i18n.py` — 目标阶段 S1（唯一翻译源；新增 `I18nBridge`/`Tr.t`、追加 `qml_preview.*`/控件 key 的 en 与 zh-CN；缺失 key 返回 key；S1 仅追加不修改既有 hunk）；S6 核对设置全部文案中英切换无残留；S10 核对 QML 无 `qsTr` 双源
- [ ] 全局主题核对（T）：亮/暗切换实时生效（`ThemeBridge.applyMode`），`design_theme` 默认 `m3`、非法归一化、仅 `m3` 注册、未注册 id 拒绝且不写入；页面/预览无硬编码颜色/字号。
- [ ] 全局语言核对（L）：语言切换触发 `I18nBridge.revision` 递增并使 `Tr.t` 自动重绑；对话框/菜单/错误文案无残留旧语言；无硬编码用户文案。
- [ ] 全局字号缩放核对（F）：`only font`/`font_scale` 变化联动 `FontBridge.scale` 与 `ThemeBridge.typography`；1366×768、1080p、1440p@150%、4K 下布局不溢出、最小窗口约束有效。
- [ ] 全局窗口几何核对（G）：默认 `1236×836`、最小 `1016×696`、阴影边距 28、elevation 3；`window/geometry`、`window/splitter_sizes`、`window/workspace_panel_width` 键保留；最大化/还原/多屏 clamp 行为一致。
- [ ] 全局单实例参数核对（I）：单实例守卫、二次启动参数转发给主实例、`last_workspace_id` 恢复、退出清理锁；S9 在 QML 入口保持 `ensure_guide()`/图标/组织与应用名语义。
- [ ] 全局原生文件框核对（D）：项目目录选择、Skills zip/folder 选择、知识/导入目录选择等 `QFileDialog` 行为迁至 `QtQuick.Dialogs` 或 Python 调原生对话框且返回路径契约不变。
- [ ] 全局 WebEngine 阅读器核对（W）：Markdown 阅读器使用 QML `WebEngineView`（本地 HTML/CSS/JS、`QtWebEngineQuick.initialize()`）；GFM、代码高亮/复制、KaTeX、Mermaid、TOC、滚动进度、图片灯箱、相对链接导航、外部浏览器打开、缩放、禁用新窗口/本地内容限制；WebEngine 不可用纯文本降级；离屏冒烟不实例化 WebEngine。
- [ ] 全局无并行 UI 核对（S9/S10）：任一时刻只运行一种 UI；`QQuickWidget`/QWidget 嵌 QML 为 0；QSS/旧页面源码在 S9 一次性删除；`PySide6.QtWidgets` 新代码 import 为 0（旧 UI 过渡文件除外）。
