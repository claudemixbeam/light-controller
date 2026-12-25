"""Read-only loopback dashboard for one isolated soak report."""
import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import time

HERE = Path(__file__).resolve().parent
BUILD = HERE.parent / "build"
FINAL = {"stopped", "finished", "failed"}


def snapshot(folder):
    data = json.loads((folder / "status.json").read_bytes())
    # Keep file paths, tracebacks and process details out of the web API.
    return {key: data[key] for key in (
        "status", "hours", "updated", "expected_end", "seconds", "fixtures",
        "samples", "late_total", "gaps", "blackout_checks", "latest", "max_rss_mb",
        "telemetry", "tiers", "focus") if key in data}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
            return self.send_error(403)
        if self.path == "/":
            body = (HERE / "soak_monitor.html").read_bytes()
            mime = "text/html"
        elif self.path == "/status":
            try:
                body = json.dumps(snapshot(self.server.folder)).encode()
            except (OSError, ValueError):
                return self.send_error(503)
            mime = "application/json"
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'none'; connect-src 'self'; "
                         "style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)


def serve(folder, port):
    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        server.folder = folder
        server.timeout = 1
        # Shut down even if the runner crashes or its report disappears.
        deadline = time.monotonic() + snapshot(folder)["hours"] * 3600 + 1800
        while time.monotonic() < deadline:
            server.handle_request()
            try:
                if snapshot(folder)["status"] in FINAL:
                    deadline = min(deadline, time.monotonic() + 1800)
            except (OSError, ValueError):
                pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("name")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    folder = (BUILD / args.name).resolve()
    if folder.parent != BUILD.resolve() or not args.name.replace("-", "").isalnum():
        parser.error("Expected a run name in build/")
    serve(folder, args.port)
