"""The ML music analysis in a process of its own.

Beat tracking and sound tagging (audio_ml.py) keep a CPU core busy. Inside the
engine they shared Python's interpreter lock with the DMX loop and made frames
late. Here they run in a child process at low priority:

* The engine keeps a :class:`MusicProcess`. It is a ``MusicAnalyzer`` whose
  workers live in the child: audio goes there in small batches, detected beats,
  labels and status come back. The beat clock, energy and scenes stay in the
  engine, so nothing that uses the analyzer changes.
* The child (``python ml_process.py``) runs the real workers. It ends when the
  engine does.

If the child stops or hangs it is started again; until then the engine's own
kick detector carries on.

Messages are a JSON header and optional raw audio over a loopback socket that
is guarded by a one-time token.
"""

from __future__ import annotations

import hmac
import importlib.util
import json
import os
import secrets
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

import numpy as np

import audio_ml

BASE_DIR = Path(__file__).resolve().parent
PORT_ENV, TOKEN_ENV = "LC_ML_PORT", "LC_ML_TOKEN"
# Any of these can do something; without them there is nothing to start.
PACKAGES = ("BeatNet", "madmom", "panns_inference", "tensorflow_hub")
SEND_EVERY_SEC = 0.02
# Audio waiting for a child that is slow or not up yet. More than the longest
# analysis window would only be old news.
MAX_WAITING_SEC = 16.0
CONNECT_TIMEOUT_SEC = 60.0
ALIVE_EVERY_SEC = 0.5
# No message for this long: its beats are not to be trusted / it hangs.
QUIET_SEC = 3.0
HUNG_SEC = 45.0
MIN_RESTART_SEC, MAX_RESTART_SEC = 1.0, 60.0
_HEAD = struct.Struct("<II")
MAX_PART = 64 * 1024 * 1024


class Link:
    """Framed messages over a socket. One sender at a time."""

    def __init__(self, sock: socket.socket) -> None:
        self.sock = sock
        self._lock = threading.Lock()
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    def send(self, message: list[Any], blob: bytes = b"") -> None:
        head = json.dumps(message).encode()
        with self._lock:
            self.sock.sendall(_HEAD.pack(len(head), len(blob)) + head + blob)

    def _exactly(self, size: int) -> bytes:
        out = bytearray()
        while len(out) < size:
            part = self.sock.recv(size - len(out))
            if not part:
                raise EOFError
            out += part
        return bytes(out)

    def recv(self) -> tuple[list[Any], bytes]:
        head, blob = _HEAD.unpack(self._exactly(_HEAD.size))
        if head > MAX_PART or blob > MAX_PART:
            raise ValueError("bad message")
        return json.loads(self._exactly(head)), self._exactly(blob)

    def close(self) -> None:
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()


# ---------------------------------------------------------------- engine side


class RemoteWorker:
    """Stands in for a worker thread that runs in the child."""

    def __init__(self, owner: "MusicProcess", number: int, name: str, args: tuple[Any, ...]) -> None:
        self.owner = owner
        self.number = number
        self.name = name
        self.args = args
        self.stop = threading.Event()
        self.status = audio_ml._Status(state="starting")

    def request(self) -> list[Any]:
        return ["start", self.number, self.name, *self.args]

    def start(self) -> None:
        self.owner._ask(self.request())

    def halt(self) -> None:
        self.stop.set()
        self.owner._ask(["halt", self.number])


class MusicProcess(audio_ml.MusicAnalyzer):
    def __init__(self, config: dict[str, Any] | None = None) -> None:
        super().__init__(config)
        self._numbers = 0
        self._waiting: deque[tuple[np.ndarray, float, float]] = deque()
        self._waiting_sec = 0.0
        self._requests: deque[list[Any]] = deque()
        self._queue_lock = threading.Lock()
        self._wake = threading.Event()
        self._closing = threading.Event()
        self._keeper: threading.Thread | None = None
        self._proc: subprocess.Popen | None = None
        self._heard_at = time.monotonic()

    # -- the parts of MusicAnalyzer that differ

    def _make_worker(self, name: str, *args: Any) -> RemoteWorker:
        self._numbers += 1
        return RemoteWorker(self, self._numbers, name, args)

    def _take_audio(self, x: np.ndarray, rate: float, now: float) -> None:
        """Audio thread: only queues, so a stuck child cannot hold it up."""
        if self._beat_worker is None and self._tag_worker is None:
            return
        with self._queue_lock:
            self._waiting.append((x.copy(), float(rate), now))
            self._waiting_sec += x.size / rate
            while self._waiting_sec > MAX_WAITING_SEC and len(self._waiting) > 1:
                old, old_rate, _now = self._waiting.popleft()
                self._waiting_sec -= old.size / old_rate

    def drives_beat(self, now: float) -> bool:
        # A child that went quiet must not leave the Kick without beats.
        return super().drives_beat(now) and time.monotonic() - self._heard_at < QUIET_SEC

    def start(self) -> None:
        self._closing.clear()
        super().start()
        self._keeper = threading.Thread(target=self._keep, name="ml-process", daemon=True)
        self._keeper.start()

    def stop(self) -> None:
        super().stop()
        self._closing.set()
        self._wake.set()
        keeper, self._keeper = self._keeper, None
        if keeper is not None:
            keeper.join(timeout=3.0)

    # -- keeping the child

    def _workers(self) -> list[RemoteWorker]:
        return [w for w in (self._beat_worker, self._tag_worker) if w is not None]

    def _ask(self, message: list[Any]) -> None:
        with self._queue_lock:
            self._requests.append(message)
        self._wake.set()

    def _keep(self) -> None:
        delay = MIN_RESTART_SEC
        while not self._closing.is_set():
            if not self._workers():
                # Beat tracker and sound tags are both off: no process at all.
                self._wake.wait(1.0)
                self._wake.clear()
                continue
            began = time.monotonic()
            try:
                self._session()
                reason = "stopped"
            except Exception as exc:  # noqa: BLE001 - never without a next try
                reason = f"{type(exc).__name__}: {exc}"
            finally:
                self._end_child()
            if self._closing.is_set() or not self._workers():
                continue
            if time.monotonic() - began > 60.0:
                delay = MIN_RESTART_SEC
            text = f"music analysis {reason}; starting again"
            for worker in self._workers():
                worker.status.state, worker.status.error = "error", text
            print(f"[ML] {text} in {delay:.0f} s", flush=True)
            self._closing.wait(delay)
            delay = min(MAX_RESTART_SEC, delay * 2)

    def _spawn(self, port: int, token: str) -> subprocess.Popen:
        env = dict(os.environ, **{PORT_ENV: str(port), TOKEN_ENV: token})
        flags = subprocess.BELOW_NORMAL_PRIORITY_CLASS if sys.platform == "win32" else 0
        return subprocess.Popen([sys.executable, "ml_process.py"], cwd=str(BASE_DIR), env=env,
                                stdin=subprocess.DEVNULL, creationflags=flags)

    def _connect(self) -> Link:
        token = secrets.token_hex(16)
        with socket.create_server(("127.0.0.1", 0)) as server:
            server.settimeout(0.2)
            self._proc = self._spawn(server.getsockname()[1], token)
            until = time.monotonic() + CONNECT_TIMEOUT_SEC
            while not self._closing.is_set():
                if self._proc.poll() is not None:
                    raise RuntimeError(f"ended at start (code {self._proc.returncode})")
                if time.monotonic() > until:
                    raise TimeoutError("did not start")
                try:
                    sock, _where = server.accept()
                except TimeoutError:
                    continue
                sock.settimeout(5.0)
                link = Link(sock)
                try:
                    hello, _blob = link.recv()
                    if hello[0] == "hello" and hmac.compare_digest(str(hello[1]), token):
                        sock.settimeout(None)
                        return link
                except (OSError, EOFError, ValueError, IndexError, TypeError):
                    pass
                link.close()
        raise InterruptedError("closing")

    def _session(self) -> None:
        """One child from start to end; returns when it is not needed."""
        link = self._connect()
        gone = threading.Event()
        self._heard_at = time.monotonic()
        with self._queue_lock:
            # A new child knows no workers. A halt or start asked for meanwhile
            # queues behind these (the child ignores a second start).
            running = [w for w in self._workers() if not w.stop.is_set()]
            self._requests = deque(w.request() for w in running)
            self._waiting.clear()
            self._waiting_sec = 0.0
        for worker in running:
            worker.status.state, worker.status.error = "starting", None
        threading.Thread(target=self._listen, args=(link, gone), name="ml-results", daemon=True).start()
        try:
            while not self._closing.is_set() and self._workers():
                if gone.is_set():
                    raise ConnectionError("ended")
                if time.monotonic() - self._heard_at > HUNG_SEC:
                    raise TimeoutError("hangs")
                with self._queue_lock:
                    requests, self._requests = list(self._requests), deque()
                    audio, self._waiting = list(self._waiting), deque()
                    self._waiting_sec = 0.0
                for message in requests:
                    link.send(message)
                self._send_audio(link, audio)
                self._closing.wait(SEND_EVERY_SEC)
        finally:
            link.close()

    @staticmethod
    def _send_audio(link: Link, audio: list[tuple[np.ndarray, float, float]]) -> None:
        start = 0
        for end in range(1, len(audio) + 1):
            if end == len(audio) or audio[end][1] != audio[start][1]:
                part = audio[start:end]
                samples = np.concatenate([x for x, _rate, _now in part])
                # The time of the newest sample dates the whole batch.
                link.send(["audio", part[0][1], part[-1][2]], samples.tobytes())
                start = end

    def _listen(self, link: Link, gone: threading.Event) -> None:
        try:
            while True:
                message, _blob = link.recv()
                self._heard_at = time.monotonic()
                self._on_message(message)
        except (OSError, EOFError, ValueError):
            pass
        except Exception as exc:  # noqa: BLE001 - a bad reply ends this child
            print(f"[ML] bad reply ({type(exc).__name__}: {exc})", flush=True)
        finally:
            gone.set()

    def _on_message(self, message: list[Any]) -> None:
        kind, number, *rest = message
        worker = next((w for w in self._workers() if w.number == number), None)
        if worker is None:
            return  # sign of life, or news from a worker that was replaced
        if kind == "status":
            worker.status.backend, worker.status.state, worker.status.error = rest
        elif kind == "beat":
            self._note_detection(worker.stop, float(rest[0]), bool(rest[1]))
        elif kind == "grid":
            times, positions = rest
            self._note_grid(worker.stop, times, positions)
        elif kind == "clear":
            self._clear_grid(worker.stop)
        elif kind == "labels":
            table, top, when = rest
            self._set_labels(worker.stop, table, [(name, score) for name, score in top],
                             -float("inf") if when is None else float(when))

    def _end_child(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None and proc.poll() is None:
            proc.kill()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass


def create(config: dict[str, Any] | None = None) -> audio_ml.MusicAnalyzer:
    """The analyzer for the engine: a process only if it could do anything."""
    def there(name: str) -> bool:
        try:
            return importlib.util.find_spec(name) is not None
        except (ImportError, ValueError):
            return False

    return MusicProcess(config) if any(map(there, PACKAGES)) else audio_ml.MusicAnalyzer(config)


# ---------------------------------------------------------------- child side


class Reporter(audio_ml.MusicAnalyzer):
    """Runs the workers; what they find goes to the engine."""

    def __init__(self, link: Link) -> None:
        super().__init__()
        self.link = link
        self.workers: dict[int, audio_ml._Worker] = {}
        self._told: dict[int, tuple[Any, ...]] = {}

    def _number(self, stop: threading.Event) -> int:
        return next((n for n, w in list(self.workers.items()) if w.stop is stop), 0)

    def _note_detection(self, stop: threading.Event, when: float, downbeat: bool) -> None:
        self.link.send(["beat", self._number(stop), float(when), bool(downbeat)])

    def _note_grid(self, stop: threading.Event, times: Any, positions: Any) -> None:
        self.link.send(["grid", self._number(stop), np.asarray(times, float).tolist(),
                        None if positions is None else np.asarray(positions).tolist()])

    def _clear_grid(self, stop: threading.Event) -> None:
        self.link.send(["clear", self._number(stop)])

    def _set_labels(self, stop: threading.Event, table: dict[str, float], top: list[tuple[str, float]],
                    sample_time: float = -float("inf")) -> None:
        when = sample_time if np.isfinite(sample_time) else None
        self.link.send(["labels", self._number(stop), table, top, when])

    def on_request(self, message: list[Any], blob: bytes) -> None:
        kind = message[0]
        if kind == "audio":
            self.tap.write(np.frombuffer(blob, dtype=np.float32), message[1], message[2])
        elif kind == "start":
            _kind, number, name, choice, config = message
            if number in self.workers:
                return
            target = self._run_beat if name == "ml-beat" else self._run_tags
            worker = audio_ml._Worker(name, target, choice, config)
            self.workers[number] = worker
            worker.start()
        elif kind == "halt":
            worker = self.workers.pop(message[1], None)
            self._told.pop(message[1], None)
            if worker is not None:
                worker.halt()

    def report(self) -> None:
        """Changed statuses, and a sign of life."""
        while True:
            for number, worker in list(self.workers.items()):
                now = (worker.status.backend, worker.status.state, worker.status.error)
                if self._told.get(number) != now:
                    self._told[number] = now
                    self.link.send(["status", number, *now])
            self.link.send(["alive", 0])
            time.sleep(ALIVE_EVERY_SEC)


def child_main() -> None:
    port, token = os.environ.pop(PORT_ENV, ""), os.environ.pop(TOKEN_ENV, "")
    if not port:
        raise SystemExit("ml_process.py is started by the engine (python run.py).")
    # Ctrl+C in the console is for the engine; this process follows it.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    if hasattr(os, "nice"):
        os.nice(5)
    link = Link(socket.create_connection(("127.0.0.1", int(port)), timeout=10))
    link.sock.settimeout(None)
    link.send(["hello", token])
    side = Reporter(link)

    def report() -> None:
        try:
            side.report()
        except OSError:
            os._exit(0)

    threading.Thread(target=report, daemon=True).start()
    try:
        while True:
            side.on_request(*link.recv())
    except (OSError, EOFError):
        pass
    finally:
        # Workers may sit deep in native code; the engine is gone, so are we.
        os._exit(0)


if __name__ == "__main__":
    child_main()
