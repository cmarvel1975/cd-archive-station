"""Every library can delete what it holds (owner 12-23: "make sure library items of all kinds can be deleted").
Discs: tests/test_delete_game.py and the copy delete tests; books: tests/test_books.py; movies (and unfinished movies,
whose saved original was never made into an MP4) here."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import movies
import station_ui


class MovieDeleteTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.lib = self.temp.name
        self.root = os.path.join(self.lib, "movies")
        for n, done in ((1, True), (2, True), (3, False)):
            d = Path(self.root, "Home_Video", f"Disc_{n:02d}")
            (d / "original").mkdir(parents=True)
            (d / "original" / "VTS_01_1.VOB").write_bytes(b"x" * 10)
            if done:
                (d / "movie").mkdir()
                (d / "movie" / f"Home_Video_Disc_{n:02d}.mp4").write_bytes(b"mp4")
                (d / "movie.json").write_text(json.dumps({"title": "Home Video", "movies": []}), encoding="utf-8")
        art = Path(self.lib, "artwork", "movies", "Home_Video")
        art.mkdir(parents=True)
        (art / "cover.jpg").write_bytes(b"jpg")
        self.p = patch.object(station_ui, "library_root", return_value=self.lib)
        self.p.start()

    def tearDown(self):
        self.p.stop()
        self.temp.cleanup()

    def test_one_disc_is_deleted_and_the_others_stay(self):
        ok, msg = station_ui.movie_op({"op": "delete", "package": "Home_Video", "disc": 1})
        self.assertTrue(ok, msg)
        self.assertFalse(os.path.exists(os.path.join(self.root, "Home_Video", "Disc_01")))
        self.assertEqual([x["disc"] for x in movies.library(self.root)[0]["discs"]], [2])
        self.assertTrue(os.path.isfile(os.path.join(self.lib, "artwork", "movies", "Home_Video", "cover.jpg")))

    def test_an_unfinished_disc_can_be_deleted(self):
        ok, _ = station_ui.movie_op({"op": "delete", "package": "Home_Video", "disc": 3})
        self.assertTrue(ok)
        self.assertEqual(movies.unfinished(self.root), [])

    def test_deleting_the_last_disc_removes_the_movie_and_its_cover(self):
        for n in (1, 2, 3):
            self.assertTrue(station_ui.movie_op({"op": "delete", "package": "Home_Video", "disc": n})[0])
        self.assertFalse(os.path.exists(os.path.join(self.root, "Home_Video")))
        self.assertFalse(os.path.exists(os.path.join(self.lib, "artwork", "movies", "Home_Video")))

    def test_whole_movie_delete(self):
        ok, _ = station_ui.movie_op({"op": "delete", "package": "Home_Video"})
        self.assertTrue(ok)
        self.assertFalse(os.path.exists(os.path.join(self.root, "Home_Video")))

    def test_bad_names_and_missing_discs_are_refused(self):
        for d in ({"package": "..", "disc": 1}, {"package": "Home_Video/../x", "disc": 1}, {"package": "Nope", "disc": 1},
                  {"package": "Home_Video", "disc": 9}, {"package": "Home_Video", "disc": "x"}):
            ok, _ = station_ui.movie_op(dict(d, op="delete"))
            self.assertFalse(ok, d)
        self.assertEqual(len(movies.library(self.root)[0]["discs"]), 2)

    def test_a_movie_being_made_is_not_deleted(self):
        with patch.dict(station_ui.MOVIE_STATE, {"stage": "working", "package": "Home_Video", "disc": 3}):
            ok, msg = station_ui.movie_op({"op": "delete", "package": "Home_Video", "disc": 3})
            self.assertFalse(ok)
            self.assertIn("being made", msg)
            ok, msg = station_ui.movie_op({"op": "delete", "package": "Home_Video"})
            self.assertFalse(ok)
        self.assertTrue(os.path.isdir(os.path.join(self.root, "Home_Video", "Disc_03")))


class EveryLibraryPageHasDeleteTests(unittest.TestCase):
    def test_each_library_page_offers_delete(self):
        html = Path(__file__).resolve().parents[1].joinpath("src", "ui", "index.html").read_text(encoding="utf-8")
        for marker in ("/api/delete_game", "data-bkdel", "data-mvdel", "data-mvunfdel"):
            self.assertIn(marker, html)


class DiscDeleteTakesItsMusicTests(unittest.TestCase):
    def test_deleting_every_copy_of_a_disc_removes_its_music_copy_too(self):
        with tempfile.TemporaryDirectory() as lib, patch.object(station_ui, "library_root", return_value=lib):
            for c in ("original", "music"):
                for n in (1, 2):
                    Path(lib, c, "Gunlok", f"Disc_{n:02d}").mkdir(parents=True)
                    Path(lib, c, "Gunlok", f"Disc_{n:02d}", "x").write_bytes(b"x")
            with patch.object(station_ui, "copy_root", side_effect=lambda c: os.path.join(lib, c)):
                station_ui.delete_copies("Gunlok", "2", "all")
            self.assertFalse(os.path.exists(os.path.join(lib, "music", "Gunlok", "Disc_02")))
            self.assertTrue(os.path.isdir(os.path.join(lib, "music", "Gunlok", "Disc_01")))
            with patch.object(station_ui, "copy_root", side_effect=lambda c: os.path.join(lib, c)):
                station_ui.delete_copies("Gunlok", "2", "original")      # one copy only: music of disc 1 untouched
            self.assertTrue(os.path.isdir(os.path.join(lib, "music", "Gunlok", "Disc_01")))


if __name__ == "__main__":
    unittest.main()
