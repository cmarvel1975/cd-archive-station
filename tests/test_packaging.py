"""Every program file in src/ must ship in the Windows installers (and so in the Linux packages, which
take the same list): a new module left out installs fine and then fails on the user's PC at import."""
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))


class PackagingTests(unittest.TestCase):
    def test_every_source_module_is_shipped(self):
        import build_installer
        import build_msi
        src = {f for f in os.listdir(ROOT / "src") if f.endswith(".py")}
        self.assertEqual(sorted(src - set(build_msi.APP_FILES)), [])
        self.assertEqual(sorted(src - set(build_installer.APP_FILES)), [])

    def test_libdvdcss_runtime_module_is_shipped_but_binaries_are_not(self):
        import build_installer
        import build_msi
        self.assertIn("dvdcss.py", build_msi.APP_FILES)
        self.assertIn("dvdcss.py", build_installer.APP_FILES)
        forbidden = {"libdvdcss-2.dll", "libdvdcss.so.2", "libdvdcss.2.dylib"}
        self.assertTrue(forbidden.isdisjoint(build_msi.APP_FILES))
        self.assertTrue(forbidden.isdisjoint(build_installer.APP_FILES))


class PagesAreShipped(unittest.TestCase):
    """A locked copy shows ui/activate.html: an installer without it would open on an error page."""

    def test_every_page_is_in_every_installer(self):
        import build_installer
        pages = sorted(f for f in os.listdir(ROOT / "src" / "ui") if f.endswith(".html"))
        self.assertIn("activate.html", pages)
        msi = (ROOT / "tools" / "build_msi.py").read_text(encoding="utf-8")
        linux = (ROOT / "tools" / "build_linux.py").read_text(encoding="utf-8")
        for p in pages:
            self.assertIn("ui/" + p, build_installer.APP_FILES)
            self.assertIn(f'Name="{p}"', msi)
            self.assertIn(f'"{p}"', linux)
