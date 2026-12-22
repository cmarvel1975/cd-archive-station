"""An archive.org item can be a collection of many games' disc images (for example a set of Linux game CDs).
Repair used to fetch the first three images it saw, whatever game they held: hundreds of MB of the wrong
games. Now, in an item with more images than it will fetch, only images whose names match the game (its
title, the search titles, or the damaged file's own name) are fetched, best match first."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import repair  # noqa: E402

MB = 1 << 20


def run(files, hints, want=("CIVCTP.TAR",), sizes=(123,)):
    fetched, said = [], []
    with patch.object(repair, "ia_files", lambda i: files), \
            patch.object(repair, "ia_fetch", lambda i, n, d, m: fetched.append(n) or "/nonexistent/x"), \
            patch.object(repair, "local_candidates", lambda p, n, s, w: iter(())):
        list(repair.ia_candidates("item", set(want), set(sizes), tempfile.gettempdir(), said.append, hints=hints))
    return fetched, said


COLLECTION = [{"name": n, "size": 600 * MB, "format": ""} for n in
              ("heretic2-1.06.iso", "Myth2_Soulblighter.iso", "Civilization_Call_to_Power_Loki.iso",
               "railroad_tycoon2.iso", "SMAC-loki.iso", "kohan.iso")]


class CollectionImagesTests(unittest.TestCase):
    def test_only_the_games_image_is_fetched_from_a_collection(self):
        fetched, _ = run(COLLECTION, ["Civilization Call to Power"])
        self.assertEqual(fetched, ["Civilization_Call_to_Power_Loki.iso"])

    def test_damaged_file_name_alone_finds_the_image(self):
        files = COLLECTION + [{"name": "civctp-1.0.iso", "size": 600 * MB, "format": ""}]
        fetched, _ = run(files, [])
        # the exact name first, then the image whose folder words CIVCTP is short for
        self.assertEqual(fetched, ["civctp-1.0.iso", "Civilization_Call_to_Power_Loki.iso"])

    def test_collection_with_no_matching_image_fetches_none_and_says_so(self):
        fetched, said = run(COLLECTION, ["Blue Shift"], want=("BSHIFT.PAK",))
        self.assertEqual(fetched, [])
        self.assertTrue(any("none named like this game" in m for m in said), said)

    def test_small_item_still_fetches_its_images_best_match_first(self):
        files = [{"name": "Disc 2.iso", "size": 600 * MB, "format": ""},
                 {"name": "Dungeon Siege Disc 1.iso", "size": 600 * MB, "format": ""}]
        fetched, _ = run(files, ["Dungeon Siege"], want=("OBJECT.DSR",))
        self.assertEqual(fetched, ["Dungeon Siege Disc 1.iso", "Disc 2.iso"])

    def test_generic_words_do_not_count_as_a_match(self):
        files = [{"name": f"linux_game_disc_{k}.iso", "size": 600 * MB, "format": ""} for k in range(5)]
        fetched, _ = run(files, ["Linux Game Disc 1"], want=("SETUP.EXE",))
        self.assertEqual(fetched, [])

    def test_loose_matching_files_still_come_before_images(self):
        files = COLLECTION + [{"name": "patches/CIVCTP.TAR", "size": 123, "format": ""}]
        fetched, _ = run(files, ["Civilization Call to Power"])
        self.assertEqual(fetched[0], "patches/CIVCTP.TAR")


LOKI = [{"name": f"[Linux] {g}/{g}.iso", "size": 500 * MB, "format": ""} for g in
        ("Alpha Centauri", "Civilization Call to Power", "Descent 3", "Heavy Gear 2", "Kohan - Immortal Sovereigns",
         "Quake 3", "Rune", "SiN", "Sim City 3000", "Soldier Of Fortune")]


class ShortNamesTests(unittest.TestCase):
    def test_short_disc_name_finds_the_game_in_its_folder(self):
        # the disc is labelled "Linux CivCTP 1.0" and the damaged file is CIVCTP.TAR: neither spells the title
        fetched, _ = run(LOKI, ["Linux Civctp 1.0"])
        self.assertEqual(fetched, ["[Linux] Civilization Call to Power/Civilization Call to Power.iso"])

    def test_short_name_needs_three_words(self):
        self.assertEqual(repair.image_score("Sim City 3000.iso", ["Sicy"]), 0)
        self.assertGreater(repair.image_score("[Linux] Alpha Centauri/x.iso", ["SMAC"]), -1)   # no crash on misses


class ImageScoreTests(unittest.TestCase):
    def test_scores(self):
        self.assertGreater(repair.image_score("Civilization_Call_to_Power_Loki.iso", ["Civilization: Call to Power"]), 0)
        self.assertGreater(repair.image_score("civctp-1.0.iso", ["CIVCTP"]), 0)
        self.assertEqual(repair.image_score("kohan.iso", ["Civilization Call to Power", "CIVCTP"]), 0)
        self.assertEqual(repair.image_score("linux_disc_1.iso", ["Linux Disc 1"]), 0)


class HintsReachTheItemSearchTests(unittest.TestCase):
    def test_make_fixed_passes_the_titles(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from test_online_repair import make_disc, BAD
        seen = []

        def fake(identifier, names, sizes, work, say=None, max_bytes=0, hints=()):
            seen.append(list(hints))
            return iter(())
        with tempfile.TemporaryDirectory() as d, patch.object(repair, "ia_candidates", fake):
            odir = make_disc(d)
            repair.make_fixed(odir, os.path.join(d, "fixed"), "T_Disc_01", BAD, [], ia_items=["x"],
                              hints=["Some Game"])
        self.assertEqual(len(seen), 1)
        self.assertIn("Some Game", seen[0])


if __name__ == "__main__":
    unittest.main()
