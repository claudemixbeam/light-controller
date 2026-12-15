"""How consistently do kick flashes land? Runs the real capture loop offline.

Run from the repo root:   python tools/beat_timing_sim.py [--seconds 40] [--bpm 124]

Builds a synthetic track (kicks with varying level and attack, an off-beat
bass line, hats, a 4-bar breakdown), feeds it through app.audio_capture_thread
on a fake sound card and clock, and renders DMX frames the way dmx_loop does
(~45 Hz; with the beat clock, one frame is moved onto each beat). For every
kick it reports when the Kick value first reaches 0.3 on a frame, relative to
the kick, plus flashes that came with no kick at all.

Works against older checkouts too (it only uses names they have), so the same
script can compare before/after:  PYTHONPATH=<other checkout> python tools/beat_timing_sim.py
"""

from __future__ import annotations

import argparse
import os
import statistics
import sys
import threading
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if not os.environ.get("PYTHONPATH"):
    sys.path.insert(0, str(ROOT))
os.chdir(ROOT if not os.environ.get("PYTHONPATH") else os.environ["PYTHONPATH"].split(os.pathsep)[0])

import app  # noqa: E402

RATE = 48000
FRAME_SEC = getattr(app, "DMX_FRAME_SEC", 0.022)
THRESHOLD = 0.3


def build_track(
    seconds: float, bpm: float, seed: int = 3, clap: bool = False
) -> tuple[np.ndarray, list[float]]:
    """Four on the floor; ``clap`` adds a snare/clap on 2 and 4 (with the kick)."""
    rng = np.random.default_rng(seed)
    clap_rng = np.random.default_rng(seed + 100)
    n = int(seconds * RATE)
    t = np.arange(n) / RATE
    x = 0.004 * rng.standard_normal(n)
    period = 60.0 / bpm
    beats = np.arange(1.0, seconds - 0.5, period)
    kicks: list[float] = []
    bar = 4 * period
    for i, b in enumerate(beats):
        bar_index = int((b - 1.0) // bar)
        in_breakdown = 8 <= bar_index < 12
        if not in_breakdown:
            kicks.append(float(b))
            vel = rng.uniform(0.55, 1.0)
            attack = rng.uniform(0.001, 0.008)  # soft and hard kicks
            j = int(b * RATE)
            tt = t[: n - j]
            freq = 48.0 + 90.0 * np.exp(-tt / 0.025)
            env = (1.0 - np.exp(-tt / attack)) * np.exp(-tt / 0.14)
            x[j:] += vel * 0.9 * np.sin(2 * np.pi * np.cumsum(freq) / RATE) * env
            if clap and i % 2 == 1:
                add_snare(x, float(b), clap_rng.uniform(0.7, 1.0), clap_rng)
        # Off-beat bass notes (the "and"), the classic false-trigger source.
        off = b + period / 2.0
        if off < seconds - 0.3:
            j = int(off * RATE)
            length = int(0.18 * RATE)
            tt = np.arange(min(length, n - j)) / RATE
            note = rng.choice([55.0, 61.7, 73.4])
            x[j:j + tt.size] += 0.35 * np.sin(2 * np.pi * note * tt) * np.exp(-tt / 0.09) * (1 - np.exp(-tt / 0.002))
        # Hats on every 8th.
        for h in (b, b + period / 2.0):
            j = int(h * RATE)
            length = min(int(0.03 * RATE), n - j)
            if length > 0:
                x[j:j + length] += 0.05 * rng.standard_normal(length) * np.exp(-np.arange(length) / (0.008 * RATE))
    return x, kicks


def add_kick(x: np.ndarray, at: float, vel: float, attack: float) -> None:
    j = int(at * RATE)
    tt = np.arange(x.size - j) / RATE
    freq = 48.0 + 90.0 * np.exp(-tt / 0.025)
    env = (1.0 - np.exp(-tt / attack)) * np.exp(-tt / 0.14)
    x[j:] += vel * 0.9 * np.sin(2 * np.pi * np.cumsum(freq) / RATE) * env


def add_snare(x: np.ndarray, at: float, vel: float, rng: np.random.Generator) -> None:
    """Snare: a ~190 Hz body with a little low thump, plus a noise burst."""
    j = int(at * RATE)
    length = min(int(0.3 * RATE), x.size - j)
    if length <= 0:
        return
    tt = np.arange(length) / RATE
    freq = 185.0 + 60.0 * np.exp(-tt / 0.01)
    body = np.sin(2 * np.pi * np.cumsum(freq) / RATE) * np.exp(-tt / 0.07)
    thump = 0.35 * np.sin(2 * np.pi * 120.0 * tt) * np.exp(-tt / 0.04)
    noise = rng.standard_normal(length) * np.exp(-tt / 0.11)
    click = 1.0 - np.exp(-tt / 0.0008)
    x[j:j + length] += vel * click * (0.75 * body + thump + 0.45 * noise)


def build_halftime(seconds: float, bpm: float, seed: int = 3) -> tuple[np.ndarray, list[float], list[float]]:
    """Hip-hop / R&B style bar: kicks on 1 and an off-beat, snares alone on 2 and 4.

    Bar (8ths): K . S K . . S . | K . S . . K S . (two-bar loop), with a held
    bass note under each bar and hats on every 8th. The snares come alone, so
    every flash on a snare is a false kick.
    """
    rng = np.random.default_rng(seed)
    n = int(seconds * RATE)
    t = np.arange(n) / RATE
    x = 0.004 * rng.standard_normal(n)
    period = 60.0 / bpm
    eighth = period / 2.0
    kick_slots = ((0, 3), (0, 5))
    kicks: list[float] = []
    snares: list[float] = []
    bar_len = 4 * period
    bar = 0
    start = 1.0
    while start + bar_len < seconds - 0.3:
        for slot in kick_slots[bar % 2]:
            at = start + slot * eighth
            kicks.append(at)
            add_kick(x, at, rng.uniform(0.6, 1.0), rng.uniform(0.001, 0.006))
        for beat in (1, 3):
            at = start + beat * period
            snares.append(at)
            add_snare(x, at, rng.uniform(0.7, 1.0), rng)
        j = int(start * RATE)
        length = min(int(bar_len * RATE), n - j)
        tt = np.arange(length) / RATE
        note = rng.choice([49.0, 55.0, 61.7])
        x[j:j + length] += 0.18 * np.sin(2 * np.pi * note * tt) * np.exp(-tt / 1.5) * (1 - np.exp(-tt / 0.01))
        for h in range(8):
            jh = int((start + h * eighth) * RATE)
            hl = min(int(0.03 * RATE), n - jh)
            if hl > 0:
                x[jh:jh + hl] += 0.05 * rng.standard_normal(hl) * np.exp(-np.arange(hl) / (0.008 * RATE))
        start += bar_len
        bar += 1
    return x, kicks, snares


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


class Recorder:
    """Plays the track hop by hop and renders frames like dmx_loop."""

    def __init__(self, signal: np.ndarray, clock: Clock, stop: threading.Event) -> None:
        self.signal = signal
        self.pos = 0
        self.clock = clock
        self.stop = stop
        self.frames: list[tuple[float, float]] = []
        self.next_frame = 0.0

    def __enter__(self) -> "Recorder":
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def render_until(self, t_end: float) -> None:
        has_clock = hasattr(app, "clock_beat_value")
        while self.next_frame <= t_end:
            t = self.next_frame
            value = app.state.beat
            if has_clock:
                clock_value = app.clock_beat_value(app.state.beat_clock, t, app.beat_clock_offset())
                if clock_value is not None:
                    value = clock_value
            self.frames.append((t, value))
            nxt = t + FRAME_SEC
            if has_clock:
                beat_at = app.clock_next_show_time(app.state.beat_clock, t, app.beat_clock_offset())
                if beat_at is not None and t + app.BEAT_FRAME_MIN_GAP_SEC <= beat_at < nxt + app.BEAT_FRAME_MIN_GAP_SEC:
                    nxt = beat_at
            self.next_frame = nxt

    def record(self, numframes: int) -> np.ndarray:
        if self.pos + numframes > self.signal.size:
            self.stop.set()
            return np.zeros((numframes, 2))
        chunk = self.signal[self.pos:self.pos + numframes]
        self.pos += numframes
        self.clock.t = self.pos / RATE
        # Frames between the previous hop and this one see the state as the
        # audio thread left it (the same race the real engine has).
        self.render_until(self.clock.t)
        return np.stack([chunk, chunk], axis=1)


class Card:
    def __init__(self, rec: Recorder) -> None:
        self.rec = rec
        self.name = "Sim"

    def default_speaker(self) -> "Card":
        return self

    def get_microphone(self, id: str, include_loopback: bool) -> "Card":
        return self

    def recorder(self, samplerate: int, channels: int, blocksize: int) -> Recorder:
        return self.rec


def analyse(frames: list[tuple[float, float]], kicks: list[float], start: float) -> dict:
    rises = []
    prev = 0.0
    for t, v in frames:
        if v >= THRESHOLD and prev < THRESHOLD:
            rises.append(t)
        prev = v
    errors = []
    used = set()
    for k in kicks:
        if k < start:
            continue
        near = [r for r in rises if -0.08 <= r - k <= 0.12]
        if near:
            errors.append(1000.0 * (near[0] - k))
            used.add(near[0])
    false = [r for r in rises if r >= start and r not in used]
    return {"errors": errors, "false": false, "kicks": len([k for k in kicks if k >= start])}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seconds", type=float, default=40.0)
    parser.add_argument("--bpm", type=float, default=124.0)
    parser.add_argument("--seed", type=int, default=3, help="random seed for the track")
    parser.add_argument("--warmup", type=float, default=6.0, help="ignore the first N seconds")
    parser.add_argument(
        "--pattern",
        choices=("four", "clap", "halftime"),
        default="four",
        help="four: kick on every beat, off-beat bass, breakdown; clap: the same "
        "plus a clap on 2 and 4 (with the kick); "
        "halftime: kicks on 1 and the 'and' of 2/3, snares alone on 2 and 4",
    )
    args = parser.parse_args()
    snares: list[float] = []
    if args.pattern == "halftime":
        signal, kicks, snares = build_halftime(args.seconds, args.bpm, args.seed)
    else:
        signal, kicks = build_track(args.seconds, args.bpm, args.seed, clap=args.pattern == "clap")
    stop = threading.Event()
    clock = Clock()
    rec = Recorder(signal, clock, stop)
    app.state.beat_count = 0
    with mock.patch.object(app, "sc", Card(rec), create=True), \
         mock.patch.object(app.time, "monotonic", clock), \
         mock.patch.object(app.time, "sleep", lambda _s: None):
        app.audio_capture_thread(stop)
    res = analyse(rec.frames, kicks, args.warmup)
    e = res["errors"]
    print(f"kicks after warm-up: {res['kicks']}, flashed: {len(e)}, missed: {res['kicks'] - len(e)}")
    if e:
        print(
            f"flash time vs kick (ms): mean {statistics.mean(e):+.1f}  "
            f"spread (sd) {statistics.pstdev(e):.1f}  earliest {min(e):+.1f}  latest {max(e):+.1f}"
        )
    print(f"flashes with no kick: {len(res['false'])}")
    if snares:
        on_snare = [r for r in res["false"] if any(-0.03 <= r - s <= 0.08 for s in snares)]
        print(f"  of which on a snare: {len(on_snare)} (snares after warm-up: "
              f"{len([s for s in snares if s >= args.warmup])})")


if __name__ == "__main__":
    main()
