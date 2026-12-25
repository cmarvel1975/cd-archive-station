"""Owner, 12-25: protected discs go into the vault "near exact". Every disc's copy protection is recorded where it
can be seen: on the disc in the Disc Library, and in PROTECTION_REPORT.md in the library (so the vault carries
it). The record says what the image keeps (every byte, protection sectors included, nothing removed) and, for
schemes that measure where sectors sit on the disc, what no image file can keep."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import protrecord  # noqa: E402

SAFEDISC = {"status": "PROTECTED", "protection": {"name": "SafeDisc", "markers": ["00000001.TMP", "SECDRV.SYS"],
            "areas": [[256, 10256]], "dpm": False},
            "protection_scan": {"scanned": True, "protections": ["SafeDisc 2.70.030-2.72.000"]}}
SECUROM = {"status": "VERIFIED", "protection": {"name": "SecuROM", "markers": ["CMS16.DLL"], "dpm": True}}
NONE = {"status": "VERIFIED", "protection_scan": {"scanned": True, "protections": []}}


class Summary(unittest.TestCase):
    def test_safedisc_is_named_with_its_markers_and_kept_whole(self):
        s = protrecord.summary(SAFEDISC)
        self.assertEqual(s["names"], ["SafeDisc", "SafeDisc 2.70.030-2.72.000"])
        self.assertFalse(s["dpm"])
        self.assertIn("every byte", s["kept"])
        self.assertIn("nothing removed", s["kept"])

    def test_physical_layout_checks_are_said_plainly(self):
        s = protrecord.summary(SECUROM)
        self.assertTrue(s["dpm"])
        self.assertIn("keep the original disc", s["kept"].lower())

    def test_no_protection_found_and_never_looked(self):
        self.assertEqual(protrecord.summary(NONE)["names"], [])
        self.assertTrue(protrecord.summary(NONE)["scanned"])
        self.assertFalse(protrecord.summary({})["scanned"])


class Report(unittest.TestCase):
    def test_report_lists_every_disc_and_is_written_into_the_library(self):
        with tempfile.TemporaryDirectory() as lib:
            for pkg, n, r in (("Mafia", 1, SAFEDISC), ("Mafia", 2, NONE), ("Splinter_Cell", 1, SECUROM)):
                d = Path(lib, "original", pkg, f"Disc_{n:02d}")
                d.mkdir(parents=True)
                (d / "read_result.json").write_text(json.dumps(r))
            p = protrecord.write(lib)
            self.assertEqual(p, os.path.join(lib, "PROTECTION_REPORT.md"))
            t = Path(p).read_text(encoding="utf-8")
            self.assertIn("| Mafia | 1 | SafeDisc, SafeDisc 2.70.030-2.72.000 |", t)
            self.assertIn("| Mafia | 2 | none found |", t)
            self.assertIn("Splinter_Cell", t)
            self.assertIn("2 of 3 discs", t)
            self.assertFalse(list(Path(lib).glob("*.part")))


if __name__ == "__main__":
    unittest.main()


class AreaRecordTests(unittest.TestCase):
    def _r(self, **prot):
        base = {"name": "SafeDisc 2.70.030", "markers": ["SECDRV.SYS"], "areas": [[256, 10256]],
                "sectors": 10000, "read": 564, "unreadable": 26, "not_read": 9410}
        base.update(prot)
        return {"protection": base, "notes": []}

    def test_time_limited_area_says_so_and_offers_the_finish(self):
        r = self._r()
        r["notes"] = ["copy protection area 256-10255: time limit reached, the rest was not read"]
        s = protrecord.summary(r)
        self.assertFalse(s["area"]["complete"])
        self.assertIn("9,410", s["kept"])
        self.assertIn("Finish the protection area", s["kept"])
        self.assertIn("590 of 10,000 read", protrecord.area_text(s["area"]))

    def test_finished_area_keeps_the_kept_as_on_the_disc_line(self):
        s = protrecord.summary(self._r(read=9400, unreadable=600, not_read=0, complete=True))
        self.assertTrue(s["area"]["complete"])
        self.assertEqual(s["kept"], protrecord.KEPT)
        self.assertIn("all 10,000 read", protrecord.area_text(s["area"]))

    def test_report_lists_discs_still_to_finish(self):
        with tempfile.TemporaryDirectory() as lib:
            d = os.path.join(lib, "original", "Mafia", "Disc_01")
            os.makedirs(d)
            r = self._r(complete=False)
            with open(os.path.join(d, "read_result.json"), "w") as f:
                json.dump(r, f)
            rep = protrecord.report(lib)
        self.assertIn("Protection area", rep)
        self.assertIn("Mafia disc 1", rep)
