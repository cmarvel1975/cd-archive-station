"""Games Disc 2 spent its whole 59-minute re-read limit inside a dead scratched band (14,262 sectors at
10-15 s a try) and never reached sectors that would have read on a second try. The repair rounds now try
first the sectors most likely to come back (partial data, then the edges of each damaged zone), give up on a
zone after a run of failures with nothing recovered, and only sample a given-up zone in later rounds."""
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

COUNT = 12000
FILES = [("README.TXT", 24, 1), ("GAME.DAT", 30, 11000)]


class RetryOrderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        deepread.MAP_FILE = os.path.join(self.tmp.name, ".readmap.json")
        deepread.LOG = os.path.join(self.tmp.name, "read_log.jsonl")

    def tearDown(self):
        deepread.MAP_FILE = deepread.LOG = None
        self.tmp.cleanup()

    def _image(self, drive, budget_min):
        with patch.object(deepread, "Drive", lambda letter: drive), patch.object(deepread, "time", drive.clock):
            return deepread.image("E", self.tmp.name, "Test", plan="deep", budget_min=budget_min)

    def test_weak_sectors_past_a_dead_band_are_reached(self):
        dead = set(range(1000, 3000))                       # a band that never reads
        weak = {lba: 4 for lba in range(6000, 10000, 200)}  # 20 spots that read after a few tries
        res = self._image(FakeDrive(COUNT, FILES, bad=dead, weak=weak, clock=Clock()), budget_min=60)
        left = set(deepread.unproven_lbas(res))
        self.assertFalse(left & set(weak), f"weak spots not recovered: {sorted(left & set(weak))}")
        self.assertEqual(left, dead)
        self.assertTrue(any("gave up" in n for n in res["notes"]), res["notes"])

    def test_order_puts_partial_data_and_zone_edges_first(self):
        st = [deepread.GOOD] * 20
        for i in range(5, 15):
            st[i] = deepread.BAD
        order = deepread.retry_order(st, 0, has_data={10})
        self.assertEqual(order[0], 10)                       # partial data first
        self.assertEqual(set(order[1:3]), {5, 14})           # then the two edges of the zone
        self.assertEqual(sorted(order), list(range(5, 15)))


if __name__ == "__main__":
    unittest.main()
