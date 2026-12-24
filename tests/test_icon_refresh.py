"""After an update brings a new app icon, Windows is told to show it: the shortcuts, Start menu and taskbar
read icons from a cache that keeps the old picture until it is refreshed. The app window's own icon is the
page's favicon, which must be the same brand mark as the .ico."""
import base64
import io
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import station_ui  # noqa: E402

HTML = (ROOT / "src" / "ui" / "index.html").read_text(encoding="utf-8")


class FaviconTests(unittest.TestCase):
    def test_window_icon_is_the_brand_logo(self):
        m = re.search(r'<link rel="icon" href="data:image/png;base64,([^"]+)"', HTML)
        self.assertTrue(m, "the page has a PNG favicon")
        png = base64.b64decode(m.group(1))
        self.assertEqual(png, (ROOT / "assets" / "brand" / "logo-64.png").read_bytes())


class RefreshTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mark = os.path.join(self.tmp.name, "icons_refreshed.txt")

    def tearDown(self):
        self.tmp.cleanup()

    def run_refresh(self):
        calls = []
        with mock.patch.object(station_ui.hostos, "WINDOWS", True), \
             mock.patch.object(station_ui, "_shell_notify", lambda: calls.append("notify")), \
             mock.patch.object(station_ui.subprocess, "Popen", lambda *a, **k: calls.append(a[0])):
            done = station_ui.refresh_shell_icons(self.mark)
        return done, calls

    def test_once_per_version(self):
        done, calls = self.run_refresh()
        self.assertTrue(done)
        self.assertIn("notify", calls)
        self.assertTrue(any(isinstance(c, list) and c[0].lower().endswith("ie4uinit.exe") and "-show" in c for c in calls))
        self.assertEqual(Path(self.mark).read_text().strip(), station_ui.APP_VERSION)
        done, calls = self.run_refresh()
        self.assertFalse(done)
        self.assertEqual(calls, [])

    def test_a_new_version_refreshes_again(self):
        Path(self.mark).write_text("0.24.0")
        done, _ = self.run_refresh()
        self.assertTrue(done)

    def test_not_on_linux(self):
        with mock.patch.object(station_ui.hostos, "WINDOWS", False):
            self.assertFalse(station_ui.refresh_shell_icons(self.mark))
        self.assertFalse(os.path.exists(self.mark))

    def test_a_failure_never_stops_the_app(self):
        def boom(*a, **k):
            raise OSError("no ie4uinit")
        with mock.patch.object(station_ui.hostos, "WINDOWS", True), \
             mock.patch.object(station_ui, "_shell_notify", boom), \
             mock.patch.object(station_ui.subprocess, "Popen", boom):
            station_ui.refresh_shell_icons(self.mark)        # no exception


if __name__ == "__main__":
    unittest.main()
