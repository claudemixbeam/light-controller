"""Timeline: storage, fades and layering, transport, and the engine's ws handling."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import app
import chasers
import looks
import timeline

RED = {"name": "Red", "fade_ms": 0, "channels": {1: 200, 2: 100}}
BLUE = {"name": "Blue", "fade_ms": 0, "channels": {1: 50, 3: 80}}
RUN = {"name": "Run", "beats": 1.0, "fade": 0, "order": "loop", "sync": "music", "bpm": 60.0,
       "wave": "off", "wave_ms": 300,
       "steps": [{"label": "a", "channels": {1: 10}}, {"label": "b", "channels": {1: 20}}]}


def clip(ref="Red", start=0, length=1000, kind="look", **extra):
    return {"kind": kind, "ref": ref, "start_ms": start, "length_ms": length, **extra}


def show(*tracks, **extra):
    raw = {"name": "S", "length_ms": 10_000, "bpm": 120, "tracks": [
        {"clips": t} if isinstance(t, list) else t for t in tracks], **extra}
    return timeline.normalize_show(raw)


class NormalizeTests(unittest.TestCase):
    def test_group_and_cue_times(self):
        s = show([clip(group="g_1"), clip(start=2000, group="invalid group")],
                 cues=[{"ref": "Red", "fade_ms": 90000, "follow_ms": 0},
                       {"ref": "Blue", "follow_ms": -1}])
        self.assertEqual(s["tracks"][0]["clips"][0]["group"], "g_1")
        self.assertNotIn("group", s["tracks"][0]["clips"][1])
        self.assertEqual(s["cues"][0]["fade_ms"], 60000)
        self.assertEqual(s["cues"][0]["follow_ms"], 0)
        self.assertNotIn("follow_ms", s["cues"][1])

    def test_bad_input_is_dropped_or_clamped(self):
        s = timeline.normalize_show({
            "name": "  A  b ", "length_ms": 5, "loop": "yes", "bpm": 9999,
            "tracks": [{"id": "x/<b>", "level": 7, "clips": [
                clip(colour="red;}"), clip(kind="exe"), clip(ref=""), clip(length=5), "junk",
                clip(start=2000, fade_in_ms=900, fade_out_ms=900),
            ]}, 3]})
        self.assertEqual((s["name"], s["length_ms"], s["loop"], s["bpm"]),
                         ("A b", timeline.MIN_LENGTH_MS, False, chasers.MAX_BPM))
        self.assertEqual(len(s["tracks"]), 1)
        track = s["tracks"][0]
        self.assertEqual((track["id"], track["level"], track["name"]), ("t1", 1.0, "Track 1"))
        self.assertEqual([c["colour"] for c in track["clips"]], [timeline.DEFAULT_COLOUR] * 2)
        # Fades never cross each other.
        self.assertEqual((track["clips"][1]["fade_in_ms"], track["clips"][1]["fade_out_ms"]), (900, 100))
        self.assertIsNone(timeline.normalize_show({"name": ""}))
        self.assertIsNone(timeline.normalize_show("x"))

    def test_nan_and_infinity(self):
        self.assertIsNone(timeline.normalize_clip(clip(length=float("nan"))))
        self.assertEqual(timeline.normalize_clip(clip(start=float("inf")))["start_ms"], 0)

    def test_clips_on_a_track_never_overlap(self):
        s = show([clip(start=500, length=1000), clip(start=0, length=1000), clip(start=100, length=200)])
        spans = [(c["start_ms"], c["length_ms"]) for c in s["tracks"][0]["clips"]]
        self.assertEqual(spans, [(0, 1000), (1000, 500)])

    def test_ids_are_unique_across_tracks(self):
        s = show([clip(id="c1")], [clip(id="c1"), clip(start=2000)])
        ids = [c["id"] for t in s["tracks"] for c in t["clips"]]
        self.assertEqual(len(set(ids)), 3)

    def test_file_round_trip_and_default(self):
        shows, current = timeline.normalize_file(None)
        self.assertEqual((current, len(shows[0]["tracks"])), ("Show 1", timeline.DEFAULT_TRACKS))
        data = {"current": "s", "shows": [show([clip()]), show(), {"name": "Two"}]}
        shows, current = timeline.normalize_file(json.loads(json.dumps(data)))
        self.assertEqual(([s["name"] for s in shows], current), (["S", "Two"], "S"))
        self.assertEqual(shows[0], data["shows"][0])


class PlayerTests(unittest.TestCase):
    def test_only_checks_the_candidate_clip_after_a_seek(self):
        s = show([clip(start=i * 200, length=100) for i in range(40)])
        player = timeline.TimelinePlayer()
        player.play(0, 10000)
        with mock.patch.object(timeline, "envelope", wraps=timeline.envelope) as env:
            for ms, lit in [(7800, True), (7900, False), (200, True), (150, False)]:
                player.seek(ms, 0, 10000)
                self.assertEqual(bool(player.frame(0, s, [RED], [], {}, {})), lit)
            self.assertEqual(env.call_count, 4)

    def test_frame_summary(self):
        stats = app.frame_summary(list(range(1, 21)), 2)
        self.assertEqual((stats["p95"], stats["peak"], stats["late"]), (19, 20, 2))
        self.assertEqual(app.frame_summary([], 0), {})

    def at(self, s, ms, below=None, kinds=None, mode="edit"):
        p = timeline.TimelinePlayer()
        p.mode = mode
        p.seek(ms, 0.0, s["length_ms"])
        p.play(0.0, s["length_ms"])
        return p.frame(0.0, s, [RED, BLUE], [RUN], below or {}, kinds or {})

    def test_clip_edges(self):
        s = show([clip(start=1000, length=1000)])
        self.assertEqual(self.at(s, 999), {})
        self.assertEqual(self.at(s, 1000), {1: 200, 2: 100})
        self.assertEqual(self.at(s, 2000), {})

    def test_fades_mix_over_what_is_below(self):
        s = show([clip(length=1000, fade_in_ms=500, fade_out_ms=200)])
        self.assertEqual(self.at(s, 250), {1: 100, 2: 50})
        self.assertEqual(self.at(s, 250, below={1: 100}), {1: 150, 2: 50})
        self.assertEqual(self.at(s, 900), {1: 100, 2: 50})

    def test_top_track_wins_and_the_rest_shows_through(self):
        s = show([clip("Red")], [clip("Blue")])
        self.assertEqual(self.at(s, 0), {1: 200, 2: 100, 3: 80})

    def test_hidden_and_mixed_down_tracks(self):
        s = show({"clips": [clip("Red")], "enabled": False}, {"clips": [clip("Blue")], "level": 0.5})
        self.assertEqual(self.at(s, 0), {1: 25, 3: 40})

    def test_only_brightness_fades_from_dark(self):
        s = show([clip(length=1000, fade_in_ms=1000)])
        kinds = {1: timeline.SNAP, 2: timeline.SOFT}
        # Shutter snaps; pan is in place before the light is up...
        self.assertEqual(self.at(s, 500, kinds=kinds), {1: 200, 2: 100})
        # ...and glides when something was already holding it.
        self.assertEqual(self.at(s, 500, below={1: 0, 2: 0}, kinds=kinds), {1: 200, 2: 50})

    def test_chaser_runs_at_the_show_tempo_and_repeats(self):
        s = show([clip("Run", kind="chaser", length=5000)])  # 120 BPM: 0.5 s steps
        self.assertEqual([self.at(s, ms)[1] for ms in (0, 499, 500, 1000, 1500)], [10, 10, 20, 10, 20])
        fixed = {**RUN, "sync": "bpm"}  # its own 60 BPM
        self.assertEqual(timeline.step_seconds(fixed, 120), 1.0)

    def test_split_chaser_keeps_phase_and_random_order(self):
        whole = show([clip("Run", kind="chaser", id="orig", length=5000)])
        split = show([clip("Run", kind="chaser", id="orig", length=750),
                      clip("Run", 750, 4250, "chaser", id="tail", offset_ms=750, seed_id="orig")])
        for order in ("loop", "random", "once", "bounce"):
            with mock.patch.dict(RUN, order=order):
                for ms in (749, 750, 999, 1000, 2750, 4700):
                    self.assertEqual(self.at(split, ms), self.at(whole, ms))

    def test_missing_look_plays_nothing(self):
        self.assertEqual(self.at(show([clip("Gone")]), 0), {})

    def test_keyframes_interpolate_before_track_mix_without_mutating_source(self):
        points = [[7500, 180], [2500, 0], [2500, 20]]
        s = show([clip(label="Custom", curves={"1": points, "2": points, "3": points})])
        kinds = {1: timeline.LEVEL, 2: timeline.SNAP, 3: timeline.SOFT}
        self.assertEqual(self.at(s, 500, kinds=kinds), {1: 100, 2: 100})
        self.assertEqual(self.at(s, 900, kinds=kinds)[1], 180)
        self.assertEqual(self.at(s, 0, kinds=kinds)[1], 20)
        self.assertEqual(self.at(s, 500, kinds={1: timeline.SOFT})[1], 100)
        s["tracks"][0]["level"] = .5
        self.assertEqual(self.at(s, 500, kinds=kinds)[1], 50)
        self.assertEqual(RED["channels"][1], 200)
        self.assertEqual(timeline.normalize_show(s), s)

    def test_malformed_keyframes(self):
        c = timeline.normalize_clip(clip(curves={"0": [[0, 7]], "1": [None, [0], ["bad", 1]],
                                                "2": [[20000, 300]], "9999": [[0, 7]]}))
        self.assertEqual(c["curves"], {"2": [[10000, 255]]})

    def test_cubic_controls_survive_roundtrip_and_scrubbing(self):
        s = show([clip(curves={"1": [[0, 0, 0, 200], [10000, 200]]})])
        self.assertEqual(timeline.normalize_show(s), s)
        self.assertEqual([self.at(s, ms, kinds={1: timeline.LEVEL})[1]
                          for ms in (750, 500, 250)], [169, 100, 31])

    def test_blind_moves_but_sends_nothing(self):
        self.assertEqual(self.at(show([clip()]), 0, mode="blind"), {})

    def test_transport(self):
        p, s = timeline.TimelinePlayer(), show([clip()])
        p.play(10.0, 10_000)
        self.assertAlmostEqual(p.position(12.5), 2500)
        p.pause(12.5)
        self.assertAlmostEqual(p.position(99), 2500)
        self.assertTrue(p.outputting())
        p.play(20.0, 10_000)
        p.seek(9000, 20.0, 10_000)
        self.assertAlmostEqual(p.advance(20.5, s), 9500)
        p.advance(21.5, s)  # past the end marker
        self.assertEqual((p.state, p.position(30)), ("stopped", 0.0))
        p.seek(4000, 30, 10_000)
        p.play(30, 10_000)
        p.stop(31)
        self.assertAlmostEqual(p.position(40), 5000)
        p.stop(41)
        self.assertEqual(p.position(41), 0.0)

    def test_loop_wraps(self):
        p, s = timeline.TimelinePlayer(), show([clip()], loop=True)
        p.play(0.0, 10_000)
        self.assertAlmostEqual(p.advance(10.25, s), 250)
        self.assertAlmostEqual(p.advance(10.5, s), 500)
        self.assertEqual(p.state, "playing")


def par(fid, addr):
    return {"id": fid, "label": fid, "universe": 1, "start_addr": addr, "mode": "RGB",
            "truss_id": "t", "x": 0.5, "y": 0.1, "audio_sync": True}


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        folder = Path(self.tmp.name)
        shows, name = timeline.normalize_file(None)
        self.patches = [
            mock.patch.object(app, "TIMELINES_FILE", folder / "timelines.json"),
            mock.patch.object(app, "LOOKS_FILE", folder / "looks.json"),
            mock.patch.object(app, "CHASERS_FILE", folder / "chasers.json"),
            mock.patch.object(app.state, "timelines", shows),
            mock.patch.object(app.state, "timeline_name", name),
            mock.patch.object(app.state, "timeline_rev", 1),
            mock.patch.object(app.state, "timeline_player", timeline.TimelinePlayer()),
            mock.patch.object(app.state, "chasers", [chasers.normalize_chaser(RUN)]),
            mock.patch.object(app.state, "chaser_player", chasers.ChaserPlayer()),
            mock.patch.object(app.state, "looks", [looks.normalize_look(RED), looks.normalize_look(BLUE)]),
            mock.patch.object(app.state, "look_player", looks.LookPlayer()),
            mock.patch.object(app.state, "manual_channels", {}),
            mock.patch.object(app.state, "channels", {}),
            mock.patch.object(app.state, "show_channels", {}),
            mock.patch.object(app.state, "audio_enabled", False),
            mock.patch.object(app.state, "fixtures", [par("a", 1)]),
        ]
        for p in self.patches:
            p.start()
        self.sent = mock.AsyncMock(return_value=True)

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def run_msg(self, mtype, handler=None, **msg):
        async def go():
            with mock.patch.object(app.qlc, "set_channels", self.sent):
                return await (handler or app.handle_timeline_message)(mtype, {"type": mtype, **msg})
        return asyncio.run(go())

    def edit(self, *tracks, **extra):
        return self.run_msg("timeline_edit", rev=app.state.timeline_rev, show=show(*tracks, **extra))

    def test_studio_effects_only_save(self):
        msg = {"action": "effect", "boot": app.ENGINE_BOOT_ID, "rev": 1}
        for name in ("Pulse", "Rainbow", "Sweep"):
            result = asyncio.run(app.production_command({**msg, "name": name}))
            self.assertTrue(chasers.find(app.state.chasers, result["name"])["steps"])
            self.assertIsNone(app.state.chaser_player.chaser)
        app.state.timeline_player.mode = "live"
        with self.assertRaises(ValueError):
            asyncio.run(app.production_command({**msg, "name": "Pulse"}))

    def transport(self, action, **msg):
        return self.run_msg("timeline_transport", action=action, **msg)

    def frame(self, updates=()):
        return dict(app.timeline_frame(list(updates), app.time.monotonic()))

    def test_recovery_is_stopped_blind_and_guarded(self):
        args = dict(name="Show 1", boot=app.ENGINE_BOOT_ID, rev=1, pos_ms=200)
        for change in [dict(boot="old"), dict(rev=2), dict(name="Other"), dict(pos_ms=-1)]:
            self.assertFalse(self.transport("recover", **(args | change))["ok"])
        self.assertTrue(self.transport("recover", **args)["ok"])
        p = app.state.timeline_player
        self.assertEqual((p.mode, p.state, p.position(0)), ("blind", "stopped", 200))
        self.transport("play")
        self.assertFalse(self.transport("recover", **args)["ok"])
        with mock.patch.object(app, "channel_kinds", side_effect=AssertionError):
            p.lit = {1, 2}
            self.assertEqual(self.frame([(1, 90)]), {1: 90, 2: 0})
            self.assertEqual(self.frame(), {})
        self.sent.assert_not_called()

    def test_edit_saves_and_refuses_a_stale_copy(self):
        self.assertTrue(self.edit([clip()])["ok"])
        disk = json.loads(app.TIMELINES_FILE.read_text(encoding="utf-8"))
        self.assertEqual((disk["current"], disk["shows"][0]["name"]), ("Show 1", "Show 1"))
        self.assertEqual(disk["shows"][0]["tracks"][0]["clips"][0]["ref"], "Red")
        again = self.run_msg("timeline_edit", rev=1, show=show())
        self.assertTrue(again["stale"])
        self.assertEqual(len(app.current_timeline()["tracks"][0]["clips"]), 1)

    def test_play_lights_and_stop_releases(self):
        self.edit([clip(length=9000)])
        self.assertEqual(self.frame([(7, 5)]), {7: 5})
        self.transport("play")
        self.assertEqual(self.frame([(1, 9), (7, 5)]), {7: 5, 1: 200, 2: 100})
        self.transport("pause")
        self.assertEqual(self.frame()[1], 200)  # held
        self.transport("stop")
        self.assertEqual(self.frame([(1, 9)]), {1: 9, 2: 0})
        self.assertEqual(self.frame(), {})

    def test_desk_wins(self):
        self.edit([clip(length=9000)])
        self.transport("play")
        updates = app.timeline_frame([], app.time.monotonic())
        app.apply_manual_channels(updates, {(1, 1): 7})
        self.assertEqual(dict(updates)[1], 7)

    def test_edit_from_second_window_preserves_live_mixer(self):
        self.edit([clip()])
        self.run_msg("timeline_track", track="t1", level=0.25, enabled=False)
        self.assertTrue(self.edit([clip("Blue")])["ok"])
        track = app.current_timeline()["tracks"][0]
        self.assertEqual((track["level"], track["enabled"], track["clips"][0]["ref"]), (0.25, False, "Blue"))

    def test_live_locks_clip_and_cue_sources(self):
        self.edit([clip("Run", kind="chaser")], cues=[{"ref": "Red"}])
        self.transport("mode", mode="live")
        for action in ("delete_look", "save_look", "update_look"):
            self.assertFalse(self.run_msg(action, app.handle_look_message, name="red")["ok"])
        for action in ("delete_chaser", "update_chaser", "delete_chaser_step"):
            self.assertFalse(self.run_msg(action, app.handle_chaser_message, name="Run", index=0)["ok"])
        self.assertTrue(self.run_msg("update_look", app.handle_look_message, name="Blue", fade_ms=200)["ok"])

    def test_follow_waits_for_fade_and_pause_and_stops_at_last_cue(self):
        self.edit([], cues=[{"ref": "Red", "fade_ms": 1000, "follow_ms": 500},
                            {"ref": "Blue", "follow_ms": 0}])
        rev = app.state.timeline_rev
        self.assertTrue(app.start_cue(0, rev, 10)["ok"])
        player = app.state.look_player
        app.step_look_fade(10.5)
        self.assertEqual(app.state.manual_channels[1, 1], 100)
        player.set_paused(True, 10.5)
        app.step_look_fade(20)
        self.assertEqual(player.status(20)["follow_ms"], 1000)
        self.assertEqual(app.state.manual_channels[1, 1], 100)
        player.set_paused(False, 20)
        app.step_look_fade(20.9)
        self.assertEqual(player.name, "Red")
        app.step_look_fade(21)
        app.step_look_fade(21.1)
        self.assertEqual(player.name, "Blue")
        self.assertEqual(app.state.manual_channels[1, 1], 50)
        self.assertIsNone(player.follow_at)

    def test_follow_disarms_on_revision_change_blind_or_blackout(self):
        self.edit([], cues=[{"ref": "Red", "follow_ms": 100}, {"ref": "Blue"}])
        for reason in ("revision", "blind", "blackout"):
            app.state.timeline_player.mode = "edit"
            self.assertTrue(app.start_cue(0, app.state.timeline_rev, 10)["ok"])
            if reason == "revision":
                app.state.timeline_rev += 1
            elif reason == "blind":
                app.state.timeline_player.mode = "blind"
            else:
                with mock.patch.object(app.qlc, "set_channels", self.sent):
                    asyncio.run(app.blackout_universe(1))
            app.step_look_fade(11)
            self.assertNotEqual(app.state.look_player.name, "Blue")
            self.assertIsNone(app.state.look_player.follow_at)

    def test_pause_request_checks_current_cue(self):
        self.edit([], cues=[{"ref": "Red", "follow_ms": 1000}, {"ref": "Blue"}])
        rev = app.state.timeline_rev
        self.run_msg("go_look", app.handle_look_message, name="Red", cue=0, rev=rev)
        request = {"name": "Red", "cue": 0, "rev": rev, "paused": True}
        self.assertTrue(self.run_msg("cue_pause", app.handle_look_message, **request)["ok"])
        self.assertIsNotNone(app.state.look_player.paused_at)
        request["paused"] = False
        self.assertTrue(self.run_msg("cue_pause", app.handle_look_message, **request)["ok"])
        self.assertIsNone(app.state.look_player.paused_at)
        self.run_msg("go_look", app.handle_look_message, name="Blue", cue=1, rev=rev)
        self.assertFalse(self.run_msg("cue_pause", app.handle_look_message, **request)["ok"])

    def test_linked_palette_and_stale_cue(self):
        self.edit([], cues=[{"ref": "Red", "palette": "Cool"}],
                  palettes=[{"name": "Cool", "channels": {"1": 32}}],
                  markers=[{"name": "B", "ms": 500}, {"name": "A", "ms": 200}])
        self.assertEqual([m["name"] for m in app.current_timeline()["markers"]], ["A", "B"])
        go = lambda rev: self.run_msg("go_look", app.handle_look_message, name="Red", cue=0, rev=rev)
        self.assertFalse(go(1)["ok"])
        self.assertTrue(go(app.state.timeline_rev)["ok"])
        self.assertEqual(app.state.look_player.step(app.time.monotonic())[0], {1: 32, 2: 100})
        self.assertEqual(app.state.looks[0]["channels"][1], 200)
        self.run_msg("update_look", app.handle_look_message, name="Red", new_name="Warm")
        self.assertEqual(app.current_timeline()["cues"][0]["ref"], "Warm")

    def test_live_refuses_edits_but_mixes(self):
        self.edit([clip(length=9000)])
        self.transport("mode", mode="live")
        self.assertFalse(self.edit([])["ok"])
        self.assertFalse(self.run_msg("timeline_rename", new_name="X")["ok"])
        self.assertTrue(self.run_msg("timeline_track", track="t1", level=0.5)["ok"])
        self.transport("play")
        self.assertEqual(self.frame(), {1: 100, 2: 50})
        self.assertTrue(self.run_msg("timeline_track", track="t1", enabled=False)["ok"])
        self.assertEqual(self.frame(), {1: 0, 2: 0})

    def test_takes_turns_with_looks_and_chasers(self):
        self.edit([clip(length=9000)])
        app.state.chaser_player.go(app.state.chasers[0], {}, 0.0)
        app.state.look_player.name = "Blue"
        app.state.manual_channels.update({(1, 1): 50, (1, 3): 80})
        # Blind leaves them alone.
        self.transport("mode", mode="blind")
        self.transport("play")
        self.assertIsNotNone(app.state.chaser_player.chaser)
        self.transport("mode", mode="edit")
        self.assertIsNone(app.state.chaser_player.chaser)
        self.assertEqual(app.state.manual_channels, {})
        # Channel 1 is taken over without a blink; 3 goes dark.
        self.sent.assert_awaited_once_with([(3, 0)])
        self.assertTrue(self.run_msg("go_look", app.handle_look_message, name="Blue")["ok"])
        self.assertEqual(app.state.timeline_player.state, "stopped")
        self.transport("play")
        self.assertTrue(self.run_msg("go_chaser", app.handle_chaser_message, name="Run")["ok"])
        self.assertEqual(app.state.timeline_player.state, "stopped")

    def test_hand_set_desk_faders_stay(self):
        self.edit([clip(length=9000)])
        app.state.manual_channels[(1, 1)] = 33
        self.transport("play")
        self.assertEqual(app.state.manual_channels, {(1, 1): 33})

    def test_blackout_stops_and_keeps_the_place(self):
        self.edit([clip(length=9000)])
        self.transport("seek", pos_ms=3000)
        self.transport("play")

        async def go():
            with mock.patch.object(app.qlc, "set_channels", self.sent), \
                    mock.patch.object(app.ui_hub, "broadcast", mock.AsyncMock()):
                await app.blackout_universe(1)
                await app.blackout_universe(1)
        asyncio.run(go())
        player = app.state.timeline_player
        self.assertEqual(player.state, "stopped")
        self.assertGreaterEqual(player.position(0), 3000)

    def test_shows(self):
        self.assertTrue(self.run_msg("timeline_new", name="Song 2")["ok"])
        self.assertEqual(app.state.timeline_name, "Song 2")
        self.assertFalse(self.run_msg("timeline_new", name="song 2")["ok"])
        self.assertTrue(self.run_msg("timeline_rename", new_name="Finale")["ok"])
        self.assertFalse(self.run_msg("timeline_rename", new_name="Show 1")["ok"])
        self.assertTrue(self.run_msg("timeline_open", name="Show 1")["ok"])
        self.transport("play")
        self.assertFalse(self.run_msg("timeline_open", name="Finale")["ok"])
        self.transport("stop")
        self.assertFalse(self.run_msg("timeline_delete", name="Finale")["ok"])  # not the open one
        self.assertTrue(self.run_msg("timeline_delete", name="Show 1")["ok"])
        self.assertTrue(self.run_msg("timeline_delete", name="Finale")["ok"])
        self.assertEqual([s["name"] for s in app.state.timelines], ["Show 1"])

    def test_renaming_a_look_or_chaser_keeps_its_clips(self):
        self.edit([clip()], [clip("Run", kind="chaser")])
        rev = app.state.timeline_rev
        self.run_msg("update_look", app.handle_look_message, name="Red", new_name="Warm")
        self.run_msg("update_chaser", app.handle_chaser_message, name="Run", new_name="Jog")
        refs = [t["clips"][0]["ref"] for t in app.current_timeline()["tracks"]]
        self.assertEqual(refs, ["Warm", "Jog"])
        self.assertEqual(app.state.timeline_rev, rev + 2)

    def test_bad_messages_are_answered(self):
        for action, extra in (("fly", {}), ("seek", {"pos_ms": "x"}), ("seek", {"pos_ms": float("nan")}),
                              ("mode", {"mode": "x"})):
            self.assertFalse(self.transport(action, **extra)["ok"])
        self.assertFalse(self.run_msg("timeline_track", track="nope")["ok"])
        self.assertFalse(self.run_msg("timeline_edit", rev=1, show=[1])["ok"])

    def test_snapshot_and_channel_kinds(self):
        payload = app.get_full_snapshot()["timeline"]
        json.dumps(payload)
        self.assertEqual((payload["shows"], payload["status"]["state"]), (["Show 1"], "stopped"))
        kinds = app.channel_kinds([par("a", 1), {**par("b", 10), "mode": "BEAMSD"}])
        self.assertEqual({kinds[1], kinds[2], kinds[3]}, {timeline.LEVEL})
        head = {**par("b", 10), "mode": "BEAMSD"}
        self.assertEqual(kinds[app.fixture_profiles.role_channel(head, "pan")], timeline.SOFT)
        self.assertEqual(kinds[app.fixture_profiles.role_channel(head, "dimmer")], timeline.LEVEL)
        self.assertIn(timeline.SNAP, kinds.values())

    def test_unreadable_file_is_kept(self):
        app.TIMELINES_FILE.write_text("{", encoding="utf-8")
        with mock.patch("builtins.print"):
            shows, _name = app.load_timelines_from_disk()
        self.assertEqual(len(shows), 1)
        self.assertEqual(len(list(Path(self.tmp.name).glob("timelines.json.unreadable-*"))), 1)


if __name__ == "__main__":
    unittest.main()
