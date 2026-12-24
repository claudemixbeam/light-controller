"""Deterministic envelopes only. No audio devices, models or DMX sockets."""
import math
import threading
import unittest
from unittest.mock import patch

import app
import audio_ml
from auto_dj import AutoDJ


class Sections(unittest.TestCase):
    def setUp(self):
        self.dj = AutoDJ()
        self.now = 0

    def feed(self, seconds, bands, **kwargs):
        for _ in range(round(seconds * 50)):
            self.now += .02
            self.dj.step(self.now, *bands, any(bands), **kwargs)
        return self.dj.section

    def test_progression_and_return(self):
        self.assertEqual(self.feed(1, [.28]*3), "Intro")
        self.assertEqual(self.feed(4, [.28]*3), "Verse")
        self.assertEqual(self.feed(1.6, [.18, .85, .9]), "Build")
        self.assertEqual(self.feed(.1, [.98]*3), "Drop")
        self.assertEqual(self.feed(4, [.9]*3), "Chorus")
        self.assertEqual(self.feed(2, [.10]*3), "Breakdown")
        self.assertEqual(self.feed(2, [0]*3), "Breakdown")
        self.assertEqual(self.feed(2, [0]*3), "Silence")
        self.assertGreater(self.dj.mix, .7)
        self.assertEqual(self.feed(.2, [.35]*3), "Intro")

    def test_quiet_start_and_single_hit(self):
        self.feed(7, [0]*3)
        self.assertEqual(self.dj.mix, 0)
        self.feed(6, [.3]*3)
        self.assertEqual(self.feed(.08, [1.]*3), "Verse")
        self.assertEqual(self.feed(.6, [.4]*3, speech=True), "Speech")
        self.assertEqual(self.feed(1, [math.nan]*3, speech=True), "Speech")
        self.assertTrue(math.isfinite(self.dj.fast))

    def test_sensitivity(self):
        self.dj.sensitivity = 0
        self.assertEqual(self.feed(6, [.6]*3), "Verse")
        self.dj.sensitivity = 100
        self.assertEqual(self.feed(2, [.6]*3), "Chorus")

    def test_tag_freshness_and_music_veto(self):
        m = audio_ml.MusicAnalyzer()
        stop = threading.Event()
        m._set_labels(stop, {"speech": .8}, [], 5)
        self.assertTrue(m.speech_dominant(6))
        self.assertFalse(m.speech_dominant(11))
        m._set_labels(stop, {"speech": .8, "music": .85}, [], 11)
        self.assertFalse(m.speech_dominant(12))

    def test_settings(self):
        self.dj.configure(dict(mode="live", delay=-10, sensitivity=500, limit=False, fallback="X"), set())
        self.assertEqual(self.dj.settings(), dict(mode="live", delay=1, sensitivity=100, limit=70, fallback="",
                         adaptive=True, travel=80, personality="Balanced", sync=True, variety=True, venue="", reactions={}))
        self.dj.suspend()
        self.assertEqual(self.dj.mode, "preview")

    def test_beat_boundary_and_adaptation(self):
        self.feed(3.8, [.3]*3)
        self.assertEqual(self.feed(.4, [.3]*3, period=.5, next_beat=4.5), "Intro")
        self.assertEqual(self.feed(.4, [.3]*3, period=.5, next_beat=5), "Verse")
        self.assertEqual(self.dj.status()["confidence"], "Medium")
        self.feed(10, [.3]*3)
        self.assertGreater(self.dj.adjustment, 0)
        self.dj.configure({"adaptive":False}, set())
        self.feed(.5, [.3]*3)
        self.assertEqual(self.dj.adjustment, 0)

    def test_motion_and_genres(self):
        self.dj.position(1, 0, 0)
        self.assertLess(math.hypot(*self.dj.position(1, 200, 200)), 2)
        m = audio_ml.MusicAnalyzer()
        m._set_labels(threading.Event(), {"rock music":.4}, [], 2)
        self.assertEqual(m.dj_genre(3), "Rock")
        self.assertEqual(m.dj_genre(10), "Neutral")
        self.dj.configure({"personality":"Festival"}, set())
        self.feed(7, [.65]*3, genre="EDM")
        strong = self.dj.style[2]
        self.dj.configure({"personality":"Subtle"}, set())
        self.feed(5, [.65]*3, genre="Acoustic")
        self.assertLess(self.dj.style[2], strong / 2)


class FrameTests(unittest.TestCase):
    def setUp(self):
        self.dj = AutoDJ()
        self.fx = dict(mode="MOVING", universe=1, start_addr=1, id="a")
        self.enterContext(patch.multiple(app.state, dj=self.dj, audio_enabled=True,
            audio_available=True, audio_paused_by_blackout=False, audio_hop_at=1., sound_at=1.,
            max_brightness=1., beat_wave="off", fixtures=[self.fx], looks=[]))
        self.enterContext(patch.object(app.state.nodes, "enabled", False))

    def test_preview_and_override(self):
        original = app.compute_fixture_channels(self.fx, 0, 0)
        self.dj.configure({"mode": "preview"}, set())
        app.update_auto_dj(1, .02)
        self.assertEqual(app.compute_fixture_channels(self.fx, 0, 0), original)
        self.dj.configure({"mode": "live"}, set())
        app.update_auto_dj(1, .02)
        self.assertTrue(self.dj.rendering)
        app.state.nodes.enabled = True
        app.update_auto_dj(1, .02)
        self.assertFalse(self.dj.rendering)
        app.state.set_audio_enabled(False, blackout=True)
        self.assertEqual(self.dj.mode, "preview")
        self.assertEqual(app.build_engine_updates(1, 0), [])

    def test_no_latent_live_request(self):
        app.configure_auto_dj({"mode":"live"}, 10)
        self.assertEqual(self.dj.mode, "preview")
        app.state.audio_hop_at = 10
        app.update_auto_dj(10, .02)
        self.assertFalse(self.dj.rendering)
        app.configure_auto_dj({"mode":"live"}, 10)
        app.update_auto_dj(10, .02)
        self.assertTrue(self.dj.rendering)
        app.state.nodes.enabled = True
        app.update_auto_dj(10.1, .02)
        self.assertEqual(self.dj.mode, "preview")

    def test_silence_look_cannot_move_heads_or_exceed_cap(self):
        app.state.looks = [{"name":"Warm", "channels":{1:7, 2:8, 3:255, 4:225, 8:66}}]
        self.dj.configure(dict(mode="live", limit=30, fallback="Warm", delay=1), {"Warm"})
        for i in range(300):
            app.state.audio_hop_at = now = 1 + i*.02
            app.update_auto_dj(now, .02)
        frame = dict(app.compute_fixture_channels(self.fx, 0, 0))
        self.assertEqual((frame[1],frame[2]), (128,140))
        self.assertLessEqual(frame[3], 77)
        self.assertGreater(frame[4], 220)
        self.assertNotIn(8, frame)
        rgb = dict(app.compute_fixture_channels(dict(self.fx, mode="RGB"), 0, 0))
        self.assertLessEqual(max(rgb.values()), 77)
        app.update_auto_dj(now + 2, .02)
        self.assertEqual(self.dj.fallback_channels, {})

    def test_desk_wins(self):
        self.dj.configure(dict(mode="live", limit=0), set())
        app.update_auto_dj(1, .02)
        values = app.build_engine_updates(1, 0)
        self.assertEqual(dict(values)[3], 0)
        app.apply_manual_channels(values, {(1,3):160})
        self.assertEqual(dict(values)[3], 160)
