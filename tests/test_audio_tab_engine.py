"""Engine side of the Audio tab: band edges, quiet cutoff, input level, hits."""

from __future__ import annotations

import asyncio
import copy
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

import app
import audio_bands
import show_state

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import beat_timing_sim as sim  # noqa: E402

BANDS = ("bass_hz", "mid_hz", "high_hz")


class BandEditTests(unittest.TestCase):
    def setUp(self):
        saved = {name: getattr(app.state, name) for name in BANDS + ("noise_gate",)}
        audio = copy.deepcopy(app.state.config["audio"])
        version = app.state.config_version

        def restore():
            for name, value in saved.items():
                setattr(app.state, name, value)
            app.state.config["audio"] = audio
            app.state.config_version = version

        self.addCleanup(restore)
        self.assertTrue(app.state.set_bands(
            {"bass_hz": [25, 150], "mid_hz": [150, 2000], "high_hz": [2000, 12000]}))

    def test_edit_applies_and_keeps_the_other_bands(self):
        self.assertTrue(app.state.set_bands({"bass_hz": [30, 120]}))
        self.assertEqual(app.state.bass_hz, (30.0, 120.0))
        self.assertEqual(app.state.mid_hz, (150.0, 2000.0))

    def test_out_of_range_edges_are_pulled_in(self):
        self.assertTrue(app.state.set_bands({"bass_hz": [1, 150], "high_hz": [2000, 90000]}))
        self.assertEqual(app.state.bass_hz, (20.0, 150.0))
        self.assertEqual(app.state.high_hz, (2000.0, 20000.0))

    def test_bad_edits_change_nothing(self):
        for raw in (None, [], {"bass_hz": [150, 25]}, {"bass_hz": [100, 110]},
                    {"bass_hz": "x"}, {"bass_hz": [float("nan"), 100]},
                    {"bass_hz": [30, 100], "mid_hz": [500, 400]}):
            self.assertFalse(app.state.set_bands(raw), raw)
            self.assertEqual(app.state.bass_hz, (25.0, 150.0))
            self.assertEqual(app.state.mid_hz, (150.0, 2000.0))

    def test_bands_are_saved_with_the_config(self):
        app.state.set_bands({"bass_hz": [30, 120], "mid_hz": [120, 2000]})
        app.state.persist_runtime_to_config(write_to_disk=False)
        self.assertEqual(app.state.config["audio"]["bands"]["bass_hz"], [30, 120])
        self.assertEqual(app.state.config["audio"]["bands"]["high_hz"], [2000, 12000])

    def test_bands_survive_an_engine_restart(self):
        app.state.set_bands({"bass_hz": [40, 200], "mid_hz": [200, 2000]})
        data = show_state.capture(app.state, 1.0)
        self.assertEqual(data["bands"]["bass_hz"], [40.0, 200.0])

    def test_noise_gate_is_clamped(self):
        self.assertEqual(app.clamp_noise_gate(-1, 0.004), 0.0)
        self.assertEqual(app.clamp_noise_gate(5, 0.004), 0.1)
        self.assertEqual(app.clamp_noise_gate("x", 0.004), 0.004)


@unittest.skipUnless(audio_bands.SCIPY_AVAILABLE, "SciPy not installed")
class CaptureTests(unittest.TestCase):
    def run_loop(self, signal, during=None):
        """The real capture loop on a fake card; ``during(t)`` runs every hop."""
        stop = threading.Event()
        clock = sim.Clock()
        rec = sim.Recorder(signal, clock, stop)
        if during is not None:
            record = rec.record

            def stepped(*args, **kwargs):
                during(clock())
                return record(*args, **kwargs)

            rec.record = stepped
        names = BANDS + ("beat_count", "band_mode_setting", "light_delay_ms", "kick_hits",
                         "snare_hits", "input_level", "audio_hop_at")
        saved = {name: getattr(app.state, name) for name in names}
        app.state.band_mode_setting = "iir"
        app.state.light_delay_ms = 0.0
        app.state.kick_hits = app.state.snare_hits = 0
        try:
            with mock.patch.object(app, "sc", sim.Card(rec), create=True), \
                 mock.patch.object(app.time, "monotonic", clock), \
                 mock.patch.object(app.time, "sleep", lambda _s: None):
                app.audio_capture_thread(stop)
            return rec, app.state.kick_hits, app.state.snare_hits, app.state.input_level
        finally:
            for name, value in saved.items():
                setattr(app.state, name, value)

    def test_kicks_and_ignored_snares_are_counted(self):
        signal, kicks, snares = sim.build_halftime(8.0, 134)
        _rec, kick_hits, snare_hits, level = self.run_loop(signal)
        self.assertGreaterEqual(kick_hits, 0.75 * len(kicks))
        # The first snares pass as kicks until clean kicks are known.
        self.assertGreaterEqual(snare_hits, 0.5 * len(snares))
        self.assertLessEqual(kick_hits + snare_hits, len(kicks) + len(snares) + 2)
        self.assertGreater(level, 0.0)

    def test_band_edit_keeps_the_beat_lock(self):
        signal, _kicks = sim.build_track(9.0, 128)
        seen = {"before": "", "after": []}

        def during(t):
            if t < 6.0:
                seen["before"] = app.state.beat_lock
            elif app.state.bass_hz != (25.0, 130.0):
                app.state.set_bands({"bass_hz": [25, 130], "mid_hz": [130, 2000]})
            elif t < 7.0:
                seen["after"].append(app.state.beat_lock)

        self.run_loop(signal, during)
        self.assertEqual(seen["before"], "locked")
        self.assertEqual(set(seen["after"]), {"locked"})


class TelemetryTests(unittest.IsolatedAsyncioTestCase):
    async def payload(self, wanted, hop_age=0.0):
        sent = []

        async def broadcast(data):
            sent.append(data)

        with mock.patch.object(app.ui_hub, "broadcast", broadcast), \
             mock.patch.multiple(app.state, spectrum_wanted=wanted, input_level=0.25,
                                 kick_hits=7, snare_hits=3, audio_available=True,
                                 audio_hop_at=time.monotonic() - hop_age):
            task = asyncio.create_task(app.telemetry_loop())
            for _ in range(100):
                await asyncio.sleep(0.01)
                if sent:
                    break
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        return sent[0]

    async def test_level_and_hits_only_while_the_tab_is_open(self):
        data = await self.payload(True)
        self.assertEqual(data["input_level"], 0.25)
        self.assertEqual(data["hits"], [7, 3])
        data = await self.payload(False)
        self.assertNotIn("input_level", data)
        self.assertNotIn("hits", data)

    async def test_stalled_capture_shows_no_old_level(self):
        self.assertEqual((await self.payload(True, hop_age=5.0))["input_level"], 0.0)


if __name__ == "__main__":
    unittest.main()
