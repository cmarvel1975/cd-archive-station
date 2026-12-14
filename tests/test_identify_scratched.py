"""Identify on a scratched disc looked hung: listing every folder made the drive retry each scratch for ~10 s.
Identify now scans the disc for a few seconds at most and answers with what it found."""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cdarchive  # noqa: E402


class SlowDiscTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        os.makedirs(os.path.join(self.root, "GAME"))
        open(os.path.join(self.root, "AUTORUN.INF"), "w").write("[autorun]\nopen=setup.exe\n")
        open(os.path.join(self.root, "GAME", "a.dat"), "wb").write(b"x" * 100)

    def tearDown(self):
        self.tmp.cleanup()

    def _inspect(self, walk):
        out = []
        with patch.object(cdarchive, "volume_info", lambda: {"label": "SCRATCHED_GAME", "serial": "1-2", "filesystem": "CDFS"}), \
                patch.object(cdarchive, "drive_root", lambda: self.root), \
                patch.object(cdarchive, "ps", lambda *a, **k: ""), \
                patch.object(cdarchive, "disc_layout", lambda: None), \
                patch.object(cdarchive, "known_disc", lambda *a: None), \
                patch.object(cdarchive, "rows", lambda: []), \
                patch.object(cdarchive, "INSPECT_SECONDS", 1.0), \
                patch.object(cdarchive.os, "walk", walk), \
                patch("builtins.print", lambda *a, **k: out.append(" ".join(map(str, a)))):
            t0 = time.time()
            cdarchive.cmd_inspect(None)
            took = time.time() - t0
        return json.loads(out[-1]), took

    def test_a_drive_stuck_on_a_scratch_does_not_hold_identify(self):
        real = os.walk

        def stuck(top, *a, **k):
            for x in real(top, *a, **k):
                yield x
                time.sleep(30)                 # the drive retrying a scratched folder
        r, took = self._inspect(stuck)
        self.assertLess(took, 5)
        self.assertTrue(r["partial"])
        self.assertEqual(r["suggested_title"], "Scratched Game")
        self.assertIn("AUTORUN.INF (", " ".join(r["top_level"]))

    def test_a_healthy_disc_is_listed_completely(self):
        r, _ = self._inspect(os.walk)
        self.assertFalse(r["partial"])
        self.assertEqual(r["file_count"], 2)


if __name__ == "__main__":
    unittest.main()
