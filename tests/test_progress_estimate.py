"""The Station showed "59 hours left" during a damaged read that ended after 2.4 h: the estimate divided the
whole remaining disc by the average speed since the start, which skipping and retries drag to almost zero.
The map now gives a range from recent good reads, a "by HH:MM at the latest" time once a time limit runs the
show, the share already proven, and when the drive last gave good data."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import deepread  # noqa: E402
from fakedisc import Clock  # noqa: E402


class ProgressEstimateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        deepread.MAP_FILE = os.path.join(self.tmp.name, ".readmap.json")
        self.clock = Clock()

    def tearDown(self):
        deepread.MAP_FILE = None
        self.tmp.cleanup()

    def snap(self, m):
        with patch.object(deepread, "time", self.clock):
            m.write(force=True)
        return json.load(open(deepread.MAP_FILE))

    def test_range_comes_from_recent_good_reads(self):
        with patch.object(deepread, "time", self.clock):
            m = deepread.Map("Data track", 0, 100000, 2048)
        self.clock.now += 3600                 # an hour lost on damage: 1,000 sectors done
        m.done = 1000
        self.snap(m)
        self.clock.now += 60                   # then a clean stretch: 6,000 sectors in a minute (100/s)
        m.done = 7000
        js = self.snap(m)
        lo, hi = js["eta"]
        self.assertLessEqual(lo, 93000 / 100 * 1.01)      # at the recent pace: ~15 min
        self.assertGreaterEqual(hi, lo)
        self.assertLess(hi, 12 * 3600)                      # never the old 'average since the start' figure (~51 h)

    def test_no_range_without_recent_progress(self):
        with patch.object(deepread, "time", self.clock):
            m = deepread.Map("Data track", 0, 100000, 2048)
        self.clock.now += 120
        js = self.snap(m)
        self.assertIsNone(js["eta"])

    def test_time_limit_gives_latest_end(self):
        with patch.object(deepread, "time", self.clock):
            m = deepread.Map("Data track", 0, 100000, 2048)
        m.deadline = self.clock.now + 1800
        js = self.snap(m)
        self.assertEqual(js["deadline"], m.deadline)

    def test_proven_share_and_last_good_read(self):
        with patch.object(deepread, "time", self.clock):
            m = deepread.Map("Data track", 0, 1000, 2048)
        m.done = 500
        m.bad = set(range(100))
        js = self.snap(m)
        self.assertAlmostEqual(js["proven_pct"], 40.0)
        t_good = js["last_good"]
        self.clock.now += 30                    # nothing new for 30 s
        js = self.snap(m)
        self.assertEqual(js["last_good"], t_good)
        m.bad.discard(5)                        # a retry brought one back
        self.clock.now += 1
        js = self.snap(m)
        self.assertEqual(js["last_good"], self.clock.now)


if __name__ == "__main__":
    unittest.main()
