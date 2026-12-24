import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import app
import saver


class SaverTests(unittest.TestCase):
    def setUp(self):
        self.written, self.results = [], []
        self.gate = threading.Event()
        self.gate.set()

        def write(path, text):
            self.gate.wait(5)
            if text == "bad":
                raise OSError("disk full")
            self.written.append((path.name, text))

        self.saver = saver.Saver(write, lambda path, error: self.results.append((path.name, error and str(error))))
        self.addCleanup(self.saver.stop)
        self.addCleanup(self.gate.set)

    def test_at_once_until_started(self):
        self.saver.save(Path("a"), "1")
        self.assertEqual(self.written, [("a", "1")])
        with self.assertRaises(OSError):
            self.saver.save(Path("a"), "bad")

    def test_slow_disk_does_not_hold_the_caller_and_the_newest_wins(self):
        self.saver.start()
        self.gate.clear()
        began = time.perf_counter()
        self.saver.save(Path("a"), "1")
        time.sleep(0.05)
        for text in "2345":
            self.saver.save(Path("a"), text)
        self.saver.save(Path("b"), "x")
        self.assertLess(time.perf_counter() - began, 1.0)
        self.assertFalse(self.saver.flush(0.05))
        self.gate.set()
        self.assertTrue(self.saver.flush())
        self.assertEqual(self.written, [("a", "1"), ("a", "5"), ("b", "x")])

    def test_error_is_reported_and_the_next_save_works(self):
        self.saver.start()
        self.saver.save(Path("a"), "bad")
        self.saver.flush()
        self.saver.save(Path("a"), "ok")
        self.saver.flush()
        self.assertEqual(self.results, [("a", "disk full"), ("a", None)])

    def test_text_can_be_made_on_the_save_thread(self):
        self.saver.save(Path("a"), lambda: "1")
        self.saver.start()
        made_on = []
        self.saver.save(Path("a"), lambda: made_on.append(threading.current_thread()) or "2")
        self.saver.flush()
        self.assertEqual(self.written, [("a", "1"), ("a", "2")])
        self.assertIsNot(made_on[0], threading.current_thread())

    def test_stop_writes_the_rest(self):
        self.saver.start()
        for i in range(5):
            self.saver.save(Path(str(i)), "x")
        self.saver.stop()
        self.assertEqual(len(self.written), 5)


class AppSaveTests(unittest.TestCase):
    def test_direct_write_never_loses_to_an_older_waiting_one(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "looks.json"
            app.DISK.start()
            try:
                app.save_json(path, {"n": 1})
                app.write_json_atomic(path, {"n": 2})
                app.DISK.flush()
                self.assertIn('"n": 2', path.read_text(encoding="utf-8"))
            finally:
                app.DISK.stop()

    def test_failed_save_is_shown(self):
        with mock.patch.object(app.state, "config_error", None):
            app.note_save(Path("looks.json"), OSError("disk full"))
            self.assertIn("looks.json", app.state.config_error)
            app.note_save(Path("looks.json"), None)
            self.assertIsNone(app.state.config_error)
            app.state.config_error = "Invalid config JSON"
            app.note_save(Path("looks.json"), None)
            self.assertEqual(app.state.config_error, "Invalid config JSON")


if __name__ == "__main__":
    unittest.main()
