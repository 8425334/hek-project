"""Workspace settings dialog components (basic info, members, preferences)."""

from .basic_section import BasicInfoSection, binding_status_text
from .dialog import SECTION_KEYS, WorkspaceSettingsDialog
from .members_section import MembersSection
from .preferences_section import AGENT_LANGUAGE_OPTIONS, PreferencesSection

__all__ = [
    "AGENT_LANGUAGE_OPTIONS",
    "BasicInfoSection",
    "MembersSection",
    "PreferencesSection",
    "SECTION_KEYS",
    "WorkspaceSettingsDialog",
    "binding_status_text",
]
