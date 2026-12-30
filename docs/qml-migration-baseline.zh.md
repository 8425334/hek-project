# HEK Desktop QML 迁移基线记录（S0.3）

- 采集时间：2026-12-30T18:21:14+08:00
- 采集环境：Windows-10-10.0.19045-SP0（win32），Python 3.14.11，PySide6 6.12.1（`QtQuick`/`QtQml`/`QtQuickControls2` 可导入，`pyside6-qmllint` 可用）
- git HEAD：`dd8a95a23ef813dfc54dc3b054b9303e59049aa4`（分支 `develop-ui-refactor`）
- 采集时工作区状态（`git status --short` 摘要，未提交/未跟踪）：
  - 已有未提交修改（非本次迁移）：`CLAUDE.md`、`hek-core/pyproject.toml`、`hek-core/src/hek_core/__init__.py`、`hek-core/src/hek_core/engine/agent_runtime/acp_driver.py`、`hek-core/tests/unit/test_agent_runtime.py`、`hek-desktop/pyproject.toml`、`hek-desktop/src/hek_desktop/__init__.py`、`hek-desktop/src/hek_desktop/i18n.py`、`hek-desktop/src/hek_desktop/pages/agent_session_controller.py`、`openspec/schemas/harness-engineering/schema.yaml`
  - 已有未跟踪：`.hek/`、`.opencode/`、`.claude/`、`.mcp.json`、`AGENTS.md`、`opencode.json`、`docs/qml-ui-migration.zh.md`、`hek-core/src/hek_core/version_snapshots/2.0.129.json`、`openspec/changes/qml-ui-migration-s1/` 等
  - 本轮迁移改动：仅文档（`hek-desktop/CLAUDE.md`、`docs/desktop-v2-ui.md`、`docs/qml-migration-parity.zh.md`、`docs/qml-migration-baseline.zh.md`、`docs/qml-ui-migration.zh.md`）；已有非 QML 脏改动按原样保留、不回退、不混入迁移提交。

## 1. 版本口径与差异说明

| 项 | 值 | 说明 |
| --- | --- | --- |
| `docs/qml-ui-migration.zh.md` 记录基线版本 | `2.0.210` | 迁移文档编写时的基线描述 |
| 当前工作区实采版本 | `2.0.211` | `hek-desktop/src/hek_desktop/__init__.py`、`hek-desktop/pyproject.toml`（已有未提交改动，本轮不回退） |
| Core 版本 | `2.0.129` | `hek-core/src/hek_core/__init__.py`、`hek-core/pyproject.toml`（未改动） |
| 差异来源 | 工作区已有未提交的非 QML 改动 | 版本已先行为 `2.0.211`；本轮 S0 不修改业务代码/版本；S1 版本 bump 按 design C2 口径延后到用户提交/暂存现有改动后执行，并在迁移文档与交付说明记录偏差 |
| 后续对比口径 | 以本文件记录的实采环境/版本为基线；动态性能对比在隔离环境按第 5 节步骤采集，不以 `2.0.210` 文本假设替代实测 | S5 G1 对比时需同机同后端复采 |

## 2. 应用标识与窗口几何

- 应用标识：`ORGANIZATION = "HEK"`、`APPLICATION = "HEK Desktop"`（`constants.py`）；`QSettings(ORGANIZATION, APPLICATION)`。
- `windows/main_window.py`：
  - `DEFAULT_SIZE = (1180 + 2*28, 780 + 2*28) = (1236, 836)`
  - `MINIMUM_SIZE = (960 + 2*28, 640 + 2*28) = (1016, 696)`
  - `_SHADOW_MARGIN = 28`、`_SHADOW_ELEVATION = 3`、`_SHADOW_DARK_ALPHA = 104`
  - 无边框窗口：阴影边距 28，最大化/全屏时边距归零；尺寸经 `metrics.px()` 按字号缩放并 clamp 到可用屏幕几何。
  - 工作区右侧面板宽度：`window/workspace_panel_width`，范围 280–540 设计 px，聊天区至少 360 设计 px（`pages/workspace_chat_page.py`）。
- 单实例/外部参数：`app.py` + `single_instance.py`（单实例锁与二次启动参数转发），`last_workspace_id` 持久化恢复；S9 切换 QML 入口时保留。
- 原生文件框：`QFileDialog.getExistingDirectory`（`pages/workspace_chat_controller.py`、`pages/skills_controller.py`）、`QFileDialog.getOpenFileName`（`pages/skills_controller.py`）。
- WebEngine 阅读器：`components/markdown_reader.py`（`WebEngineView` 富渲染 + `QTextBrowser` 回退，`setZoomFactor(current_scale())`，本地 `assets/markdown/rich-viewer.{css,js}` 与 `vendor/*`）。

## 3. QSettings 键清单（现有 + S1 预留）

| 键 | 默认 | 归属/说明 |
| --- | --- | --- |
| `language` | `en` | `i18n.KEY_LANGUAGE`，`settings_dialog_controller` 写入 |
| `agent_language` | `DEFAULT_AGENT_LANGUAGE` | `services/agent_language.py`，Settings 写入 |
| `theme` | `light` | `theme.KEY_THEME`（`light`/`dark`），`MainWindow` 读取、Settings 写入 |
| `design_theme` | `m3` | **S1 新增预留**：默认 `m3`，非法归一化 `m3`，仅 `m3` 注册；旧代码忽略 |
| `font` | `auto` | `theme.font_manager.KEY_FONT` |
| `font_scale` | `auto` | `theme.font_manager.KEY_FONT_SCALE` |
| `last_workspace_id` | `""` | `windows/main_window.py` |
| `window/geometry` | 无 | `MainWindow` 保存/恢复窗口几何（`saveGeometry()`） |
| `window/splitter_sizes` | 无 | `MainWindow` 保存/恢复 splitter 尺寸 |
| `window/workspace_panel_width` | 无 | `workspace_chat_page.py` 右侧 Session Workspace 宽度 |

## 4. 现有 UI 静态规模（可重复采集）

采集命令（仓库根目录）：

```bash
python -c "from pathlib import Path; import sys, platform; from PySide6 import __version__; print(sys.version.split()[0], platform.platform(), __version__); root=Path('hek-desktop/src/hek_desktop'); [print(d, len([p for p in (root/d).rglob('*') if p.is_file() and '__pycache__' not in p.parts]), len(list((root/d).rglob('*.py'))), sum(len(p.read_text(encoding='utf-8',errors='ignore').splitlines()) for p in (root/d).rglob('*.py') if '__pycache__' not in p.parts), sum(p.stat().st_size for p in (root/d).rglob('*') if p.is_file() and '__pycache__' not in p.parts)) for d in ('windows','pages','components','theme','ui','services','assets')]"
```

采集结果（2026-12-30，排除 `__pycache__`）：

| 目录 | 文件数 | `.py` 数 | `.py` 行数 | 总字节 |
| --- | ---: | ---: | ---: | ---: |
| `windows/` | 2 | 2 | 548 | 23,116 |
| `pages/` | 12 | 12 | 7,727 | 309,660 |
| `components/` | 43 | 43 | 16,461 | 694,468 |
| `theme/` | 6 | 6 | 1,075 | 33,916 |
| `ui/` | 7 | 7 | 3,165 | 112,990 |
| `services/` | 23 | 23 | 4,619 | 173,202 |
| `assets/` | 85 | 0 | 0 | 29,248,890 |

- `i18n.py`：1,802 行，125,378 字节（约 1,686 条 key 定义计数，en + zh-CN）。
- `assets/` 分项：`assets/fonts` 5 文件 23,962,716 字节；`assets/icons` 14 文件 313,138 字节；`assets/markdown` 66 文件 4,973,036 字节。
- 现有 UI 文件与入口/动作/维度对照见 `docs/qml-migration-parity.zh.md`（完整覆盖 `windows/`、`pages/`、`components/`、`theme/`、`ui/` 与 `i18n.py`）。

## 5. 动态性能与截图基线

状态：**待采集（本会话未实测，不伪造数值）**。

- 原因：当前桌面会话中 HEK Desktop 正在运行并占用单实例锁；直接启动正式入口会触发单实例转发/退出，且本轮 S0 不改业务代码、不启动正式应用。因此以下动态项在本轮仅记录状态与可重复采集步骤，S5 G1 对比前必须在隔离环境补采并归档。
- 待采集项：冷启动耗时、首屏可交互耗时、对话切换耗时、流式输出延迟（首 token/帧间隔）、内存（RSS）、安装包大小、亮/暗截图（Windows + macOS，至少当前平台与对照）。

可重复采集步骤（隔离环境）：

1. 关闭正在运行的 HEK Desktop（或使用独立 `QSettings` scope/临时配置目录与独立用户数据目录，确保不写真实项目与真实用户设置；确认单实例锁已释放）。
2. 记录环境：`python -c "import sys, platform; from PySide6 import __version__; print(sys.version, platform.platform(), __version__)"`、`git rev-parse HEAD`、`git status --short`。
3. 冷启动/首屏：用带时间戳的脚本启动正式入口（或发布包），记录进程创建到窗口可见 → 首屏可交互（preflight 完成、输入框可聚焦）的时间；每个场景至少 5 次取中位数，保留原始日志。
4. 对话切换：准备 ≥20 个会话（含 1 个长会话），在会话列表连续切换，记录点击到 feed 首帧/可滚动时间；每个切换 ≥5 次中位数。
5. 流式延迟：在固定 mock/真实 Agent 输出下记录首 token 延迟与连续帧间隔（p50/p95）；与 S5 同条件对比。
6. 内存：稳定后读取进程工作集/RSS（如 Windows `Get-Process` 的 WorkingSet64，macOS `ps -o rss`），记录空闲/长对话/流式结束三个点。
7. 安装包大小：对当前打包脚本产物统计安装包与解压后目录字节数（同时记录 PyInstaller/打包命令与产物哈希）。
8. 亮/暗截图：分别在 `theme=light`、`theme=dark` 与 `language=en`、`language=zh-CN` 下截取主窗口/工作台/设置/关键对话框；记录截图尺寸、后端（软件/硬件）、平台、版本与 git HEAD；S1 起另用 `python -m hek_desktop.tools.qml_screenshots --out tests/baseline/qml` 生成 QML 预览基线（离屏/软件后端）作为组件级对照。
9. 将采集结果（原始日志、截图、manifest、平台说明）归档到 `docs/` 或变更证据目录，并在 S5 G1 对比时按同机同后端同场景复采。

## 6. 复跑核对命令

```bash
# 环境与版本
python -c "import sys, PySide6; print(sys.version, PySide6.__version__)"
python -c "from pathlib import Path; print(Path('hek-desktop/src/hek_desktop/__init__.py').read_text(encoding='utf-8').strip().splitlines()[-1])"
# 窗口几何与键
python -c "from pathlib import Path; t=Path('hek-desktop/src/hek_desktop/windows/main_window.py').read_text(encoding='utf-8'); print([l.strip() for l in t.splitlines() if any(k in l for k in ('DEFAULT_SIZE','MINIMUM_SIZE','_SHADOW_MARGIN','_SHADOW_ELEVATION','KEY_GEOMETRY','KEY_SPLITTER_SIZES'))])"
# 静态规模（见第 4 节命令）与 git 状态
git rev-parse HEAD && git status --short
```
