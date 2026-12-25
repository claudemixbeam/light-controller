"""Audio-to-light latency: hop-size-independent envelopes, fast band analysis,
Light delay, and immediate direct-output flush."""

from __future__ import annotations

import math
import threading
import unittest
from unittest import mock

import numpy as np

import app
import audio_bands
import dmx_output

RATE = 48000


def kick_signal(t0: float, seconds: float = 0.6, seed: int = 0) -> np.ndarray:
    """Quiet noise bed with a 50 Hz kick (pitch drop from 130 Hz) at ``t0``."""
    rng = np.random.default_rng(seed)
    x = 0.02 * rng.standard_normal(int(seconds * RATE))
    i = int(t0 * RATE)
    t = np.arange(x.size - i) / RATE
    freq = 50.0 + 80.0 * np.exp(-t / 0.02)
    x[i:] += 0.9 * np.sin(2 * np.pi * np.cumsum(freq) / RATE) * np.exp(-t / 0.15)
    return x


def time_to_half(mode: str, hop: int, t0: float) -> float:
    """Seconds from the kick until the normalized bass level passes 0.5."""
    bands = audio_bands.BandAnalyzer(
        RATE, 1024, ((25.0, 150.0), (150.0, 2000.0), (2000.0, 12000.0)), mode
    )
    x = kick_signal(t0)
    levels = []
    for end in range(hop, x.size + 1, hop):
        bass = bands.process(x[end - hop:end])[0]
        levels.append((end / RATE, bass))
    peak = max(v for _t, v in levels)
    for t, v in levels:
        if t >= t0 and v / peak >= 0.5:
            return t - t0
    raise AssertionError("bass never rose")


class PerRefStepTests(unittest.TestCase):
    def test_four_short_steps_equal_one_reference_step(self) -> None:
        for rate in (0.06, 0.32, 0.72):
            short = audio_bands.per_ref_step(rate, audio_bands.REF_STEP_SEC / 4)
            x = 0.0
            for _ in range(4):
                x += (1.0 - x) * short
            self.assertAlmostEqual(x, rate, places=9)

    def test_instant_and_zero(self) -> None:
        self.assertEqual(audio_bands.per_ref_step(1.0, 0.001), 1.0)
        self.assertEqual(audio_bands.per_ref_step(0.5, 0.0), 0.0)
        self.assertAlmostEqual(audio_bands.per_ref_factor(0.992, audio_bands.REF_STEP_SEC), 0.992)

    def test_attack_time_ms(self) -> None:
        self.assertAlmostEqual(audio_bands.attack_time_ms(0.32), 55.4, delta=0.2)
        self.assertEqual(audio_bands.attack_time_ms(1.0), 0.0)

    def test_band_envelope_feels_the_same_at_any_hop(self) -> None:
        """Attack and exponential release reach the same level after 4 blocks."""
        results = []
        saved_hold = app.state.peak_hold_ms
        app.state.peak_hold_ms = 0
        try:
            for hop in (1024, 256, 128):
                dt = hop / RATE
                val, hold = 0.0, 0.0
                steps = 4 * 1024 // hop
                for i in range(steps):
                    val, hold = app.step_band_envelope(val, 1.0, 0.32, 0.88, "exp", hold, i * dt, dt)
                rise = val
                for i in range(steps):
                    val, hold = app.step_band_envelope(
                        val, 0.0, 0.32, 0.88, "exp", 0.0, 10.0 + i * dt, dt
                    )
                results.append((rise, val))
        finally:
            app.state.peak_hold_ms = saved_hold
        for rise, fall in results[1:]:
            self.assertAlmostEqual(rise, results[0][0], places=6)
            self.assertAlmostEqual(fall, results[0][1], places=6)


class BandLatencyTests(unittest.TestCase):
    def test_broken_scipy_falls_back_at_first_use(self):
        with mock.patch.multiple(audio_bands, SCIPY_AVAILABLE=True, _butter=None, _sosfilt=None):
            # Restore the module table before constructing the detector, which
            # can load NumPy's native FFT extension for the first time.
            with mock.patch.dict("sys.modules", {"scipy.signal": None}):
                self.assertEqual(audio_bands.prepare_mode("fft"), "fft")
                self.assertTrue(audio_bands.SCIPY_AVAILABLE)
                self.assertEqual(audio_bands.prepare_mode("auto"), "fft")
            self.assertFalse(audio_bands.SCIPY_AVAILABLE)
            self.assertEqual(audio_bands.KickDetector(48000).mode, "fft")

    OFFSETS = [0.30 + i * 0.0007 for i in range(30)]

    def mean_ms(self, mode: str, hop: int) -> float:
        return 1000.0 * float(np.mean([time_to_half(mode, hop, t0) for t0 in self.OFFSETS]))

    def test_sliding_fft_beats_whole_blocks(self) -> None:
        old = self.mean_ms("fft", 1024)
        new = self.mean_ms("fft", 256)
        self.assertLess(new, old - 4.0)
        self.assertLess(new, 15.0)

    @unittest.skipUnless(audio_bands.SCIPY_AVAILABLE, "SciPy not installed")
    def test_iir_filters_are_fastest(self) -> None:
        self.assertLess(self.mean_ms("iir", 256), 10.0)

    @unittest.skipUnless(audio_bands.SCIPY_AVAILABLE, "SciPy not installed")
    def test_iir_bass_is_steady_on_a_held_tone(self) -> None:
        """A steady 55 Hz bass note must not ripple (no false kick edges)."""
        bands = audio_bands.BandAnalyzer(
            RATE, 1024, ((25.0, 150.0), (150.0, 2000.0), (2000.0, 12000.0)), "iir"
        )
        t = np.arange(RATE) / RATE
        x = 0.5 * np.sin(2 * np.pi * 55.0 * t)
        values = [bands.process(x[i:i + 256])[0] for i in range(0, x.size - 255, 256)]
        steady = np.array(values[40:])  # after the filter settles
        self.assertLess(steady.max() / steady.min(), 1.03)

    def test_mode_falls_back_without_scipy(self) -> None:
        saved = audio_bands.SCIPY_AVAILABLE
        try:
            audio_bands.SCIPY_AVAILABLE = False
            self.assertEqual(audio_bands.normalize_mode("auto"), "fft")
            self.assertEqual(audio_bands.normalize_mode("iir"), "fft")
            audio_bands.SCIPY_AVAILABLE = True
            self.assertEqual(audio_bands.normalize_mode("auto"), "iir")
            self.assertEqual(audio_bands.normalize_mode("fft"), "fft")
        finally:
            audio_bands.SCIPY_AVAILABLE = saved

    def test_hop_is_clamped(self) -> None:
        self.assertEqual(audio_bands.normalize_hop(16, 1024), audio_bands.MIN_HOP)
        self.assertEqual(audio_bands.normalize_hop(4096, 1024), 1024)
        self.assertEqual(audio_bands.normalize_hop("x", 1024), audio_bands.DEFAULT_HOP)


class DelayLineTests(unittest.TestCase):
    def test_zero_delay_passes_through(self) -> None:
        line = audio_bands.DelayLine()
        self.assertEqual(line.push(1.0, "a", 0.0), "a")

    def test_values_come_out_after_the_delay(self) -> None:
        line = audio_bands.DelayLine()
        out = [line.push(i * 0.01, i, 0.05) for i in range(20)]
        self.assertIsNone(out[4])
        self.assertEqual(out[5], 0)
        self.assertEqual(out[19], 14)

    def test_clamp_light_delay(self) -> None:
        self.assertEqual(app.clamp_light_delay(-5), -5.0)
        self.assertEqual(app.clamp_light_delay(-999), app.LIGHT_DELAY_MIN_MS)
        self.assertEqual(app.clamp_light_delay(9999), app.LIGHT_DELAY_MAX_MS)
        self.assertEqual(app.clamp_light_delay("nan"), 0.0)


class FakeClock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


class FakeRecorder:
    """Plays a mono signal in hops and logs the published state per hop."""

    def __init__(self, signal: np.ndarray, clock: FakeClock, stop: threading.Event) -> None:
        self.signal = signal
        self.pos = 0
        self.clock = clock
        self.stop = stop
        self.log: list[tuple[float, float, float, int]] = []

    def __enter__(self) -> "FakeRecorder":
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def record(self, numframes: int) -> np.ndarray:
        self.log.append((self.pos / RATE, app.state.bass, app.state.beat, app.state.beat_count))
        if self.pos + numframes > self.signal.size:
            self.stop.set()
            return np.zeros((numframes, 2))
        chunk = self.signal[self.pos:self.pos + numframes]
        self.pos += numframes
        self.clock.t += numframes / RATE
        return np.stack([chunk, chunk], axis=1)


class FakeCard:
    def __init__(self, recorder: FakeRecorder) -> None:
        self.recorder_obj = recorder
        self.name = "Fake speakers"

    def default_speaker(self) -> "FakeCard":
        return self

    def get_microphone(self, id: str, include_loopback: bool) -> "FakeCard":
        return self

    def recorder(self, samplerate: int, channels: int, blocksize: int) -> FakeRecorder:
        return self.recorder_obj


def music(kick_times: list[float], seconds: float) -> np.ndarray:
    """Held 55 Hz bass line plus kicks: kicks must count, the drone must not."""
    t = np.arange(int(seconds * RATE)) / RATE
    x = 0.15 * np.sin(2 * np.pi * 55.0 * t) + 0.01 * np.random.default_rng(1).standard_normal(t.size)
    for k in kick_times:
        i = int(k * RATE)
        tt = t[: t.size - i]
        freq = 50.0 + 80.0 * np.exp(-tt / 0.02)
        x[i:] += 0.9 * np.sin(2 * np.pi * np.cumsum(freq) / RATE) * np.exp(-tt / 0.12)
    return x


class CaptureLoopTests(unittest.TestCase):
    """Runs the real capture loop on a fake sound card and fake clock."""

    KICKS = [2.0 + 0.5 * i for i in range(8)]
    WARMUP = 1.5  # let the kick baseline settle on the held bass note

    def run_loop(self, mode: str, light_delay_ms: float = 0.0) -> FakeRecorder:
        stop = threading.Event()
        clock = FakeClock()
        rec = FakeRecorder(music(self.KICKS, 6.2), clock, stop)
        saved = (
            app.state.band_mode_setting,
            app.state.light_delay_ms,
            app.state.beat_count,
            app.state.audio_available,
        )
        app.state.band_mode_setting = mode
        app.state.light_delay_ms = light_delay_ms
        app.state.beat_count = 0
        try:
            with mock.patch.object(app, "sc", FakeCard(rec), create=True), \
                 mock.patch.object(app.time, "monotonic", clock), \
                 mock.patch.object(app.time, "sleep", lambda _s: None):
                app.audio_capture_thread(stop)
        finally:
            (
                app.state.band_mode_setting,
                app.state.light_delay_ms,
                app.state.beat_count,
                app.state.audio_available,
            ) = saved
        return rec

    def kick_delays_ms(self, rec: FakeRecorder) -> list[float]:
        """Time from each kick to the published Kick envelope passing 0.3."""
        out = []
        for k in self.KICKS:
            hit = next((t for t, _b, beat, _c in rec.log if t >= k and beat >= 0.3), None)
            self.assertIsNotNone(hit, f"kick at {k}s never lit")
            out.append(1000.0 * (hit - k))
        return out

    def onsets_after_warmup(self, rec: FakeRecorder) -> list[float]:
        times, prev = [], rec.log[0][3]
        for t, _b, _beat, count in rec.log:
            if count != prev and t >= self.WARMUP:
                times.append(t)
            prev = count
        return times

    def check_mode(self, mode: str, max_false: int) -> None:
        app.state.hop_size = audio_bands.DEFAULT_HOP
        rec = self.run_loop(mode)
        onsets = self.onsets_after_warmup(rec)
        for k in self.KICKS:
            self.assertTrue(any(0.0 <= t - k < 0.03 for t in onsets), f"kick at {k}s missed: {onsets}")
        self.assertLessEqual(len(onsets) - len(self.KICKS), max_false, onsets)
        delays = self.kick_delays_ms(rec)
        self.assertLess(float(np.mean(delays)), 12.0, delays)

    def test_fft_mode_end_to_end(self) -> None:
        # Whole 1024-sample blocks gave 2 false onsets on this clip; the
        # sliding window may add one, and the locked beat clock adds one more
        # grid beat after the last kick. FFT is only the no-SciPy fallback.
        self.check_mode("fft", max_false=4)

    @unittest.skipUnless(audio_bands.SCIPY_AVAILABLE, "SciPy not installed")
    def test_iir_mode_end_to_end(self) -> None:
        # The only extra is the locked clock's grid beat after the last kick.
        self.check_mode("iir", max_false=1)

    def test_light_delay_holds_values_back(self) -> None:
        mode = "iir" if audio_bands.SCIPY_AVAILABLE else "fft"
        base = float(np.mean(self.kick_delays_ms(self.run_loop(mode))))
        late = float(np.mean(self.kick_delays_ms(self.run_loop(mode, 100.0))))
        self.assertAlmostEqual(late - base, 100.0, delta=8.0)


class FakeSocket:
    def __init__(self) -> None:
        self.sent: list[bytes] = []

    def sendto(self, packet: bytes, dest: tuple[str, int]) -> None:
        self.sent.append(packet)

    def close(self) -> None:
        pass


class FlushTests(unittest.TestCase):
    def make(self) -> dmx_output.DirectDmxOutput:
        out = dmx_output.DirectDmxOutput()
        out.configure({**dmx_output.DEFAULT_OUTPUT_CONFIG, "backend": "artnet"})
        out.sock = FakeSocket()
        out.set_channel(1, 200)
        return out

    def test_flush_sends_the_frame_at_once(self) -> None:
        out = self.make()
        out.flush()
        self.assertEqual(len(out.sock.sent), 1)

    def test_flush_respects_min_gap(self) -> None:
        out = self.make()
        out.flush()
        out.flush()
        self.assertEqual(len(out.sock.sent), 1)
        out._last_send_at -= dmx_output.FLUSH_MIN_GAP_SEC
        out.flush()
        self.assertEqual(len(out.sock.sent), 2)

    def test_flush_wakes_usb_writer(self) -> None:
        out = dmx_output.DirectDmxOutput()
        out.configure({**dmx_output.DEFAULT_OUTPUT_CONFIG, "backend": "enttec_pro"})
        out.flush()
        self.assertTrue(out._wake.is_set())


if __name__ == "__main__":
    unittest.main()
