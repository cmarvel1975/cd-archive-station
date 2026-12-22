"""No path in the app overwrites a saved disc without the owner deleting it first (ROADMAP phase 1).
Moves, renames, imports and re-reads have their own refusal tests; this covers a friend's download."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import station_ui  # noqa: E402


class FriendDownloadNeverOverwrites(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.lib = os.path.join(self.tmp.name, "lib")
        p = mock.patch.object(station_ui, "library_root", return_value=self.lib)
        p.start()
        self.addCleanup(p.stop)
        self.saved = Path(self.lib, "fixed", "Mafia", "Disc_01")
        self.saved.mkdir(parents=True)
        (self.saved / "Mafia_Disc_01.iso").write_bytes(b"mine")
        self.got = Path(self.tmp.name, "download")
        self.got.mkdir()
        (self.got / "Mafia_Disc_01.iso").write_bytes(b"theirs")

    def t(self, copy="fixed"):
        return {"package": "Mafia", "disc": 1, "copy": copy, "title": "Mafia", "friend_name": "Sam"}

    def test_a_saved_copy_is_kept_and_the_download_refused(self):
        with self.assertRaises(ValueError) as e:
            station_ui.network_file(self.t(), str(self.got))
        self.assertIn("already in your library", str(e.exception))
        self.assertEqual((self.saved / "Mafia_Disc_01.iso").read_bytes(), b"mine")
        self.assertTrue((self.got / "Mafia_Disc_01.iso").exists(), "the download stays where it was")

    def test_an_empty_folder_is_not_a_saved_copy(self):
        (self.saved / "Mafia_Disc_01.iso").unlink()
        r = station_ui.network_file(self.t(), str(self.got))
        self.assertEqual(r["status"], "DONE")
        self.assertEqual((self.saved / "Mafia_Disc_01.iso").read_bytes(), b"theirs")


if __name__ == "__main__":
    unittest.main()
