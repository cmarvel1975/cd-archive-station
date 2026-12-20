"""VERSION and the three copies of the app version must agree: build_installer.py refuses to build otherwise,
so a mismatch on main fails the release (0.13.0 was never published because of one)."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class VersionConsistency(unittest.TestCase):
    def test_all_copies_match_version_file(self):
        v = (ROOT / "VERSION").read_text().strip()
        for f, pat in (("src/cdarchive.py", r'APP_VERSION = "([^"]+)"'), ("src/station_ui.py", r'APP_VERSION = "([^"]+)"'),
                       ("src/CDArchiveStation.ps1", r"\$AppVersion = '([^']+)'")):
            self.assertEqual(re.search(pat, (ROOT / f).read_text(encoding="utf-8")).group(1), v, f)

    def test_changelog_has_this_version(self):
        v = (ROOT / "VERSION").read_text().strip()
        self.assertIn(f"## [{v}]", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
