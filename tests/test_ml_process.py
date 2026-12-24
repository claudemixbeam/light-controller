"""The music analysis runs outside the engine and may fail without harm."""
import socket
import threading
import time
import unittest
from unittest import mock

import numpy as np

import audio_ml
import ml_process

RATE = 22050
CONFIG = {"beat_tracker": "beatnet", "beat_source": "ml", "classifier": "off"}


class FakeBeats:
    """A beat every 0.5 s of audio, a downbeat every 2 s."""
    rate = RATE
    hop = 441

    def __init__(self, *_args):
        self.n = 0

    def step(self, _frame):
        self.n += 1
        if self.n % 25:
            return []
        return [self.n % 100 == 0]


class ThreadChild:
    """The child's code on a thread, so tests can use fake models."""
    returncode = None

    def __init__(self, port, token):
        self.link = ml_process.Link(socket.create_connection(("127.0.0.1", port), 5))
        self.link.send(["hello", token])
        self.side = ml_process.Reporter(self.link)
        for target in (self.side.report, self.read):
            threading.Thread(target=self.quietly, args=(target,), daemon=True).start()

    @staticmethod
    def quietly(target):
        try:
            target()
        except (OSError, EOFError):
            pass

    def read(self):
        while True:
            self.side.on_request(*self.link.recv())

    def poll(self):
        return self.returncode

    def kill(self):
        self.returncode = 1
        for worker in self.side.workers.values():
            worker.halt()
        self.link.close()

    def wait(self, timeout=None):
        return self.returncode


def until(check, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.01)
    return False


class MusicProcessTests(unittest.TestCase):
    def setUp(self):
        self.children = []

        def spawn(_self, port, token):
            self.children.append(ThreadChild(port, token))
            return self.children[-1]

        for patch in (mock.patch.object(ml_process.MusicProcess, "_spawn", spawn),
                      mock.patch.object(ml_process, "MIN_RESTART_SEC", 0.05),
                      mock.patch.object(audio_ml, "BeatNetBackend", FakeBeats)):
            patch.start()
            self.addCleanup(patch.stop)

    def make(self, **config):
        music = ml_process.MusicProcess({**CONFIG, **config})
        music.start()
        self.addCleanup(music.stop)
        return music

    def running(self, music):
        return until(lambda: music.status(time.monotonic())["beat"]["state"] == "running")

    def play(self, music, seconds, pause=0.0):
        """Audio faster than real time, dated as if it had just been heard."""
        now = time.monotonic() - seconds
        for i in range(int(seconds * RATE) // 441):
            music.feed(np.full(441, 0.2, dtype=np.float32), RATE, now + (i + 1) * 441 / RATE)
            if pause and i % 10 == 9:
                time.sleep(pause)  # the tracker drops audio when it falls behind

    def test_beats_and_status_come_back(self):
        music = self.make()
        self.assertTrue(self.running(music))
        self.assertTrue(music.drives_beat(time.monotonic()))
        self.play(music, 4.0, pause=0.04)
        self.assertTrue(until(lambda: music.bpm() is not None))
        self.assertAlmostEqual(music.bpm(), 120.0, delta=1.0)
        self.assertTrue(until(lambda: music.take_beats(time.monotonic())))
        self.assertGreater(music.energy, 0.5)

    def test_child_that_dies_is_started_again(self):
        music = self.make()
        self.assertTrue(self.running(music))
        self.children[0].kill()
        self.assertTrue(until(lambda: len(self.children) == 2))
        self.assertTrue(self.running(music))

    def test_quiet_child_does_not_own_the_kick(self):
        music = self.make()
        self.assertTrue(self.running(music))
        with mock.patch.object(ml_process, "QUIET_SEC", -1.0):
            self.assertFalse(music.drives_beat(time.monotonic()))

    def test_hung_child_is_replaced(self):
        with mock.patch.object(ml_process, "HUNG_SEC", 0.2), mock.patch.object(ml_process, "ALIVE_EVERY_SEC", 60.0):
            self.make()
            self.assertTrue(until(lambda: len(self.children) >= 2))

    def test_audio_never_waits_for_the_child(self):
        music = self.make()
        self.assertTrue(self.running(music))
        with mock.patch.object(ml_process.Link, "send", side_effect=lambda *_a: time.sleep(0.5)):
            began = time.perf_counter()
            self.play(music, 30.0)
            self.assertLess(time.perf_counter() - began, 0.5)
        self.assertLessEqual(music._waiting_sec, ml_process.MAX_WAITING_SEC + 0.1)

    def test_switching_off_ends_the_child(self):
        music = self.make()
        self.assertTrue(self.running(music))
        music.reconfigure({**CONFIG, "beat_tracker": "off"})
        self.assertTrue(until(lambda: self.children[0].returncode is not None))
        self.assertEqual(music.status(time.monotonic())["beat"]["state"], "off")
        self.assertEqual(len(self.children), 1)

    def test_news_from_a_replaced_worker_is_dropped(self):
        music = self.make()
        self.assertTrue(self.running(music))
        old = music._beat_worker
        music.reconfigure({**CONFIG, "cpu_threads": 2})
        self.assertIsNot(music._beat_worker, old)
        music._on_message(["status", old.number, "beatnet", "error", "old"])
        self.assertNotEqual(music._beat_worker.status.error, "old")

    def test_labels_cross_over(self):
        music = ml_process.MusicProcess({"beat_tracker": "off", "classifier": "panns"})
        music._tag_worker = music._make_worker("ml-tags", "panns", {})
        music._on_message(["labels", 1, {"techno": 0.6}, [["Techno", 0.6]], 9.0])
        self.assertEqual(music.dj_genre(10.0), "EDM")
        self.assertEqual(music.status(10.0)["tags"]["labels"], [["Techno", 0.6]])


class RealChildTests(unittest.TestCase):
    def test_child_starts_and_ends_with_the_engine(self):
        music = ml_process.MusicProcess(CONFIG)
        link = music._connect()
        proc = music._proc
        self.addCleanup(music._end_child)
        self.assertEqual(link.recv()[0][0], "alive")
        link.close()  # what a killed engine looks like from there
        self.assertEqual(proc.wait(timeout=10), 0)


class CreateTests(unittest.TestCase):
    def test_no_process_without_packages(self):
        with mock.patch.object(ml_process.importlib.util, "find_spec", return_value=None):
            self.assertIs(type(ml_process.create({})), audio_ml.MusicAnalyzer)
        with mock.patch.object(ml_process.importlib.util, "find_spec", return_value=object()):
            self.assertIsInstance(ml_process.create({}), ml_process.MusicProcess)


if __name__ == "__main__":
    unittest.main()
