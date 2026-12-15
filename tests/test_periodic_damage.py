"""Seen on Games Disk 1 (a chip in the reflective layer): one or two unreadable sectors on EVERY turn of the disc,
about 17 sectors apart, through 50,000 sectors. Each failed read costs the drive ~10 s, so reading sector by
sector ran out of time after 3,000 sectors and the other 46,580 (most of them perfectly readable) were written
off unread. The damage repeats once per turn, so once the turn length is known the readable sectors between two
damaged spots can be read in one go and only the predicted damaged ones are left for the repair rounds."""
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
FILES = [("README.TXT", 24, 1), ("GAME.DAT", 2100, 37000)]


def chip(first, end, period, grow=0.0, doubles=3):
    """Bad sectors once per turn; the turn gets slightly longer further out; every `doubles`-th spot is 2 long."""
    bad, x, k = set(), float(first), 0
    while x < end:
        bad.add(int(x))
        if k % doubles == 0:
            bad.add(int(x) + 1)
        k += 1
        x += period + grow * (x - first)
    return bad


class PeriodTests(unittest.TestCase):
    def test_turn_length_is_found_from_damaged_spots(self):
        p = deepread.turn_period([160311, 160327, 160344, 160361, 160378, 160395, 160412, 160428])
        self.assertAlmostEqual(p, 16.7, delta=0.3)

    def test_no_period_in_a_plain_scratch(self):
        self.assertIsNone(deepread.turn_period([100, 101, 102, 103, 104, 105]))
        self.assertIsNone(deepread.turn_period([100, 140, 141, 300, 302, 900]))
        self.assertIsNone(deepread.turn_period([100, 117]))           # too few to tell

    def test_doubles_count_once(self):
        p = deepread.turn_period([1000, 1001, 1017, 1034, 1035, 1051, 1068, 1069, 1085])
        self.assertAlmostEqual(p, 17.0, delta=0.3)


class ChipTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        deepread.MAP_FILE = os.path.join(self.tmp.name, ".readmap.json")
        deepread.LOG = os.path.join(self.tmp.name, "read_log.jsonl")

    def tearDown(self):
        deepread.MAP_FILE = deepread.LOG = None
        self.tmp.cleanup()

    def _image(self, drive, budget_min=90):
        with patch.object(deepread, "Drive", lambda letter: drive), patch.object(deepread, "time", drive.clock):
            t0 = drive.clock.now
            res = deepread.image("E", self.tmp.name, "Test", plan="deep", budget_min=budget_min)
            return res, drive.clock.now - t0

    def test_readable_sectors_between_the_damaged_spots_are_read(self):
        bad = chip(3000, 33000, 16.9, grow=0.00002)
        res, took = self._image(FakeDrive(COUNT, FILES, bad=bad, clock=Clock()))
        unproven = set(deepread.unproven_lbas(res))
        self.assertTrue(bad <= unproven)                     # nothing unreadable is passed off as read
        # before: ~27,000 readable sectors in the chipped band written off unread
        # at most the 3 sectors around each predicted spot: under 15 % of the band (before: 27,000 of 30,000)
        self.assertLess(len(unproven - bad), 0.15 * 30000, f"{len(unproven - bad)} readable sectors left unread")
        self.assertLess(took, 3 * 3600, f"took {took / 60:.0f} min")

    def test_ordinary_scratch_is_handled_as_before(self):
        bad = set(range(5000, 5010)) | set(range(12000, 12400))
        res, took = self._image(FakeDrive(COUNT, FILES, bad=bad, clock=Clock()), budget_min=5)
        self.assertEqual(set(deepread.unproven_lbas(res)), bad)


if __name__ == "__main__":
    unittest.main()


class RefineChipTests(unittest.TestCase):
    """A disc read before this fix has the chipped band saved as one big unproven block. 'Read damaged parts
    again' must read that block turn by turn too, not sector by sector at ~10 s per damaged spot."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        deepread.MAP_FILE = os.path.join(self.d, ".readmap.json")
        deepread.LOG = os.path.join(self.d, "read_log.jsonl")

    def tearDown(self):
        deepread.MAP_FILE = deepread.LOG = None
        self.tmp.cleanup()

    def test_old_unproven_block_is_read_turn_by_turn(self):
        bad = chip(3000, 30000, 16.9, grow=0.00002)
        clean = FakeDrive(COUNT, FILES, clock=Clock())
        with patch.object(deepread, "Drive", lambda letter: clean), patch.object(deepread, "time", clean.clock):
            import json
            res = json.loads(json.dumps(deepread.image("E", self.d, "Test", plan="quick", budget_min=2), default=str))
        # as 0.8.3 saved Games Disk 1: the spots of the first stretch, then everything after written off
        old = sorted(x for x in bad if x < 6000) + list(range(6000, 30000))
        res["unrecovered_runs"] = deepread.lba_runs(old)
        res["unrecovered"] = []
        drive = FakeDrive(COUNT, FILES, bad=bad, clock=Clock())
        with patch.object(deepread, "Drive", lambda letter: drive), patch.object(deepread, "time", drive.clock):
            t0 = drive.clock.now
            res2, got = deepread.refine("E", self.d, "Test", res, plan="deep", budget_min=90)
            took = drive.clock.now - t0
        left = set(deepread.unproven_lbas(res2))
        self.assertTrue(bad <= left)                         # nothing unreadable passed off as read
        self.assertLess(len(left - bad), 0.15 * 27000, f"{len(left - bad)} readable sectors still not proven")
        self.assertLess(took, 2 * 3600, f"took {took / 60:.0f} min")
