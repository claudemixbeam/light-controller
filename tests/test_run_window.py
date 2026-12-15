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


class WindowApiTests(unittest.TestCase):
    """appwindow.WindowApi with a fake pywebview window (non-Windows path)."""

    def setUp(self):
        import appwindow

        self.appwindow = appwindow
        self.win = mock.MagicMock()
        self.api = appwindow.WindowApi()
        self.api._attach(self.win)

    def test_buttons(self):
        self.assertEqual(self.api.window_controls()["maximized"], False)
        self.api.minimize()
        self.win.minimize.assert_called_once()
        self.api.close()
        self.win.destroy.assert_called_once()

    def test_toggle_maximize_and_no_move_while_maximized(self):
        with mock.patch.object(self.appwindow.sys, "platform", "linux"):
            self.assertTrue(self.api.toggle_maximize())
            self.win.maximize.assert_called_once()
            self.api.move(10, 10)
            self.win.move.assert_not_called()
            self.assertFalse(self.api.toggle_maximize())
            self.win.restore.assert_called_once()

    def test_set_bounds_respects_min_size(self):
        with mock.patch.object(self.appwindow.sys, "platform", "linux"):
            self.api.set_bounds(5, 6, 100, 100)
        self.win.resize.assert_called_once_with(self.appwindow.MIN_WIDTH, self.appwindow.MIN_HEIGHT)
        self.win.move.assert_called_once_with(5, 6)

    def test_page_sees_no_private_state(self):
        public = [n for n in dir(self.api) if not n.startswith("_")]
        self.assertNotIn("window", public)
        self.assertIn("toggle_maximize", public)

    def test_icon_files_exist(self):
        self.assertTrue(self.appwindow.ICON_ICO.is_file())
        self.assertTrue(self.appwindow.ICON_PNG.is_file())
