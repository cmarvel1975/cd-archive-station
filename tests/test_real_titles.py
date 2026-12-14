"""Identify must suggest the game's real title, not the CD label (owner rule: "Alien Legacy", not AL_CD_V110).
Sources, best first: an earlier read of the same disc, redump.org (exact track layout), the game's own
program or setup files, and only then the label."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cdarchive  # noqa: E402
import redump  # noqa: E402

GAMES = {
    "Mafia (USA) (Disc 1)": [("Mafia (USA) (Disc 1).bin", 793287264, 0, "a")],
    "Mafia (USA) (Disc 1) (Rerelease)": [("x.bin", 809125632, 0, "b")],
    "Malkari (USA)": [("Malkari (USA) (Track 01).bin", 599576544, 0, "c")] + [(f"t{i}.bin", 1000 + i, 0, "d") for i in range(10)],
    "Other Game (Europe)": [("o.bin", 793287264, 0, "e"), ("o2.bin", 5, 0, "f")],
}


class RedumpLayoutTests(unittest.TestCase):
    def setUp(self):
        self.p = patch.object(redump, "load", lambda: (GAMES, {}, "test.dat"))
        self.p.start()

    def tearDown(self):
        self.p.stop()

    def test_single_track_size_finds_the_game(self):
        self.assertEqual(redump.by_layout(793287264, 1), ["Mafia (USA) (Disc 1)"])

    def test_track_count_must_match(self):
        self.assertEqual(redump.by_layout(599576544, 11), ["Malkari (USA)"])
        self.assertEqual(redump.by_layout(599576544, 1), [])

    def test_clean_title(self):
        self.assertEqual(redump.clean_title("Mafia (USA) (Disc 1)"), "Mafia")
        self.assertEqual(redump.clean_title("Malkari (USA)"), "Malkari")
        self.assertEqual(redump.clean_title("Command & Conquer - Red Alert (USA) (Allied Disc)"), "Command & Conquer - Red Alert")


class KnownDiscTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = patch.object(cdarchive, "KNOWN_FILE", os.path.join(self.tmp.name, "known_discs.json"))
        self.p.start()

    def tearDown(self):
        self.p.stop()
        self.tmp.cleanup()

    def test_a_disc_read_before_keeps_its_title(self):
        cdarchive.remember_disc("AL_CD_V110", "3493-E115", "Alien Legacy", "Alien_Legacy")
        self.assertEqual(cdarchive.known_disc("AL_CD_V110", "3493-E115"), ("Alien Legacy", "Alien_Legacy"))

    def test_label_alone_is_enough_when_it_is_distinctive(self):
        cdarchive.remember_disc("AL_CD_V110", "3493-E115", "Alien Legacy", "Alien_Legacy")
        self.assertEqual(cdarchive.known_disc("AL_CD_V110", "0000-0000")[0], "Alien Legacy")

    def test_generic_labels_need_the_serial(self):
        cdarchive.remember_disc("CD1", "1111-2222", "Some Game", "Some_Game")
        self.assertIsNone(cdarchive.known_disc("CD1", "9999-9999"))

    def test_a_rename_updates_what_is_remembered(self):
        cdarchive.remember_disc("AL_CD_V110", "3493-E115", "Al Cd V110", "Al_Cd_V110")
        cdarchive.remember_disc("AL_CD_V110", "3493-E115", "Alien Legacy", "Alien_Legacy")
        self.assertEqual(cdarchive.known_disc("AL_CD_V110", "3493-E115")[0], "Alien Legacy")

    def test_nothing_known(self):
        self.assertIsNone(cdarchive.known_disc("NEW_DISC", "1234-5678"))


class TitleChoiceTests(unittest.TestCase):
    def test_earlier_read_wins(self):
        t, src = cdarchive.choose_title(known=("Alien Legacy", "Alien_Legacy"), redump_names=["X (USA)"],
                                        program="ALIEN", label="AL_CD_V110")
        self.assertEqual((t, src), ("Alien Legacy", "earlier read"))

    def test_redump_before_program(self):
        t, src = cdarchive.choose_title(known=None, redump_names=["Mafia (USA) (Disc 1)"], program="MAFIA", label="MAFIA_CD_1")
        self.assertEqual((t, src), ("Mafia", "redump.org"))

    def test_redump_names_that_disagree_are_not_trusted(self):
        t, src = cdarchive.choose_title(known=None, redump_names=["Mafia (USA)", "Other Game (Europe)"], program="MAFIA",
                                        label="MAFIA_CD_1")
        self.assertEqual((t, src), ("Mafia", "game program"))

    def test_label_is_the_last_resort(self):
        t, src = cdarchive.choose_title(known=None, redump_names=[], program="", label="AL_CD_V110")
        self.assertEqual((t, src), ("Al Cd V110", "CD label"))


class SizeMatchNeedsTheDiscToAgree(unittest.TestCase):
    """A one-track data disc matched only by its size can be a home-made CD-R of the same length (Games Disc 1
    came up as a Russian farm game). Trust the size match only when something on the disc names the game."""

    def test_unrelated_compilation_is_not_named_after_a_size_twin(self):
        ev = ["games disk 1", "AOE2AOK/", "battle/"]
        self.assertEqual(cdarchive.plausible_by_size(["Veselaya ferma - Drevnij Rim (Russia)"], 1, ev), [])

    def test_label_that_names_the_game_keeps_it(self):
        ev = ["MAFIA_CD_1", "Setup.exe (12345)", "Mafia | Illusion Softworks | Setup"]
        self.assertEqual(cdarchive.plausible_by_size(["Mafia (USA) (Disc 1)"], 1, ev), ["Mafia (USA) (Disc 1)"])

    def test_words_run_together_on_the_disc_still_count(self):
        self.assertEqual(cdarchive.plausible_by_size(["Half-Life (USA)"], 1, ["HALFLIFE"]), ["Half-Life (USA)"])

    def test_multi_track_layouts_are_specific_enough(self):
        self.assertEqual(cdarchive.plausible_by_size(["Malkari (USA)"], 11, ["MK_CD"]), ["Malkari (USA)"])


if __name__ == "__main__":
    unittest.main()
