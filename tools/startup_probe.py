"""Time a hidden Windows dashboard through the first live rig snapshot.

Use --filters for a silent test device that loads the real audio filters.
"""
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]

SILENT_DEVICE = """
import time
from pathlib import Path
from types import SimpleNamespace
import numpy as np

def default_speaker():
    return SimpleNamespace(name="Test loopback")

def get_microphone(**kwargs):
    return SimpleNamespace(isloopback=True, recorder=Recorder)

class Recorder:
    def __init__(self, samplerate, **kwargs):
        self.rate = samplerate
        self.first = True
    def __enter__(self):
        return self
    def __exit__(self, *args):
        pass
    def record(self, numframes):
        if self.first:
            Path("filters-ready").write_text(str(time.monotonic()))
            self.first = False
        time.sleep(numframes/self.rate)
        return np.zeros((numframes,2), dtype=np.float32)
"""


def worker():
    folder = Path.cwd().resolve()
    if folder.parent != ROOT / "build" or not (folder / "probe-only").exists():
        raise RuntimeError("Expected disposable startup directory")
    sys.path.insert(0, str(folder))
    import run
    if run.BASE_DIR != folder:
        raise RuntimeError("Wrong launcher")
    t0 = float(sys.argv[2])
    stats = {}
    def mark(label):
        stats[label] = round(time.monotonic()-t0, 3)

    original_start = run.Child.start
    def launch(child, *args, **kwargs):
        mark(child.name)
        original_start(child, *args, **kwargs)
    run.Child.start = launch
    original_show = run.show_window
    def show(webview, url, stop, ready=None):
        mark("webview")
        create = webview.create_window
        def hidden(*args, **kwargs):
            window = create(*args, hidden=True, **kwargs)
            def check():
                try:
                    if not window.events.loaded.wait(60):
                        return
                    stats["direct"] = window.real_url == url
                    mark("dashboard_loaded" if stats["direct"] else "splash")
                    deadline = time.monotonic()+60
                    while time.monotonic() < deadline:
                        try:
                            if window.evaluate_js("""typeof liveConnected!=='undefined' && liveConnected &&
                               state.fixtures?.length===16 && (!document.getElementById('bootSplash') ||
                               document.getElementById('bootSplash').classList.contains('boot-done'))"""):
                                mark("ready")
                                stats["page_ms"] = window.evaluate_js("""
                                    Object.fromEntries(performance.getEntriesByType("mark")
                                      .filter(m => m.name.startsWith("lc-"))
                                      .map(m => [m.name, Math.round(m.startTime)]))
                                """)
                                if "--filters" in sys.argv:
                                    while time.monotonic() < deadline:
                                        try:
                                            t = float((folder/"filters-ready").read_text())
                                            stats["filters"] = round(t-t0,3)
                                            break
                                        except (OSError, ValueError):
                                            time.sleep(.05)
                                return
                        except Exception:
                            pass
                        time.sleep(.04)
                finally:
                    window.destroy()
            threading.Thread(target=check, daemon=True).start()
            return window
        webview.create_window = hidden
        original_show(webview,url,stop,ready=ready)
    run.show_window = show
    def fail(url, reason):
        raise RuntimeError(reason)
    run.open_default_browser = fail
    run.main(["--window"])
    print("STARTUP", json.dumps(stats),flush=True)
    if 'ready' not in stats:
        raise RuntimeError("No live snapshot")
    if "--filters" in sys.argv and "filters" not in stats:
        raise RuntimeError("Test audio device did not start")


def measure():
    (ROOT/"build").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT/"build",ignore_cleanup_errors=True) as tmp:
        folder = Path(tmp)
        (folder/"probe-only").touch()
        for src in ROOT.glob("*.py"):
            shutil.copy2(src,folder)
        for name in ("config/fixtures","static"):
            shutil.copytree(ROOT/name,folder/name)
        filters = "--filters" in sys.argv
        (folder/"soundcard.py").write_text(SILENT_DEVICE if filters else "raise ImportError('isolated probe')")
        with socket.socket() as a, socket.socket() as b:
            a.bind(("127.0.0.1",0))
            b.bind(("127.0.0.1",0))
            config = {"server":{"port":a.getsockname()[1],"engine_port":b.getsockname()[1],
                                "host":"127.0.0.1","open_browser":False},
                      "audio":{"ml":{"beat_tracker":"off","classifier":"off"}},
                      "output":{"backend":"none","universes":[{"universe":u,"output":{"plugin":"none"},
                                  "input":{"plugin":"none"}} for u in range(1,5)]},
                      "fixtures":[{"id":f"test{i}","mode":"RGB","start_addr":1+3*i} for i in range(16)]}
        (folder/"config/config.json").write_text(json.dumps(config))
        env = {k:v for k,v in os.environ.items() if not k.startswith("LC_")}
        env.update(LC_NO_BROWSER="1",PYTHONUNBUFFERED="1")
        subprocess.run([sys.executable,"-X","utf8",str(Path(__file__).resolve()),"--worker",
                        str(time.monotonic()), *(["--filters"] if filters else [])],cwd=folder,env=env,check=True)


if __name__=="__main__":
    if "--worker" in sys.argv:
        worker()
    else:
        measure()
