"""Optional Edge smoke test. Run python -m tests.playwright_show with Playwright installed."""

import json

from playwright.sync_api import sync_playwright

import app
import timeline
import webstatic


def main():
    # Intercept the page and socket so the test never drives a connected rig.
    snapshot = app.get_full_snapshot()
    snapshot["timeline"].update(show=timeline.new_show("Browser test"), shows=["Browser test"])
    snapshot["looks"] = [dict(name="Red", fade_ms=500, count=2)]
    snapshot["fixtures"] = [dict(id="front", label="Front", universe=1, start_addr=1, mode="RGB")]
    errors = []
    sent = []

    def socket(ws):
        ws.on_message(lambda msg: sent.append(json.loads(msg)))
        ws.send(json.dumps(snapshot))

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1366, "height": 768})
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/*", lambda r: r.fulfill(body=webstatic.dashboard_response().body,
                                              content_type="text/html") if r.request.url.endswith("/") else r.abort())
        page.route_web_socket("**/ws", socket)
        page.goto("http://localhost:8189/")
        page.set_default_timeout(4000)
        page.wait_for_function("tl.show?.name === 'Browser test'")
        # Keep the mocked engine alive on slower runs. A reconnect would
        # replay the initial snapshot and discard the local edit history.
        page.evaluate("""setInterval(()=>ws?.onmessage?.({data:JSON.stringify({
          type:"telemetry",loop_hz:45,master:1,channels:{},look:lookStatus
        })}),500)""")
        page.evaluate("activateTab('timeline')")
        page.evaluate("showTelemetry({master:1,loop_hz:45,late_frames:0,qlc_connected:true})")
        page.evaluate("showOpen('program')")
        assert page.evaluate("document.activeElement.id") == "showTitle"
        page.get_by_text("Add cue", exact=True).click()
        assert page.evaluate("tl.show.cues.length") == 1
        page.get_by_label("Quick selection").select_option("mode:RGB")
        assert page.locator("#showFixtures input").first.is_checked()
        page.locator("#showName").fill("Front")
        page.get_by_text("Save group", exact=True).click()
        assert page.evaluate("tl.show.groups.length") == 1
        page.get_by_label("Fade", exact=True).fill("1.5")
        page.get_by_label("Fade", exact=True).press("Tab")
        assert page.evaluate("tl.show.cues[0].fade_ms") == 1500
        page.keyboard.press("Escape")
        page.keyboard.press("Control+k")
        assert page.locator("#showQuery").is_visible()
        page.keyboard.press("Escape")
        for name in ("program", "sync", "perform", "check", "search"):
            page.evaluate("name => showOpen(name)", name)
            assert page.locator("#showBody").is_visible()
            page.keyboard.press("Escape")
        page.evaluate("showOpen('perform')")
        page.get_by_text("Arrange pads", exact=True).click()
        page.get_by_text("Move section to top", exact=True).last.click()
        page.keyboard.press("Escape")
        page.evaluate("tlCommit(s=>s.markers.push({ms:8000,name:'Verse'}))")
        assert page.locator("#tlRuler .show-marker").inner_text() == "Verse"
        page.evaluate("activateTab('scenes');document.activeElement.blur()")
        page.keyboard.press("Control+z")
        assert page.evaluate("activeTab==='timeline' && !tl.show.markers.length")
        page.keyboard.press("Control+Shift+z")
        assert page.evaluate("tl.show.markers.length===1")
        page.evaluate("""()=>{
          const track=tl.show.tracks[0];
          tlPlace(tlNewClip(tlSources()[0]),track.id,0);
          tlPlace(tlNewClip(tlSources()[0]),track.id,9000);
          tlSelect(tl.show.tracks[0].clips.map(c=>c.id));
          tlLink(true);
          tlSaveTemplate("Two reds");
          tlUseTemplate(0,20000);
        }""")
        assert page.evaluate("""tl.show.tracks[0].clips.length===4 &&
          new Set(tl.show.tracks[0].clips.map(c=>c.group)).size===2""")
        page.evaluate("tlZoomSelection(); tlLink(false); tlSelect([tl.clip]); tlCurveEditor()")
        page.locator("#curveAt").fill("20")
        page.locator("#curveValue").fill("55")
        page.locator("#curveAdd").click()
        page.locator("#curveReverse").click()
        page.locator("#curveInvert").click()
        assert "80% · 200" in page.locator("#curvePoints").inner_text()
        page.locator("#curveCancel").click()
        page.evaluate("""showOpen('perform');
          looksOnTelemetry({name:'Red',cue:0, rev:tl.rev, fading:true, follow_ms:1200});
          showCueState(lookStatus)""")
        assert page.locator("#cuePause").is_enabled()
        assert "1.2 s" in page.locator("#cueTimer").inner_text()
        page.locator("#cuePause").click()
        page.wait_for_timeout(100)
        assert any(m["type"] == "cue_pause" and m["paused"] and m["cue"] == 0 for m in sent)
        page.evaluate("looksOnTelemetry({...lookStatus,paused:true}); showCueState(lookStatus)")
        assert page.locator("#cuePause").inner_text() == "Resume cue"
        page.keyboard.press("Escape")
        for width, height in [(1366, 768), (1024, 680), (390, 800)]:
            page.set_viewport_size({"width": width, "height": height})
            assert page.evaluate("document.body.scrollWidth <= innerWidth && showEl('tlScroll').clientHeight > 100")
            page.evaluate("showOpen('perform')")
            assert page.evaluate("showEl('showDialog').clientWidth >= showEl('showDialog').scrollWidth")
            page.keyboard.press("Escape")
        assert not any(m["type"] == "blackout" for m in sent)
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
