"""Small platform-specific integrations for the Desktop shell."""

from __future__ import annotations

import os

APP_USER_MODEL_ID = "HEK.HekDesktop.2"


def set_windows_app_user_model_id(app_id: str = APP_USER_MODEL_ID) -> bool:
    """Give the process an explicit Windows AppUserModelID.

    Without an explicit AppUserModelID Windows groups the taskbar button by
    the host executable (``python.exe`` / the pip console launcher) and shows
    the Python icon instead of the icon set with ``QApplication.setWindowIcon``.
    Must be called before the first window is created. Returns True when the
    Windows API accepted the id; always False on other platforms.
    """
    if os.name != "nt" or not app_id:
        return False
    try:
        import ctypes

        shell32 = ctypes.windll.shell32  # type: ignore[attr-defined]
        result = shell32.SetCurrentProcessExplicitAppUserModelID(
            ctypes.c_wchar_p(str(app_id))
        )
        return int(result) == 0
    except Exception:  # noqa: BLE001 - best effort, never block startup
        return False


__all__ = ["APP_USER_MODEL_ID", "set_windows_app_user_model_id"]
