"""Run the real engine loops in an isolated snapshot, with no device or network I/O.

python tools/overnight_soak.py --hours 10
Write STOP in the printed report directory to finish early. No scheduler required.
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import math
import os
from pathlib import Path
import shutil
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
TIERS = (16, 64, 128, 256, 512)


def timestamp():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def write_status(folder, data):
    tmp = folder / "status.tmp"
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    for retry in range(6):
        try:
            tmp.replace(folder / "status.json")
            return
        except PermissionError:
            if retry == 5:
                raise
            time.sleep(.03)


def prepare(folder):
    snapshot = folder / "source"
    snapshot.mkdir()
    for path in ROOT.glob("*.py"):
        shutil.copy2(path, snapshot / path.name)
    shutil.copy2(__file__, folder / "runner.py")
    shutil.copytree(ROOT / "config/fixtures", snapshot / "config/fixtures")
    config = {"server": {"host": "127.0.0.1", "open_browser": False},
              "audio": {"ml": {"classifier": "off", "beat_tracker": "off"}},
              "lighting": {"audio_enabled": False},
              "output": {"backend": "none", "universes": [
                  {"universe": u, "input": {"plugin": "none"}, "output": {"plugin": "none"}}
                  for u in range(1, 5)]}}
    (snapshot / "config/config.json").write_text(json.dumps(config), encoding="utf-8")
    for key in list(os.environ):
        if key.startswith("LC_"):
            del os.environ[key]
    os.environ.update(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1",
                      LC_NO_BROWSER="1", LC_SHOW_STATE=str(folder / "show-memory.json"))
    sys.modules["soundcard"] = None
    sys.path.insert(0, str(snapshot))
    import app
    if app.CONFIG_DIR.resolve() != snapshot / "config":
        raise RuntimeError("Refusing a non-isolated engine")
    app.direct_output.configure(app.state.config["output"])
    if app.direct_output.active or app.direct_output.has_inputs or app.direct_output.uses_qlc:
        raise RuntimeError("An output or input is enabled")
    return app


class Listener:
    def __init__(self):
        self.packets = 0
        self.payload_bytes = 0
        self.max_gap = 0
        self.last = time.monotonic()

    async def send_text(self, packet):
        if '"telemetry"' in packet:
            now = time.monotonic()
            self.max_gap = max(self.max_gap, now-self.last)
            self.last = now
            self.packets += 1
            self.payload_bytes += len(packet.encode("utf-8"))


def setup_rig(app, n):
    rig = []
    for i in range(n):
        slot = (i//4) % 4
        rig.append({"id": f"fx{i}", "label": f"Test {i}", "universe": 1+i%4,
                    "start_addr": 16*(i//16)+(1, 8, 11, 14)[slot],
                    "mode": "MOVING" if slot == 0 else "RGB", "x": (i%32)/31})
    s = app.state
    s.replace_fixtures(app.normalize_fixtures(rig, s.trusses))
    if len(app.fixture_channel_keys(s.fixtures)) != 4*n:
        raise RuntimeError("Invalid synthetic patch")
    steps = app.chasers.make_steps(s.fixtures[:16], "alternate", [(80, 40, 15), (30, 100, 200)])
    s.chasers = [app.chasers.normalize_chaser({"name":"Cycle", "steps":steps,"sync":"bpm","bpm":120,"fade":65})]
    s.looks = [{"name":"Warm","channels":{3:95, 4:145, 5:80, 6:26},"fade_ms":300}]
    s.timelines = [app.timeline.normalize_show({"name":"Test", "length_ms":8000, "loop":True,
        "tracks":[{"clips":[{"kind":"chaser","ref":"Cycle","start_ms":0,"length_ms":5000},
                             {"kind":"look","ref":"Warm","start_ms":5000,"length_ms":3000,
                              "fade_in_ms":400,"fade_out_ms":400}]}]})]
    s.timeline_name = "Test"


async def exercise(app, folder, seconds, info):
    s = app.state
    s.audio_available = True
    s.set_audio_enabled(True)
    s.dj.configure({"mode":"live"}, set())
    listener = Listener()
    app.ui_hub.clients.add(listener)
    focus = info.get("focus")
    setup_rig(app, focus or TIERS[0])
    app.DISK.start()
    tasks = [asyncio.create_task(fn()) for fn in
             (app.dmx_loop, app.telemetry_loop, app.show_memory_loop, app.ml_scene_loop)]
    app.DMX_TASK = tasks[0]
    await asyncio.sleep(0)  # let the real DMX task initialize its heartbeat and counters
    started = time.monotonic()
    cpu_start = time.process_time()
    last = started
    next_log, next_check = 0., 1.
    phase = None
    next_status = 0.
    info.update(started=timestamp(), expected_end=(dt.datetime.now().astimezone()+dt.timedelta(seconds=seconds)).isoformat(timespec="seconds"),
                status="running", samples=0, gaps=0, blackout_checks=0, tiers={}, max_rss_mb=0,
                max_frame_ms=0, max_scheduler_gap_s=0, pid=os.getpid())
    with (folder / "samples.jsonl").open("a", encoding="utf-8", buffering=1) as log:
        try:
            while True:
                now = time.monotonic()
                elapsed = now-started
                if elapsed >= seconds or (elapsed >= next_check and (folder / "STOP").exists()):
                    info["status"] = "finished" if elapsed >= seconds else "stopped"
                    break
                info["max_scheduler_gap_s"] = max(info["max_scheduler_gap_s"], round(now-last,3))
                if now-last > 3:
                    info["gaps"] += 1
                last = now
                # Exercise every tier early, then hold each for five minutes.
                index = int(elapsed/12) if elapsed < 60 else 5 + int((elapsed-60)/300)
                count = focus or TIERS[index % len(TIERS)]
                if phase != index:
                    if phase is not None:
                        for u in range(1,5):
                            await app.blackout_universe(u)
                        if any(s.channels.values()):
                            raise RuntimeError("Non-zero channel after four blackouts")
                        info["blackout_checks"] += 1
                    setup_rig(app, count)
                    s.set_audio_enabled(True)
                    s.dj.configure({"mode":"live","personality":("Balanced","Subtle","Energetic","Festival")[index%4]},set())
                    s.master = .65 + .05*(index%5)
                    s.beat_wave = ("off","ltr","out")[index%3]
                    s.timeline_player.mode = "edit"
                    s.timeline_player.play(now,8000)
                    phase = index
                    next_log = elapsed+2
                # Numeric features only. No audio is synthesized, recorded or played.
                t = elapsed % 40
                s.audio_hop_at = now
                if t < 34:
                    s.sound_at = now
                s.presence = float(t < 34)
                level = (.22 if t < 8 else .22+(t-8)*.045 if t < 19 else .87 if t < 28 else .09)
                s.bass = min(1., level + .13*math.sin(1.7*t)) * s.presence
                s.mid, s.high = level*s.presence, level*.82*s.presence
                s.beat_clock = (started, .5, .9, .12, "linear", None)
                if elapsed >= next_check:
                    next_check = elapsed+1
                    for task in tasks:
                        if task.done():
                            task.result()
                            raise RuntimeError("Engine task stopped")
                    if app.LOOP_ERRORS:
                        raise RuntimeError(str(app.loop_errors_payload()))
                    if (await app.api_alive()).status_code != 200:
                        raise RuntimeError("DMX liveness failure")
                    if now-listener.last > 3:
                        raise RuntimeError("Telemetry stalled")
                    if any(not 1 <= ch <= 2048 or not 0 <= value <= 255 for ch,value in s.channels.items()):
                        raise RuntimeError("Invalid channel or value")
                if elapsed >= next_log:
                    next_log = elapsed + (2 if focus or elapsed < 60 else 10)
                    stats = s.frame_stats
                    rss = app.production.memory_mb() or 0
                    row = {"at":timestamp(), "seconds":round(elapsed,1), "fixtures":count,
                           "hz":s.loop_hz,"late_total":s.late_frames, "rss_mb":rss,
                           "section":s.dj.section,"channels":len(s.channels), **stats}
                    log.write(json.dumps(row)+"\n")
                    tier = info["tiers"].setdefault(str(count), {"n":0,"hz_sum":0,"min_hz":1000,"peak_ms":0,"p95_max_ms":0})
                    tier["n"] += 1
                    if rss and elapsed >= 60:
                        tier.setdefault("baseline_rss_mb", rss)
                        tier["rss_delta_mb"] = round(rss - tier["baseline_rss_mb"], 2)
                        tier["peak_rss_mb"] = max(rss, tier.get("peak_rss_mb", 0))
                    tier["hz_sum"] = round(tier["hz_sum"]+s.loop_hz,1)
                    tier["mean_hz"] = round(tier["hz_sum"]/tier["n"],2)
                    tier["min_hz"] = min(tier["min_hz"],s.loop_hz)
                    tier["peak_ms"] = max(tier["peak_ms"],stats.get("peak",0))
                    tier["p95_max_ms"] = max(tier["p95_max_ms"],stats.get("p95",0))
                    info["samples"] += 1
                    info["latest"] = row
                    info["max_rss_mb"] = max(info["max_rss_mb"],rss)
                    info["max_frame_ms"] = max(info["max_frame_ms"],tier["peak_ms"])
                if elapsed >= next_status:
                    next_status = elapsed + (2 if focus or elapsed < 60 else 10)
                    info.update(updated=timestamp(), seconds=round(elapsed,2), fixtures=count,
                                late_total=s.late_frames, telemetry=listener.packets,
                                telemetry_bytes=listener.payload_bytes,
                                telemetry_max_gap_s=round(listener.max_gap,3),
                                cpu_seconds=round(time.process_time()-cpu_start,2))
                    write_status(folder,info)
                await asyncio.sleep(.04)
        finally:
            info.update(seconds=round(time.monotonic()-started,2),late_total=getattr(s,"late_frames",0),
                        telemetry=listener.packets, loop_errors=app.loop_errors_payload())
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
            app.DISK.stop()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--hours",type=float,default=10)
    parser.add_argument("--focus", type=int, choices=TIERS, help="Hold this fixture count across all phases")
    parser.add_argument("--steady", action="store_true", help="Use the controller's Windows timing and priority")
    parser.add_argument("--name",default="soak-"+dt.datetime.now().strftime("%Y%m%d-%H%M%S"))
    args = parser.parse_args()
    if not 0 < args.hours <= 12 or not args.name.replace("-","").isalnum():
        parser.error("Use 0 < hours <= 12 and a new alphanumeric or hyphenated name")
    folder = (ROOT/"build"/args.name).resolve()
    if folder.parent != (ROOT/"build").resolve():
        raise RuntimeError("Invalid report directory")
    folder.mkdir(parents=True,exist_ok=False)
    if sys.stdout:
        print(f"Report: {folder}", flush=True)
    info = {"status":"starting","hours":args.hours,"pid":os.getpid(),"updated":timestamp(),"steady":args.steady}
    info["focus"] = args.focus
    write_status(folder,info)
    try:
        with (folder/"engine.log").open("a",encoding="utf-8",buffering=1) as output:
            import contextlib
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                app = prepare(folder)
                if args.steady:
                    app.ask_for_steady_timing()
                asyncio.run(exercise(app,folder,args.hours*3600,info))
    except BaseException:
        info.update(status="failed",error=traceback.format_exc())
        raise
    finally:
        info["updated"] = timestamp()
        write_status(folder,info)


if __name__ == "__main__":
    main()
