"""Start the Light Controller as two processes and keep both running.

    python run.py            # engine + web UI in a browser tab
    python run.py --window   # same, but the UI opens in its own app window
    python app.py            # old single-process mode, still works

* ``app.py --engine`` is the DMX engine: audio capture, the show, QLC+ or
  direct DMX output. It listens on ``server.engine_port`` (local only).
* ``web.py`` serves the dashboard on ``server.port`` and relays to the engine.

If either process exits (crash, or a restart from Settings), only that one is
started again; the other keeps running. An engine that hangs for about 3 s
is replaced too, and a new engine carries on with the show. Lights keep going while the web
server restarts, and the page stays loaded while the engine restarts.
Ctrl+C stops both.

``--window`` shows the UI in a frameless native window (pywebview, which
uses Microsoft Edge WebView2 on Windows) instead of a browser tab; the top
bar holds its own minimize/maximize/close buttons (appwindow.py). Closing the
window stops the engine and web server. If pywebview is not installed, or
the WebView2 runtime is missing on Windows, it opens the system's default
browser instead; then close the console or press Ctrl+C to stop.
"""

from __future__ import annotations

import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
# A process that dies this soon after starting counts as a crash loop.
QUICK_EXIT_SEC = 5.0
MIN_RESTART_DELAY_SEC = 0.5
MAX_RESTART_DELAY_SEC = 10.0
POLL_SEC = 0.2
# The engine is asked for a sign of life this often; without a good answer for
# FROZEN_SEC (and FROZEN_MISSES tries, so a laptop waking up does not count)
# it is replaced.
WATCH_SEC = 0.5
WATCH_TIMEOUT_SEC = 1.0
FROZEN_SEC = 3.0
FROZEN_MISSES = 3
WINDOW_FLAGS = ("--window", "-w")
WINDOW_TITLE = "Light Controller"


class Child:
    def __init__(self, name: str, args: list[str]) -> None:
        self.name = name
        self.args = args
        self.proc: subprocess.Popen | None = None
        self.started_at = 0.0
        self.restart_at = 0.0
        self.delay = MIN_RESTART_DELAY_SEC
        self.starts = 0
        self.env: dict[str, str] = {}

    def start(self, extra_env: dict[str, str] | None = None) -> None:
        extra_env = {**self.env, **(extra_env or {})}
        env = dict(os.environ)
        env["LC_SUPERVISED"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        if self.starts:
            # Only the very first web start may open a browser tab.
            env["LC_NO_BROWSER"] = "1"
        if extra_env:
            env.update(extra_env)
        self.proc = subprocess.Popen([sys.executable, *self.args], cwd=str(BASE_DIR), env=env)
        self.started_at = time.monotonic()
        self.starts += 1

    def check(self, now: float) -> None:
        """Restart the process if it has exited (with crash-loop backoff)."""
        if self.proc is not None:
            code = self.proc.poll()
            if code is None:
                if now - self.started_at > QUICK_EXIT_SEC:
                    self.delay = MIN_RESTART_DELAY_SEC
                return
            ran = now - self.started_at
            if ran < QUICK_EXIT_SEC:
                self.delay = min(MAX_RESTART_DELAY_SEC, self.delay * 2)
            else:
                self.delay = MIN_RESTART_DELAY_SEC
            print(f"[run] {self.name} exited (code {code}); restarting in {self.delay:.1f} s", flush=True)
            self.proc = None
            self.restart_at = now + self.delay
            return
        if now >= self.restart_at:
            self.start()

    def stop(self) -> None:
        if self.proc is None or self.proc.poll() is not None:
            return
        self.proc.terminate()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()


def engine_alive(port: int, timeout: float = WATCH_TIMEOUT_SEC) -> bool:
    """True when the engine answers that its lights are running."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("GET", "/api/alive")
        return conn.getresponse().status == 200
    except (OSError, http.client.HTTPException):
        return False
    finally:
        conn.close()


class Watchdog:
    """Kills an engine that hangs; the supervisor then starts a new one.

    An exit code only shows a crash. A hung engine keeps its process and its
    port while the lights stand still.
    """

    def __init__(self, child: Child, alive=None) -> None:
        self.child = child
        self.alive = alive
        self._proc: subprocess.Popen | None = None
        self._good_at: float | None = None  # None: has not answered yet
        self._misses = 0
        self._port = 0

    def tick(self, now: float) -> None:
        proc = self.child.proc
        if proc is not self._proc:
            self._proc, self._good_at, self._misses = proc, None, 0
            self._port = server_address()[2]
        if proc is None or proc.poll() is not None:
            return
        if self.alive() if self.alive else engine_alive(self._port):
            self._good_at, self._misses = now, 0
            return
        if self._good_at is None:
            return  # still starting
        self._misses += 1
        if self._misses >= FROZEN_MISSES and now - self._good_at >= FROZEN_SEC:
            print(f"[run] {self.child.name} hangs (no answer for {now - self._good_at:.1f} s); replacing it", flush=True)
            self._good_at = None
            try:
                proc.kill()
            except OSError as exc:
                print(f"[run] could not stop it ({exc})", flush=True)

    def run(self, stop: threading.Event) -> None:
        while not stop.wait(WATCH_SEC):
            try:
                self.tick(time.monotonic())
            except Exception as exc:  # noqa: BLE001 - the watch must go on
                print(f"[run] watchdog: {exc}", flush=True)


def build_children(argv: list[str], window: bool = False) -> list[Child]:
    # Pass -v/--verbose and similar flags through to the engine.
    web = Child("web", ["web.py"])
    if window:
        # The app window replaces the browser tab web.py would open.
        web.env["LC_NO_BROWSER"] = "1"
    return [Child("engine", ["app.py", "--engine", *argv]), web]


def split_window_flag(argv: list[str]) -> tuple[list[str], bool]:
    """Remove --window/-w from argv (the engine does not know it)."""
    rest = [a for a in argv if a not in WINDOW_FLAGS]
    return rest, len(rest) != len(argv)


def server_address() -> tuple[str, int, int]:
    """(host, web port, engine port) from config/config.json `server`."""
    host, port, engine_port = "127.0.0.1", 8000, 8001
    try:
        raw = json.loads((BASE_DIR / "config" / "config.json").read_text(encoding="utf-8"))
        srv = raw.get("server") or {}
        host = str(srv.get("host") or host)
        port = int(srv.get("port") or port)
        engine_port = int(srv.get("engine_port") or engine_port)
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    if host in ("0.0.0.0", "::", ""):
        host = "127.0.0.1"
    return host, port, engine_port


def dashboard_url() -> str:
    """http://host:port of the web UI."""
    host, port, _ = server_address()
    scheme = "https" if os.getenv("LC_TLS_CERT") else "http"
    return f"{scheme}://{host}:{port}"


def ports_in_use() -> list[int]:
    """Our ports that something already answers on."""
    host, port, engine_port = server_address()

    def answers(where: tuple[str, int]) -> bool:
        # Windows delays refused connections. A successful exclusive bind
        # proves the local port is free without waiting for that timeout.
        if sys.platform == "win32" and where[0] == "127.0.0.1" and 0 < where[1] <= 65535:
            try:
                with socket.socket() as probe:
                    probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                    probe.bind(where)
                    return False
            except OSError:
                pass  # A bound port may have no listener. Confirm as before.
        try:
            with socket.create_connection(where, timeout=0.5):
                return True
        except OSError:
            return False

    # Both at once: on Windows a free port takes the whole timeout.
    ports = [(host, port), ("127.0.0.1", engine_port)]
    with ThreadPoolExecutor(len(ports)) as pool:
        return [where[1] for where, busy in zip(ports, pool.map(answers, ports)) if busy]


def report_already_running(busy: list[int]) -> None:
    """Say why nothing starts. Without this, the new window silently showed the
    page of the copy that was already running, often an older version."""
    ports = " and ".join(str(p) for p in busy)
    text = (
        f"Another program already uses port {ports}. It is probably a Light Controller "
        "that is still running, maybe an older version.\n\n"
        "Close it (also its console window in the taskbar), then start again."
    )
    print(f"[run] {text}", flush=True)
    if sys.platform == "win32":
        # The console is usually minimized, so show it on screen too.
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, text, WINDOW_TITLE, 0x30 | 0x10000)
        except Exception as exc:  # noqa: BLE001 - the console text is enough
            print(f"[run] no message box ({exc})", flush=True)


def wait_for_web(url: str, timeout: float = 20.0) -> bool:
    deadline = time.monotonic() + timeout
    parts = urllib.parse.urlsplit(url)
    while time.monotonic() < deadline:
        try:
            # On Windows a refused connection only fails at the timeout, so
            # look for the port with a short one before asking for the page.
            socket.create_connection((parts.hostname, parts.port or 80), timeout=0.2).close()
            # Populate the UI cache without transferring a second dashboard.
            request = urllib.request.Request(url, headers={"Accept-Encoding": "gzip"}, method="HEAD")
            with urllib.request.urlopen(request, timeout=1.0):
                return True
        except Exception:
            time.sleep(0.1)
    return False


WEBVIEW2_URL = "https://developer.microsoft.com/microsoft-edge/webview2/"


def open_default_browser(url: str, reason: str) -> None:
    """Fallback when no app window can be shown: the system's default browser."""
    print(f"[run] {reason}; opening {url} in your default browser.", flush=True)
    webbrowser.open(url)


def load_webview():
    """Import pywebview, or return (None, reason) if it can't show a modern window."""
    try:
        import webview  # pywebview
    except ImportError:
        return None, "pywebview not installed (python -m pip install pywebview)"
    if sys.platform == "win32":
        # Without the WebView2 runtime (removed on some debloated Windows
        # installs) pywebview silently falls back to the old IE engine,
        # which can't run this UI. Use the default browser instead.
        try:
            from webview.platforms import winforms
        except Exception as exc:  # pythonnet / .NET problems
            return None, f"pywebview could not start ({exc})"
        if getattr(winforms, "renderer", "") != "edgechromium":
            return None, f"Microsoft WebView2 runtime not found (get it from {WEBVIEW2_URL})"
    return webview, ""


def supervise(children: list[Child], stop: threading.Event) -> None:
    while not stop.is_set():
        stop.wait(POLL_SEC)
        now = time.monotonic()
        for child in children:
            if stop.is_set():
                break
            try:
                child.check(now)
            except OSError as exc:
                # E.g. out of memory: try again later, never stop supervising.
                child.restart_at = now + child.delay
                print(f"[run] {child.name} did not start ({exc}); trying again", flush=True)


SPLASH_MARKS = ("<!-- BOOT-SPLASH-START", "<!-- BOOT-SPLASH-END -->")


def splash_html() -> str:
    """The dashboard's loading screen as a page of its own.

    It is cut out of index.html, so the window shows the same screen before
    the web server answers and while the dashboard loads.
    """
    try:
        page = (BASE_DIR / "static" / "index.html").read_text(encoding="utf-8")
        block = page[page.index(SPLASH_MARKS[0]):page.index(SPLASH_MARKS[1])]
    except (OSError, ValueError):
        block = '<p style="color:#a1a1aa;font-family:sans-serif;text-align:center">Starting...</p>'
    return (
        '<!doctype html><html lang="en"><head><meta charset="UTF-8"><style>body{margin:0;background:#0c0c10}</style>'
        f"</head><body data-boot-only>{block}</body></html>"
    )


def open_dashboard(window, api, url: str, stop: threading.Event, direct=False) -> None:
    """Swap the splash for the dashboard as soon as the web server answers."""
    # A page asked for before the splash is in would be replaced by it.
    loaded = window.events.loaded.wait(20.0)
    api._hide_splash()
    if (direct or getattr(window, "real_url", None) == url) and loaded:
        return
    while not stop.is_set():
        if wait_for_web(url):
            if not stop.is_set():
                window.load_url(url)
            return
        print(f"[run] Web server did not answer on {url} yet; still trying.", flush=True)
        window.evaluate_js(
            "bootSplash.status('The web server is not answering yet. The console window says why.')"
        )


def run_window(children: list[Child], url: str, webview, reason: str, ready=None) -> None:
    """Show the UI in a native window; the supervisor runs in a thread.

    pywebview must own the main thread (a Windows/macOS GUI rule), so the
    restart loop moves to a background thread here.
    """
    stop = threading.Event()
    loop = threading.Thread(target=supervise, args=(children, stop), name="supervisor", daemon=True)
    loop.start()
    try:
        if webview is not None:
            try:
                show_window(webview, url, stop, ready=ready)
                return
            except Exception as exc:  # no GUI backend, display, etc.
                reason = f"app window failed ({exc})"
        if not wait_for_web(url):
            print(f"[run] Web server did not answer on {url} yet; opening the browser anyway.", flush=True)
        open_default_browser(url, reason)
        print("[run] Close this console or press Ctrl+C to stop.", flush=True)
        while True:
            time.sleep(1.0)
    finally:
        stop.set()
        loop.join(timeout=2.0)


def show_window(webview, url: str, stop: threading.Event, ready=None) -> None:
    """Open the frameless app window and block until it is closed.

    Slow server starts use a loading screen until the page is ready. The
    page draws its own title bar buttons (see appwindow.WindowApi).
    """
    import appwindow

    appwindow.set_app_user_model_id()
    api = appwindow.WindowApi(url)
    direct = bool(ready and ready.is_set())
    window = webview.create_window(
        WINDOW_TITLE,
        **({"url": url} if direct else {"html": splash_html()}),
        js_api=api,
        width=1400,
        height=900,
        min_size=(appwindow.MIN_WIDTH, appwindow.MIN_HEIGHT),
        frameless=True,
        easy_drag=False,
        background_color="#0c0c10",
        text_select=True,
    )
    api._attach(window)
    if not direct and ready and sys.platform == "win32":
        # EdgeChromium reads real_url when the WebView2 control initializes,
        # after WinForms raises before_show. Keep the splash on other backends.
        def select_page():
            if ready.is_set() and hasattr(window, "real_url"):
                window.real_url = url

        window.events.before_show += select_page
    print("[run] App window open. Closing it stops the engine and web server.", flush=True)
    # private_mode=False keeps localStorage (UI prefs) between runs;
    # storage_path keeps that profile inside the repo folder.
    try:
        # Photo, Record and the Export buttons save files; pywebview blocks
        # downloads unless told otherwise.
        webview.settings["ALLOW_DOWNLOADS"] = True
    except (AttributeError, KeyError, TypeError):
        pass
    threading.Thread(
        target=open_dashboard, args=(window, api, url, stop, direct), name="open-dashboard", daemon=True
    ).start()
    webview.start(
        private_mode=False,
        storage_path=str(BASE_DIR / ".webview"),
        icon=appwindow.icon_path(),
    )
    print("[run] Window closed.", flush=True)


def main(argv: list[str] | None = None) -> None:
    args, window = split_window_flag(list(sys.argv[1:] if argv is None else argv))
    busy = ports_in_use()
    if busy:
        report_already_running(busy)
        raise SystemExit(1)
    # A watchdog restart must never apply a pending project mid-show.
    if (BASE_DIR / "config" / "pending-project.json").is_file():
        import fixture_profiles
        import showfiles
        fixture_profiles.load_directory(showfiles.ROOT / "fixtures")
        showfiles.apply_pending(showfiles.ROOT)
    children = build_children(args, window=window)
    # Where the engine keeps the running show (show_state.py), so a restarted
    # engine carries on with it. Gone when the app closes.
    memory = Path(tempfile.gettempdir()) / f"light-controller-show-{os.getpid()}-{time.time_ns()}.json"
    children[0].env["LC_SHOW_STATE"] = str(memory)
    for child in children:
        child.start()
    print("[run] Engine and web server started. Ctrl+C stops both.", flush=True)
    closing = threading.Event()
    threading.Thread(target=Watchdog(children[0]).run, args=(closing,), name="watchdog", daemon=True).start()
    try:
        if window:
            # Warm the compressed dashboard while WinForms and WebView2 import.
            url = dashboard_url()
            ready = threading.Event()

            def warm_dashboard():
                if wait_for_web(url, timeout=10):
                    ready.set()

            threading.Thread(target=warm_dashboard, name="warm-dashboard", daemon=True).start()
            # Keep GUI imports on the main thread while both servers initialize.
            webview, reason = load_webview()
            run_window(children, url, webview, reason, ready)
        else:
            stop = threading.Event()
            supervise(children, stop)
    except KeyboardInterrupt:
        print("[run] Stopping...", flush=True)
    finally:
        closing.set()
        for child in children:
            child.stop()
        for left in (memory, memory.with_name(memory.name + ".tmp")):
            try:
                left.unlink(missing_ok=True)
            except OSError:
                pass


if __name__ == "__main__":
    main()
