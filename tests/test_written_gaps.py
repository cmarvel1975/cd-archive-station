"""A CD-R written in packets (DirectCD-style packet writing: a UDF disc whose data track is recorded
incrementally) has short link blocks between packets that no drive can read. They hold no data, so they are
not damage. Real case: Forsaken disc 1 read on DigiDesktop, 21 Dec 2026 (34 unreadable sectors, all outside
every file, in runs of 7 and 2, track 2 recorded incrementally)."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import diagnose  # noqa: E402

T2_BAD = [551, 552, 28670, 28671, 28751, 28752, 48879, 48880, 48894, 48895, 49637, 49638, 55649, 55650,
          68899, 68900, 73514, 73515, 85335, 85336, 85576, 85577, 85592, 85593, 85600, 85601, 85856]
FORSAKEN = {
    "toc": [{"n": 1, "data": True, "lba": 0, "ctrl": 6}, {"n": 2, "data": True, "lba": 512, "ctrl": 5},
            {"n": 170, "data": True, "lba": 85857, "ctrl": 5}],
    "tracks": [{"n": 1, "kind": "data", "sectors": 512, "passes_agree": True, "bad_count": 7,
                "bad_lbas": list(range(361, 368)), "differ_count": 0, "differ_lbas": []},
               {"n": 2, "kind": "data", "sectors": 85345, "passes_agree": True, "bad_count": 27,
                "bad_lbas": T2_BAD, "differ_count": 0, "differ_lbas": []}],
    "bad_sectors": 34,
    "impact": {"filesystem": True, "files": [], "outside": 34, "past_end": 3, "file_count": 2440},
}


class WrittenGapTests(unittest.TestCase):
    def test_packet_link_blocks_are_how_the_disc_was_written(self):
        f = diagnose.disc(FORSAKEN)
        self.assertEqual([x["kind"] for x in f], ["writing"])
        self.assertIn("packets", f[0]["cause"])
        self.assertFalse(f[0]["report"])
        self.assertIn("33 sector(s)", f[0]["detail"])   # the last sector is the run-out

    def test_same_spots_on_a_pressed_disc_are_still_damage(self):
        pressed = json.loads(json.dumps(FORSAKEN))
        for t in pressed["toc"]:
            t["ctrl"] = 4                              # recorded in one go: no link blocks
        self.assertEqual([x["kind"] for x in diagnose.disc(pressed)], ["media"])

    def test_gaps_inside_a_file_are_not_explained_away(self):
        hit = json.loads(json.dumps(FORSAKEN))
        hit["impact"]["files"] = [{"path": "\\DATA1.CAB", "sectors": 2}]
        self.assertIn("media", [x["kind"] for x in diagnose.disc(hit)])

    def test_a_long_run_on_a_packet_disc_is_still_damage(self):
        r = json.loads(json.dumps(FORSAKEN))
        r["tracks"][1]["bad_lbas"] = T2_BAD + list(range(60000, 62000))
        k = [x["kind"] for x in diagnose.disc(r)]
        self.assertIn("writing", k)
        self.assertIn("media", k)

    def test_summary_does_not_call_it_damage(self):
        s = diagnose.summary(diagnose.disc(FORSAKEN))
        self.assertNotIn("damage", s)
        self.assertIn("written", s)


class StandardStatusTests(unittest.TestCase):
    def setUp(self):
        import cdarchive
        self.c = cdarchive

    def test_every_file_readable_is_files_verified(self):
        self.assertEqual(self.c.standard_status(FORSAKEN, FORSAKEN["impact"], mt_ok=True, clean=False),
                         "FILES_VERIFIED")

    def test_a_file_hit_stays_with_errors(self):
        imp = dict(FORSAKEN["impact"], files=[{"path": "\\A.EXE", "sectors": 1}])
        self.assertEqual(self.c.standard_status(FORSAKEN, imp, mt_ok=True, clean=False), "COMPLETED_WITH_ERRORS")

    def test_a_failed_mount_test_stays_with_errors(self):
        self.assertEqual(self.c.standard_status(FORSAKEN, FORSAKEN["impact"], mt_ok=False, clean=False),
                         "COMPLETED_WITH_ERRORS")

    def test_passes_that_differ_stay_with_errors(self):
        r = json.loads(json.dumps(FORSAKEN))
        r["tracks"][1]["passes_agree"] = False
        self.assertEqual(self.c.standard_status(r, r["impact"], mt_ok=True, clean=False), "COMPLETED_WITH_ERRORS")

    def test_impact_unknown_stays_with_errors(self):
        imp = {"files": [], "outside": 34, "error": "no file system"}
        self.assertEqual(self.c.standard_status(FORSAKEN, imp, mt_ok=True, clean=False), "COMPLETED_WITH_ERRORS")

    def test_unproven_music_stays_with_errors(self):
        r = json.loads(json.dumps(FORSAKEN))
        r["tracks"].append({"n": 3, "kind": "audio", "sectors": 1000})
        self.assertEqual(self.c.standard_status(r, r["impact"], mt_ok=True, clean=False), "COMPLETED_WITH_ERRORS")
        self.assertEqual(self.c.standard_status(r, r["impact"], mt_ok=True, clean=False, music_ok=True),
                         "FILES_VERIFIED")

    def test_link_blocks_are_not_a_reason_to_read_again(self):
        self.assertEqual(self.c.rescan_reasons(FORSAKEN), [])
        hit = json.loads(json.dumps(FORSAKEN))
        hit["toc"][1]["ctrl"] = 4
        self.assertTrue(self.c.rescan_reasons(hit))

    def test_clean_read_is_verified(self):
        self.assertEqual(self.c.standard_status(FORSAKEN, FORSAKEN["impact"], mt_ok=True, clean=True), "VERIFIED")


class LibraryExplainsStandardReadsTests(unittest.TestCase):
    def test_disc_info_reads_standard_read_json(self):
        import station_ui
        with tempfile.TemporaryDirectory() as root:
            d = os.path.join(root, "original", "Forsaken", "Disc_01")
            os.makedirs(d)
            with open(os.path.join(d, "standard_read.json"), "w", encoding="utf-8") as f:
                json.dump(dict(FORSAKEN, verdict="34 sector(s) could not be proven, but none of them belong to a file"), f)
            r = station_ui.read_result(d)
        self.assertEqual(r["bad_sectors"], 34)
        self.assertEqual([x["kind"] for x in diagnose.disc(r)], ["writing"])


if __name__ == "__main__":
    unittest.main()
