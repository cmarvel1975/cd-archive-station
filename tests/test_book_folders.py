"""Book folders (0.22.0): books can be filed in a folder of the Book Library (library/books/<Folder>/<Book>/), named
after the search words by default, so 40 BattleTech books are not mixed in with everything else. A book can be moved
to another folder, and the Book Library lists each folder as its own group."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import books


class FolderNameTests(unittest.TestCase):
    def test_search_words_become_a_folder_name(self):
        self.assertEqual(books.folder_name("battletech"), "Battletech")
        self.assertEqual(books.folder_name("BattleTech"), "BattleTech")
        self.assertEqual(books.folder_name("  game manual "), "Game_Manual")
        self.assertEqual(books.folder_name("tax forms / 1990"), "Tax_Forms_1990")

    def test_nothing_usable_is_no_folder(self):
        self.assertEqual(books.folder_name(""), "")
        self.assertEqual(books.folder_name("../.."), "")
        self.assertEqual(books.folder_name(None), "")

    def test_a_long_name_is_cut(self):
        self.assertLessEqual(len(books.folder_name("word " * 40)), 40)


class FolderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name, "books")
        self.n = 0

    def tearDown(self):
        self.temp.cleanup()

    def add(self, title, folder="", item=None):
        self.n += 1
        dl = Path(self.temp.name, f"dl{self.n}")
        dl.mkdir()
        (dl / "b.pdf").write_bytes(b"%PDF-1.4 " + title.encode())
        meta = {"title": title, "item": item or f"item{self.n}", "book": "b", "source": "https://archive.org/details/x"}
        return books.add(str(self.root), str(dl), [{"name": "b.pdf", "format": "PDF"}], meta, into=folder)

    def test_a_book_goes_into_its_folder(self):
        b = self.add("TRO 3025", "BattleTech")
        self.assertEqual(b["package"], "BattleTech/TRO_3025")
        self.assertTrue((self.root / "BattleTech" / "TRO_3025" / "b.pdf").is_file())
        lib = books.library(str(self.root))
        self.assertEqual([(x["package"], x["folder"]) for x in lib], [("BattleTech/TRO_3025", "BattleTech")])

    def test_books_without_a_folder_still_work(self):
        b = self.add("Dogs")
        self.assertEqual(b["package"], "Dogs")
        self.assertEqual(books.library(str(self.root))[0]["folder"], "")

    def test_the_library_lists_every_folder(self):
        self.add("TRO 3025", "BattleTech")
        self.add("TRO 3050", "BattleTech")
        self.add("Dogs")
        self.add("Cats", "Pets")
        lib = books.library(str(self.root))
        self.assertEqual(sorted(x["package"] for x in lib),
                         ["BattleTech/TRO_3025", "BattleTech/TRO_3050", "Dogs", "Pets/Cats"])
        self.assertEqual(books.folders(str(self.root)), ["BattleTech", "Pets"])

    def test_the_same_book_in_another_folder_is_still_refused(self):
        self.add("TRO 3025", "BattleTech", item="tro")
        with self.assertRaisesRegex(ValueError, "already in your Book Library"):
            self.add("TRO 3025", "Other", item="tro")

    def test_files_of_a_book_in_a_folder_can_be_opened(self):
        self.add("TRO 3025", "BattleTech")
        self.assertTrue(books.book_file(str(self.root), "BattleTech/TRO_3025", "b.pdf"))
        self.assertIsNone(books.book_file(str(self.root), "BattleTech/../TRO_3025", "b.pdf"))
        self.assertIsNone(books.book_file(str(self.root), "a/b/c", "b.pdf"))

    def test_a_folder_that_is_also_a_book_name_does_not_mix_them(self):
        self.add("BattleTech")                      # a book called BattleTech, not in a folder
        b = self.add("TRO 3025", "BattleTech")
        self.assertNotEqual(b["package"].split("/")[0], "BattleTech")
        self.assertEqual(len(books.library(str(self.root))), 2)

    def test_move_to_another_folder(self):
        self.add("TRO 3025")
        p = books.move(str(self.root), "TRO_3025", "BattleTech")
        self.assertEqual(p, "BattleTech/TRO_3025")
        self.assertEqual(books.library(str(self.root))[0]["package"], "BattleTech/TRO_3025")
        p = books.move(str(self.root), p, "")
        self.assertEqual(p, "TRO_3025")
        self.assertEqual(books.folders(str(self.root)), ["BattleTech"])   # the folder stays, empty, until removed

    def test_move_keeps_both_books_with_the_same_name(self):
        self.add("TRO 3025", "BattleTech")
        self.add("TRO 3025")
        p = books.move(str(self.root), "TRO_3025", "BattleTech")
        self.assertEqual(p, "BattleTech/TRO_3025_2")
        self.assertEqual(len(books.library(str(self.root))), 2)

    def test_move_refuses_what_is_not_a_book(self):
        with self.assertRaises(ValueError):
            books.move(str(self.root), "../x", "BattleTech")

    def test_deleting_the_last_book_keeps_its_folder(self):
        self.add("TRO 3025", "BattleTech")
        books.delete(str(self.root), "BattleTech/TRO_3025")
        self.assertEqual(books.library(str(self.root)), [])
        self.assertEqual(books.folders(str(self.root)), ["BattleTech"])

    def test_make_a_folder_before_any_book_is_in_it(self):
        self.assertEqual(books.make_folder(str(self.root), "battle tech"), "Battle_Tech")
        self.assertEqual(books.folders(str(self.root)), ["Battle_Tech"])
        with self.assertRaises(ValueError):
            books.make_folder(str(self.root), "../")

    def test_only_an_empty_folder_can_be_removed(self):
        self.add("TRO 3025", "BattleTech")
        with self.assertRaisesRegex(ValueError, "Only an empty folder"):
            books.remove_folder(str(self.root), "BattleTech")
        books.delete(str(self.root), "BattleTech/TRO_3025")
        books.remove_folder(str(self.root), "BattleTech")
        self.assertEqual(books.folders(str(self.root)), [])

    def test_a_book_is_never_listed_as_a_folder(self):
        self.add("Dogs")
        self.assertEqual(books.folders(str(self.root)), [])

    def test_a_made_pdf_goes_into_a_book_in_a_folder(self):
        self.add("TRO 3025", "BattleTech")
        d = self.root / "BattleTech" / "TRO_3025"
        (d / "made.pdf").write_bytes(b"%PDF-1.4 made")
        books.add_made(str(self.root), "BattleTech/TRO_3025", str(d / "made.pdf"), "PDF", "b.epub")
        self.assertIn("made.pdf", [f["file"] for f in books.library(str(self.root))[0]["files"]])


class QueueFolderTests(unittest.TestCase):
    """The folder picked on Internet Archive Search goes with the download through the queue."""

    def setUp(self):
        import iaget
        import station_ui
        import dlqueue
        self.ui = station_ui
        self.temp = tempfile.TemporaryDirectory()
        self.lib = self.temp.name
        self.q = dlqueue.Queue(os.path.join(self.temp.name, "q.json"))

        def fake_download(identifier, disc, folder, progress=None, cancelled=None, **kw):
            for f in disc["files"]:
                p = os.path.join(folder, *f["name"].split("/"))
                os.makedirs(os.path.dirname(p), exist_ok=True)
                Path(p).write_bytes(b"%PDF-1.4 x")
            return folder
        self.it = {"id": "tro3025", "title": "Technical Readout 3025", "url": "https://archive.org/details/tro3025",
                   "discs": [], "videos": [], "cover": False,
                   "books": [{"name": "tro3025", "path": "tro3025", "size": 10,
                              "files": [{"name": "tro3025.pdf", "size": 10, "sha1": "", "format": "PDF"}]}]}
        self.p = [patch.object(station_ui, "library_root", return_value=self.lib),
                  patch.object(station_ui, "get_secret", return_value=""),
                  patch.object(station_ui, "dlq", return_value=self.q),
                  patch.object(station_ui, "dl_kick", return_value=None),
                  patch.object(iaget, "download", side_effect=fake_download),
                  patch.object(iaget, "item", return_value=self.it)]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()
        self.temp.cleanup()

    def test_download_with_a_folder_files_the_book_there(self):
        ok, msg = self.ui.ia_op({"op": "download", "kind": "book", "id": "tro3025", "disc": "tro3025",
                                    "title": "TRO 3025", "folder": "battletech"})
        self.assertTrue(ok, msg)
        j = self.q.next()
        self.assertEqual(j["folder"], "Battletech")
        self.ui._dl_run(j, check=lambda p: {"ok": True, "verdict": "clean"})
        ok, lib = self.ui.book_op({"op": "list"})
        self.assertEqual([b["package"] for b in lib["books"]], ["Battletech/TRO_3025"])
        self.assertEqual(lib["folders"], ["Battletech"])

    def test_getall_carries_the_folder(self):
        ok, msg = self.ui.ia_op({"op": "getall", "id": "tro3025", "folder": "BattleTech"})
        self.assertTrue(ok, msg)
        self.assertEqual(self.q.next()["folder"], "BattleTech")

    def test_folder_ops_and_the_chosen_folder_is_kept(self):
        with patch.object(self.ui, "save_cfg") as save, patch.object(self.ui, "cfg", return_value={}):
            ok, r = self.ui.book_op({"op": "newfolder", "name": "BattleTech"})
            self.assertTrue(ok, r)
            self.assertEqual(r["folder"], "BattleTech")
            self.assertEqual(save.call_args[0][0]["book_folder"], "BattleTech")
        with patch.object(self.ui, "cfg", return_value={"book_folder": "BattleTech"}):
            ok, lib = self.ui.book_op({"op": "list"})
            self.assertEqual((lib["folders"], lib["folder"]), (["BattleTech"], "BattleTech"))
        with patch.object(self.ui, "save_cfg"), patch.object(self.ui, "cfg", return_value={"book_folder": "BattleTech"}):
            ok, r = self.ui.book_op({"op": "rmfolder", "name": "BattleTech"})
            self.assertTrue(ok, r)
            self.assertEqual(self.ui.book_op({"op": "list"})[1]["folder"], "")

    def test_move_op(self):
        self.ui.ia_op({"op": "download", "kind": "book", "id": "tro3025", "disc": "tro3025", "title": "TRO 3025"})
        self.ui._dl_run(self.q.next(), check=lambda p: {"ok": True, "verdict": "clean"})
        ok, r = self.ui.book_op({"op": "move", "package": "TRO_3025", "folder": "BattleTech"})
        self.assertTrue(ok, r)
        self.assertEqual([b["package"] for b in self.ui.book_op({"op": "list"})[1]["books"]], ["BattleTech/TRO_3025"])

    def test_a_shared_book_keeps_its_folder_name(self):
        import network
        self.assertTrue(network.valid_package("books/BattleTech/TRO_3025"))
        self.assertFalse(network.valid_package("books/BattleTech/x/y"))
        self.assertFalse(network.valid_package("books/../x"))


if __name__ == "__main__":
    unittest.main()
