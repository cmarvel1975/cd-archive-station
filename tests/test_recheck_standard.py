"""Discs read with standard reads before 0.16.5 could only be Verified or Saved with errors. Their saved result
and the mount test line in the library row are enough to give them the status 0.16.5 would have: Forsaken
disc 1 (34 link blocks, none in a file, mount test passed) becomes Files verified, without the disc."""
import csv
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cdarchive  # noqa: E402
from test_written_gaps import FORSAKEN  # noqa: E402

PASSED = "34 sector(s) could not be proven; mount test passed: all 2440 files present with identical sizes"


class RecheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = (cdarchive.ROOT, cdarchive.INV)
        cdarchive.ROOT = os.path.join(self.tmp.name, "original")
        cdarchive.INV = os.path.join(self.tmp.name, "INVENTORY.csv")
        self.log = []
        self._ls = cdarchive.log_session
        cdarchive.log_session = self.log.append

    def tearDown(self):
        cdarchive.ROOT, cdarchive.INV = self.old
        cdarchive.log_session = self._ls
        self.tmp.cleanup()

    def disc(self, pkg, result, status="COMPLETED_WITH_ERRORS", notes=PASSED, name="standard_read.json"):
        d = os.path.join(cdarchive.ROOT, pkg, "Disc_01")
        os.makedirs(d)
        with open(os.path.join(d, name), "w", encoding="utf-8") as f:
            json.dump(result, f)
        row = {k: "" for k in cdarchive.FIELDS}
        row.update(software_package=pkg, title=pkg, disc_number="1", verification_status=status, notes=notes)
        rs = cdarchive.rows() + [row]
        with open(cdarchive.INV, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, cdarchive.FIELDS)
            w.writeheader()
            w.writerows(rs)
        return d

    def status(self, pkg):
        return next(r["verification_status"] for r in cdarchive.rows() if r["software_package"] == pkg)

    def test_forsaken_becomes_files_verified(self):
        d = self.disc("Forsaken", FORSAKEN)
        self.assertEqual(cdarchive.recheck_standard_reads(), ["Forsaken disc 1: FILES_VERIFIED"])
        self.assertEqual(self.status("Forsaken"), "FILES_VERIFIED")
        with open(os.path.join(d, "standard_read.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["status"], "FILES_VERIFIED")
        self.assertTrue(any("Forsaken" in x for x in self.log))

    def test_nothing_changes_the_second_time(self):
        self.disc("Forsaken", FORSAKEN)
        cdarchive.recheck_standard_reads()
        self.assertEqual(cdarchive.recheck_standard_reads(), [])

    def test_without_a_passed_mount_test_it_stays(self):
        self.disc("Forsaken", FORSAKEN, notes="mount test found 3 differences (2440 on disc, 2437 in image)")
        self.assertEqual(cdarchive.recheck_standard_reads(), [])
        self.assertEqual(self.status("Forsaken"), "COMPLETED_WITH_ERRORS")

    def test_a_file_hit_stays(self):
        r = json.loads(json.dumps(FORSAKEN))
        r["impact"]["files"] = [{"path": "\\A.EXE", "sectors": 1}]
        self.disc("Forsaken", r)
        self.assertEqual(cdarchive.recheck_standard_reads(), [])

    def test_music_discs_are_left_alone(self):
        r = json.loads(json.dumps(FORSAKEN))
        r["tracks"].append({"n": 3, "kind": "audio", "sectors": 100})
        self.disc("Mixed", r)
        self.assertEqual(cdarchive.recheck_standard_reads(), [])

    def test_deep_reads_and_other_statuses_are_left_alone(self):
        self.disc("Deep", FORSAKEN, name="read_result.json")
        self.disc("Fine", FORSAKEN, status="VERIFIED")
        self.assertEqual(cdarchive.recheck_standard_reads(), [])
        self.assertEqual(self.status("Fine"), "VERIFIED")


if __name__ == "__main__":
    unittest.main()
