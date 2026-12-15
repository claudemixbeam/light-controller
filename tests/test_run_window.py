"""run.py --window: flag handling and the default-browser fallback."""

from __future__ import annotations

import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import run


class WindowFlagTests(unittest.TestCase):
    def test_flag_is_removed_before_engine_args(self):
        args, window = run.split_window_flag(["--window", "-v", "DEBUG"])
        self.assertTrue(window)
        self.assertEqual(args, ["-v", "DEBUG"])
        self.assertEqual(run.split_window_flag(["-v"]), (["-v"], False))
        self.assertEqual(run.split_window_flag(["-w"]), ([], True))

    def test_window_mode_stops_web_opening_a_browser_tab(self):
        engine, web = run.build_children(["-v"], window=True)
        self.assertEqual(engine.args, ["app.py", "--engine", "-v"])
        self.assertEqual(web.env.get("LC_NO_BROWSER"), "1")
        _, web = run.build_children([], window=False)
        self.assertNotIn("LC_NO_BROWSER", web.env)

    def test_child_env_reaches_process(self):
        child = run.Child("t", ["-c", "pass"])
        child.env["LC_NO_BROWSER"] = "1"
        with mock.patch.object(run.subprocess, "Popen") as popen:
            child.start()
        self.assertEqual(popen.call_args.kwargs["env"]["LC_NO_BROWSER"], "1")


class DashboardUrlTests(unittest.TestCase):
    def _url_with(self, server):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config"
            cfg.mkdir()
            if server is not None:
                (cfg / "config.json").write_text(json.dumps({"server": server}), encoding="utf-8")
            with mock.patch.object(run, "BASE_DIR", Path(tmp)):
                return run.dashboard_url()

    def test_reads_port_and_defaults(self):
        self.assertEqual(self._url_with({"port": 8123}), "http://127.0.0.1:8123")
        self.assertEqual(self._url_with(None), "http://127.0.0.1:8000")
        self.assertEqual(self._url_with({"host": "0.0.0.0", "port": 9000}), "http://127.0.0.1:9000")


class FallbackTests(unittest.TestCase):
    def test_fallback_uses_default_browser(self):
        with mock.patch.object(run.webbrowser, "open") as wb_open:
            run.open_default_browser("http://127.0.0.1:8000", "test")
        wb_open.assert_called_once_with("http://127.0.0.1:8000")

    def test_missing_pywebview_gives_reason(self):
        with mock.patch.dict(sys.modules, {"webview": None}):
            webview, reason = run.load_webview()
        self.assertIsNone(webview)
        self.assertIn("pip install pywebview", reason)

    def test_windows_without_webview2_falls_back(self):
        fake = types.ModuleType("webview")
        winforms = types.ModuleType("webview.platforms.winforms")
        winforms.renderer = "mshtml"  # old IE engine: WebView2 runtime missing
        platforms = types.ModuleType("webview.platforms")
        platforms.winforms = winforms
        mods = {"webview": fake, "webview.platforms": platforms, "webview.platforms.winforms": winforms}
        with mock.patch.dict(sys.modules, mods), mock.patch.object(run.sys, "platform", "win32"):
            webview, reason = run.load_webview()
            self.assertIsNone(webview)
            self.assertIn("WebView2", reason)
            winforms.renderer = "edgechromium"
            webview, _ = run.load_webview()
            self.assertIs(webview, fake)


if __name__ == "__main__":
    unittest.main()
