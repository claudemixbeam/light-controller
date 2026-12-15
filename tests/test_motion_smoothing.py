"""Moving-head pan/tilt must glide, not lurch, when audio envelopes jump."""

import math
import unittest

import app

FRAME = app.DMX_FRAME_SEC
MOVING = {
    "id": "mh", "label": "Beam", "universe": 1, "start_addr": 1,
    "mode": "MOVING", "truss_id": "t", "x": 0.2, "y": 0.1, "audio_sync": True,
}


class MotionSmoothingTests(unittest.TestCase):
    _ATTRS = ("bass", "mid", "high", "beat", "mh_energy", "mh_bass",
              "mh_pan_range", "mh_tilt_range")

    def setUp(self):
        self._saved = {name: getattr(app.state, name) for name in self._ATTRS}
        app.state.mh_pan_range = 75
        app.state.mh_tilt_range = 52
        app.state.mh_energy = None
        app.state.mh_bass = None

    def tearDown(self):
        for name, value in self._saved.items():
            setattr(app.state, name, value)

    def _pan_tilt(self, phase):
        values = app.current_look_values(MOVING, 0, phase)
        return values[5] * 255, values[6] * 255

    def _run(self, smoothed, seconds=4.0):
        """Kick every 0.48 s: bass/mid jump to 1 then decay. Max step per frame."""
        phase = 0.0
        last = None
        worst_pan = worst_tilt = 0.0
        for frame in range(int(seconds / FRAME)):
            t = frame * FRAME
            since_kick = t % 0.48
            app.state.bass = math.exp(-since_kick / 0.12)
            app.state.mid = 0.2 + 0.6 * math.exp(-since_kick / 0.2)
            phase += FRAME * 1.2
            if smoothed:
                app.update_motion_envelopes(FRAME)
            pan, tilt = self._pan_tilt(phase)
            if last is not None and frame > 50:
                worst_pan = max(worst_pan, abs(pan - last[0]))
                worst_tilt = max(worst_tilt, abs(tilt - last[1]))
            last = (pan, tilt)
        return worst_pan, worst_tilt

    def test_kicks_no_longer_yank_tilt_or_pan(self):
        raw_pan, raw_tilt = self._run(smoothed=False)
        app.state.mh_energy = None
        app.state.mh_bass = None
        pan, tilt = self._run(smoothed=True)
        # Raw envelopes jump the head ~20 bytes (~21 degrees) in one frame.
        self.assertGreaterEqual(raw_tilt, 15)
        self.assertLessEqual(tilt, 4)
        self.assertLessEqual(pan, 3)
        self.assertLess(pan, raw_pan)

    def test_unstarted_envelopes_fall_back_to_raw(self):
        app.state.bass = 0.6
        app.state.mid = 0.8
        values = app.current_look_values(MOVING, 0, 0.7)
        energy = max(0.10, 0.8 * 0.55 + 0.6 * 0.25)
        pan = int(128 + 75 * energy * math.sin(0.7))
        self.assertEqual(round(values[5] * 255), pan)

    def test_envelopes_converge_to_steady_audio(self):
        app.state.bass = 0.5
        app.state.mid = 0.4
        app.state.mh_energy = 0.1
        app.state.mh_bass = 0.0
        for _ in range(int(6.0 / FRAME)):
            app.update_motion_envelopes(FRAME)
        self.assertAlmostEqual(app.state.mh_energy, app.mh_raw_energy(), places=3)
        self.assertAlmostEqual(app.state.mh_bass, 0.5, places=3)

    def test_energy_falls_slower_than_it_rises(self):
        app.state.mh_energy = 0.1
        app.state.bass, app.state.mid = 1.0, 1.0
        app.update_motion_envelopes(0.2)
        rise = app.state.mh_energy - 0.1
        app.state.mh_energy = 0.8
        app.state.bass, app.state.mid = 0.0, 0.0
        app.update_motion_envelopes(0.2)
        fall = 0.8 - app.state.mh_energy
        self.assertGreater(rise / 0.7, fall / 0.7)

    def test_motion_channels_are_pan_and_tilt_of_moving_heads(self):
        fixtures = [
            dict(MOVING, start_addr=1),
            dict(MOVING, id="b", universe=2, start_addr=6),
            {"id": "w", "mode": "DRGBW", "universe": 1, "start_addr": 10},
        ]
        self.assertEqual(
            app.moving_head_motion_channels(fixtures), {1, 2, 518, 519}
        )


class MotionDeadBandTests(unittest.IsolatedAsyncioTestCase):
    async def test_engine_pan_steps_of_one_byte_reach_qlc(self):
        sent = []

        class Ws:
            async def send(self, message):
                sent.append(message)

        bridge = app.QlcBridge()
        bridge.ws = Ws()
        pan = 1
        motion = app.moving_head_motion_channels([MOVING])
        app.state.manual_channels.pop((1, pan), None)
        try:
            for value in (120, 121, 122):
                await bridge.set_channels([(pan, value)], aim_channels=motion)
                bridge._last_send_at[pan] = 0.0
            self.assertEqual(sent, ["CH|1|120", "CH|1|121", "CH|1|122"])
        finally:
            app.state.channels.pop(pan, None)


if __name__ == "__main__":
    unittest.main()
