"""Check a saved disc against the disc in the drive, without reading it again. Forsaken disc 1 was saved with
standard reads and every check passed except the mount test, which could not run (fixed in 0.16.9). Reading
the disc again takes an hour; "Check against the disc" only runs the mount test with the disc in the drive
(about a minute) and gives the status the read would have given."""
import csv
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cdarchive  # noqa: E402
from test_written_gaps import FORSAKEN  # noqa: E402

NOTES = ("34 sector(s) could not be proven, but none of them belong to a file or folder; data track 01: read 2x, "
         "passes identical; mount test could not run: \n ERROR A parameter cannot be found that matches parameter "
         "name 'File'.; not in the redump.org database")
PASS = {"ok": True, "summary": "mount test passed: all 2440 files present with identical sizes (Windows could not "
                               "read the image's file system; the image's own file list was compared)"}
FAIL = {"ok": False, "summary": "mount test found 3 differences (2440 on disc, 2437 in image)"}
DISC = {"label": "Forsaken", "serial": "1234-ABCD", "filesystem": "CDFS"}


class MountCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = (cdarchive.ROOT, cdarchive.INV)
        cdarchive.ROOT = os.path.join(self.tmp.name, "original")
        cdarchive.INV = os.path.join(self.tmp.name, "INVENTORY.csv")
        self.d = os.path.join(cdarchive.ROOT, "Forsaken", "Disc_01")
        os.makedirs(self.d)
        with open(os.path.join(self.d, "standard_read.json"), "w", encoding="utf-8") as f:
            json.dump(FORSAKEN, f)
        open(os.path.join(self.d, "Forsaken_Disc_01.iso"), "wb").write(b"\0" * 2048)
        row = {k: "" for k in cdarchive.FIELDS}
        row.update(software_package="Forsaken", title="Forsaken", disc_number="1", notes=NOTES,
                   verification_status="COMPLETED_WITH_ERRORS", volume_label="Forsaken", volume_serial="1234-ABCD")
        with open(cdarchive.INV, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, cdarchive.FIELDS)
            w.writeheader()
            w.writerow(row)
        self.calls = []
        self.p = [mock.patch.object(cdarchive, "log_session", lambda m: None),
                  mock.patch.object(cdarchive, "stage", lambda *a: None),
                  mock.patch.object(cdarchive, "update_pkg_md", lambda *a: None),
                  mock.patch.object(cdarchive, "remember_disc", lambda *a: None)]
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in self.p:
            p.stop()
        cdarchive.ROOT, cdarchive.INV = self.old
        self.tmp.cleanup()

    def run_check(self, disc=DISC, mt=PASS):
        def fake_mt(iso):
            self.calls.append(iso)
            return mt
        with mock.patch.object(cdarchive, "volume_info", lambda: disc), mock.patch.object(cdarchive, "mount_test", fake_mt):
            return cdarchive.mount_check_saved("Forsaken", 1)

    def row(self):
        return next(r for r in cdarchive.rows() if r["software_package"] == "Forsaken")

    def test_passed_mount_test_makes_it_files_verified(self):
        self.assertEqual(self.run_check()[:2], ("COMPLETED_WITH_ERRORS", "FILES_VERIFIED"))
        r = self.row()
        self.assertEqual(r["verification_status"], "FILES_VERIFIED")
        self.assertIn("mount test passed: all 2440 files", r["notes"])
        self.assertNotIn("could not run", r["notes"])
        self.assertTrue(r["notes"].startswith("34 sector(s)"))
        with open(os.path.join(self.d, "standard_read.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["status"], "FILES_VERIFIED")

    def test_failed_mount_test_keeps_the_status_and_records_why(self):
        self.assertEqual(self.run_check(mt=FAIL)[:2], ("COMPLETED_WITH_ERRORS", "COMPLETED_WITH_ERRORS"))
        self.assertIn("3 differences", self.row()["notes"])

    def test_another_disc_in_the_drive_is_refused_before_any_test(self):
        with self.assertRaises(cdarchive.MountCheckError) as e:
            self.run_check(disc={"label": "MECH3", "serial": "9999-0000"})
        self.assertIn("Forsaken disc 1", str(e.exception))
        self.assertEqual(self.calls, [])
        self.assertEqual(self.row()["notes"], NOTES)

    def test_same_label_other_serial_is_refused(self):
        with self.assertRaises(cdarchive.MountCheckError):
            self.run_check(disc={"label": "Forsaken", "serial": "0000-0001"})

    def test_empty_drive_is_refused(self):
        with self.assertRaises(cdarchive.MountCheckError):
            self.run_check(disc=None)

    def test_a_deep_read_is_left_to_the_re_check(self):
        open(os.path.join(self.d, "read_result.json"), "w").write("{}")
        with self.assertRaises(cdarchive.MountCheckError):
            self.run_check()
