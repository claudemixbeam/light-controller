"""Optional Edge checks for startup and reconnects. Run python -m tests.playwright_startup."""
import json
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

import app
import webstatic


def main():
    snapshot = json.dumps(app.get_full_snapshot())
    errors, sockets, requests = [], [], []

    def socket(ws):
        sockets.append(ws)
        ws.on_message(lambda _: None)
        ws.send(snapshot)

    def serve(route):
        path = urlsplit(route.request.url).path
        if path == "/":
            return route.fulfill(body=webstatic.dashboard_response().body, content_type="text/html")
        name = path.split("/")[-1]
        if path.startswith("/vendor/"):
            response = webstatic.vendor_response(name)
        elif path.startswith("/ui/"):
            response = webstatic.ui_response(name)
        else:
            return route.abort()
        requests.append(name.split("~")[-1])
        route.fulfill(path=response.path, content_type=response.media_type)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(service_workers="block")
        page.set_default_timeout(6000)
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.route("**/*", serve)
        page.route_web_socket("**/ws", socket)
        page.goto("http://localhost:8189/#stage")
        page.wait_for_function("liveConnected && tl.show && performance.getEntriesByName('lc-interactive').length")
        assert len(sockets) == 1
        assert not any("litegraph" in name for name in requests)
        assert page.evaluate("!eqUi.canvas && !nodeUi.editor && workspaceInit.has('timeline')")
        marks = page.evaluate("performance.getEntriesByType('mark').map(m=>m.name)")
        assert marks.index("lc-connect") < marks.index("lc-controls") < marks.index("lc-interactive")
        print("Dashboard marks (ms)", page.evaluate("""Object.fromEntries(performance.getEntriesByType('mark')
              .filter(m=>m.name.startsWith('lc-')).map(m=>[m.name, Math.round(m.startTime)]))"""))
        page.evaluate("activateTab('settings')")
        packet = {"type":"telemetry", "channels":{}, "loop_hz":44, "skipped":6,
                  "health":{"cpu":3.2, "memory":88, "frame":{"budget":22, "p95":1.5, "late":0}}}
        sockets[0].send(json.dumps(packet))
        page.wait_for_function("settingsPerf.textContent.includes('3.2%')")
        page.evaluate("window.cpuCell=settingsPerf.querySelector('dd')")
        packet["health"]["cpu"] = 4.1
        sockets[0].send(json.dumps(packet))
        page.wait_for_function("cpuCell.textContent==='4.1%'")
        assert page.evaluate("cpuCell.isConnected && settingsPerf.textContent.includes('1.5 ms')")
        for tab in ("audio", "io", "settings", "timeline", "scenes", "desk", "aim", "stage", "node"):
            page.evaluate("name => activateTab(name)", tab)
        page.wait_for_function("nodeUi.editor && nodeUi.loadedRev !== null")
        page.evaluate("activateTab('stage'); activateTab('node')")
        assert requests.count("litegraph.min.js") == requests.count("litegraph.css") == 1
        page.evaluate("activateTab('settings')")
        page.evaluate("ws.close()")
        page.wait_for_function("!liveConnected")
        assert page.evaluate("settingsPerf.textContent.includes('Offline') && !settingsPerf.textContent.includes('4.1%')")
        page.wait_for_function("liveConnected && tl.rev >= 0")
        assert len(sockets) == 2
        page.evaluate("activateTab('node')")
        page.reload()
        page.wait_for_function("activeTab === 'node' && nodeUi.editor && nodeUi.loadedRev !== null")
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
