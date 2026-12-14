"""Identify should put disc 2 of a game in the same game as disc 1, and use a readable title."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cdarchive  # noqa: E402

ROWS = [{"software_package": "Mafia", "title": "Mafia", "disc_number": "1", "volume_label": "MAFIA_CD_1",
         "verification_status": "PROTECTED"},
        {"software_package": "Malkari", "title": "Malkari", "disc_number": "1", "volume_label": "MALKARI",
         "verification_status": "VERIFIED"}]


class SuggestTests(unittest.TestCase):
    def test_sibling_disc_joins_disc_1s_game(self):
        self.assertEqual(cdarchive.pick_package("MAFIA", "Mafia_cd_2", ROWS), ("Mafia", "Mafia"))

    def test_same_name_in_other_case_joins_the_game(self):
        self.assertEqual(cdarchive.pick_package("MAFIA", "SOMETHING", ROWS), ("Mafia", "Mafia"))

    def test_all_caps_product_name_is_tidied(self):
        self.assertEqual(cdarchive.pick_package("HALF-LIFE", "HL_CD", []), ("Half-Life", "Half_Life"))

    def test_short_acronyms_stay(self):
        self.assertEqual(cdarchive.pick_package("GTA III", "GTA3", []), ("GTA III", "GTA_III"))

    def test_mixed_case_is_kept(self):
        self.assertEqual(cdarchive.pick_package("Alien Legacy", "AL_CD_V110", []), ("Alien Legacy", "Alien_Legacy"))

    def test_failed_reads_do_not_count(self):
        rows = [dict(ROWS[0], verification_status="FAILED")]
        self.assertEqual(cdarchive.pick_package("Other", "Mafia_cd_2", rows), ("Other", "Other"))


class AlreadySavedTests(unittest.TestCase):
    def test_message_names_the_disc_and_its_status(self):
        msg = cdarchive.already_saved_text("MAFIA", 2, "VERIFIED")
        self.assertIn("Disc 2 of MAFIA is already saved", msg)
        self.assertIn("VERIFIED", msg)
        self.assertIn("Library", msg)


if __name__ == "__main__":
    unittest.main()
