"""Minimal Material 3 styling helpers shared by the V2 desktop pages.

V2 keeps only the theme tokens/fonts and builds its pages from plain Qt
widgets, so there is no large component kit — just one compact style sheet and
a few factory helpers.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QWidget,
)

from ..theme import M3, icon_font, make_font

_ICON_DIR = Path(__file__).resolve().parent.parent / "assets" / "icons"
_CHEVRON_URL = (_ICON_DIR / "chevron_down.svg").as_posix()
_CHECK_URL = (_ICON_DIR / "check.svg").as_posix()

def build_app_qss() -> str:
    return f"""
    QMainWindow, QDialog, QWidget#page {{ background: {M3['surface']}; }}
    QStackedWidget {{ background: transparent; }}
    QLabel {{ background: transparent; color: {M3['on_surface']}; }}
    
    QFrame#gatesDivider {{
        background: {M3['outline_variant']};
        border: none;
        min-height: 1px;
        max-height: 1px;
    }}
    QFrame#gateRow {{
        background: transparent;
        border: 1px solid transparent;
        border-radius: 8px;
    }}
    QFrame#gateRow:hover {{
        background: {M3['surface_container_low']};
        border-color: {M3['outline_variant']};
    }}
    QLabel#gateSource {{
        color: {M3['on_surface_variant']};
        padding: 1px 4px;
        border-radius: 8px;
        background: transparent;
    }}
    QLabel#gateSource[gateSourceTone="global"],
    QLabel#gateSource[gateSourceTone="workspace"],
    QLabel#gateSource[gateSourceTone="project"] {{
        background: {M3['primary_container']};
        color: {M3['on_primary_container']};
    }}
    QLabel#gateSource[gateSourceTone="custom"] {{
        background: {M3['success_container']};
        color: {M3['on_success_container']};
    }}
    QPushButton[gateRowIcon="true"] {{
        border-radius: 14px;
        padding: 0px;
    }}
    QFrame#card {{
        background: {M3['surface_container_lowest']};
        border: 1px solid {M3['outline_variant']};
        border-radius: 12px;
    }}
    QFrame#workspaceChatDock {{
        background: {M3['surface_container_lowest']};
        border: 1px solid {M3['outline_variant']};
        border-radius: 16px;
    }}
    QFrame#conversationSidebar {{
        background: {M3['surface_container_low']};
        border: none;
        border-right: 1px solid {M3['outline_variant']};
    }}
    QFrame#workspaceConfigBar {{
        background: {M3['surface_container_low']};
        border: 1px solid {M3['outline_variant']};
        border-radius: 14px;
    }}
    QFrame#workflowProfileCard {{
        background: {M3['surface_container_lowest']};
        border: 1px solid {M3['outline_variant']};
        border-radius: 12px;
    }}
    QFrame#workflowProfileCard:hover {{
        border: 1px solid {M3['primary']};
    }}
    QFrame#workflowProfileCard[selected="true"] {{
        background: {M3['primary_container']};
        border: 2px solid {M3['primary']};
    }}
    QFrame#workflowProfileCard QRadioButton {{
        background: transparent;
        spacing: 0px;
        padding: 0px;
    }}
    QFrame#workflowProfileCard QRadioButton::indicator {{
        width: 0px;
        height: 0px;
    }}
    QLabel#stageStepNode {{
        border-radius: 14px;
        background: {M3['surface_container_high']};
        color: {M3['on_surface_variant']};
    }}
    QLabel#stageStepNode[stepState="done"] {{
        background: {M3['success_container']};
        color: {M3['on_success_container']};
    }}
    QLabel#stageStepNode[stepState="blocked"] {{
        background: {M3['error_container']};
        color: {M3['on_error_container']};
    }}
    QLabel#stageStepNode[stepState="pending"] {{
        background: {M3['surface_container']};
        color: {M3['on_surface_variant']};
    }}
    QFrame#stageStepConnector {{
        background: {M3['outline_variant']};
        border: none;
    }}
    QFrame#stageStepConnector[stepState="done"] {{
        background: {M3['success']};
    }}
    QLabel#agentDockIcon {{
        background: {M3['primary_container']};
        color: {M3['primary']};
        border-radius: 15px;
    }}
    QPushButton#agentSendButton {{
        padding: 0px;
        border-radius: 18px;
        min-width: 36px;
        max-width: 36px;
        min-height: 36px;
        max-height: 36px;
    }}
    QPushButton#agentSendButton:disabled {{
        background: {M3['surface_container_highest']};
        color: {M3['on_surface_variant']};
    }}
    QFrame#agentAuxPopup {{
        background: {M3['surface_container']};
        border: 1px solid {M3['outline_variant']};
        border-radius: 14px;
    }}
    QPushButton#agentAuxActionCard {{
        background: {M3['surface_container_lowest']};
        border: 1px solid {M3['outline_variant']};
        border-radius: 10px;
        padding: 0px;
        text-align: left;
    }}
    QPushButton#agentAuxActionCard:hover {{
        background: {M3['primary_container']};
        border: 1px solid {M3['primary']};
    }}
    QPushButton#agentAuxActionCard:pressed {{
        background: {M3['secondary_container']};
    }}
    QFrame#agentAuxTag {{
        background: {M3['primary_container']};
        border: 1px solid {M3['primary']};
        border-radius: 10px;
    }}
    QLabel#agentAuxTagText {{
        color: {M3['on_primary_container']};
    }}
    QPlainTextEdit#agentInputField {{
        background: {M3['surface']};
        color: {M3['on_surface']};
        border: 1px solid {M3['outline']};
        border-radius: 10px;
        padding: 8px 10px;
        selection-background-color: {M3['primary']};
        selection-color: {M3['on_primary']};
    }}
    QPlainTextEdit#agentInputField:focus {{
        border: 2px solid {M3['primary']};
        padding: 7px 9px;
    }}
    QPlainTextEdit#agentInputField:disabled {{
        background: {M3['surface_container_high']};
    }}
    QPlainTextEdit#agentOutputLog,
    QPlainTextEdit#outputLogView {{
        background: {M3['surface_container_lowest']};
        color: {M3['on_surface']};
        border: 1px solid {M3['outline_variant']};
        border-radius: 10px;
        padding: 8px 10px;
        selection-background-color: {M3['primary']};
        selection-color: {M3['on_primary']};
    }}
    QScrollArea#agentFeedScroll, QWidget#agentFeed {{
        background: transparent;
        border: none;
    }}
    QFrame#agentMessageCard {{
        background: {M3['surface_container_low']};
        border: 1px solid {M3['outline_variant']};
        border-radius: 12px;
    }}
    QLabel#agentMessageAvatar {{
        background: {M3['surface_container_high']};
        color: {M3['on_surface_variant']};
        border-radius: 13px;
    }}
    QFrame#agentUserBubble {{
        background: {M3['primary_container']};
        border: none;
        border-radius: 12px;
    }}
    QFrame#agentQuestionCard {{
        background: {M3['warning_container']};
        border: 1px solid {M3['warning']};
        border-radius: 12px;
    }}
    QFrame#agentGateCard {{
        border: none;
        border-radius: 12px;
    }}
    QFrame#agentGateCard[tone="success"] {{
        background: {M3['success_container']};
    }}
    QFrame#agentGateCard[tone="error"] {{
        background: {M3['error_container']};
    }}
    QFrame#agentErrorCard {{
        background: {M3['error_container']};
        border: none;
        border-radius: 12px;
    }}
    QFrame#agentActivityRow {{
        background: transparent;
        border: none;
    }}
    QLabel#agentStreamText {{
        background: {M3['surface_container_lowest']};
        color: {M3['on_surface']};
        border: 1px solid {M3['outline_variant']};
        border-radius: 8px;
        padding: 6px 8px;
    }}
    QFrame#workspaceRow {{
        background: {M3['surface_container_lowest']};
        border: 1px solid {M3['outline_variant']};
        border-radius: 14px;
    }}
    QFrame#workspaceRow:hover {{
        background: {M3['surface_container_low']};
        border: 1px solid {M3['primary']};
    }}
    QFrame#toolBadge {{
        background: {M3['surface_container_low']};
        border: 1px solid {M3['outline_variant']};
        border-radius: 10px;
    }}
    QWidget#settingsNavPanel {{
        background: {M3['surface_container_low']};
        border-right: 1px solid {M3['outline_variant']};
    }}
    
    QPushButton {{ border-radius: 16px; padding: 7px 20px; border: 1px solid transparent; }}
    QPushButton[variant="primary"] {{ background: {M3['primary']}; color: {M3['on_primary']}; }}
    QPushButton[variant="primary"]:hover {{ background: {M3['primary_hover']}; }}
    QPushButton[variant="primary"]:pressed {{ background: {M3['primary_pressed']}; }}
    QPushButton[variant="tonal"] {{ background: {M3['primary_container']}; color: {M3['on_primary_container']}; }}
    QPushButton[variant="tonal"]:hover {{ background: {M3['secondary_container']}; color: {M3['on_secondary_container']}; }}
    QPushButton[variant="outlined"] {{ background: transparent; color: {M3['primary']}; border: 1px solid {M3['outline']}; }}
    QPushButton[variant="outlined"]:hover {{ background: {M3['surface_container_high']}; }}
    QPushButton[variant="ghost"] {{ background: transparent; color: {M3['primary']}; }}
    QPushButton[variant="ghost"]:hover {{ background: {M3['primary_container']}; }}
    QPushButton[variant="danger"] {{ background: {M3['error']}; color: {M3['on_error']}; }}
    QPushButton[variant="danger"]:hover {{ background: {M3['error_hover']}; }}
    QPushButton[variant="danger"]:pressed {{ background: {M3['error_pressed']}; }}
    QPushButton[variant="icon"] {{
        background: transparent;
        color: {M3['on_surface_variant']};
        border: none;
        border-radius: 20px;
        padding: 0px;
    }}
    QPushButton[variant="icon"]:hover {{ background: {M3['surface_container_high']}; }}
    QPushButton[variant="icon-danger"] {{
        background: transparent;
        color: {M3['on_surface_variant']};
        border: none;
        border-radius: 20px;
        padding: 0px;
    }}
    QPushButton[variant="icon-danger"]:hover {{
        background: {M3['error_container']};
        color: {M3['error']};
    }}
    QPushButton[compact="true"] {{
        padding: 4px 12px;
        border-radius: 14px;
        min-height: 20px;
    }}
    QPushButton#gateHelpButton {{
        padding: 0px;
        min-height: 0px;
        border-radius: 13px;
        font-weight: 600;
    }}
    QPushButton[gateRowAction="true"] {{
        padding: 2px 8px;
        border-radius: 12px;
        min-height: 18px;
    }}
    QPushButton#gateHelpButton {{
        padding: 0px;
        border-radius: 11px;
        border: 1px solid {M3['outline']};
        background: transparent;
        color: {M3['on_surface_variant']};
        font-weight: 600;
    }}
    QPushButton#gateHelpButton:hover {{
        background: {M3['primary_container']};
        border-color: {M3['primary']};
        color: {M3['primary']};
    }}
    QWidget#windowTitleBar {{
        background: {M3['surface']};
        border-bottom: 1px solid {M3['outline_variant']};
    }}
    QPushButton[titleBarControl="default"] {{
        border-radius: 0px;
        padding: 0px;
    }}
    QPushButton[titleBarControl="default"]:hover {{
        background: {M3['surface_container_high']};
    }}
    QPushButton[titleBarControl="close"] {{
        border-radius: 0px;
        padding: 0px;
    }}
    QPushButton[titleBarControl="close"]:hover {{
        background: {M3['error']};
        color: {M3['on_error']};
    }}
    QMenuBar {{
        background: transparent;
        color: {M3['on_surface']};
        border: none;
    }}
    QMenuBar::item {{
        background: transparent;
        color: {M3['on_surface']};
        padding: 4px 8px;
        border-radius: 6px;
    }}
    QMenuBar::item:selected {{
        background: {M3['surface_container_high']};
    }}
    QPushButton:disabled {{
        background: {M3['surface_container_highest']};
        color: {M3['on_surface_variant']};
        border-color: transparent;
    }}
    
    QLineEdit {{
        background: {M3['surface']};
        color: {M3['on_surface']};
        border: 1px solid {M3['outline']};
        border-radius: 8px;
        padding: 8px 12px;
    }}
    QLineEdit:focus {{ border: 2px solid {M3['primary']}; padding: 7px 11px; }}
    QLineEdit[invalid="true"] {{ border: 2px solid {M3['error']}; padding: 7px 11px; }}
    QLineEdit:disabled {{ background: {M3['surface_container_high']}; }}
    QLineEdit[inputSize="large"] {{ padding: 10px 14px; min-height: 24px; }}
    QLineEdit[inputSize="large"]:focus {{ padding: 9px 13px; }}
    QLineEdit[inputSize="small"] {{ padding: 4px 10px; min-height: 18px; }}
    QLineEdit[inputSize="small"]:focus {{ padding: 3px 9px; }}
    QLineEdit[inputSize="small"][invalid="true"] {{ padding: 3px 9px; }}
    QLineEdit[searchField="true"] {{ padding-left: 34px; }}
    QLineEdit[searchField="true"]:focus {{ padding-left: 33px; }}
    QLineEdit[searchField="true"][inputSize="small"] {{ padding-left: 30px; }}
    QLineEdit[searchField="true"][inputSize="small"]:focus {{ padding-left: 29px; }}
    QLineEdit[searchField="true"][inputSize="large"] {{ padding-left: 40px; }}
    QLineEdit[searchField="true"][inputSize="large"]:focus {{ padding-left: 39px; }}
    
    QComboBox {{
        background: {M3['surface']};
        color: {M3['on_surface']};
        border: 1px solid {M3['outline']};
        border-radius: 8px;
        padding: 8px 36px 8px 12px;
        min-height: 20px;
    }}
    QComboBox:hover {{ border-color: {M3['primary']}; }}
    QComboBox:focus {{ border: 2px solid {M3['primary']}; padding: 7px 35px 7px 11px; }}
    QComboBox::drop-down {{
        subcontrol-origin: padding;
        subcontrol-position: center right;
        width: 32px;
        border: none;
        background: transparent;
    }}
    QComboBox::down-arrow {{
        image: url("{_CHEVRON_URL}");
        width: 18px;
        height: 18px;
    }}
    QComboBox[comboSize="large"] {{
        padding: 10px 40px 10px 14px;
        min-height: 24px;
    }}
    QComboBox[comboSize="large"]::drop-down {{ width: 38px; }}
    QComboBox[comboSize="large"]::down-arrow {{ width: 20px; height: 20px; }}
    QComboBox[comboSize="large"]:focus {{ padding: 9px 39px 9px 13px; }}
    QComboBox[comboSize="small"] {{
        padding: 4px 30px 4px 10px;
        min-height: 18px;
    }}
    QComboBox[comboSize="small"]::drop-down {{ width: 26px; }}
    QComboBox[comboSize="small"]::down-arrow {{ width: 14px; height: 14px; }}
    QComboBox[comboSize="small"]:focus {{ padding: 3px 29px 3px 9px; }}
    
    QMenu {{
        background: {M3['surface_container']};
        color: {M3['on_surface']};
        border: 1px solid {M3['outline_variant']};
        border-radius: 8px;
        padding: 6px;
    }}
    QMenu::item {{
        background: transparent;
        color: {M3['on_surface']};
        padding: 7px 24px 7px 12px;
        border-radius: 6px;
    }}
    QMenu::item:selected {{
        background: {M3['secondary_container']};
        color: {M3['on_secondary_container']};
    }}
    QMenu::item:disabled {{ color: {M3['on_surface_variant']}; }}
    QMenu::separator {{
        height: 1px;
        background: {M3['outline_variant']};
        margin: 4px 8px;
    }}

    QCheckBox {{ color: {M3['on_surface']}; spacing: 8px; background: transparent; }}
    QCheckBox::indicator {{
        width: 16px;
        height: 16px;
        border: 2px solid {M3['outline']};
        border-radius: 4px;
        background: transparent;
    }}
    QCheckBox::indicator:hover {{ border-color: {M3['primary']}; }}
    QCheckBox::indicator:checked {{
        background: {M3['primary']};
        border-color: {M3['primary']};
        image: url("{_CHECK_URL}");
    }}
    QCheckBox::indicator:disabled {{ border-color: {M3['outline_variant']}; }}
    
    QListWidget {{ background: transparent; border: none; outline: 0; }}
    QListWidget::item {{ border: none; background: transparent; }}
    QListWidget::item:selected {{ background: transparent; }}
    QListWidget::indicator {{
        width: 14px;
        height: 14px;
        margin-right: 8px;
        border: 2px solid {M3['outline']};
        border-radius: 3px;
        background: transparent;
    }}
    QListWidget::indicator:hover {{ border-color: {M3['primary']}; }}
    QListWidget::indicator:checked {{
        background: {M3['primary']};
        border-color: {M3['primary']};
        image: url("{_CHECK_URL}");
    }}
    QListWidget::indicator:disabled {{ border-color: {M3['outline_variant']}; }}
    QListWidget#workspaceList::item {{ padding: 0px; margin: 0px; }}
    QListWidget#conversationHistoryList {{
        background: transparent;
        border: none;
        outline: none;
    }}
    QListWidget#conversationHistoryList::item {{
        padding: 8px 10px;
        margin: 2px 0px;
        border-radius: 10px;
        color: {M3['on_surface']};
    }}
    QListWidget#conversationHistoryList::item:hover {{
        background: {M3['surface_container_high']};
    }}
    QListWidget#conversationHistoryList::item:selected {{
        background: {M3['secondary_container']};
        color: {M3['on_secondary_container']};
    }}
    QListWidget#workspaceMemberList::item {{
        padding: 6px 8px;
        border-radius: 8px;
        color: {M3['on_surface']};
    }}
    QListWidget#workspaceMemberList::item:selected {{
        background: {M3['secondary_container']};
        color: {M3['on_secondary_container']};
    }}
    QListWidget#settingsSectionList::item {{
        height: 40px;
        padding: 0px 12px;
        border-radius: 8px;
        color: {M3['on_surface_variant']};
    }}
    QListWidget#settingsSectionList::item:hover {{ background: {M3['surface_container_high']}; }}
    QListWidget#settingsSectionList::item:selected {{
        background: {M3['secondary_container']};
        color: {M3['on_secondary_container']};
    }}
    
    QProgressBar {{ background: {M3['surface_variant']}; border: none; border-radius: 2px; }}
    QProgressBar::chunk {{ background: {M3['primary']}; border-radius: 2px; }}
    
    QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
    QScrollBar::handle:vertical {{
        background: {M3['outline_variant']};
        border-radius: 4px;
        min-height: 32px;
        margin: 0px 1px;
    }}
    QScrollBar::handle:vertical:hover {{ background: {M3['outline']}; }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
    
    QToolTip {{
        background: {M3['inverse_surface']};
        color: {M3['inverse_on_surface']};
        border: none;
        padding: 4px 8px;
    }}
    {_dynamic_qss()}
    """



def _dynamic_qss() -> str:
    rules: list[str] = []
    for role, value in M3.items():
        rules.append(
            f'QLabel[m3Color="{role}"] {{ color: {value}; background: transparent; }}'
        )
    chips = {
        "success": ("success_container", "on_success_container"),
        "warning": ("warning_container", "on_warning_container"),
        "danger": ("error_container", "on_error_container"),
        "info": ("primary_container", "on_primary_container"),
        "neutral": ("surface_container_high", "on_surface_variant"),
        "processing": ("tertiary_container", "on_tertiary_container"),
    }
    for tone, (bg, fg) in chips.items():
        rules.append(
            f'QLabel[chipTone="{tone}"] {{ background: {M3[bg]}; color: {M3[fg]};'
            " border-radius: 10px; padding: 3px 10px; }"
        )
    rules.append(
        f'QLabel[m3Notice="error"] {{ background: {M3["error_container"]};'
        f' color: {M3["on_error_container"]}; border-radius: 8px; padding: 8px 12px; }}'
    )
    rules.append(
        f'QLabel[m3Notice="info"] {{ background: {M3["primary_container"]};'
        f' color: {M3["on_primary_container"]}; border-radius: 8px; padding: 8px 12px; }}'
    )
    rules.append(
        "QLabel#statusTag { background: transparent;"
        f" color: {M3['on_surface_variant']}; border: 1px solid {M3['outline_variant']};"
        " border-radius: 10px; padding: 1px 8px; }"
    )
    for tag_tone, tag_color in (
        ("success", M3["success"]),
        ("warning", M3["warning"]),
        ("danger", M3["error"]),
        ("info", M3["primary"]),
    ):
        rules.append(
            f'QLabel#statusTag[statusTagTone="{tag_tone}"] {{ color: {tag_color};'
            f" border-color: {tag_color}; }}"
        )
    rules.append(
        "QPushButton#projectsUpgradeHintButton { background: transparent;"
        f" color: {M3['on_surface_variant']}; border: 1px solid {M3['outline_variant']};"
        " border-radius: 10px; padding: 2px 8px; }"
    )
    for tag_tone, tag_color in (
        ("success", M3["success"]),
        ("warning", M3["warning"]),
        ("danger", M3["error"]),
        ("info", M3["primary"]),
    ):
        rules.append(
            f'QPushButton#projectsUpgradeHintButton[upgradeHintTone="{tag_tone}"]'
            f" {{ color: {tag_color}; border-color: {tag_color}; }}"
        )
    rules.append(
        f"QPushButton#projectsUpgradeHintButton:hover {{ background: {M3['surface_container_high']}; }}"
    )
    rules.append(
        "QPushButton#projectsUpgradeHintButton:disabled { background: transparent; }"
    )
    rules.append(
        f"QLabel#envTag {{ background: {M3['surface_container_high']};"
        f" color: {M3['on_surface']}; border-radius: 10px; padding: 2px 8px; }}"
    )
    rules.append(
        f"QFrame#envLoadingTag {{ background: {M3['surface_container_high']};"
        " border-radius: 10px; }"
    )
    rules.append(
        f"QFrame#envToolTag {{ background: {M3['surface_container_high']};"
        " border-radius: 10px; }"
    )
    rules.append(
        f"QFrame#envToolTag QLabel#envToolText {{ color: {M3['on_surface']};"
        " background: transparent; }"
    )
    rules.append("QLabel#envToolIcon { background: transparent; }")
    rules.append(
        f"QPushButton#tagInstallButton {{ background: {M3['error_container']};"
        f" color: {M3['on_error_container']}; border: none; border-radius: 10px;"
        " padding: 2px 8px; }"
    )
    rules.append(
        f"QPushButton#tagInstallButton:hover {{ background: {M3['error']};"
        f" color: {M3['on_error']}; }}"
    )
    rules.append(
        f"QPushButton#tagInstallButton:disabled {{ background: {M3['surface_container_high']};"
        f" color: {M3['on_surface_variant']}; }}"
    )
    rules.append(
        f"QLabel#workspaceIcon {{ background: {M3['primary_container']};"
        f" color: {M3['primary']}; border-radius: 12px; }}"
    )
    rules.append(
        f"QLabel#ownerTag {{ background: {M3['secondary_container']};"
        f" color: {M3['on_secondary_container']}; border-radius: 10px; padding: 1px 8px; }}"
    )
    rules.append(
        f"QLabel#idTag {{ background: {M3['surface_container']};"
        f" color: {M3['on_surface_variant']}; border-radius: 8px; padding: 1px 6px; }}"
    )
    rules.append(
        f"QLabel#settingsNavTitle {{ color: {M3['on_surface']}; padding-left: 8px;"
        " background: transparent; }"
    )
    rules.append(
        f"QListView#materialComboPopup {{ background: {M3['surface']};"
        f" color: {M3['on_surface']}; border: 1px solid {M3['outline_variant']};"
        " border-radius: 8px; padding: 4px; outline: 0; }"
    )
    rules.append("QListView#materialComboPopup::item { background: transparent; border: none; }")
    return "\n".join(rules)


APP_QSS = build_app_qss()

NOTICE_COLORS: dict[str, tuple[str, str]] = {
    "error": (M3["error_container"], M3["on_error_container"]),
    "info": (M3["primary_container"], M3["on_primary_container"]),
}


def refresh_app_style() -> None:
    """Rebuild QSS after a theme change and reapply it to existing windows."""
    global APP_QSS
    old = APP_QSS
    new = build_app_qss()
    if new == old:
        return
    APP_QSS = new
    app = QApplication.instance()
    if app is None:
        return
    app.setStyleSheet(new)
    for widget in app.allWidgets():
        try:
            if widget.styleSheet() == old:
                widget.setStyleSheet(new)
        except RuntimeError:
            continue


def apply_style(widget: QWidget) -> None:
    """Install the shared V2 style sheet on the app and the given window/page.

    The application-level sheet is required so top-level popups (for example
    the ``QComboBox`` dropdown list) pick up the Material styling too.
    """
    app = QApplication.instance()
    if app is not None and app.styleSheet() != APP_QSS:
        app.setStyleSheet(APP_QSS)
    widget.setStyleSheet(APP_QSS)


def m3_role_for(color: str | None) -> str | None:
    """Resolve a palette role name for an M3 colour value (light or dark)."""
    value = str(color or "").strip().upper()
    if not value:
        return None
    from ..theme.tokens import LIGHT_M3, DARK_M3

    # Prefer the active palette (dark shares a few hex values with light roles).
    for palette in (M3, LIGHT_M3, DARK_M3):
        for role, hex_value in palette.items():
            if hex_value.upper() == value:
                return role
    return None


def set_label_color(widget: QWidget, color: str) -> None:
    """Apply a themed text colour via dynamic QSS property (live theme aware)."""
    role = m3_role_for(color)
    if role:
        widget.setProperty("m3Color", role)
        if widget.styleSheet():
            widget.setStyleSheet("")
        repolish(widget)
    else:
        widget.setProperty("m3Color", "")
        widget.setStyleSheet(f"color: {color}; background: transparent;")


def set_chip_tone(widget: QWidget, tone: str) -> None:
    """Apply a semantic chip tone via QSS (success/warning/danger/info/neutral)."""
    widget.setProperty("chipTone", tone)
    if widget.styleSheet():
        widget.setStyleSheet("")
    repolish(widget)


def make_button(
    text: str,
    variant: str = "primary",
    on_click: Callable[..., object] | None = None,
    *,
    parent: QWidget | None = None,
    object_name: str | None = None,
) -> QPushButton:
    button = QPushButton(text, parent)
    button.setProperty("variant", variant)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setFont(make_font("label_large"))
    if object_name:
        button.setObjectName(object_name)
    if on_click is not None:
        button.clicked.connect(on_click)
    return button


def make_icon_button(
    icon_name: str,
    tooltip: str,
    on_click: Callable[..., object] | None = None,
    *,
    parent: QWidget | None = None,
    object_name: str | None = None,
    danger: bool = False,
    icon_size: int = 22,
) -> QPushButton:
    """Round icon button using Material Icons ligature text (e.g. ``settings``)."""
    button = QPushButton(icon_name, parent)
    button.setProperty("variant", "icon-danger" if danger else "icon")
    button.setFont(icon_font(icon_size))
    button.setToolTip(tooltip)
    button.setAccessibleName(tooltip)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setFixedSize(40, 40)
    if object_name:
        button.setObjectName(object_name)
    if on_click is not None:
        button.clicked.connect(on_click)
    return button


def material_icon(name: str, color: str | None = None, size: int = 18) -> QIcon:
    """Render a Material Icons ligature glyph into a QIcon.

    The glyph is rasterized at the screen's device pixel ratio so it stays as
    crisp as font-rendered icon glyphs on HiDPI displays.
    """
    app = QApplication.instance()
    screen = app.primaryScreen() if app is not None else None
    ratio = max(1.0, float(screen.devicePixelRatio())) if screen is not None else 1.0
    physical = max(1, int(round(size * ratio)))
    pixmap = QPixmap(physical, physical)
    pixmap.setDevicePixelRatio(physical / size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(QColor(color or M3["on_surface_variant"]))
    painter.setFont(icon_font(physical))
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, name)
    painter.end()
    return QIcon(pixmap)


def add_clear_action(field: QLineEdit, tooltip: str) -> QAction:
    """Add a trailing one-click clear icon inside a line edit.

    The icon is only visible while the field has content.
    """
    action = field.addAction(material_icon("close"), QLineEdit.ActionPosition.TrailingPosition)
    action.setToolTip(tooltip)
    action.triggered.connect(field.clear)

    def _sync_visibility(_text: str = "") -> None:
        action.setVisible(bool(field.text()))

    field.textChanged.connect(_sync_visibility)
    action.setVisible(bool(field.text()))
    return action


def make_label(
    text: str = "",
    role: str = "body_medium",
    *,
    color: str | None = None,
    parent: QWidget | None = None,
    object_name: str | None = None,
    wrap: bool = False,
    align: Qt.AlignmentFlag | None = None,
) -> QLabel:
    label = QLabel(text, parent)
    label.setFont(make_font(role))
    if color:
        set_label_color(label, color)
    if wrap:
        label.setWordWrap(True)
    if align is not None:
        label.setAlignment(align)
    if object_name:
        label.setObjectName(object_name)
    return label


def make_card(parent: QWidget | None = None) -> QFrame:
    card = QFrame(parent)
    card.setObjectName("card")
    return card


def make_notice(text: str = "", tone: str = "error", parent: QWidget | None = None) -> QLabel:
    label = QLabel(text, parent)
    label.setWordWrap(True)
    label.setFont(make_font("body_medium"))
    label.setProperty("m3Notice", tone if tone in ("error", "info") else "info")
    return label


def make_progress(parent: QWidget | None = None) -> QProgressBar:
    bar = QProgressBar(parent)
    bar.setRange(0, 0)
    bar.setTextVisible(False)
    bar.setFixedSize(180, 4)
    return bar


def repolish(widget: QWidget) -> None:
    """Re-apply the style sheet after a dynamic property changes."""
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
