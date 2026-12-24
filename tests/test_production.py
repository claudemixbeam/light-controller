"""Production tools with in-memory shows and no hardware."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, AsyncMock

import app
import auto_dj
import production
import showfiles
import timeline


def fixture(name="A", addr=1, mode="MOVING", universe=1):
    return dict(id=name, label=name, mode=mode, start_addr=addr, universe=universe)


class OutputTests(unittest.TestCase):
    def test_preserve_patch_and_reservations(self):
        rig = [fixture(), fixture("B",5,"RGB"), fixture("C",9,"RGB"), fixture("D",1,"RGB",2)]
        changes = production.patch_plan(rig, {12})
        self.assertEqual([(c["id"], c["new"]) for c in changes], [("B",13)])
        self.assertEqual(rig[1]["start_addr"],5)
        with self.assertRaises(ValueError):
            production.patch_plan(rig, range(1,513))

    def test_zones_and_fine_channels(self):
        guard = production.OutputLimits({"enabled": True, "zone":[100,150,50,150]}, [fixture()])
        self.assertEqual(guard.exclude([(1,200),(2,110),(3,50)], {1:0,2:90}), [(3,50)])
        self.assertEqual(guard.exclude([(1,180)], {1:10,2:10}), [(1,180)])
        self.assertEqual(guard.exclude([(1,180)], {}), [])
        with self.assertRaises(ValueError):
            production.limits({"zone":[120,40,0,255]})

    def test_limits_and_repeated_rises(self):
        guard = production.OutputLimits(dict(enabled=True,brightness=50,pan_min=20,tilt_max=220,rise_ms=800),
                                       [fixture(),fixture("B",1,"RGB",2)])
        self.assertEqual(guard.apply(1,0,0,90),20)
        self.assertEqual(guard.apply(2,255,0,90),220)
        self.assertEqual(guard.apply(3,255,0,0),128)
        self.assertEqual(guard.apply(3,0,.1,128),0)
        self.assertEqual(guard.apply(3,255,.3,0),0)
        self.assertEqual(guard.apply(3,255,.81,0),128)
        self.assertEqual(guard.apply(4,255,0,0),255)
        self.assertEqual(guard.apply(513,255,0,0),128)
        with self.assertRaises(ValueError):
            production.limits(dict(pan_min=230,pan_max=12))

    def test_session_limits_at_final_output(self):
        guard = production.OutputLimits(dict(enabled=True,brightness=25), [fixture()])
        with patch.object(app.state,"output_limits",guard), patch.object(app.state,"channels",{}), \
             patch.object(app.direct_output,"set_channel") as send, \
             patch.object(app.qlc,"protected_map",return_value={4:11,5:None}), \
             patch.object(app.qlc,"send_raw",AsyncMock(return_value=True)):
            bridge = app.QlcBridge()
            with patch.object(bridge,"protected_map",return_value={4:11,5:None}), \
                    patch.object(bridge,"send_raw",AsyncMock(return_value=True)):
                asyncio.run(bridge.set_channels([(3,255),(4,255),(5,90)], force=True))
            self.assertEqual(app.state.channels,{3:64,4:11})
            self.assertEqual(send.call_count,2)


class RehearsalTests(unittest.TestCase):
    def setUp(self):
        clip = dict(kind="look", ref="Sun", start_ms=100, length_ms=1000)
        self.show = timeline.normalize_show(dict(name="Song", length_ms=2000,
            tracks=[{"name":"A","clips":[clip]},{"name":"B","clips":[clip]}]))
        self.enterContext(patch.multiple(app.state, timelines=[self.show],timeline_name="Song",
            timeline_player=timeline.TimelinePlayer(), fixtures=[fixture()], timeline_rev=7,
            looks=[{"name":"Sun","channels":{3:70}}], chasers=[]))

    def call(self, action, **kwargs):
        return asyncio.run(app.production_command(dict(action=action,boot=app.ENGINE_BOOT_ID,rev=7,**kwargs)))

    def test_inspect_does_not_move_live_transport_or_write(self):
        app.state.timeline_player.play(0,2000)
        with patch.object(app.qlc,"set_channels",AsyncMock()) as send:
            self.assertEqual(self.call("frame",ms=500)["values"], {3:70})
            self.assertEqual(self.call("frame",ms=0)["values"], {})
            issues = self.call("report")["issues"]
            self.assertTrue(any("share channel 3" in s for s in issues))
            self.assertTrue(any("No clips" in s for s in issues))
            self.assertEqual(app.state.timeline_player.state,"playing")
            send.assert_not_called()

    def test_history_restores_a_copy(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        file = root/"timelines.json"
        self.enterContext(patch.multiple(app,CONFIG_DIR=root,TIMELINES_FILE=file))
        file.write_text(json.dumps({"current":"Song","shows":[self.show]}))
        showfiles.backup(file)
        key, = self.call("versions")["keys"]
        self.assertEqual(self.call("list_version",key=key)["names"],["Song"])
        self.call("restore",key=key,name="Song")
        self.assertEqual(app.state.timeline_name,"Song")
        self.assertEqual([s["name"] for s in app.state.timelines],["Song","Song restored"])
        with self.assertRaises(ValueError):
            self.call("restore",key="../config",name="Song")

    def test_compare_all_personalities_without_live_state(self):
        cfg = app.state.dj.settings()
        result = self.call("compare",samples=[[130,125,115]]*55,bpm=120)["frames"]
        self.assertEqual(set(result),set(auto_dj.PERSONALITIES))
        self.assertLess(result["Subtle"][-1][2],result["Festival"][-1][2])
        self.assertEqual(app.state.dj.settings(),cfg)
        with self.assertRaises(ValueError):
            self.call("compare",samples=[[300,2,3]],bpm=120)

    def test_genre_memory(self):
        dj=auto_dj.AutoDJ()
        dj.configure(dict(venue="Hall",reactions={"Rock":"Festival","EDM":"invalid"}),set())
        dj.step(1,.5,.3,.6,True,genre="Rock")
        self.assertEqual(dj.status()["effective"],"Festival")
        dj.step(2,.5,.3,.6,True,genre="EDM")
        self.assertEqual(dj.status()["effective"],"Balanced")
