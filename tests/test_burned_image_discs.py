"""Burned CDs that hold a disc image (Dungeon Siege: labels 'dungeon seiged1' / 'dungeon seiged2', each holding
FLT-DS1.iso / FLT-DS2.iso): the burner's 'd2' is a disc number, both discs go into one game, and the image's
size finds the game on redump.org."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cdarchive  # noqa: E402


def row(pkg, n, label):
    return {"software_package": pkg, "title": pkg.replace("_", " "), "disc_number": str(n), "volume_label": label,
            "verification_status": "COMPLETED_WITH_ERRORS"}


class BurnedImageDiscs(unittest.TestCase):
    def test_burner_disc_suffix(self):
        for a, b in (("dungeon seiged2", "dungeon seige"), ("dungeon seiged1", "dungeon seige"),
                     ("Diablo2", "Diablo2"), ("Command", "Command"), ("Games Disk 3", "Games")):
            self.assertEqual(cdarchive.strip_disc_suffix(a), b)

    def test_label_disc_number(self):
        self.assertEqual(cdarchive.label_disc_number("dungeon seiged2"), 2)
        self.assertEqual(cdarchive.label_disc_number("MAFIA_CD1"), 1)
        self.assertEqual(cdarchive.label_disc_number("Games Disk 3"), 3)
        self.assertIsNone(cdarchive.label_disc_number("Diablo2"))
        self.assertIsNone(cdarchive.label_disc_number("Forsaken"))

    def test_second_disc_joins_the_first(self):
        rs = [row("Dungeon_Siege", 1, "dungeon seiged1")]
        self.assertEqual(cdarchive.pick_package("Dungeon Seige", "dungeon seiged2", rs)[1], "Dungeon_Siege")

    def test_image_on_disc_found_by_size(self):
        names = ["Dungeon Siege (USA) (Disc 2)", "Some Other Game (Europe)"]
        with patch.object(cdarchive.redump, "candidates", lambda sizes: names if sizes == [315768 * 2352] else []):
            got = cdarchive.images_on_disc(["FLT-DS2.iso (646692864)", "README.TXT (100)"])
        self.assertEqual(got, [("FLT-DS2.iso", 315768, names)])
        kept = cdarchive.plausible_by_size(names, 1, ["dungeon seiged2", "FLT-DS2.iso (646692864)"])
        self.assertEqual(kept, ["Dungeon Siege (USA) (Disc 2)"])
        self.assertEqual(cdarchive.choose_title(None, kept, None, "dungeon seiged2")[0], "Dungeon Siege")


if __name__ == "__main__":
    unittest.main()
