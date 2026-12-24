"""The show comes back after an engine crash (show_state.py)."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import app
import chasers
import looks
import show_state
import timeline


def step(channels):
    return {"channels": channels}


CHASE = {"name": "Chase", "steps": [step({1: 255}), step({2: 255}), step({3: 255})], "bpm": 120.0,
         "beats": 1.0, "fade": 0, "order": "loop", "sync": "music"}


class PlayerMemoryTests(unittest.TestCase):
    def test_chaser_goes_on_from_its_step(self):
        old = chasers.ChaserPlayer()
        old.go(CHASE, {}, 10.0)
        old.frame(10.0)
        old.frame(10.6)
        new = chasers.ChaserPlayer()
        new.resume(CHASE, old.memory(), 500.0)
        # Even with a music clock the position is kept, not started over.
        self.assertEqual(new.frame(500.0, None), old.frame(10.6, None))
        self.assertAlmostEqual(new.pos, old.pos)

    def test_look_finishes_its_fade(self):
        old = looks.LookPlayer()
        old.go({"name": "Warm", "fade_ms": 1000, "channels": {1: 200}}, {1: 0, 9: 50}, {}, 0.0)
        values, _ = old.step(0.5)
        self.assertEqual(values, {1: 100})
        new = looks.LookPlayer()
        new.resume(json.loads(json.dumps(old.memory(0.5))), {1: 100, 9: 50}, 80.0)
        self.assertEqual(new.step(80.25)[0], {1: 150})
        self.assertEqual(new.step(80.5), ({1: 200}, {9}))
        self.assertEqual(new.name, "Warm")

    def test_timeline_continues_where_it_would_have_been(self):
        player = timeline.TimelinePlayer()
        player.mode = "live"
        player.play(0.0, 60_000)
        kept = player.memory(5.0)
        new = timeline.TimelinePlayer()
        new.resume(kept, 100.0, 3.0, {"length_ms": 60_000, "loop": False})
        self.assertEqual((new.state, new.mode, int(new.position(100.0))), ("playing", "live", 8000))
        # Past the end: a loop wraps, a plain show is over.
        new.resume(kept, 100.0, 58.0, {"length_ms": 60_000, "loop": True})
        self.assertEqual(int(new.position(100.0)), 3000)
        new.resume(kept, 100.0, 58.0, {"length_ms": 60_000, "loop": False})
        self.assertEqual(new.state, "stopped")
        # Paused shows do not move.
        player.pause(5.0)
        new.resume(player.memory(9.0), 100.0, 58.0, {"length_ms": 60_000, "loop": False})
        self.assertEqual((new.state, int(new.position(200.0))), ("paused", 5000))


class RestoreTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "show.json"
        self.rig = app.RigState()
        self.rig.audio_available = True

    def reborn(self, now=50.0, wall=None):
        """What a new engine knows after the old one died."""
        memory = show_state.Memory(self.path, clock=lambda: 1000.0)
        self.assertTrue(memory.save(self.rig, 10.0))
        new = app.RigState()
        new.audio_available = True
        text = show_state.Memory(self.path, clock=lambda: wall or 1002.0).restore(new, now)
        return new, text

    def test_blackout_stays_dark(self):
        self.rig.set_audio_enabled(False, blackout=True)
        new, text = self.reborn()
        self.assertFalse(new.audio_enabled)
        self.assertTrue(new.audio_paused_by_blackout)
        self.assertIn("blackout", text)

    def test_blackout_stays_dark_without_an_audio_device(self):
        self.rig.set_audio_enabled(False, blackout=True)
        show_state.Memory(self.path).save(self.rig, 10.0)
        new = app.RigState()
        new.mark_audio_unavailable("no device")
        show_state.Memory(self.path).restore(new, 50.0)
        new.mark_audio_available("Speakers")
        self.assertFalse(new.audio_enabled)
        self.assertTrue(new.audio_paused_by_blackout)

    def test_levels_come_back(self):
        self.rig.master = 0.5
        self.rig.kick_boost = 0.11
        self.rig.set_manual_channel(501, 200)
        self.rig.set_manual_channel(700, 9)
        self.rig.white_universes = {2}
        self.rig.aim.set("follow", 0.4, 0.3)
        new, _ = self.reborn()
        self.assertEqual(new.master, 0.5)
        self.assertEqual(new.kick_boost, 0.11)
        self.assertEqual(new.manual_channels, self.rig.manual_channels)
        self.assertEqual(new.white_universes, {2})
        self.assertEqual(new.aim.snapshot(), self.rig.aim.snapshot())

    def test_running_chaser_comes_back(self):
        with mock.patch.object(app, "load_chasers_from_disk", return_value=[CHASE]):
            self.rig.chasers = [CHASE]
            self.rig.chaser_player.go(CHASE, {}, 1.0)
            new, text = self.reborn()
        self.assertEqual(new.chaser_player.name, "Chase")
        self.assertIn("Chase", text)

    def test_deleted_chaser_is_skipped_and_the_rest_restored(self):
        self.rig.master = 0.4
        self.rig.chaser_player.go(CHASE, {}, 1.0)
        with mock.patch.object(app, "load_chasers_from_disk", return_value=[]):
            new, _ = self.reborn()
        self.assertIsNone(new.chaser_player.name)
        self.assertEqual(new.master, 0.4)

    def test_repeated_crashes_stop_replaying_the_show(self):
        with mock.patch.object(app, "load_chasers_from_disk", return_value=[CHASE]):
            self.rig.chasers = [CHASE]
            self.rig.chaser_player.go(CHASE, {}, 1.0)
            self.rig.master = 0.5
            show_state.Memory(self.path, clock=lambda: 1000.0).save(self.rig, 10.0)
            names = []
            for i in range(4):
                memory = show_state.Memory(self.path, clock=lambda i=i: 1005.0 + i)
                new = app.RigState()
                memory.restore(new, 50.0)
                names.append(new.chaser_player.name)
                self.assertEqual(new.master, 0.5)
                memory.save(self.rig, 51.0)
        self.assertEqual(names, ["Chase", "Chase", None, None])

    def test_fresh_start_and_broken_file_change_nothing(self):
        new = app.RigState()
        self.assertEqual(show_state.Memory(self.path).restore(new, 1.0), "")
        for text in ("", "{", "[]", '{"v": 99}', '{"v": 1, "master": "x", "desk": [[1]], "look": 5, "at": null}'):
            self.path.write_text(text, encoding="utf-8")
            show_state.Memory(self.path).restore(new, 1.0)
            self.assertEqual(new.master, 1.0)
            self.assertEqual(new.manual_channels, {})

    def test_no_path_means_off(self):
        memory = show_state.Memory(None)
        self.assertFalse(memory.save(self.rig, 1.0))
        self.assertEqual(memory.restore(self.rig, 1.0), "")

    def test_only_writes_on_change(self):
        memory = show_state.Memory(self.path)
        self.assertTrue(memory.save(self.rig, 1.0))
        self.assertFalse(memory.save(self.rig, 1.1))
        self.rig.master = 0.3
        self.assertTrue(memory.save(self.rig, 1.2))

    def test_an_old_picture_never_overwrites_a_newer_one(self):
        memory = show_state.Memory(self.path)
        late = memory.picture(self.rig, 1.0)
        self.rig.set_audio_enabled(False, blackout=True)
        memory.save(self.rig, 1.1)
        memory.write(*late)
        self.assertTrue(json.loads(self.path.read_text(encoding="utf-8"))["blackout"])


class BlackoutTests(unittest.IsolatedAsyncioTestCase):
    async def test_blackout_is_on_disk_before_it_is_confirmed(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "show.json"
            seen = []

            async def broadcast(_payload):
                seen.append(json.loads(path.read_text(encoding="utf-8"))["blackout"])

            before = app.state.audio_enabled
            with mock.patch.object(app, "show_memory", show_state.Memory(path)), \
                    mock.patch.object(app.ui_hub, "broadcast", broadcast), \
                    mock.patch.object(app.qlc, "set_channels", mock.AsyncMock()):
                try:
                    await app.blackout_universe(1)
                finally:
                    app.state.set_audio_enabled(before)
            self.assertEqual(seen, [True])

    async def test_blackout_zeroes_a_fader_past_the_last_fixture(self):
        sent = mock.AsyncMock()
        before = app.state.audio_enabled
        with mock.patch.object(app.ui_hub, "broadcast", mock.AsyncMock()), \
                mock.patch.object(app, "blackout_channel_count", return_value=64), \
                mock.patch.object(app.qlc, "set_channels", sent):
            try:
                app.state.set_manual_channel(501, 200)
                await app.blackout_universe(1)
            finally:
                app.state.set_audio_enabled(before)
        self.assertIn((501, 0), sent.call_args.args[0])
        self.assertNotIn((1, 501), app.state.manual_channels)


if __name__ == "__main__":
    unittest.main()
