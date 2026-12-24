"""Book library (0.18.0): books downloaded from archive.org are kept in library/books/<Book>/ with book.json, listed on
the Book Library page, read in the app (PDF) or opened with the PC's own reader (EPUB)."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import books


class BookLibraryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name, "books")
        self.dl = Path(self.temp.name, "dl")
        (self.dl / "1. Into the Wild").mkdir(parents=True)
        (self.dl / "1. Into the Wild" / "Into the Wild.pdf").write_bytes(b"%PDF-1.4 book")
        (self.dl / "1. Into the Wild" / "Into the Wild.epub").write_bytes(b"PK epub")
        self.files = [{"name": "1. Into the Wild/Into the Wild.pdf", "format": "PDF"},
                      {"name": "1. Into the Wild/Into the Wild.epub", "format": "EPUB"}]
        self.meta = {"title": "Into the Wild", "author": "Erin Hunter", "year": "2003", "subjects": ["cats"],
                     "language": "eng", "source": "https://archive.org/details/warriors", "item": "warriors",
                     "book": "1. Into the Wild/Into the Wild", "license": "", "description": "Cats."}

    def tearDown(self):
        self.temp.cleanup()

    def add(self, **kw):
        return books.add(str(self.root), str(self.dl), self.files, dict(self.meta, **kw))

    def test_a_book_is_filed_with_its_record(self):
        b = self.add()
        self.assertEqual(b["package"], "Into_the_Wild")
        d = self.root / "Into_the_Wild"
        self.assertEqual((d / "Into the Wild.pdf").read_bytes(), b"%PDF-1.4 book")
        self.assertTrue((d / "Into the Wild.epub").is_file())
        rec = json.loads((d / "book.json").read_text(encoding="utf-8"))
        self.assertEqual(rec["author"], "Erin Hunter")
        self.assertEqual([f["format"] for f in rec["files"]], ["PDF", "EPUB"])
        self.assertEqual(len(rec["files"][0]["sha256"]), 64)
        self.assertFalse((self.dl / "1. Into the Wild" / "Into the Wild.pdf").exists())

    def test_the_library_lists_books_with_what_can_be_read(self):
        self.add()
        lib = books.library(str(self.root))
        self.assertEqual(len(lib), 1)
        self.assertEqual(lib[0]["title"], "Into the Wild")
        self.assertEqual(lib[0]["read"], "Into the Wild.pdf")
        self.assertEqual([f["format"] for f in lib[0]["files"]], ["PDF", "EPUB"])

    def test_the_same_book_twice_is_refused(self):
        self.add()
        with self.assertRaisesRegex(ValueError, "already in your Book Library"):
            self.add()

    def test_another_book_with_the_same_title_gets_its_own_folder(self):
        self.add()
        (self.dl / "1. Into the Wild" / "Into the Wild.pdf").write_bytes(b"%PDF other")
        b = books.add(str(self.root), str(self.dl), self.files[:1], dict(self.meta, item="other-item"))
        self.assertEqual(b["package"], "Into_the_Wild_2")

    def test_a_pdf_that_is_not_a_pdf_is_not_offered_for_reading_in_the_app(self):
        (self.dl / "1. Into the Wild" / "Into the Wild.pdf").write_bytes(b"<html><script>")
        self.add()
        self.assertIsNone(books.library(str(self.root))[0]["read"])

    def test_book_file_stays_inside_the_book_folder(self):
        self.add()
        self.assertTrue(books.book_file(str(self.root), "Into_the_Wild", "Into the Wild.pdf"))
        for pkg, f in (("Into_the_Wild", "../../x"), ("..", "book.json"), ("Into_the_Wild", "book.json"),
                       ("Nope", "Into the Wild.pdf"), ("Into_the_Wild", "missing.pdf")):
            self.assertIsNone(books.book_file(str(self.root), pkg, f), (pkg, f))

    def test_delete_removes_the_book(self):
        self.add()
        books.delete(str(self.root), "Into_the_Wild")
        self.assertEqual(books.library(str(self.root)), [])
        with self.assertRaises(ValueError):
            books.delete(str(self.root), "../x")


class BookAndVideoDownloadTests(unittest.TestCase):
    """The Internet Archive Search page files a book in the Book Library and an MP4 in the Movie Library."""

    def setUp(self):
        from unittest.mock import patch
        import iaget
        import station_ui
        self.ui = station_ui
        self.temp = tempfile.TemporaryDirectory()
        self.lib = self.temp.name

        def fake_download(identifier, disc, folder, progress=None, cancelled=None, **kw):
            for f in disc["files"]:
                p = os.path.join(folder, *f["name"].split("/"))
                os.makedirs(os.path.dirname(p), exist_ok=True)
                Path(p).write_bytes(b"%PDF-1.4 x" if p.endswith(".pdf") else b"JPEG" if p.endswith(".jpg") else b"data")
            return os.path.join(folder, *disc["files"][0]["name"].split("/"))
        self.p = [patch.object(station_ui, "library_root", return_value=self.lib),
                  patch.object(station_ui, "get_secret", return_value=""),
                  patch.object(iaget, "download", side_effect=fake_download)]
        for x in self.p:
            x.start()
        self.it = {"id": "dogsofallnations00masorich", "title": "Dogs of all nations", "author": "Mason, Walter Esplin",
                   "year": "1915", "subjects": ["Dogs"], "language": "eng", "license": "", "description": "",
                   "url": "https://archive.org/details/dogsofallnations00masorich", "cover": True}
        self.book = {"name": "dogsofallnations", "path": "dogsofallnations", "size": 20,
                     "files": [{"name": "dogsofallnations.pdf", "size": 10, "sha1": "", "format": "PDF"},
                               {"name": "dogsofallnations.epub", "size": 10, "sha1": "", "format": "EPUB"}]}
        self.clean = lambda p: {"ok": True, "verdict": "clean"}

    def tearDown(self):
        for x in self.p:
            x.stop()
        self.temp.cleanup()

    def test_a_book_goes_to_the_book_library_with_its_cover(self):
        r = self.ui.ia_book(self.it, self.book, "Dogs of all nations", check=self.clean)
        self.assertEqual(r["package"], "Dogs_of_all_nations")
        ok, lib = self.ui.book_op({"op": "list"})
        self.assertTrue(ok)
        b = lib["books"][0]
        self.assertEqual((b["title"], b["author"], b["read"], b["cover"]),
                         ("Dogs of all nations", "Mason, Walter Esplin", "dogsofallnations.pdf", True))
        self.assertFalse(os.path.exists(os.path.join(self.lib, "downloads", "archive.org", self.it["id"])))

    def test_a_book_with_a_virus_is_not_added(self):
        with self.assertRaisesRegex(RuntimeError, "Refused"):
            self.ui.ia_book(self.it, self.book, "Dogs", check=lambda p: {"ok": False, "verdict": "ClamAV found a threat"})
        self.assertEqual(self.ui.book_op({"op": "list"})[1]["books"], [])

    def test_an_mp4_goes_to_the_movie_library(self):
        import movies
        video = {"name": "film.mp4", "size": 4, "files": [{"name": "film.mp4", "size": 4, "sha1": ""}]}
        meta = self.ui.ia_video(dict(self.it, title="Night of the Living Dead"), video, "Night of the Living Dead", 1,
                                check=self.clean)
        self.assertEqual(meta["movies"][0]["file"], "Night_of_the_Living_Dead_Disc_01.mp4")
        lib = movies.library(os.path.join(self.lib, "movies"))
        self.assertEqual([(p["title"], len(p["discs"])) for p in lib], [("Night of the Living Dead", 1)])
        with self.assertRaisesRegex(ValueError, "already"):
            self.ui.ia_video(self.it, video, "Night of the Living Dead", 1, check=self.clean)

    def test_open_and_delete_only_touch_books(self):
        self.ui.ia_book(self.it, self.book, "Dogs", check=self.clean)
        from unittest.mock import patch
        with patch.object(self.ui.hostos, "open_path") as op:
            ok, _ = self.ui.book_op({"op": "open", "package": "Dogs", "file": "dogsofallnations.epub"})
            self.assertTrue(ok)
            self.assertTrue(op.call_args[0][0].endswith("dogsofallnations.epub"))
            ok, _ = self.ui.book_op({"op": "open", "package": "Dogs", "file": "../../../etc/passwd".replace("passwd", "hosts")})
            self.assertFalse(ok)
        ok, _ = self.ui.book_op({"op": "delete", "package": "Dogs"})
        self.assertTrue(ok)
        self.assertEqual(self.ui.book_op({"op": "list"})[1]["books"], [])


if __name__ == "__main__":
    unittest.main()
