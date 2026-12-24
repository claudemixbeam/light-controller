"""A frozen engine is replaced, a slow or closing one is not."""
import asyncio
import http.server
import json
import threading
import time
import unittest
from unittest import mock

import app
import run
import web


class FakeProc:
    def __init__(self):
        self.killed = 0

    def poll(self):
        return 1 if self.killed else None

    def kill(self):
        self.killed += 1


class WatchdogTests(unittest.TestCase):
    def setUp(self):
        self.child = run.Child("engine", [])
        self.child.proc = FakeProc()
        self.good = True
        self.dog = run.Watchdog(self.child, lambda: self.good)

    def ticks(self, start, count, step=0.5):
        for i in range(count):
            self.dog.tick(start + i * step)

    def test_frozen_engine_is_killed_after_three_seconds(self):
        self.ticks(0, 4)
        self.good = False
        proc = self.child.proc
        self.ticks(2.0, 5)  # last good answer at 1.5, now 4.0
        self.assertEqual(proc.killed, 0)
        self.ticks(4.5, 4)
        self.assertEqual(proc.killed, 1)

    def test_starting_engine_gets_all_the_time_it_needs(self):
        self.good = False
        self.ticks(0, 200)
        self.assertEqual(self.child.proc.killed, 0)

    def test_new_engine_starts_a_new_watch(self):
        self.ticks(0, 4)
        self.child.proc = FakeProc()
        self.good = False
        self.ticks(2, 100)
        self.assertEqual(self.child.proc.killed, 0)

    def test_one_bad_answer_after_sleep_is_not_a_freeze(self):
        self.ticks(0, 4)
        self.good = False
        self.dog.tick(5000.0)
        self.dog.tick(5000.5)
        self.good = True
        self.dog.tick(5001.0)
        self.assertEqual(self.child.proc.killed, 0)

    def test_stopped_engine_is_left_to_the_supervisor(self):
        self.ticks(0, 4)
        self.good = False
        self.child.proc = None
        self.ticks(2, 20)

    def test_answers(self):
        status = {"code": 200, "wait": 0.0}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                time.sleep(status["wait"])
                self.send_response(status["code"])
                self.end_headers()

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        port = server.server_address[1]
        self.assertTrue(run.engine_alive(port))
        status["code"] = 503
        self.assertFalse(run.engine_alive(port))
        status.update(code=200, wait=0.6)
        self.assertFalse(run.engine_alive(port, timeout=0.2))

    def test_supervisor_survives_a_failed_start(self):
        stop = threading.Event()
        child = run.Child("x", [])
        calls = []

        def start(*_args):
            calls.append(1)
            if len(calls) == 2:
                stop.set()
            raise OSError("no memory")

        child.start = start
        with mock.patch.object(run, "MIN_RESTART_DELAY_SEC", 0.01), mock.patch.object(run, "POLL_SEC", 0.01):
            child.delay = 0.01
            thread = threading.Thread(target=run.supervise, args=([child], stop), daemon=True)
            thread.start()
            thread.join(5)
        self.assertEqual(len(calls), 2)


class AliveTests(unittest.IsolatedAsyncioTestCase):
    async def answer(self, age, qlc=False, done=False):
        task = asyncio.create_task(asyncio.sleep(0 if done else 30))
        await asyncio.sleep(0.01)
        with mock.patch.object(app, "DMX_TASK", task), \
                mock.patch.object(app, "DMX_TICK_AT", time.monotonic() - age), \
                mock.patch.object(type(app.direct_output), "uses_qlc", qlc):
            reply = await app.api_alive()
        task.cancel()
        return reply.status_code

    async def test_alive_means_the_dmx_loop_runs(self):
        self.assertEqual(await self.answer(0.02), 200)
        self.assertEqual(await self.answer(5.0), 503)
        self.assertEqual(await self.answer(0.02, done=True), 503)

    async def test_waiting_for_qlc_is_not_a_frozen_engine(self):
        # A restart would not help, and the show would be lost for nothing.
        self.assertEqual(await self.answer(5.0, qlc=True), 200)


class StallTests(unittest.IsolatedAsyncioTestCase):
    async def test_page_is_told_when_the_engine_goes_quiet(self):
        """web.relay_engine reports a silent engine and its return."""
        queue: asyncio.Queue = asyncio.Queue()
        sent = []

        class Upstream:
            async def recv(self):
                return await queue.get()

        class Page:
            async def send_text(self, text):
                sent.append(json.loads(text))

        quiet = []
        with mock.patch.object(web, "ENGINE_QUIET_SEC", 0.05):
            task = asyncio.create_task(web.relay_engine(Upstream(), Page(), quiet.append))
            await queue.put('{"type": "telemetry", "n": 1}')
            await asyncio.sleep(0.2)
            await queue.put('{"type": "telemetry", "n": 2}')
            await asyncio.sleep(0.02)
            task.cancel()
        self.assertEqual([(m["type"], m.get("connected", m.get("n"))) for m in sent[:4]],
                         [("telemetry", 1), ("engine_status", False), ("engine_status", True), ("telemetry", 2)])
        self.assertEqual(quiet[:2], [True, False])


if __name__ == "__main__":
    unittest.main()
