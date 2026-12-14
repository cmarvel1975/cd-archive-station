"""Deleting a game from the Library must drop only its INVENTORY.csv rows. 0.7.16 opened the file for writing
before reading it back, which left a one-column file (software_package only) and broke the Library page
("Failed to fetch") for every other game."""
import csv
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import station_ui  # noqa: E402

FIELDS = ["software_package", "title", "disc_number", "verification_status", "sha256"]


class DeleteKeepsInventoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.lib = self.tmp.name
        rows = [("Mafia", "Mafia", 1), ("Mafia", "Mafia", 2), ("Games_Disc_1", "Games Disc 1", 1), ("Malkari", "Malkari", 1)]
        with open(os.path.join(self.lib, "INVENTORY.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, FIELDS)
            w.writeheader()
            for pkg, title, n in rows:
                w.writerow({"software_package": pkg, "title": title, "disc_number": n, "verification_status": "VERIFIED", "sha256": "ab" * 32})
                os.makedirs(os.path.join(self.lib, "original", pkg, f"Disc_{n:02d}"), exist_ok=True)
        self.p = mock.patch.object(station_ui, "library_root", return_value=self.lib)
        self.p.start()

    def tearDown(self):
        self.p.stop()
        self.tmp.cleanup()

    def read(self):
        with open(os.path.join(self.lib, "INVENTORY.csv"), encoding="utf-8-sig", newline="") as f:
            r = csv.DictReader(f)
            return r.fieldnames, list(r)

    def test_whole_game_delete_keeps_other_rows_and_columns(self):
        gone = station_ui.delete_copies("Games_Disc_1", "", "all")
        self.assertEqual(gone, ["original"])
        fields, rows = self.read()
        self.assertEqual(fields, FIELDS)
        self.assertEqual([(r["software_package"], r["disc_number"]) for r in rows], [("Mafia", "1"), ("Mafia", "2"), ("Malkari", "1")])
        self.assertEqual(rows[0]["sha256"], "ab" * 32)
        self.assertFalse(os.path.exists(os.path.join(self.lib, "original", "Games_Disc_1")))

    def test_one_disc_delete(self):
        station_ui.delete_copies("Mafia", "2", "original")
        fields, rows = self.read()
        self.assertEqual(fields, FIELDS)
        self.assertEqual([(r["software_package"], r["disc_number"]) for r in rows], [("Mafia", "1"), ("Games_Disc_1", "1"), ("Malkari", "1")])

    def test_library_survives_a_one_column_inventory(self):
        with open(os.path.join(self.lib, "INVENTORY.csv"), "w", encoding="utf-8") as f:
            f.write("software_package\nMafia\nMalkari\n")
        lib = station_ui.library()
        self.assertEqual(sorted(p["title"] for p in lib), ["Games_Disc_1", "Mafia", "Malkari"])
