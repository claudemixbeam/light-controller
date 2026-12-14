#!/usr/bin/env python3
"""Which writer drives a chosen DMX channel in each mode? (read-only, in-process)

Run from the repo root:   python tools/channel_writers_repro.py [universe] [channel] ...
Default channels: U2:3 and U2:11 (the user's report).

It replays the body of dmx_loop() (engine -> Aim -> manual -> held -> All
White) with a fake QLC+ socket and a fake clock, and attributes every non-zero
write to the pipeline stage that produced it. No repo file is changed.
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # repo root (this file lives in tools/)
sys.path.insert(0, str(ROOT))

try:
    import soundcard  # noqa: F401
except Exception:  # no audio device in this environment: stub it
    sys.modules["soundcard"] = types.SimpleNamespace(
        default_speaker=lambda: None, all_microphones=lambda *a, **k: []
    )

import aim  # noqa: E402
import app  # noqa: E402
import nodegraph  # noqa: E402

DT = 0.022
clock = [1000.0]
time.monotonic = lambda: clock[0]  # type: ignore[assignment]

sent_log: list[tuple[int, int]] = []

CH = [int(a) for a in sys.argv[1:]] or [2, 3, 2, 11]  # pairs (universe, channel)
TARGETS = [((CH[i] - 1) * 512 + CH[i + 1]) for i in range(0, len(CH), 2)]
TARGET_LABELS = [f"U{CH[i]}:{CH[i+1]}" for i in range(0, len(CH), 2)]


async def fake_send_raw(message: str) -> bool:
    parts = message.split("|")
    if parts[0] == "CH":
        sent_log.append((int(parts[1]), int(parts[2])))
    return True


app.qlc.send_raw = fake_send_raw  # type: ignore[method-assign]


def reset(audio_on: bool = True, nodes_on: bool = False) -> None:
    clock[0] = 1000.0
    sent_log.clear()
    q = app.qlc
    q.last_sent.clear()
    q._observed_at.clear()
    q._last_send_at.clear()
    q.sent_recent.clear()
    q._detector.reset()
    app.state.channels.clear()
    app.state.manual_channels.clear()
    app.state.aim = aim.AimState()
    app.state.aim_layer = aim.AimLayer()
    app.state.white_universes.clear()
    app.state.audio_enabled = audio_on
    app.state.audio_paused_by_blackout = False
    app.state.nodes.enabled = nodes_on


def stage_tag(updates: list[tuple[int, int]], before: set[int]) -> str:
    hits = [ch for ch, v in updates if ch in TARGETS and v != 0 and ch not in before]
    return ",".join(TARGET_LABELS[TARGETS.index(ch)] for ch in hits) or "-"


async def run_mode(label: str, *, seconds: float = 1.0, setup=None) -> None:
    reset(nodes_on=("Nodes ON" in label))
    if setup:
        setup(app.state)
    counts: dict[str, int] = {}
    nonzero: dict[str, int] = {}
    t = 0.0
    while t < seconds:
        now = clock[0]
        phase = (now - 1000.0) * app.state.mh_sweep_speed
        before = {ch for ch, _ in sent_log}
        writers: list[str] = []

        updates = app.build_engine_updates(now, phase)
        writers.append(("engine:" + stage_tag(updates, set()), dict(updates)))
        engine_vals = dict(updates)

        updates = app.state.aim_layer.apply(
            updates, app.state.aim, app.state.fixtures, app.state.trusses,
            app.state.aim_config, DT, blackout=app.state.audio_paused_by_blackout,
        )
        aim_added = {ch: v for ch, v in updates if engine_vals.get(ch) != v}
        writers.append(("aim:" + stage_tag(aim_added.items(), set()), aim_added))

        app.apply_manual_channels(updates, app.state.manual_channels)
        held = app.qlc.held_channels()
        if held:
            updates = app.drop_held_channels(updates, held)
        updates = app.apply_all_white(updates, app.state.fixtures, app.state.white_universes)
        white_added = {ch: v for ch, v in updates if engine_vals.get(ch) != v and ch not in aim_added}
        writers.append(("all_white:" + stage_tag(white_added.items(), set()), white_added))

        if updates:
            await app.qlc.set_channels(updates)

        for tag, vals in writers:
            for target in TARGETS:
                v = vals.get(target)
                if v:
                    counts[tag.split(":")[0]] = counts.get(tag.split(":")[0], 0) + 1
                    nonzero.setdefault(tag.split(":")[0], v)
        clock[0] += DT
        t += DT

    frames = int(seconds / DT)
    parts = []
    for name in ("engine", "aim", "all_white"):
        if name in counts:
            parts.append(f"{name} non-zero on target in {counts[name]}/{frames} frames (e.g. {nonzero[name]})")
    target_desc = " ".join(
        f"{lab}(global {glob})" for lab, glob in zip(TARGET_LABELS, TARGETS)
    )
    sent_hits = {ch: v for ch, v in sent_log if ch in TARGETS}
    print(f"[{label}] targets: {target_desc}")
    print("    " + ("; ".join(parts) if parts else "no writer produced a non-zero value"))
    if sent_hits:
        print(f"    actually sent: { {f'U{((c-1)//512)+1}:{((c-1)%512)+1}': v for c, v in sorted(sent_hits.items())} }")


def setup_aim(state) -> None:
    state.aim.set("follow", 0.5, 0.5)


def setup_white(state) -> None:
    state.white_universes = {2}


def setup_manual(state) -> None:
    # A desk fader on U2:3 and U2:11 at 128
    state.set_manual_channel((2 - 1) * 512 + 3, 128)
    state.set_manual_channel((2 - 1) * 512 + 11, 128)


def setup_nodes_graph(state) -> None:
    # The default Current Look -> Light Output graph, like a fresh Nodes start.
    # set_graph persists to nodes.json, so disable saving: this harness is
    # read-only with respect to repo files.
    state.nodes._save_now = lambda: None
    graph = {
        "version": 1,
        "nodes": [
            {"id": 1, "type": "input.current_look", "params": {}},
            {"id": 2, "type": "output.light", "params": {"target": "all"}},
        ],
        "links": [
            {"from": [1, 0], "to": [2, 0]},
            {"from": [1, 1], "to": [2, 1]},
            {"from": [1, 2], "to": [2, 2]},
            {"from": [1, 3], "to": [2, 3]},
            {"from": [1, 4], "to": [2, 4]},
        ],
    }
    state.nodes.set_graph(graph)
    state.nodes.enabled = True


async def main() -> None:
    fixture_note = "; ".join(
        f"{fx['id']} {fx.get('label','')} U{fx['universe']} ch{fx['start_addr']} {fx['mode']}"
        for fx in app.state.fixtures
    )
    print(f"fixtures: {fixture_note}")
    for target, lab in zip(TARGETS, TARGET_LABELS):
        offset = ((target - 1) // 512) * 512
        for fx in app.state.fixtures:
            base = offset + int(fx.get("start_addr", 1))
            if base <= target < base + 7:
                names = {
                    "RGB": ["R", "G", "B"],
                    "DRGBW": ["dimmer", "R", "G", "B", "W"],
                    "MOVING": ["pan", "tilt", "dimmer", "R", "G", "B", "W"],
                }
                idx = target - base
                mode = fx.get("mode", "DRGBW")
                if idx < len(names.get(mode, [])):
                    print(f"  {lab} = {fx['id']} ({fx.get('label','')}) {mode} {names[mode][idx]}")
    await run_mode("Nodes OFF, audio ON")
    await run_mode("Nodes ON (Current Look -> Light Output), audio ON", setup=setup_nodes_graph)
    await run_mode("Aim follow, Nodes OFF", setup=setup_aim)
    await run_mode("All White U2, audio ON", setup=setup_white)
    await run_mode("Manual faders on targets", setup=setup_manual)
    await run_mode("Audio OFF (pause), Nodes OFF", setup=lambda s: s.set_audio_enabled(False))

    # With protection active: hold values must replace every write, and SKIP
    # channels must never be sent, in every mode and in forced frames.
    print("\n=== with Protected channels (hold@0 on all targets) ===")
    app.state.set_protected_channels([
        {"universe": (glob - 1) // 512 + 1, "channels": str((glob - 1) % 512 + 1),
         "action": "hold", "value": 0}
        for glob in TARGETS
    ])
    try:
        await run_mode("Nodes OFF, audio ON, protected")
        await run_mode("Nodes ON + Aim + White U2, protected", setup=lambda s: (setup_nodes_graph(s), setup_aim(s), setup_white(s)))
        # Forced frames: All White activation and blackout must respect holds.
        reset()
        await app.handle_all_white(True)
        sent = {ch: v for ch, v in sent_log if ch in TARGETS}
        ok = all(v == 0 for v in sent.values()) and len(sent) == len(TARGETS)
        print(f"[forced All White frame, protected] sent on targets: {sent} -> {'OK' if ok else 'FAIL'}")
        sent_log.clear()
        zeros = [(513 + i, 0) for i in range(64)]
        await app.qlc.set_channels([(t, 255) for t in TARGETS], force=True)
        sent = {ch: v for ch, v in sent_log if ch in TARGETS}
        ok = all(v == 0 for v in sent.values()) and len(sent) == len(TARGETS)
        print(f"[forced set_channels(255), protected] sent on targets: {sent} -> {'OK' if ok else 'FAIL'}")
    finally:
        app.state.set_protected_channels([])


if __name__ == "__main__":
    asyncio.run(main())
