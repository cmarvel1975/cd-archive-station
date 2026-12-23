"""Books and the music of audio CDs can be shared with friends, the same as games and movies.

A book in the Book Library is offered as one item ("book": its PDF/EPUB, cover and book.json) and lands in
the friend's Book Library. A disc whose music was saved as FLAC also offers that copy ("music"), which lands
in the friend's music folder for the same game and disc."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import network  # noqa: E402
import share  # noqa: E402
import station_ui  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.lib = Path(self.tmp.name, "lib")
        self.lib.mkdir()
        for p in (mock.patch.object(station_ui, "library_root", return_value=str(self.lib)),
                  mock.patch.object(station_ui, "movies_root", return_value=str(self.lib / "movies"))):
            p.start()
            self.addCleanup(p.stop)

    def book(self, root, pkg="Technical_Readout_3024", title="Technical Readout 3024"):
        d = Path(root, pkg)
        d.mkdir(parents=True)
        (d / "tro3024.pdf").write_bytes(b"%PDF-1.4 hello")
        (d / "book.json").write_text(json.dumps({"title": title, "item": "tro3024", "book": "tro3024.pdf",
                                                 "source": "archive.org",
                                                 "files": [{"file": "tro3024.pdf", "format": "PDF", "size": 14}]}))
        return d


class CatalogueTests(Base):
    def test_books_are_offered(self):
        self.book(self.lib / "books")
        with mock.patch.object(station_ui, "library", return_value=[]):
            cat = station_ui.share_catalogue()
        b = next(p for p in cat if p.get("kind") == "book")
        self.assertEqual(b["package"], "books/Technical_Readout_3024")
        self.assertEqual(b["title"], "Technical Readout 3024")
        self.assertEqual(list(b["discs"][0]["copies"]), ["book"])
        self.assertGreater(b["discs"][0]["sizes"]["book"], 0)

    def test_a_disc_with_flac_music_offers_it(self):
        img = self.lib / "original" / "Quake" / "Disc_01"
        img.mkdir(parents=True)
        (img / "Quake_Disc_01.bin").write_bytes(b"x" * 100)
        mus = self.lib / "music" / "Quake" / "Disc_01"
        mus.mkdir(parents=True)
        (mus / "music.json").write_text("{}")
        (mus / "02 - Aftermath.flac").write_bytes(b"f" * 50)
        game = {"package": "Quake", "title": "Quake", "state": "COMPLETE",
                "discs": [{"disc_number": "1", "verification_status": "VERIFIED"}]}
        info = {"status": "VERIFIED", "copies": {"original": {"dir": str(img), "size": 100}}}
        with mock.patch.object(station_ui, "library", return_value=[game]), \
                mock.patch.object(station_ui, "disc_info", return_value=info):
            cat = station_ui.share_catalogue()
        d = next(p for p in cat if p["package"] == "Quake")["discs"][0]
        self.assertEqual(sorted(d["copies"]), ["music", "original"])
        self.assertEqual(d["copies"]["music"], str(mus))

    def test_the_share_and_the_friend_side_accept_the_new_copies(self):
        self.assertIn("book", share.COPIES)
        self.assertIn("music", share.COPIES)
        self.assertIn("book", network.COPY_NAMES)
        self.assertIn("music", network.COPY_NAMES)
        self.assertTrue(network.valid_package("books/Technical_Readout_3024"))
        self.assertFalse(network.valid_package("books/../x"))


class FilingTests(Base):
    def test_a_friends_book_lands_in_the_book_library(self):
        got = self.book(self.tmp.name, pkg="download")
        r = station_ui.network_file({"package": "books/Technical_Readout_3024", "disc": 1, "copy": "book", "kind": "book",
                                     "title": "Technical Readout 3024", "friend_name": "Digi"}, str(got))
        self.assertEqual(r["status"], "DONE")
        dest = self.lib / "books" / "Technical_Readout_3024"
        self.assertTrue((dest / "tro3024.pdf").is_file())
        meta = json.loads((dest / "book.json").read_text())
        self.assertIn("Digi", meta["source"])
        import books
        self.assertEqual([b["title"] for b in books.library(str(self.lib / "books"))], ["Technical Readout 3024"])

    def test_the_same_book_twice_is_refused(self):
        self.book(self.lib / "books")
        got = self.book(self.tmp.name, pkg="download")
        with self.assertRaises(ValueError) as e:
            station_ui.network_file({"package": "books/Technical_Readout_3024", "disc": 1, "copy": "book", "kind": "book",
                                     "title": "Technical Readout 3024", "friend_name": "Digi"}, str(got))
        self.assertIn("already in your Book Library", str(e.exception))
        self.assertTrue(got.exists())

    def test_a_folder_without_book_json_is_not_filed(self):
        got = Path(self.tmp.name, "download")
        got.mkdir()
        (got / "x.pdf").write_bytes(b"%PDF")
        with self.assertRaises(ValueError):
            station_ui.network_file({"package": "books/X", "disc": 1, "copy": "book", "kind": "book",
                                     "title": "X", "friend_name": "Digi"}, str(got))

    def test_a_friends_music_lands_in_the_music_folder(self):
        got = Path(self.tmp.name, "download")
        got.mkdir()
        (got / "music.json").write_text("{}")
        (got / "02.flac").write_bytes(b"f")
        self.assertFalse(station_ui.have_local("Quake", 1, "music"))
        r = station_ui.network_file({"package": "Quake", "disc": 1, "copy": "music", "kind": "game",
                                     "title": "Quake", "friend_name": "Digi"}, str(got))
        self.assertEqual(r["status"], "DONE")
        self.assertTrue((self.lib / "music" / "Quake" / "Disc_01" / "02.flac").is_file())
        self.assertTrue(station_ui.have_local("Quake", 1, "music"))


if __name__ == "__main__":
    unittest.main()
