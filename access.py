"""In-memory phone pairing and bounded ASGI requests for both listeners."""
import json
import os
import secrets
import time

from fastapi.responses import Response

MAX_BODY = 4 * 1024 * 1024
MAX_WS = MAX_BODY + 65536
PAIR_SECONDS = 120
SESSION_SECONDS = 8 * 3600


def tls_options():
    cert, key = os.getenv("LC_TLS_CERT"), os.getenv("LC_TLS_KEY")
    if not cert and not key:
        return {}
    if not cert or not key:
        raise ValueError("Set both LC_TLS_CERT and LC_TLS_KEY")
    return {"ssl_certfile": cert, "ssl_keyfile": key}


class Pairings:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.secret = ""
        self.ticket = ""
        self.deadline = 0
        self.sessions = {}

    def sync(self, secret):
        if secret != self.secret:
            self.secret = secret
            self.ticket = ""
            self.sessions.clear()

    def issue(self, secret):
        self.sync(secret)
        if not secret:
            return ""
        if not self.ticket or self.clock() >= self.deadline:
            self.ticket = secrets.token_urlsafe(24)
            self.deadline = self.clock() + PAIR_SECONDS
        return self.ticket

    def redeem(self, secret, ticket):
        self.sync(secret)
        now = self.clock()
        if not self.ticket or now >= self.deadline or not secrets.compare_digest(
                self.ticket.encode(), ticket.encode()):
            return None
        self.sessions = {k: end for k, end in self.sessions.items() if end > now}
        if len(self.sessions) >= 64:
            return None
        self.ticket = ""
        session = secrets.token_urlsafe(32)
        self.sessions[session] = now + SESSION_SECONDS
        return session

    def valid(self, secret, session):
        self.sync(secret)
        return bool(secret and session and self.sessions.get(session, 0) > self.clock())


pairings = Pairings()


class Budget:
    def __init__(self, rate, burst, clock=time.monotonic):
        self.clock, self.rate, self.burst = clock, rate, burst
        self.at, self.tokens = clock(), burst

    def take(self, cost=1):
        now = self.clock()
        self.tokens = min(self.burst, self.tokens + (now - self.at) * self.rate)
        self.at = now
        if self.tokens < cost:
            return False
        self.tokens -= cost
        return True


class Limits:
    """Apply before HTTP parsing and before handing socket commands to the engine."""
    def __init__(self, app):
        self.app = app
        self.clients = {}
        self.connections = {}

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        peer = (scope.get("client") or ("local",))[0]
        if len(self.clients) >= 1024:
            self.clients = {p: b for p, b in self.clients.items() if b.at > time.monotonic()-60}
            if len(self.clients) >= 1024 and peer not in self.clients:
                peer = "overflow"
        if peer not in self.clients:
            self.clients[peer] = Budget(30, 90)
        budget = self.clients[peer]
        if scope["type"] == "websocket":
            if not budget.take() or self.connections.get(peer, 0) >= 32:
                return await send({"type": "websocket.close", "code": 4429})
            self.connections[peer] = self.connections.get(peer, 0) + 1
            try:
                return await self.socket(scope, receive, send)
            finally:
                self.connections[peer] -= 1
                if not self.connections[peer]:
                    del self.connections[peer]
        method = scope.get("method")
        if method not in ("GET", "HEAD"):
            if not budget.take():
                return await Response(status_code=429)(scope, receive, send)
            body = bytearray()
            while True:
                event = await receive()
                if event["type"] == "http.disconnect":
                    return
                part = event.get("body", b"")
                if len(body)+len(part) > MAX_BODY:
                    return await Response(status_code=413)(scope, receive, send)
                body.extend(part)
                if not event.get("more_body"):
                    break
            original = receive
            sent = False

            async def receive():
                nonlocal sent
                if sent:
                    return await original()
                sent = True
                return {"type": "http.request", "body": bytes(body)}

        async def headers(event):
            if event["type"] == "http.response.start":
                # The desktop-only LiteGraph bundle creates node wrappers with
                # Function(). No other page needs dynamic script evaluation.
                dynamic = " 'unsafe-eval'" if scope["path"] == "/" and event["status"] == 200 else ""
                policy = ("default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
                          f"script-src 'self' 'unsafe-inline'{dynamic}; style-src 'self' 'unsafe-inline'; "
                          "img-src 'self' data: blob:; media-src 'self' blob:; worker-src 'self' blob:; "
                          "connect-src 'self' blob:")
                extra = [(b"content-security-policy", policy.encode()), (b"x-content-type-options", b"nosniff"),
                         (b"referrer-policy", b"no-referrer"), (b"x-frame-options", b"DENY")]
                event = dict(event, headers=[h for h in event.get("headers", []) if h[0] not in dict(extra)] + extra)
            await send(event)
        await self.app(scope, receive, headers)

    async def socket(self, scope, receive, send):
        commands = Budget(150, 250)
        volume = Budget(4*MAX_WS, 8*MAX_WS)
        emergency = Budget(10, 16)

        async def bounded():
            while True:
                event = await receive()
                if event["type"] != "websocket.receive":
                    return event
                text = event.get("text")
                size = len(text.encode()) if isinstance(text, str) else MAX_WS + 1
                if size > MAX_WS:
                    await send({"type": "websocket.close", "code": 1009})
                    return {"type": "websocket.disconnect", "code": 1009}
                if len(text) <= 256:
                    try:
                        data = json.loads(text)
                    except (ValueError, RecursionError):
                        data = None
                    if isinstance(data, dict) and data.get("type") == "blackout" and emergency.take():
                        return event
                if commands.take() and volume.take(size):
                    return event
                # Never silently acknowledge an edit that wasn't delivered.
                await send({"type": "websocket.close", "code": 4429})
                return {"type": "websocket.disconnect", "code": 4429}

        await self.app(scope, bounded, send)
