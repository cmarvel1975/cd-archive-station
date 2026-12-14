"""Games Disc 2: a weak band (readable and unreadable sectors mixed) at the start kept the "read up to the
scratch" step busy for its whole 30 minutes, with no progress on screen, and Stop would have thrown the
51-minute first pass away. Now:
- the scrape of a stretch stops when most recent sectors fail, not only after 3 failures in a row;
- the step reports progress while it works;
- "Finish now" ends the retries early (scrape, repair rounds, protection areas) and saves what is proven."""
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
from fakedisc import Clock, FakeDrive  # noqa: E402

COUNT = 40000
FILES = [("README.TXT", 24, 1), ("GAME.DAT", 6000, 30000)]
WEAK = set(range(100, 4100, 2))          # every other sector unreadable


def events(path):
    return [json.loads(x) for x in open(path, encoding="utf-8")]


class WeakBandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        deepread.MAP_FILE = os.path.join(self.tmp.name, ".readmap.json")
        deepread.LOG = os.path.join(self.tmp.name, "read_log.jsonl")
        deepread.FINISH_FILE = os.path.join(self.tmp.name, ".finish_now")

    def tearDown(self):
        deepread.MAP_FILE = deepread.LOG = deepread.FINISH_FILE = None
        self.tmp.cleanup()

    def _image(self, drive, budget_min=90, say=None):
        with patch.object(deepread, "Drive", lambda letter: drive), patch.object(deepread, "time", drive.clock):
            t0 = drive.clock.now
            res = deepread.image("E", self.tmp.name, "Test", plan="deep", budget_min=budget_min, progress=say)
            return res, drive.clock.now - t0

    def test_weak_band_scrape_gives_up_quickly(self):
        res, took = self._image(FakeDrive(COUNT, FILES, bad=WEAK, clock=Clock()), budget_min=5)
        ev = events(deepread.LOG)
        t_first = next(e["t"] for e in ev if e["event"] == "first_pass_done")
        t_trim = next(e["t"] for e in ev if e["event"] == "trim_done")
        self.assertLess(t_trim - t_first, 300, "trim step spent too long in a weak band")
        self.assertTrue({u["lba"] for u in res["unrecovered"]} >= WEAK)

    def test_trim_step_reports_progress(self):
        said = []
        self._image(FakeDrive(COUNT, FILES, bad=WEAK, clock=Clock()), budget_min=5, say=said.append)
        trim = [m for m in said if m.startswith("Damaged spots")]
        self.assertGreater(len(trim), 1, said[-10:])

    def test_finish_now_skips_the_retries_and_saves(self):
        open(deepread.FINISH_FILE, "w").close()
        res, took = self._image(FakeDrive(COUNT, FILES, bad=WEAK, clock=Clock()), budget_min=90)
        self.assertLess(took, 1200, f"took {took:.0f} s")            # first pass only, no 90-minute rounds
        self.assertTrue(any("finished early" in n for n in res["notes"]), res["notes"])
        good = [x for x in range(4100, COUNT)]
        self.assertFalse({u["lba"] for u in res["unrecovered"]} & set(good))

    def test_no_finish_file_means_full_retries(self):
        self.assertFalse(deepread.finish_requested())


if __name__ == "__main__":
    unittest.main()
