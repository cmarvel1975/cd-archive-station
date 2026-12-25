"""Owner, 12-25: protected discs must go into the vault "near exact". A read whose time limit ran out inside
the copy-protection area left most of it unread (Mafia CD 1: 9,410 of 10,000 sectors). Finishing the area
later reads every sector it can there and stores the ones the drive can't read the redump way, so the
image comes as close to the disc as this drive allows."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cdsector  # noqa: E402
import deepread  # noqa: E402
from fakedisc import Clock, FakeDrive, safedisc_like  # noqa: E402

AREA = (25, 2025)
FILES = [("00000001.TMP", 24, 1), ("SECDRV.SYS", 2025, 2), ("DRVMGT.DLL", 2027, 5), ("GAME.DAT", 2032, 900)]
COUNT = 2932


class FinishAreaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        deepread.MAP_FILE = os.path.join(self.d, ".readmap.json")
        deepread.LOG = os.path.join(self.d, "read_log.jsonl")
        self.bad = safedisc_like(*AREA, period=40, run=13)
        drive = FakeDrive(COUNT, FILES, bad=self.bad, clock=Clock())
        with patch.dict(deepread.AREA_BUDGET, {"quick": 30}), patch.object(deepread, "Drive", lambda letter: drive), \
                patch.object(deepread, "time", drive.clock):
            self.res = json.loads(json.dumps(deepread.image("E", self.d, "Test", plan="quick"), default=str))
        self.bin = os.path.join(self.d, "Test (Track 01).bin")

    def tearDown(self):
        deepread.MAP_FILE = deepread.LOG = None
        self.tmp.cleanup()

    def _finish(self, drive, budget_min=120):
        with patch.object(deepread, "Drive", lambda letter: drive), patch.object(deepread, "time", drive.clock):
            return deepread.finish_area("E", self.d, "Test", self.res, budget_min=budget_min)

    def _right(self, drive, lbas):
        with open(self.bin, "rb") as f:
            n = 0
            for x in lbas:
                f.seek(x * 2352)
                n += f.read(2352) == drive._raw(x)
            return n

    def test_time_limited_read_leaves_the_area_unfinished(self):
        p = self.res["protection"]
        self.assertGreater(p["not_read"], 500)
        self.assertFalse(p.get("complete", True))
        self.assertGreater(len(deepread.area_todo(self.res, self.bin)), 500)

    def test_finishing_reads_every_readable_sector_of_the_area(self):
        drive = FakeDrive(COUNT, FILES, bad=self.bad, clock=Clock())
        readable = [x for x in range(*AREA) if x not in self.bad]
        before = self._right(drive, readable)
        res, got = self._finish(drive)
        self.assertEqual(self._right(drive, readable), len(readable), f"was {before} of {len(readable)}")
        self.assertGreater(len(got), 0)
        p = res["protection"]
        self.assertTrue(p["complete"])
        self.assertEqual(p["read"], len(readable))
        self.assertEqual(p["unreadable"] + p["not_read"], len(self.bad))
        self.assertTrue(any("protection area" in n and "finished" in n for n in res["notes"]))
        # what the drive can't read is stored the redump way and never touches a game file
        with open(self.bin, "rb") as f:
            for x in sorted(self.bad)[:3]:
                f.seek(x * 2352)
                raw = f.read(2352)
                self.assertEqual(raw, deepread._protection_fill(x, 1))
        files = [x for _, s, n in FILES for x in range(s, s + n)]
        self.assertEqual(self._right(drive, files), len(files))
        self.assertEqual(deepread.area_todo(res, self.bin), [])

    def test_iso_gets_the_sectors_too(self):
        drive = FakeDrive(COUNT, FILES, bad=self.bad, clock=Clock())
        res, got = self._finish(drive)
        with open(os.path.join(self.d, "Test.iso"), "rb") as fi:
            for x in got[:5] + got[-5:]:
                fi.seek(x * 2048)
                self.assertEqual(fi.read(2048), drive._raw(x)[16:2064])

    def test_another_disc_is_refused(self):
        other = FakeDrive(COUNT + 10, FILES, bad=self.bad, clock=Clock())
        with self.assertRaises(deepread.NotTheSameDisc):
            self._finish(other)

    def test_nothing_to_do_on_a_finished_area(self):
        drive = FakeDrive(COUNT, FILES, bad=self.bad, clock=Clock())
        res, _ = self._finish(drive)
        self.res = res
        again, got = self._finish(FakeDrive(COUNT, FILES, bad=self.bad, clock=Clock()))
        self.assertEqual(got, [])

    def test_a_new_deep_read_waits_for_a_whole_safedisc_area(self):
        # ~600 unreadable sectors at ~10 s each: 5 minutes left 94 % of Mafia CD 1's area unread
        self.assertGreaterEqual(deepread.AREA_BUDGET["deep"], 2 * 3600)


class KeepEccAsReadTests(unittest.TestCase):
    """SafeDisc and others write sectors whose data is right but whose error-correction (P/Q) bytes are not
    the standard ones. When the drive reports those bytes as read cleanly (no C2 error), they are the disc's
    own bytes and are kept: rebuilding them would make the image differ from the disc."""

    def _odd(self, lba=1000):
        import rawgen
        good = rawgen.sector_ref(lba, bytes(range(256)) * 8)
        odd = bytearray(good)
        odd[2100] ^= 0xFF
        return good, bytes(odd)

    def test_clean_read_with_odd_ecc_is_kept_as_read(self):
        good, odd = self._odd()
        s = cdsector.Sector(1000)
        s.add(odd, bytes(294))                 # the drive says: every byte read cleanly
        self.assertTrue(s.solve())
        self.assertEqual(s.best, odd)
        self.assertTrue(s.nonstandard)

    def test_ecc_bytes_flagged_by_the_drive_are_rebuilt(self):
        good, odd = self._odd()
        c2 = bytearray(294)
        c2[2100 // 8] = 0x80 >> (2100 % 8)
        s = cdsector.Sector(1000)
        s.add(odd, bytes(c2))
        self.assertTrue(s.solve())
        self.assertEqual(s.best, good)
        self.assertIn("rebuilt", s.how)


if __name__ == "__main__":
    unittest.main()


class VerdictTests(unittest.TestCase):
    def test_unfinished_area_is_not_called_unreadable_on_purpose(self):
        import cdarchive
        p = {"name": "SafeDisc 2.70.030", "areas": [[256, 10256]], "sectors": 10000, "read": 564,
             "unreadable": 26, "not_read": 9410, "complete": False}
        r = {"bad_sectors": 0, "tracks": [{"n": 1, "kind": "data", "sectors": 337282, "proven": 337282,
                                           "recovered": 0, "bad_count": 0}],
             "protection": p, "toc": [{"n": 1}, {"n": 0xAA}], "recovered": [], "unrecovered": [], "notes": []}
        v = cdarchive._verdict(r, {"files": []})
        self.assertIn("9,410 of its 10,000 sectors were never read", v)
        self.assertIn("Finish the protection area", v)
        p.update(read=9400, unreadable=598, not_read=2, complete=True)
        self.assertIn("600 sector(s) in its protection area are unreadable on purpose", cdarchive._verdict(r, {"files": []}))
