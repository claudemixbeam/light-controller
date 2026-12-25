"""The app must start and run without `soundcard` or a working audio device.

No stubbing: these tests import the real app. Import fallbacks are checked in
a subprocess so the module under test is loaded fresh.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import app

HERE = Path(__file__).resolve().parent.parent  # repo root (this file lives in tests/)

PROBE = """
import app
print("sc_none=%s" % (app.sc is None))
print("err=%s" % app.SOUNDCARD_IMPORT_ERROR)
"""


def run_probe(extra_path: str | None = None, block_import: bool = False) -> str:
    code = PROBE
    if block_import:
        # A None entry in sys.modules makes `import soundcard` raise ImportError.
        code = "import sys\nsys.modules['soundcard'] = None\n" + PROBE
    env = dict(os.environ)
    paths = [p for p in (extra_path, str(HERE)) if p]
    env["PYTHONPATH"] = os.pathsep.join(paths)
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(HERE),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    if result.returncode != 0:
        raise AssertionError(f"import app failed:\n{result.stderr}")
    return result.stdout


class SoundcardImportTests(unittest.TestCase):
    def test_import_works_when_soundcard_is_missing(self):
        out = run_probe(block_import=True)
        self.assertIn("sc_none=True", out)
        self.assertRegex(out, r"err=\w*Error: ")

    def test_import_works_when_soundcard_crashes_on_import(self):
        # soundcard raises non-ImportError errors (e.g. no PulseAudio server).
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "soundcard.py").write_text(
                "raise RuntimeError('no audio server')\n", encoding="utf-8"
            )
            out = run_probe(extra_path=tmp)
        self.assertIn("sc_none=True", out)
        self.assertIn("err=RuntimeError: no audio server", out)


class AudioAvailabilityTests(unittest.TestCase):
    def setUp(self) -> None:
        s = app.state
        self.saved = (
            s.audio_enabled,
            s.audio_available,
            s.audio_resume_pending,
            s.audio_paused_by_blackout,
            s.audio_device_name,
            s.audio_error,
            dict(s.manual_channels),
            s.config["lighting"].get("audio_enabled"),
        )
        s.audio_available = True
        s.audio_resume_pending = False
        s.audio_paused_by_blackout = False
        s.audio_enabled = True

    def tearDown(self) -> None:
        s = app.state
        (
            s.audio_enabled,
            s.audio_available,
            s.audio_resume_pending,
            s.audio_paused_by_blackout,
            s.audio_device_name,
            s.audio_error,
            manual,
            cfg_audio,
        ) = self.saved
        s.manual_channels.clear()
        s.manual_channels.update(manual)
        s.config["lighting"]["audio_enabled"] = cfg_audio

    def test_start_without_soundcard_disables_audio_and_reports_it(self):
        with mock.patch.object(app, "sc", None), mock.patch.object(
            app, "SOUNDCARD_IMPORT_ERROR", "ImportError: nope"
        ):
            thread = app.start_audio_capture(threading.Event())
        self.assertIsNone(thread)
        self.assertFalse(app.state.audio_available)
        self.assertFalse(app.state.audio_enabled)
        self.assertTrue(app.state.audio_resume_pending)
        snap = app.get_full_snapshot()
        self.assertFalse(snap["audio_available"])
        self.assertFalse(snap["audio_enabled"])
        self.assertIn("soundcard not available", snap["audio_error"])
        self.assertEqual(snap["audio_device"], "Unavailable")

    def test_turning_audio_on_while_unavailable_stays_off(self):
        app.state.mark_audio_unavailable("No audio device")
        app.state.set_audio_enabled(False)
        self.assertFalse(app.state.audio_resume_pending)
        app.state.set_audio_enabled(True)
        self.assertFalse(app.state.audio_enabled)
        self.assertTrue(app.state.audio_resume_pending)

    def test_saved_config_keeps_the_users_choice(self):
        app.state.mark_audio_unavailable("No audio device")
        app.state.persist_runtime_to_config(write_to_disk=False)
        self.assertTrue(app.state.config["lighting"]["audio_enabled"])

    def test_device_coming_back_restores_audio(self):
        app.state.mark_audio_unavailable("No audio device")
        app.state.mark_audio_available("Speakers")
        self.assertTrue(app.state.audio_available)
        self.assertTrue(app.state.audio_enabled)
        self.assertIsNone(app.state.audio_error)
        self.assertEqual(app.state.audio_device_name, "Speakers")

    def test_device_coming_back_does_not_undo_a_blackout(self):
        app.state.mark_audio_unavailable("No audio device")
        app.state.set_audio_enabled(False, blackout=True)
        app.state.mark_audio_available("Speakers")
        self.assertFalse(app.state.audio_enabled)

    def test_capture_rejects_a_physical_microphone(self):
        card = mock.Mock()
        card.get_microphone.return_value.isloopback = False
        stop = threading.Event()
        with mock.patch.object(app, "sc", card), mock.patch.object(
            app.time, "sleep", lambda _: stop.set()
        ):
            app.audio_capture_thread(stop)
        card.get_microphone.return_value.recorder.assert_not_called()
        self.assertFalse(app.state.audio_available)

    def test_capture_thread_marks_missing_device_unavailable(self):
        class NoDevice:
            def default_speaker(self):
                raise RuntimeError("no default speaker")

        stop = threading.Event()

        def fake_sleep(_seconds):
            stop.set()

        with mock.patch.object(app, "sc", NoDevice()), mock.patch.object(
            app.time, "sleep", fake_sleep
        ):
            app.audio_capture_thread(stop)
        self.assertFalse(app.state.audio_available)
        self.assertFalse(app.state.audio_enabled)
        self.assertIn("no default speaker", app.state.audio_error)

    def test_capture_thread_marks_unopenable_device_unavailable(self):
        class BadMic:
            def recorder(self, **_kwargs):
                raise OSError("device busy")

        class Speaker:
            name = "Speakers"

        class Card:
            def default_speaker(self):
                return Speaker()

            def get_microphone(self, **_kwargs):
                return BadMic()

        stop = threading.Event()
        sleeps: list[float] = []

        def fake_sleep(seconds):
            sleeps.append(seconds)
            if seconds >= 1.0:  # the "no stream at any rate" back-off
                stop.set()

        with mock.patch.object(app, "sc", Card()), mock.patch.object(
            app.time, "sleep", fake_sleep
        ):
            app.audio_capture_thread(stop)
        self.assertFalse(app.state.audio_available)
        self.assertFalse(app.state.audio_enabled)
        self.assertIn("device busy", app.state.audio_error)


if __name__ == "__main__":
    unittest.main()
