"""Engine (app.py --engine) and web server (web.py) as separate processes.

Either side can stop and restart while the other keeps working.
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import urllib.error
import urllib.request
from pathlib import Path

import websockets

import dmx_output
import run
import web

ROOT = Path(__file__).resolve().parent.parent


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def http_get(url: str, timeout: float = 2.0) -> tuple[int, bytes]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def wait_http(url: str, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            http_get(url, timeout=1.0)
            return
        except OSError:
            time.sleep(0.2)
    raise AssertionError(f"{url} never came up")


class OutputSettingsTests(unittest.TestCase):
    def test_edit_keeps_other_fields(self) -> None:
        current = dmx_output.DEFAULT_OUTPUT_CONFIG
        out = dmx_output.apply_output_settings(
            current, {"backend": "artnet", "artnet": {"target_ip": "10.0.0.5"}}
        )
        self.assertEqual(out["backend"], "artnet")
        self.assertEqual(out["artnet"]["target_ip"], "10.0.0.5")
        self.assertEqual(out["artnet"]["universe_offset"], current["artnet"]["universe_offset"])
        self.assertEqual(out["sacn"], current["sacn"])
        self.assertEqual(current["backend"], "qlc")  # input not mutated

    def test_bad_values_are_refused(self) -> None:
        base = dmx_output.DEFAULT_OUTPUT_CONFIG
        for edit in (
            {"backend": "laser"},
            {"artnet": {"target_ip": "999.1"}},
            {"artnet": {"target_ip": ""}},
            {"sacn": {"unicast_ip": "abc"}},
            {"refresh_hz": 100},
            {"refresh_hz": "x"},
        ):
            with self.subTest(edit=edit):
                with self.assertRaises(ValueError):
                    dmx_output.apply_output_settings(base, edit)

    def test_usb_and_empty_sacn(self) -> None:
        out = dmx_output.apply_output_settings(
            None,
            {"backend": "enttec_pro", "usb": {"port": " COM3 ", "universe": 9}, "sacn": {"unicast_ip": ""}},
        )
        self.assertEqual(out["backend"], "enttec_pro")
        self.assertEqual(out["usb"], {"port": "COM3", "universe": 4})
        self.assertEqual(out["sacn"]["unicast_ip"], "")


class WebConfigTests(unittest.TestCase):
    def test_server_defaults_and_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "config.json"
            self.assertEqual(web.read_server_config(path)["engine_port"], 8001)
            path.write_text(json.dumps({"server": {"port": 9000, "junk": 1}}), encoding="utf-8")
            cfg = web.read_server_config(path)
            self.assertEqual(cfg["port"], 9000)
            self.assertEqual(cfg["engine_port"], 8001)
            self.assertNotIn("junk", cfg)


class EngineRelayTests(unittest.TestCase):
    """web.py's HTTP relay to the engine, against a stand-in engine."""

    def setUp(self) -> None:
        import http.server

        seen = self.seen = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def _reply(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                seen.append((self.command, self.path, self.rfile.read(length)))
                status = 404 if self.path.startswith("/api/missing") else 200
                payload = json.dumps({"path": self.path}).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            do_GET = do_POST = _reply

            def log_message(self, *_args) -> None:
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        patch = mock.patch.object(web, "ENGINE_PORT", self.server.server_address[1])
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def test_relays_status_body_and_type(self) -> None:
        status, body, ctype = web._engine_request("GET", "/api/state?x=1", None, {})
        self.assertEqual((status, json.loads(body), ctype), (200, {"path": "/api/state?x=1"}, "application/json"))
        self.assertEqual(web._engine_request("GET", "/api/missing", None, {})[0], 404)
        web._engine_request("POST", "/api/save", b'{"a": 1}', {"Content-Type": "application/json"})
        self.assertEqual(self.seen[-1], ("POST", "/api/save", b'{"a": 1}'))

    def test_engine_listening(self) -> None:
        self.assertTrue(asyncio.run(web.engine_listening()))

    def test_engine_down_is_reported_quickly(self) -> None:
        # Windows takes about 2 s to refuse a connection to a closed local port.
        with mock.patch.object(web, "ENGINE_PORT", free_port()):
            start = time.monotonic()
            with self.assertRaises(OSError):
                web._engine_request("GET", "/api/state", None, {})
            self.assertFalse(asyncio.run(web.engine_listening()))
            self.assertLess(time.monotonic() - start, 1.8)


class SupervisorTests(unittest.TestCase):
    def test_child_is_restarted_with_backoff(self) -> None:
        child = run.Child("quick", ["-c", "import sys; sys.exit(3)"])
        child.start()
        child.proc.wait(timeout=10)
        now = time.monotonic()
        child.check(now)  # notices the exit, schedules a restart
        self.assertIsNone(child.proc)
        self.assertGreater(child.delay, run.MIN_RESTART_DELAY_SEC)
        child.check(child.restart_at)  # restarts
        self.assertIsNotNone(child.proc)
        self.assertEqual(child.starts, 2)
        child.proc.wait(timeout=10)

    def test_children_get_supervised_env(self) -> None:
        child = run.Child(
            "env", ["-c", "import os, sys; sys.exit(0 if os.environ.get('LC_SUPERVISED') == '1' else 1)"]
        )
        child.start()
        self.assertEqual(child.proc.wait(timeout=10), 0)


class SplitProcessTests(unittest.TestCase):
    """Real processes on free ports: kill one side, the other keeps working."""

    def setUp(self) -> None:
        self.engine_port = free_port()
        self.web_port = free_port()
        self.env = dict(os.environ, PYTHONUNBUFFERED="1", LC_NO_BROWSER="1")
        self.env.pop("LC_SUPERVISED", None)
        self.engine = self.start_engine()
        self.web = subprocess.Popen(
            [sys.executable, "web.py", "--port", str(self.web_port),
             "--engine-port", str(self.engine_port), "--no-browser"],
            cwd=ROOT, env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        wait_http(f"http://127.0.0.1:{self.engine_port}/api/state")
        wait_http(f"http://127.0.0.1:{self.web_port}/_web/status")

    def tearDown(self) -> None:
        for proc in (self.engine, self.web):
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()

    def start_engine(self) -> subprocess.Popen:
        return subprocess.Popen(
            [sys.executable, "app.py", "--engine", "--port", str(self.engine_port)],
            cwd=ROOT, env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

    async def read_until(self, sock, want, timeout: float = 20.0) -> list[dict]:
        seen = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                raw = await asyncio.wait_for(sock.recv(), 1.0)
            except asyncio.TimeoutError:
                continue
            msg = json.loads(raw)
            seen.append(msg)
            if want(msg):
                return seen
        raise AssertionError(f"timed out; saw {[m.get('type') for m in seen][-10:]}")

    def test_engine_restart_keeps_web_and_page_socket(self) -> None:
        async def scenario() -> None:
            url = f"ws://127.0.0.1:{self.web_port}/ws"
            async with websockets.connect(url, origin=f"http://127.0.0.1:{self.web_port}", max_size=None) as sock:
                await self.read_until(sock, lambda m: m.get("type") == "snapshot")
                self.engine.terminate()
                self.engine.wait(timeout=10)
                await self.read_until(
                    sock, lambda m: m.get("type") == "engine_status" and not m["connected"]
                )
                # Web server still serves the page; the API says "restarting".
                self.assertEqual(http_get(f"http://127.0.0.1:{self.web_port}/")[0], 200)
                self.assertEqual(http_get(f"http://127.0.0.1:{self.web_port}/api/state")[0], 503)
                self.engine = self.start_engine()
                # The same page socket comes back to life with a fresh snapshot.
                await self.read_until(sock, lambda m: m.get("type") == "snapshot")

        asyncio.run(scenario())

    def test_web_restart_keeps_engine_running(self) -> None:
        async def scenario() -> None:
            url = f"ws://127.0.0.1:{self.engine_port}/ws"
            async with websockets.connect(url, origin=f"http://127.0.0.1:{self.engine_port}", max_size=None) as sock:
                await self.read_until(sock, lambda m: m.get("type") == "snapshot")
                self.web.terminate()
                self.web.wait(timeout=10)
                # The engine keeps streaming telemetry (the show keeps running).
                seen = await self.read_until(sock, lambda m: m.get("type") == "telemetry")
                self.assertTrue(seen)
            status, body = http_get(f"http://127.0.0.1:{self.engine_port}/api/state")
            self.assertEqual(status, 200)
            self.assertIn("output_backend", json.loads(body))

        asyncio.run(scenario())

    def test_api_is_relayed(self) -> None:
        status, body = http_get(f"http://127.0.0.1:{self.web_port}/api/state")
        self.assertEqual(status, 200)
        snap = json.loads(body)
        self.assertIn("output_cfg", snap)
        self.assertFalse(snap["supervised"])


if __name__ == "__main__":
    unittest.main()
