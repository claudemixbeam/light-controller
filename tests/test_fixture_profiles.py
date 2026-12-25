"""Real fixture profiles from config/fixtures/*.R20 (hall's SANDY beam + LED par)."""

from __future__ import annotations

import unittest
from unittest import mock

import aim
import app
import fixture_profiles
import nodegraph


def beam(**overrides):
    fx = {
        "id": "fx_beam", "label": "Beam", "universe": 1, "start_addr": 1,
        "mode": "BEAMSD", "truss_id": "truss_1", "x": 0.5, "y": 0.12, "audio_sync": True,
    }
    fx.update(overrides)
    return fx


def par(**overrides):
    fx = {
        "id": "fx_par", "label": "Par", "universe": 2, "start_addr": 19,
        "mode": "LEDPAR", "truss_id": "truss_1", "x": 0.5, "y": 0.12, "audio_sync": True,
    }
    fx.update(overrides)
    return fx


def dimmer(**overrides):
    fx = {
        "id": "fx_dim", "label": "Can", "universe": 1, "start_addr": 201,
        "mode": "DIMMER", "truss_id": "truss_1", "x": 0.5, "y": 0.12, "audio_sync": True,
    }
    fx.update(overrides)
    return fx


class ParseTests(unittest.TestCase):
    def test_beam_r20_layout(self):
        profile = fixture_profiles.get("BEAMSD")
        self.assertEqual(profile.width, 18)
        self.assertTrue(profile.moving)
        self.assertFalse(profile.has_color)
        # DMX 3 dimmer, 12/13 pan + fine, 14/15 tilt + fine (0-based offsets).
        self.assertEqual(
            profile.roles,
            {"dimmer": 2, "pan": 11, "pan_fine": 12, "tilt": 13, "tilt_fine": 14},
        )
        holds = dict(profile.defaults)
        self.assertEqual(holds[1], 255)  # shutter open
        self.assertEqual(holds[10], 50)  # focus ON value
        self.assertEqual(holds[16], 0)  # reset never fired
        self.assertEqual(holds[17], 0)  # lamp channel idle

    def test_par_r20_layout(self):
        profile = fixture_profiles.get("ledpar")
        self.assertEqual(profile.width, 8)
        self.assertFalse(profile.moving)
        self.assertEqual(profile.roles, {"dimmer": 0, "r": 4, "g": 5, "b": 6, "w": 7})
        self.assertEqual(dict(profile.defaults), {1: 0, 2: 0, 3: 0})

    def test_unknown_mode_falls_back_to_drgbw(self):
        self.assertEqual(fixture_profiles.get("NOPE").key, "DRGBW")
        self.assertEqual(app.fixture_channel_width("NOPE"), 5)

    def test_builtin_widths_unchanged(self):
        for mode, width in app.FIXTURE_CHANNEL_WIDTHS.items():
            self.assertEqual(app.fixture_channel_width(mode), width)
        self.assertEqual(app.fixture_channel_width("BEAMSD"), 18)
        self.assertEqual(app.fixture_channel_width("LEDPAR"), 8)

    def test_bad_r20_raises(self):
        with self.assertRaises(ValueError):
            fixture_profiles.parse_r20("NAME \"x\"\n")


class RenderTests(unittest.TestCase):
    def test_par_channels(self):
        out = dict(nodegraph.fixture_channels_from_values(par(), (1.0, 1.0, 0.5, 0.0, 0.2, 0.5, 0.5)))
        base = 512 + 19
        self.assertEqual(sorted(out), list(range(base, base + 8)))
        self.assertEqual(out[base], 255)  # dimmer
        self.assertEqual(out[base + 1], 0)  # shutter: no strobe
        self.assertEqual(out[base + 2], 0)  # colour preset: off
        self.assertEqual(out[base + 4], 255)  # red
        self.assertEqual(out[base + 5], 128)  # green
        self.assertEqual(out[base + 6], 0)  # blue
        self.assertEqual(out[base + 7], 51)  # white

    def test_beam_16bit_pan_tilt(self):
        out = dict(nodegraph.fixture_channels_from_values(beam(), (0.5, 0, 0, 0, 0, 0.5, 0.25)))
        self.assertEqual(sorted(out), list(range(1, 19)))
        self.assertEqual(out[2], 255)  # shutter open
        self.assertEqual(out[3], 128)  # dimmer
        self.assertEqual((out[12], out[13]), fixture_profiles.split16(0.5))
        self.assertEqual((out[14], out[15]), fixture_profiles.split16(0.25))
        self.assertEqual(out[1], 0)  # colour wheel home (open)

    def test_dimmer_writes_only_its_one_channel(self):
        out = nodegraph.fixture_channels_from_values(dimmer(), (0.5, 1.0, 0.0, 0.0, 1.0, 0.5, 0.5))
        self.assertEqual(out, [(201, 128)])
        look = app.compute_fixture_channels(dimmer(), 0, 0.0)
        self.assertEqual([channel for channel, _ in look], [201])

    def test_split16(self):
        self.assertEqual(fixture_profiles.split16(0.0), (0, 0))
        self.assertEqual(fixture_profiles.split16(1.0), (255, 255))
        self.assertEqual(fixture_profiles.split16(float("nan")), (0, 0))

    def test_sound_look_moves_beam_with_fraction(self):
        values = app.current_look_values(beam(), 0, 0.37)
        self.assertEqual(len(values), 7)
        out = dict(app.compute_fixture_channels(beam(), 0, 0.37))
        self.assertIn(13, out)  # pan fine written
        self.assertIn(15, out)  # tilt fine written


class EngineHelperTests(unittest.TestCase):
    def test_motion_channels_include_fine(self):
        self.assertEqual(app.moving_head_motion_channels([beam()]), {12, 13, 14, 15})
        self.assertEqual(app.moving_head_motion_channels([par()]), set())

    def test_all_white_beam_opens_shutter_and_skips_pan(self):
        frame = dict(app.all_white_frame([beam()], {1}, 255))
        self.assertEqual(frame[3], 255)
        self.assertEqual(frame[2], 255)
        for channel in (12, 13, 14, 15):
            self.assertNotIn(channel, frame)

    def test_all_white_par(self):
        channels = app.all_white_channels_for_fixture(par())
        base = 512 + 19
        self.assertEqual(channels, (base, base + 4, base + 5, base + 6, base + 7))

    def test_dimmer_profile(self):
        profile = fixture_profiles.get("dimmer")
        self.assertEqual(profile.key, "DIMMER")
        self.assertEqual(app.fixture_channel_width("DIMMER"), 1)
        self.assertFalse(profile.moving)
        self.assertFalse(profile.has_color)
        self.assertEqual(profile.to_json()["tint"], [255, 176, 96])
        self.assertIsNone(fixture_profiles.get("BEAMSD").to_json()["tint"])
        self.assertEqual(app.all_white_channels_for_fixture(dimmer()), (201,))
        self.assertTrue(nodegraph._matches_target("washes", dimmer(), 0))
        fixtures = app.normalize_fixtures([dimmer(start_addr=512)], [{"id": "truss_1", "y": 0.12}])
        self.assertEqual(fixtures[0]["start_addr"], 512)

    def test_heads_target(self):
        self.assertTrue(nodegraph._matches_target("heads", beam(), 0))
        self.assertFalse(nodegraph._matches_target("heads", par(), 0))
        self.assertTrue(nodegraph._matches_target("washes", par(), 0))

    def test_normalize_clamps_start_to_fit_18_channels(self):
        fixtures = app.normalize_fixtures([beam(start_addr=510)], [{"id": "truss_1", "y": 0.12}])
        self.assertEqual(fixtures[0]["start_addr"], 495)
        self.assertEqual(fixtures[0]["mode"], "BEAMSD")

    def test_focus_kept_only_when_known(self):
        trusses = [{"id": "truss_1", "y": 0.12}]
        kept = app.normalize_fixtures([par(truss_id="truss_1", focus="Podium")], trusses)
        self.assertEqual(kept[0]["focus"], "podium")
        dropped = app.normalize_fixtures([par(truss_id="truss_1", focus="ceiling")], trusses)
        self.assertNotIn("focus", dropped[0])

    def test_snapshot_lists_profiles(self):
        keys = {p["key"] for p in app.get_full_snapshot()["fixture_profiles"]}
        self.assertTrue({"RGB", "DRGBW", "MOVING", "DIMMER", "BEAMSD", "LEDPAR"} <= keys)


class AimTests(unittest.TestCase):
    def test_aim_writes_beam_pan_tilt_channels(self):
        state = aim.AimState()
        state.set("click", 0.2, 0.8)
        layer = aim.AimLayer()
        updates = [(3, 200), (12, 10), (14, 20)]
        result = dict(
            layer.apply(updates, state, [beam()], [{"id": "truss_1", "y": 0.12}],
                        aim.normalize_config({}), 0.02)
        )
        self.assertEqual(result[3], 200)  # dimmer untouched
        self.assertNotIn(1, result)  # colour wheel never written by Aim
        self.assertEqual(layer.last_channels, {12, 13, 14, 15})
        self.assertEqual(aim.pan_tilt_channels(beam()), (12, 14))


class FoundTypeTests(unittest.TestCase):
    """Types saved by Find lights (config/light_types.json)."""

    GOOD = {"key": "PAR", "label": "7ch Par", "width": 3, "roles": {"dimmer": 0, "r": 1},
            "holds": [[2, 0]], "channels": ["Dimmer", "Red", "Strobe"]}

    def setUp(self):
        patcher = mock.patch.dict(fixture_profiles._registry)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_round_trip(self):
        types = fixture_profiles.normalize_types([self.GOOD])
        self.assertEqual(fixture_profiles.types_to_json(types), [self.GOOD])

    def test_broken_types_are_dropped(self):
        for change in ({"key": "a b"}, {"key": None}, {"label": ""}, {"width": 0}, {"width": True}, {"width": 600},
                       {"roles": {}}, {"roles": {"laser": 0}}, {"roles": {"dimmer": 3}}, {"roles": {"r": 0, "g": 0}},
                       {"roles": {"dimmer": 0, "pan": 1}}, {"roles": {"dimmer": 0, "pan_fine": 1}},
                       {"holds": [[2]]}, {"holds": [[2, 256]]}, {"holds": [[0, 1]]}, {"holds": [["2", 0]]},
                       {"channels": ["Dimmer"]}, {"channels": None}):
            with self.subTest(change=change):
                self.assertEqual(fixture_profiles.normalize_types([{**self.GOOD, **change}]), [])
        for junk in (None, {}, "x", [None, 3, []]):
            self.assertEqual(fixture_profiles.normalize_types(junk), [])
        self.assertEqual(len(fixture_profiles.normalize_types([self.GOOD, self.GOOD])), 1)

    def test_never_replaces_another_mode(self):
        rgb = fixture_profiles.normalize_types([{**self.GOOD, "key": "RGB"}])
        self.assertEqual(len(fixture_profiles.register_found(rgb)), 1)
        self.assertEqual(fixture_profiles.get("RGB").source, "builtin")
        first = fixture_profiles.add_found(rgb[0])
        self.assertEqual((first.key, fixture_profiles.add_found(rgb[0]).key), ("RGB_2", "RGB_3"))
        self.assertEqual(fixture_profiles.width("RGB_2"), 3)

    def test_name_is_plain_text(self):
        self.assertEqual(fixture_profiles.clean_type_name(' <img "x">\n Par  '), "img x Par")
        self.assertEqual(fixture_profiles.clean_type_name("\u0e44\u0e1f 1"), "\u0e44\u0e1f 1")


if __name__ == "__main__":
    unittest.main()
