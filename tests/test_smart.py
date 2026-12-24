"""Smart maker: words -> a Look or Chaser for the rig, and its ws messages."""

from __future__ import annotations

import asyncio
import math
import unittest
from unittest import mock

import app
import auto_dj
import chasers
import fixture_profiles
import looks
import smart

TRUSSES = [{"id": "b", "label": "Stage Back", "depth_m": 1}, {"id": "f1", "label": "FOH 1", "depth_m": 9},
           {"id": "f2", "label": "FOH 2", "depth_m": 7}]


def light(fid, mode, addr, truss, x, universe=1):
    return {"id": fid, "label": fid.upper(), "universe": universe, "start_addr": addr, "mode": mode,
            "truss_id": truss, "x": x, "y": 0.1, "audio_sync": True}


RIG = [
    light("p1", "LEDPAR", 1, "b", 0.1), light("p2", "LEDPAR", 21, "b", 0.5), light("p3", "LEDPAR", 41, "b", 0.9),
    light("q1", "LEDPAR", 61, "f1", 0.2), light("q2", "LEDPAR", 81, "f2", 0.8),
    light("h1", "DIMMER", 101, "f1", 0.5),
    light("m1", "BEAMSD", 121, "b", 0.25), light("m2", "BEAMSD", 141, "b", 0.75),
]


def make(text, reach=lambda *_a: (100, 90)):
    return smart.make(text, RIG, TRUSSES, reach)


def role(channels, fid, name):
    fx = next(f for f in RIG if f["id"] == fid)
    return channels.get(fixture_profiles.base_channel(fx) + fixture_profiles.get(fx["mode"]).roles[name])


def rgb(channels, fid):
    return tuple(role(channels, fid, c) for c in "rgb")


class WordsTests(unittest.TestCase):
    def test_colour_lights_what_can_show_it(self):
        out = make("blue")
        ch = out["entry"]["channels"]
        self.assertEqual(out["kind"], "look")
        self.assertEqual(rgb(ch, "p1"), (0, 0, 255))
        self.assertEqual((role(ch, "h1", "dimmer"), role(ch, "m1", "dimmer")), (0, 0))

    def test_parts_for_different_bars(self):
        ch = make("red foh 1 and blue back 50%")["entry"]["channels"]
        self.assertEqual((rgb(ch, "q1"), rgb(ch, "p1")), ((255, 0, 0), (0, 0, 255)))
        self.assertEqual(role(ch, "p1", "dimmer"), 128)
        self.assertEqual(role(ch, "q1", "dimmer"), 255)
        self.assertEqual(role(ch, "q2", "dimmer"), 0)  # foh 2 was not asked for

    def test_two_colours_stay_on_one_part(self):
        ch = make("red and blue back")["entry"]["channels"]
        self.assertEqual([rgb(ch, i) for i in ("p1", "p2", "p3")], [(255, 0, 0), (0, 0, 255), (255, 0, 0)])

    def test_specific_part_wins_over_the_general_one(self):
        for text in ("blue, red back", "red back, blue"):
            ch = make(text)["entry"]["channels"]
            self.assertEqual((rgb(ch, "p1"), rgb(ch, "q1")), ((255, 0, 0), (0, 0, 255)), text)

    def test_spelling_and_unknown_words(self):
        out = make("purpel zebra lights")
        self.assertEqual(rgb(out["entry"]["channels"], "p1"), smart.COLOURS["purple"])
        self.assertEqual(out["unknown"], ["zebra"])
        self.assertFalse(make("hello there")["ok"])
        for junk in ("", None, 5, "%%%", "and and,,", "999%"):
            self.assertIn("ok", make(junk))

    def test_chaser_settings(self):
        entry = make("slow red chase on the back 128 bpm")["entry"]
        self.assertEqual((entry["sync"], entry["bpm"], entry["beats"], len(entry["steps"])), ("bpm", 128.0, 2.0, 3))
        self.assertEqual(make("red chase every 4 beats")["entry"]["beats"], 4.0)

    def test_still_part_holds_through_every_step(self):
        out = make("blue wave back, amber foh 1")
        self.assertEqual(out["kind"], "chaser")
        for step in out["entry"]["steps"]:
            self.assertEqual(rgb(step["channels"], "q1"), smart.COLOURS["amber"])
        self.assertGreater(len({rgb(s["channels"], "p1") for s in out["entry"]["steps"]}), 4)

    def test_heads_are_pointed_or_reported(self):
        ch = make("beams on the podium")["entry"]["channels"]
        self.assertEqual((role(ch, "m1", "pan"), role(ch, "m1", "tilt")), (100, 90))
        out = make("beams on the podium", lambda *_a: None)
        self.assertIsNone(role(out["entry"]["channels"], "m1", "pan"))
        self.assertTrue(any("M1" in note for note in out["notes"]))

    def test_moving_heads_are_marked(self):
        out = make("blue, beams circling")
        self.assertTrue(out["moves"])
        self.assertGreater(len({role(s["channels"], "m1", "pan") for s in out["entry"]["steps"]}), 8)
        self.assertEqual({rgb(s["channels"], "p1") for s in out["entry"]["steps"]}, {(0, 0, 255)})

    def test_long_text_gets_a_tidy_name(self):
        name = make("slow blue wave on the back, warm front, beams on the podium")["entry"]["name"]
        self.assertEqual(name, "Slow blue wave on the back, warm front")

    def test_every_set_can_be_made(self):
        for mood in smart.SETS:
            recipes = smart.set_recipes(mood, RIG, TRUSSES)
            self.assertEqual(len({name for name, _t in recipes}), len(recipes))
            for name, text in recipes:
                out = make(text)
                self.assertTrue(out["ok"], text)
                self.assertEqual(out["unknown"], [], text)

    def test_results_survive_saving(self):
        for text in ("sunset", "rainbow", "beams circle"):
            out = make(text)
            if out["kind"] == "look":
                self.assertEqual(looks.normalize_looks([out["entry"]])[0]["channels"], out["entry"]["channels"])
            else:
                self.assertEqual(chasers.normalize_chasers([out["entry"]])[0]["steps"], out["entry"]["steps"])


class MessageTests(unittest.TestCase):
    def setUp(self):
        for target, value in (("fixtures", RIG), ("trusses", TRUSSES), ("looks", []), ("chasers", [])):
            patch = mock.patch.object(app.state, target, value)
            patch.start()
            self.addCleanup(patch.stop)
        for name in ("save_looks", "save_chasers", "start_chaser", "handle_look_message"):
            fake = mock.AsyncMock() if name in ("start_chaser", "handle_look_message") else mock.Mock()
            patch = mock.patch.object(app, name, fake)
            setattr(self, name, patch.start())
            self.addCleanup(patch.stop)

    def send(self, mtype, **msg):
        return asyncio.run(app.handle_smart_message(mtype, msg))

    def test_check_changes_nothing(self):
        out = self.send("smart_check", text="blue", go=True)
        self.assertTrue(out["ok"])
        self.assertNotIn("entry", out)
        self.assertEqual((app.state.looks, app.state.chasers), ([], []))

    def test_make_saves_and_starts(self):
        self.assertTrue(self.send("smart_make", text="blue", go=True)["started"])
        self.assertEqual(self.send("smart_make", text="blue", go=False)["name"], "Blue 2")
        self.handle_look_message.assert_awaited_once_with("go_look", {"name": "Blue"})
        self.send("smart_make", text="blue chase", go=True)
        self.start_chaser.assert_awaited_once()

    def test_moving_heads_do_not_start(self):
        out = self.send("smart_make", text="beams circle", go=True)
        self.assertTrue(out["ok"] and not out["started"])
        self.start_chaser.assert_not_awaited()

    def test_set_keeps_what_is_there(self):
        first = self.send("smart_set", mood="ocean")
        self.assertEqual(len(first["made"]), len(app.state.looks) + len(app.state.chasers))
        again = self.send("smart_set", mood="ocean")
        self.assertEqual((again["made"], again["known"]), ([], len(first["made"])))
        self.assertFalse(self.send("smart_set", mood=["x"])["ok"])

    def test_full_list(self):
        with mock.patch.object(looks, "MAX_LOOKS", 0):
            self.assertFalse(self.send("smart_make", text="blue")["ok"])

    def test_heads_respect_the_audience_guard(self):
        head = RIG[6]
        cfg = {"hall": {"enabled": True, "guard_audience": True}}
        with mock.patch.object(app.state, "aim_config", app.aim.normalize_config(cfg)):
            self.assertIsNone(app.smart_head(head, "audience", 0, 2))


class AutoDjVarietyTests(unittest.TestCase):
    def test_shapes_stay_inside_their_travel(self):
        for section in auto_dj.STYLES:
            for i in range(200):
                for x in (0.0, 0.3, 0.5, 1.0):
                    pan, tilt = auto_dj.shape(section, i / 10, 1, x)
                    self.assertLessEqual(max(abs(pan), abs(tilt)), 1.0001, section)

    def test_halves_mirror_each_other(self):
        for section in auto_dj.SHAPES:
            left, right = (auto_dj.shape(section, 1.3, 1, x) for x in (0.2, 0.8))
            self.assertAlmostEqual(left[0], -right[0])
            self.assertAlmostEqual(left[1], right[1])

    def test_two_colours_across_the_rig_only_when_varied(self):
        dj = auto_dj.AutoDJ()
        dj.style = auto_dj.STYLES["Drop"]
        dj.accent = auto_dj.ACCENTS["Drop"]
        self.assertGreater(math.dist(dj.colour_at(0), dj.colour_at(0.5)), 0.5)
        dj.configure({"variety": False}, [])
        self.assertEqual(dj.colour_at(0), dj.colour_at(0.5))
        self.assertEqual(auto_dj.ACCENTS["Speech"][1], 0)


if __name__ == "__main__":
    unittest.main()
