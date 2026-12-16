"""Frameless app window helpers for ``run.py --window`` (pywebview).

The main window has no system title bar. The web UI draws its own minimize,
maximize and close buttons in the top bar and calls :class:`WindowApi`
through ``window.pywebview.api`` for them, for dragging the window by the
top bar and for resizing it from its edges. The Stage pop-out is a second
frameless window with the same custom chrome, driven by :class:`_PopoutWindow`.

Windows-only extras (each is best effort and silently skipped elsewhere):

* an AppUserModelID, so the taskbar shows the app icon instead of grouping
  the window under python.exe;
* maximize to the monitor's work area (a borderless window maximized the
  normal way would cover the taskbar);
* rounded corners on Windows 11.
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
ICON_ICO = BASE_DIR / "static" / "app-icon.ico"
ICON_PNG = BASE_DIR / "static" / "app-icon.png"
APP_USER_MODEL_ID = "LightController.App"
MIN_WIDTH = 800
MIN_HEIGHT = 500
POPOUT_TITLE = "Stage Visualizer"
POPOUT_WIDTH = 980
POPOUT_HEIGHT = 620
POPOUT_MIN_SIZE = (640, 360)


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


def _clamp_size(
    width: float, height: float, minimum: tuple[int, int] = (MIN_WIDTH, MIN_HEIGHT)
) -> tuple[int, int]:
    return max(minimum[0], int(width)), max(minimum[1], int(height))


def _window_hwnd(window) -> int | None:
    """Native window handle on Windows (pywebview WinForms), else None."""
    if sys.platform != "win32" or window is None:
        return None
    try:
        from webview.platforms.winforms import BrowserView

        form = BrowserView.instances.get(window.uid)
        return int(form.Handle.ToInt64()) if form is not None else None
    except Exception:
        return None


def _window_scale(window) -> float:
    try:
        from webview.platforms.winforms import BrowserView

        form = BrowserView.instances.get(window.uid)
        return float(getattr(form, "_scale", 1.0) or 1.0)
    except Exception:
        return 1.0


def popout_url(url: str) -> str | None:
    """Return ``url`` when it is the local Stage page, otherwise ``None``.

    The page passes its own location; only a loopback Stage view is allowed in
    the floating window, never an arbitrary address.
    """
    from urllib.parse import parse_qs, urlsplit

    try:
        parts = urlsplit(str(url))
    except (TypeError, ValueError):
        return None
    if parts.scheme not in ("http", "https"):
        return None
    if parts.username or parts.password:
        return None
    if (parts.hostname or "").lower() not in ("127.0.0.1", "localhost", "::1"):
        return None
    if (parts.path or "/") not in ("", "/"):
        return None
    if parse_qs(parts.query).get("popout") != ["stage"]:
        return None
    return str(url)


class _FramelessWindow:
    """Window controls shared by the main window and the Stage pop-out.

    pywebview publishes public methods only, so state lives in ``_``-names.
    """

    def __init__(self) -> None:
        self._window = None
        self._maximized = False
        self._restore_bounds: tuple[int, int, int, int] | None = None
        self._min_size: tuple[int, int] = (MIN_WIDTH, MIN_HEIGHT)

    # -- window style (shared by both windows) ---------------------------
    def _attach_window(self, window) -> None:
        """Bind ``window`` and give it the app's frameless look."""
        self._window = window
        try:
            window.events.shown += self._on_shown
            window.events.maximized += self._on_native_maximized
            window.events.restored += self._on_native_restored
        except Exception:
            pass

    def _on_shown(self) -> None:
        self._round_corners()

    def _round_corners(self) -> None:
        """Windows 11 rounded corners, like a normal window (DWMWCP_ROUND).

        A frameless WinForms window is square by default; the main window
        always got this on ``shown``. Harmless to call more than once.
        """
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
        return _window_hwnd(self._window)

    def _scale(self) -> float:
        return _window_scale(self._window)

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
        """Tells the page to draw its own title bar buttons and its minimum size."""
        return {
            "maximized": self._maximized,
            "platform": sys.platform,
            "min_width": self._min_size[0],
            "min_height": self._min_size[1],
        }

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

    def move(self, x: float, y: float) -> None:
        if self._window is not None and not self._maximized:
            self._window.move(int(x), int(y))

    def set_bounds(self, x: float, y: float, width: float, height: float) -> None:
        """Move and resize in one step (edge resize from the page). Logical pixels."""
        if self._window is None or self._maximized:
            return
        width, height = _clamp_size(width, height, self._min_size)
        hwnd = self._hwnd()
        if hwnd:
            scale = self._scale()
            rect = (int(x * scale), int(y * scale), int(width * scale), int(height * scale))
            if self._set_rect(hwnd, rect):
                return
        self._window.resize(width, height)
        self._window.move(int(x), int(y))


class WindowApi(_FramelessWindow):
    """Exposed to the main page as ``window.pywebview.api``."""

    def __init__(self) -> None:
        super().__init__()
        self._popout = None
        self._popout_opening = False
        self._main_closed = False
        self._popout_lock = threading.Lock()

    def _attach(self, window) -> None:
        self._attach_window(window)
        try:
            window.events.closed += self._on_main_closed
        except Exception:
            pass

    # -- events ----------------------------------------------------------
    def _on_popout_closed(self) -> None:
        with self._popout_lock:
            self._popout = None

    def _on_main_closed(self) -> None:
        """The main window owns the app: close the floating Stage with it."""
        with self._popout_lock:
            self._main_closed = True
            popup = self._popout
            self._popout = None
        if popup is not None:
            try:
                popup.destroy()
            except Exception:
                pass

    def _raise_window(self, window) -> None:
        """Bring a window to the front without changing its maximized state."""
        if sys.platform == "win32":
            try:
                import ctypes

                from webview.platforms.winforms import BrowserView

                form = BrowserView.instances.get(window.uid)
                if form is not None:
                    hwnd = int(form.Handle.ToInt64())
                    if ctypes.windll.user32.IsIconic(hwnd):
                        ctypes.windll.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                    ctypes.windll.user32.SetForegroundWindow(hwnd)
                    return
            except Exception:
                pass
        try:
            window.restore()
        except Exception:
            pass

    def open_popout(self, url: str) -> dict:
        """Open (or focus) the Stage visualizer in its own native window.

        A browser pop-up is not available here: pywebview's WebView2 backend
        answers ``window.open`` by opening the default browser and returns
        ``null`` to the page (which then thinks it was blocked). A second
        pywebview window gives the same floating Stage view as a browser tab.
        """
        if self._window is None:
            return {"ok": False, "error": "The app window is not ready."}
        target = popout_url(url)
        if target is None:
            return {"ok": False, "error": "Only the local Stage page can float in its own window."}
        with self._popout_lock:
            if self._main_closed:
                return {"ok": False, "error": "The app window is closing."}
            popup = self._popout
            if popup is not None:
                reuse = popup
            elif self._popout_opening:
                return {"ok": True, "reused": True}
            else:
                reuse = None
                self._popout_opening = True
        if reuse is not None:
            self._raise_window(reuse)
            return {"ok": True, "reused": True}

        try:
            import webview
        except Exception as exc:  # no GUI backend available
            with self._popout_lock:
                self._popout_opening = False
            return {"ok": False, "error": f"The window backend is not available ({exc})."}
        bridge = _PopoutWindow(self)
        try:
            # Do not hold the lock here: creating a child window runs on the
            # GUI thread, which may be waiting for the same lock to close the
            # main window.
            popup = webview.create_window(
                POPOUT_TITLE,
                target,
                js_api=bridge,
                width=POPOUT_WIDTH,
                height=POPOUT_HEIGHT,
                min_size=POPOUT_MIN_SIZE,
                frameless=True,
                easy_drag=False,
                background_color="#0c0c10",
                text_select=True,
            )
        except Exception as exc:
            with self._popout_lock:
                self._popout_opening = False
            return {"ok": False, "error": f"Could not open the Stage window ({exc})."}
        if popup is None:
            with self._popout_lock:
                self._popout_opening = False
            return {"ok": False, "error": "Could not open the Stage window."}
        bridge._bind(popup)

        with self._popout_lock:
            self._popout_opening = False
            closing = self._main_closed
            if not closing:
                self._popout = popup
        if closing:
            try:
                popup.destroy()
            except Exception:
                pass
            return {"ok": False, "error": "The app window is closing."}
        try:
            popup.events.closed += self._on_popout_closed
        except Exception:
            pass
        return {"ok": True, "reused": False}

    def jump_to_desk(self, fixture_id: str) -> bool:
        """Show a light's channels on the main window's Simple Desk.

        The Stage pop-out has its own page and no ``window.opener``, so its
        right-click "Show in Simple Desk" comes through here instead.
        """
        if self._window is None:
            return False
        try:
            import json

            argument = json.dumps(str(fixture_id))
            jumped = self._window.evaluate_js(f"jumpToDeskForFixtureId({argument})")
        except Exception:
            return False
        self._raise_window(self._window)
        return bool(jumped)


class _PopoutWindow(_FramelessWindow):
    """Page API for the frameless Stage pop-out.

    The same custom chrome drives this window; "Show in Simple Desk" still
    belongs to the main window, so that one call is forwarded.
    """

    def __init__(self, owner: WindowApi) -> None:
        super().__init__()
        self._owner = owner
        self._min_size = POPOUT_MIN_SIZE

    def _bind(self, window) -> None:
        """Same look as the main window (rounded corners, maximize state).

        On Windows ``create_window`` only returns once the window is shown,
        so the ``shown`` event has already fired: round the corners now too.
        """
        self._attach_window(window)
        self._round_corners()

    def jump_to_desk(self, fixture_id: str) -> bool:
        return self._owner.jump_to_desk(fixture_id)
