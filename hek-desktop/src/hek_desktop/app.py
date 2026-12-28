"""Desktop application entry point.

PySide6 is imported lazily so Core/CLI tests and CI without Qt still work.
Install desktop dependencies with: python -m pip install -e desktop
"""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    try:
        from PySide6.QtWidgets import QApplication  # type: ignore[import-not-found]
    except ImportError:
        print(
            "PySide6 is required for HEK Desktop. Install with: python -m pip install -e desktop",
            file=sys.stderr,
        )
        return 2

    from .platform_support import set_windows_app_user_model_id
    from .single_instance import DEFAULT_INSTANCE_KEY, SingleInstanceGuard
    from .theme import app_icon, register_fonts
    from .windows.main_window import APPLICATION, ORGANIZATION, MainWindow

    args = list(sys.argv if argv is None else argv)
    # Must happen before QApplication/windows exist so the Windows taskbar
    # uses the HEK icon instead of the host python.exe icon.
    set_windows_app_user_model_id()
    app = QApplication(args)
    app.setOrganizationName(ORGANIZATION)
    app.setApplicationName(APPLICATION)
    register_fonts()
    app.setWindowIcon(app_icon())
    try:
        from hek_core.engine.onboarding.guide import ensure_guide  # type: ignore[import-not-found]

        ensure_guide()
    except Exception:  # noqa: BLE001 - Core guide is best-effort at startup
        pass

    guard = SingleInstanceGuard(DEFAULT_INSTANCE_KEY)
    try:
        if not guard.try_acquire(args[1:]):
            return 0  # arguments were forwarded to the running instance
        window = MainWindow()
        guard.message_received.connect(window.handle_external_args)
        window.show()
        return int(app.exec())
    finally:
        guard.close()


if __name__ == "__main__":
    raise SystemExit(main())
