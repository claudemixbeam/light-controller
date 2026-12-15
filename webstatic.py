"""Static UI files (dashboard, service worker, vendor scripts).

Shared by ``app.py`` (the DMX engine, which still serves the UI when run on
its own) and ``web.py`` (the separate web server started by ``run.py``).
"""

from __future__ import annotations

from pathlib import Path

from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response

import version

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

VENDOR_FILES = {
    "litegraph.min.js": "text/javascript",
    "litegraph.css": "text/css",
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
    for name in ("index.html", "sw.js"):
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


def vendor_response(name: str) -> Response:
    media_type = VENDOR_FILES.get(name)
    if media_type is None:
        return Response("", status_code=404)
    path = STATIC_DIR / "vendor" / name
    if not path.exists():
        return Response("", status_code=404)
    return FileResponse(path, media_type=media_type)


def dashboard_response() -> Response:
    index = dashboard_index_path()
    if index is not None:
        try:
            html = index.read_text(encoding="utf-8")
        except OSError:
            return JSONResponse({"error": "index.html unavailable"}, status_code=500)
        return HTMLResponse(html.replace("__APP_VERSION__", version.app_version()))
    return JSONResponse({"error": "index.html not found in static/ or root directory"}, status_code=404)
