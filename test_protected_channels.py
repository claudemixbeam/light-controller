"""Protected channels: validation, set_channels enforcement, detector, config.

Same style as test_all_white.py: stdlib unittest, fake QLC+ bridge with a
recorded send_raw, no real socket.
"""

from __future__ import annotations

import copy
import time
import unittest

import app
import nodegraph


def entry(universe=2, channels="3", action="hold", value=0):
    return {"universe": universe, "channels": channels, "action": action, "value": value}


def install(entries):
    """Install a protected list the way the WS handler does and return the map."""
    app.state.set_protected_channels(entries)
    return app.qlc.protected_map()


class ChannelListToExpressionTests(unittest.TestCase):
    def test_plain_list_becomes_or_expression(self):
        expr = nodegraph.channel_list_to_expression("3, 11")
        self.assertEqual(nodegraph.select_channels("2", expr, 1, 512), (515, 523))

    def test_range_becomes_and_expression(self):
        expr = nodegraph.channel_list_to_expression("20-24")
        self.assertEqual(
            nodegraph.select_channels("1", expr, 1, 512),
            (20, 21, 22, 23, 24),
        )

    def test_mixed_list_and_range(self):
        expr = nodegraph.channel_list_to_expression("3, 5-7, 11")
        self.assertEqual(
            nodegraph.select_channels("2", expr, 1, 512),
            (515, 517, 518, 519, 523),
        )

    def test_single_number(self):
        self.assertEqual(
            nodegraph.select_channels("4", nodegraph.channel_list_to_expression("7"), 1, 512),
            (1543,),
        )

    def test_expression_passthrough(self):
        self.assertEqual(
            nodegraph.channel_list_to_expression("x==3 or x==11"),
            "x==3 or x==11",
        )

    def test_out_of_range_number_selects_nothing(self):
        expr = nodegraph.channel_list_to_expression("512, 513")
        self.assertEqual(nodegraph.select_channels("2", expr, 1, 512), (1024,))

    def test_invalid_text_raises(self):
        for bad in ("", "  ", "abc", "3,,5", "24-20", "3, y>4"):
            with self.assertRaises(nodegraph.ExprError, msg=repr(bad)):
                nodegraph.channel_list_to_expression(bad)


class NormalizeTests(unittest.TestCase):
    def test_missing_is_empty(self):
        self.assertEqual(app.normalize_protected_channels(None), [])
        self.assertEqual(app.normalize_protected_channels([]), [])

    def test_valid_entries_kept_and_coerced(self):
        raw = [entry(universe="2", channels="3, 11", value="10")]
        result = app.normalize_protected_channels(raw)
        self.assertEqual(result, [{"universe": 2, "channels": "3, 11", "action": "hold", "value": 10}])

    def test_skip_entry_defaults_value_to_zero(self):
        result = app.normalize_protected_channels([entry(action="skip", value=77)])
        self.assertEqual(result[0]["value"], 0)

    def test_invalid_entries_dropped(self):
        raw = [
            entry(channels="abc"),               # bad text
            entry(universe=9),                   # clamped into range, kept
            entry(action="explode"),             # unknown action
            entry(value=300),                    # value clamped, kept
            entry(),                             # fine
        ]
        result = app.normalize_protected_channels(raw)
        self.assertEqual(len(result), 3)
        self.assertEqual(result[0]["universe"], 4)  # clamped, not rejected
        self.assertEqual(result[1]["value"], 255)
        self.assertEqual(result[2], {"universe": 2, "channels": "3", "action": "hold", "value": 0})

    def test_limit_is_64_entries(self):
        raw = [entry(universe=(i % 4) + 1, channels=str((i % 500) + 1)) for i in range(70)]
        result = app.normalize_protected_channels(raw)
        self.assertEqual(len(result), 64)

    def test_validate_rejects_invalid_text_and_keeps_old(self):
        ok, error = app.validate_protected_entries([entry(channels="3, 11")])
        self.assertIsNone(error)
        self.assertEqual(len(ok), 1)
        ok, error = app.validate_protected_entries([entry(channels="not a channel")])
        self.assertIsNone(ok)
        self.assertTrue(error)


class ProtectedChannelMapTests(unittest.TestCase):
    def tearDown(self) -> None:
        app.state.set_protected_channels([])

    def test_hold_and_skip_map(self):
        mapping = install([entry(universe=2, channels="3, 11"), entry(universe=1, channels="5", action="skip")])
        self.assertEqual(mapping, {515: 0, 523: 0, 5: None})

    def test_hold_value_used(self):
        mapping = install([entry(universe=2, channels="3", value=42)])
        self.assertEqual(mapping, {515: 42})

    def test_empty_list_empty_map(self):
        self.assertEqual(install([]), {})

    def test_expression_text_supported(self):
        mapping = install([entry(universe=2, channels="x==3 or x==11")])
        self.assertEqual(sorted(mapping), [515, 523])

    def test_unparsable_entry_skipped(self):
        mapping = install([entry(channels="garbage"), entry(channels="7")])
        self.assertEqual(mapping, {519: 0})


def unprotected_bridge_map():
    """The real rig channels around U2:3 (515) and U2:11 (523)."""
    return {}


class ProtectedSetChannelsTests(unittest.IsolatedAsyncioTestCase):
    class Bridge(app.QlcBridge):
        def __init__(self):
            super().__init__()
            self.sent: list[str] = []
            self.forced: list[bool] = []

        async def send_raw(self, message: str) -> bool:
            self.sent.append(message)
            return True

    def setUp(self) -> None:
        self.bridge = self.Bridge()
        self.real_qlc = app.qlc
        app.qlc = self.bridge
        app.state.channels.clear()
        app.state.manual_channels.clear()

    def tearDown(self) -> None:
        app.state.set_protected_channels([])
        app.qlc = self.real_qlc
        app.state.channels.clear()
        app.state.manual_channels.clear()

    async def test_hold_replaces_engine_value(self):
        install([entry(universe=2, channels="3")])
        await self.bridge.set_channels([(515, 200), (516, 100)])
        sent = {int(m.split("|")[1]): int(m.split("|")[2]) for m in self.bridge.sent}
        self.assertEqual(sent.get(515), 0)    # held at 0
        self.assertEqual(sent.get(516), 100)  # neighbour untouched
        self.assertEqual(app.state.channels[515], 0)  # UI shows the real output

    async def test_hold_uses_configured_value(self):
        install([entry(universe=2, channels="3", value=42)])
        await self.bridge.set_channels([(515, 200)])
        sent = {int(m.split("|")[1]): int(m.split("|")[2]) for m in self.bridge.sent}
        self.assertEqual(sent.get(515), 42)

    async def test_skip_never_sent_and_not_in_state(self):
        install([entry(universe=2, channels="3", action="skip")])
        await self.bridge.set_channels([(515, 200), (516, 100)])
        sent = {int(m.split("|")[1]) for m in self.bridge.sent}
        self.assertNotIn(515, sent)
        self.assertNotIn(515, app.state.channels)
        self.assertNotIn(515, self.bridge.last_sent)
        self.assertEqual(sent, {516})

    async def test_hold_beats_force_frames(self):
        install([entry(universe=2, channels="3")])
        await self.bridge.set_channels([(515, 255)], force=True)
        sent = {int(m.split("|")[1]): int(m.split("|")[2]) for m in self.bridge.sent}
        self.assertEqual(sent.get(515), 0)
        self.assertTrue(self.bridge.last_sent[515] == 0)

    async def test_skip_beats_force_frames(self):
        install([entry(universe=2, channels="3", action="skip")])
        await self.bridge.set_channels([(515, 255)], force=True)
        self.assertNotIn(515, self.bridge.last_sent)
        self.assertNotIn(515, app.state.channels)

    async def test_unprotected_dead_band_unchanged(self):
        # A fresh small change on an unprotected channel is dead-banded exactly
        # as before; protection must not alter the neighbour's behaviour.
        install([entry(universe=2, channels="3")])
        now = time.monotonic()
        self.bridge.last_sent[516] = 100
        self.bridge._last_send_at[516] = now
        self.bridge._observed_at[516] = (100, now)
        await self.bridge.set_channels([(516, 101)])
        sent = [m for m in self.bridge.sent if m.startswith("CH|516|")]
        self.assertEqual(sent, [])

    async def test_hold_frame_appended_when_no_writer_touches_channel(self):
        install([entry(universe=2, channels="3, 11", action="hold"), entry(universe=1, channels="5", action="skip")])
        protected = self.bridge.protected_map()
        updates = app.apply_protected_holds([(516, 90)], protected)
        self.assertEqual(dict(updates), {516: 90, 515: 0, 523: 0})
        await self.bridge.set_channels(updates)
        sent = {int(m.split("|")[1]): int(m.split("|")[2]) for m in self.bridge.sent}
        self.assertEqual(sent.get(515), 0)
        self.assertEqual(sent.get(523), 0)
        self.assertNotIn(5, sent)

    async def test_hold_resent_after_reconnect(self):
        install([entry(universe=2, channels="3")])
        await self.bridge.set_channels([(516, 90)])
        # Reconnect: reset_stream_state clears last_sent...
        self.bridge.reset_stream_state()
        self.bridge.sent.clear()
        # ...and the next frame re-offers the hold channel.
        protected = self.bridge.protected_map()
        updates = app.apply_protected_holds([(516, 90)], protected)
        await self.bridge.set_channels(updates)
        sent = {int(m.split("|")[1]): int(m.split("|")[2]) for m in self.bridge.sent}
        self.assertEqual(sent.get(515), 0)

    async def test_empty_list_is_byte_identical(self):
        install([])
        await self.bridge.set_channels([(515, 200), (516, 100)])
        sent = {int(m.split("|")[1]): int(m.split("|")[2]) for m in self.bridge.sent}
        self.assertEqual(sent, {515: 200, 516: 100})
        self.assertEqual(app.state.channels[515], 200)


class DetectorIgnoresProtectedTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.bridge = ProtectedSetChannelsTests.Bridge()
        self.real_qlc = app.qlc
        app.qlc = self.bridge

    def tearDown(self) -> None:
        app.state.set_protected_channels([])
        app.qlc = self.real_qlc

    def test_protected_channel_never_adopted_or_held(self):
        install([entry(universe=2, channels="3", action="skip")])
        protected = self.bridge.protected_map()
        offset = 512
        values = bytearray(512)
        values[3 - 1] = 200  # U2:3 read back at 200, as if QLC+ drove it
        values[4 - 1] = 150  # U2:4 unprotected neighbour
        first = self.bridge._detector.observe(
            universe=2, values=values, overrides=None, now=1000.0,
            recent_sent={}, tracked=set(), allowed=True, last_sent=None,
            protected=set(protected),
        )
        second = self.bridge._detector.observe(
            universe=2, values=values, overrides=None, now=1000.0 + 10.0,
            recent_sent={}, tracked=set(), allowed=True, last_sent=None,
            protected=set(protected),
        )
        adopted = {ch for ch, _v in first + second}
        self.assertNotIn(515, adopted)
        self.assertIn(516, adopted)
        self.assertFalse(self.bridge.is_held(515, 1010.0))


class ConfigRoundTripTests(unittest.TestCase):
    def tearDown(self) -> None:
        app.state.set_protected_channels([])

    def test_persist_writes_output_section(self):
        app.state.set_protected_channels([entry(universe=2, channels="3, 11")])
        app.state.persist_runtime_to_config(write_to_disk=False)
        self.assertEqual(
            app.state.config["output"]["protected_channels"],
            [{"universe": 2, "channels": "3, 11", "action": "hold", "value": 0}],
        )

    def test_load_reads_output_section(self):
        cfg = copy.deepcopy(app.state.config)
        cfg.setdefault("output", {})["protected_channels"] = [entry(universe=2, channels="3, 11", value=5)]
        app.state.apply_config_dict(cfg)
        self.assertEqual(
            app.state.protected_channels,
            [{"universe": 2, "channels": "3, 11", "action": "hold", "value": 5}],
        )
        self.assertEqual(app.qlc.protected_map(), {515: 5, 523: 5})

    def test_load_without_output_key_is_empty(self):
        cfg = copy.deepcopy(app.state.config)
        cfg.pop("output", None)
        app.state.apply_config_dict(cfg)
        self.assertEqual(app.state.protected_channels, [])
        self.assertEqual(app.qlc.protected_map(), {})

    def test_snapshot_contains_list(self):
        app.state.set_protected_channels([entry(universe=2, channels="3, 11")])
        snapshot = app.get_full_snapshot()
        self.assertEqual(
            snapshot["protected_channels"],
            [{"universe": 2, "channels": "3, 11", "action": "hold", "value": 0}],
        )


class ApplyForcedFrameTests(unittest.IsolatedAsyncioTestCase):
    class Bridge(app.QlcBridge):
        def __init__(self):
            super().__init__()
            self.sent: list[str] = []
            self.forced: list[bool] = []

            real_set = self.set_channels

            async def spy_set(updates, force=False, aim_channels=None):
                self.forced.append(bool(force))
                return await real_set(updates, force=force, aim_channels=aim_channels)

            self.set_channels = spy_set

        async def send_raw(self, message: str) -> bool:
            self.sent.append(message)
            return True

    def setUp(self) -> None:
        self.bridge = self.Bridge()
        self.real_qlc = app.qlc
        app.qlc = self.bridge

    def tearDown(self) -> None:
        app.state.set_protected_channels([])
        app.qlc = self.real_qlc
        app.state.channels.clear()

    async def test_apply_pushes_hold_immediately_with_force(self):
        await app.apply_protected_channel_entries([entry(universe=2, channels="3, 11", action="hold")])
        self.assertTrue(self.bridge.forced and all(self.bridge.forced))
        sent = {int(m.split("|")[1]): int(m.split("|")[2]) for m in self.bridge.sent}
        self.assertEqual(sent.get(515), 0)
        self.assertEqual(sent.get(523), 0)

    async def test_apply_skip_drops_stale_state_channels(self):
        app.state.channels[515] = 200
        await app.apply_protected_channel_entries([entry(universe=2, channels="3", action="skip")])
        self.assertNotIn(515, app.state.channels)
        self.assertEqual(self.bridge.sent, [])

    async def test_apply_invalid_keeps_old_setting(self):
        await app.apply_protected_channel_entries([entry(universe=2, channels="3, 11")])
        self.assertEqual(len(app.state.protected_channels), 1)
        ok = await app.apply_protected_channel_entries([entry(channels="bogus")])
        self.assertFalse(ok)
        self.assertEqual(len(app.state.protected_channels), 1)


if __name__ == "__main__":
    unittest.main()
