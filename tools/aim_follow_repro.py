#!/usr/bin/env python3
"""Aim follow repro harness (server side, in-process, deterministic clock).

Run from the repo root:   python tools/aim_follow_repro.py
It replays the body of dmx_loop() (engine -> AimLayer -> manual -> held ->
qlc.set_channels) with a fake QLC+ socket and a fake clock, then compares
where the TARGET is with where the bytes that were really SENT would point
the heads (forward_floor_point).  It changes nothing in the repo.

Output columns: err = distance in metres between the target and where the
sent bytes point; "UI lie" = how far state.channels (what the Aim canvas and
Stage telemetry show) differs from what was really sent.
"""
from __future__ import annotations

import asyncio
import json
import math
import sys
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # repo root (this file lives in tools/)
sys.path.insert(0, str(ROOT))

try:
    import soundcard  # noqa: F401
except Exception:  # Linux sandbox without audio: stub it, app never records here
    sys.modules["soundcard"] = types.SimpleNamespace(
        default_speaker=lambda: None, all_microphones=lambda *a, **k: []
    )

import aim  # noqa: E402
import app  # noqa: E402

DT = 0.022  # DMX_FRAME_SEC
clock = [1000.0]
_real_monotonic = time.monotonic
time.monotonic = lambda: clock[0]  # type: ignore[assignment]

sent_log: list[tuple[float, int, int]] = []


async def fake_send_raw(message: str) -> bool:
    parts = message.split("|")
    if parts[0] == "CH":
        sent_log.append((clock[0], int(parts[1]), int(parts[2])))
    return True


app.qlc.send_raw = fake_send_raw  # type: ignore[assignment]

cfg_json = json.loads((ROOT / "config" / "config.json").read_text(encoding="utf-8"))
FIXTURES = [f for f in app.state.fixtures if str(f.get("mode")).upper() == "MOVING"]
TRUSSES = app.state.trusses
ACFG = aim.normalize_config(app.state.aim_config)
W, D = ACFG["stage_width_m"], ACFG["stage_depth_m"]


def reset(audio_on: bool = True) -> None:
    clock[0] = 1000.0
    sent_log.clear()
    q = app.qlc
    q.last_sent.clear()
    q._observed_at.clear()
    q._last_send_at.clear()
    q._detector.reset()
    app.state.channels.clear()
    app.state.manual_channels.clear()
    app.state.aim = aim.AimState()
    app.state.aim_layer = aim.AimLayer()
    app.state.audio_enabled = audio_on
    app.state.audio_paused_by_blackout = False


def head_base(fx: dict) -> int:
    return (int(fx["universe"]) - 1) * 512 + int(fx["start_addr"])


def sent_point(fx: dict) -> tuple[float, float]:
    base = head_base(fx)
    pan = app.qlc.last_sent.get(base)
    tilt = app.qlc.last_sent.get(base + 1)
    if pan is None or tilt is None:
        return (float("nan"), float("nan"))
    cal = aim.normalize_calibration(fx.get("aim"))
    head = aim.plan_position(fx, TRUSSES, ACFG)
    h = aim.head_height_m(fx, TRUSSES, ACFG)
    r = aim.forward_floor_point(head, h, cal, ACFG, pan, tilt)
    return (r["u"], r["v"]) if isinstance(r, dict) else (r[0], r[1])


async def frame(t_rel: float, apply_manual: bool = True, use_held: bool = True) -> None:
    now = clock[0]
    phase = (now - 1000.0) * app.state.mh_sweep_speed
    updates = app.build_engine_updates(now, phase)
    updates = app.state.aim_layer.apply(
        updates, app.state.aim, app.state.fixtures, app.state.trusses,
        app.state.aim_config, DT, blackout=app.state.audio_paused_by_blackout,
    )
    if apply_manual:
        app.apply_manual_channels(updates, app.state.manual_channels)
    held = app.qlc.held_channels() if use_held else set()
    if held:
        updates = app.drop_held_channels(updates, held)
    if updates:
        await app.qlc.set_channels(
            updates, aim_channels=app.state.aim_layer.last_channels
        )


def stats(errs: list[float]) -> str:
    total = len(errs)
    missing = sum(1 for e in errs if e != e)
    errs = [e for e in errs if e == e]
    if not errs:
        return "NO AIM BYTES EVER SENT"
    miss = f" | NO-BYTES heads {missing/total*100:3.0f}%" if missing else ""
    errs_sorted = sorted(errs)
    p95 = errs_sorted[int(0.95 * (len(errs_sorted) - 1))]
    lost = sum(1 for e in errs if e > 1.0) / len(errs) * 100
    return f"mean {sum(errs)/len(errs):.2f} m  p95 {p95:.2f} m  max {max(errs):.2f} m  >1m {lost:4.0f}% of frames{miss}"


async def follow(label: str, period: float, *, seconds: float = 8.0, radius: float = 0.3,
                 audio_on: bool = True, setup=None, per_frame=None) -> None:
    reset(audio_on)
    if setup:
        setup()
    app.state.aim.set("follow", 0.5 + radius, 0.5)
    errs: list[float] = []
    ui_lie: list[float] = []
    t = 0.0
    while t < seconds:
        u = 0.5 + radius * math.cos(2 * math.pi * t / period)
        v = 0.5 + radius * math.sin(2 * math.pi * t / period)
        app.state.aim.set("follow", u, v)
        if per_frame:
            per_frame(t)
        await frame(t)
        if t > 1.5:
            for fx in FIXTURES:
                pu, pv = sent_point(fx)
                errs.append(math.hypot((pu - u) * W, (pv - v) * D))
                b = head_base(fx)
                ui_lie.append(abs(app.state.channels.get(b, 0) - app.qlc.last_sent.get(b, 0)))
        clock[0] += DT
        t += DT
    n = len(sent_log)
    print(f"{label:<46} {stats(errs)} | CH msgs/s {n/seconds:3.0f} | UI lie max {max(ui_lie) if ui_lie else 0:.0f} bytes")


async def activation(label: str, *, audio_on: bool = True, setup=None) -> None:
    """Off -> Click on a fixed spot. How long until BOTH heads are within 0.5 m?"""
    reset(audio_on)
    if setup:
        setup()
    t = 0.0
    for _ in range(int(1.0 / DT)):  # one second of engine motion first
        await frame(t); clock[0] += DT; t += DT
    app.state.aim.set("click", 0.8, 0.7)
    t0 = t
    reached = None
    while t - t0 < 4.0:
        await frame(t)
        errs = []
        for fx in FIXTURES:
            pu, pv = sent_point(fx)
            errs.append(math.hypot((pu - 0.8) * W, (pv - 0.7) * D))
        if reached is None and max(errs) < 0.5:
            reached = t - t0
        clock[0] += DT; t += DT
    final = max(errs)
    print(f"{label:<46} reached 0.5 m after {('%.2f s' % reached) if reached is not None else 'NEVER'} | final worst error {final:.2f} m")


async def main() -> None:
    print(f"heads: {[f['id'] for f in FIXTURES]}  stage {W}x{D} m  glide {ACFG['glide_sec']} s  max speed {ACFG['max_speed_deg_s']} deg/s\n")
    print("== A. Follow a circle (cursor speed = 2*pi*0.3*stage_width/period) ==")
    for p in (8.0, 4.0, 2.0):
        await follow(f"A{int(p)} audio ON, period {p:g}s", p)
    await follow("A4b audio OFF, period 4s", 4.0, audio_on=False)

    print("\n== B. Things that silently beat Aim on a head ==")
    first = FIXTURES[0]
    base0 = head_base(first)

    def manual_pan():
        app.state.set_manual_channel(base0, 128)
    await follow("B1 manual fader holds head 1 pan", 4.0, setup=manual_pan)

    def hold_pan():
        app.qlc._detector._holds[int(first["universe"])] = {base0: (128, clock[0])}
    # the hold expires after _hold_max_age(); refresh it every frame = worst case
    await follow("B2 QLC+ edit 'hold' on head 1 pan (refreshed)", 4.0, setup=hold_pan,
                 per_frame=lambda t: app.qlc._detector._holds.__setitem__(int(first["universe"]), {base0: (128, clock[0])}))

    def blackout():
        app.state.audio_paused_by_blackout = True
    await follow("B3 blackout flag still set", 4.0, setup=blackout)

    def no_sync():
        first["audio_sync"] = False
    try:
        await follow("B4 head 1 audio_sync=false", 4.0, setup=no_sync)
    finally:
        first["audio_sync"] = True

    print("\n== C. Activation from Off with engine motion running ==")
    await activation("C1 audio ON")
    await activation("C2 audio OFF", audio_on=False)

    print("\nReading guide: A shows pure tracking lag + send pacing. B rows with big >1m% mean Aim is being")
    print("overridden on that head. 'UI lie' > 0 means state.channels (canvas/Stage) shows bytes QLC+ never got.")


asyncio.run(main())
time.monotonic = _real_monotonic  # type: ignore[assignment]
