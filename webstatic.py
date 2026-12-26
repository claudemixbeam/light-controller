"""Static UI files (dashboard, service worker, vendor scripts).

Shared by ``app.py`` (the DMX engine, which still serves the UI when run on
its own) and ``web.py`` (the separate web server started by ``run.py``).
"""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import hmac
import ipaddress
import json
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response

import access
import version

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
NODE_WIDGETS = "node-widgets.js"

VENDOR_FILES = {
    "litegraph.min.js": "text/javascript",
    "litegraph.css": "text/css",
    "three-stage.min.js": "text/javascript",
}


def static_file_path(name: str) -> Path | None:
    """Look up a static file in static/ first, then the project root."""
    for base in (STATIC_DIR, BASE_DIR):
        candidate = base / name
        if candidate.exists():
            return candidate
    return None


def dashboard_index_path() -> Path | None:
    return static_file_path("index.html")


def service_worker_build_id() -> str:
    """Cache-busting id for the offline shell.

    Covers both the dashboard and the worker itself so editing either file
    produces a new service-worker cache name.
    """
    parts: list[str] = []
    for name in ("index.html", "sw.js", "ui/" + NODE_WIDGETS):
        path = static_file_path(name)
        if path is None:
            continue
        try:
            st = path.stat()
        except OSError:
            continue
        parts.append(f"{st.st_mtime_ns}-{st.st_size}")
    return "_".join(parts) if parts else "dev"


def service_worker_response() -> Response:
    sw_path = static_file_path("sw.js")
    if sw_path is None:
        return Response("/* sw.js missing */", status_code=404, media_type="application/javascript")
    try:
        content = sw_path.read_text(encoding="utf-8").replace("__BUILD_ID__", service_worker_build_id())
    except OSError:
        return Response("/* sw.js unavailable */", status_code=500, media_type="application/javascript")
    return Response(
        content,
        media_type="application/javascript",
        headers={
            "Cache-Control": "no-cache",
            "Service-Worker-Allowed": "/",
        },
    )


@lru_cache(maxsize=32)
def _content_tag(path: Path, modified_ns: int, size: int) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:10]


def asset_tag(path: Path) -> str:
    try:
        info = path.stat()
        return _content_tag(path, info.st_mtime_ns, info.st_size)
    except OSError:
        return ""


def vendor_tag(name: str) -> str:
    return asset_tag(STATIC_DIR / "vendor" / name)


def ui_response(name: str) -> Response:
    path = STATIC_DIR / "ui" / NODE_WIDGETS
    if name.rpartition("~")[2] != NODE_WIDGETS or not path.is_file():
        return Response("", status_code=404)
    tagged = name == f"{asset_tag(path)}~{NODE_WIDGETS}"
    return FileResponse(path, media_type="text/javascript", headers={
        "Cache-Control": "public, max-age=31536000, immutable" if tagged else "no-cache",
    })


def tag_vendor_urls(html: str) -> str:
    """Point the page at ``/vendor/<hash>~<name>`` instead of ``/vendor/<name>``.

    The page and its bundles must come from the same version. A browser (or the
    service worker, which ignores ``?query``) keeps an old bundle under its old
    URL, so after an update the new page ran with the old three.js and the 3D
    view broke. New content gets a new path, which no cache has seen.
    """
    for name in VENDOR_FILES:
        tag = vendor_tag(name)
        if tag:
            html = html.replace(f'"/vendor/{name}"', f'"/vendor/{tag}~{name}"')
    tag = asset_tag(STATIC_DIR / "ui" / NODE_WIDGETS)
    if tag:
        html = html.replace(f'"/ui/{NODE_WIDGETS}"', f'"/ui/{tag}~{NODE_WIDGETS}"')
    return html


def vendor_response(name: str) -> Response:
    name = name.rpartition("~")[2]
    media_type = VENDOR_FILES.get(name)
    if media_type is None:
        return Response("", status_code=404)
    path = STATIC_DIR / "vendor" / name
    if not path.exists():
        return Response("", status_code=404)
    return FileResponse(path, media_type=media_type, headers={"Cache-Control": "no-cache"})


@lru_cache(maxsize=2)
def _dashboard_bytes(index: Path, stamp: tuple, app_version: str, compressed: bool) -> bytes:
    html = tag_vendor_urls(index.read_text(encoding="utf-8"))
    data = html.replace("__APP_VERSION__", app_version).encode("utf-8")
    return gzip.compress(data, compresslevel=1, mtime=0) if compressed else data


def open_when_ready(server, url, opener):
    """Wait for the listening socket without delaying the server or its event loop."""
    def launch():
        deadline = time.monotonic() + 30
        while not server.should_exit and time.monotonic() < deadline:
            if server.started:
                opener(url)
                return
            time.sleep(.025)

    threading.Thread(target=launch, daemon=True, name="dashboard-browser").start()


def dashboard_response(accept_encoding: str = "", if_none_match: str = "") -> Response:
    index = dashboard_index_path()
    if index is not None:
        try:
            info = index.stat()
            stamp = (info.st_mtime_ns, info.st_size, *(vendor_tag(n) for n in VENDOR_FILES),
                     asset_tag(STATIC_DIR / "ui" / NODE_WIDGETS))
            compressed = "gzip" in (item.strip().lower() for item in accept_encoding.split(","))
            app_version = version.app_version()
            tag = hashlib.sha256(repr((stamp, app_version, compressed)).encode()).hexdigest()
            headers = {"Cache-Control": "no-cache", "Vary": "Accept-Encoding", "ETag": f'W/"{tag}"'}
            if headers["ETag"] in (v.strip() for v in if_none_match.split(",")):
                return Response(status_code=304, headers=headers)
            body = _dashboard_bytes(index, stamp, app_version, compressed)
        except OSError:
            return JSONResponse({"error": "index.html unavailable"}, status_code=500)
        if compressed:
            headers["Content-Encoding"] = "gzip"
        return HTMLResponse(body, headers=headers)
    return JSONResponse({"error": "index.html not found in static/ or root directory"}, status_code=404)


def _is_peer_reset_noise(context: dict[str, Any]) -> bool:
    """A client that vanished mid-close (tab closed, PC asleep, engine restart).

    On Windows the Proactor loop logs these from
    `_ProactorBasePipeTransport._call_connection_lost` as a scary traceback
    (WinError 10054). The socket is gone either way; nothing to handle.
    """
    exc = context.get("exception")
    if not isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
        return False
    text = f"{context.get('message', '')} {context.get('handle', '')}"
    return "_call_connection_lost" in text or "connection_lost" in text


def quiet_connection_resets(loop: asyncio.AbstractEventLoop | None = None) -> None:
    """Drop asyncio's peer-reset noise; every other loop error is still logged."""
    loop = loop or asyncio.get_running_loop()
    previous = loop.get_exception_handler()

    def handler(the_loop: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
        if _is_peer_reset_noise(context):
            return
        if previous is not None:
            previous(the_loop, context)
        else:
            the_loop.default_exception_handler(context)

    loop.set_exception_handler(handler)


# ---------------------------------------------------------------------------
# Phone remote: /remote page and the LAN key gate
# ---------------------------------------------------------------------------

REMOTE_COOKIE = "lc_remote"


def remote_response() -> Response:
    path = static_file_path("remote.html")
    if path is None:
        return Response("remote.html missing", status_code=404)
    return FileResponse(path, media_type="text/html", headers={
        "Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
    })


def _is_loopback(host: str | None) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host or "").is_loopback
    except ValueError:
        return False


# Headers a reverse proxy or tunnel (ngrok, cloudflared, opentunnel...) adds.
_PROXY_HEADERS = (b"x-forwarded-for", b"x-forwarded-host", b"forwarded", b"x-real-ip")


def _header(scope, name):
    values = [v.decode("latin-1") for k, v in scope.get("headers", []) if k == name]
    return values[0] if len(values) == 1 else ""


def _same_origin(scope):
    host = _header(scope, b"host").lower()
    origin = _header(scope, b"origin").lower()
    if not host or not origin:
        return False
    scheme = "https" if scope.get("scheme") in ("https", "wss") else "http"
    if not is_local_request(scope) and _header(scope, b"x-forwarded-proto") == "https":
        scheme = "https"
    return origin == f"{scheme}://{host}"


def active_key(server):
    if server.get("host") not in ("0.0.0.0", "::", ""):
        return ""
    return str(server.get("remote_key") or "")


def is_local_request(scope: dict[str, Any]) -> bool:
    """True only for this computer talking to itself.

    A tunnel runs on this computer, so its requests also come from
    127.0.0.1; it is told apart by its forwarding headers or by a Host
    that is not a loopback name. Those visitors need the key like a phone.
    """
    client = scope.get("client") or (None, None)
    if not _is_loopback(client[0]):
        return False
    if any(name in _PROXY_HEADERS for name, _ in scope.get("headers", [])):
        return False
    host = _header(scope, b"host").lower()
    if host.count(":") == 1 or host.startswith("[::1]:"):
        host, port = host.rsplit(":", 1)
        if not port.isdecimal():
            return False
    return host == "[::1]" or _is_loopback(host)


def _query_key(scope: dict[str, Any]) -> str | None:
    from urllib.parse import parse_qs

    raw = scope.get("query_string", b"").decode("latin-1")
    values = parse_qs(raw).get("key")
    return values[0] if values else None


def _cookie_key(scope: dict[str, Any]) -> str | None:
    for name, value in scope.get("headers", []):
        if name == b"cookie":
            for part in value.decode("latin-1").split(";"):
                key, _, val = part.strip().partition("=")
                if key == REMOTE_COOKIE:
                    return val
    return None


def _same(given: str | None, key: str) -> bool:
    """Constant-time key check (no timing hint about how many digits match)."""
    return given is not None and hmac.compare_digest(given.encode("utf-8"), key.encode("utf-8"))


PHONE_FIELDS = {
    "set_master": {"level"}, "blackout": {"universe"}, "all_white": {"on"},
    "tap_tempo": set(), "flash": {"target", "on"}, "go_look": {"name"},
    "go_chaser": {"name"}, "release_look": set(), "stop_chaser": set(),
}


def phone_command(text):
    if not isinstance(text, str) or len(text) > 2048:
        return False
    try:
        msg = json.loads(text)
    except (ValueError, RecursionError):
        return False
    if not isinstance(msg, dict) or not isinstance(msg.get("type"), str):
        return False
    fields = PHONE_FIELDS.get(msg["type"])
    return fields is not None and msg.keys() == fields | {"type"}


def phone_payload(data):
    """Only the fields rendered by remote.html may leave the engine."""
    if data.get("type") not in ("snapshot", "telemetry", "engine_status"):
        return None
    out = {k: data[k] for k in ("type", "connected", "master", "all_white", "tap_bpm") if k in data}
    for k in ("look", "chaser"):
        if data.get(k):
            out[k] = {"name": data[k]["name"]}
    if data["type"] == "snapshot":
        for k, fields in (("trusses", ("id", "label")), ("fixtures", ("universe",)),
                          ("looks", ("name", "fade_ms")), ("chasers", ("name", "step_count"))):
            out[k] = [{f: item[f] for f in fields if f in item} for item in data.get(k, [])]
        for src, dst in zip(data.get("chasers", []), out["chasers"]):
            if "steps" in src:
                dst["step_count"] = len(src["steps"])
    return out


class RemoteKeyGate:
    """ASGI middleware: other devices on the network need the remote key.

    Only direct loopback clients can administer the app. Paired devices
    receive a cookie for the phone page and a restricted playback socket.
    Both listeners enforce the same origin, command and revocation rules.

    Each short-lived ticket pairs one device. Pairing attempts have their
    own per-peer budget and do not interfere with established sessions.
    """

    FAIL_LIMIT = 20
    FAIL_WINDOW_SEC = 60.0

    def __init__(self, app: Any, get_key: Any, clock: Any = time.monotonic) -> None:
        self.app = app
        self.get_key = get_key
        self.clock = clock
        self.pairings = access.pairings
        self.attempts = {}

    def pairing_allowed(self, peer):
        if len(self.attempts) >= 1024:
            self.attempts = {p: budget for p, budget in self.attempts.items()
                             if self.clock() - budget.at < self.FAIL_WINDOW_SEC}
            if len(self.attempts) >= 1024 and peer not in self.attempts:
                return False
        if peer not in self.attempts:
            self.attempts[peer] = access.Budget(self.FAIL_LIMIT/self.FAIL_WINDOW_SEC,
                                                self.FAIL_LIMIT, self.clock)
        return self.attempts[peer].take()

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        socket = scope["type"] == "websocket"
        write = scope.get("method", "GET") not in ("GET", "HEAD")
        local = is_local_request(scope)
        relay = local and _header(scope, b"x-lc-role") == "phone"
        if (socket or write) and not _same_origin(scope):
            if socket:
                await send({"type": "websocket.close", "code": 4403})
            else:
                await Response("Same origin required", status_code=403)(scope, receive, send)
            return
        if local and not relay:
            await self.app(scope, receive, send)
            return
        key = str(self.get_key() or "")
        given = _query_key(scope)
        cookie_key = _cookie_key(scope)
        secure = scope.get("scheme") in ("https", "wss")
        # Only the local relay speaks on behalf of an authenticated device.
        # Never accept the persistent server key as a browser credential.
        if (secure and not socket and scope.get("method") == "GET" and scope.get("path") == "/remote"
                and given and self.pairing_allowed(scope["client"][0])):
            session = self.pairings.redeem(key, given)
            if session:
                response = Response(status_code=303, headers={"Location": "/remote", "Cache-Control": "no-store",
                                                               "Referrer-Policy": "no-referrer"})
                response.set_cookie(REMOTE_COOKIE, session, max_age=access.SESSION_SECONDS,
                                    secure=True, httponly=True, samesite="strict")
                return await response(scope, receive, send)
        ok = (socket and bool(key) and _same(cookie_key, key)) if relay else (
            secure and self.pairings.valid(key, cookie_key))
        if given or not ok or write or scope.get("path") != ("/ws" if socket else "/remote"):
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 4403})
                return
            response = Response(
                "This Light Controller needs the remote link from Settings > Connection.",
                status_code=403,
                media_type="text/plain",
            )
            await response(scope, receive, send)
            return
        if socket:
            await self._phone_socket(scope, receive, send, key, None if relay else cookie_key)
            return
        await self.app(scope, receive, send)

    async def _phone_socket(self, scope, receive, send, key, session):
        def expired():
            return self.get_key() != key or (session is not None and not self.pairings.valid(key, session))

        scope["phone_key"] = key
        closed = False

        async def revoke():
            nonlocal closed
            if not closed:
                closed = True
                await send({"type": "websocket.close", "code": 4403})

        async def incoming():
            while True:
                event = await receive()
                if event["type"] != "websocket.receive":
                    return event
                if closed or expired():
                    await revoke()
                    return {"type": "websocket.disconnect", "code": 4403}
                if phone_command(event.get("text")):
                    return event

        async def outgoing(event):
            if closed or expired():
                await revoke()
                return
            if event["type"] == "websocket.send":
                if "text" not in event:
                    return
                payload = phone_payload(json.loads(event["text"]))
                if payload is None:
                    return
                event = {**event, "text": json.dumps(payload)}
            await send(event)

        async def watch():
            while not closed:
                await asyncio.sleep(0.25)
                if expired():
                    await revoke()

        watcher = asyncio.create_task(watch())
        try:
            await self.app(scope, incoming, outgoing)
        finally:
            watcher.cancel()


def remote_origin_url(origin: str, key: str) -> str | None:
    """``<origin>/remote?key=<key>`` for a bare http(s) origin, else None."""
    from urllib.parse import urlsplit

    if not key or len(origin) > 300:
        return None
    try:
        parts = urlsplit(origin)
        parts.port  # raises on a bad port
    except ValueError:
        return None
    if (parts.scheme not in ("https",) or not parts.hostname or parts.username
            or parts.password or parts.path not in ("", "/") or parts.query or parts.fragment):
        return None
    return f"{parts.scheme}://{parts.netloc}/remote?key={key}"


def remote_qr_available() -> bool:
    """QR codes need the small pure-Python ``segno`` package (optional)."""
    try:
        import segno  # noqa: F401
    except ImportError:
        return False
    return True


def remote_qr_svg(text: str) -> bytes:
    """A QR code for ``text`` as SVG (black on white, 4-module quiet zone)."""
    import io
    import segno

    buf = io.BytesIO()
    segno.make(text, error="m").save(buf, kind="svg", scale=8, border=4, xmldecl=False,
                                     dark="#000", light="#fff")
    return buf.getvalue()


def qr_response(info, i, origin):
    urls = info["urls"]
    if origin:
        tunnel = remote_origin_url(origin, info["key"])
        urls = [tunnel] if tunnel else []
        i = 0
    if not 0 <= i < len(urls):
        return JSONResponse({"ok": False, "error": "no phone remote URL"}, status_code=404)
    if not info['qr']:
        return JSONResponse({"ok": False, "error": "install segno for QR codes"}, status_code=501)
    return Response(remote_qr_svg(urls[i]), media_type="image/svg+xml",
                    headers={"Cache-Control": "no-store"})
