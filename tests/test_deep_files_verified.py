"""A deep read whose unreadable sectors all lie outside every file, with a passed mount test, is Files verified,
like a standard read (0.16.5). Real case: Blue Shift disc 1 (21 Dec 2026): 41 files, mount test passed, and a
5,718-sector band at the outer edge from sector 297,984, past the end of the ISO 9660 file system (201,219)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cdarchive  # noqa: E402

BLUE_SHIFT = {"verified": False, "files_verified": False, "bad_sectors": 5718, "mismatch": [],
              "tracks": [{"n": 1, "kind": "data", "bad_count": 5718, "passes_agree": True}],
              "runout": [303702, 303703]}
IMP = {"filesystem": True, "files": [], "outside": 5718, "past_end": 5718, "file_count": 41}


class DeepFilesVerifiedTests(unittest.TestCase):
    def test_blue_shift_is_files_verified(self):
        self.assertEqual(cdarchive.disc_status(BLUE_SHIFT, True, IMP), "FILES_VERIFIED")

    def test_without_the_impact_it_stays_as_before(self):
        self.assertEqual(cdarchive.disc_status(BLUE_SHIFT, True), "COMPLETED_WITH_ERRORS")

    def test_a_file_hit_stays_with_errors(self):
        imp = dict(IMP, files=[{"path": "\\VALVE\\PAK0.PAK", "sectors": 3}])
        self.assertEqual(cdarchive.disc_status(BLUE_SHIFT, True, imp), "COMPLETED_WITH_ERRORS")

    def test_a_failed_mount_test_stays_with_errors(self):
        self.assertEqual(cdarchive.disc_status(BLUE_SHIFT, False, IMP), "COMPLETED_WITH_ERRORS")

    def test_unknown_impact_stays_with_errors(self):
        self.assertEqual(cdarchive.disc_status(BLUE_SHIFT, True, {"files": [], "error": "no file system"}),
                         "COMPLETED_WITH_ERRORS")

    def test_bad_music_stays_with_errors(self):
        r = dict(BLUE_SHIFT, tracks=BLUE_SHIFT["tracks"] + [{"n": "audio", "kind": "audio", "bad_count": 4,
                                                             "passes_agree": True}])
        self.assertEqual(cdarchive.disc_status(r, True, IMP), "COMPLETED_WITH_ERRORS")

    def test_protection_left_blank_stays_as_before(self):
        r = dict(BLUE_SHIFT, protection={"name": "SafeDisc", "unreadable": 600})
        self.assertEqual(cdarchive.disc_status(r, True, IMP), "COMPLETED_WITH_ERRORS")


if __name__ == "__main__":
    unittest.main()
