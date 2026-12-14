"""Diagnose the broken Node tab: load the page, switch to the Node tab, dump console errors."""
import sys
from playwright.sync_api import sync_playwright

URL = "http://127.0.0.1:8000/"
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"

errors, pageerrors = [], []

with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=CHROME, headless=True)
    page = browser.new_page(viewport={"width": 1280, "height": 800})
    page.on("console", lambda m: errors.append(f"[{m.type}] {m.text}") if m.type in ("error", "warning") else None)
    page.on("pageerror", lambda e: pageerrors.append(str(e)))
    page.goto(URL, wait_until="networkidle", timeout=15000)
    page.wait_for_timeout(1500)

    info = page.evaluate("""() => {
        const tabs = [...document.querySelectorAll('[data-tab], .tab, button')].map(b => (b.dataset.tab || b.textContent.trim())).filter(t => t && t.length < 30);
        return {
            hasLiteGraph: !!window.LiteGraph,
            catalogShown: document.getElementById('nodeGraphInfo')?.textContent,
            tabs: [...new Set(tabs)].slice(0, 25),
        };
    }""")
    print("before tab switch:", info)

    # find and click the Node tab
    clicked = page.evaluate("""() => {
        const btn = [...document.querySelectorAll('button, [role=tab], [data-tab]')].find(b =>
            (b.dataset.tab === 'node') || b.textContent.trim().toLowerCase() === 'node');
        if (btn) { btn.click(); return btn.textContent.trim() || btn.dataset.tab; }
        return null;
    }""")
    print("clicked tab:", clicked)
    page.wait_for_timeout(2500)

    state = page.evaluate("""() => ({
        info: document.getElementById('nodeGraphInfo')?.textContent,
        hasEditor: !!document.querySelector('.node-canvas-wrap'),
        canvasVisible: (() => { const c = document.getElementById('nodeCanvas'); if (!c) return 'missing'; const r = c.getBoundingClientRect(); return `${r.width}x${r.height}`; })(),
        banner: (() => { const b = document.querySelector('.node-banner'); return b && !b.hidden ? b.textContent.trim().slice(0, 200) : null; })(),
        errorBox: (() => { const e = document.getElementById('nodeError') || document.querySelector('.node-toast'); return e && !e.hidden ? e.textContent.trim().slice(0, 300) : null; })(),
    })""")
    print("after tab switch:", state)
    browser.close()

print("\n--- console errors/warnings ---")
for e in errors[:40]:
    print(e)
print("--- page exceptions ---")
for e in pageerrors[:20]:
    print(e)
