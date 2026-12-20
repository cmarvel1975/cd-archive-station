"""With only a few damaged sectors left, every repair round runs, down to the slowest speed: two empty
rounds at high speed must not end the repair (Dungeon Siege disc 1: one sector, stopped after 16x)."""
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

COUNT = 6000
FILES = [("README.TXT", 24, 1), ("GAME.DAT", 100, 5000)]


class FewLeftTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        deepread.MAP_FILE = os.path.join(self.tmp.name, ".readmap.json")
        deepread.LOG = os.path.join(self.tmp.name, "read_log.jsonl")

    def tearDown(self):
        deepread.MAP_FILE = deepread.LOG = None
        self.tmp.cleanup()

    def _image(self, drive, plan):
        with patch.object(deepread, "Drive", lambda letter: drive), patch.object(deepread, "time", drive.clock):
            return deepread.image("E", self.tmp.name, "Test", plan=plan, budget_min=30)

    def test_marginal_sector_comes_back_at_slow_speed(self):
        d = FakeDrive(COUNT, FILES, clock=Clock())
        d.slow_only = {2500}
        res = self._image(d, "max")
        self.assertEqual(res["unrecovered"], [])
        self.assertIn(2500, [x["lba"] for x in res["recovered"]])
        self.assertFalse(any("stopped after round" in n for n in res["notes"]))

    def test_many_dead_sectors_still_stop_early(self):
        d = FakeDrive(COUNT, FILES, bad=set(range(1000, 1200)), clock=Clock())
        res = self._image(d, "max")
        self.assertEqual(len(res["unrecovered"]), 200)


if __name__ == "__main__":
    unittest.main()
