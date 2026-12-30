"""Minimal Material 3 styling helpers shared by the V2 desktop pages.

V2 keeps only the theme tokens/fonts and builds its pages from plain Qt
widgets, so there is no large component kit — just one compact style sheet and
a few factory helpers.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import re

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

from ..theme import M3, current_scale, icon_font, make_font

_ICON_DIR = Path(__file__).resolve().parent.parent / "assets" / "icons"
_CHEVRON_URL = (_ICON_DIR / "chevron_down.svg").as_posix()
_CHECK_URL = (_ICON_DIR / "check.svg").as_posix()

_PX_VALUE_RULE = re.compile(r"(-?\d+(?:\.\d+)?)px")


def _scale_qss_pixels(qss: str) -> str:
    """Scale every pixel metric in QSS so layout follows the active UI scale.

    Font sizes, paddings, heights, widths and radii must scale together;
    scaling only ``font-size`` makes controls cramped at high/ultra tiers.
    Zero stays zero and non-zero values never collapse below 1px.
    """
    scale = current_scale()
    if abs(scale - 1.0) < 1e-6:
        return qss

    def replace(match: re.Match[str]) -> str:
        value = float(match.group(1))
        if value == 0:
            return "0px"
        return f"{max(1, int(round(value * scale)))}px"

    return _PX_VALUE_RULE.sub(replace, qss)


def build_app_qss() -> str:
    return _scale_qss_pixels(_build_app_qss_raw())


def _build_app_qss_raw() -> str:
    return f"""
    QMainWindow {{ background: transparent; }}
    QDialog, QWidget#page {{ background: {M3['surface']}; }}
    QStackedWidget {{ background: transparent; }}
    QFrame#windowShadowBackdrop {{
        background: {M3['surface']};
        border: none;
    }}
    QFrame#windowShell {{
        background: {M3['workspace_canvas']};
        border: 1px solid {M3['workspace_border']};
    }}
    QStatusBar#windowStatusBar {{
        background: {M3['workspace_canvas']};
        color: {M3['workspace_muted']};
        border: none;
        border-top: 1px solid {M3['workspace_border']};
    }}
    QLabel {{ background: transparent; color: {M3['on_surface']}; }}
    QLabel[labelRole="headline_large"] {{ font-size: 20px; font-weight: 600; }}
    QLabel[labelRole="headline_medium"] {{ font-size: 18px; font-weight: 600; }}
    QLabel[labelRole="headline_small"] {{ font-size: 16px; font-weight: 600; }}
    QLabel[labelRole="title_large"] {{ font-size: 16px; font-weight: 600; }}
    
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
        border-radius: 8px;
    }}
    QFrame#workspaceChatDock {{
        background: {M3['surface_container_lowest']};
        border: 1px solid {M3['outline_variant']};
        border-radius: 8px;
    }}
    QFrame#conversationSidebar {{
        background: {M3['surface_container_low']};
        border: none;
        border-right: 1px solid {M3['outline_variant']};
    }}
    QFrame#workspaceConfigBar {{
        background: {M3['surface_container_low']};
        border: 1px solid {M3['outline_variant']};
        border-radius: 8px;
    }}
    QFrame#workflowProfileCard {{
        background: {M3['surface_container_lowest']};
        border: 1px solid {M3['outline_variant']};
        border-radius: 8px;
    }}
    QFrame#workflowProfileCard:hover {{
        border: 1px solid {M3['primary']};
    }}
    QFrame#workflowProfileCard[selected="true"] {{
        background: {M3['primary_container']};
        border: 1px solid {M3['primary']};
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
        border-radius: 6px;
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
        background: transparent;
        color: {M3['primary']};
        border-radius: 6px;
    }}
    QPushButton#agentSendButton {{
        padding: 0px;
        border-radius: 6px;
        min-width: 26px;
        max-width: 26px;
        min-height: 26px;
        max-height: 26px;
    }}
    QPushButton#agentSendButton:disabled {{
        background: {M3['surface_container_highest']};
        color: {M3['on_surface_variant']};
    }}
    QPushButton#agentSendButton[action="stop"] {{
        background: {M3['error']};
        color: {M3['on_error']};
    }}
    QPushButton#agentSendButton[action="stop"]:hover {{
        background: {M3['error_hover']};
    }}
    QFrame#agentAuxTag {{
        background: {M3['primary_container']};
        border: 1px solid {M3['primary']};
        border-radius: 5px;
    }}
    QLabel#agentAuxTagText {{
        color: {M3['on_primary_container']};
    }}
    QFrame#agentComposer {{
        background: {M3['surface_container_lowest']};
        border: 1px solid {M3['outline_variant']};
        border-radius: 8px;
    }}
    QFrame#agentComposer[focused="true"] {{
        border: 1px solid {M3['primary']};
    }}
    QWidget#agentActionBarHost {{
        background: {M3['workspace_panel']};
        border-top: 1px solid {M3['workspace_border']};
    }}
    QFrame#agentActionBarContent {{
        background: transparent;
        border: none;
    }}
    QWidget#agentActionListHost {{
        background: transparent;
        border: none;
    }}
    QPushButton#agentActionCategoryButton {{
        background: transparent;
        color: {M3['workspace_ink']};
        border: 1px solid transparent;
        border-radius: 6px;
        padding: 3px 10px;
        font-size: 12px;
        text-align: left;
    }}
    QPushButton#agentActionCategoryButton:hover {{
        background: {M3['workspace_subtle']};
        border-color: {M3['workspace_border']};
    }}
    QPushButton#agentActionCategoryButton[expanded="true"] {{
        background: {M3['primary_container']};
        border-color: {M3['workspace_border_strong']};
        color: {M3['workspace_accent_ink']};
        font-weight: 600;
    }}
    QScrollArea#agentActionScroll {{
        background: transparent;
        border: none;
    }}
    QFrame#agentActionItemRow {{
        background: {M3['workspace_panel']};
        border: none;
        border-left: 1px solid {M3['workspace_border']};
        border-bottom: 1px solid {M3['workspace_border']};
    }}
    QFrame#agentActionItemRow:hover {{
        background: {M3['workspace_subtle']};
    }}
    QFrame#agentActionItemRow[selected="true"] {{
        background: {M3['primary_container']};
    }}
    QFrame#agentActionItemRow[enabled="false"],
    QFrame#agentActionItemRow[enabled="false"]:hover {{
        background: {M3['workspace_panel']};
    }}
    QFrame#agentActionItemRow[enabled="false"] QLabel {{
        color: {M3['workspace_muted']};
    }}
    QLabel#agentActionItemIcon, QLabel#agentActionItemCheck {{
        background: transparent;
        color: {M3['workspace_accent_ink']};
    }}
    QLabel#agentActionItemTitle {{
        background: transparent;
        color: {M3['workspace_ink']};
        font-size: 12px;
    }}
    QLabel#agentActionItemDesc {{
        background: transparent;
        color: {M3['workspace_muted']};
        font-size: 11px;
    }}
    QPushButton#agentAddButton {{
        background: transparent;
        border: 1px solid transparent;
        border-radius: 6px;
        color: {M3['workspace_muted']};
    }}
    QPushButton#agentAddButton:hover {{
        background: {M3['workspace_subtle']};
        color: {M3['workspace_ink']};
    }}
    QPushButton#agentAddButton[expanded="true"] {{
        background: {M3['primary_container']};
        border-color: {M3['workspace_border']};
        color: {M3['workspace_accent_ink']};
    }}
    QPlainTextEdit#agentInputField {{
        background: transparent;
        color: {M3['on_surface']};
        border: none;
        border-radius: 0px;
        padding: 8px 10px 2px 10px;
        selection-background-color: {M3['primary']};
        selection-color: {M3['on_primary']};
    }}
    QPlainTextEdit#agentInputField:focus {{
        border: none;
        padding: 8px 10px 2px 10px;
    }}
    QPlainTextEdit#agentInputField:disabled {{
        background: transparent;
        color: {M3['on_surface_variant']};
    }}
    QComboBox#agentPermissionModeCombo {{
        background: {M3['surface_container_lowest']};
        border: 1px solid {M3['outline_variant']};
    }}
    QPlainTextEdit#agentOutputLog,
    QPlainTextEdit#outputLogView {{
        background: {M3['surface_container_lowest']};
        color: {M3['on_surface']};
        border: 1px solid {M3['outline_variant']};
        border-radius: 6px;
        padding: 8px 10px;
        selection-background-color: {M3['primary']};
        selection-color: {M3['on_primary']};
    }}
    QScrollArea#agentFeedScroll, QWidget#agentFeed {{
        background: transparent;
        border: none;
    }}
    QFrame#agentMessageCard {{
        background: {M3['surface_container_lowest']};
        border: 1px solid {M3['outline_variant']};
        border-radius: 8px;
    }}
    QFrame#agentProgressCard {{
        background: transparent;
        border: none;
    }}
    QLabel#agentMessageAvatar {{
        background: transparent;
        color: {M3['primary']};
        border-radius: 6px;
    }}
    QFrame#agentUserBubble {{
        background: {M3['surface_container']};
        border: 1px solid {M3['outline_variant']};
        border-radius: 8px;
    }}
    QFrame#agentUserTag {{
        background: {M3['primary_container']};
        border: 1px solid {M3['primary']};
        border-radius: 5px;
    }}
    QLabel#agentUserTagIcon,
    QLabel#agentUserTagText {{
        color: {M3['on_primary_container']};
    }}
    QFrame#agentQuestionCard {{
        background: {M3['warning_container']};
        border: 1px solid {M3['warning']};
        border-radius: 6px;
    }}
    QFrame#agentQuestionCard[resolved="true"] {{
        background: {M3['success_container']};
        border: 1px solid {M3['success']};
        border-radius: 6px;
    }}
    QFrame#agentPermissionPrompt {{
        background: {M3['warning_container']};
        border: none;
        border-bottom: 1px solid {M3['outline_variant']};
        border-radius: 0px;
    }}
    QFrame#agentPermissionCard {{
        background: transparent;
        border: none;
    }}
    QPushButton#agentPermissionToggle {{
        padding: 0px;
        min-height: 0px;
        text-align: left;
    }}
    QFrame#agentGateCard {{
        border: 1px solid {M3['outline_variant']};
        border-radius: 6px;
    }}
    QFrame#agentGateCard[tone="success"] {{
        background: {M3['success_container']};
        border-left: 3px solid {M3['success']};
    }}
    QFrame#agentGateCard[tone="error"] {{
        background: {M3['error_container']};
        border-left: 3px solid {M3['error']};
    }}
    QFrame#agentErrorCard {{
        background: {M3['error_container']};
        border: 1px solid {M3['error']};
        border-radius: 6px;
    }}
    QFrame#agentActivityRow {{
        background: transparent;
        border: none;
    }}
    QLabel#agentStreamText {{
        background: {M3['surface_container']};
        color: {M3['on_surface']};
        border: 1px solid {M3['outline_variant']};
        border-radius: 6px;
        padding: 6px 8px;
    }}
    QFrame#workspaceRow {{
        background: {M3['surface_container_lowest']};
        border: none;
        border-bottom: 1px solid {M3['outline_variant']};
        border-radius: 6px;
    }}
    QFrame#workspaceRow:hover {{
        background: {M3['surface_container_low']};
    }}
    QFrame#toolBadge {{
        background: {M3['surface_container_lowest']};
        border: 1px solid {M3['outline_variant']};
        border-radius: 5px;
    }}
    QWidget#settingsNavPanel {{
        background: {M3['surface_container_low']};
        border-right: 1px solid {M3['outline_variant']};
    }}
    
    QPushButton {{ border-radius: 6px; padding: 6px 14px; border: 1px solid transparent; }}
    QPushButton[variant="primary"] {{ background: {M3['primary']}; color: {M3['on_primary']}; }}
    QPushButton[variant="primary"]:hover {{ background: {M3['primary_hover']}; }}
    QPushButton[variant="primary"]:pressed {{ background: {M3['primary_pressed']}; }}
    QPushButton[variant="tonal"] {{ background: {M3['surface_container_lowest']}; color: {M3['on_surface']}; border: 1px solid {M3['outline_variant']}; }}
    QPushButton[variant="tonal"]:hover {{ background: {M3['surface_container_high']}; }}
    QPushButton[variant="outlined"] {{ background: {M3['surface_container_lowest']}; color: {M3['on_surface']}; border: 1px solid {M3['outline_variant']}; }}
    QPushButton[variant="outlined"]:hover {{ background: {M3['surface_container_high']}; }}
    QPushButton[variant="ghost"] {{ background: transparent; color: {M3['on_surface_variant']}; }}
    QPushButton[variant="ghost"]:hover {{ background: {M3['surface_container_high']}; color: {M3['on_surface']}; }}
    QPushButton[variant="danger"] {{ background: {M3['error']}; color: {M3['on_error']}; }}
    QPushButton[variant="danger"]:hover {{ background: {M3['error_hover']}; }}
    QPushButton[variant="danger"]:pressed {{ background: {M3['error_pressed']}; }}
    QPushButton[variant="icon"] {{
        background: transparent;
        color: {M3['on_surface_variant']};
        border: none;
        border-radius: 6px;
        padding: 0px;
    }}
    QPushButton[variant="icon"]:hover {{ background: {M3['surface_container_high']}; }}
    QPushButton[variant="icon-danger"] {{
        background: transparent;
        color: {M3['on_surface_variant']};
        border: none;
        border-radius: 6px;
        padding: 0px;
    }}
    QPushButton[variant="icon-danger"]:hover {{
        background: {M3['error_container']};
        color: {M3['error']};
    }}
    QPushButton[compact="true"] {{
        padding: 4px 10px;
        border-radius: 6px;
        min-height: 20px;
    }}
    QFrame#agentToolGroupCard {{
        background: transparent;
        border: none;
    }}
    QPushButton#agentToolGroupToggle {{
        padding: 0px;
        min-height: 0px;
        text-align: left;
    }}
    QPushButton#gateHelpButton {{
        padding: 0px;
        min-height: 0px;
        border-radius: 5px;
        font-weight: 600;
    }}
    QPushButton[gateRowAction="true"] {{
        padding: 2px 8px;
        border-radius: 5px;
        min-height: 18px;
    }}
    QPushButton#gateHelpButton {{
        padding: 0px;
        border-radius: 5px;
        border: 1px solid {M3['outline_variant']};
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
        background: {M3['workspace_canvas']};
        border-bottom: 1px solid {M3['workspace_border']};
    }}
    QPushButton#conversationHistoryCollapseButton {{
        background: transparent;
        border: none;
        border-radius: 6px;
        padding: 0px;
    }}
    QPushButton#conversationHistoryCollapseButton:hover {{
        background: {M3['workspace_subtle']};
    }}
    QPushButton#conversationHistoryCollapseButton:pressed {{
        background: {M3['workspace_accent_soft']};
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
    QPushButton:disabled {{
        background: {M3['surface_container_highest']};
        color: {M3['on_surface_variant']};
        border-color: transparent;
    }}
    
    QLineEdit {{
        background: {M3['surface_container_lowest']};
        color: {M3['on_surface']};
        border: 1px solid {M3['outline_variant']};
        border-radius: 6px;
        padding: 7px 12px;
    }}
    QLineEdit:focus {{ border: 1px solid {M3['primary']}; }}
    QLineEdit[invalid="true"] {{ border: 1px solid {M3['error']}; }}
    QLineEdit:disabled {{ background: {M3['surface_container_high']}; }}
    QLineEdit[inputSize="large"] {{ padding: 9px 14px; min-height: 24px; }}
    QLineEdit[inputSize="small"] {{ padding: 4px 10px; min-height: 18px; }}
    QLineEdit[searchField="true"] {{ padding-left: 34px; }}
    QLineEdit[searchField="true"][inputSize="small"] {{ padding-left: 30px; }}
    QLineEdit[searchField="true"][inputSize="large"] {{ padding-left: 40px; }}
    
    QComboBox {{
        background: {M3['surface_container_lowest']};
        color: {M3['on_surface']};
        border: 1px solid {M3['outline_variant']};
        border-radius: 6px;
        padding: 7px 34px 7px 12px;
        min-height: 20px;
    }}
    QComboBox:hover {{ border-color: {M3['primary']}; }}
    QComboBox:focus {{ border: 1px solid {M3['primary']}; }}
    QComboBox::drop-down {{
        subcontrol-origin: padding;
        subcontrol-position: center right;
        width: 30px;
        border: none;
        background: transparent;
    }}
    QComboBox::down-arrow {{
        image: url("{_CHEVRON_URL}");
        width: 16px;
        height: 16px;
    }}
    QComboBox[comboSize="large"] {{
        padding: 9px 38px 9px 14px;
        min-height: 24px;
    }}
    QComboBox[comboSize="large"]::drop-down {{ width: 36px; }}
    QComboBox[comboSize="large"]::down-arrow {{ width: 18px; height: 18px; }}
    QComboBox[comboSize="small"] {{
        padding: 4px 28px 4px 10px;
        min-height: 18px;
    }}
    QComboBox[comboSize="small"]::drop-down {{ width: 24px; }}
    QComboBox[comboSize="small"]::down-arrow {{ width: 14px; height: 14px; }}
    
    QMenu {{
        background: {M3['surface_container_lowest']};
        color: {M3['on_surface']};
        border: 1px solid {M3['outline_variant']};
        border-radius: 6px;
        padding: 4px;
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
    QTabWidget::pane {{
        border: 1px solid {M3['outline_variant']};
        border-top-left-radius: 0px;
        border-top-right-radius: 6px;
        border-bottom-left-radius: 6px;
        border-bottom-right-radius: 6px;
        background: {M3['surface_container_lowest']};
        top: -1px;
    }}
    QTabBar::tab {{
        background: transparent;
        color: {M3['on_surface_variant']};
        border: 1px solid transparent;
        border-bottom: none;
        border-top-left-radius: 6px;
        border-top-right-radius: 6px;
        padding: 6px 14px;
        font-size: 12px;
    }}
    QTabBar::tab:hover {{ background: {M3['surface_container_high']}; }}
    QTabBar::tab:selected {{
        background: {M3['surface_container_lowest']};
        color: {M3['primary']};
        border: 1px solid {M3['outline_variant']};
        border-bottom: 1px solid {M3['surface_container_lowest']};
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
    QScrollArea#conversationHistoryList,
    QWidget#conversationHistoryContent {{
        background: transparent;
        border: none;
        outline: none;
    }}
    QScrollArea#conversationHistoryList QScrollBar:horizontal {{
        height: 0px;
        max-height: 0px;
    }}
    QLabel#conversationTitleLabel {{
        color: {M3['on_surface']};
        padding: 0px;
    }}
    QListWidget#workspaceMemberList::item {{
        padding: 6px 8px;
        border-radius: 6px;
        color: {M3['on_surface']};
    }}
    QListWidget#workspaceMemberList::item:selected {{
        background: {M3['primary_container']};
        color: {M3['on_primary_container']};
    }}
    QListWidget#settingsSectionList::item {{
        height: 36px;
        padding: 0px 12px;
        border-radius: 6px;
        color: {M3['on_surface_variant']};
    }}
    QListWidget#settingsSectionList::item:hover {{ background: {M3['surface_container_high']}; }}
    QListWidget#settingsSectionList::item:selected {{
        background: {M3['primary_container']};
        color: {M3['on_primary_container']};
        font-weight: 600;
    }}
    QFrame#knowledgeListPanel,
    QFrame#knowledgeDetailPanel {{
        background: {M3['surface_container_lowest']};
        border: 1px solid {M3['outline_variant']};
        border-radius: 8px;
    }}
    QListWidget#knowledgeEntryList {{
        background: transparent;
        border: none;
        outline: 0;
    }}
    QListWidget#knowledgeEntryList::item {{
        border: 1px solid transparent;
        border-radius: 8px;
        margin: 2px 0px;
        padding: 0px;
    }}
    QListWidget#knowledgeEntryList::item:hover {{
        background: {M3['surface_container_high']};
    }}
    QListWidget#knowledgeEntryList::item:selected {{
        background: {M3['primary_container']};
        border-color: {M3['primary']};
    }}
    QScrollArea#knowledgeDetailScroll,
    QWidget#knowledgeDetailContent,
    QWidget#knowledgeDetailMeta {{
        background: transparent;
        border: none;
    }}
    QFrame#knowledgeDetailDivider {{
        background: {M3['outline_variant']};
        border: none;
    }}
    QSplitter#knowledgeSplitter::handle {{ background: transparent; }}
    QLabel#knowledgeDetailTitle {{ color: {M3['on_surface']}; }}
    QLabel#knowledgeDetailSubtitle,
    QLabel#knowledgeMetaKey,
    QLabel#knowledgeHintLabel,
    QLabel#knowledgeListStateLabel,
    QLabel#knowledgeDetailStateLabel {{ color: {M3['on_surface_variant']}; }}
    QLabel#knowledgeMetaValue {{ color: {M3['on_surface']}; }}
    QDialog#knowledgeEditorDialog {{ background: {M3['surface']}; }}
    QFrame#knowledgeEditorMetaPanel,
    QFrame#knowledgeEditorFormPanel,
    QFrame#knowledgeEditorPreviewPanel {{
        background: {M3['surface_container_lowest']};
        border: 1px solid {M3['outline_variant']};
        border-radius: 8px;
    }}
    QScrollArea#knowledgeEditorFormScroll,
    QWidget#knowledgeEditorFormContent,
    QScrollArea#knowledgeEditorPreviewScroll,
    QWidget#knowledgeEditorPreviewContent {{
        background: transparent;
        border: none;
    }}
    QPlainTextEdit#knowledgeEditorBodyEdit {{
        background: {M3['surface_container_lowest']};
        color: {M3['on_surface']};
        border: 1px solid {M3['outline_variant']};
        border-radius: 6px;
        padding: 8px;
        selection-background-color: {M3['primary_container']};
        selection-color: {M3['on_primary_container']};
    }}
    QPlainTextEdit#knowledgeEditorBodyEdit:focus {{
        border-color: {M3['primary']};
    }}
    QSplitter#knowledgeEditorSplitter::handle {{ background: transparent; }}
    QLabel#knowledgeEditorTarget {{ color: {M3['on_surface_variant']}; }}
    QLabel#knowledgeEditorError {{ color: {M3['error']}; }}
    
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
    {_workspace_chat_qss()}
    {_new_conversation_dialog_qss()}
    {_workspace_confirm_dialog_qss()}
    """


def _radio_indicator_url(color: str, *, checked: bool) -> str:
    """生成主题色单选圆点 SVG 并写入临时目录，供 QSS image 引用。"""
    import hashlib
    import tempfile
    from pathlib import Path

    center = f'<circle cx="7" cy="7" r="3" fill="{color}"/>' if checked else ""
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" '
        'viewBox="0 0 14 14">'
        f'<circle cx="7" cy="7" r="5.75" fill="none" stroke="{color}" '
        'stroke-width="1.5"/>'
        f"{center}</svg>"
    )
    digest = hashlib.sha1(svg.encode("utf-8")).hexdigest()[:10]
    state = "checked" if checked else "unchecked"
    path = Path(tempfile.gettempdir()) / f"hek-radio-{state}-{digest}.svg"
    try:
        if not path.exists():
            path.write_text(svg, encoding="utf-8")
    except OSError:
        return ""
    return path.as_posix()


def _new_conversation_dialog_qss() -> str:
    """生成新建对话配置对话框的局部样式，沿用工作台中性色阶与细边框。"""
    panel = M3["workspace_panel"]
    border = M3["workspace_border"]
    border_strong = M3["workspace_border_strong"]
    ink = M3["workspace_ink"]
    muted = M3["workspace_muted"]
    accent_soft = M3["workspace_accent_soft"]
    accent_ink = M3["workspace_accent_ink"]
    subtle = M3["workspace_subtle"]
    primary = M3["primary"]
    primary_hover = M3["primary_hover"]
    primary_disabled = M3["surface_container_highest"]
    error = M3["error"]
    warning = M3["warning"]
    radio_unchecked = _radio_indicator_url(border_strong, checked=False)
    radio_checked = _radio_indicator_url(accent_ink, checked=True)
    radio_rules = ""
    if radio_unchecked and radio_checked:
        radio_rules = (
            f'QRadioButton#newConversationRadio::indicator:unchecked {{ image: url("{radio_unchecked}"); }}\n'
            f'QRadioButton#newConversationRadio::indicator:checked {{ image: url("{radio_checked}"); }}'
        )
    return f"""
    QDialog#newConversationDialog {{
        background: {panel};
        border: 1px solid {border};
        border-radius: 10px;
    }}
    QFrame#newConversationHeader,
    QFrame#newConversationFooter {{
        background: {panel};
        border: none;
    }}
    QFrame#newConversationHeader {{
        border-bottom: 1px solid {border};
    }}
    QFrame#newConversationFooter {{
        border-top: 1px solid {border};
    }}
    QLabel#newConversationTitle {{
        font-size: 15px;
        font-weight: 600;
        color: {ink};
    }}
    QScrollArea#newConversationScroll,
    QFrame#newConversationContent {{
        background: {panel};
        border: none;
    }}
    QLabel#newConversationFieldLabel {{
        font-size: 12px;
        font-weight: 600;
        color: {ink};
    }}
    QFrame#newConversationDivider {{
        background: {border};
        border: none;
    }}
    QFrame#newConversationStatusDot {{
        background: {muted};
        border: none;
        border-radius: 3px;
    }}
    QFrame#newConversationStatusDot[statusTone="ready"] {{ background: {M3['success']}; }}
    QFrame#newConversationStatusDot[statusTone="info"] {{ background: {accent_ink}; }}
    QFrame#newConversationStatusDot[statusTone="warning"] {{ background: {warning}; }}
    QFrame#newConversationStatusDot[statusTone="error"] {{ background: {error}; }}
    QComboBox#newConversationProjectCombo {{
        background: {panel};
        border: 1px solid {border_strong};
        border-radius: 6px;
        padding: 5px 24px 5px 10px;
        font-size: 12px;
        color: {ink};
    }}
    QComboBox#newConversationProjectCombo:hover,
    QComboBox#newConversationProjectCombo:focus {{ border-color: {primary}; }}
    QComboBox#newConversationProjectCombo[needsProject="true"] {{
        border: 1px solid {primary};
        background: {accent_soft};
        color: {accent_ink};
    }}
    QComboBox#newConversationProjectCombo::drop-down {{ width: 22px; }}
    QPushButton#newConversationBrowseButton,
    QPushButton#newConversationCancelButton {{
        font-size: 12px;
        padding: 4px 12px;
    }}
    QFrame#newConversationOptionList {{
        background: {panel};
        border: 1px solid {border};
        border-radius: 6px;
    }}
    QFrame#newConversationOptionRow {{
        background: {panel};
        border: none;
        border-bottom: 1px solid {border};
    }}
    QFrame#newConversationOptionRow[rowPosition="single"],
    QFrame#newConversationOptionRow[rowPosition="last"] {{
        border-bottom: none;
    }}
    QFrame#newConversationOptionRow[rowPosition="first"],
    QFrame#newConversationOptionRow[rowPosition="single"] {{
        border-top-left-radius: 6px;
        border-top-right-radius: 6px;
    }}
    QFrame#newConversationOptionRow[rowPosition="last"],
    QFrame#newConversationOptionRow[rowPosition="single"] {{
        border-bottom-left-radius: 6px;
        border-bottom-right-radius: 6px;
    }}
    QFrame#newConversationOptionRow:hover {{ background: {subtle}; }}
    QFrame#newConversationOptionRow[selected="true"] {{ background: {accent_soft}; }}
    QFrame#newConversationOptionRow[selected="true"]:hover {{ background: {accent_soft}; }}
    QFrame#newConversationOptionRow:disabled {{ background: {panel}; }}
    QFrame#newConversationOptionRow:disabled QLabel {{ color: {muted}; }}
    QLabel#newConversationOptionName {{
        color: {ink};
        font-weight: 500;
    }}
    QFrame#newConversationOptionRow[selected="true"] QLabel#newConversationOptionName {{
        color: {accent_ink};
        font-weight: 600;
    }}
    QLabel#newConversationOptionDesc {{
        color: {muted};
    }}
    QFrame#newConversationOptionRow[selected="true"] QLabel#newConversationOptionDesc {{
        color: {muted};
    }}
    QRadioButton#newConversationRadio {{
        spacing: 0px;
        padding: 0px;
        background: transparent;
        border: none;
    }}
    QRadioButton#newConversationRadio::indicator {{
        width: 14px;
        height: 14px;
        border: none;
        background: transparent;
        margin: 0px;
    }}
    {radio_rules}
    QLabel#newConversationOptionTag {{
        font-size: 10px;
        color: {muted};
        border: 1px solid {border};
        border-radius: 4px;
        padding: 1px 6px;
    }}
    QFrame#newConversationOptionRow[selected="true"] QLabel#newConversationOptionTag {{
        color: {accent_ink};
        border-color: {accent_ink};
    }}
    QPlainTextEdit#newConversationPromptEdit {{
        background: {panel};
        border: 1px solid {border_strong};
        border-radius: 6px;
        padding: 8px 10px;
        font-size: 12px;
        color: {ink};
    }}
    QPlainTextEdit#newConversationPromptEdit:focus {{ border-color: {primary}; }}
    QPushButton#newConversationCreateButton {{
        background: {primary};
        color: {M3['on_primary']};
        border: 1px solid {primary};
        border-radius: 6px;
        font-size: 12px;
        font-weight: 600;
    }}
    QPushButton#newConversationCreateButton:hover {{ background: {primary_hover}; }}
    QPushButton#newConversationCreateButton:disabled {{
        background: {primary_disabled};
        color: {muted};
        border-color: {primary_disabled};
    }}
    """


def _workspace_confirm_dialog_qss() -> str:
    """工作台风格的确认对话框：沿用中性面板、细边框与紧凑控件。"""
    panel = M3["workspace_panel"]
    border = M3["workspace_border"]
    border_strong = M3["workspace_border_strong"]
    ink = M3["workspace_ink"]
    muted = M3["workspace_muted"]
    subtle = M3["workspace_subtle"]
    accent_ink = M3["workspace_accent_ink"]
    error = M3["error"]
    error_hover = M3["error_hover"]
    on_error = M3["on_error"]
    return f"""
    QDialog#workspaceConfirmDialog {{
        background: {panel};
        border: 1px solid {border};
        border-radius: 10px;
    }}
    QDialog#workspaceConfirmDialog QLabel#confirmHeadingLabel {{
        color: {ink};
        font-size: 15px;
        font-weight: 600;
    }}
    QDialog#workspaceConfirmDialog QLabel#confirmMessageLabel,
    QDialog#workspaceConfirmDialog QLabel#confirmHelperLabel {{
        color: {muted};
        font-size: 12px;
    }}
    QDialog#workspaceConfirmDialog QFrame#confirmDivider {{
        background: {border};
        border: none;
        height: 1px;
    }}
    QDialog#workspaceConfirmDialog QPushButton#confirmCancelButton {{
        background: {panel};
        color: {ink};
        border: 1px solid {border_strong};
        border-radius: 6px;
        padding: 5px 14px;
        font-size: 12px;
    }}
    QDialog#workspaceConfirmDialog QPushButton#confirmCancelButton:hover {{
        background: {subtle};
        border-color: {accent_ink};
    }}
    QDialog#workspaceConfirmDialog QPushButton#confirmApplyButton {{
        background: {error};
        color: {on_error};
        border: 1px solid {error};
        border-radius: 6px;
        padding: 5px 14px;
        font-size: 12px;
        font-weight: 600;
    }}
    QDialog#workspaceConfirmDialog QPushButton#confirmApplyButton:hover {{
        background: {error_hover};
    }}
    QDialog#workspaceConfirmDialog QPushButton#confirmApplyButton[variant="primary"] {{
        background: {accent_ink};
        border-color: {accent_ink};
        color: {M3['on_primary']};
    }}
    """


def _workspace_chat_qss() -> str:
    """生成仅作用于 Agent 工作台页面的局部样式，保持其他页面原有视觉。"""
    return f"""
    #workspaceChatPage {{
        background: {M3['workspace_canvas']};
    }}
    #workspaceChatPage QFrame#conversationSidebar {{
        background: {M3['workspace_panel']};
        border: none;
        border-right: 1px solid {M3['workspace_border']};
    }}
    #workspaceChatPage QLabel#historyTitleLabel {{
        font-size: 12px;
        font-weight: 600;
        color: {M3['workspace_muted']};
    }}
    #workspaceChatPage QPushButton#workspaceNewConversationButton {{
        background: {M3['workspace_accent_soft']};
        color: {M3['workspace_accent_ink']};
        border: 1px solid transparent;
        border-radius: 8px;
        padding: 6px 10px;
        font-size: 12px;
        font-weight: 600;
    }}
    #workspaceChatPage QPushButton#workspaceNewConversationButton:hover {{
        border-color: {M3['primary']};
        color: {M3['workspace_accent_ink']};
    }}
    #workspaceChatPage QPushButton#workspaceNewConversationButton:pressed {{
        background: {M3['primary']};
        border-color: {M3['primary']};
        color: {M3['on_primary']};
    }}
    #workspaceChatPage QPushButton#workspaceNewConversationButton:disabled {{
        background: {M3['workspace_subtle']};
        color: {M3['workspace_muted']};
        border-color: transparent;
    }}
    #workspaceChatPage QScrollArea#conversationHistoryList,
    #workspaceChatPage QWidget#conversationHistoryContent {{
        background: transparent;
        border: none;
        outline: none;
    }}
    #workspaceChatPage QPushButton#conversationGroupHeader {{
        background: transparent;
        border: none;
        border-radius: 6px;
        padding: 0px;
        text-align: left;
    }}
    #workspaceChatPage QPushButton#conversationGroupHeader:hover {{
        background: {M3['workspace_subtle']};
    }}
    #workspaceChatPage QLabel#conversationGroupIcon {{
        color: {M3['workspace_muted']};
        padding: 0px;
    }}
    #workspaceChatPage QLabel#conversationGroupChevron {{
        color: {M3['workspace_muted']};
        padding: 0px;
    }}
    #workspaceChatPage QLabel#conversationGroupName {{
        font-size: 11px;
        font-weight: 600;
        color: {M3['workspace_muted']};
        padding: 0px;
    }}
    #workspaceChatPage QLabel#conversationGroupCount {{
        font-size: 10px;
        color: {M3['workspace_muted']};
        background: {M3['workspace_subtle']};
        border-radius: 9px;
        padding: 1px 6px;
    }}
    #workspaceChatPage QWidget#conversationGroupBody {{
        background: transparent;
        border: none;
    }}
    #workspaceChatPage QFrame#conversationRow {{
        background: transparent;
        border: 1px solid transparent;
        border-radius: 8px;
    }}
    #workspaceChatPage QFrame#conversationRow:hover {{
        background: {M3['workspace_subtle']};
    }}
    #workspaceChatPage QFrame#conversationRow[active="true"] {{
        background: {M3['workspace_accent_soft']};
    }}
    #workspaceChatPage QFrame#conversationActiveIndicator {{
        background: transparent;
        border: none;
        border-radius: 2px;
    }}
    #workspaceChatPage QFrame#conversationActiveIndicator[active="true"] {{
        background: {M3['workspace_accent_ink']};
    }}
    #workspaceChatPage QLabel#conversationTitleLabel {{
        color: {M3['workspace_ink']};
        padding: 0px;
        font-size: 12px;
        font-weight: 500;
    }}
    #workspaceChatPage QLabel#conversationTitleLabel[m3Color="workspace_accent_ink"] {{
        color: {M3['workspace_accent_ink']};
        font-weight: 600;
    }}
    #workspaceChatPage QLabel#conversationPreviewLabel {{
        color: {M3['workspace_muted']};
        font-size: 11px;
        padding: 0px;
    }}
    QPushButton#conversationContextAction {{
        background: transparent;
        border: none;
        border-radius: 6px;
        padding: 0px 12px;
        text-align: left;
        color: {M3['error']};
        font-size: 12px;
    }}
    QPushButton#conversationContextAction:hover {{
        background: {M3['error_container']};
    }}
    QPushButton#conversationContextAction:pressed {{
        background: {M3['error']};
        color: {M3['on_error']};
    }}
    #workspaceChatPage QLabel#conversationEmptyLabel {{
        color: {M3['workspace_muted']};
        font-size: 12px;
        padding: 16px 8px;
    }}
    #workspaceChatPage QFrame#workspaceConfigBar {{
        background: transparent;
        border: none;
        border-radius: 0px;
    }}
    #workspaceChatPage QFrame#workspaceTopBar {{
        background: {M3['workspace_panel']};
        border: none;
        border-bottom: 1px solid {M3['workspace_border']};
    }}
    #workspaceChatPage QLabel#workspaceTitleLabel {{
        font-size: 15px;
        font-weight: 600;
        color: {M3['workspace_ink']};
    }}
    #workspaceChatPage QLabel#workspaceFieldLabel {{
        font-size: 11px;
        color: {M3['workspace_muted']};
    }}
    #workspaceChatPage QComboBox#workspaceAgentCombo {{
        background: transparent;
        border: 1px solid {M3['workspace_border']};
        border-radius: 6px;
        padding: 3px 24px 3px 8px;
        font-size: 12px;
        color: {M3['workspace_ink']};
    }}
    #workspaceChatPage QComboBox#workspaceAgentCombo:hover {{
        border-color: {M3['workspace_border_strong']};
        background: {M3['workspace_subtle']};
    }}
    #workspaceChatPage QComboBox#workspaceAgentCombo:focus {{
        border-color: {M3['primary']};
    }}
    #workspaceChatPage QComboBox#workspaceAgentCombo::drop-down {{ width: 22px; }}
    #workspaceChatPage QLabel#workspaceStatusLabel {{
        font-size: 11px;
        color: {M3['workspace_muted']};
    }}
    #workspaceChatPage QLabel#workspaceStatusLabel[m3Color="error"] {{
        color: {M3['error']};
    }}
    #workspaceChatPage QLabel#workspaceStatusLabel[m3Color="primary"] {{
        color: {M3['primary']};
    }}
    #workspaceChatPage QFrame#workspaceStatusDot {{
        background: {M3['workspace_muted']};
        border: none;
        border-radius: 3px;
    }}
    #workspaceChatPage QFrame#workspaceStatusDot[statusTone="ready"] {{ background: {M3['success']}; }}
    #workspaceChatPage QFrame#workspaceStatusDot[statusTone="info"] {{ background: {M3['primary']}; }}
    #workspaceChatPage QFrame#workspaceStatusDot[statusTone="warning"] {{ background: {M3['warning']}; }}
    #workspaceChatPage QFrame#workspaceStatusDot[statusTone="error"] {{ background: {M3['error']}; }}
    #workspaceChatPage QPushButton#workspaceRefreshButton {{
        background: transparent;
        color: {M3['workspace_muted']};
        border-radius: 6px;
    }}
    #workspaceChatPage QPushButton#workspaceRefreshButton:hover {{
        background: {M3['workspace_subtle']};
        color: {M3['workspace_ink']};
    }}
    #workspaceChatPage QPushButton#workspaceSettingsButton {{
        background: {M3['workspace_panel']};
        color: {M3['workspace_ink']};
        border: 1px solid {M3['workspace_border_strong']};
        border-radius: 6px;
        padding: 4px 12px;
        font-size: 12px;
    }}
    #workspaceChatPage QPushButton#workspaceSettingsButton:hover {{
        background: {M3['workspace_subtle']};
    }}
    #workspaceChatPage QPushButton#workspaceDocsButton {{
        background: transparent;
        color: {M3['workspace_muted']};
        border-radius: 6px;
    }}
    #workspaceChatPage QPushButton#workspaceDocsButton:hover {{
        background: {M3['workspace_subtle']};
        color: {M3['workspace_ink']};
    }}
    #workspaceChatPage QPushButton#workspaceDocsButton[active="true"] {{
        background: {M3['workspace_accent_soft']};
        color: {M3['workspace_accent_ink']};
    }}
    #workspaceChatPage QFrame#markdownReaderPanel {{
        background: {M3['workspace_panel']};
        border: 1px solid {M3['workspace_border']};
        border-radius: 8px;
    }}
    #workspaceChatPage QLabel#markdownReaderTitle {{
        font-size: 12px;
        font-weight: 600;
        color: {M3['workspace_ink']};
    }}
    #workspaceChatPage QLabel#markdownReaderCount {{
        font-size: 11px;
        color: {M3['workspace_muted']};
    }}
    #workspaceChatPage QListWidget#markdownFileList {{
        background: transparent;
        border: none;
        outline: none;
    }}
    #workspaceChatPage QListWidget#markdownFileList::item {{
        padding: 5px 6px;
        margin: 1px 0px;
        border-radius: 5px;
        color: {M3['workspace_ink']};
        font-size: 12px;
    }}
    #workspaceChatPage QListWidget#markdownFileList::item:hover {{
        background: {M3['workspace_subtle']};
    }}
    #workspaceChatPage QListWidget#markdownFileList::item:selected {{
        background: {M3['workspace_accent_soft']};
        color: {M3['workspace_accent_ink']};
    }}
    #workspaceChatPage QListWidget#skillDraftFileList {{
        background: transparent;
        border: 1px solid {M3['outline_variant']};
        border-radius: 6px;
        outline: none;
        padding: 2px;
    }}
    #workspaceChatPage QListWidget#skillDraftFileList::item {{
        padding: 4px 6px;
        border-radius: 4px;
        color: {M3['workspace_ink']};
        font-size: 12px;
    }}
    #workspaceChatPage QListWidget#skillDraftFileList::item:selected {{
        background: {M3['workspace_accent_soft']};
        color: {M3['workspace_accent_ink']};
    }}
    #workspaceChatPage QPlainTextEdit#skillDraftFilePreview {{
        background: {M3['surface_container_low']};
        border: 1px solid {M3['outline_variant']};
        border-radius: 6px;
        padding: 6px;
        color: {M3['workspace_ink']};
        font-family: monospace;
        font-size: 12px;
    }}
    #workspaceChatPage QStackedWidget#markdownStack {{
        background: transparent;
        border: none;
    }}
    #workspaceChatPage QWidget#markdownView {{
        background: transparent;
        border: none;
    }}
    #workspaceChatPage QTextBrowser#markdownTextFallback {{
        background: transparent;
        border: none;
        color: {M3['workspace_ink']};
        selection-background-color: {M3['workspace_accent_soft']};
        selection-color: {M3['workspace_accent_ink']};
    }}
    #workspaceChatPage QLabel#markdownStateLabel {{
        color: {M3['workspace_muted']};
        font-size: 12px;
    }}
    #workspaceChatPage QPushButton#markdownFilesButton,
    #workspaceChatPage QPushButton#markdownRefreshButton,
    #workspaceChatPage QPushButton#markdownCloseButton {{
        background: transparent;
        color: {M3['workspace_muted']};
        border-radius: 6px;
    }}
    #workspaceChatPage QPushButton#markdownFilesButton:hover,
    #workspaceChatPage QPushButton#markdownRefreshButton:hover,
    #workspaceChatPage QPushButton#markdownCloseButton:hover {{
        background: {M3['workspace_subtle']};
        color: {M3['workspace_ink']};
    }}
    #workspaceChatPage QPushButton#markdownFilesButton[active="true"] {{
        background: {M3['workspace_accent_soft']};
        color: {M3['workspace_accent_ink']};
    }}
    #workspaceChatPage QSplitter#workspaceContentSplitter::handle {{
        background: transparent;
    }}
    #workspaceChatPage QSplitter#workspaceContentSplitter::handle:hover {{
        background: {M3['workspace_border']};
        border-radius: 3px;
    }}
    #workspaceChatPage QFrame#workspaceChatDock {{
        background: {M3['workspace_panel']};
        border: 1px solid {M3['workspace_border']};
        border-radius: 8px;
    }}
    #workspaceChatPage QLabel#agentDockIcon {{
        background: transparent;
        color: {M3['primary']};
        border-radius: 0px;
    }}
    #workspaceChatPage QLabel#agentDockTitle {{
        font-size: 13px;
        font-weight: 600;
        color: {M3['workspace_ink']};
    }}
    #workspaceChatPage QFrame#agentMessageCard,
    #workspaceChatPage QFrame#agentStreamCard,
    #workspaceChatPage QFrame#agentProgressCard {{
        background: transparent;
        border: none;
        border-radius: 0px;
    }}
    #workspaceChatPage QLabel#agentMessageAvatar {{
        background: transparent;
        color: {M3['primary']};
        border-radius: 0px;
    }}
    #workspaceChatPage QLabel#agentReplyText,
    #workspaceChatPage QTextBrowser#agentReplyText {{
        font-size: 13px;
        color: {M3['workspace_ink']};
    }}
    #workspaceChatPage QFrame#agentUserBubble {{
        background: {M3['workspace_subtle']};
        border: 1px solid {M3['workspace_border']};
        border-radius: 8px;
    }}
    #workspaceChatPage QFrame#agentUserTag {{
        background: {M3['workspace_accent_soft']};
        border: 1px solid {M3['workspace_border']};
        border-radius: 5px;
    }}
    #workspaceChatPage QLabel#agentUserTagIcon,
    #workspaceChatPage QLabel#agentUserTagText {{
        color: {M3['workspace_accent_ink']};
    }}
    #workspaceChatPage QFrame#agentGateCard {{
        background: {M3['workspace_panel']};
        border: 1px solid {M3['workspace_border']};
        border-left: 3px solid {M3['success']};
        border-radius: 6px;
    }}
    #workspaceChatPage QFrame#agentGateCard[tone="success"] {{
        background: {M3['success_container']};
        border: 1px solid {M3['workspace_border']};
        border-left: 3px solid {M3['success']};
    }}
    #workspaceChatPage QFrame#agentGateCard[tone="error"] {{
        background: {M3['error_container']};
        border: 1px solid {M3['workspace_border']};
        border-left: 3px solid {M3['error']};
    }}
    #workspaceChatPage QLabel#agentStreamText {{
        background: {M3['workspace_subtle']};
        color: {M3['workspace_ink']};
        border: 1px solid {M3['workspace_border']};
        border-radius: 6px;
        padding: 6px 8px;
        font-size: 12px;
    }}
    #workspaceChatPage QFrame#agentComposer {{
        background: {M3['workspace_panel']};
        border: 1px solid {M3['workspace_border_strong']};
        border-radius: 8px;
    }}
    #workspaceChatPage QFrame#agentComposer[focused="true"] {{
        border: 1px solid {M3['primary']};
    }}
    #workspaceChatPage QPlainTextEdit#agentInputField {{
        font-size: 13px;
        color: {M3['workspace_ink']};
    }}
    #workspaceChatPage QComboBox#agentPermissionModeCombo {{
        background: transparent;
        border: 1px solid {M3['workspace_border']};
        border-radius: 6px;
        padding: 3px 24px 3px 8px;
        font-size: 11px;
        color: {M3['workspace_muted']};
    }}
    #workspaceChatPage QPushButton#agentSendButton {{
        background: {M3['primary']};
        color: {M3['on_primary']};
        border: none;
        border-radius: 6px;
        min-width: 26px;
        max-width: 26px;
        min-height: 26px;
        max-height: 26px;
    }}
    #workspaceChatPage QPushButton#agentSendButton:hover {{
        background: {M3['primary_hover']};
    }}
    #workspaceChatPage QPushButton#agentSendButton:disabled {{
        background: {M3['workspace_subtle']};
        color: {M3['workspace_muted']};
    }}
    #workspaceChatPage QPushButton#agentSendButton[action="stop"] {{
        background: {M3['error']};
        color: {M3['on_error']};
    }}
    #workspaceChatPage QPushButton#agentSendButton[action="stop"]:hover {{
        background: {M3['error_hover']};
    }}
    #workspaceChatPage QLabel#statusTag {{
        font-size: 11px;
        padding: 2px 7px;
        border-radius: 5px;
    }}
    #workspaceChatPage QFrame#agentQuestionCard {{
        border: 1px solid {M3['warning']};
        border-radius: 6px;
    }}
    #workspaceChatPage QFrame#agentQuestionCard[resolved="true"] {{
        background: {M3['success_container']};
        border: 1px solid {M3['success']};
        border-radius: 6px;
    }}
    #workspaceChatPage QFrame#agentPermissionPrompt {{
        background: {M3['warning_container']};
        border: none;
        border-bottom: 1px solid {M3['workspace_border']};
        border-radius: 0px;
    }}
    #workspaceChatPage QFrame#agentPermissionCard {{
        background: transparent;
        border: none;
    }}
    #workspaceChatPage QPushButton#agentPermissionToggle {{
        padding: 0px;
        min-height: 0px;
        text-align: left;
    }}
    #workspaceChatPage QFrame#agentErrorCard {{
        border: 1px solid {M3['error']};
        border-radius: 6px;
    }}
    #workspaceChatPage QLabel#workspaceFooterLabel {{
        font-size: 11px;
        color: {M3['workspace_muted']};
    }}
    #workspaceChatPage QPushButton#workspacePanelToggle {{
        background: transparent;
        color: {M3['workspace_muted']};
        border-radius: 6px;
    }}
    #workspaceChatPage QPushButton#workspacePanelToggle:hover {{
        background: {M3['workspace_subtle']};
        color: {M3['workspace_ink']};
    }}
    #workspaceChatPage QPushButton#workspacePanelToggle[active="true"] {{
        background: {M3['workspace_accent_soft']};
        color: {M3['workspace_accent_ink']};
    }}
    #workspaceChatPage QFrame#sessionWorkspacePanel {{
        background: {M3['workspace_panel']};
        border: 1px solid {M3['workspace_border']};
        border-radius: 8px;
    }}
    #workspaceChatPage QLabel#sessionWorkspaceTitle {{
        font-size: 12px;
        font-weight: 600;
        color: {M3['workspace_ink']};
    }}
    #workspaceChatPage QLabel#sessionWorkspacePendingTitle {{
        font-size: 11px;
        font-weight: 600;
        color: {M3['warning']};
    }}
    #workspaceChatPage QFrame#sessionWorkspacePendingCard {{
        background: {M3['warning_container']};
        border: 1px solid {M3['warning']};
        border-radius: 6px;
    }}
    #workspaceChatPage QPushButton[sessionTab="true"] {{
        background: transparent;
        border: none;
        border-radius: 5px;
        padding: 3px 4px;
        font-size: 11px;
        color: {M3['workspace_muted']};
    }}
    #workspaceChatPage QPushButton[sessionTab="true"]:hover {{
        background: {M3['workspace_subtle']};
        color: {M3['workspace_ink']};
    }}
    #workspaceChatPage QPushButton[sessionTab="true"]:checked {{
        background: {M3['workspace_accent_soft']};
        color: {M3['workspace_accent_ink']};
        font-weight: 600;
    }}
    #workspaceChatPage QPushButton[sessionFilter="true"] {{
        background: transparent;
        border: none;
        border-radius: 4px;
        padding: 2px 6px;
        font-size: 10px;
        color: {M3['workspace_muted']};
    }}
    #workspaceChatPage QPushButton[sessionFilter="true"]:hover {{
        background: {M3['workspace_subtle']};
        color: {M3['workspace_ink']};
    }}
    #workspaceChatPage QPushButton[sessionFilter="true"]:checked {{
        background: {M3['workspace_accent_soft']};
        color: {M3['workspace_accent_ink']};
        font-weight: 600;
    }}
    #workspaceChatPage QScrollArea#sessionWorkspaceScroll,
    #workspaceChatPage QWidget#sessionWorkspaceContent {{
        background: transparent;
        border: none;
    }}
    #workspaceChatPage QFrame#sessionWorkspaceCard {{
        background: {M3['workspace_panel']};
        border: 1px solid {M3['workspace_border']};
        border-radius: 6px;
    }}
    #workspaceChatPage QFrame#sessionWorkspaceCard[tone="error"] {{
        border-color: {M3['error']};
    }}
    #workspaceChatPage QFrame#sessionWorkspaceRow {{
        background: transparent;
        border: none;
    }}
    #workspaceChatPage QLabel#sessionWorkspaceStreamText {{
        color: {M3['workspace_ink']};
    }}
    #workspaceChatPage QLabel#sessionWorkspaceTag {{
        font-size: 10px;
        color: {M3['workspace_accent_ink']};
        border: 1px solid {M3['workspace_border_strong']};
        border-radius: 4px;
        padding: 1px 6px;
    }}
    #workspaceChatPage QPushButton#sessionWorkspaceOption {{
        text-align: left;
        padding: 4px 10px;
    }}
    #workspaceChatPage QPushButton#sessionWorkspaceOption:checked {{
        background: {M3['primary_container']};
        border-color: {M3['primary']};
        color: {M3['on_primary_container']};
        font-weight: 600;
    }}
    #workspaceChatPage QPushButton#sessionWorkspaceCollapseHeader {{
        background: transparent;
        border: none;
        padding: 0px;
        text-align: left;
        font-size: 11px;
    }}
    #workspaceChatPage QPushButton#sessionWorkspaceCollapseHeader:hover {{
        background: {M3['workspace_subtle']};
        border-radius: 6px;
    }}
    #workspaceChatPage QPushButton#sessionWorkspaceCollapseToggle {{
        background: transparent;
        border: none;
        padding: 0px;
        color: {M3['workspace_muted']};
        font-family: "Material Icons";
    }}
    #workspaceChatPage QPushButton#sessionWorkspaceCollapseToggle:hover {{
        background: {M3['workspace_subtle']};
        border-radius: 4px;
        color: {M3['workspace_ink']};
    }}
    #workspaceChatPage QWidget#sessionWorkspaceCollapseBody {{
        background: transparent;
        border: none;
    }}
    """


def _rgba(hex_color: str, alpha: float) -> str:
    """把主题十六进制色转换为 QSS rgba 字符串，供半透明浮层使用。"""
    color = QColor(hex_color)
    value = max(0, min(255, int(round(alpha * 255))))
    return f"rgba({color.red()}, {color.green()}, {color.blue()}, {value})"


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
            " border-radius: 5px; padding: 2px 8px; }"
        )
    rules.append(
        f'QLabel[m3Notice="error"] {{ background: {M3["error_container"]};'
        f' color: {M3["on_error_container"]}; border: 1px solid {M3["error"]};'
        " border-radius: 6px; padding: 7px 10px; }"
    )
    rules.append(
        f'QLabel[m3Notice="info"] {{ background: {M3["primary_container"]};'
        f' color: {M3["on_primary_container"]}; border: 1px solid {M3["outline_variant"]};'
        " border-radius: 6px; padding: 7px 10px; }"
    )
    rules.append(
        "QLabel#statusTag { background: transparent;"
        f" color: {M3['on_surface_variant']}; border: 1px solid {M3['outline_variant']};"
        " border-radius: 5px; padding: 1px 7px; }"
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
        " border-radius: 5px; padding: 2px 8px; }"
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
        f"QLabel#envTag {{ background: {M3['surface_container_lowest']};"
        f" color: {M3['on_surface_variant']}; border: 1px solid {M3['outline_variant']};"
        " border-radius: 5px; padding: 2px 8px; }"
    )
    rules.append(
        f"QFrame#envLoadingTag {{ background: {M3['surface_container_lowest']};"
        f" border: 1px solid {M3['outline_variant']}; border-radius: 5px; }}"
    )
    rules.append(
        f"QFrame#envToolTag {{ background: {M3['surface_container_lowest']};"
        f" border: 1px solid {M3['outline_variant']}; border-radius: 5px; }}"
    )
    rules.append(
        f"QFrame#envToolTag QLabel#envToolText {{ color: {M3['on_surface_variant']};"
        " background: transparent; }"
    )
    rules.append("QLabel#envToolIcon { background: transparent; }")
    rules.append(
        f"QPushButton#tagInstallButton {{ background: {M3['warning_container']};"
        f" color: {M3['on_warning_container']}; border: 1px solid {M3['warning']};"
        " border-radius: 5px; padding: 2px 8px; }"
    )
    rules.append(
        f"QPushButton#tagInstallButton:hover {{ background: {M3['warning']};"
        f" color: {M3['on_warning']}; }}"
    )
    rules.append(
        f"QPushButton#tagInstallButton:disabled {{ background: {M3['surface_container_high']};"
        f" color: {M3['on_surface_variant']}; border-color: {M3['outline_variant']}; }}"
    )
    rules.append(
        f"QLabel#workspaceIcon {{ background: {M3['surface_container']};"
        f" color: {M3['on_surface_variant']}; border: 1px solid {M3['outline_variant']};"
        " border-radius: 6px; }"
    )
    rules.append(
        f"QLabel#ownerTag {{ background: {M3['surface_container']};"
        f" color: {M3['on_surface_variant']}; border: 1px solid {M3['outline_variant']};"
        " border-radius: 4px; padding: 1px 6px; }"
    )
    rules.append(
        f"QLabel#idTag {{ background: transparent;"
        f" color: {M3['on_surface_variant']}; border: 1px solid {M3['outline_variant']};"
        " border-radius: 4px; padding: 1px 6px; }"
    )
    rules.append(
        f"QLabel#settingsNavTitle {{ color: {M3['on_surface']}; padding-left: 6px;"
        " background: transparent; }"
    )
    rules.append(
        f"QFrame#materialComboPopupContainer {{ background: {M3['surface_container_lowest']};"
        f" border: 1px solid {M3['outline_variant']}; border-radius: 6px; }}"
    )
    rules.append(
        f"QListView#materialComboPopup {{ background: {M3['surface_container_lowest']};"
        f" color: {M3['on_surface']}; border: none; outline: 0; }}"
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
    button.setProperty("hekFontRole", "label_large")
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
    from . import metrics

    metrics.fixed_size(button, 40, 40)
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
    from . import metrics

    logical = max(1, metrics.px(size))
    physical = max(1, int(round(logical * ratio)))
    pixmap = QPixmap(physical, physical)
    pixmap.setDevicePixelRatio(physical / logical)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(QColor(color or M3["on_surface_variant"]))
    painter.setFont(icon_font(physical, scaled=False))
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
    label.setProperty("hekFontRole", role)
    label.setFont(make_font(role))
    label.setProperty("labelRole", role)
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
    label.setProperty("hekFontRole", "body_medium")
    label.setFont(make_font("body_medium"))
    label.setProperty("m3Notice", tone if tone in ("error", "info") else "info")
    return label


def make_progress(parent: QWidget | None = None) -> QProgressBar:
    bar = QProgressBar(parent)
    bar.setRange(0, 0)
    bar.setTextVisible(False)
    from . import metrics

    metrics.fixed_size(bar, 180, 4)
    return bar


def repolish(widget: QWidget) -> None:
    """Re-apply the style sheet after a dynamic property changes."""
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
