"""Saves files on one thread of its own, so a slow disk never delays a frame."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable


class Saver:
    """Writes the newest text per file, in the order files were first asked for.

    Until ``start`` (tools, tests, start-up) and after ``stop`` a save happens
    at once, on the caller's thread.
    """

    def __init__(self, write: Callable[[Path, str], None], on_result: Callable[[Path, OSError | None], None]) -> None:
        self._write = write
        self._on_result = on_result
        self._waiting: dict[Path, str | Callable[[], str]] = {}
        self._busy = False
        self._changed = threading.Condition()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="saver", daemon=True)
            self._thread.start()

    def save(self, path: Path, text: str | Callable[[], str]) -> None:
        """``text`` may be a function that makes it, for data that takes a while."""
        if self._thread is None:
            self._write(path, text() if callable(text) else text)
            return
        with self._changed:
            self._waiting[path] = text
            self._changed.notify_all()

    def flush(self, timeout: float = 10.0) -> bool:
        """Wait until everything asked for so far is on disk."""
        with self._changed:
            return self._changed.wait_for(lambda: not self._waiting and not self._busy, timeout)

    def stop(self) -> None:
        if self._thread is not None and self.flush():
            self._thread = None

    def _run(self) -> None:
        me = threading.current_thread()
        while True:
            with self._changed:
                self._changed.wait_for(lambda: self._waiting or self._thread is not me, 1.0)
                if not self._waiting:
                    if self._thread is not me:
                        return
                    continue
                path = next(iter(self._waiting))
                text = self._waiting.pop(path)
                self._busy = True
            error = None
            try:
                self._write(path, text() if callable(text) else text)
            except OSError as exc:
                error = exc
            try:
                self._on_result(path, error)
            finally:
                with self._changed:
                    self._busy = False
                    self._changed.notify_all()
