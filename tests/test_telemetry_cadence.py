import unittest

import app


class TelemetryTests(unittest.TestCase):
    def test_heartbeat_and_immediate_changes(self):
        cadence = app.TelemetryCadence()
        frame = {"channels": {"1": 100}, "timeline": {"pos_ms": 0}}
        self.assertTrue(cadence.due(frame, 0))
        for tick in range(1, 8):
            self.assertFalse(cadence.due(dict(frame), tick / 30))
        self.assertEqual(cadence.skipped, 7)
        self.assertTrue(cadence.due(frame, .25))
        self.assertTrue(cadence.due(dict(frame, channels={}), .26))
        self.assertTrue(cadence.due(frame, .27))
        self.assertTrue(cadence.due(dict(frame, health={"cpu": 0}), .28))

    def test_playback_is_never_decimated(self):
        cadence = app.TelemetryCadence()
        for tick in range(300):
            self.assertTrue(cadence.due({"timeline": {"pos_ms": tick * 33}}, tick / 30))
