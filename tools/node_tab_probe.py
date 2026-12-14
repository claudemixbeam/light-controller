"""Restore the user's graph: remove the two Value nodes my probe added (ids 18, 19),
then push the corrected graph through the app's own WS protocol."""
# Run from the repo root (reads and writes ./config/nodes.json): python tools/node_tab_probe.py
import json
from playwright.sync_api import sync_playwright

URL = "http://127.0.0.1:8000/"
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"

# 1. Build the restored graph (drop the probe-added Value nodes and their links)
with open("config/nodes.json", encoding="utf-8") as f:
    g = json.load(f)
drop = {n["id"] for n in g["nodes"] if n["type"] == "input.value"}
g["nodes"] = [n for n in g["nodes"] if n["id"] not in drop]
g["links"] = [l for l in g["links"] if not (set(l["from"][:1]) & drop or set(l["to"][:1]) & drop)]
print("restored graph:", len(g["nodes"]), "nodes,", len(g["links"]), "links")

graph_json = json.dumps(g)

with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=CHROME, headless=True)
    page = browser.new_page()
    page.goto(URL, wait_until="networkidle", timeout=15000)
    page.wait_for_timeout(1500)
    result = page.evaluate("""(graphJson) => new Promise((resolve) => {
        const msg = { type: 'set_node_graph', graph: JSON.parse(graphJson) };
        const send = (ws) => {
            ws.send(JSON.stringify(msg));
            ws.addEventListener('message', (ev) => {
                const data = JSON.parse(ev.data);
                if (data.type === 'node_graph_result') resolve(data);
            });
            setTimeout(() => resolve({ timeout: true }), 5000);
        };
        const proto = location.protocol === 'https:' ? 'wss' : 'ws';
        const fresh = new WebSocket(`${proto}://${location.host}/ws`);
        fresh.addEventListener('open', () => send(fresh));
    })""", graph_json)
    print("server reply:", result)
    page.wait_for_timeout(1000)
    info = page.evaluate("""() => new Promise((resolve) => {
        const proto = location.protocol === 'https:' ? 'wss' : 'ws';
        const s = new WebSocket(`${proto}://${location.host}/ws`);
        s.addEventListener('message', (ev) => {
            const d = JSON.parse(ev.data);
            if (d.type === 'snapshot') {
                resolve({ nodes: d.nodes.graph.nodes.length, links: d.nodes.graph.links.length });
                s.close();
            }
        });
    })""")
    print("server snapshot now:", info)
    browser.close()

# 2. Fix nodes.json on disk to match (the server saves on set_graph, but be sure)
with open("config/nodes.json", "w", encoding="utf-8", newline="\n") as f:
    json.dump(g, f, indent=2)
    f.write("\n")
print("config/nodes.json restored")
