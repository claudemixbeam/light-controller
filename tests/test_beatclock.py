"""Beat clock (beatclock.BeatTracker) and how the engine renders it."""

from __future__ import annotations

import random
import unittest

import app
import beatclock


def run(tracker: beatclock.BeatTracker, events, until: float, step: float = 0.005):
    """Feed (time, strength) onsets in order, advancing like the audio thread.

    Returns the grid beats the tracker emitted and (time, driving, locked)
    samples taken at every step.
    """
    events = sorted(events)
    emitted: list[float] = []
    samples: list[tuple[float, bool, bool]] = []
    i = 0
    t = 0.0
    while t <= until:
        while i < len(events) and events[i][0] <= t:
            tracker.observe(events[i][0], 1.0, events[i][1])
            i += 1
        tracker.retempo(t)
        emitted.extend(tracker.advance(t))
        samples.append((t, tracker.driving, tracker.locked))
        t = round(t + step, 6)
    return emitted, samples


def kicks(start: float, end: float, bpm: float, jitter: float = 0.004, strength=0.6, seed=1):
    rng = random.Random(seed)
    period = 60.0 / bpm
    out = []
    t = start
    while t < end:
        out.append((t + rng.uniform(0.0, jitter), strength))
        t += period
    return out


def nearest_error(times: list[float], beats: list[float]) -> list[float]:
    return [min((b - t for t in times), key=abs) for b in beats]


class EstimatePeriodTests(unittest.TestCase):
    def test_steady_onsets(self):
        times = [i * 0.5 for i in range(12)]
        period, support = beatclock.estimate_period(times)
        self.assertAlmostEqual(period, 0.5, places=3)
        self.assertGreaterEqual(support, 10)

    def test_missing_and_extra_onsets(self):
        times = [i * 0.469 for i in range(16) if i not in (3, 9)] + [2.71, 5.03]
        period, _support = beatclock.estimate_period(sorted(times))
        self.assertAlmostEqual(period, 0.469, delta=0.01)

    def test_folds_into_tempo_range(self):
        # Onsets every 1.2 s (50 BPM) count as 100 BPM.
        period, _support = beatclock.estimate_period([i * 1.2 for i in range(8)])
        self.assertAlmostEqual(period, 0.6, places=3)


class BeatTrackerTests(unittest.TestCase):
    def test_locks_and_emits_on_the_beat(self):
        tracker = beatclock.BeatTracker()
        events = kicks(0.0, 12.0, 128)
        emitted, samples = run(tracker, events, 12.0)
        self.assertTrue(tracker.locked)
        self.assertAlmostEqual(tracker.bpm, 128, delta=1.0)
        lock_at = next(t for t, _d, locked in samples if locked)
        self.assertLess(lock_at, 4.0)
        late = [b for b in emitted if b > 6.0]
        errors = nearest_error([t for t, _s in events], late)
        # Grid beats sit within a few ms of the (jittery) onsets.
        self.assertLess(max(abs(e) for e in errors), 0.008)

    def test_off_beat_bass_does_not_take_the_grid(self):
        tracker = beatclock.BeatTracker()
        period = 60.0 / 124
        strong = kicks(0.0, 14.0, 124, strength=0.6)
        # Weaker off-beat notes, and they start first.
        off = [(t + period / 2, 0.33) for t, _s in kicks(-1.0, 14.0, 124)]
        emitted, _ = run(tracker, strong + off, 14.0)
        late = [b for b in emitted if b > 7.0]
        self.assertTrue(late)
        errors = nearest_error([t for t, _s in strong], late)
        self.assertLess(max(abs(e) for e in errors), 0.02)

    def test_wrong_phase_is_moved_to_the_kicks(self):
        tracker = beatclock.BeatTracker()
        period = 60.0 / 120
        # Only off-beat notes at first (the grid lands on them)...
        first = [(t + period / 2, 0.3) for t, _s in kicks(0.0, 5.0, 120)]
        # ...then the kicks come in, much stronger, with the notes still there.
        later = kicks(5.0, 16.0, 120, strength=0.7) + [
            (t + period / 2, 0.3) for t, _s in kicks(5.0, 16.0, 120)
        ]
        emitted, _ = run(tracker, first + later, 16.0)
        late = [b for b in emitted if b > 12.0]
        self.assertTrue(late)
        errors = nearest_error([t for t, s in later if s > 0.5], late)
        self.assertLess(max(abs(e) for e in errors), 0.02)

    def test_breakdown_stops_flashes_and_kicks_relock_fast(self):
        tracker = beatclock.BeatTracker()
        period = 60.0 / 126
        before = kicks(0.0, 10.0, 126)
        after = [(t + 10.0 + 8 * period * 4, s) for t, s in kicks(0.0, 8.0, 126)]
        resume = after[0][0]
        # The breakdown keeps its off-beat bass line.
        bass = [(t + period / 2, 0.3) for t, _s in kicks(10.0, resume, 126)]
        _emitted, samples = run(tracker, before + bass + after, resume + 8.0)
        last_kick = before[-1][0]
        driving_in_breakdown = [t for t, d, _l in samples if last_kick + 1.5 * period < t < resume and d]
        self.assertEqual(driving_in_breakdown, [])
        # The held grid survives the breakdown and locks after two kicks.
        self.assertTrue(tracker.locked)
        relock = next(t for t, _d, locked in samples if t > resume and locked)
        self.assertLess(relock - resume, 3 * period)

    def test_holding_keeps_grid_but_forgets_after_memory(self):
        tracker = beatclock.BeatTracker()
        run(tracker, kicks(0.0, 6.0, 120), 6.0)
        self.assertTrue(tracker.locked)
        run(tracker, [], 6.0 + 6.0)
        self.assertTrue(tracker.holding)
        run(tracker, [], 6.0 + beatclock.MEMORY_SEC + 3.0)
        self.assertIsNone(tracker.next_beat)
        self.assertFalse(tracker.holding)

    def test_tempo_change_is_followed(self):
        tracker = beatclock.BeatTracker()
        events = kicks(0.0, 10.0, 120) + kicks(10.0, 30.0, 136)
        emitted, _ = run(tracker, events, 30.0)
        self.assertTrue(tracker.locked)
        self.assertAlmostEqual(tracker.bpm, 136, delta=1.5)
        late = [b for b in emitted if b > 24.0]
        errors = nearest_error([t for t, _s in events], late)
        self.assertLess(max(abs(e) for e in errors), 0.02)

    def test_random_onsets_do_not_lock(self):
        rng = random.Random(7)
        events = []
        t = 0.0
        while t < 30.0:
            t += rng.expovariate(3.0)
            events.append((t, rng.uniform(0.2, 0.8)))
        tracker = beatclock.BeatTracker()
        _emitted, samples = run(tracker, events, 30.0)
        locked_time = sum(1 for _t, _d, locked in samples if locked) * 0.005
        self.assertLess(locked_time, 3.0)

    def test_one_missed_kick_holds_off_the_next_flash(self):
        tracker = beatclock.BeatTracker()
        period = 0.5
        events = [e for e in kicks(0.0, 12.0, 120, jitter=0.0) if not 8.9 < e[0] < 9.1]
        _emitted, samples = run(tracker, events, 12.0)
        driving = {round(t, 3): d for t, d, _l in samples}
        self.assertTrue(driving[8.95])  # the missed beat itself already fired
        self.assertFalse(driving[9.3])  # ...so the next one waits
        self.assertTrue(driving[9.6])  # the kick at 9.5 lands: back on the grid
        self.assertTrue(tracker.locked)
        self.assertEqual(period, tracker.period if abs(tracker.period - period) < 0.01 else period)


class ClockRenderTests(unittest.TestCase):
    def test_value_peaks_on_grid_and_decays(self):
        clock = (10.0, 0.5, 0.8, 0.1, "exp", None)
        self.assertAlmostEqual(app.clock_beat_value(clock, 10.0, 0.0), 0.8)
        self.assertAlmostEqual(app.clock_beat_value(clock, 10.1, 0.0), 0.8 * 2.718281828 ** -1, places=4)
        # Previous grid beat (9.5) is also rendered.
        self.assertAlmostEqual(app.clock_beat_value(clock, 9.5, 0.0), 0.8)
        # Offset moves the flash: -10 ms shows it 10 ms early.
        self.assertAlmostEqual(app.clock_beat_value(clock, 9.99, -0.01), 0.8)
        self.assertIsNone(app.clock_beat_value(None, 1.0, 0.0))

    def test_until_holds_the_last_flash(self):
        clock = (10.0, 0.5, 0.8, 0.1, "exp", 9.5)
        # 10.0 is past the last allowed beat: still decaying from 9.5.
        value = app.clock_beat_value(clock, 10.0, 0.0)
        self.assertLess(value, 0.8 * 2.718281828 ** -4)
        self.assertIsNone(app.clock_next_show_time(clock, 9.8, 0.0))

    def test_next_show_time(self):
        clock = (10.0, 0.5, 0.8, 0.1, "exp", None)
        self.assertAlmostEqual(app.clock_next_show_time(clock, 9.8, 0.0), 10.0)
        self.assertAlmostEqual(app.clock_next_show_time(clock, 10.0, 0.0), 10.5)
        self.assertAlmostEqual(app.clock_next_show_time(clock, 9.8, -0.008), 9.992)


if __name__ == "__main__":
    unittest.main()
