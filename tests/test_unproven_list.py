"""Games Disc 2 had 14,262 unproven sectors, but read_result.json kept only the first 5,000. The report,
the damaged-file list and the repair all worked from that short list, so 5 files were named instead of 10
and a repair would have left over 9,000 sectors unfixed. The full list must survive (as runs), and old
results with a cut list must be rebuilt from the image itself."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import deepread  # noqa: E402
import rawgen  # noqa: E402
from fakedisc import Clock, FakeDrive  # noqa: E402


class UnprovenListTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        deepread.MAP_FILE = os.path.join(self.tmp.name, ".readmap.json")
        deepread.LOG = os.path.join(self.tmp.name, "read_log.jsonl")

    def tearDown(self):
        deepread.MAP_FILE = deepread.LOG = None
        self.tmp.cleanup()

    def test_more_than_5000_unproven_sectors_all_kept(self):
        bad = set(range(30, 7030))
        drive = FakeDrive(40000, [("README.TXT", 24, 1), ("GAME.DAT", 2100, 30000)], bad=bad, clock=Clock())
        with patch.object(deepread, "Drive", lambda letter: drive), patch.object(deepread, "time", drive.clock):
            res = deepread.image("E", self.tmp.name, "Test", plan="deep", budget_min=5)
        self.assertEqual(res["bad_sectors"], len(bad))
        self.assertIn("unrecovered_runs", res)
        self.assertEqual(set(deepread.unproven_lbas(res)), bad)

    def test_runs_round_trip(self):
        lbas = [5, 6, 7, 10, 20, 21]
        self.assertEqual(deepread.lba_runs(lbas), [[5, 3], [10, 1], [20, 2]])
        self.assertEqual(deepread.unproven_lbas({"unrecovered_runs": [[5, 3], [10, 1], [20, 2]]}), lbas)

    def test_short_list_result_without_runs_is_used_as_is_when_complete(self):
        res = {"bad_sectors": 2, "unrecovered": [{"lba": 3}, {"lba": 9}]}
        self.assertEqual(deepread.unproven_lbas(res), [3, 9])

    def test_old_cut_list_is_rebuilt_from_the_image(self):
        # 10-sector image: 2 never read (placeholder), 6 read but its EDC is wrong, the rest good
        path = os.path.join(self.tmp.name, "t.bin")
        with open(path, "wb") as f:
            for lba in range(10):
                if lba in (2, 7, 9):          # 9 = a real all-zero sector, after the damage
                    f.write(deepread._placeholder(lba, 1))
                elif lba == 6:
                    s = bytearray(rawgen.sector_ref(lba, bytes([lba]) * 2048)); s[100] ^= 1
                    f.write(bytes(s))
                else:
                    f.write(rawgen.sector_ref(lba, bytes([lba + 1]) * 2048))
        res = {"bad_sectors": 3, "unrecovered": [{"lba": 2}]}   # list was cut short
        self.assertEqual(deepread.unproven_lbas(res, path), [2, 6, 7])   # stops at the reported count


if __name__ == "__main__":
    unittest.main()
