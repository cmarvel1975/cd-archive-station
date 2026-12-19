"""Games Disk 1, 2 and 3 must end up in one game, whichever disc is read first."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cdarchive  # noqa: E402


def row(pkg, n, label, st="VERIFIED"):
    return {"software_package": pkg, "title": pkg.replace("_", " "), "disc_number": str(n), "volume_label": label,
            "verification_status": st}


class DiscSetNames(unittest.TestCase):
    def test_strip(self):
        for a, b in (("Games Disk 3", "Games"), ("games_disc_2", "games"), ("MAFIA CD1", "MAFIA"), ("Mafia (Disc 2)", "Mafia"),
                     ("Disc 1", "Disc 1"), ("Discworld", "Discworld")):
            self.assertEqual(cdarchive.strip_disc_suffix(a), b)

    def test_label_title_has_no_disc_number(self):
        self.assertEqual(cdarchive.choose_title(None, [], None, "GAMES_DISK_3")[0], "Games")

    def test_any_order_one_game(self):
        title, pkg = cdarchive.pick_package("Games", "GAMES DISK 3", [])
        self.assertEqual(pkg, "Games")
        rs = [row("Games", 1, "GAMES DISK 1")]
        self.assertEqual(cdarchive.pick_package("Games", "GAMES DISK 3", rs)[1], "Games")

    def test_old_per_disc_folder_is_joined(self):
        rs = [row("Games_Disk_3", 3, "games disk 3")]
        self.assertEqual(cdarchive.pick_package("Games", "GAMES DISK 1", rs)[1], "Games_Disk_3")

if __name__ == "__main__":
    unittest.main()
