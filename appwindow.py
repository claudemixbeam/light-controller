"""Frameless app window helpers for ``run.py --window`` (pywebview).

The window has no system title bar. The web UI draws its own minimize,
maximize and close buttons in the top bar and calls :class:`WindowApi`
through ``window.pywebview.api`` for them, for dragging the window by the
top bar and for resizing it from its edges.

Windows-only extras (each is best effort and silently skipped elsewhere):

* an AppUserModelID, so the taskbar shows the app icon instead of grouping
  the window under python.exe;
* maximize to the monitor's work area (a borderless window maximized the
  normal way would cover the taskbar);
* rounded corners on Windows 11.
"""

from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
ICON_ICO = BASE_DIR / "static" / "app-icon.ico"
ICON_PNG = BASE_DIR / "static" / "app-icon.png"
APP_USER_MODEL_ID = "LightController.App"
MIN_WIDTH = 800
MIN_HEIGHT = 500


def icon_path() -> str | None:
    path = ICON_ICO if sys.platform == "win32" else ICON_PNG
    return str(path) if path.is_file() else None


def set_app_user_model_id() -> None:
    """Give the process its own taskbar identity (Windows), so our icon shows."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except Exception:
        pass


def _clamp_size(width: float, height: float) -> tuple[int, int]:
    return max(MIN_WIDTH, int(width)), max(MIN_HEIGHT, int(height))


class WindowApi:
    """Exposed to the page as ``window.pywebview.api``.

    pywebview publishes public methods only, so state lives in ``_``-names.
    """

    def __init__(self) -> None:
        self._window = None
        self._maximized = False
        self._restore_bounds: tuple[int, int, int, int] | None = None

    def _attach(self, window) -> None:
        self._window = window
        try:
            window.events.shown += self._on_shown
            window.events.maximized += self._on_native_maximized
            window.events.restored += self._on_native_restored
        except Exception:
            pass

    # -- events ----------------------------------------------------------
    def _on_shown(self) -> None:
        hwnd = self._hwnd()
        if hwnd:
            try:
                import ctypes

                pref = ctypes.c_int(2)  # DWMWCP_ROUND
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), 4)
            except Exception:
                pass

    def _on_native_maximized(self) -> None:
        if self._hwnd() is None:
            self._maximized = True

    def _on_native_restored(self) -> None:
        if self._hwnd() is None:
            self._maximized = False

    # -- helpers ---------------------------------------------------------
    def _hwnd(self) -> int | None:
        """Native window handle on Windows (pywebview WinForms), else None."""
        if sys.platform != "win32" or self._window is None:
            return None
        try:
            from webview.platforms.winforms import BrowserView

            form = BrowserView.instances.get(self._window.uid)
            return int(form.Handle.ToInt64()) if form is not None else None
        except Exception:
            return None

    @staticmethod
    def _work_area(hwnd: int) -> tuple[int, int, int, int] | None:
        """(x, y, w, h) in physical pixels of the monitor holding hwnd, minus the taskbar."""
        try:
            import ctypes
            from ctypes import wintypes

            class MONITORINFO(ctypes.Structure):
                _fields_ = [
                    ("cbSize", wintypes.DWORD),
                    ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD),
                ]

            user32 = ctypes.windll.user32
            user32.MonitorFromWindow.restype = wintypes.HMONITOR
            user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
            monitor = user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
            info = MONITORINFO()
            info.cbSize = ctypes.sizeof(MONITORINFO)
            if not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
                return None
            r = info.rcWork
            return r.left, r.top, r.right - r.left, r.bottom - r.top
        except Exception:
            return None

    @staticmethod
    def _window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
        try:
            import ctypes
            from ctypes import wintypes

            rect = wintypes.RECT()
            if not ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return None
            return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top
        except Exception:
            return None

    @staticmethod
    def _set_rect(hwnd: int, rect: tuple[int, int, int, int]) -> bool:
        try:
            import ctypes

            SWP_NOZORDER, SWP_NOACTIVATE = 0x0004, 0x0010
            x, y, w, h = rect
            return bool(ctypes.windll.user32.SetWindowPos(hwnd, None, x, y, w, h, SWP_NOZORDER | SWP_NOACTIVATE))
        except Exception:
            return False

    # -- API for the page ------------------------------------------------
    def window_controls(self) -> dict:
        """Tells the page to draw its own title bar buttons."""
        return {"maximized": self._maximized, "platform": sys.platform}

    def minimize(self) -> None:
        if self._window is not None:
            self._window.minimize()

    def close(self) -> None:
        if self._window is not None:
            self._window.destroy()

    def is_maximized(self) -> bool:
        return self._maximized

    def toggle_maximize(self) -> bool:
        if self._window is None:
            return False
        hwnd = self._hwnd()
        if hwnd:
            if self._maximized and self._restore_bounds:
                self._set_rect(hwnd, self._restore_bounds)
                self._maximized = False
            else:
                work = self._work_area(hwnd)
                current = self._window_rect(hwnd)
                if work and current and self._set_rect(hwnd, work):
                    self._restore_bounds = current
                    self._maximized = True
                else:
                    self._window.maximize()
                    self._maximized = True
            return self._maximized
        if self._maximized:
            self._window.restore()
            self._maximized = False
        else:
            self._window.maximize()
            self._maximized = True
        return self._maximized

    def unmaximize_for_drag(self, screen_x: float, ratio: float, client_y: float) -> dict | None:
        """Restore a maximized window so it keeps following the cursor (drag to restore).

        Returns the restored window's logical {x, y, width} or None if it was
        not maximized.
        """
        if not self._maximized or self._window is None:
            return None
        hwnd = self._hwnd()
        if hwnd and self._restore_bounds:
            x, y, w, h = self._restore_bounds
            scale = self._scale()
            new_x = int(screen_x * scale - w * ratio)
            work = self._work_area(hwnd)
            new_y = work[1] if work else y
            self._set_rect(hwnd, (new_x, new_y, w, h))
            self._maximized = False
            return {"x": new_x / scale, "y": new_y / scale, "width": w / scale}
        self.toggle_maximize()
        return {"x": None, "y": None, "width": self._window.width}

    def _scale(self) -> float:
        try:
            from webview.platforms.winforms import BrowserView

            form = BrowserView.instances.get(self._window.uid)
            return float(getattr(form, "_scale", 1.0) or 1.0)
        except Exception:
            return 1.0

    def move(self, x: float, y: float) -> None:
        if self._window is not None and not self._maximized:
            self._window.move(int(x), int(y))

    def set_bounds(self, x: float, y: float, width: float, height: float) -> None:
        """Move and resize in one step (edge resize from the page). Logical pixels."""
        if self._window is None or self._maximized:
            return
        width, height = _clamp_size(width, height)
        hwnd = self._hwnd()
        if hwnd:
            scale = self._scale()
            rect = (int(x * scale), int(y * scale), int(width * scale), int(height * scale))
            if self._set_rect(hwnd, rect):
                return
        self._window.resize(width, height)
        self._window.move(int(x), int(y))
