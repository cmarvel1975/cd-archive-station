"""A ddrescue-format map of the read (in 2048-byte ISO sectors) lets a second drive, or GNU ddrescue itself,
finish only the sectors this drive could not prove: ddrescue -b2048 <drive> disc.iso disc.mapfile."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import deepread  # noqa: E402
from deepread import BAD, GOOD, PROTECTED, RECOVERED, SKIPPED, TODO  # noqa: E402
from fakedisc import Clock, FakeDrive  # noqa: E402


class MapfileTests(unittest.TestCase):
    def test_format(self):
        st = [GOOD, GOOD, RECOVERED, BAD, BAD, TODO, PROTECTED, SKIPPED, GOOD]
        text = deepread.mapfile_text(st, 0)
        lines = [l for l in text.splitlines() if l and not l.startswith("#")]
        self.assertEqual(lines[0].split()[1], "+")                 # status line: copying finished
        blocks = [l.split() for l in lines[1:]]
        self.assertEqual(blocks, [
            ["0x00000000", "0x00001800", "+"],     # sectors 0-2 proven (recovered counts as proven)
            ["0x00001800", "0x00001000", "-"],     # 3-4 bad
            ["0x00002800", "0x00000800", "?"],     # 5 never tried
            ["0x00003000", "0x00000800", "-"],     # 6 protection, read and unreadable
            ["0x00003800", "0x00000800", "?"],     # 7 protection, skipped
            ["0x00004000", "0x00000800", "+"],
        ])

    def test_read_writes_mapfile_next_to_the_image(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        deepread.MAP_FILE = os.path.join(tmp.name, ".readmap.json")
        deepread.LOG = os.path.join(tmp.name, "read_log.jsonl")
        self.addCleanup(setattr, deepread, "MAP_FILE", None)
        self.addCleanup(setattr, deepread, "LOG", None)
        drive = FakeDrive(3000, [("README.TXT", 24, 1), ("GAME.DAT", 30, 2500)], bad={100, 101}, clock=Clock())
        with patch.object(deepread, "Drive", lambda letter: drive), patch.object(deepread, "time", drive.clock):
            res = deepread.image("E", tmp.name, "Test", plan="quick", budget_min=1)
        path = os.path.join(tmp.name, "Test.mapfile")
        self.assertEqual(res.get("mapfile"), path)
        text = open(path).read()
        self.assertIn("0x00032000  0x00001000  -", text)        # sectors 100-101 = bytes 0x32000, 2 x 2048


if __name__ == "__main__":
    unittest.main()
