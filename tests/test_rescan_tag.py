"""The 'read again later with a better drive' label: only a label, the copy itself is unchanged."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import cdarchive  # noqa: E402


class RescanReasons(unittest.TestCase):
    def test_redump_exact_needs_nothing(self):
        self.assertEqual(cdarchive.rescan_reasons({"status": "PROTECTED", "redump_tracks": [True],
                                                   "protection": {"unreadable": 600}}), [])

    def test_safedisc_blanks(self):
        why = cdarchive.rescan_reasons({"status": "PROTECTED", "redump_tracks": [False],
                                        "protection": {"name": "SafeDisc 2.70.030", "unreadable": 590, "not_read": 10}})
        self.assertEqual(len(why), 1)
        self.assertIn("600 copy-protection sectors", why[0])
        self.assertIn("redumper", why[0])

    def test_securom_dpm_and_damage(self):
        why = cdarchive.rescan_reasons({"status": "COMPLETED_WITH_ERRORS", "bad_sectors": 12,
                                        "protection_scan": {"protections": ["SecuROM 4.85"]}})
        self.assertEqual(len(why), 2)
        self.assertIn("SecuROM", why[0])
        self.assertIn("12 damaged", why[1])

    def test_clean_verified_disc(self):
        self.assertEqual(cdarchive.rescan_reasons({"status": "VERIFIED", "bad_sectors": 0}), [])

    def test_list_walks_the_library(self):
        with tempfile.TemporaryDirectory() as d:
            for pkg, res in (("Mafia", {"status": "PROTECTED", "protection": {"unreadable": 5}}),
                             ("Malkari", {"status": "VERIFIED", "redump_tracks": [True] * 11})):
                os.makedirs(os.path.join(d, pkg, "Disc_01"))
                json.dump(res, open(os.path.join(d, pkg, "Disc_01", "read_result.json"), "w"))
            old = cdarchive.ROOT
            cdarchive.ROOT = d
            try:
                got = cdarchive.rescan_list()
            finally:
                cdarchive.ROOT = old
        self.assertEqual([(p, n) for p, n, _ in got], [("Mafia", "01")])


if __name__ == "__main__":
    unittest.main()
