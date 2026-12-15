"""Pure tests for Aim geometry, smoothing, validation and layering."""

from __future__ import annotations

import json
import math
import time
import unittest
from pathlib import Path

import aim
import fixture_profiles
import app


DEFAULT_CFG = aim.normalize_config({})
DEFAULT_CAL = aim.normalize_calibration({})


def moving_fixture(**overrides):
    fixture = {
        "id": "fx_move",
        "label": "Move",
        "universe": 1,
        "start_addr": 1,
        "mode": "MOVING",
        "truss_id": "truss_1",
        "x": 0.5,
        "y": 0.12,
        "audio_sync": True,
    }
    fixture.update(overrides)
    return fixture


TRUSSES = [{"id": "truss_1", "label": "Back", "y": 0.12}]


class GeometryTests(unittest.TestCase):
    def test_head_directly_above_target_points_down(self):
        pan, tilt = aim.aim_bytes((0.5, 0.3), (0.5, 0.3), DEFAULT_CAL, DEFAULT_CFG)
        self.assertAlmostEqual(pan, DEFAULT_CAL["pan_center_byte"])
        self.assertAlmostEqual(tilt, DEFAULT_CAL["tilt_down_byte"])

    def test_left_and_right_are_symmetric_around_center(self):
        left = aim.aim_bytes((0.5, 0.3), (0.35, 0.7), DEFAULT_CAL, DEFAULT_CFG)
        right = aim.aim_bytes((0.5, 0.3), (0.65, 0.7), DEFAULT_CAL, DEFAULT_CFG)
        center = DEFAULT_CAL["pan_center_byte"]
        self.assertAlmostEqual(left[0] + right[0], center * 2.0)
        self.assertLess(left[0], center)
        self.assertGreater(right[0], center)
        self.assertAlmostEqual(left[1], right[1])

    def test_invert_pan_mirrors_pan(self):
        left = aim.aim_bytes((0.5, 0.3), (0.35, 0.7), DEFAULT_CAL, DEFAULT_CFG)
        inverted_cal = aim.normalize_calibration({"invert_pan": True})
        inverted = aim.aim_bytes((0.5, 0.3), (0.35, 0.7), inverted_cal, DEFAULT_CFG)
        center = DEFAULT_CAL["pan_center_byte"]
        self.assertAlmostEqual(left[0] + inverted[0], center * 2.0)
        self.assertAlmostEqual(left[1], inverted[1])

    def test_invert_tilt_mirrors_tilt(self):
        normal = aim.aim_bytes((0.5, 0.3), (0.55, 0.5), DEFAULT_CAL, DEFAULT_CFG)
        inverted_cal = aim.normalize_calibration({"invert_tilt": True})
        inverted = aim.aim_bytes((0.5, 0.3), (0.55, 0.5), inverted_cal, DEFAULT_CFG)
        down = DEFAULT_CAL["tilt_down_byte"]
        self.assertAlmostEqual(normal[0], inverted[0])
        self.assertAlmostEqual(normal[1] + inverted[1], down * 2.0)

    def test_pan_and_tilt_clamp_to_byte_range(self):
        narrow_pan = aim.normalize_calibration({"pan_total_deg": 90})
        low_pan, _ = aim.aim_bytes((0.5, 0.3), (0.0, 0.3), narrow_pan, DEFAULT_CFG)
        high_pan, _ = aim.aim_bytes((0.5, 0.3), (1.0, 0.3), narrow_pan, DEFAULT_CFG)
        self.assertEqual(low_pan, 0.0)
        self.assertEqual(high_pan, 255.0)

        low_tilt_cfg = dict(DEFAULT_CFG, truss_height_m=0.5)
        low_tilt_cal = aim.normalize_calibration({"tilt_total_deg": 30})
        _, low_tilt = aim.aim_bytes((0.5, 0.3), (1.0, 0.7), low_tilt_cal, low_tilt_cfg)
        self.assertEqual(low_tilt, 0.0)

        high_tilt_cal = aim.normalize_calibration(
            {"tilt_total_deg": 30, "invert_tilt": True}
        )
        _, high_tilt = aim.aim_bytes((0.5, 0.3), (1.0, 0.7), high_tilt_cal, low_tilt_cfg)
        self.assertEqual(high_tilt, 255.0)

    def test_plan_position_uses_truss_row_and_overrides(self):
        fixture = moving_fixture()
        u, v = aim.plan_position(fixture, TRUSSES, DEFAULT_CFG)
        self.assertAlmostEqual(u, 0.5)
        self.assertAlmostEqual(v, 0.10 + 0.40 * (0.12 / 0.62))

        overridden = moving_fixture(aim={"plan_u": 0.2, "plan_v": 0.8})
        self.assertEqual(aim.plan_position(overridden, TRUSSES, DEFAULT_CFG), (0.2, 0.8))

        no_truss = moving_fixture(truss_id="missing")
        self.assertAlmostEqual(aim.plan_position(no_truss, TRUSSES, DEFAULT_CFG)[1], 0.15)


class HeadHeightTests(unittest.TestCase):
    def test_resolution_order(self):
        cfg = aim.normalize_config({"truss_height_m": 4.5})
        truss = [{"id": "truss_1", "height_m": 5.0}]
        fixture = moving_fixture(aim={"height_m": 3.2})
        self.assertEqual(aim.head_height_m(fixture, truss, cfg), 3.2)
        self.assertEqual(aim.head_height_m(moving_fixture(), truss, cfg), 5.0)
        self.assertEqual(aim.head_height_m(moving_fixture(), TRUSSES, cfg), 4.5)

    def test_bad_values_fall_through_and_clamp(self):
        cfg = aim.normalize_config({"truss_height_m": 4.5})
        truss = [{"id": "truss_1", "height_m": "garbage"}]
        for bad in (None, "x", float("nan"), float("inf"), float("-inf"), True):
            fixture = moving_fixture(aim={"height_m": bad})
            self.assertEqual(aim.head_height_m(fixture, truss, cfg), 4.5, bad)

        low = moving_fixture(aim={"height_m": 0.1})
        high = moving_fixture(aim={"height_m": 99})
        self.assertEqual(aim.head_height_m(low, TRUSSES, cfg), 0.3)
        self.assertEqual(aim.head_height_m(high, TRUSSES, cfg), 30.0)
        low_truss = [{"id": "truss_1", "height_m": 0.1}]
        high_truss = [{"id": "truss_1", "height_m": 99}]
        self.assertEqual(aim.head_height_m(moving_fixture(), low_truss, cfg), 0.3)
        self.assertEqual(aim.head_height_m(moving_fixture(), high_truss, cfg), 30.0)

    def test_normalize_calibration_height(self):
        self.assertIsNone(aim.normalize_calibration({})["height_m"])
        self.assertEqual(
            aim.normalize_calibration({"height_m": 2.5})["height_m"], 2.5
        )
        self.assertEqual(
            aim.normalize_calibration({"height_m": 0})["height_m"], 0.3
        )
        self.assertEqual(
            aim.normalize_calibration({"height_m": 100})["height_m"], 30.0
        )
        for bad in ("x", None, float("nan"), float("inf"), True):
            self.assertIsNone(
                aim.normalize_calibration({"height_m": bad})["height_m"], bad
            )


class ForwardFloorPointTests(unittest.TestCase):
    CFG = aim.normalize_config({})
    HEAD = (0.5, 0.3)

    def test_round_trip_with_height_and_inversion(self):
        targets = ((0.5, 0.3), (0.35, 0.7), (0.5, 0.1), (0.95, 0.95))
        for height in (0.5, 3.0, 4.5, 9.0):
            for invert_pan in (False, True):
                for invert_tilt in (False, True):
                    cal = aim.normalize_calibration({
                        "invert_pan": invert_pan,
                        "invert_tilt": invert_tilt,
                        "tilt_down_byte": 25.0 if invert_tilt else 230.0,
                    })
                    for target in targets:
                        msg = (height, invert_pan, invert_tilt, target)
                        pan, tilt = aim.aim_bytes(
                            self.HEAD, target, cal, self.CFG, height
                        )
                        point = aim.forward_floor_point(
                            self.HEAD, height, cal, self.CFG, pan, tilt
                        )
                        self.assertTrue(point["hit"], msg)
                        self.assertAlmostEqual(
                            point["u"], target[0], delta=0.01, msg=msg
                        )
                        self.assertAlmostEqual(
                            point["v"], target[1], delta=0.01, msg=msg
                        )

    def test_two_heads_at_different_heights_hit_one_spot(self):
        target = (0.88, 0.67)
        head_v = 0.10 + 0.40 * (0.12 / 0.62)
        results = []
        for head_u, height in ((0.18, 4.5), (0.82, 3.0)):
            head = (head_u, head_v)
            pan, tilt = aim.aim_bytes(
                head, target, DEFAULT_CAL, self.CFG, height
            )
            point = aim.forward_floor_point(
                head, height, DEFAULT_CAL, self.CFG, pan, tilt
            )
            self.assertTrue(point["hit"])
            self.assertAlmostEqual(point["u"], target[0], delta=0.01)
            self.assertAlmostEqual(point["v"], target[1], delta=0.01)
            results.append((pan, tilt))
        self.assertNotEqual(results[0], results[1])

    def test_past_vertical_flips_and_horizon_is_a_miss(self):
        past = aim.forward_floor_point(
            self.HEAD, 3.0, DEFAULT_CAL, self.CFG, 128.0, 10.0
        )
        self.assertFalse(past["hit"])
        self.assertGreater(past["range_m"], 0.0)
        self.assertTrue(math.isfinite(past["u"]))
        self.assertTrue(math.isfinite(past["v"]))
        self.assertTrue(math.isfinite(past["throw_m"]))

        tilt_at_clamp = (
            DEFAULT_CAL["tilt_down_byte"]
            - 88.0 / (DEFAULT_CAL["tilt_total_deg"] / 255.0)
        )
        horizon = aim.forward_floor_point(
            self.HEAD, 3.0, DEFAULT_CAL, self.CFG, 128.0, tilt_at_clamp
        )
        self.assertFalse(horizon["hit"])
        self.assertAlmostEqual(
            horizon["range_m"], 3.0 * math.tan(math.radians(88.0))
        )

        for bad in (float("nan"), float("inf"), float("-inf"), -50.0, 900.0):
            point = aim.forward_floor_point(
                self.HEAD, 3.0, DEFAULT_CAL, self.CFG, bad, bad
            )
            for key in ("u", "v", "range_m", "throw_m"):
                self.assertTrue(math.isfinite(point[key]), (bad, key))


class LegacyVectorTests(unittest.TestCase):
    def test_old_config_without_height_produces_same_bytes(self):
        cases = (
            ((0.5, 0.3), (0.5, 0.3), 128.0, 230.0),
            (
                (0.5, 0.3),
                (0.35, 0.7),
                115.45539249971317,
                200.90451783384512,
            ),
            (
                (0.18, 0.1774193548387097),
                (0.88, 0.67),
                157.36111426325007,
                178.43358735262186,
            ),
            (
                (0.5, 0.2),
                (0.75, 0.7),
                143.9091985539349,
                193.44727951044163,
            ),
            (
                (0.1, 0.5),
                (0.9, 0.1),
                180.2070213536922,
                176.50587949348133,
            ),
        )
        old_cal = {k: v for k, v in DEFAULT_CAL.items() if k != "height_m"}
        for head, target, expected_pan, expected_tilt in cases:
            pan, tilt = aim.aim_bytes(head, target, old_cal, DEFAULT_CFG)
            self.assertAlmostEqual(pan, expected_pan, places=9)
            self.assertAlmostEqual(tilt, expected_tilt, places=9)

        inverted = aim.normalize_calibration({
            "invert_pan": True,
            "invert_tilt": True,
        })
        pan, tilt = aim.aim_bytes(
            (0.5, 0.3), (0.8, 0.7), inverted, DEFAULT_CFG
        )
        self.assertAlmostEqual(pan, 106.75, places=9)
        self.assertAlmostEqual(tilt, 255.0, places=9)


def floor_point_from_bytes(head, pan_byte, tilt_byte, cfg, cal):
    """Forward kinematics used to fabricate a measured landing in tests."""
    pan_sign = -1.0 if cal["invert_pan"] else 1.0
    tilt_sign = -1.0 if cal["invert_tilt"] else 1.0
    pan_deg = pan_sign * (pan_byte - cal["pan_center_byte"]) * cal["pan_total_deg"] / 255.0
    tilt_deg = tilt_sign * (cal["tilt_down_byte"] - tilt_byte) * cal["tilt_total_deg"] / 255.0
    ground = cfg["truss_height_m"] * math.tan(math.radians(tilt_deg))
    pan_rad = math.radians(pan_deg)
    hx = (head[0] - 0.5) * cfg["stage_width_m"]
    hz = head[1] * cfg["stage_depth_m"]
    return (
        (hx + math.sin(pan_rad) * ground) / cfg["stage_width_m"] + 0.5,
        (hz + math.cos(pan_rad) * ground) / cfg["stage_depth_m"],
    )


def build_vector_table():
    """Deterministic Aim vectors shared with the Phase 2 JS parity test."""
    cfg = aim.normalize_config({})
    trusses = [{"id": "truss_1", "label": "Back", "y": 0.12}]
    vectors = []

    def fixture(fid, u, v, **overrides):
        cal = {
            "pan_center_byte": 128.0,
            "pan_total_deg": 540.0,
            "tilt_down_byte": 230.0,
            "tilt_total_deg": 270.0,
            "invert_pan": False,
            "invert_tilt": False,
            "plan_u": u,
            "plan_v": v,
            "height_m": None,
        }
        cal.update(overrides)
        return {
            "id": fid,
            "x": u,
            "y": 0.12,
            "truss_id": "truss_1",
            "aim": cal,
        }

    def add_raw(name, fx, rows, pan, tilt):
        height = aim.head_height_m(fx, rows, cfg)
        head = aim.plan_position(fx, rows, cfg)
        cal = aim.normalize_calibration(fx.get("aim"))
        point = aim.forward_floor_point(
            head, height, cal, cfg, pan, tilt
        )
        vectors.append({
            "name": name,
            "fixture": fx,
            "trusses": rows,
            "cfg": cfg,
            "height_m": height,
            "pan_byte": pan,
            "tilt_byte": tilt,
            "expected": {
                "u": point["u"],
                "v": point["v"],
                "range_m": point["range_m"],
                "throw_m": point["throw_m"],
                "hit": point["hit"],
            },
        })

    def add_from_target(name, fx, target, rows=None):
        rows = trusses if rows is None else rows
        height = aim.head_height_m(fx, rows, cfg)
        head = aim.plan_position(fx, rows, cfg)
        cal = aim.normalize_calibration(fx.get("aim"))
        pan, tilt = aim.aim_bytes(head, target, cal, cfg, height)
        add_raw(name, fx, rows, pan, tilt)

    add_from_target(
        "default-height",
        fixture("fx_default", 0.5, 0.3),
        (0.65, 0.7),
    )
    add_from_target(
        "low-height-behind",
        fixture("fx_low_behind", 0.5, 0.3, height_m=3.0),
        (0.5, 0.1),
    )
    add_from_target(
        "tall-invert-pan",
        fixture("fx_tall", 0.25, 0.25, height_m=9.0, invert_pan=True),
        (0.9, 0.8),
    )
    add_from_target(
        "low-invert-tilt",
        fixture(
            "fx_low_tilt",
            0.5,
            0.3,
            height_m=0.5,
            invert_tilt=True,
            tilt_down_byte=25.0,
        ),
        (0.3, 0.65),
    )
    shared_v = 0.10 + 0.40 * (0.12 / 0.62)
    add_from_target(
        "shared-target-left",
        fixture("fx_left", 0.18, shared_v, height_m=4.5),
        (0.88, 0.67),
    )
    add_from_target(
        "shared-target-right",
        fixture("fx_right", 0.82, shared_v, height_m=3.0),
        (0.88, 0.67),
    )
    truss_with_height = [
        {"id": "truss_1", "label": "Back", "y": 0.12, "height_m": 3.2}
    ]
    add_from_target(
        "truss-height-inherit",
        fixture("fx_truss_height", 0.4, shared_v),
        (0.7, 0.6),
        truss_with_height,
    )
    add_from_target(
        "global-height-inherit",
        fixture("fx_global_height", 0.6, 0.15),
        (0.4, 0.7),
    )
    add_raw(
        "past-vertical-miss",
        fixture("fx_past", 0.5, 0.3, height_m=3.0),
        trusses,
        160.0,
        10.0,
    )
    horizon_tilt = 230.0 - 88.0 / (270.0 / 255.0)
    add_raw(
        "horizon-clamp",
        fixture("fx_horizon", 0.5, 0.3, height_m=3.0),
        trusses,
        90.0,
        horizon_tilt,
    )
    return {"cfg": cfg, "vectors": vectors}


class ScaleSolveTests(unittest.TestCase):
    CFG = aim.normalize_config({
        "stage_width_m": 10.0,
        "stage_depth_m": 8.0,
        "truss_height_m": 5.0,
    })

    def test_round_trip_recovers_true_scales_within_one_percent(self):
        head = (0.5, 0.2)
        target = (0.75, 0.7)
        current = aim.normalize_calibration({
            "pan_total_deg": 540,
            "tilt_total_deg": 270,
        })
        true_cal = aim.normalize_calibration({
            "pan_total_deg": 720,
            "tilt_total_deg": 180,
        })
        pan_byte, tilt_byte = aim.aim_bytes(head, target, current, self.CFG)
        observed = floor_point_from_bytes(head, pan_byte, tilt_byte, self.CFG, true_cal)

        result = aim.solve_scales(head, self.CFG, current, target, observed)

        self.assertTrue(result["ok"], result)
        self.assertEqual(result["warnings"], [])
        self.assertAlmostEqual(
            result["pan_total_deg"], 720.0, delta=720.0 * 0.01
        )
        self.assertAlmostEqual(
            result["tilt_total_deg"], 180.0, delta=180.0 * 0.01
        )

        corrected = aim.normalize_calibration({
            "pan_total_deg": result["pan_total_deg"],
            "tilt_total_deg": result["tilt_total_deg"],
        })
        pan_byte, tilt_byte = aim.aim_bytes(head, target, corrected, self.CFG)
        landed = floor_point_from_bytes(head, pan_byte, tilt_byte, self.CFG, true_cal)
        self.assertAlmostEqual(landed[0], target[0], delta=0.01)
        self.assertAlmostEqual(landed[1], target[1], delta=0.01)

    def test_non_default_height_recovers_true_scales(self):
        head = (0.5, 0.2)
        target = (0.75, 0.7)
        height = 3.0
        current = aim.normalize_calibration({
            "pan_total_deg": 540,
            "tilt_total_deg": 270,
        })
        true_cal = aim.normalize_calibration({
            "pan_total_deg": 720,
            "tilt_total_deg": 180,
        })
        pan_byte, tilt_byte = aim.aim_bytes(
            head, target, current, self.CFG, height
        )
        landed = aim.forward_floor_point(
            head, height, true_cal, self.CFG, pan_byte, tilt_byte
        )
        self.assertTrue(landed["hit"])

        result = aim.solve_scales(
            head,
            self.CFG,
            current,
            target,
            (landed["u"], landed["v"]),
            height,
        )

        self.assertTrue(result["ok"], result)
        self.assertAlmostEqual(
            result["pan_total_deg"], 720.0, delta=720.0 * 0.01
        )
        self.assertAlmostEqual(
            result["tilt_total_deg"], 180.0, delta=180.0 * 0.01
        )

    def test_small_byte_offsets_warn_and_keep_current_scales(self):
        head = (0.5, 0.2)
        target = (0.5, 0.2)
        current = aim.normalize_calibration({})
        result = aim.solve_scales(head, self.CFG, current, target, target)

        self.assertFalse(result["ok"])
        self.assertEqual(result["pan_total_deg"], current["pan_total_deg"])
        self.assertEqual(result["tilt_total_deg"], current["tilt_total_deg"])
        self.assertGreaterEqual(len(result["warnings"]), 2)
        self.assertIn("byte offset", " ".join(result["warnings"]))

    def test_invalid_numbers_are_rejected_without_crashing(self):
        head = (0.5, 0.2)
        current = aim.normalize_calibration({})
        bad_values = (float("nan"), float("inf"), "0.5", None, True)
        for bad in bad_values:
            result = aim.solve_scales(head, self.CFG, current, (bad, 0.5), (0.7, 0.7))
            self.assertFalse(result["ok"], bad)
            self.assertTrue(result["warnings"], bad)
            self.assertEqual(result["pan_total_deg"], current["pan_total_deg"])

    def test_reversed_pan_measurement_warns_about_inversion(self):
        head = (0.5, 0.2)
        target = (0.75, 0.7)
        mirrored = (0.25, 0.7)
        current = aim.normalize_calibration({
            "pan_total_deg": 540,
            "tilt_total_deg": 270,
        })
        result = aim.solve_scales(head, self.CFG, current, target, mirrored)

        self.assertFalse(result["ok"])
        self.assertIn("Invert pan", " ".join(result["warnings"]))
        self.assertGreaterEqual(result["pan_total_deg"], aim.PAN_SCALE_MIN)
        self.assertLessEqual(result["pan_total_deg"], aim.PAN_SCALE_MAX)
        self.assertGreaterEqual(result["tilt_total_deg"], aim.TILT_SCALE_MIN)
        self.assertLessEqual(result["tilt_total_deg"], aim.TILT_SCALE_MAX)

    def test_solved_scales_are_clamped_to_physical_limits(self):
        head = (0.5, 0.2)
        target = (0.75, 0.7)
        observed = (5.0, -35.0)
        current = aim.normalize_calibration({
            "pan_total_deg": 540,
            "tilt_total_deg": 270,
        })
        result = aim.solve_scales(head, self.CFG, current, target, observed)

        self.assertTrue(result["ok"], result)
        self.assertEqual(result["pan_total_deg"], aim.PAN_SCALE_MAX)
        self.assertEqual(result["tilt_total_deg"], aim.TILT_SCALE_MAX)
        self.assertIn("clamped", " ".join(result["warnings"]))

    def test_solve_scales_does_not_mutate_inputs(self):
        head = (0.5, 0.2)
        target = (0.75, 0.7)
        cfg = dict(self.CFG)
        cal = aim.normalize_calibration({})
        result = aim.solve_scales(head, cfg, cal, target, (0.9, 0.9))
        self.assertIsInstance(result, dict)
        self.assertEqual(cfg, self.CFG)
        self.assertEqual(cal, aim.normalize_calibration({}))


class AimCalibrateReplyTests(unittest.TestCase):
    def test_reply_shape_and_read_only_behaviour(self):
        fixture = next(fx for fx in app.state.fixtures if fixture_profiles.is_moving(fx.get("mode")))
        cfg = app.state.aim_config
        head = aim.plan_position(fixture, app.state.trusses, cfg)
        current = aim.normalize_calibration(fixture.get("aim"))
        true_cal = aim.normalize_calibration({
            **current,
            "pan_total_deg": 360,
            "tilt_total_deg": 180,
        })
        target = (0.7, 0.65)
        pan_byte, tilt_byte = aim.aim_bytes(head, target, current, cfg)
        observed = floor_point_from_bytes(head, pan_byte, tilt_byte, cfg, true_cal)

        before = (
            repr(app.state.fixtures),
            repr(app.state.aim_config),
            repr(app.state.trusses),
        )
        reply = app.aim_calibrate_reply({
            "fixture_id": fixture["id"],
            "target_u": target[0],
            "target_v": target[1],
            "observed_u": observed[0],
            "observed_v": observed[1],
        })
        after = (
            repr(app.state.fixtures),
            repr(app.state.aim_config),
            repr(app.state.trusses),
        )

        self.assertEqual(reply["type"], "aim_calibrate_result")
        self.assertEqual(reply["fixture_id"], fixture["id"])
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(
            set(reply),
            {
                "type",
                "ok",
                "fixture_id",
                "pan_total_deg",
                "tilt_total_deg",
                "warnings",
            },
        )
        self.assertAlmostEqual(reply["pan_total_deg"], 360.0, delta=3.6)
        self.assertAlmostEqual(reply["tilt_total_deg"], 180.0, delta=1.8)
        self.assertEqual(before, after)

    def test_unknown_or_non_moving_fixture_is_rejected(self):
        reply = app.aim_calibrate_reply({"fixture_id": "missing"})
        self.assertFalse(reply["ok"])
        self.assertTrue(reply["warnings"])


class SmootherTests(unittest.TestCase):
    def test_speed_cap_is_never_exceeded(self):
        smoother = aim.AimSmoother(0.0, 0.0)
        dt = 0.02
        max_speed = 100.0
        previous = (0.0, 0.0)
        for _ in range(200):
            pan, tilt = smoother.step(255.0, 0.0, dt, 5.0, max_speed, DEFAULT_CAL)
            delta_deg = math.hypot(
                (pan - previous[0]) * DEFAULT_CAL["pan_total_deg"] / 255.0,
                (tilt - previous[1]) * DEFAULT_CAL["tilt_total_deg"] / 255.0,
            )
            self.assertLessEqual(delta_deg, max_speed * dt + 1e-9)
            previous = (pan, tilt)

    def test_converges_to_target(self):
        smoother = aim.AimSmoother(0.0, 0.0)
        for _ in range(200):
            pan, tilt = smoother.step(200.0, 90.0, 0.02, 0.01, 3600.0, DEFAULT_CAL)
        self.assertAlmostEqual(pan, 200.0, places=3)
        self.assertAlmostEqual(tilt, 90.0, places=3)

    def test_dt_zero_is_safe(self):
        smoother = aim.AimSmoother(10.0, 20.0)
        self.assertEqual(smoother.step(200.0, 200.0, 0.0, 0.25, 300.0, DEFAULT_CAL), (10.0, 20.0))

    def test_first_sample_jumps_when_unknown(self):
        smoother = aim.AimSmoother()
        self.assertEqual(
            smoother.step(42.0, 84.0, 0.016, 0.25, 300.0, DEFAULT_CAL),
            (42.0, 84.0),
        )


class AimStateTests(unittest.TestCase):
    def test_valid_click_and_follow_are_clamped(self):
        state = aim.AimState()
        self.assertTrue(state.set("click", 0.25, 0.75))
        self.assertEqual(state.snapshot(), {"mode": "click", "u": 0.25, "v": 0.75})
        self.assertTrue(state.set("follow", -3, 9))
        self.assertEqual(state.snapshot(), {"mode": "follow", "u": 0.0, "v": 1.0})

    def test_nan_inf_and_strings_are_rejected(self):
        state = aim.AimState()
        for bad in (float("nan"), float("inf"), float("-inf"), "0.5", None, [0.5]):
            self.assertFalse(state.set("click", bad, 0.5), bad)
            self.assertFalse(state.set("click", 0.5, bad), bad)
        self.assertEqual(state.snapshot(), {"mode": "off", "u": 0.5, "v": 0.5})

    def test_bad_mode_is_rejected(self):
        state = aim.AimState()
        self.assertFalse(state.set("sweep", 0.5, 0.5))
        self.assertFalse(state.set(None, 0.5, 0.5))
        self.assertEqual(state.snapshot()["mode"], "off")

    def test_off_does_not_need_coordinates(self):
        state = aim.AimState()
        self.assertTrue(state.set("click", 0.2, 0.4))
        self.assertTrue(state.set("off"))
        self.assertEqual(state.snapshot()["mode"], "off")
        self.assertEqual((state.u, state.v), (0.2, 0.4))

    def test_release_ramp_reaches_zero(self):
        state = aim.AimState()
        state.set("click", 0.2, 0.4)
        state.set("off")
        state.advance(0.5, 1.0)
        self.assertAlmostEqual(state.release, 0.5)
        state.advance(0.5, 1.0)
        self.assertEqual(state.release, 0.0)


class TelemetryAimTests(unittest.TestCase):
    def test_aim_payload_only_while_active(self):
        original = app.state.aim
        try:
            app.state.aim = aim.AimState()
            self.assertIsNone(app.aim_telemetry_payload())

            self.assertTrue(app.state.aim.set("click", 0.2, 0.8))
            self.assertEqual(
                app.aim_telemetry_payload(),
                {"mode": "click", "u": 0.2, "v": 0.8},
            )

            self.assertTrue(app.state.aim.set("follow", 0.25, 0.75))
            self.assertEqual(
                app.aim_telemetry_payload(),
                {"mode": "follow", "u": 0.25, "v": 0.75},
            )

            self.assertTrue(app.state.aim.set("off"))
            self.assertIsNone(app.aim_telemetry_payload())
        finally:
            app.state.aim = original


class LayeringTests(unittest.TestCase):
    def setUp(self):
        self.fixture = moving_fixture()
        self.layer = aim.AimLayer()

    def _active_state(self, u=0.5, v=0.5):
        state = aim.AimState()
        state.set("click", u, v)
        return state

    def test_aim_overrides_only_pan_and_tilt(self):
        updates = [(1, 10), (2, 20), (3, 200), (4, 50)]
        result = self.layer.apply(
            updates, self._active_state(0.2, 0.8), [self.fixture], TRUSSES, DEFAULT_CFG, 0.02
        )
        self.assertEqual(len(result), 4)
        values = dict(result)
        self.assertNotEqual(values[1], 10)
        self.assertNotEqual(values[2], 20)
        self.assertEqual(values[3], 200)
        self.assertEqual(values[4], 50)

    def test_first_frame_starts_from_live_engine_values(self):
        result = self.layer.apply(
            [(1, 42), (2, 84)],
            self._active_state(0.1, 0.9),
            [self.fixture],
            TRUSSES,
            DEFAULT_CFG,
            0.0,
        )
        self.assertEqual(dict(result)[1], 42)
        self.assertEqual(dict(result)[2], 84)

    def test_manual_channel_beats_aim(self):
        result = self.layer.apply(
            [(1, 10), (2, 20)],
            self._active_state(0.2, 0.8),
            [self.fixture],
            TRUSSES,
            DEFAULT_CFG,
            0.02,
        )
        app.apply_manual_channels(result, {(1, 1): 77})
        self.assertEqual(dict(result)[1], 77)

    def test_blackout_writes_nothing(self):
        result = self.layer.apply(
            [],
            self._active_state(0.2, 0.8),
            [self.fixture],
            TRUSSES,
            DEFAULT_CFG,
            0.02,
            blackout=True,
        )
        self.assertEqual(result, [])

    def test_audio_sync_false_fixture_is_untouched(self):
        silent = moving_fixture(audio_sync=False)
        result = self.layer.apply(
            [(1, 10), (2, 20)],
            self._active_state(0.2, 0.8),
            [silent],
            TRUSSES,
            DEFAULT_CFG,
            0.02,
        )
        self.assertEqual(result, [(1, 10), (2, 20)])

    def test_non_moving_fixture_is_untouched(self):
        wash = moving_fixture(id="fx_wash", mode="DRGBW")
        result = self.layer.apply(
            [(1, 10), (2, 20)],
            self._active_state(0.2, 0.8),
            [wash],
            TRUSSES,
            DEFAULT_CFG,
            0.02,
        )
        self.assertEqual(result, [(1, 10), (2, 20)])

    def test_aim_off_writes_nothing(self):
        state = aim.AimState()
        result = self.layer.apply([], state, [self.fixture], TRUSSES, DEFAULT_CFG, 0.02)
        self.assertEqual(result, [])

    def test_release_returns_engine_values(self):
        state = self._active_state(0.1, 0.9)
        self.layer.apply([(1, 10), (2, 20)], state, [self.fixture], TRUSSES, DEFAULT_CFG, 0.02)
        state.set("off")
        result = self.layer.apply(
            [(1, 10), (2, 20)], state, [self.fixture], TRUSSES, DEFAULT_CFG, 10.0
        )
        self.assertEqual(result, [(1, 10), (2, 20)])

    def test_release_handles_partial_engine_frame(self):
        state = self._active_state(0.1, 0.9)
        self.layer.apply([(1, 10), (2, 20)], state, [self.fixture], TRUSSES, DEFAULT_CFG, 0.02)
        state.set("off")
        result = dict(
            self.layer.apply([(1, 11)], state, [self.fixture], TRUSSES, DEFAULT_CFG, 0.2)
        )
        self.assertIn(1, result)
        self.assertIn(2, result)


class VectorTableTests(unittest.TestCase):
    def test_written_table_matches_computed_vectors(self):
        path = Path(__file__).with_name("test_vectors_aim.json")
        table = build_vector_table()
        path.write_text(
            json.dumps(table, indent=2) + "\n", encoding="utf-8"
        )
        loaded = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(loaded, table)
        self.assertGreaterEqual(len(table["vectors"]), 10)
        names = [vector["name"] for vector in table["vectors"]]
        self.assertIn("shared-target-left", names)
        self.assertIn("shared-target-right", names)

        for vector in table["vectors"]:
            expected = vector["expected"]
            fixture = vector["fixture"]
            point = aim.forward_floor_point(
                (fixture["aim"]["plan_u"], fixture["aim"]["plan_v"]),
                vector["height_m"],
                fixture["aim"],
                vector["cfg"],
                vector["pan_byte"],
                vector["tilt_byte"],
            )
            self.assertAlmostEqual(point["u"], expected["u"], places=12)
            self.assertAlmostEqual(point["v"], expected["v"], places=12)
            self.assertAlmostEqual(
                point["range_m"], expected["range_m"], places=12
            )
            self.assertAlmostEqual(
                point["throw_m"], expected["throw_m"], places=12
            )
            self.assertEqual(point["hit"], expected["hit"])


class ConfigRoundTripTests(unittest.TestCase):
    def test_normalize_fixtures_preserves_and_defaults_aim(self):
        fixture = moving_fixture(
            aim={
                "pan_center_byte": 140,
                "tilt_down_byte": 210,
                "invert_pan": True,
                "plan_u": 0.3,
            }
        )
        normalized = app.normalize_fixtures([fixture], TRUSSES)[0]
        saved = normalized["aim"]
        self.assertEqual(saved["pan_center_byte"], 140.0)
        self.assertEqual(saved["tilt_down_byte"], 210.0)
        self.assertTrue(saved["invert_pan"])
        self.assertEqual(saved["plan_u"], 0.3)
        self.assertEqual(saved["pan_total_deg"], 540.0)
        self.assertIsNone(saved["plan_v"])

        without = app.normalize_fixtures([moving_fixture(id="fx_plain")], TRUSSES)[0]
        self.assertNotIn("aim", without)

    def test_aim_height_survives_fixture_save_and_preset_path(self):
        fixture = moving_fixture(
            aim={"height_m": 2.75, "plan_u": 0.4, "plan_v": 0.2}
        )
        normalized = app.normalize_fixtures([fixture], TRUSSES)
        self.assertEqual(normalized[0]["aim"]["height_m"], 2.75)
        again = app.normalize_fixtures(normalized, TRUSSES)
        self.assertEqual(again[0]["aim"]["height_m"], 2.75)

    def test_truss_height_round_trip_and_omission(self):
        trusses = app.normalize_trusses([
            {"id": "a", "y": 0.12, "height_m": 3.25},
            {"id": "b", "y": 0.20, "height_m": None},
            {"id": "c", "y": 0.30, "height_m": "bad"},
            {"id": "d", "y": 0.40, "height_m": 0.01},
            {"id": "e", "y": 0.50, "height_m": 99},
        ])
        self.assertEqual(trusses[0]["height_m"], 3.25)
        self.assertNotIn("height_m", trusses[1])
        self.assertNotIn("height_m", trusses[2])
        self.assertEqual(trusses[3]["height_m"], 0.3)
        self.assertEqual(trusses[4]["height_m"], 30.0)
        self.assertEqual(app.normalize_trusses(trusses), trusses)

    def test_preset_height_payload_survives_normalization(self):
        preset = {
            "trusses": [
                {
                    "id": "truss_1",
                    "label": "Back",
                    "y": 0.12,
                    "height_m": 3.4,
                }
            ],
            "fixtures": [
                moving_fixture(
                    aim={"height_m": 2.4, "plan_u": 0.3, "plan_v": 0.5}
                )
            ],
        }
        trusses = app.normalize_trusses(preset["trusses"])
        fixtures = app.normalize_fixtures(preset["fixtures"], trusses)
        self.assertEqual(trusses[0]["height_m"], 3.4)
        self.assertEqual(fixtures[0]["aim"]["height_m"], 2.4)

    def test_snapshot_exposes_aim(self):
        snapshot = app.get_full_snapshot()
        self.assertIn("aim", snapshot)
        self.assertEqual(set(snapshot["aim"]), {"mode", "u", "v"})


class AimFollowRootCauseTests(unittest.IsolatedAsyncioTestCase):
    """Phase-1 characterization tests for the 'lights ignore Aim' report."""

    class ProbeBridge(app.QlcBridge):
        def __init__(self) -> None:
            super().__init__()
            self.sent: list[str] = []

        async def send_raw(self, message: str) -> bool:
            self.sent.append(message)
            return True

    def test_hypothesis_1_constant_velocity_lag_is_velocity_times_glide(self):
        # The smoother is exponential: tracking a target that moves at a
        # constant 40 bytes/s with glide_sec 0.25 settles at a ~10 byte
        # (~21 degrees) lag. That is the Follow-mode trailing seen on canvas.
        smoother = aim.AimSmoother()
        cal = aim.normalize_calibration({})
        dt = 0.02
        target_pan = 100.0
        pan, _ = smoother.step(target_pan, 128.0, dt, 0.25, 10000.0, cal)
        for _ in range(100):
            target_pan += 40.0 * dt
            pan, _ = smoother.step(target_pan, 128.0, dt, 0.25, 10000.0, cal)
        lag = target_pan - pan
        self.assertGreater(lag, 5.0)
        self.assertLess(abs(lag - 10.0), 3.0)

    async def test_hypothesis_2_dead_band_drops_aim_bytes_and_channels_lie(self):
        # Aim pan/tilt are not marked manual, so the audio dead-band applies:
        # 1-2 byte steps are skipped, and state.channels records values QLC+
        # never received (the canvas/Stage "lie").
        bridge = self.ProbeBridge()
        pan = 100
        app.state.manual_channels.pop((1, pan), None)
        try:
            await bridge.set_channels([(pan, 120)])
            bridge._last_send_at[pan] = time.monotonic() - 0.1
            await bridge.set_channels([(pan, 121)])
            await bridge.set_channels([(pan, 122)])
            self.assertEqual(bridge.sent, ["CH|100|120"])
            self.assertEqual(bridge.last_sent[pan], 120)
            self.assertEqual(app.state.channels[pan], 122)
        finally:
            app.state.channels.pop(pan, None)

    def test_fix_blockers_payload_only_when_head_cannot_follow(self):
        fixtures = [
            moving_fixture(id="fx_ok"),
            moving_fixture(id="fx_manual", start_addr=20),
            moving_fixture(id="fx_dark", start_addr=40, audio_sync=False),
        ]
        app.state.aim.set("follow", 0.5, 0.5)
        try:
            # All clear -> no key at all.
            self.assertIsNone(
                app.aim_blockers_payload(fixtures[:2], {}, set(), False)
            )
            # A manual fader on one head's pan shows just that head.
            blockers = app.aim_blockers_payload(
                fixtures, {(1, 20): 200}, set(), False
            )
            self.assertEqual(blockers, {"fx_manual": "manual", "fx_dark": "audio_sync_off"})
            # audio_sync:false alone shows as blocked while Aim is active.
            self.assertEqual(
                app.aim_blockers_payload(fixtures[2:], {}, set(), False),
                {"fx_dark": "audio_sync_off"},
            )
            # Blackout flags every head.
            self.assertEqual(
                app.aim_blockers_payload(fixtures, {}, set(), True),
                {"fx_ok": "blackout", "fx_manual": "blackout", "fx_dark": "blackout"},
            )
            # Aim off -> no key even with blockers.
            app.state.aim.set("off")
            self.assertIsNone(
                app.aim_blockers_payload(fixtures, {(1, 20): 200}, set(), False)
            )
        finally:
            app.state.aim.set("off")

    def test_fix_default_glide_sec_is_0_10(self):
        # 0.25 s made Follow trail the cursor by ~1-1.4 m (harness A rows);
        # 0.10 s keeps the glide visible but cuts the lag to ~40%.
        self.assertEqual(aim.DEFAULT_CONFIG["glide_sec"], 0.10)
        self.assertEqual(aim.normalize_config({})["glide_sec"], 0.10)

    async def test_fix_aim_channels_bypass_dead_band_but_stay_paced(self):
        # Aim-driven channels must deliver every level (the value is re-offered
        # each 22 ms frame, so pacing alone limits them to ~20 Hz) while audio
        # channels keep the sub-delta dead-band.
        bridge = self.ProbeBridge()
        pan, audio = 100, 200
        app.state.manual_channels.pop((1, pan), None)
        try:
            await bridge.set_channels([(pan, 120), (audio, 50)], aim_channels={pan})
            bridge._last_send_at[pan] = time.monotonic() - 0.1
            bridge._last_send_at[audio] = time.monotonic() - 0.1
            await bridge.set_channels(
                [(pan, 121), (audio, 51)], aim_channels={pan}
            )
            bridge._last_send_at[pan] = time.monotonic() - 0.1
            await bridge.set_channels(
                [(pan, 122), (audio, 52)], aim_channels={pan}
            )
            self.assertEqual(
                bridge.sent,
                ["CH|100|120", "CH|200|50", "CH|100|121", "CH|100|122"],
            )
            self.assertEqual(bridge.last_sent[pan], 122)
            # The audio channel keeps the dead-band: only 50 was sent.
            self.assertEqual(bridge.last_sent[audio], 50)
        finally:
            app.state.channels.pop(pan, None)
            app.state.channels.pop(audio, None)

    async def test_fix_aim_layer_reports_channels_it_wrote(self):
        layer = aim.AimLayer()
        state = aim.AimState()
        state.set("click", 0.88, 0.67)
        fixtures = [moving_fixture(id="fx_a"), moving_fixture(id="fx_b", start_addr=9)]
        updates = layer.apply([], state, fixtures, TRUSSES, DEFAULT_CFG, 0.02)
        expected = set()
        for fx in fixtures:
            base = (int(fx["universe"]) - 1) * 512 + int(fx["start_addr"])
            expected.update((base, base + 1))
        self.assertEqual(layer.last_channels, expected)
        self.assertTrue(expected.issubset({ch for ch, _val in updates}))

    async def test_hypothesis_8_locked_send_lock_skips_whole_aim_frame(self):
        bridge = self.ProbeBridge()
        await bridge.send_lock.acquire()
        try:
            await bridge.set_channels([(101, 140), (102, 200)])
        finally:
            bridge.send_lock.release()
            app.state.channels.pop(101, None)
            app.state.channels.pop(102, None)
        self.assertEqual(bridge.sent, [])
        self.assertNotIn(101, app.state.channels)

    def test_hypothesis_6_held_channels_drop_aim_bytes(self):
        updates = [(1, 140), (2, 200)]
        self.assertEqual(app.drop_held_channels(updates, {1}), [(2, 200)])
        self.assertEqual(app.drop_held_channels(updates, set()), updates)

    def test_hypothesis_6_detector_ignores_aim_glide_readback(self):
        # A poll reply that matches values Aim recently sent is not an edit;
        # the pan/tilt channel must not be adopted or held during a glide.
        detector = app.QlcEditDetector()
        recent = {1: [(999.0, 100), (999.9, 103)]}
        first = detector.observe(
            universe=1,
            values=bytearray([103]),
            overrides=None,
            now=1000.0,
            recent_sent=recent,
            tracked=set(),
            allowed=True,
        )
        self.assertEqual(first, [])
        second = detector.observe(
            universe=1,
            values=bytearray([103]),
            overrides=None,
            now=1000.0 + app.ADOPT_MIN_GAP_SEC + 0.01,
            recent_sent=recent,
            tracked=set(),
            allowed=True,
        )
        self.assertEqual(second, [])
        self.assertEqual(detector.held(1001.0, max_age=5.0), set())

    def test_hypothesis_6_detector_adopts_lagging_readback(self):
        # Characterization of the risk path: a read-back that lags a fast Aim
        # glide by more than ADOPT_VALUE_DELTA is reported as an external edit
        # after two polls. The caller then calls state.set_manual_channel with
        # it, so that head's pan/tilt becomes manual and silently stops
        # following Aim.
        detector = app.QlcEditDetector()
        recent = {1: [(999.0, 100), (999.9, 103)]}
        detector.observe(
            universe=1,
            values=bytearray([110]),
            overrides=None,
            now=1000.0,
            recent_sent=recent,
            tracked=set(),
            allowed=True,
        )
        adopted = detector.observe(
            universe=1,
            values=bytearray([110]),
            overrides=None,
            now=1000.0 + app.ADOPT_MIN_GAP_SEC + 0.01,
            recent_sent=recent,
            tracked=set(),
            allowed=True,
        )
        self.assertEqual(adopted, [(1, 110)])

    def test_hypothesis_7_set_aim_ignores_invalid_input(self):
        state = aim.AimState()
        self.assertTrue(state.set("click", 0.5, 0.5))
        self.assertFalse(state.set("click"))
        self.assertEqual((state.mode, state.u, state.v), ("click", 0.5, 0.5))
        self.assertFalse(state.set("dance", 0.9, 0.9))
        self.assertEqual(state.mode, "click")


if __name__ == "__main__":
    unittest.main()
