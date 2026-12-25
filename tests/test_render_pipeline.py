"""Render cache equivalence, repatching and delayed frame scheduling."""
import asyncio
import unittest
from unittest.mock import patch

import app
import auto_dj
import universe_io


class RenderTests(unittest.TestCase):
    def test_rgb_cache_has_frame_scope_and_respects_delays_and_fallbacks(self):
        dj = auto_dj.AutoDJ()
        dj.rendering = True
        dj.limit = 50
        dj.style = (.2, .5, 0, 0, (1., .5, 0.))
        dj.variety = False
        dj.mix = .5
        dj.fallback_channels = {1: 255, 513: 10}
        fixtures = [dict(id=str(i), mode="RGB", x=.25, universe=i+1, start_addr=1)
                    for i in range(3)]
        with patch.multiple(app.state, fixtures=fixtures, dj=dj, audio_enabled=True,
                            beat_wave="ltr", wave_delays={"2": .1}, max_brightness=1.), \
                patch.object(app.state.nodes, "enabled", False), \
                patch.object(app, "wave_beat_bass", side_effect=lambda fx: (fx["id"] == "2", 0)), \
                patch.object(dj, "colour_at", wraps=dj.colour_at) as colour:
            expected = [pair for i, fx in enumerate(fixtures)
                        for pair in app.dj_fixture_channels(fx, i)]
            colour.reset_mock()
            result = app.build_engine_updates(0., 0.)
            self.assertEqual(result, expected)
            self.assertEqual(colour.call_count, 2)
            self.assertEqual([dict(result)[ch] for ch in (1, 513, 1025)], [90, 30, 64])
            dj.limit = 0
            self.assertFalse(any(dict(app.build_engine_updates(.02, 0.)).values()))

    def test_readdress_and_mode_change_refresh_both_masks(self):
        fx = dict(mode="MOVING", universe=1, start_addr=1)
        before = app.patch_channels([fx])
        self.assertEqual(before, ({3}, {1, 2}))
        self.assertIs(app.patch_channels([fx])[1], before[1])
        fx.update(universe=2, start_addr=9)
        self.assertEqual(app.patch_channels([fx]), ({523}, {521, 522}))
        fx["mode"] = "RGB"
        self.assertEqual(app.patch_channels([fx]), ({521, 522, 523}, set()))

    def test_master_matches_rounding_across_level_changes(self):
        frame = [(i+1, i) for i in range(256)]
        for level in (.65, .5, 0., .65):
            self.assertEqual(app.apply_master(frame, [], level, frozenset(range(1,257))),
                             [(ch, round(level*v)) for ch, v in frame])

    def test_unrouted_channels_keep_local_values_without_qlc_history(self):
        router = universe_io.UniverseRouter()
        router.configure({"universes": [{"universe":1, "output":{"plugin":"none"}}]})
        bridge = app.QlcBridge()
        with patch.object(app, "direct_output", router), patch.object(app.state, "channels", {}):
            asyncio.run(bridge.set_channels([(1, 88)], force=True))
            self.assertEqual(app.state.channels[1], 88)
            self.assertEqual(router.frame(1)[0], 88)
            self.assertFalse(bridge.sent_recent)
            self.assertFalse(bridge.last_sent)

    def test_deadlines_after_late_wake_and_slow_render(self):
        self.assertAlmostEqual(app.frame_wakeup(.022, .002, .011), .022)
        self.assertAlmostEqual(app.frame_wakeup(.022, .021, .025), .031)
        self.assertAlmostEqual(app.frame_wakeup(.022, .001, .065), .065)
