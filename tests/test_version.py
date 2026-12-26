import gzip
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import version
import webstatic

ROOT = Path(__file__).resolve().parent.parent


class VersionTests(unittest.TestCase):
    def test_dashboard_revalidates_only_the_same_representation(self):
        page = webstatic.dashboard_response("gzip")
        tag = page.headers["etag"]
        cached = webstatic.dashboard_response("gzip", tag)
        self.assertEqual((cached.status_code, cached.body), (304, b""))
        self.assertEqual(webstatic.dashboard_response("", tag).status_code, 200)
        with mock.patch.object(webstatic.version, "app_version", return_value="changed"):
            self.assertEqual(webstatic.dashboard_response("gzip", tag).status_code, 200)

    def test_version_without_git(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(version.app_version(Path(td)), f"v{version.__version__}")

    def test_version_reads_branch_ref_and_packed_refs(self) -> None:
        sha = "0123456789abcdef0123456789abcdef01234567"
        with tempfile.TemporaryDirectory() as td:
            git = Path(td) / ".git"
            (git / "refs" / "heads").mkdir(parents=True)
            (git / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
            (git / "packed-refs").write_text(f"# pack\n{sha} refs/heads/main\n", encoding="utf-8")
            self.assertEqual(version.git_commit(Path(td)), "0123456")
            (git / "refs" / "heads" / "main").write_text("abcdef0" + "1" * 33 + "\n", encoding="utf-8")
            self.assertEqual(version.app_version(Path(td)), f"v{version.__version__} (abcdef0)")

    def test_dashboard_fills_in_version(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            static = root / "static"
            static.mkdir()
            (static / "index.html").write_text("<span>__APP_VERSION__</span>", encoding="utf-8")
            with mock.patch.object(webstatic, "BASE_DIR", root), mock.patch.object(
                webstatic, "STATIC_DIR", static
            ), mock.patch.object(version, "app_version", return_value="v9.9.9"):
                body = webstatic.dashboard_response().body.decode("utf-8")
        self.assertEqual(body, "<span>v9.9.9</span>")

    def test_page_asks_for_the_bundles_of_its_own_version(self) -> None:
        body = webstatic.dashboard_response().body.decode("utf-8")
        for name in webstatic.VENDOR_FILES:
            urls = re.findall(r'"/vendor/([^"]*' + re.escape(name) + ')"', body)
            self.assertEqual(urls, [f"{webstatic.vendor_tag(name)}~{name}"])
            served = webstatic.vendor_response(urls[0])
            self.assertEqual(Path(served.path), ROOT / "static" / "vendor" / name)
            self.assertEqual(served.headers["cache-control"], "no-cache")
        self.assertEqual(webstatic.vendor_response("x~../../run.py").status_code, 404)

    def test_dashboard_compression_and_lazy_editor(self):
        page = webstatic.dashboard_response("br, gzip")
        self.assertEqual(page.headers["content-encoding"], "gzip")
        self.assertEqual(page.headers["vary"], "Accept-Encoding")
        plain = webstatic.dashboard_response("gzip;q=0")
        self.assertNotIn("content-encoding", plain.headers)
        self.assertEqual(gzip.decompress(page.body), plain.body)
        html = plain.body.decode()
        self.assertNotRegex(html, r'<(?:link|script) [^>]*(?:href|src)="[^"]*litegraph')
        url = re.search(r'"/ui/([a-f0-9]+~node-widgets.js)"', html).group(1)
        response = webstatic.ui_response(url)
        self.assertIn("immutable", response.headers["cache-control"])
        self.assertEqual(Path(response.path), ROOT / "static/ui/node-widgets.js")
        self.assertEqual(webstatic.ui_response("../index.html").status_code, 404)

    def test_new_bundle_content_gets_a_new_address(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            vendor = Path(td) / "vendor"
            vendor.mkdir()
            with mock.patch.object(webstatic, "STATIC_DIR", Path(td)):
                (vendor / "three-stage.min.js").write_text("old", encoding="utf-8")
                old = webstatic.vendor_tag("three-stage.min.js")
                (vendor / "three-stage.min.js").write_text("new", encoding="utf-8")
                self.assertNotEqual(old, webstatic.vendor_tag("three-stage.min.js"))

    def test_tab_bar_shows_version(self) -> None:
        html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
        bar = html[html.index('<nav id="tabBar"'):]
        bar = bar[: bar.index("</nav>")]
        # Last item of the main tab bar, so it shows on every tab at startup.
        self.assertIn('id="appVersionText"', bar)
        self.assertGreater(bar.index("__APP_VERSION__"), bar.index('id="tabBtn-settings"'))

    def test_number_keys_follow_tab_bar_and_include_aim(self) -> None:
        html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn('const TAB_ORDER = ["stage", "aim",', html)
        self.assertIn("activateTab(TAB_ORDER[idx])", html)
        self.assertNotIn('TAB_ORDER.filter((tab) => tab !== "aim")', html)


if __name__ == "__main__":
    unittest.main()
