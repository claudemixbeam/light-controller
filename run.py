"""Start the Light Controller as two processes and keep both running.

    python run.py            # engine + web UI (recommended)
    python app.py            # old single-process mode, still works

* ``app.py --engine`` is the DMX engine: audio capture, the show, QLC+ or
  direct DMX output. It listens on ``server.engine_port`` (local only).
* ``web.py`` serves the dashboard on ``server.port`` and relays to the engine.

If either process exits (crash, or a restart from Settings), only that one is
started again; the other keeps running. Lights keep going while the web
server restarts, and the page stays loaded while the engine restarts.
Ctrl+C stops both.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
# A process that dies this soon after starting counts as a crash loop.
QUICK_EXIT_SEC = 5.0
MIN_RESTART_DELAY_SEC = 0.5
MAX_RESTART_DELAY_SEC = 10.0
POLL_SEC = 0.2


class Child:
    def __init__(self, name: str, args: list[str]) -> None:
        self.name = name
        self.args = args
        self.proc: subprocess.Popen | None = None
        self.started_at = 0.0
        self.restart_at = 0.0
        self.delay = MIN_RESTART_DELAY_SEC
        self.starts = 0

    def start(self, extra_env: dict[str, str] | None = None) -> None:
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


def build_children(argv: list[str]) -> list[Child]:
    # Pass -v/--verbose and similar flags through to the engine.
    return [
        Child("engine", ["app.py", "--engine", *argv]),
        Child("web", ["web.py"]),
    ]


def main(argv: list[str] | None = None) -> None:
    children = build_children(list(sys.argv[1:] if argv is None else argv))
    for child in children:
        child.start()
    print("[run] Engine and web server started. Ctrl+C stops both.", flush=True)
    try:
        while True:
            time.sleep(POLL_SEC)
            now = time.monotonic()
            for child in children:
                child.check(now)
    except KeyboardInterrupt:
        print("[run] Stopping...", flush=True)
    finally:
        for child in children:
            child.stop()


if __name__ == "__main__":
    main()
