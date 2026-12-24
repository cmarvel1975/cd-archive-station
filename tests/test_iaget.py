"""Internet Archive disc search page: search by content type and OS, list an item's disc images, download one
(resumable, SHA-1 checked against archive.org's own list) before it goes into the library like a downloaded game."""
import hashlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import iaget


def doc(i, title, **kw):
    return {"identifier": i, "title": title, "year": kw.get("year", "1999"), "item_size": kw.get("size", 700 << 20),
            "downloads": kw.get("downloads", 10), "licenseurl": kw.get("lic"), **({"access-restricted-item": "true"}
                                                                                  if kw.get("restricted") else {})}


class QueryTests(unittest.TestCase):
    def test_games_for_windows(self):
        q = iaget.build_query("games", "windows", "")
        self.assertIn("mediatype:software", q)
        self.assertIn('format:("ISO Image" OR "Cue Sheet")', q)
        self.assertIn("-access-restricted-item:true", q)
        self.assertIn("windows", q.lower())
        self.assertIn("game", q.lower())

    def test_movies_and_music_use_their_own_media_type(self):
        self.assertIn("mediatype:movies", iaget.build_query("movies", "any", ""))
        self.assertIn("mediatype:audio", iaget.build_query("music", "any", ""))

    def test_any_os_adds_no_os_words(self):
        self.assertNotIn("linux", iaget.build_query("games", "any", "").lower())

    def test_words_search_the_title_and_cannot_inject_fields(self):
        q = iaget.build_query("games", "any", 'quake) OR mediatype:(texts')
        self.assertIn("title:(quake AND mediatype AND texts)", q)
        self.assertNotIn("mediatype:(texts", q)
        self.assertNotIn("OR mediatype", q)

    def test_unknown_choices_are_refused(self):
        with self.assertRaises(ValueError):
            iaget.build_query("warez", "any", "")
        with self.assertRaises(ValueError):
            iaget.build_query("games", "amiga500", "")

    def test_choices_list_for_the_page(self):
        c = iaget.choices()
        self.assertEqual([x["id"] for x in c["content"]][:2], ["games", "applications"])
        self.assertIn("linux", [x["id"] for x in c["os"]])
        self.assertIn("any", [x["id"] for x in c["os"]])


class SearchTests(unittest.TestCase):
    def test_results_are_read_and_cracks_and_lending_items_are_left_out(self):
        docs = [doc("pharaoh_202104", "Pharaoh ISO", downloads=500), doc("x-crack", "Some Game + Crack"),
                doc("y-keygen", "Office Keygen"), doc("cod", "Call of Duty", restricted=True),
                doc("sita", "Sita Sings the Blues", lic="http://creativecommons.org/publicdomain/zero/1.0/")]
        with patch.object(iaget, "_get_json", return_value={"response": {"numFound": 5, "docs": docs}}) as g:
            r = iaget.search("games", "windows", "", page=2)
        url = g.call_args[0][0]
        self.assertIn("advancedsearch.php", url)
        self.assertIn("page=2", url)
        self.assertEqual([x["id"] for x in r["results"] if not x.get("left_out")], ["pharaoh_202104", "sita"])
        self.assertEqual(r["total"], 5)
        self.assertEqual(r["results"][0]["url"], "https://archive.org/details/pharaoh_202104")
        self.assertEqual(r["results"][4]["license"], "Public domain (CC0)")
        self.assertEqual(r["hidden"], 3)


FILES = [
    {"name": "Quake2.bin", "size": "1000", "sha1": "a" * 40, "format": "Unknown", "source": "original"},
    {"name": "Quake2.cue", "size": "70", "sha1": "b" * 40, "format": "Cue Sheet", "source": "original"},
    {"name": "Quake3.iso", "size": "2048", "sha1": "c" * 40, "format": "ISO Image", "source": "original"},
    {"name": "Game (Disc 2) (Track 01).bin", "size": "500", "sha1": "d" * 40, "source": "original"},
    {"name": "Game (Disc 2) (Track 02).bin", "size": "600", "sha1": "e" * 40, "source": "original"},
    {"name": "Game (Disc 2).cue", "size": "90", "sha1": "f" * 40, "format": "Cue Sheet", "source": "original"},
    {"name": "cover.png", "size": "9", "sha1": "0" * 40, "format": "PNG", "source": "original"},
    {"name": "Quake3.iso_meta.txt", "size": "9", "source": "derivative"},
    {"name": "evil.torrent", "size": "9", "format": "Archive BitTorrent", "source": "metadata"},
]


class ItemTests(unittest.TestCase):
    def item(self, files=FILES, meta=None):
        d = {"metadata": {"title": "Ultimate Quake", "year": "2001", **(meta or {})}, "files": files}
        with patch.object(iaget, "_get_json", return_value=d):
            return iaget.item("Ultimate_Quake_Europe")

    def test_disc_images_are_grouped_iso_and_cue_with_its_bins(self):
        r = self.item()
        names = {d["name"]: [f["name"] for f in d["files"]] for d in r["discs"]}
        self.assertEqual(names["Quake3.iso"], ["Quake3.iso"])
        self.assertEqual(names["Quake2.cue"], ["Quake2.cue", "Quake2.bin"])
        self.assertEqual(names["Game (Disc 2).cue"], ["Game (Disc 2).cue", "Game (Disc 2) (Track 01).bin",
                                                      "Game (Disc 2) (Track 02).bin"])
        self.assertEqual(len(r["discs"]), 3)
        g = next(d for d in r["discs"] if d["name"] == "Game (Disc 2).cue")
        self.assertEqual(g["disc"], 2)
        self.assertEqual(g["size"], 1190)
        self.assertEqual(r["title"], "Ultimate Quake")

    def test_a_lending_only_item_is_refused(self):
        with self.assertRaisesRegex(RuntimeError, "borrowed"):
            self.item(meta={"access-restricted-item": "true"})

    def test_an_item_offering_cracks_is_refused_even_when_asked_for_by_name(self):
        with self.assertRaisesRegex(RuntimeError, "cracks"):
            self.item(meta={"title": "Some Game + Crack"})

    def test_an_item_id_that_is_not_an_archive_org_id_is_refused(self):
        for bad in ("../etc", "a/b", "", "x" * 200, "id?x=1"):
            with self.assertRaises(ValueError):
                iaget.item(bad)


class FakeResponse(io.BytesIO):
    def __init__(self, data, status=200, headers=None):
        super().__init__(data)
        self.status = status
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.dir = Path(self.temp.name)
        self.data = os.urandom(5000)
        self.disc = {"name": "Game.iso", "files": [{"name": "Game.iso", "size": len(self.data),
                                                    "sha1": hashlib.sha1(self.data).hexdigest()}]}
        self.requests = []

    def tearDown(self):
        self.temp.cleanup()

    def opener(self, data=None):
        data = self.data if data is None else data

        def op(req, timeout=None):
            self.requests.append(req)
            rng = req.headers.get("Range")
            if rng:
                start = int(rng.split("=")[1].split("-")[0])
                return FakeResponse(data[start:], 206, {"Content-Length": str(len(data) - start)})
            return FakeResponse(data, 200, {"Content-Length": str(len(data))})
        return op

    def flaky(self, fails, error):
        good = self.opener()
        n = [0]

        def op(req, timeout=None):
            n[0] += 1
            if n[0] <= fails:
                raise error
            return good(req, timeout)
        return op

    def test_a_server_that_does_not_answer_is_tried_again_and_the_file_still_comes(self):
        import urllib.error
        waits, tries = [], []
        err = urllib.error.URLError(TimeoutError(10060, "A connection attempt failed"))
        with patch.object(iaget, "_open", side_effect=self.flaky(2, err)), patch.object(iaget, "_sleep", side_effect=lambda w, c=None: waits.append(w)), \
                patch.object(iaget, "_get_json", return_value={}):
            p = iaget.download("Some_Item", self.disc, str(self.dir), on_retry=lambda *a: tries.append(a))
        self.assertEqual(Path(p).read_bytes(), self.data)
        self.assertEqual(len(waits), 2)
        self.assertEqual([t[1] for t in tries], [1, 2])

    def test_it_gives_up_after_the_last_try_and_says_so_plainly(self):
        import urllib.error
        err = urllib.error.URLError(TimeoutError(10060, "A connection attempt failed"))
        with patch.object(iaget, "_open", side_effect=self.flaky(99, err)), patch.object(iaget, "_sleep"):
            with self.assertRaises(RuntimeError) as e:
                iaget.download("Some_Item", self.disc, str(self.dir))
        self.assertIn("archive.org did not answer", str(e.exception))
        self.assertIn("Press Download again", str(e.exception))

    def test_many_small_files_come_several_at_a_time_from_every_server(self):
        files, data = [], {}
        for n in range(12):
            b = os.urandom(3000 + n)
            data[f"song{n}.mp3"] = b
            files.append({"name": f"song{n}.mp3", "size": len(b), "sha1": hashlib.sha1(b).hexdigest()})
        import threading
        import time as _t
        live, peak, hosts, lock = [0], [0], [], threading.Lock()

        def op(req, timeout=None):
            with lock:
                live[0] += 1
                peak[0] = max(peak[0], live[0])
                hosts.append(req.full_url.split("/")[2])
            _t.sleep(0.02)
            with lock:
                live[0] -= 1
            return FakeResponse(data[req.full_url.rsplit("/", 1)[1]])
        meta = {"workable_servers": ["ia800700.us.archive.org", "ia600700.us.archive.org"], "dir": "/27/items/Some_Item"}
        got = []
        with patch.object(iaget, "_open", side_effect=op), patch.object(iaget, "_get_json", return_value=meta):
            iaget.download("Some_Item", {"name": "x", "files": files}, str(self.dir), parallel=4, limit=0,
                           on_file=got.append)
        for f in files:
            self.assertEqual((self.dir / f["name"]).read_bytes(), data[f["name"]])
        self.assertEqual(sorted(got), sorted(f["name"] for f in files))
        self.assertGreater(peak[0], 1)
        self.assertGreaterEqual(len(set(hosts)), 2)

    def test_each_song_connection_shows_on_the_board_with_its_server(self):
        import dlconns
        files, data = [], {}
        for n in range(6):
            b = os.urandom(2000 + n)
            data[f"song{n}.mp3"] = b
            files.append({"name": f"song{n}.mp3", "size": len(b), "sha1": hashlib.sha1(b).hexdigest()})
        meta = {"workable_servers": ["ia800700.us.archive.org", "ia600700.us.archive.org"], "dir": "/27/items/Some_Item"}
        board = dlconns.Board()
        with patch.object(iaget, "_open", side_effect=lambda req, timeout=None: FakeResponse(data[req.full_url.rsplit("/", 1)[1]])), \
                patch.object(iaget, "_get_json", return_value=meta):
            iaget.download("Some_Item", {"name": "x", "files": files}, str(self.dir), parallel=3, limit=0, board=board)
        snap = board.snapshot()
        self.assertEqual(sorted(r["file"] for r in snap["conns"]), sorted(data))
        self.assertTrue(all(r["state"] == "done" and r["got"] == r["size"] for r in snap["conns"]))
        self.assertTrue({r["server"] for r in snap["conns"]} <= {"ia800700.us.archive.org", "ia600700.us.archive.org", "archive.org"})
        self.assertGreaterEqual(len({r["server"] for r in snap["conns"]}), 2)

    def test_a_dropped_song_connection_shows_as_lost_then_tried_again(self):
        import dlconns
        board, calls = dlconns.Board(), []

        def op(req, timeout=None):
            calls.append(req.full_url)
            if len(calls) == 1:
                raise TimeoutError("timed out")
            return FakeResponse(b"y" * 50)
        with patch.object(iaget, "_open", side_effect=op), patch.object(iaget, "_get_json", return_value={}), \
                patch.object(iaget, "_sleep", lambda *a: None):
            iaget.download("Some_Item", {"name": "x", "files": [{"name": "a.mp3", "size": 50, "sha1": ""}]},
                           str(self.dir), limit=0, board=board)
        states = [r["state"] for r in board.snapshot()["conns"]]
        self.assertEqual(states, ["failed", "done"])
        texts = [e["text"] for e in board.snapshot()["log"]]
        self.assertTrue(any(t.startswith("Lost") and "timed out" in t for t in texts))
        self.assertTrue(any("again in 5 seconds" in t for t in texts))

    def test_one_file_failing_stops_the_others_and_keeps_what_came(self):
        import urllib.error
        files = [{"name": f"s{n}.mp3", "size": 100, "sha1": ""} for n in range(6)]

        def op(req, timeout=None):
            if req.full_url.endswith("s3.mp3"):
                raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)
            return FakeResponse(b"x" * 100)
        with patch.object(iaget, "_open", side_effect=op), patch.object(iaget, "_get_json", return_value={}):
            with self.assertRaises(urllib.error.HTTPError):
                iaget.download("Some_Item", {"name": "x", "files": files}, str(self.dir), parallel=3, limit=0)

    def test_a_missing_file_is_not_tried_again(self):
        import urllib.error
        err = urllib.error.HTTPError("u", 404, "Not Found", {}, None)
        waits = []
        with patch.object(iaget, "_open", side_effect=self.flaky(99, err)), patch.object(iaget, "_sleep", side_effect=lambda w, c=None: waits.append(w)):
            with self.assertRaises(urllib.error.HTTPError):
                iaget.download("Some_Item", self.disc, str(self.dir))
        self.assertEqual(waits, [])

    def test_download_checks_the_sha1_and_returns_the_image(self):
        with patch.object(iaget, "_open", side_effect=self.opener()):
            p = iaget.download("Some_Item", self.disc, str(self.dir))
        self.assertEqual(Path(p).read_bytes(), self.data)
        self.assertEqual(self.requests[0].full_url, "https://archive.org/download/Some_Item/Game.iso")
        self.assertFalse(any(n.endswith(".part") for n in os.listdir(self.dir)))

    def test_a_wrong_sha1_is_refused_and_the_file_removed(self):
        with patch.object(iaget, "_open", side_effect=self.opener(b"x" * 5000)):
            with self.assertRaisesRegex(RuntimeError, "SHA-1"):
                iaget.download("Some_Item", self.disc, str(self.dir))
        self.assertEqual(os.listdir(self.dir), [])

    def test_a_cut_off_download_resumes_where_it_stopped(self):
        (self.dir / "Game.iso.part").write_bytes(self.data[:2000])
        with patch.object(iaget, "_open", side_effect=self.opener()):
            p = iaget.download("Some_Item", self.disc, str(self.dir))
        self.assertEqual(self.requests[0].headers.get("Range"), "bytes=2000-")
        self.assertEqual(Path(p).read_bytes(), self.data)

    def test_a_finished_file_is_not_downloaded_again(self):
        (self.dir / "Game.iso").write_bytes(self.data)
        with patch.object(iaget, "_open", side_effect=self.opener()):
            iaget.download("Some_Item", self.disc, str(self.dir))
        self.assertEqual(self.requests, [])

    def test_progress_is_reported(self):
        seen = []
        with patch.object(iaget, "_open", side_effect=self.opener()):
            iaget.download("Some_Item", self.disc, str(self.dir), progress=lambda got, total: seen.append((got, total)))
        self.assertEqual(seen[-1], (len(self.data), len(self.data)))

    def test_not_enough_free_space_is_refused_before_downloading(self):
        with patch.object(iaget.shutil, "disk_usage", return_value=(10, 10, 100)), \
                patch.object(iaget, "_open", side_effect=self.opener()):
            with self.assertRaisesRegex(RuntimeError, "free"):
                iaget.download("Some_Item", self.disc, str(self.dir))
        self.assertEqual(self.requests, [])

    def test_file_names_cannot_leave_the_download_folder(self):
        disc = {"name": "x", "files": [{"name": "../../evil.iso", "size": 1, "sha1": "a" * 40}]}
        with self.assertRaises(ValueError):
            iaget.download("Some_Item", disc, str(self.dir))
        for bad in ("game.torrent", "C:/x.iso", "a\\b.iso", "a//b.iso"):
            with self.assertRaises(ValueError):
                iaget.download("Some_Item", {"name": "x", "files": [{"name": bad, "size": 1, "sha1": "a" * 40}]}, str(self.dir))
        disc = {"name": "x", "files": [{"name": "game.torrent", "size": 1, "sha1": "a" * 40}]}
        with self.assertRaises(ValueError):
            iaget.download("Some_Item", disc, str(self.dir))

    def test_a_file_in_a_folder_of_the_item_keeps_its_folder(self):
        disc = {"name": "CD2/Game.iso", "files": [dict(self.disc["files"][0], name="CD2/Game.iso")]}
        with patch.object(iaget, "_open", side_effect=self.opener()):
            p = iaget.download("Some_Item", disc, str(self.dir))
        self.assertEqual(Path(p), self.dir / "CD2" / "Game.iso")
        self.assertEqual(self.requests[0].full_url, "https://archive.org/download/Some_Item/CD2/Game.iso")

    def test_cancel_stops_the_download_and_keeps_the_part_for_later(self):
        stop = {"n": 0}

        def cancelled():
            stop["n"] += 1
            return stop["n"] > 1
        with patch.object(iaget, "_open", side_effect=self.opener(self.data * 300)), patch.object(iaget, "BLOCK", 1000):
            disc = {"name": "Game.iso", "files": [{"name": "Game.iso", "size": len(self.data) * 300, "sha1": "a" * 40}]}
            with self.assertRaisesRegex(RuntimeError, "stopped"):
                iaget.download("Some_Item", disc, str(self.dir), cancelled=cancelled)
        self.assertTrue((self.dir / "Game.iso.part").is_file())


class BookAndVideoTests(unittest.TestCase):
    """0.18.0: the same page finds books (PDF, EPUB) and videos (MP4) and each goes to its own library."""

    def test_books_search_topics_in_titles_and_subjects(self):
        q = iaget.build_query("books", "any", "dogs")
        self.assertIn("mediatype:texts", q)
        self.assertIn('format:(PDF OR "Text PDF" OR "Image Container PDF" OR "Additional Text PDF" OR EPUB)', q)
        self.assertIn("(title:(dogs) OR subject:(dogs) OR description:(dogs))", q)
        self.assertNotIn("ISO Image", q)

    def test_the_list_names_documents_and_pdfs_too(self):
        c = {x["id"]: x for x in iaget.choices()["content"]}
        self.assertEqual(c["books"]["label"], "Books, documents and PDFs")
        self.assertEqual(iaget.BOOK_FORMATS["Image Container PDF"], "PDF")

    def test_books_ignore_the_operating_system(self):
        self.assertEqual(iaget.build_query("books", "windows", "cats"), iaget.build_query("books", "any", "cats"))

    def test_movies_find_disc_images_and_mp4_videos(self):
        q = iaget.build_query("movies", "any", "")
        self.assertIn('"ISO Image"', q)
        self.assertIn('"MPEG4"', q)
        self.assertIn('"h.264"', q)

    def test_choices_say_which_content_uses_the_os_list_and_where_it_goes(self):
        c = {x["id"]: x for x in iaget.choices()["content"]}
        self.assertTrue(c["games"]["os"])
        self.assertFalse(c["books"]["os"])
        self.assertEqual(c["books"]["library"], "Book library")
        self.assertEqual(c["games"]["library"], "Disc library")

    def item(self, files):
        with patch.object(iaget, "_get_json", return_value={"metadata": {"title": "Warriors", "creator": ["Erin Hunter"],
                                                                         "subject": ["cats"], "language": "eng"},
                                                            "files": files}):
            return iaget.item("warriors")

    def test_books_are_grouped_one_pdf_and_one_epub_each_originals_first(self):
        files = [
            {"name": "1. Into the Wild/Into the Wild.epub", "format": "EPUB", "source": "original", "size": "100", "sha1": "a" * 40},
            {"name": "1. Into the Wild/Into the Wild.pdf", "format": "Text PDF", "source": "derivative", "size": "200", "sha1": "b" * 40},
            {"name": "1. Into the Wild/Into the Wild_djvu.txt", "format": "DjVuTXT", "source": "derivative", "size": "9"},
            {"name": "dogs.pdf", "format": "Text PDF", "source": "original", "size": "300", "sha1": "c" * 40},
            {"name": "dogs.epub", "format": "EPUB", "source": "derivative", "size": "50", "sha1": "d" * 40},
            {"name": "dogs_lcp.epub", "format": "LCP Encrypted EPUB", "source": "derivative", "size": "50"},
            {"name": "__ia_thumb.jpg", "format": "Item Tile", "source": "original", "size": "5"},
        ]
        r = self.item(files)
        books = {b["name"]: b for b in r["books"]}
        self.assertEqual(sorted(books), ["Into the Wild", "dogs"])
        self.assertEqual([f["name"] for f in books["dogs"]["files"]], ["dogs.pdf", "dogs.epub"])
        self.assertEqual([f["format"] for f in books["Into the Wild"]["files"]], ["PDF", "EPUB"])
        self.assertEqual(books["dogs"]["size"], 350)
        self.assertEqual(r["author"], "Erin Hunter")
        self.assertTrue(r["cover"])
        self.assertEqual(r["discs"], [])

    def test_videos_are_mp4_files_originals_first(self):
        files = [
            {"name": "film.mp4", "format": "MPEG4", "source": "original", "size": "1000", "sha1": "a" * 40},
            {"name": "film.ogv", "format": "Ogg Video", "source": "derivative", "size": "900"},
            {"name": "film_512kb.mp4", "format": "512Kb MPEG4", "source": "derivative", "size": "300", "sha1": "b" * 40},
            {"name": "other.avi", "format": "Cinepack", "source": "original", "size": "10"},
            {"name": "other.mp4", "format": "h.264", "source": "derivative", "size": "20", "sha1": "c" * 40},
        ]
        r = self.item(files)
        self.assertEqual([v["name"] for v in r["videos"]], ["film.mp4", "other.mp4"])


class ArchivePageTests(unittest.TestCase):
    """The app's /api/archive: a download is virus checked and goes into the library like a downloaded game."""

    def setUp(self):
        import station_ui
        self.ui = station_ui
        self.temp = tempfile.TemporaryDirectory()
        self.lib = self.temp.name
        self.data = b"\0" * 4096
        self.disc = {"name": "Game.iso", "disc": None, "size": len(self.data),
                     "files": [{"name": "Game.iso", "size": len(self.data), "sha1": hashlib.sha1(self.data).hexdigest()}]}
        self.imported = []

        def fake_download(identifier, disc, folder, progress=None, cancelled=None, **kw):
            os.makedirs(folder, exist_ok=True)
            p = os.path.join(folder, disc["files"][0]["name"])
            Path(p).write_bytes(self.data)
            return p

        def fake_import(path, root, title=None, package=None, disc=None, log=print, progress=None):
            self.imported.append((path, title, package, disc, Path(path).read_bytes() == self.data))
            dest = os.path.join(root, package, f"Disc_{disc:02d}")
            os.makedirs(dest)
            return {"package": package, "title": title, "disc": disc, "dest": dest, "status": "IMPORTED",
                    "notes": "imported from ISO", "format": "ISO", "files": [], "image": "x.iso", "source": path,
                    "redump": ""}
        self.p = [patch.object(station_ui, "library_root", return_value=self.lib),
                  patch.object(station_ui, "copy_root", side_effect=lambda k: os.path.join(self.lib, k)),
                  patch.object(station_ui, "get_secret", return_value=""),
                  patch.object(iaget, "download", side_effect=fake_download),
                  patch("importer.do_import", side_effect=fake_import),
                  patch("importer.add_inventory_row", side_effect=lambda inv, fields, r, check=None: {"verification_status": r["status"]}),
                  patch("cdarchive.applog", return_value=None)]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()
        self.temp.cleanup()

    def folder(self):
        return Path(self.ui.ia_folder("Some_Item", "Game.iso"))

    def test_a_clean_download_is_added_to_the_library_and_the_download_folder_removed(self):
        r, st = self.ui.ia_file("Some_Item", self.disc, "Pharaoh", 1, check=lambda p: {"ok": True, "verdict": "clean"})
        self.assertEqual(st, "IMPORTED")
        self.assertEqual(self.imported[0][1:], ("Pharaoh", "Pharaoh", 1, True))
        self.assertIn("https://archive.org/details/Some_Item", r["notes"])
        self.assertFalse(self.folder().exists())
        self.assertTrue(Path(self.lib, "original", "Pharaoh", "Disc_01").is_dir())

    def test_a_file_with_a_virus_is_deleted_and_not_added(self):
        with self.assertRaisesRegex(RuntimeError, "Refused"):
            self.ui.ia_file("Some_Item", self.disc, "Pharaoh", 1,
                            check=lambda p: {"ok": False, "verdict": "Windows Defender found a threat"})
        self.assertEqual(self.imported, [])
        self.assertFalse(self.folder().exists())

    def test_a_file_that_could_not_be_checked_is_kept_for_later_and_not_added(self):
        with self.assertRaisesRegex(RuntimeError, "kept"):
            self.ui.ia_file("Some_Item", self.disc, "Pharaoh", 1,
                            check=lambda p: {"ok": False, "verdict": "could not be checked for viruses (no key)"})
        self.assertEqual(self.imported, [])
        self.assertTrue((self.folder() / "Game.iso").is_file())

    def test_the_download_op_takes_the_file_list_from_archive_org_not_from_the_page(self):
        with patch.object(iaget, "item", return_value={"id": "Some_Item", "title": "Pharaoh", "discs": [self.disc]}):
            ok, msg = self.ui.ia_op({"op": "download", "id": "Some_Item", "disc": "Other.iso"})
        self.assertFalse(ok)
        self.assertIn("not in the item", msg)

    def test_search_and_choices_go_through(self):
        ok, c = self.ui.ia_op({"op": "choices"})
        self.assertTrue(ok)
        self.assertIn("games", [x["id"] for x in c["content"]])
        with patch.object(iaget, "_get_json", return_value={"response": {"numFound": 0, "docs": []}}):
            ok, r = self.ui.ia_op({"op": "search", "content": "games", "os": "windows", "words": "quake"})
        self.assertTrue(ok)
        self.assertEqual(r["results"], [])

    def queue_here(self):
        import dlqueue
        q = dlqueue.Queue(os.path.join(self.lib, "download_queue.json"))
        self.p.append(patch.object(self.ui, "_DLQ", [q]))
        self.p[-1].start()
        self.p.append(patch.object(self.ui, "dl_kick", return_value=None))   # the test runs the worker by hand
        self.p[-1].start()
        self.p.append(patch.object(self.ui, "_ia_check_all", return_value=["clean (test)"]))
        self.p[-1].start()
        return q

    def item(self):
        return {"id": "Some_Item", "title": "Pharaoh", "url": "https://archive.org/details/Some_Item",
                "discs": [self.disc, dict(self.disc, name="Game2.iso")], "books": [], "videos": []}

    def test_a_second_download_waits_in_the_queue_and_runs_after_the_first(self):
        q = self.queue_here()
        with patch.object(iaget, "item", return_value=self.item()):
            ok, m1 = self.ui.ia_op({"op": "download", "id": "Some_Item", "disc": "Game.iso", "title": "Pharaoh"})
            ok2, m2 = self.ui.ia_op({"op": "download", "id": "Some_Item", "disc": "Game2.iso", "title": "Pharaoh", "number": 2})
            self.assertTrue(ok and ok2)
            self.assertIn("starts downloading now", m1)
            self.assertIn("1 download ahead", m2)
            ok3, m3 = self.ui.ia_op({"op": "download", "id": "Some_Item", "disc": "Game.iso"})
            self.assertFalse(ok3)
            self.assertIn("already in the download queue", m3)
            self.ui._dl_worker()
        self.assertEqual([(j["name"], j["state"], j["library"]) for j in q.list()],
                         [("Game.iso", "done", "discs"), ("Game2.iso", "done", "discs")])
        self.assertEqual([x[3] for x in self.imported], [1, 2])
        self.assertIsNone(self.ui.DL_WORKER["thread"])

    def test_a_stopped_download_is_marked_stopped_and_the_next_one_still_runs(self):
        q = self.queue_here()
        calls = []

        def stop_first(identifier, disc, folder, progress=None, cancelled=None, **kw):
            calls.append(disc["name"])
            if len(calls) == 1:
                self.ui.IA_STOP.set()
                raise RuntimeError("Download stopped. Press Download again to carry on where it stopped.")
            os.makedirs(folder, exist_ok=True)
            Path(folder, disc["files"][0]["name"]).write_bytes(self.data)
            return os.path.join(folder, disc["files"][0]["name"])
        with patch.object(iaget, "item", return_value=self.item()), patch.object(iaget, "download", side_effect=stop_first):
            self.ui.ia_op({"op": "download", "id": "Some_Item", "disc": "Game.iso"})
            self.ui.ia_op({"op": "download", "id": "Some_Item", "disc": "Game2.iso"})
            self.ui._dl_worker()
        self.assertEqual([j["state"] for j in q.list()], ["stopped", "done"])
        ok, r = self.ui.ia_op({"op": "qretry", "qid": q.list()[0]["qid"]})
        self.assertTrue(ok)
        self.assertEqual(r["jobs"][0]["state"], "waiting")

    def test_a_failed_download_does_not_stop_the_queue(self):
        q = self.queue_here()
        with patch.object(iaget, "item", side_effect=[self.item(), self.item(), OSError("The disk is full"), self.item()]):
            self.ui.ia_op({"op": "download", "id": "Some_Item", "disc": "Game.iso"})
            self.ui.ia_op({"op": "download", "id": "Some_Item", "disc": "Game2.iso"})
            self.ui._dl_worker()
        self.assertEqual([(j["state"], j["message"]) for j in q.list()][0], ("error", "The disk is full"))
        self.assertEqual(q.list()[1]["state"], "done")

    def test_search_results_and_item_files_say_what_is_already_in_the_library(self):
        self.queue_here()
        with open(os.path.join(self.lib, "INVENTORY.csv"), "w", newline="", encoding="utf-8") as f:
            f.write("package,disc,notes\n")
            f.write('Pharaoh,1,"downloaded from https://archive.org/details/Some_Item (Game.iso); virus check: clean; x"\n')
        res = {"response": {"numFound": 2, "docs": [doc("Some_Item", "Pharaoh"), doc("Other", "Other Game")]}}
        with patch.object(iaget, "_get_json", return_value=res):
            ok, r = self.ui.ia_op({"op": "search", "content": "games", "os": "windows"})
        self.assertEqual([(x["id"], x["have"]) for x in r["results"]], [("Some_Item", ["discs"]), ("Other", [])])
        with patch.object(iaget, "item", return_value=self.item()):
            ok, it = self.ui.ia_op({"op": "item", "id": "Some_Item"})
        self.assertEqual([(x["name"], x["have"]) for x in it["discs"]], [("Game.iso", "discs"), ("Game2.iso", "")])

    def test_left_out_results_come_back_marked_so_the_page_can_show_them(self):
        self.queue_here()
        docs = [doc("ok_item", "Fine Game"), doc("x-crack", "Some Game + Crack"), doc("cod", "Call of Duty", restricted=True)]
        with patch.object(iaget, "_get_json", return_value={"response": {"numFound": 3, "docs": docs}}):
            ok, r = self.ui.ia_op({"op": "search", "content": "games", "os": "windows"})
        self.assertEqual([(x["id"], x.get("left_out", "")) for x in r["results"]],
                         [("ok_item", ""), ("x-crack", "offers cracks or key generators"), ("cod", "can only be borrowed")])
        self.assertEqual(r["hidden"], 2)

    def test_the_download_button_on_a_result_queues_every_disc_not_already_had(self):
        q = self.queue_here()
        with open(os.path.join(self.lib, "INVENTORY.csv"), "w", newline="", encoding="utf-8") as f:
            f.write("package,disc,notes\n")
            f.write('Pharaoh,1,"downloaded from https://archive.org/details/Some_Item (Game.iso); x"\n')
        with patch.object(iaget, "item", return_value=self.item()):
            ok, msg = self.ui.ia_op({"op": "getall", "id": "Some_Item"})
            self.assertTrue(ok, msg)
            self.assertIn("1 file added", msg)
            self.assertEqual([(j["name"], j["number"]) for j in q.list()], [("Game2.iso", 2)])
            ok, msg = self.ui.ia_op({"op": "getall", "id": "Some_Item"})
        self.assertFalse(ok)
        self.assertIn("already in your libraries or the download queue", msg)

    def test_an_item_with_many_files_must_be_opened_to_pick(self):
        self.queue_here()
        it = self.item()
        it["discs"] = [dict(self.disc, name=f"Game{i}.iso") for i in range(12)]
        with patch.object(iaget, "item", return_value=it):
            ok, msg = self.ui.ia_op({"op": "getall", "id": "Some_Item"})
        self.assertFalse(ok)
        self.assertIn("12 files", msg)

    def test_search_passes_rows_per_page_and_sort_order(self):
        self.queue_here()
        with patch.object(iaget, "_get_json", return_value={"response": {"numFound": 0, "docs": []}}) as g:
            ok, r = self.ui.ia_op({"op": "search", "content": "books", "os": "any", "rows": 100, "sort": "title"})
        url = g.call_args[0][0]
        self.assertIn("rows=100", url)
        self.assertIn("titleSorter", url)
        self.assertEqual(r["rows"], 100)
        with patch.object(iaget, "_get_json", return_value={"response": {"numFound": 0, "docs": []}}) as g:
            self.ui.ia_op({"op": "search", "content": "books", "os": "any", "rows": 5000, "sort": "evil"})
        url = g.call_args[0][0]
        self.assertIn("rows=50", url)
        self.assertIn("downloads+desc", url)
        for sort, want in (("biggest", "item_size+desc"), ("smallest", "item_size+asc")):
            with patch.object(iaget, "_get_json", return_value={"response": {"numFound": 0, "docs": []}}) as g:
                self.ui.ia_op({"op": "search", "content": "music", "os": "any", "sort": sort})
            self.assertIn(want, g.call_args[0][0])

    def test_archive_org_not_answering_is_said_in_plain_words(self):
        import urllib.error
        err = urllib.error.URLError(TimeoutError(10060, "A connection attempt failed because the connected party did not"))
        with patch.object(iaget, "_get_json", side_effect=err):
            ok, msg = self.ui.ia_op({"op": "item", "id": "rap-us"})
        self.assertFalse(ok)
        self.assertIn("archive.org did not answer", msg)
        self.assertNotIn("urlopen", msg)

    def test_only_archive_org_item_pages_can_be_opened(self):
        ok, _ = self.ui.ia_op({"op": "url", "url": "https://evil.example/details/x"})
        self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main()
