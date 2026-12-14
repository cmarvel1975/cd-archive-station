"""A scratched band (here the first 2,000 sectors, like the GamesDisk2 disc) must not take hours: the first
pass skips past damage (growing jumps, like ddrescue), reads the rest at full speed, then trims each skipped
stretch from both ends. What stays unreadable goes to the time-limited repair rounds."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import deepread  # noqa: E402
from fakedisc import Clock, FakeDrive  # noqa: E402

COUNT = 40000
FILES = [("README.TXT", 24, 1), ("GAME.DAT", 2100, 30000)]


class DamageSkipTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        deepread.MAP_FILE = os.path.join(self.tmp.name, ".readmap.json")
        deepread.LOG = os.path.join(self.tmp.name, "read_log.jsonl")

    def tearDown(self):
        deepread.MAP_FILE = deepread.LOG = None
        self.tmp.cleanup()

    def _image(self, drive, budget_min=5):
        with patch.object(deepread, "Drive", lambda letter: drive), patch.object(deepread, "time", drive.clock):
            t0 = drive.clock.now
            res = deepread.image("E", self.tmp.name, "Test", plan="deep", budget_min=budget_min)
            return res, drive.clock.now - t0

    def test_scratched_start_reads_the_rest_fast(self):
        bad = set(range(30, 2000))
        res, took = self._image(FakeDrive(COUNT, FILES, bad=bad, clock=Clock()))
        unrec = {u["lba"] for u in res["unrecovered"]}
        self.assertEqual(unrec, bad)                       # every readable sector proven, only the band is not
        # old way: ~2,000 sectors x 10 s each in the first pass alone (> 5 hours)
        self.assertLess(took, 5 * 60 + 1500, f"took {took:.0f} s")

    def test_scattered_scratches_still_get_every_readable_sector(self):
        bad = set(range(5000, 5010)) | set(range(12000, 12400)) | {30001, 30050}
        res, took = self._image(FakeDrive(COUNT, FILES, bad=bad, clock=Clock()))
        self.assertEqual({u["lba"] for u in res["unrecovered"]}, bad)
        self.assertLess(took, 5 * 60 + 1500, f"took {took:.0f} s")

    def test_clean_disc_is_unchanged(self):
        res, took = self._image(FakeDrive(COUNT, FILES, clock=Clock()))
        self.assertTrue(res["verified"])
        self.assertEqual(res["unrecovered"], [])


if __name__ == "__main__":
    unittest.main()
