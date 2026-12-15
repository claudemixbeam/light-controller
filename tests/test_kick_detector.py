"""Kick vs snare: audio_bands.KickDetector and the capture loop using it."""

from __future__ import annotations

import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

import app
import audio_bands

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import beat_timing_sim as sim  # noqa: E402

RATE = 48000
HOP = 256


def kick_and_snare_stream(pattern: list[tuple[float, str]], seconds: float) -> np.ndarray:
    rng = np.random.default_rng(5)
    x = 0.003 * rng.standard_normal(int(seconds * RATE))
    for at, kind in pattern:
        if kind in ("kick", "kick+clap"):
            sim.add_kick(x, at, 0.9, 0.003)
        if kind in ("snare", "kick+clap"):
            # A snare with an 808-style sub layer under it (the hard case).
            sim.add_snare(x, at, 0.9, rng)
            if kind == "snare":
                j = int(at * RATE)
                tt = np.arange(min(int(0.3 * RATE), x.size - j)) / RATE
                x[j:j + tt.size] += 0.45 * np.sin(2 * np.pi * 55.0 * tt) * np.exp(-tt / 0.25) * (1 - np.exp(-tt / 0.004))
    return x


def classify(x: np.ndarray, onsets: list[float]) -> list[str]:
    """Run the detector over x and classify an onset at each given time
    (bass level from a BandAnalyzer, like the capture loop)."""
    kd = audio_bands.KickDetector(RATE, 1024, "iir")
    bands = audio_bands.BandAnalyzer(RATE, 1024, ((25.0, 150.0), (150.0, 2000.0), (2000.0, 12000.0)), "iir")
    out: list[str] = []
    pending = False
    todo = sorted(onsets)
    for end in range(HOP, x.size + 1, HOP):
        bass = bands.process(x[end - HOP:end])[0]
        kd.process(x[end - HOP:end])
        verdict = kd.poll()
        if verdict is not None and pending:
            out.append(verdict)
            pending = False
        # Classify a few ms after the hit starts, like a detected onset.
        if todo and end / RATE >= todo[0] + 0.006:
            todo.pop(0)
            first = kd.onset(4, bass)
            if first == "kick":
                out.append("kick")
            else:
                pending = True
    return out


@unittest.skipUnless(audio_bands.SCIPY_AVAILABLE, "SciPy not installed")
class KickDetectorTests(unittest.TestCase):
    def test_snares_with_sub_layer_are_not_kicks(self):
        # Half-time bar: kick on 1, snare (+808) on 3.
        pattern = []
        for bar in range(6):
            pattern.append((0.5 + bar * 1.8, "kick"))
            pattern.append((1.4 + bar * 1.8, "snare"))
        x = kick_and_snare_stream(pattern, 11.5)
        verdicts = classify(x, [t for t, _k in pattern])
        kinds = [k for _t, k in pattern]
        # Kicks are recognised at once, and the snares (after two kicks
        # taught the kick level) are not kicks.
        for kind, verdict in zip(kinds[3:], verdicts[3:]):
            self.assertEqual(verdict, "kick" if kind == "kick" else "snare", (kinds, verdicts))

    def test_kick_with_clap_is_still_a_kick(self):
        pattern = []
        for beat in range(16):
            pattern.append((0.5 + beat * 0.48, "kick+clap" if beat % 2 else "kick"))
        x = kick_and_snare_stream(pattern, 9.0)
        verdicts = classify(x, [t for t, _k in pattern])
        self.assertEqual(verdicts[4:], ["kick"] * (len(pattern) - 4))

    def test_fft_mode_runs(self):
        kd = audio_bands.KickDetector(RATE, 1024, "fft")
        x = kick_and_snare_stream([(0.2, "kick")], 0.6)
        levels = [kd.process(x[e - HOP:e]) for e in range(HOP, x.size + 1, HOP)]
        self.assertGreater(max(levels), 10 * levels[0])


@unittest.skipUnless(audio_bands.SCIPY_AVAILABLE, "SciPy not installed")
class CaptureLoopSnareTests(unittest.TestCase):
    def test_halftime_snares_do_not_flash(self):
        signal, kicks, snares = sim.build_halftime(14.0, 134)
        stop = threading.Event()
        clock = sim.Clock()
        rec = sim.Recorder(signal, clock, stop)
        saved = (app.state.beat_count, app.state.band_mode_setting, app.state.light_delay_ms)
        app.state.band_mode_setting = "iir"
        app.state.light_delay_ms = 0.0
        try:
            with mock.patch.object(app, "sc", sim.Card(rec), create=True), \
                 mock.patch.object(app.time, "monotonic", clock), \
                 mock.patch.object(app.time, "sleep", lambda _s: None):
                app.audio_capture_thread(stop)
        finally:
            app.state.beat_count, app.state.band_mode_setting, app.state.light_delay_ms = saved
        res = sim.analyse(rec.frames, kicks, 4.0)
        on_snare = [r for r in res["false"] if any(-0.03 <= r - s <= 0.08 for s in snares)]
        self.assertEqual(on_snare, [])
        self.assertGreaterEqual(len(res["errors"]), 0.75 * res["kicks"])


if __name__ == "__main__":
    unittest.main()
