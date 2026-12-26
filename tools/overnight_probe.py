"""Exercise a disposable controller and private, headless Chromium instance on Windows."""
from pathlib import Path
import argparse
import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.request

ROOT = Path(__file__).resolve().parents[1]


def worker():
    # Only this child can be stalled by the parent. Never connect a hardware route.
    if not Path.cwd().resolve().is_relative_to((ROOT / "build").resolve()):
        raise RuntimeError("The test worker needs its own snapshot")
    sys.modules["soundcard"] = None
    sys.path.insert(0, str(Path.cwd()))
    import app
    if app.CONFIG_DIR != Path.cwd() / "config":
        raise RuntimeError("Refusing to start outside the isolated workspace")
    app.direct_output.configure(app.state.config["output"])
    if app.direct_output.uses_qlc or app.direct_output.active or app.direct_output.has_inputs:
        raise RuntimeError("Expected offline output")
    original = app.dmx_loop

    async def inject():
        while not Path("freeze").exists():
            await asyncio.sleep(.1)
        time.sleep(30)

    async def test_loop():
        task = asyncio.create_task(inject())
        try:
            await original()
        finally:
            task.cancel()

    app.dmx_loop = test_loop
    sys.argv = ["app.py", "--engine", "--port", sys.argv[-1]]
    app.main()


def wait_for(func, seconds=40):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            value = func()
            if value:
                return value
        except (OSError, ValueError):
            pass
        time.sleep(.2)
    raise TimeoutError(str(func))


def get(url):
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=3) as response:
        return json.load(response)


def browser_check(base, folder):
    from websockets.sync.client import connect
    chrome = next(p for p in [Path(os.environ["ProgramFiles"])/"Google/Chrome/Application/chrome.exe",
                              Path(os.environ["ProgramFiles(x86)"])/"Microsoft/Edge/Application/msedge.exe"] if p.exists())
    profile = folder/"profile"
    proc = subprocess.Popen([str(chrome),"--headless=new","--disable-background-networking",
        "--no-first-run","--no-default-browser-check","--disable-sync","--disable-extensions",
        "--disable-component-update","--mute-audio","--window-size=1280,800","--remote-debugging-port=0",
        "--user-data-dir="+str(profile),base+"/"], creationflags=subprocess.CREATE_NO_WINDOW,
        stdout=subprocess.DEVNULL,stderr=(folder.parent/"browser.log").open("wb"))
    try:
        port = wait_for(lambda:(profile/"DevToolsActivePort").read_text().splitlines()[0],20)
        tabs = get("http://127.0.0.1:"+port+"/json/list")
        target = next(t for t in tabs if t["type"]=="page")
        with connect(target["webSocketDebuggerUrl"],proxy=None,max_size=8000000) as dev:
            counter = 0
            def call(method, **args):
                nonlocal counter
                counter += 1
                dev.send(json.dumps(dict(method=method,id=counter,params=args)))
                while True:
                    msg = json.loads(dev.recv(timeout=25))
                    if msg.get("id")==counter:
                        if "error" in msg or "exceptionDetails" in msg.get("result",{}):
                            raise RuntimeError(str(msg)[:700])
                        return msg["result"]

            def js(expression):
                return call("Runtime.evaluate",expression=expression,returnByValue=True)["result"].get("value")

            wait_for(lambda: js("typeof liveConnected!=='undefined' && liveConnected && !!state.fixtures?.length"))
            def timings():
                return js("""(()=>{const nav=performance.getEntriesByType('navigation')[0];
                  const mark=performance.getEntriesByName('lc-interactive')[0];
                  return mark && typeof liveConnected!=='undefined' && liveConnected && state.fixtures?.length
                    ? {type:nav.type,transfer:nav.transferSize,response_ms:Math.round(nav.responseEnd),
                       interactive_ms:Math.round(mark.startTime)} : null})()""")
            cold = wait_for(timings)
            call("Page.reload", ignoreCache=False)
            def reloaded():
                value = timings()
                return value if value and value["type"] == "reload" else None
            warm = wait_for(reloaded)
            js("""window.idlePackets=0;window.idleBytes=0;
              window.countPacket=e=>{idlePackets++;idleBytes+=e.data.length};
              ws.addEventListener('message',countPacket);
              window.writes={};window.observer=new MutationObserver(rows=>{
              for(const row of rows){const id=row.target.id||row.target.nodeName;
              writes[id]=(writes[id]||0)+1}});
              observer.observe(document.body,{attributes:true,childList:true,subtree:true});void 0""")
            time.sleep(5)
            writes=js("observer.disconnect();writes")
            idle=js("ws.removeEventListener('message',countPacket);[idlePackets,idleBytes]")
            js("activateTab('stage');setPreviewTarget(30,false);setStage3d(true);stage3dSetReal(false);void 0")
            wait_for(lambda: js("!!stage3d.renderer || !!stage3d.failed"))
            data = {"fixtures":js("state.fixtures.length"),"error":js("stage3d.failed")}
            data["startup"] = [cold, warm]
            data["idle_writes_5s"]=writes
            data["idle_packets_5s"],data["idle_chars_5s"]=idle
            if not data["error"]:
                data["renderer"] = js("(()=>{const gl=stage3d.renderer.getContext(),e=gl.getExtension('WEBGL_debug_renderer_info');return gl.getParameter(e?e.UNMASKED_RENDERER_WEBGL:gl.RENDERER)})()")
                js("window.drawCount=0;window.originalDraw=stage3dRender;stage3dRender=(...args)=>{window.drawCount++;return window.originalDraw(...args)};void 0")
                for mode in ["standard","realistic"]:
                    js("stage3dSetReal("+str(mode=="realistic").lower()+");sendMsg({type:'all_white',on:true});window.probeTimer=setInterval(()=>requestStageDraw(),33);void 0")
                    time.sleep(7)
                    before=js("[performance.now(),window.drawCount]")
                    version=js("stage3d.shared.tex.version")
                    readings=[]
                    for _ in range(12):
                        time.sleep(1)
                        sample=js("({point:[performance.now(),window.drawCount],displayFps:stageAchievedFps,drawMs:stageDrawMs,scale:stage3d.renderScale,compiling:!!stage3d.compiling,error:stage3d.failed})")
                        after=sample.pop("point")
                        sample["fps"]=round(1000*(after[1]-before[1])/(after[0]-before[0]),2)
                        readings.append(sample)
                        before=after
                    data[mode]=readings
                    data[mode+"_texture_updates"]=js("stage3d.shared.tex.version")-version
                    js("clearInterval(window.probeTimer);void 0")
                js("setStage3d(false);activateTab('timeline');openLab('rehearse');void 0")
                time.sleep(1)
                data["rehearsal_cards"]=js("document.querySelectorAll('#labFixtures article').length")
            dev.send(json.dumps({"id":counter+1,"method":"Browser.close"}))
            return data
    finally:
        try:
            proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            proc.terminate()
            proc.wait(timeout=10)


def main():
    from websockets.sync.client import connect
    parser = argparse.ArgumentParser()
    parser.add_argument("name")
    parser.add_argument("--no-browser",action="store_true")
    args = parser.parse_args()
    if not args.name.replace("-","").isalnum():
        parser.error("Expected a new report name")
    report = ROOT/"build"/args.name
    report.mkdir(parents=True,exist_ok=False)
    results = {}
    with tempfile.TemporaryDirectory(dir=report,ignore_cleanup_errors=True) as tmp:
        folder=Path(tmp)
        for path in ROOT.glob("*.py"):
            shutil.copy2(path,folder/path.name)
        for directory in ["static","config/fixtures"]:
            shutil.copytree(ROOT/directory,folder/directory)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            port=sock.getsockname()[1]
        base=f"http://127.0.0.1:{port}"
        config={"server":{"host":"127.0.0.1","engine_port":port,"open_browser":False},
                "output":{"backend":"none","universes":[{"universe":u,"output":{"plugin":"none"},
                         "input":{"plugin":"none"}} for u in range(1,5)]},
                "lighting":{"audio_enabled":False},"audio":{"ml":{"classifier":"off","beat_tracker":"off"}},
                "fixtures":[{"id":f"test{i}","mode":"MOVING" if i%2 else "DRGBW","start_addr":1+7*i,
                             "x":.1+(i%8)*.11,"y":.1+(i//8)*.25} for i in range(16)]}
        (folder/"config/config.json").write_text(json.dumps(config))
        sys.path.insert(0,str(folder))
        import run
        assert run.BASE_DIR == folder
        child=run.Child("isolated probe",[str(Path(__file__).resolve()),"--worker",str(port)])
        child.env.update(LC_NO_BROWSER="1",LC_SHOW_STATE=str(folder/"memory.json"),
                         OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="1")
        watchdog=run.Watchdog(child)
        try:
            def ready():
                if child.proc.poll() is not None:
                    raise RuntimeError("Disposable engine exited")
                return get(base+"/api/alive")["ok"]
            child.start()
            wait_for(ready)
            watchdog.tick(time.monotonic())
            with connect(base.replace("http:","ws:")+"/ws", origin=base,proxy=None,max_size=None) as ws:
                snapshot=json.loads(ws.recv(timeout=5))
                assert snapshot["type"]=="snapshot" and snapshot["output_backend"]=="none"
                ws.send(json.dumps({"type":"set_master","level":.37}))
                ws.send(json.dumps({"type":"blackout","universe":1}))
                # Do not hold the state file open during the Windows atomic replace.
                for _ in range(90):
                    if json.loads(ws.recv(timeout=5)).get("audio_paused_by_blackout"):
                        break
                def saved():
                    data=json.loads((folder/"memory.json").read_text())
                    return data["blackout"] and abs(data["master"]-.37)<.001
                wait_for(saved,6)
            start=time.monotonic()
            (folder/"freeze").touch()
            while child.proc.poll() is None and time.monotonic()-start < 14:
                time.sleep(run.WATCH_SEC)
                watchdog.tick(time.monotonic())
            if child.proc.poll() is None:
                raise RuntimeError("Watchdog missed the stall")
            results["watchdog_seconds"]=round(time.monotonic()-start,2)
            (folder/"freeze").unlink()
            child.check(time.monotonic())
            wait_for(lambda: child.check(time.monotonic()) or child.proc is not None)
            wait_for(ready)
            snapshot = get(base+"/api/state")
            results.update(recovery_seconds=round(time.monotonic()-start,2),starts=child.starts,
                           blackout=snapshot["audio_paused_by_blackout"],master=snapshot["master"],
                           restored=snapshot["restored"])
            assert results["blackout"] and results["master"]==.37 and child.starts==2
            if not args.no_browser:
                results["graphics"]=browser_check(base,folder)
        except Exception:
            results["error"]=traceback.format_exc()
            raise
        finally:
            child.stop()
            (report/"probe.json").write_text(json.dumps(results,indent=2),encoding="utf-8")


if __name__=="__main__":
    if "--worker" in sys.argv:
        worker()
    else:
        main()
