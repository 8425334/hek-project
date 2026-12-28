"""Composed, reusable UI components for the V2 desktop shell.

Layering convention:
- ``ui/``         design-system primitives (style sheet, buttons, labels, spinner, combo)
- ``components/`` composed widgets, rows, dialogs and sections reused by pages/windows
- ``pages/``      page controllers: lifecycle, state, async work, navigation and i18n
                  orchestration only — no widget classes defined here
- ``windows/``    top-level window shells
"""
