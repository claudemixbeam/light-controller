"""Aim in a hall: room bounds, podium, floor heights, bar depths, patterns."""

from __future__ import annotations

import json
import math
import unittest
from pathlib import Path

import aim
import app


HALL_CFG = aim.normalize_config({"hall": {"enabled": True, "guard_audience": True}})
STAGE_CFG = aim.normalize_config({})
CAL = aim.normalize_calibration({})


def mover(**overrides):
    fixture = {
        "id": "beam",
        "label": "Beam",
        "universe": 1,
        "start_addr": 1,
        "mode": "MOVING",
        "truss_id": "back",
        "x": 0.25,
        "audio_sync": True,
    }
    fixture.update(overrides)
    return fixture


TRUSSES = [
    {"id": "back", "label": "Back", "y": 0.1, "depth_m": 0.8},
    {"id": "foh", "label": "FOH", "y": 0.5, "depth_m": 9.0},
]


class HallConfigTests(unittest.TestCase):
    def test_hall_is_off_unless_asked(self):
        self.assertFalse(STAGE_CFG["hall"]["enabled"])
        self.assertEqual(aim.target_bounds(STAGE_CFG), (0.0, 1.0, 0.0, 1.0))
        self.assertEqual(aim.target_z_m(STAGE_CFG, 0.5, 1.4), 0.0)

    def test_app_default_is_the_ubali_hall(self):
        cfg = aim.normalize_config(app.DEFAULT_CONFIG["aim"])
        self.assertTrue(cfg["hall"]["enabled"])
        # Chairs are cleared for some events, so the heads may reach the seating.
        self.assertFalse(cfg["hall"]["guard_audience"])
        self.assertAlmostEqual(aim.target_bounds(cfg)[3], (6.0 + 3.0 + 14.0) / 6.0)

    def test_bad_values_fall_back(self):
        cfg = aim.normalize_config(
            {"spread": "zigzag", "target_height_m": "x", "hall": {"width_m": float("nan"), "enabled": "yes"}}
        )
        self.assertEqual(cfg["spread"], "same")
        self.assertEqual(cfg["target_height_m"], 0.0)
        self.assertEqual(cfg["hall"]["width_m"], aim.DEFAULT_HALL["width_m"])
        self.assertFalse(cfg["hall"]["enabled"])

    def test_bounds_cover_room_and_guard_stops_at_seats(self):
        u_min, u_max, v_min, v_max = aim.target_bounds(HALL_CFG)
        self.assertAlmostEqual(u_min, -0.5)  # 16 m hall around an 8 m stage
        self.assertAlmostEqual(u_max, 1.5)
        self.assertEqual(v_min, 0.0)
        self.assertAlmostEqual(v_max, (6.0 + 3.0) / 6.0)
        open_cfg = aim.normalize_config({"hall": {"enabled": True, "guard_audience": False}})
        self.assertAlmostEqual(aim.target_bounds(open_cfg)[3], (6.0 + 3.0 + 14.0) / 6.0)

    def test_clamp_target_keeps_beams_off_seating(self):
        u, v = aim.clamp_target(HALL_CFG, 0.5, 3.0)
        self.assertAlmostEqual(v, 1.5)


class HallHeightTests(unittest.TestCase):
    def test_floor_heights(self):
        self.assertEqual(aim.target_z_m(HALL_CFG, 0.5, 0.5), 0.0)  # stage deck
        self.assertEqual(aim.target_z_m(HALL_CFG, 0.5, 1.2), -1.0)  # front floor
        self.assertEqual(aim.target_z_m(HALL_CFG, -0.2, 0.5), -1.0)  # beside stage

    def test_podium_aims_at_speaker_height(self):
        pu, pv = aim.podium_uv(HALL_CFG)
        self.assertAlmostEqual(pu, 0.5 - 5.5 / 8.0)
        self.assertAlmostEqual(pv, 7.5 / 6.0)
        self.assertAlmostEqual(aim.target_z_m(HALL_CFG, pu, pv), -1.0 + 1.4)

    def test_target_height_lifts_the_aim_point(self):
        cfg = aim.normalize_config({"hall": {"enabled": True}, "target_height_m": 1.2})
        self.assertAlmostEqual(aim.target_z_m(cfg, 0.5, 0.5), 1.2)
        self.assertAlmostEqual(aim.target_z_m(cfg, 0.5, 1.2), 0.2)

    def test_lower_floor_means_less_tilt_from_down(self):
        head = (0.5, 0.0)
        target = (0.5, 1.4)
        deck = aim.aim_bytes(head, target, CAL, HALL_CFG, 4.5, 0.0)
        floor = aim.aim_bytes(head, target, CAL, HALL_CFG, 4.5, -1.0)
        distance = 1.4 * 6.0
        expected_deck = math.degrees(math.atan2(distance, 4.5))
        expected_floor = math.degrees(math.atan2(distance, 5.5))
        per_byte = CAL["tilt_total_deg"] / 255.0
        self.assertAlmostEqual(CAL["tilt_down_byte"] - deck[1], expected_deck / per_byte)
        self.assertAlmostEqual(CAL["tilt_down_byte"] - floor[1], expected_floor / per_byte)

    def test_forward_point_lands_on_hall_floor(self):
        head = (0.25, 0.8 / 6.0)
        for target in ((0.5, 1.3), (0.1, 1.45), (-0.2, 0.6)):
            z = aim.floor_z_m(HALL_CFG, *target)
            pan, tilt = aim.aim_bytes_raw(head, target, CAL, HALL_CFG, 4.5, z)
            point = aim.forward_floor_point(head, 4.5, CAL, HALL_CFG, pan, tilt)
            self.assertAlmostEqual(point["u"], target[0], places=6)
            self.assertAlmostEqual(point["v"], target[1], places=6)

    def test_out_of_reach_is_reported(self):
        narrow = aim.normalize_calibration({"tilt_total_deg": 90, "tilt_down_byte": 128})
        raw = aim.aim_bytes_raw((0.5, 0.1), (0.5, 3.5), narrow, HALL_CFG, 4.5, -1.0)
        self.assertFalse(aim.in_reach(raw))
        self.assertTrue(aim.in_reach(aim.aim_bytes_raw((0.5, 0.1), (0.5, 0.5), CAL, HALL_CFG, 4.5)))


class BarDepthTests(unittest.TestCase):
    def test_depth_m_places_bars_in_metres(self):
        u, v = aim.plan_position(mover(), TRUSSES, HALL_CFG)
        self.assertAlmostEqual(v, 0.8 / 6.0)
        u, v = aim.plan_position(mover(truss_id="foh"), TRUSSES, HALL_CFG)
        self.assertAlmostEqual(v, 1.5)  # FOH bar over the front floor

    def test_without_depth_m_the_old_mapping_stays(self):
        trusses = [{"id": "back", "label": "Back", "y": 0.12}]
        self.assertAlmostEqual(
            aim.plan_position(mover(), trusses, STAGE_CFG)[1], 0.10 + 0.40 * (0.12 / 0.62)
        )

    def test_app_keeps_depth_m(self):
        trusses = app.normalize_trusses([
            {"id": "a", "label": "A", "y": 0.1, "depth_m": 7.5},
            {"id": "b", "label": "B", "y": 0.2, "depth_m": "bad"},
            {"id": "c", "label": "C", "y": 0.3, "depth_m": -3},
        ])
        self.assertEqual(trusses[0]["depth_m"], 7.5)
        self.assertNotIn("depth_m", trusses[1])
        self.assertEqual(trusses[2]["depth_m"], 0.0)

    def test_shipped_ubali_bars_have_depths(self):
        root = Path(__file__).resolve().parents[1] / "config"
        trusses = json.loads((root / "config.json").read_text())["trusses"]
        self.assertTrue(all("depth_m" in t for t in trusses))
        preset = json.loads((root / "presets.json").read_text())["Ubali Hall"]
        self.assertTrue(all("depth_m" in t for t in preset["trusses"]))


class HallLayerTests(unittest.TestCase):
    def _state(self, u, v):
        state = aim.AimState()
        state.set("click", u, v, aim.target_bounds(HALL_CFG))
        return state

    def test_state_accepts_targets_off_stage(self):
        state = self._state(-0.2, 1.3)
        self.assertAlmostEqual(state.u, -0.2)
        self.assertAlmostEqual(state.v, 1.3)
        clamped = self._state(0.5, 9.0)
        self.assertAlmostEqual(clamped.v, 1.5)

    def test_disabled_head_is_left_alone(self):
        fixture = mover(aim={"enabled": False})
        layer = aim.AimLayer()
        result = layer.apply([(1, 10), (2, 20)], self._state(0.5, 1.2), [fixture], TRUSSES, HALL_CFG, 0.02)
        self.assertEqual(dict(result), {1: 10, 2: 20})
        self.assertEqual(layer.last_channels, set())

    def test_mirror_gives_symmetric_pan(self):
        cfg = aim.normalize_config({"hall": {"enabled": True}, "spread": "mirror"})
        left = mover(id="l", start_addr=1, x=0.25)
        right = mover(id="r", start_addr=20, x=0.75)
        layer = aim.AimLayer()
        state = aim.AimState()
        state.set("click", 0.1, 0.7, aim.target_bounds(cfg))
        values = dict(layer.apply([], state, [left, right], TRUSSES, cfg, 0.0))
        self.assertAlmostEqual(values[1] + values[20], 2 * CAL["pan_center_byte"], delta=1)
        self.assertEqual(values[2], values[21])

    def test_podium_target_reaches_the_bytes(self):
        fixture = mover()
        layer = aim.AimLayer()
        pu, pv = aim.podium_uv(HALL_CFG)
        values = dict(layer.apply([], self._state(pu, pv), [fixture], TRUSSES, HALL_CFG, 0.0))
        head = aim.plan_position(fixture, TRUSSES, HALL_CFG)
        expected = aim.aim_bytes(head, (pu, pv), CAL, HALL_CFG, 4.5, 0.4)
        self.assertEqual(values[1], round(expected[0]))
        self.assertEqual(values[2], round(expected[1]))


if __name__ == "__main__":
    unittest.main()
