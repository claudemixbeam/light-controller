"""Find lights: the question-and-answer search, against simulated lights."""

from __future__ import annotations

import unittest

import finder


class Rig:
    """Lights that show something only when all their needed channels are up."""

    def __init__(self, *lights):
        # (needed channels, {channel: kind})
        self.lights = lights

    def lit(self, up):
        return any(set(needed) <= set(up) for needed, _jobs in self.lights)

    def kind(self, channel):
        for _needed, jobs in self.lights:
            if channel in jobs:
                return jobs[channel]
        return None


def par(base):
    jobs = dict(zip(range(base, base + 7), ("dimmer", "r", "g", "b", "w", "strobe", "nothing")))
    return ({base, base + 1}, jobs)


def beam(base):
    kinds = ("colour", "shutter", "dimmer", "gobo", "nothing", "pan", "pan_fine", "tilt", "tilt_fine")
    return ({base + 1, base + 2}, dict(zip(range(base, base + 9), kinds)))


class FinderCase(unittest.TestCase):
    def setUp(self):
        self.f = finder.Finder()
        self.used: set[int] = set()

    def act(self, action, **msg):
        return self.f.act(action, {"seq": self.f.seq, **msg}, self.used, now=0.0)

    def search(self, rig, limit=60):
        asked = 0
        while self.f.phase == "search":
            up = self.f.up_channels()
            self.act("answer", yes=rig.lit(up))
            asked += 1
            self.assertLess(asked, limit)
        return asked

    def identify(self, rig, first, limit=60):
        """Answer truthfully; another light reacting ends that direction."""
        jobs = next(jobs for _n, jobs in rig.lights if first in jobs)
        while self.f.phase == "identify":
            ch = self.f.channel
            if ch in jobs:
                self.act("kind", kind=jobs[ch])
            elif rig.kind(ch) is not None:
                self.act("last")
            else:
                self.act("kind", kind="nothing")
            limit -= 1
            self.assertGreater(limit, 0)


class SearchTests(FinderCase):
    def test_finds_first_and_last_needed_channel_anywhere(self):
        for base in (1, 2, 63, 64, 65, 127, 128, 200, 300, 505):
            for make in (par, beam):
                if make is beam and base == 505:
                    continue
                with self.subTest(base=base, light=make.__name__):
                    self.f = finder.Finder()
                    rig = Rig(make(base))
                    self.f.start(1, set(), set(), 128, now=0.0)
                    self.search(rig)
                    self.assertEqual(self.f.phase, "identify")
                    self.assertEqual(self.f.lit, (min(rig.lights[0][0]), max(rig.lights[0][0])))

    def test_all_at_once_needs_few_questions(self):
        self.f.start(1, set(), set(), 512, now=0.0)
        self.assertLessEqual(self.search(Rig(par(300))), 1 + 9 + 6)

    def test_nothing_there(self):
        self.f.start(1, set(), set(), 512, now=0.0)
        self.assertEqual(self.search(Rig()), 1)
        self.assertEqual(self.f.phase, "done")

    def test_used_and_avoided_channels_never_come_up(self):
        used, avoid = set(range(1, 101)), {150, 151}
        self.f.start(1, used, avoid, 512, now=0.0)
        self.assertFalse(set(self.f.up_channels()) & (used | avoid))

    def test_no_free_channels(self):
        with self.assertRaises(ValueError):
            self.f.start(1, set(range(1, 513)), set(), 128, now=0.0)

    def test_second_tap_on_the_same_question_is_ignored(self):
        self.f.start(1, set(), set(), 512, now=0.0)
        seq = self.f.seq
        self.f.act("answer", {"seq": seq, "yes": True}, set(), now=0.0)
        up = self.f.up_channels()
        self.f.act("answer", {"seq": seq, "yes": True}, set(), now=0.0)
        self.assertEqual(self.f.up_channels(), up)

    def test_back_undoes_answers(self):
        self.f.start(1, set(), set(), 512, now=0.0)
        up = self.f.up_channels()
        self.act("answer", yes=True)
        self.assertNotEqual(self.f.up_channels(), up)
        self.act("back")
        self.assertEqual(self.f.up_channels(), up)
        self.act("back")  # nothing left: stays put
        self.assertEqual(self.f.phase, "search")


class IdentifyTests(FinderCase):
    def found(self, rig, base):
        self.f.start(1, self.used, set(), 512, now=0.0)
        self.search(rig)
        self.identify(rig, base)

    def test_par_channels(self):
        self.found(Rig(par(10), par(17)), 10)
        self.assertEqual(self.f.phase, "review")
        self.assertEqual((self.f.first, self.f.span), (10, 6))  # the idle 7th does nothing
        profile = self.f.build_type("My par", 10, 7, set())
        self.assertEqual(profile.roles, {"dimmer": 0, "r": 1, "g": 2, "b": 3, "w": 4})
        self.assertEqual((profile.width, profile.label, profile.key), (7, "7ch My par", "MY_PAR"))
        self.assertIn((5, 0), profile.defaults)  # strobe rests at 0
        self.assertEqual(profile.channel_names[5], "Strobe")

    def test_channels_before_the_first_needed_one(self):
        self.found(Rig(beam(100)), 100)
        self.assertEqual((self.f.first, self.f.span), (100, 9))
        profile = self.f.build_type("Beam", 100, 9, set())
        self.assertEqual(profile.roles, {"dimmer": 2, "pan": 5, "pan_fine": 6, "tilt": 7, "tilt_fine": 8})
        self.assertIn((1, 255), profile.defaults)  # shutter stays open

    def test_stops_at_a_patched_light(self):
        self.used = set(range(17, 24))
        self.found(Rig(par(10)), 10)
        self.assertEqual(self.f.phase, "review")
        self.assertLessEqual(self.f.first + self.f.span, 17)

    def test_same_job_twice_is_refused(self):
        self.f.start(1, set(), set(), 512, now=0.0)
        self.search(Rig(par(10)))
        self.act("kind", kind="r")
        with self.assertRaisesRegex(ValueError, "channel 10"):
            self.act("kind", kind="r")
        self.assertEqual(self.f.channel, 11)

    def test_pick_a_channel_again(self):
        self.found(Rig(par(10)), 10)
        self.act("pick", channel=15)
        self.assertEqual((self.f.phase, self.f.channel), ("identify", 15))
        self.act("kind", kind="shutter")
        self.assertEqual(self.f.phase, "review")
        self.assertEqual(self.f.kinds[15], "shutter")

    def test_held_value_is_kept(self):
        self.f.start(1, set(), set(), 512, now=0.0)
        self.search(Rig(beam(100)))
        self.act("value", value=32)
        self.assertEqual(self.f.targets(0.0)[101], 32)
        self.act("kind", kind="shutter")
        self.act("kind", kind="dimmer")
        self.act("last")
        self.act("last")
        self.assertIn((0, 32), self.f.build_type("B", 101, 2, set()).defaults)

    def test_type_must_cover_its_channels_and_stay_off_others(self):
        self.found(Rig(par(10)), 10)
        for first, width, used, text in ((11, 6, set(), "channel 10"), (10, 3, set(), "channel"),
                                         (10, 9, {18}, "18"), (0, 7, set(), "1 to 512"), (510, 7, set(), "1 to 512")):
            with self.subTest(first=first, width=width), self.assertRaisesRegex(ValueError, text):
                self.f.build_type("X", first, width, used)
        with self.assertRaisesRegex(ValueError, "name"):
            self.f.build_type("  ", 10, 7, set())

    def test_nothing_named_is_not_a_light(self):
        self.f.start(1, set(), set(), 512, now=0.0)
        self.search(Rig(par(10)))
        self.act("last")
        self.act("last")
        self.assertEqual(self.f.phase, "review")
        with self.assertRaises(ValueError):
            self.f.build_type("X", 10, 2, set())


class RepeatTests(FinderCase):
    def saved(self, rig, base, width):
        self.f.start(1, self.used, set(), 512, now=0.0)
        self.search(rig)
        self.identify(rig, base)
        self.f.saved(self.f.build_type("Par", base, width, self.used), base)

    def place(self):
        start = self.f.start_addr
        self.used |= set(range(start, start + self.f.width))
        self.act("placed")
        return start

    def test_following_lights_with_a_gap(self):
        self.saved(Rig(par(10)), 10, 7)
        self.assertEqual(self.f.phase, "place")
        self.assertEqual(self.place(), 10)
        self.assertEqual((self.f.phase, self.f.start_addr), ("repeat", 17))
        self.act("answer", yes=False)
        self.assertEqual(self.f.start_addr, 18)
        self.act("answer", yes=True)
        self.assertEqual(self.place(), 18)
        self.assertEqual(self.f.start_addr, 26)  # keeps the 8 channel spacing
        self.act("answer", yes=False)
        self.assertEqual(self.f.phase, "done")

    def test_lit_like_the_first_one(self):
        self.saved(Rig(par(10)), 10, 7)
        up = self.f.targets(0.0)
        self.assertEqual([up.get(ch, 0) for ch in range(10, 17)], [255] * 5 + [0, 0])

    def test_does_not_run_into_a_patched_light(self):
        self.used = set(range(20, 40))
        self.saved(Rig(par(10)), 10, 7)
        self.place()
        self.assertEqual(self.f.phase, "done")

    def test_next_kind_skips_what_is_patched(self):
        self.saved(Rig(par(10)), 10, 7)
        self.place()
        self.act("finish")
        self.act("next")
        self.assertEqual(self.f.phase, "search")
        self.assertFalse(set(self.f.up_channels()) & self.used)

    def test_skip_a_light_without_saving(self):
        rig = Rig(par(10), par(40))
        self.f.start(1, set(), set(), 512, now=0.0)
        self.search(rig)
        self.identify(rig, 10)
        self.act("skip")
        self.search(rig)
        self.assertEqual(self.f.lit, (40, 41))


class OutputTests(FinderCase):
    def run_for(self, start, seconds):
        seen = {}
        steps = int(seconds / 0.02)
        for i in range(steps + 1):
            for ch, value in self.f.frame(start + i * 0.02):
                seen.setdefault(ch, []).append(value)
        return seen

    def test_moves_gently_and_addresses_the_universe(self):
        self.f.start(2, set(), set(), 32, now=0.0)
        seen = self.run_for(0.0, 1.0)
        self.assertEqual(set(seen), set(range(513, 545)))
        values = seen[513]
        self.assertEqual(values[-1], 255)
        self.assertLessEqual(max(b - a for a, b in zip(values, values[1:])), 12)

    def test_stop_ends_at_zero_and_lets_go(self):
        self.f.start(1, set(), set(), 32, now=0.0)
        self.run_for(0.0, 1.0)
        self.f.stop("bye")
        seen = self.run_for(1.02, 2.0)
        self.assertTrue(all(values[-1] == 0 for values in seen.values()))
        self.assertEqual(self.f.frame(5.0), [])
        self.assertEqual(self.f.status()["note"], "bye")

    def test_kill_is_immediate(self):
        self.f.start(1, set(), set(), 32, now=0.0)
        self.run_for(0.0, 1.0)
        self.assertEqual(sorted(self.f.kill("Blackout")), [(ch, 0) for ch in range(1, 33)])
        self.assertEqual(self.f.frame(2.0), [])

    def test_sweep_covers_the_whole_channel(self):
        self.f.start(1, set(), set(), 512, now=0.0)
        self.search(Rig(par(10)))
        seen = self.run_for(0.0, 8.0)
        self.assertLessEqual(min(seen[10][50:]), 5)
        self.assertGreaterEqual(max(seen[10][50:]), 250)

    def test_nobody_answers(self):
        self.f.start(1, set(), set(), 32, now=0.0)
        self.f.frame(finder.IDLE_SEC + 1)
        self.assertEqual(self.f.phase, "off")

    def test_left_over_channels_are_turned_off(self):
        self.f.darken([5, 600, "x", 99999], now=0.0)
        self.assertEqual(self.f.frame(0.1), [(5, 0), (600, 0)])
        self.assertEqual(self.f.lit_channels(), [5, 600])
        self.assertEqual(self.f.frame(60.0), [])


class InputTests(FinderCase):
    def test_avoid_list(self):
        self.assertEqual(finder.parse_channels("5, 10-12  300"), {5, 10, 11, 12, 300})
        self.assertEqual(finder.parse_channels(""), set())
        for bad in ("a", "0", "513", "9-3", "1-", "4--5"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                finder.parse_channels(bad)

    def test_bad_messages_change_nothing(self):
        for action in ("answer", "kind", "nope", "pick", "placed", "value"):
            with self.assertRaises(ValueError):
                self.act(action)
        self.f.start(1, set(), set(), 512, now=0.0)
        self.search(Rig(par(10)))
        for action, msg in (("kind", {"kind": "laser"}), ("kind", {"kind": ["r"]}), ("pick", {"channel": 400}),
                            ("value", {"value": "x"}), ("value", {"value": 999}), ("pick", {"channel": None})):
            with self.subTest(msg=msg), self.assertRaises(ValueError):
                self.act(action, **msg)
        self.assertEqual(self.f.channel, 10)


if __name__ == "__main__":
    unittest.main()
