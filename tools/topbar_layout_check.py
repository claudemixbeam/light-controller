#!/usr/bin/env python3
"""Top bar layout checker (Playwright). Run from the repo root:

    python tools/topbar_layout_check.py            # checks static/index.html
    python tools/topbar_layout_check.py --css "/* extra css to try */"   # experiment without editing

It serves ./static on a local port, opens the page at many widths, and for each
width checks four states: normal, "Paused by blackout" hint visible, White lit,
and both. A state FAILS when:
  - the top bar is taller than one row (height > 52 px),
  - any control sits on a different row than the others,
  - the bar needs horizontal scrolling (scrollWidth > clientWidth) at width >= 360,
  - a required control is clipped by the bar edges (width >= 360),
  - a required control is shorter than 24 px.
Exit code 1 if anything fails. The page is offline (no websocket server), which
is the same state as the user's screenshot.

If no White button exists yet (older checkout) a stand-in button is injected so
the check still means something; the report says so.
"""
from __future__ import annotations

import argparse
import functools
import http.server
import socketserver
import sys
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

WIDTHS = [320, 360, 414, 480, 540, 640, 720, 764, 820, 900, 1024, 1280, 1440]
HEIGHT = 800

JS = r"""
([hint, whiteOn]) => {
  const h = document.getElementById('topHeader');
  const hintEl = document.getElementById('audioPauseHint');
  if (hintEl) hintEl.hidden = !hint;

  // Find the White button (by text), or inject a stand-in.
  let white = [...h.querySelectorAll('button')].find(b => /^\s*(all\s+)?white\s*$/i.test(b.textContent || ''));
  let injected = false;
  if (!white) {
    white = document.createElement('button');
    white.textContent = 'White';
    white.style.cssText = 'min-height:28px;padding:3px 8px;font-size:11px;border-radius:5px';
    h.appendChild(white);
    injected = true;
  }
  white.setAttribute('aria-pressed', whiteOn ? 'true' : 'false');
  if (whiteOn) white.classList.add('is-active', 'is-on', 'active');
  else white.classList.remove('is-active', 'is-on', 'active');

  const need = {
    U1: document.getElementById('btnUniv1'),
    U2: document.getElementById('btnUniv2'),
    Audio: document.getElementById('btnAudioToggle'),
    White: white,
  };
  [...h.querySelectorAll('.top-blackout button')].forEach((b, i) => { need['Blackout' + i] = b; });

  const hr = h.getBoundingClientRect();
  const rows = [];
  const problems = [];
  for (const [name, el] of Object.entries(need)) {
    if (!el) { problems.push('missing ' + name); continue; }
    const r = el.getBoundingClientRect();
    rows.push(r.top + r.height / 2);
    if (r.width === 0 || r.height === 0 || getComputedStyle(el).display === 'none') problems.push('hidden ' + name);
    if (r.left < hr.left - 0.5 || r.right > hr.right + 0.5) problems.push('clipped ' + name);
    const minH = 24;
    if (r.height < minH - 0.5) problems.push(`small ${name} (${Math.round(r.height)}px)`);
  }
  const spread = Math.max(...rows) - Math.min(...rows);
  return {
    height: Math.round(hr.height),
    sw: h.scrollWidth,
    cw: h.clientWidth,
    spread: Math.round(spread),
    problems,
    injected,
  };
}
"""


def serve(directory: Path, port: int):
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a, **k):  # keep the report readable
            pass

    handler = functools.partial(Quiet, directory=str(directory))
    socketserver.TCPServer.allow_reuse_address = True
    httpd = socketserver.TCPServer(("127.0.0.1", port), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--static", default="static")
    ap.add_argument("--port", type=int, default=0, help="0 = pick a free port")
    ap.add_argument("--css", default="", help="extra CSS injected for experiments")
    ap.add_argument("--chrome", default="", help="path to a Chrome/Chromium executable (optional)")
    ap.add_argument("--min-scroll-width", type=int, default=360,
                    help="widths below this may scroll horizontally")
    args = ap.parse_args()

    static = Path(args.static).resolve()
    if not (static / "index.html").exists():
        print(f"no index.html in {static}", file=sys.stderr)
        return 2
    httpd = serve(static, args.port)
    port = httpd.server_address[1]
    failures = 0
    injected_any = False
    try:
        with sync_playwright() as p:
            kw = {"executable_path": args.chrome} if args.chrome else {}
            browser = p.chromium.launch(args=["--no-sandbox"], **kw)
            print(f"{'width':>5}  state            height  scroll    result")
            for w in WIDTHS:
                page = browser.new_page(viewport={"width": w, "height": HEIGHT})
                page.goto(f"http://127.0.0.1:{port}/index.html")
                page.wait_for_timeout(400)
                if args.css:
                    page.add_style_tag(content=args.css)
                for label, state in (("normal", (False, False)), ("hint", (True, False)),
                                     ("white", (False, True)), ("hint+white", (True, True))):
                    r = page.evaluate(JS, list(state))
                    injected_any = injected_any or r["injected"]
                    bad = list(r["problems"])
                    if r["height"] > 52:
                        bad.append(f"taller than one row ({r['height']}px)")
                    if r["spread"] > 12:
                        bad.append(f"controls on different rows (spread {r['spread']}px)")
                    if w >= args.min_scroll_width and r["sw"] > r["cw"] + 1:
                        bad.append(f"needs scrolling ({r['sw']}>{r['cw']})")
                    if w < args.min_scroll_width:
                        bad = [b for b in bad if not b.startswith(("clipped", "needs scrolling"))]
                    status = "ok" if not bad else "FAIL: " + "; ".join(bad)
                    if bad:
                        failures += 1
                    print(f"{w:>5}  {label:<15} {r['height']:>6}  {r['sw']:>4}/{r['cw']:<4}  {status}")
                page.close()
            browser.close()
    finally:
        httpd.shutdown()
    if injected_any:
        print("\nnote: no White button found in index.html; a stand-in button was injected.")
    print(f"\n{failures} failing state(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
