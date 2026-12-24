"""Auto DJ takes use existing timelines and fixed-tempo chasers."""
import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app
import chasers
import dj_recording
import timeline


class Recording(unittest.TestCase):
    def setUp(self):
        self.take = dj_recording.Take()
        self.take.active = True

    def test_capture_roundtrip_and_clip_boundary(self):
        for i in range(275):
            self.take.sample(10 + i/10, "Intro" if i < 40 else "Verse", [(1, i % 256)])
        self.take.stop()
        show, sources = self.take.build("Test", [], [])
        self.assertEqual(len(sources), 2)
        self.assertEqual(show["markers"][1]["ms"], 4000)
        sources = chasers.normalize_chasers(json.loads(json.dumps(chasers.to_json(sources))))
        show = timeline.normalize_show(json.loads(json.dumps(show)))
        player = timeline.TimelinePlayer()
        player.play(0, show["length_ms"])
        for i in [0, 1, 3, 9, 33, 255, 256, 257, 274]:
            player.seek(100*i + 1, 0, show["length_ms"])
            self.assertEqual(player.frame(0, show, [], sources, {}, {}), {1:i%256})
        with self.assertRaises(ValueError):
            self.take.build("test", [show], [])

    def test_limit_and_timing(self):
        self.take.maximum = 5
        for when in [0, .01, .3, .4]:
            self.take.sample(when, "Build", [(1, round(when*100))])
        self.assertFalse(self.take.active)
        self.assertEqual([x["channels"][1] for x in self.take.frames], [0,0,0,30,40])
        with self.assertRaises(ValueError):
            self.take.build("Full", [], [{}] * chasers.MAX_CHASERS)

    def test_save_preserves_active_show_and_failed_write_keeps_take(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(app, TIMELINES_FILE=root/"timelines.json", CHASERS_FILE=root/"chasers.json"))
        self.enterContext(patch.multiple(app.state, take=self.take, chasers=[], timelines=[timeline.new_show("First")],
                                         timeline_name="First", timeline_player=timeline.TimelinePlayer()))
        self.take.sample(1,"Intro",[(1,33)])
        asyncio.run(app.recording_command({"action":"stop"}))
        command = {"action":"save", "name":"Second"}
        replace = os.replace
        def fail_second(src, dest):
            if dest == app.TIMELINES_FILE:
                raise OSError()
            replace(src, dest)
        with patch.object(app.os,"replace",side_effect=fail_second):
            with self.assertRaises(OSError):
                asyncio.run(app.recording_command(command))
        self.assertFalse(app.CHASERS_FILE.exists())
        async def concurrent_edit():
            job = asyncio.create_task(app.recording_command(command))
            await asyncio.sleep(0)
            app.state.library_revision += 1
            await job
        with self.assertRaises(ValueError):
            asyncio.run(concurrent_edit())
        self.assertTrue(app.state.take.frames)
        self.assertFalse(app.state.chasers)
        asyncio.run(app.recording_command(command))
        disk = json.loads(app.TIMELINES_FILE.read_text())
        self.assertEqual(disk["current"], "First")
        self.assertEqual(disk["shows"][1]["name"], "Second")
        self.assertFalse(app.state.take.frames)
        self.assertEqual(len(app.state.chasers), 1)
