"""Once a game's disc count is known (set with "Of" on disc 1, or stored when it was closed), Close game must
not ask "How many discs?" again. With nothing stored, the discs already read are the count."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import station_ui  # noqa: E402


def row(pkg, disc):
    return {"software_package": pkg, "disc_number": str(disc), "verification_status": "VERIFIED"}


class KnownDiscCountTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.a = self.tmp.name
        os.makedirs(os.path.join(self.a, "Mafia"))

    def tearDown(self):
        self.tmp.cleanup()

    def _state(self, **st):
        with open(os.path.join(self.a, "Mafia", ".package_state.json"), "w") as f:
            json.dump({"title": "Mafia", "status": "IN_PROGRESS", **st}, f)

    def test_stored_count_wins(self):
        self._state(expected=3)
        self.assertEqual(station_ui.known_disc_count(self.a, "Mafia", None, [row("Mafia", 1)]), 3)

    def test_count_from_the_game_set_chosen_on_disc_one(self):
        gs = {"package": "Mafia", "title": "Mafia", "expected": 3}
        self.assertEqual(station_ui.known_disc_count(self.a, "Mafia", gs, [row("Mafia", 1)]), 3)

    def test_a_set_for_another_game_is_ignored(self):
        gs = {"package": "Alien_Legacy", "title": "Alien Legacy", "expected": 2}
        self.assertEqual(station_ui.known_disc_count(self.a, "Mafia", gs, [row("Mafia", 1), row("Mafia", 2)]), 2)

    def test_otherwise_the_highest_disc_read(self):
        rs = [row("Mafia", 1), row("Mafia", 3), row("Other", 7)]
        self.assertEqual(station_ui.known_disc_count(self.a, "Mafia", None, rs), 3)

    def test_nothing_known_means_one(self):
        self.assertEqual(station_ui.known_disc_count(self.a, "Mafia", None, []), 1)

    def test_bad_stored_value_falls_back(self):
        self._state(expected=None)
        self.assertEqual(station_ui.known_disc_count(self.a, "Mafia", None, [row("Mafia", 2)]), 2)


if __name__ == "__main__":
    unittest.main()
