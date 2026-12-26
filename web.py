"""Web server for the dashboard, separate from the DMX engine.

``run.py`` starts this next to ``app.py --engine``. This process serves the
UI files and relays the dashboard WebSocket and ``/api/*`` calls to the
engine on ``server.engine_port``. Because the engine owns audio capture, the
show and DMX output, restarting this web server never stops the lights; and
when the engine restarts (for example after changing the output in
Settings), the page stays loaded and reconnects on its own.

Run it directly with ``python web.py`` only when an engine is already
running (``python app.py --engine``).
"""

from __future__ import annotations

import argparse
import asyncio
import collections
import contextlib
import http.client
import json
import os
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any

import uvicorn
import websockets
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, Response

import access
import webstatic

BASE_DIR = Path(__file__).resolve().parent
CONFIG_FILE = BASE_DIR / "config" / "config.json"
SUPERVISED = os.environ.get("LC_SUPERVISED") == "1"
ENGINE_RETRY_SEC = 0.5
# Messages the page sends while the engine socket is not up yet are held
# this long (e.g. the EQ subscribe sent right on open), then dropped, so an
# old fader drag is never replayed after an engine restart.
PENDING_MAX_AGE_SEC = 2.0
PENDING_MAX = 200
ENGINE_HTTP_TIMEOUT_SEC = 10.0
# The engine sends telemetry 30 times a second. Silence this long means it
# hangs, even though its socket is still open.
ENGINE_QUIET_SEC = 2.0
# The engine runs on this machine, so while it is listening a connection is
# accepted at once. While it is down the connection is refused, but Windows
# reports that only after about 2 s (Linux at once). Giving up on the connect
# step this soon keeps the API's "restarting" answer and the page's reconnect
# to a restarted engine quick.
ENGINE_CONNECT_TIMEOUT_SEC = 0.5
SERVER_DEFAULTS = {"host": "127.0.0.1", "port": 8000, "engine_port": 8001, "open_browser": True, "remote_key": ""}

ENGINE_PORT = SERVER_DEFAULTS["engine_port"]
WEB_SERVER: Any = None


def read_server_config(path: Path = CONFIG_FILE) -> dict[str, Any]:
    """The `server` section of config.json, with defaults for missing keys."""
    cfg = dict(SERVER_DEFAULTS)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        server = raw.get("server") if isinstance(raw, dict) else None
        if isinstance(server, dict):
            cfg.update({k: v for k, v in server.items() if k in SERVER_DEFAULTS})
    except (OSError, ValueError):
        pass
    return cfg


def engine_ws_url() -> str:
    return f"ws://127.0.0.1:{ENGINE_PORT}/ws"


def engine_status_message(connected: bool) -> str:
    return json.dumps({"type": "engine_status", "connected": connected, "supervised": SUPERVISED})


@contextlib.asynccontextmanager
async def lifespan(_app: FastAPI):
    # Windows logs a traceback each time a browser drops its socket.
    webstatic.quiet_connection_resets()
    asyncio.get_running_loop().run_in_executor(None, webstatic.dashboard_response, "gzip")
    yield


app = FastAPI(title="Light Controller web", lifespan=lifespan)
SERVING_HOST = "127.0.0.1"
SERVING_PORT = 8000


def serving_key():
    # The engine atomically replaces config.json on rotation. Cache the
    # parsed settings only while that file is unchanged.
    try:
        stat = CONFIG_FILE.stat()
    except OSError:
        return ""
    stamp = (CONFIG_FILE, stat.st_ino, stat.st_mtime_ns, stat.st_size)
    if stamp != getattr(serving_key, "stamp", None):
        serving_key.key = webstatic.active_key(read_server_config(CONFIG_FILE))
        serving_key.stamp = stamp
    return serving_key.key


app.add_middleware(webstatic.RemoteKeyGate, get_key=serving_key)
app.add_middleware(access.Limits)


def pairing_info():
    # Tickets belong to the public listener, never the private engine.
    from universe_io import local_ipv4_addresses
    ticket = access.pairings.issue(serving_key())
    port = SERVING_PORT
    urls = [f"https://{ip}:{port}/remote?key={ticket}" for ip in local_ipv4_addresses()
            if not ip.startswith("127.")] if ticket else []
    return {"lan": bool(ticket), "key": ticket, "urls": urls, "tls": bool(access.tls_options()),
            "qr": webstatic.remote_qr_available()}


@app.get("/api/remote_pairing")
async def pairing():
    return JSONResponse(pairing_info(), headers={"Cache-Control": "no-store"})


@app.get("/api/remote_qr.svg")
async def pairing_image(i: int = 0, origin: str = ""):
    return webstatic.qr_response(pairing_info(), i, origin)


@app.get("/remote")
async def serve_remote():
    return webstatic.remote_response()


@app.head("/")
@app.get("/")
async def serve_dashboard(request: Request):
    return await asyncio.to_thread(webstatic.dashboard_response, request.headers.get("accept-encoding", ""),
                                   request.headers.get("if-none-match", ""))


@app.get("/sw.js")
async def serve_service_worker():
    return webstatic.service_worker_response()


app.get("/ui/{name}")(webstatic.ui_response)


@app.get("/vendor/{name}")
async def serve_vendor(name: str):
    return webstatic.vendor_response(name)


@app.get("/_web/status")
async def web_status():
    try:
        await asyncio.to_thread(_engine_request, "GET", "/api/state", None, {})
        engine = True
    except (OSError, http.client.HTTPException):
        engine = False
    return JSONResponse({
        "web": True, "engine": engine, "supervised": SUPERVISED,
        # What this server started with (the phone remote needs a restart
        # to follow a changed setting).
        "remote": {"lan": SERVING_HOST in ("0.0.0.0", "::", "")},
    })


@app.post("/_web/restart")
async def web_restart():
    """Restart only this web server (run.py starts it again)."""
    if not SUPERVISED or WEB_SERVER is None:
        return JSONResponse(
            {"ok": False, "error": "Start the app with run.py to restart the web server from here."},
            status_code=409,
        )
    server = WEB_SERVER

    def stop() -> None:
        print("[Web] Restarting on request")
        server.should_exit = True

    threading.Timer(0.3, stop).start()
    return JSONResponse({"ok": True})


def _engine_request(
    method: str, path: str, body: bytes | None, headers: dict[str, str]
) -> tuple[int, bytes, str]:
    conn = http.client.HTTPConnection("127.0.0.1", ENGINE_PORT, timeout=ENGINE_CONNECT_TIMEOUT_SEC)
    try:
        conn.connect()
        conn.sock.settimeout(ENGINE_HTTP_TIMEOUT_SEC)
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        return resp.status, resp.read(), resp.getheader("content-type", "application/json")
    finally:
        conn.close()


async def engine_listening(timeout: float = ENGINE_CONNECT_TIMEOUT_SEC) -> bool:
    """True when the engine accepts a connection (see ENGINE_CONNECT_TIMEOUT_SEC)."""
    try:
        _reader, writer = await asyncio.wait_for(
            asyncio.open_connection("127.0.0.1", ENGINE_PORT), timeout
        )
    except (OSError, asyncio.TimeoutError):
        return False
    writer.close()
    try:
        await writer.wait_closed()
    except OSError:
        pass
    return True


@app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_api(rest: str, request: Request):
    path = "/api/" + rest
    if request.url.query:
        path += "?" + request.url.query
    body = await request.body()
    headers = {"Origin": f"http://127.0.0.1:{ENGINE_PORT}"}
    if "content-type" in request.headers:
        headers["Content-Type"] = request.headers["content-type"]
    try:
        status, data, ctype = await asyncio.to_thread(
            _engine_request, request.method, path, body or None, headers
        )
    except (OSError, http.client.HTTPException):
        return JSONResponse(
            {"ok": False, "error": "DMX engine is restarting; try again in a moment."},
            status_code=503,
        )
    return Response(data, status_code=status, media_type=ctype, headers={"Cache-Control": "no-store"})


async def relay_engine(upstream: Any, ws: Any, on_quiet: Any) -> None:
    """Pass engine messages to the page, and say when the engine goes quiet."""
    quiet = False
    while True:
        try:
            message = await asyncio.wait_for(upstream.recv(), ENGINE_QUIET_SEC)
        except asyncio.TimeoutError:
            if not quiet:
                quiet = True
                on_quiet(True)
                await ws.send_text(engine_status_message(False))
            continue
        if quiet:
            quiet = False
            on_quiet(False)
            await ws.send_text(engine_status_message(True))
        if isinstance(message, bytes):
            await ws.send_bytes(message)
        else:
            await ws.send_text(message)


@app.websocket("/ws")
async def proxy_ws(ws: WebSocket) -> None:
    """Relay one dashboard socket to the engine, reconnecting the engine side.

    The browser socket stays open while the engine restarts; the page gets
    ``engine_status`` messages instead of a dropped connection. Messages the
    page sends while the engine is down are held for PENDING_MAX_AGE_SEC and
    then dropped (the engine sends a full snapshot when it is back).
    """
    await ws.accept()
    phone_key = ws.scope.get("phone_key")
    upstream: Any = None
    quiet = False  # connected, but the engine hangs
    closed = asyncio.Event()
    pending: collections.deque[tuple[float, str]] = collections.deque(maxlen=PENDING_MAX)

    async def browser_to_engine() -> None:
        try:
            while True:
                text = await ws.receive_text()
                target = None if quiet else upstream
                if target is None:
                    # Never replay outputs or transport commands after an outage.
                    if not phone_key and len(text) <= 2048:
                        try:
                            subscription = json.loads(text)
                        except (ValueError, RecursionError):
                            continue
                        if isinstance(subscription, dict) and subscription.get("type") == "set_spectrum":
                            pending.append((time.monotonic(), text))
                    continue
                try:
                    await target.send(text)
                except websockets.ConnectionClosed:
                    pass
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            closed.set()
            if upstream is not None:
                await upstream.close()

    def on_quiet(value: bool) -> None:
        nonlocal quiet
        quiet = value

    reader = asyncio.create_task(browser_to_engine())
    announced: bool | None = None
    # A refused local connection can take seconds on Windows. Probe briefly
    # while both processes start, then back off during a longer outage.
    startup_until = time.monotonic() + 3
    try:
        while not closed.is_set():
            starting = time.monotonic() < startup_until
            try:
                if not await engine_listening(0.1 if starting else ENGINE_CONNECT_TIMEOUT_SEC):
                    raise ConnectionRefusedError("engine is not listening")
                headers = None
                if phone_key:
                    headers = {"X-LC-Role": "phone", "Cookie": f"{webstatic.REMOTE_COOKIE}={phone_key}"}
                upstream = await websockets.connect(
                    engine_ws_url(), max_size=None, ping_interval=None, open_timeout=3,
                    origin=f"http://127.0.0.1:{ENGINE_PORT}", additional_headers=headers,
                )
            except (OSError, asyncio.TimeoutError, websockets.WebSocketException):
                upstream = None
                if announced is not False:
                    await ws.send_text(engine_status_message(False))
                    announced = False
                try:
                    await asyncio.wait_for(closed.wait(), 0.075 if starting else ENGINE_RETRY_SEC)
                except asyncio.TimeoutError:
                    pass
                continue
            if announced is not True:
                await ws.send_text(engine_status_message(True))
                announced = True
            cutoff = time.monotonic() - PENDING_MAX_AGE_SEC
            while pending:
                stamp, text = pending.popleft()
                if stamp >= cutoff:
                    try:
                        await upstream.send(text)
                    except websockets.ConnectionClosed:
                        break
            try:
                await relay_engine(upstream, ws, on_quiet)
            except websockets.ConnectionClosed:
                pass
            finally:
                upstream, quiet = None, False
            if not closed.is_set():
                await ws.send_text(engine_status_message(False))
                announced = False
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        closed.set()
        reader.cancel()
        if upstream is not None:
            await upstream.close()


def main() -> None:
    global ENGINE_PORT, WEB_SERVER, SERVING_HOST, SERVING_PORT
    parser = argparse.ArgumentParser(description="Light Controller web server")
    parser.add_argument("--port", type=int, default=None, help="web UI port (default server.port)")
    parser.add_argument("--engine-port", type=int, default=None, help="engine port (default server.engine_port)")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    srv = read_server_config()
    ENGINE_PORT = int(args.engine_port or srv["engine_port"])
    tls = access.tls_options()
    scheme = "https" if tls else "http"
    host = str(srv["host"]) if tls else "127.0.0.1"
    SERVING_HOST = host
    SERVING_PORT = port = int(args.port or srv["port"])
    print(f"[Web] Dashboard on {scheme}://{host}:{port} (engine on port {ENGINE_PORT})")
    config = uvicorn.Config(
        app,
        host=host,
        **tls,
        ws_max_size=access.MAX_WS,
        ws_max_queue=16,
        proxy_headers=False,
        port=port,
        log_level="warning",
        ws_ping_interval=None,
        ws_ping_timeout=None,
        timeout_graceful_shutdown=2,
    )
    WEB_SERVER = uvicorn.Server(config)
    if srv.get("open_browser", True) and not args.no_browser and not os.environ.get("LC_NO_BROWSER"):
        local = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
        webstatic.open_when_ready(WEB_SERVER, f"{scheme}://{local}:{port}", webbrowser.open)
    WEB_SERVER.run()


if __name__ == "__main__":
    main()
