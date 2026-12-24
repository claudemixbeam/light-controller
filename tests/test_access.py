"""Browser, phone and relay authorization, without starting hardware workers."""
import asyncio
import json
from pathlib import Path
import socket
import tempfile
import unittest
from unittest import mock

import uvicorn
import websockets

import access
import app
import web
import webstatic
from tests.test_remote import call, http


class AccessTests(unittest.TestCase):
    def test_browser_writes_require_exact_origin(self):
        request = dict(http("127.0.0.1"), scheme="http", method="POST", path="/api/config")
        for origin in (None, b"null", b"http://localhost:8000", b"http://127.0.0.1:8001"):
            headers = request["headers"] + ([(b"origin", origin)] if origin else [])
            self.assertEqual(call(dict(request, headers=headers))[0]["status"], 403)
        request["headers"].append((b"origin", b"http://127.0.0.1:8000"))
        self.assertEqual(call(request)[0]["status"], 200)
        request["headers"][0] = (b"host", b"127.example.org")
        self.assertFalse(webstatic.is_local_request(request))

    def test_phone_key_grants_only_phone_page(self):
        for path in ("/", "/api/remote_pairing", "/api/config", "/api/state", "/_web/status", "/_web/restart"):
            request = dict(http("192.168.1.2", b"key=123456"), path=path)
            self.assertEqual(call(request)[0]["status"], 403, path)

    def test_commands_are_allowlisted(self):
        for name, fields in webstatic.PHONE_FIELDS.items():
            command = dict.fromkeys(fields, 1)
            command["type"] = name
            self.assertTrue(webstatic.phone_command(json.dumps(command)))
            command["extra"] = 1
            self.assertFalse(webstatic.phone_command(json.dumps(command)))
        for name in ("set_remote", "upload_config", "timeline_edit", "set_channels", "restart_engine"):
            self.assertFalse(webstatic.phone_command(json.dumps({"type": name})))

    def test_config_export_excludes_key(self):
        with mock.patch.object(app.state, "persist_runtime_to_config"), mock.patch.dict(
            app.state.config, {"server": {"host": "0.0.0.0", "remote_key": "temporary"}}
        ):
            exported = json.loads(asyncio.run(app.api_get_config()).body)
            self.assertNotIn("remote_key", exported["server"])
            self.assertNotIn("key", app.get_full_snapshot()["remote"])
            self.assertEqual(app.state.config["server"]["remote_key"], "temporary")


class RelayTests(unittest.IsolatedAsyncioTestCase):
    async def test_request_bounds_before_dispatch(self):
        service = mock.AsyncMock()
        limits = access.Limits(service)
        sent = mock.AsyncMock()
        receive = mock.AsyncMock(side_effect=[
            {"type": "http.request", "body": b"123", "more_body": True},
            {"type": "http.request", "body": b"456"},
        ])
        with mock.patch.object(access, "MAX_BODY", 5):
            await limits(dict(http("127.0.0.1"), method="POST"), receive, sent)
        self.assertEqual(sent.await_args_list[0].args[0]["status"], 413)
        service.assert_not_awaited()

    async def test_socket_budget_reserves_blackout(self):
        async def read(scope, receive, send):
            for _ in range(250):
                self.assertEqual((await receive())["type"], "websocket.receive")
            self.assertIn("blackout", (await receive())["text"])
            self.assertEqual((await receive())["code"], 4429)

        regular = {"type": "websocket.receive", "text": '{"type":"set_master","level":0.5}'}
        emergency = {"type": "websocket.receive", "text": '{"type":"blackout","universe":1}'}
        receive = mock.AsyncMock(side_effect=[regular]*250 + [emergency, regular])
        with mock.patch.object(access, "Budget", side_effect=lambda r, b: self.bucket(r, b)):
            await access.Limits(read).socket({}, receive, mock.AsyncMock())

    def bucket(self, rate, burst, factory=access.Budget):
        return factory(rate, burst, clock=lambda: 0)

    async def start_service(self, service):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        self.addCleanup(listener.close)
        async def tls_scope(scope, receive, send):
            # Exercise the post-TLS ASGI boundary on ephemeral loopback ports.
            if (b"x-forwarded-for", b"192.168.1.2") in scope["headers"]:
                scope["scheme"] = "wss"
            await service(scope, receive, send)

        server = uvicorn.Server(uvicorn.Config(tls_scope, lifespan="off", proxy_headers=False,
                                               log_level="error"))
        task = asyncio.create_task(server.serve(sockets=[listener]))

        async def stop():
            server.should_exit = True
            await asyncio.wait_for(task, 4)

        self.addAsyncCleanup(stop)
        async with asyncio.timeout(4):
            while not server.started:
                await asyncio.sleep(.01)
        return listener.getsockname()[1]

    async def test_direct_and_relay_permissions_and_revocation(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            settings = {"host": "0.0.0.0", "remote_key": "first"}

            def save():
                path.write_text(json.dumps({"server": settings}), encoding="utf-8")

            save()
            engine = await self.start_service(app.app)
            relay = await self.start_service(web.app)
            with mock.patch.object(web, "CONFIG_FILE", path), mock.patch.object(web, "ENGINE_PORT", engine), \
                    mock.patch.dict(app.state.config, {"server": settings}):
                for port in (engine, relay):
                    url = f"ws://127.0.0.1:{port}/ws"
                    origin = f"http://127.0.0.1:{port}"
                    with self.assertRaises(websockets.exceptions.InvalidStatus):
                        async with websockets.connect(url, origin="https://example.org"):
                            self.fail("unexpected cross-origin connection")
                    async with websockets.connect(url, origin=origin) as local:
                        async with asyncio.timeout(3):
                            while (data := json.loads(await local.recv()))["type"] != "snapshot":
                                pass
                        self.assertIn("timeline", data)
                    for key in ("rotated", ""):
                        settings.update(host="0.0.0.0", remote_key="first")
                        save()
                        session = access.pairings.redeem("first", access.pairings.issue("first"))
                        headers = {"X-Forwarded-For": "192.168.1.2", "Cookie": f"lc_remote={session}"}
                        async with websockets.connect(url, origin=origin.replace("http:", "https:"), additional_headers=headers) as phone:
                            async with asyncio.timeout(3):
                                while (data := json.loads(await phone.recv()))["type"] != "snapshot":
                                    pass
                            self.assertIn("looks", data)
                            self.assertNotIn("remote", data)
                            self.assertNotIn("timeline", data)
                            settings.update(host="0.0.0.0" if key else "127.0.0.1", remote_key=key)
                            save()
                            await asyncio.wait_for(phone.wait_closed(), 3)
                            self.assertEqual(phone.close_code, 4403)
                        with self.assertRaises(websockets.exceptions.InvalidStatus):
                            async with websockets.connect(url, origin=origin.replace("http:", "https:"), additional_headers=headers):
                                self.fail("old pairing still accepted")
