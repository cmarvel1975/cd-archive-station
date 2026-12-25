"""Copy-protected discs (SafeDisc-style unreadable areas) must not take hours on a drive that cannot skip
unreadable sectors: every game file is still read and proven, the protection area is read where it can be,
and the result says what happened instead of failing."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import deepread  # noqa: E402
from fakedisc import Clock, FakeDrive, safedisc_like  # noqa: E402

AREA = (25, 2025)
FILES = [("00000001.TMP", 24, 1), ("SECDRV.SYS", 2025, 2), ("DRVMGT.DLL", 2027, 5), ("GAME.DAT", 2032, 900)]
COUNT = 2932
PLAIN = [("README.TXT", 24, 1), ("GAME.DAT", 2032, 900)]


class ProtectionReadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        deepread.MAP_FILE = os.path.join(self.tmp.name, ".readmap.json")
        deepread.LOG = os.path.join(self.tmp.name, "read_log.jsonl")

    def tearDown(self):
        deepread.MAP_FILE = deepread.LOG = None
        self.tmp.cleanup()

    def _image(self, drive, plan="deep", budget_min=90):
        with patch.object(deepread, "Drive", lambda letter: drive), patch.object(deepread, "time", drive.clock):
            t0 = drive.clock.now
            res = deepread.image("E", self.tmp.name, "Test", plan=plan, budget_min=budget_min)
            return res, drive.clock.now - t0

    def _bin_ok(self, drive, lbas):
        path = os.path.join(self.tmp.name, "Test (Track 01).bin")
        with open(path, "rb") as f:
            ok = 0
            for lba in lbas:
                f.seek(lba * 2352)
                ok += f.read(2352) == drive._raw(lba)
            return ok

    def test_detects_safedisc_and_its_area(self):
        d = FakeDrive(COUNT, FILES, clock=Clock())
        p = deepread.detect_protection(d, COUNT)
        self.assertIn("SafeDisc", p["name"])
        self.assertEqual(p["areas"][0], [AREA[0], AREA[1]])
        self.assertTrue(all(b - a >= 64 for a, b in p["areas"]))

    def test_names_the_exact_safedisc_version_from_the_program(self):
        import struct
        exe = b"MZ" + bytes(5000) + b"BoG_ *90.0&!!  Yy>" + bytes(2) + struct.pack("<3i", 2, 70, 30) + bytes(3000)
        files = FILES + [("GAME.EXE", 2932, 5)]
        d = FakeDrive(COUNT + 10, files, clock=Clock(), content={"GAME.EXE": exe})
        self.assertEqual(deepread.detect_protection(d, COUNT + 10)["name"], "SafeDisc 2.70.030")

    def test_names_the_safedisc_range_from_its_driver_when_no_program_has_the_version(self):
        entries = [{"path": "\\SECDRV.SYS", "lba": 10641, "size": 11376, "dir": False, "sectors": 6}]
        self.assertEqual(deepread._secdrv_version(entries), "SafeDisc 2.70.030-2.72.000")

    def test_no_markers_means_no_protection(self):
        d = FakeDrive(COUNT, PLAIN, clock=Clock())
        self.assertIsNone(deepread.detect_protection(d, COUNT))

    def test_protected_disc_reads_fast_and_proves_every_file(self):
        bad = safedisc_like(*AREA)
        d = FakeDrive(COUNT, FILES, bad=bad, clock=Clock())
        res, took = self._image(d)
        # without the protection reader this disc costs > 6,000 s of drive retries. Since 0.27.2 the edges of
        # every skipped run are read too (one failed read per side, so every readable sector is in the image:
        # owner, 12-25, "near exact"), which costs about twice the old 600 s on this dense fake area.
        self.assertLess(took, 1800, f"took {took:.0f} s of drive time")
        self.assertEqual(res["bad_sectors"], 0)
        self.assertEqual(res["unrecovered"], [])
        files = [x for _, s, n in FILES for x in range(s, s + n)]
        self.assertEqual(self._bin_ok(d, files), len(files))
        prot = res["protection"]
        self.assertIn("SafeDisc", prot["name"])
        self.assertGreaterEqual(prot["unreadable"] + prot["not_read"], len(bad))
        readable = [x for x in range(*AREA) if x not in bad]
        self.assertGreaterEqual(self._bin_ok(d, readable), int(len(readable) * 0.9))
        self.assertFalse(res["verified"])
        # unreadable protection sectors are stored the redump way: sync + address + mode, then 0x55
        import cdsector
        with open(os.path.join(self.tmp.name, "Test (Track 01).bin"), "rb") as f:
            for lba in sorted(bad)[:3] + sorted(bad)[-3:]:
                f.seek(lba * 2352)
                raw = f.read(2352)
                self.assertEqual(raw[:16], cdsector.SYNC + cdsector.msf_header(lba) + b"\x01")
                self.assertEqual(set(raw[16:]), {0x55})
                self.assertFalse(cdsector.check(raw, lba)[0])

    def test_readable_protection_area_costs_nothing_extra(self):
        d = FakeDrive(COUNT, FILES, clock=Clock())
        res, took = self._image(d)
        self.assertLess(took, 60)
        self.assertEqual(res["protection"]["unreadable"] + res["protection"]["not_read"], 0)
        self.assertTrue(res["verified"])

    def test_time_limit_skips_the_rest_of_the_area(self):
        bad = safedisc_like(*AREA, period=40, run=13)
        d = FakeDrive(COUNT, FILES, bad=bad, clock=Clock())
        with patch.dict(deepread.AREA_BUDGET, {"quick": 30}):
            res, took = self._image(d, plan="quick")
        self.assertLess(took, 200)
        self.assertGreater(res["protection"]["not_read"], 0)
        self.assertEqual(res["bad_sectors"], 0)
        self.assertTrue(any("time limit" in n for n in res["notes"]))
        files = [x for _, s, n in FILES for x in range(s, s + n)]
        self.assertEqual(self._bin_ok(d, files), len(files))


if __name__ == "__main__":
    unittest.main()


class ProtectionReportTests(unittest.TestCase):
    def test_verdict_and_report_explain_the_protection(self):
        import cdarchive
        prot = {"name": "SafeDisc", "markers": ["00000001.TMP", "SECDRV.SYS"], "areas": [[256, 10256]],
                "unreadable": 15, "not_read": 3200, "read": 6785, "sectors": 10000, "seconds": 290}
        r = {"bad_sectors": 0, "tracks": [{"n": 1, "kind": "data", "sectors": 337282, "proven": 337282,
                                           "recovered": 0, "bad_count": 0}],
             "protection": prot, "toc": [{"n": 1}, {"n": 0xAA}], "recovered": [], "unrecovered": [], "notes": []}
        v = cdarchive._verdict(r, {"files": []})
        self.assertIn("SafeDisc", v)
        self.assertIn("3,215", v)
        with tempfile.TemporaryDirectory() as t:
            cdarchive.write_read_report(t, "X", "Mafia", r, {"files": []}, "PROTECTED", v)
            rep = open(os.path.join(t, "READ_REPORT.md"), encoding="utf-8").read()
        self.assertIn("## Copy protection", rep)
        self.assertIn("256-10,255", rep)
        self.assertIn("[!NOTE]", rep)
        self.assertIn("PROTECTED", cdarchive.BADGE)


class AreaReadCountTests(unittest.TestCase):
    def test_each_unreadable_sector_is_tried_at_most_once_while_learning(self):
        tmp = tempfile.TemporaryDirectory()
        try:
            deepread.MAP_FILE, deepread.LOG = None, os.path.join(tmp.name, "log.jsonl")
            bad = safedisc_like(*AREA)
            d = FakeDrive(COUNT, FILES, bad=bad, clock=Clock())
            tried = []
            orig = d.read_cd

            def spy(lba, count, c2=True, audio=False):
                if count == 1 and lba in bad:
                    tried.append(lba)
                return orig(lba, count, c2, audio)
            d.read_cd = spy
            with patch.object(deepread, "Drive", lambda letter: d), patch.object(deepread, "time", d.clock):
                deepread.image("E", tmp.name, "Test", plan="deep")
            self.assertEqual(len(tried), len(set(tried)), sorted(x for x in set(tried) if tried.count(x) > 1))
        finally:
            deepread.MAP_FILE = deepread.LOG = None
            tmp.cleanup()
