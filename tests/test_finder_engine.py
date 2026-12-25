"""Find lights inside the engine: safety rules, saving a type, and the DMX frame."""

from __future__ import annotations

import asyncio
import json
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

import app
import chasers
import finder
import fixture_profiles
import looks
import show_state


class FinderEngineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "light_types.json"
        for patcher in (
            mock.patch.object(app, "LIGHT_TYPES_FILE", self.file),
            mock.patch.dict(fixture_profiles._registry),
            mock.patch.multiple(
                app.state, finder=finder.Finder(), finder_owner=None, manual_channels={}, channels={},
                show_channels={}, audio_enabled=False, white_universes=set(), channel_copies=[], copy_sources={},
                look_player=looks.LookPlayer(), chaser_player=chasers.ChaserPlayer(), qlc_connected=True,
                fixtures=[{"id": "p", "label": "Par", "universe": 1, "start_addr": 1, "mode": "RGB",
                           "truss_id": "t", "x": 0.5, "y": 0.1, "audio_sync": True}],
            ),
            mock.patch.object(app.qlc, "set_channels", mock.AsyncMock()),
            mock.patch.object(app.ui_hub, "broadcast", mock.AsyncMock()),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.page = object()

    def send(self, action, **msg):
        msg.setdefault("seq", app.state.finder.seq)
        return asyncio.run(app.handle_finder_message({"type": "finder", "action": action, **msg}, self.page))

    def start(self, **msg):
        error = self.send("start", **{"universe": 1, "block": 512, "avoid": "", **msg})
        self.assertIsNone(error)

    def find_par(self, base=10):
        """Dimmer on ``base``, red on ``base + 1``."""
        f = app.state.finder
        while f.phase == "search":
            self.send("answer", yes={base, base + 1} <= set(f.up_channels()))
        for kind in ("dimmer", "r", "g", "b"):
            self.send("kind", kind=kind)
        while f.phase == "identify":
            self.send("last")

    def test_leaves_used_channels_alone(self):
        app.state.manual_channels[(1, 20)] = 90
        app.state.copy_sources[30] = 1
        with mock.patch.object(app.qlc, "protected_map", return_value={40: 0, 41: None, 600: 1}):
            self.start(avoid="50-52")
            up = set(app.state.finder.up_channels())
        self.assertFalse(up & {1, 2, 3, 20, 30, 40, 41, 50, 51, 52})
        self.assertIn(88, up)

    def test_refuses_during_a_show(self):
        for change, word in (
            ({"audio_enabled": True}, "Audio"), ({"white_universes": {1}}, "White"),
            ({"look_player": types.SimpleNamespace(name="Red")}, "Look"),
            ({"chaser_player": types.SimpleNamespace(chaser={"name": "x"})}, "chaser"),
            ({"timeline_player": types.SimpleNamespace(outputting=lambda: True)}, "timeline"),
            ({"aim": types.SimpleNamespace(mode="click")}, "Aim"),
        ):
            with self.subTest(change=change), mock.patch.multiple(app.state, **change):
                self.assertIn(word, self.send("start", universe=1, block=128, avoid=""))
                self.assertFalse(app.state.finder.active)

    def test_refuses_without_an_output(self):
        with mock.patch.multiple(app.state, qlc_connected=False), \
                mock.patch.object(app.direct_output, "qlc_carries", return_value=True):
            self.assertIn("QLC+", self.send("start", universe=1, block=128, avoid=""))

    def test_bad_start_is_answered(self):
        for msg in ({"universe": 9}, {"universe": "x"}, {"universe": True}, {"avoid": "junk"}, {"avoid": "1-512"}):
            with self.subTest(msg=msg):
                self.assertIsInstance(self.send("start", **{"universe": 1, "block": 128, "avoid": "", **msg}), str)
        self.assertFalse(app.state.finder.active)

    def test_frame_is_laid_over_and_a_show_ends_it(self):
        self.start()
        now = time.monotonic()
        for i in range(60):
            frame = dict(app.finder_frame([(1, 7)], now + i * 0.02))
        self.assertEqual((frame[1], frame[4], frame[512]), (7, 255, 255))
        app.state.audio_enabled = True
        for i in range(60, 140):
            frame = dict(app.finder_frame([(1, 7)], now + i * 0.02))
        self.assertFalse(app.state.finder.active)
        self.assertIn("Audio", app.state.finder.note)
        self.assertEqual(frame, {1: 7})

    def test_save_registers_and_stores_the_type(self):
        self.start()
        self.find_par()
        self.assertEqual(app.state.finder.phase, "review")
        self.assertIsNone(self.send("save", name="Stage par", first=10, width=7))
        self.assertEqual(app.state.finder.phase, "place")
        self.assertEqual(fixture_profiles.width("STAGE_PAR"), 7)
        app.DISK.flush()
        stored = json.loads(self.file.read_text(encoding="utf-8"))
        self.assertEqual([t["key"] for t in stored], ["STAGE_PAR"])
        self.assertIn("STAGE_PAR", [p["key"] for p in app.get_full_snapshot()["fixture_profiles"]])
        del fixture_profiles._registry["STAGE_PAR"]
        app.load_light_types()
        self.assertEqual(fixture_profiles.get("STAGE_PAR").roles, {"dimmer": 0, "r": 1, "g": 2, "b": 3})

    def test_double_save_makes_one_type(self):
        self.start()
        self.find_par()
        seq = app.state.finder.seq
        self.send("save", name="Par", first=10, width=7, seq=seq)
        self.send("save", name="Par", first=10, width=7, seq=seq)
        self.assertEqual([p.key for p in fixture_profiles.found_types()], ["PAR"])

    def test_refused_save_registers_nothing(self):
        self.start()
        self.find_par()
        self.assertIn("name", self.send("save", name="", first=10, width=7))
        self.assertIn("512", self.send("save", name="Par", first="10", width=None))
        self.assertEqual(fixture_profiles.found_types(), [])

    def test_unreadable_types_file_is_kept(self):
        self.file.write_text("{broken", encoding="utf-8")
        app.load_light_types()
        self.assertEqual(len(list(self.file.parent.glob("light_types.json.unreadable-*"))), 1)

    def test_blackout_ends_it_at_once(self):
        self.start(universe=2)
        now = time.monotonic()
        for i in range(60):
            app.finder_frame([], now + i * 0.02)
        with mock.patch.object(app.show_memory, "save"):
            asyncio.run(app.blackout_universe(1))
        self.assertFalse(app.state.finder.active)
        sent = dict(app.qlc.set_channels.call_args.args[0])
        self.assertTrue(all(sent.get(ch) == 0 for ch in range(513, 1025)))
        self.assertEqual(app.finder_frame([], now + 2), [])

    def test_closing_the_page_that_started_it_ends_it(self):
        self.start()
        app.finder_page_closed(object())
        self.assertTrue(app.state.finder.active)
        app.finder_page_closed(self.page)
        self.assertFalse(app.state.finder.active)

    def test_restarted_engine_turns_leftovers_off(self):
        self.start(universe=2, block=32)
        app.finder_frame([], time.monotonic())
        data = json.loads(json.dumps(show_state.capture(app.state, time.monotonic())))
        app.state.finder = finder.Finder()
        now = time.monotonic()
        with mock.patch.object(app.state, "set_audio_enabled"):
            show_state.apply(app.state, data, now, 0.0, False)
        self.assertEqual(app.finder_frame([], now), [(ch, 0) for ch in range(513, 545)])

    def test_answer_after_the_engine_forgot_is_an_error(self):
        self.assertIn("not running", self.send("answer", yes=True))
        self.assertIsNone(self.send("stop"))


if __name__ == "__main__":
    unittest.main()
