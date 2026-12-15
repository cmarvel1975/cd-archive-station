"""A disc saved with damaged sectors can be tried again later (cleaned, or in another drive): only the
sectors that were never proven are read, the ones that now come back are written into the saved image
(and its ISO), and the result says so. A different disc in the drive is refused."""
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

COUNT = 20000
FILES = [("README.TXT", 24, 1), ("GAME.DAT", 100, 19000)]
FIRST_BAD = set(range(5000, 5010)) | set(range(12000, 12020))


class RefineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        deepread.MAP_FILE = os.path.join(self.d, ".readmap.json")
        deepread.LOG = os.path.join(self.d, "read_log.jsonl")
        drive = FakeDrive(COUNT, FILES, bad=FIRST_BAD, clock=Clock())
        with patch.object(deepread, "Drive", lambda letter: drive), patch.object(deepread, "time", drive.clock):
            self.res = json.loads(json.dumps(deepread.image("E", self.d, "Test", plan="quick", budget_min=2), default=str))
        self.assertEqual(set(deepread.unproven_lbas(self.res)), FIRST_BAD)
        self.bin = os.path.join(self.d, "Test (Track 01).bin")
        self.iso = os.path.join(self.d, "Test.iso")

    def tearDown(self):
        deepread.MAP_FILE = deepread.LOG = None
        self.tmp.cleanup()

    def _refine(self, drive):
        with patch.object(deepread, "Drive", lambda letter: drive), patch.object(deepread, "time", drive.clock):
            return deepread.refine("E", self.d, "Test", self.res, plan="quick", budget_min=30)

    def test_only_the_unproven_sectors_are_read_and_the_good_ones_written_back(self):
        still = set(range(12010, 12020))
        drive = FakeDrive(COUNT, FILES, bad=still, clock=Clock())
        reads = []
        orig = drive.read_cd
        drive.read_cd = lambda lba, n, c2=True, audio=False: reads.append((lba, n)) or orig(lba, n, c2, audio)
        res, got = self._refine(drive)
        self.assertEqual(set(got), FIRST_BAD - still)
        self.assertEqual(set(deepread.unproven_lbas(res)), still)
        self.assertEqual(res["bad_sectors"], len(still))
        self.assertEqual(res["tracks"][0]["bad_count"], len(still))
        self.assertEqual(res["tracks"][0]["recovered"], len(FIRST_BAD - still))
        self.assertFalse(res["verified"])
        touched = {lba + k for lba, n in reads for k in range(n)}
        self.assertLessEqual(touched, {x + k for x in FIRST_BAD for k in range(-2, 1)})   # nothing else re-read
        clean = FakeDrive(COUNT, FILES, clock=Clock())
        with open(self.bin, "rb") as f, open(self.iso, "rb") as fi:
            for lba in (5000, 12005):
                f.seek(lba * 2352)
                self.assertEqual(f.read(2352), clean._raw(lba))
                fi.seek(lba * 2048)
                self.assertEqual(fi.read(2048), clean._raw(lba)[16:2064])

    def test_all_recovered_makes_it_verified(self):
        res, got = self._refine(FakeDrive(COUNT, FILES, clock=Clock()))
        self.assertEqual(set(got), FIRST_BAD)
        self.assertEqual(res["bad_sectors"], 0)
        self.assertTrue(res["verified"])
        self.assertIn("tried again", " ".join(res["notes"]))

    def test_another_disc_is_refused(self):
        with self.assertRaises(deepread.NotTheSameDisc):
            self._refine(FakeDrive(COUNT + 500, FILES, clock=Clock()))


if __name__ == "__main__":
    unittest.main()


class RefineCommandTests(unittest.TestCase):
    """The 'Read damaged parts again' button: the library row, report and hashes follow the new result."""

    def test_command_updates_the_library_row(self):
        import types
        import cdarchive
        with tempfile.TemporaryDirectory() as lib:
            root = os.path.join(lib, "original")
            ddir = os.path.join(root, "Test", "Disc_01")
            os.makedirs(ddir)
            deepread.MAP_FILE = os.path.join(lib, ".readmap.json")
            deepread.LOG = os.path.join(lib, "read_log.jsonl")
            drive = FakeDrive(COUNT, FILES, bad=FIRST_BAD, clock=Clock())
            with patch.object(deepread, "Drive", lambda letter: drive), patch.object(deepread, "time", drive.clock):
                res = deepread.image("E", ddir, "Test_Disc_01", plan="quick", budget_min=2)
            files = res.pop("files")
            res["engine"] = "deep read 1.0"
            json.dump({**res, "status": "COMPLETED_WITH_ERRORS"}, open(os.path.join(ddir, "read_result.json"), "w"), default=str)
            patches = [patch.object(cdarchive, "LIB", lib), patch.object(cdarchive, "ROOT", root),
                       patch.object(cdarchive, "INV", os.path.join(lib, "INVENTORY.csv")),
                       patch.object(cdarchive, "SESSION", os.path.join(lib, "SESSION_LOG.md")),
                       patch.object(cdarchive, "KNOWN_FILE", os.path.join(lib, "known.json")),
                       patch.object(cdarchive, "volume_info", lambda: {"label": "FAKE_DISC", "serial": "1234-5678", "filesystem": "CDFS"}),
                       patch.object(cdarchive, "mount_test", lambda iso: {"ok": True, "summary": "mount test skipped"}),
                       patch.object(cdarchive, "cmd_report", lambda a: None),
                       patch.object(cdarchive.redump, "load", lambda: ({}, {})),
                       patch.object(cdarchive.redump, "candidates", lambda sizes: [])]
            for p_ in patches:
                p_.start()
            try:
                row = {k: "" for k in cdarchive.FIELDS}
                row.update(software_package="Test", disc_number="1", title="Test Game", volume_serial="1234-5678",
                           verification_status="COMPLETED_WITH_ERRORS", read_errors=str(len(FIRST_BAD)), notes="old verdict; x")
                cdarchive.append_inventory(row)
                clean = FakeDrive(COUNT, FILES, clock=Clock())
                with patch.object(deepread, "Drive", lambda letter: clean), patch.object(deepread, "time", clean.clock):
                    cdarchive.cmd_refine(types.SimpleNamespace(package="Test", disc=1, plan="quick", budget=30, eject=False))
                r = next(x for x in cdarchive.rows() if x["software_package"] == "Test")
                self.assertEqual(r["verification_status"], "VERIFIED")
                self.assertEqual(r["read_errors"], "0")
                self.assertIn(f"{len(FIRST_BAD)} of {len(FIRST_BAD)}", r["notes"])
                saved = json.load(open(os.path.join(ddir, "read_result.json")))
                self.assertEqual(saved["status"], "VERIFIED")
                self.assertTrue(os.path.exists(os.path.join(ddir, "Test_Disc_01.submission.json")))
                self.assertIn("VERIFIED", open(os.path.join(ddir, "READ_REPORT.md"), encoding="utf-8").read())
            finally:
                for p_ in patches:
                    p_.stop()
                deepread.MAP_FILE = deepread.LOG = None
