"""Single-framework QML gate static checks (S1.5).

Checks applied under a package root (default ``hek-desktop/src/hek_desktop``):

1. ``forbidden-qt-widgets``: Python sources must not import QtWidgets unless
   the file is in the legacy QWidget-UI transition allowlist.
2. ``material-import-boundary``: ``QtQuick.Controls.Material`` may only be
   imported/used inside ``qml/Hek/Controls/m3/``.
3. ``qml-hardcoded-color``: QML outside the m3 control implementation must not
   contain hardcoded color literals (hex / rgb()).
4. ``qml-hardcoded-text``: QML outside the m3 control implementation must not
   assign non-empty string literals to user-facing text properties
   (text/label/title/placeholderText/errorText/tooltip/accessibleName/...).

Usage::

    python -m hek_desktop.tools.qml_gate_checks src/hek_desktop
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

# Legacy QWidget UI files that may still import PySide6.QtWidgets until S9.
LEGACY_QT_WIDGETS_ALLOWLIST: frozenset[str] = frozenset(
    {
        "app.py",
        "components/confirm_dialog.py",
        "components/desktop_requests/choice_dialog.py",
        "components/desktop_requests/dialog.py",
        "components/desktop_requests/prompt_host.py",
        "components/gates/custom_gate_dialog.py",
        "components/gates/info_dialog.py",
        "components/gates/manager_dialog.py",
        "components/gates/panel.py",
        "components/gates/params_dialog.py",
        "components/gates/run_panel.py",
        "components/lifecycle/agent_dock.py",
        "components/lifecycle/conversation_list.py",
        "components/lifecycle/new_conversation_dialog.py",
        "components/markdown_message.py",
        "components/markdown_reader.py",
        "components/onboarding/agent_monitor.py",
        "components/onboarding/complete_step.py",
        "components/onboarding/configure_step.py",
        "components/onboarding/inspect_step.py",
        "components/onboarding/integrating_step.py",
        "components/onboarding/review_step.py",
        "components/onboarding/stepper.py",
        "components/onboarding/wizard.py",
        "components/output_log.py",
        "components/session_workspace.py",
        "components/settings/gates_section.py",
        "components/settings/global_section.py",
        "components/settings/knowledge_editor_dialog.py",
        "components/settings/knowledge_section.py",
        "components/settings/nav.py",
        "components/settings/skills_section.py",
        "components/settings/workspace_section.py",
        "components/settings_dialog.py",
        "components/skills/skill_draft_card.py",
        "components/skills/skill_update_dialog.py",
        "components/window_title_bar.py",
        "navigation.py",
        "pages/base_page.py",
        "pages/project_hub_controller.py",
        "pages/request_flow.py",
        "pages/settings_dialog_controller.py",
        "pages/skills_controller.py",
        "pages/workspace_chat_controller.py",
        "pages/workspace_chat_page.py",
        "theme/font_manager.py",
        "theme/fonts.py",
        "ui/metrics.py",
        "ui/project_events.py",
        "ui/spinner.py",
        "ui/style.py",
        "ui/widgets.py",
        "windows/main_window.py",
    }
)

_QT_WIDGETS_IMPORT_RE = re.compile(
    r"^\s*(?:from\s+PySide6\.QtWidgets\s+import\b|import\s+PySide6\.QtWidgets\b|from\s+PySide6\s+import\s+[^\n]*\bQtWidgets\b)"
)
_MATERIAL_RE = re.compile(r"\bQtQuick\.Controls\.Material\b")
_COLOR_RE = re.compile(r"#[0-9a-fA-F]{3,8}\b|\brgba?\s*\(")
_TEXT_PROP_RE = re.compile(
    r"\b(?:text|label|title|placeholderText|errorText|tooltip|accessibleName|iconText)\s*:\s*(['\"])(.*?)\1"
)


@dataclass(frozen=True)
class Violation:
    path: str
    line: int
    rule: str
    message: str

    def format(self) -> str:
        return f"{self.path}:{self.line}: {self.rule}: {self.message}"


def _is_m3_control(rel_posix: str) -> bool:
    return rel_posix.startswith("qml/Hek/Controls/m3/")


def _strip_line_comment(line: str) -> str:
    # Good enough for property/color literals; avoids matching // comments.
    idx = line.find("//")
    return line if idx < 0 else line[:idx]


def scan(root: Path) -> list[Violation]:
    root = Path(root)
    violations: list[Violation] = []
    if not root.exists():
        return [
            Violation(str(root), 0, "root-missing", "scan root does not exist")
        ]

    for path in sorted(root.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        rel = path.relative_to(root).as_posix()
        if rel in LEGACY_QT_WIDGETS_ALLOWLIST:
            continue
        for lineno, line in enumerate(
            path.read_text(encoding="utf-8", errors="ignore").splitlines(), 1
        ):
            if _QT_WIDGETS_IMPORT_RE.match(line):
                violations.append(
                    Violation(
                        rel,
                        lineno,
                        "forbidden-qt-widgets",
                        "new code must not import PySide6.QtWidgets",
                    )
                )

    for path in sorted(root.rglob("*.qml")):
        if "__pycache__" in path.parts:
            continue
        rel = path.relative_to(root).as_posix()
        in_m3 = _is_m3_control(rel)
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
        for lineno, raw_line in enumerate(lines, 1):
            code = _strip_line_comment(raw_line)
            if not in_m3 and _MATERIAL_RE.search(code):
                violations.append(
                    Violation(
                        rel,
                        lineno,
                        "material-import-boundary",
                        "QtQuick.Controls.Material is only allowed under qml/Hek/Controls/m3/",
                    )
                )
            if not in_m3 and _COLOR_RE.search(code):
                violations.append(
                    Violation(
                        rel,
                        lineno,
                        "qml-hardcoded-color",
                        "QML must read colors from Hek.Theme tokens, not color literals",
                    )
                )
            if not in_m3:
                match = _TEXT_PROP_RE.search(code)
                if match and match.group(2).strip():
                    violations.append(
                        Violation(
                            rel,
                            lineno,
                            "qml-hardcoded-text",
                            "user-facing text must come from Tr.t(...) / bindings, not string literals",
                        )
                    )
    violations.sort(key=lambda v: (v.path, v.line, v.rule))
    return violations


def build_parser() -> argparse.ArgumentParser:
    default_root = str(Path(__file__).resolve().parents[1])
    parser = argparse.ArgumentParser(
        prog="python -m hek_desktop.tools.qml_gate_checks",
        description="Run single-framework QML/Python static gate checks.",
    )
    parser.add_argument(
        "root",
        nargs="?",
        default=default_root,
        help="Package root to scan (default: hek_desktop package directory).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv if argv is not None else sys.argv[1:])
    root = Path(args.root)
    violations = scan(root)
    if violations:
        for violation in violations:
            print(violation.format())
        print(f"{len(violations)} violation(s) found", file=sys.stderr)
        return 1
    print(f"qml_gate_checks: 0 violations in {root}")
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI entry
    raise SystemExit(main())
