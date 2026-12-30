# HEK Development Rules

## QML UI migration freeze (S0.1, effective immediately)

HEK Desktop is migrating from QWidget/QSS to a single QML (Qt Quick + PySide6) + Material 3 UI. See `docs/qml-ui-migration.zh.md` (the only migration task list) and `docs/qml-migration-parity.zh.md`.

- **旧 UI 冻结（Legacy UI freeze）**：禁止新增 QWidget 页面/对话框/组件；禁止扩展 `ui/style.py` 的 QSS 规则；禁止新增与 `QSettings` 外观相关的 UI 控件。旧 UI 仅接受阻断性缺陷/安全修复，且修复记录必须标注「旧 UI 冻结期例外」并说明阻断原因，不得借机新增界面。
- **新 UI 只写 QML**：所有新 UI 需求从 QML 目标开始（`Hek.Theme` / `Hek.Controls` 门面，页面不硬编码颜色/用户文案，不直接调用服务）。不在 `hek-desktop` 中混用 QML + QWidget（禁止 `QQuickWidget` 或 QWidget 页面嵌 QML 页面）。
- **迁移完成（S9）前不删除旧 UI 源码**，旧 QWidget UI 保持可运行以便回退；S9 一次性切换并删除旧 UI。
- **主题/文案唯一来源**：设计 token 仅来自 `theme/tokens.py`，翻译仅来自 `i18n.py`；`Hek.Controls/m3` 是唯一允许 import `QtQuick.Controls.Material` 的目录。
- **单框架门禁**：新代码禁止 import `PySide6.QtWidgets`（旧 UI 过渡文件允许清单除外），禁止在 `Hek.Controls/m3` 之外使用 Material 附加属性，禁止 QML 页面硬编码颜色/文案；检查脚本 `python -m hek_desktop.tools.qml_gate_checks`（见 `docs/desktop-v2-ui.md`）。

When modifying `hek-desktop`, bump only the Desktop patch version `2.0.X` before finishing:

```bash
cd .. && python scripts/bump_version.py --desktop
```

This updates `hek_desktop.__version__` and `hek-desktop/pyproject.toml` only; it must not bump `hek-core`. Core and Desktop use independent dual versions; see the workspace `../CLAUDE.md`.
