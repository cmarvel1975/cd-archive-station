"""A whole music collection in one click (owner 12-24, the 79 GB "RAP US" item): pressing Download takes every file
of the item into one Audio Library folder named after it, in the item's own Artist/Album folders. No picking."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import audiolib
import iaget


def ia_file(name, fmt="VBR MP3", source="original", size=1000):
    return {"name": name, "format": fmt, "source": source, "size": str(size), "sha1": ""}


# Laid out like archive.org's rap-us item: artist folders, album folders, a few deeper, junk from the uploader's PC.
RAP_US = [ia_file("2Pac/--- Other albums ---/1998 - Greatest Hits/101 - Keep Ya Head Up.mp3"),
          ia_file("2Pac/--- Other albums ---/1998 - Greatest Hits/102 - Changes.mp3"),
          ia_file("2Pac/--- Other albums ---/1998 - Greatest Hits/folder.jpg", "JPEG"),
          ia_file("8Ball & MJG /1992 - 8Ball & MJG - Listen To The Lyrics/1.  Listen To The Lyrics.mp3"),
          ia_file("GangStarr/1998 - GangStarr - Moment of Truth/20 In Memory of?.mp3"),
          ia_file("GangStarr/1998 - GangStarr - Moment of Truth/Thumbs.db", "Unknown"),
          ia_file("GangStarr/1998 - GangStarr - Moment of Truth/desktop.ini", "Unknown"),
          ia_file("GangStarr/1998 - GangStarr - Moment of Truth/Visit the site.url", "Unknown"),
          ia_file("GangStarr/1998 - GangStarr - Moment of Truth/booklet.pdf", "Text PDF"),
          ia_file("GangStarr/1998 - GangStarr - Moment of Truth/101 - Keep Ya Head Up.mp3", "VBR MP3", "derivative"),
          ia_file("rap-us_meta.xml", "Metadata"), ia_file("rap-us_files.xml", "Metadata"),
          ia_file("__ia_thumb.jpg", "Item Tile")]


def item_of(files, meta=None):
    m = {"identifier": "rap-us", "title": "RAP US", "mediatype": "audio"}
    m.update(meta or {})
    with patch.object(iaget, "_get_json", return_value={"metadata": m, "files": files}):
        return iaget.item("rap-us")


class CollectionFromItemTests(unittest.TestCase):
    def test_songs_in_many_folders_make_one_collection_of_the_whole_item(self):
        it = item_of(RAP_US)
        self.assertEqual(len(it["collections"]), 1)
        c = it["collections"][0]
        self.assertEqual(c["title"], "RAP US")
        self.assertEqual(c["songs"], 4)
        self.assertEqual(it["albums"], [])                              # nothing to pick
        self.assertEqual(it["books"] + it["discs"] + it["videos"], [])   # the PDF goes with the collection
        names = [f["name"] for f in c["files"]]
        self.assertIn("GangStarr/1998 - GangStarr - Moment of Truth/booklet.pdf", names)
        self.assertIn("2Pac/--- Other albums ---/1998 - Greatest Hits/folder.jpg", names)

    def test_junk_and_archive_org_bookkeeping_are_left_out(self):
        names = " ".join(f["name"] for f in item_of(RAP_US)["collections"][0]["files"])
        for junk in ("Thumbs.db", "desktop.ini", ".url", "_meta.xml", "_files.xml", "__ia_thumb"):
            self.assertNotIn(junk, names)
        self.assertEqual(names.count("Keep Ya Head Up"), 1)              # archive.org's own copies are left out

    def test_names_windows_refuses_are_saved_cleaned(self):
        paths = [f["path"] for f in item_of(RAP_US)["collections"][0]["files"]]
        self.assertIn("8Ball & MJG/1992 - 8Ball & MJG - Listen To The Lyrics/1. Listen To The Lyrics.mp3", paths)
        self.assertIn("GangStarr/1998 - GangStarr - Moment of Truth/20 In Memory of.mp3", paths)
        for p in paths:
            self.assertFalse(set(p) & set('<>:"\\|?*'), p)
            self.assertTrue(all(x == x.strip(" .") for x in p.split("/")), p)

    def test_long_paths_are_shortened_to_fit_and_keep_their_type(self):
        long = ("Fabolous /Fabolous Discography @ 320 (11 Albums+5)(RAP)(by dragan09)/mixtapes/2010 - Fabolous - There "
                "is No Competition 2 (the Funeral Service)(NoDJ Version)/18_Fabolous_-_Funeral_Service_Music_F._Kobe_"
                "Paul_Cain_Red_Cafe_and_Willie_the_Kid.mp3")
        c = item_of(RAP_US + [ia_file(long)])["collections"][0]
        p = next(f["path"] for f in c["files"] if f["name"] == long)
        self.assertLessEqual(len(p), iaget.LOCAL_MAX)
        self.assertTrue(p.endswith(".mp3"))
        self.assertTrue(p.startswith("Fabolous/"))

    def test_two_names_that_clean_to_the_same_path_both_keep_their_file(self):
        c = item_of(RAP_US + [ia_file("GangStarr/1998 - GangStarr - Moment of Truth/20 In Memory of*.mp3")])["collections"][0]
        paths = [f["path"] for f in c["files"]]
        self.assertEqual(len(paths), len({p.lower() for p in paths}))

    def test_a_name_that_leaves_its_folder_is_never_saved(self):
        self.assertIsNone(iaget.local_parts("../evil.mp3", set()))
        self.assertIsNone(iaget.local_parts("a/../../evil.mp3", set()))

    def test_an_ordinary_album_is_still_one_album(self):
        it = item_of([ia_file("01 One.mp3"), ia_file("02 Two.mp3")], {"creator": "Band"})
        self.assertEqual(it["collections"], [])
        self.assertEqual(len(it["albums"]), 1)

    def test_a_software_item_is_never_a_collection(self):
        it = item_of(RAP_US, {"mediatype": "software"})
        self.assertEqual(it["collections"], [])


class CollectionDownloadTests(unittest.TestCase):
    """Download -> queue -> one folder in the Audio Library, with archive.org faked."""

    def setUp(self):
        import dlqueue
        import station_ui
        self.ui = station_ui
        self.temp = tempfile.TemporaryDirectory()
        self.lib = self.temp.name
        self.q = dlqueue.Queue(os.path.join(self.temp.name, "q.json"))
        self.it = item_of(RAP_US)
        self.calls = []

        def fake_download(identifier, col, folder, progress=None, cancelled=None, limit=None, verified=None, on_file=None, **kw):
            self.calls.append({"limit": limit, "verified": set(verified or ())})
            for f in col["files"]:
                if verified is not None and f["name"] in verified:
                    continue
                p = os.path.join(folder, *f["out_parts"])
                os.makedirs(os.path.dirname(p), exist_ok=True)
                Path(p).write_bytes(b"ID3 song " + f["name"].encode())
                if on_file:
                    on_file(f["name"])
            return folder
        self.scans = []
        self.scan = lambda p: self.scans.append(p) or {"ran": True, "threat": False}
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

    def run_job(self, scan=None):
        j = self.q.next()
        f = self.it["collections"][0]
        return self.ui.ia_collection(self.it, f, j["title"], check=lambda p: {"ok": True, "verdict": "clean"},
                                     scan=scan or self.scan)

    def test_the_download_button_queues_the_whole_item_as_one_job(self):
        ok, msg = self.ui.ia_op({"op": "getall", "id": "rap-us"})
        self.assertTrue(ok, msg)
        jobs = self.q.list()
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["kind"], "collection")
        self.assertEqual(jobs[0]["title"], "RAP US")

    def test_everything_lands_in_one_folder_named_after_it_in_its_own_folders(self):
        self.ui.ia_op({"op": "getall", "id": "rap-us"})
        r = self.run_job()
        self.assertEqual(r["package"], "RAP US")
        base = Path(self.lib, "audio", "RAP US")
        self.assertTrue((base / "2Pac" / "--- Other albums ---" / "1998 - Greatest Hits" / "102 - Changes.mp3").is_file())
        self.assertTrue((base / "GangStarr" / "1998 - GangStarr - Moment of Truth" / "booklet.pdf").is_file())
        self.assertTrue((base / "collection.json").is_file())
        self.assertFalse(Path(self.lib, "downloads", "archive.org", "rap-us").exists())
        self.assertEqual(self.calls[0]["limit"], 0)                     # bigger than a disc is fine here
        self.assertEqual(len(self.scans), 3)                            # one scan per artist folder

    def test_the_whole_queue_run_says_it_is_in_the_audio_library(self):
        self.ui.ia_op({"op": "getall", "id": "rap-us"})
        with patch("safety.defender_scan", side_effect=lambda p, timeout=0: self.scan(p)):
            self.ui._dl_run(self.q.next(), check=lambda p: {"ok": True, "verdict": "clean"})
        job = self.q.list()[0]
        self.assertEqual(job["state"], "done", job)
        self.assertIn("RAP US is in your Audio Library as one folder", job["message"])
        ok, it = self.ui.ia_op({"op": "item", "id": "rap-us"})
        self.assertEqual(it["collections"][0]["have"], "RAP US")
        self.assertNotIn("files", it["collections"][0])
        ok, msg = self.ui.ia_op({"op": "getall", "id": "rap-us"})
        self.assertFalse(ok)
        self.assertIn("already in your Audio Library", msg)

    def test_the_virus_scan_goes_folder_by_folder_and_shows_how_far_it_is(self):
        self.ui.ia_op({"op": "getall", "id": "rap-us"})
        seen = []

        def scan(p):
            st = self.ui.IA_STATE
            seen.append((os.path.basename(p), st.get("message"), st.get("got"), st.get("total")))
            return {"ran": True, "threat": False}
        with patch.dict(self.ui.IA_STATE, {}):
            self.run_job(scan=scan)
        self.assertEqual([x[0] for x in seen], ["2Pac", "8Ball & MJG", "GangStarr"])
        self.assertIn("folder 2 of 3", seen[1][1])
        self.assertEqual([x[2] for x in seen], [0, 1, 2])
        self.assertTrue(all(x[3] == 3 for x in seen))

    def test_when_archive_org_stops_answering_the_queue_tries_again_by_itself(self):
        import urllib.error
        self.ui.ia_op({"op": "getall", "id": "rap-us"})
        later = []
        err = urllib.error.URLError(TimeoutError(10060, "A connection attempt failed"))
        with patch.object(iaget, "download", side_effect=err), patch.object(self.ui, "_dl_later", side_effect=lambda s, f: later.append((s, f))):
            self.ui._dl_run(self.q.next(), check=lambda p: {"ok": True, "verdict": "clean"})
        job = self.q.list()[0]
        self.assertEqual(job["state"], "error")
        self.assertIn("Trying again by itself", job["message"])
        self.assertNotIn("urlopen", job["message"])
        self.assertEqual(len(later), 1)
        later[0][1]()                                                   # the wait is over
        self.assertEqual(self.q.list()[0]["state"], "waiting")
        for _ in range(3):                                              # at most three tries by itself
            n = len(later)
            with patch.object(iaget, "download", side_effect=err), patch.object(self.ui, "_dl_later", side_effect=lambda s, f: later.append((s, f))):
                self.ui._dl_run(self.q.next(), check=lambda p: {"ok": True, "verdict": "clean"})
            if len(later) > n:
                later[-1][1]()
        self.assertEqual(len(later), 3)
        self.assertEqual(self.q.list()[0]["state"], "error")
        self.assertIn("Try again", self.q.list()[0]["message"])
        ok, r = self.ui.ia_op({"op": "qretry", "qid": self.q.list()[0]["qid"]})  # by hand: three more by itself
        self.assertEqual(self.q.list()[0].get("tries"), 0)

    def test_a_threat_deletes_the_whole_download(self):
        self.ui.ia_op({"op": "getall", "id": "rap-us"})
        with self.assertRaises(RuntimeError) as e:
            self.run_job(scan=lambda p: {"ran": True, "threat": True, "name": "Trojan:Win32/Test"})
        self.assertIn("Trojan:Win32/Test", str(e.exception))
        self.assertFalse(Path(self.lib, "downloads", "archive.org", "rap-us", "item").exists())
        self.assertFalse(Path(self.lib, "audio", "RAP US").exists())

    def test_no_virus_scanner_keeps_the_download_and_says_why(self):
        self.ui.ia_op({"op": "getall", "id": "rap-us"})
        with self.assertRaises(RuntimeError) as e:
            self.run_job(scan=lambda p: {"ran": False, "error": "hr = 0x80508023"})
        self.assertIn("could not be checked", str(e.exception))
        self.assertTrue(Path(self.lib, "downloads", "archive.org", "rap-us", "item").is_dir())

    def test_a_program_inside_is_checked_on_its_own_too(self):
        self.it["collections"][0]["files"].append(dict(self.it["collections"][0]["files"][0], name="tools/setup.exe",
                                                       out_parts=["tools", "setup.exe"], path="tools/setup.exe"))
        self.ui.ia_op({"op": "getall", "id": "rap-us"})
        checked = []
        j = self.q.next()
        self.ui.ia_collection(self.it, self.it["collections"][0], j["title"], scan=self.scan,
                              check=lambda p: checked.append(p) or {"ok": True, "verdict": "clean"})
        self.assertEqual([os.path.basename(p) for p in checked], ["setup.exe"])

    def test_a_stopped_download_goes_on_without_checking_finished_files_again(self):
        self.ui.ia_op({"op": "getall", "id": "rap-us"})
        folder = self.ui.ia_folder("rap-us", "item")
        os.makedirs(folder)
        first = self.it["collections"][0]["files"][0]["name"]
        Path(folder + ".verified.txt").write_text(first + "\n", encoding="utf-8")
        p = Path(folder, *self.it["collections"][0]["files"][0]["out_parts"])
        p.parent.mkdir(parents=True)
        p.write_bytes(b"already here")
        self.run_job()
        self.assertEqual(self.calls[0]["verified"], {first})
        self.assertFalse(Path(folder + ".verified.txt").exists())

    def test_an_artist_folder_of_the_same_name_is_never_mixed_in(self):
        os.makedirs(os.path.join(self.lib, "audio", "RAP US", "Some Album"))
        self.ui.ia_op({"op": "getall", "id": "rap-us"})
        r = self.run_job()
        self.assertEqual(r["package"], "RAP US (collection)")


class CollectionLibraryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.temp.name, "audio")
        src = os.path.join(self.temp.name, "dl")
        for rel in ("2Pac/Greatest Hits/101 - Keep Ya Head Up.mp3", "2Pac/Greatest Hits/102 - Changes.mp3",
                    "2Pac/Greatest Hits/folder.jpg", "Nas/Illmatic/01 Genesis.flac", "readme.txt"):
            p = os.path.join(src, *rel.split("/"))
            os.makedirs(os.path.dirname(p), exist_ok=True)
            Path(p).write_bytes(b"x" * 10)
        self.r = audiolib.add_collection(self.root, src, {"title": "RAP US", "item": "rap-us",
                                                          "source": "https://archive.org/details/rap-us"})

    def tearDown(self):
        self.temp.cleanup()

    def test_listed_with_its_song_count(self):
        c = audiolib.collections(self.root)
        self.assertEqual([(x["package"], x["songs"], x["files"]) for x in c], [("RAP US", 3, 5)])
        self.assertEqual(audiolib.library(self.root), [])               # not shown as an artist
        self.assertEqual(audiolib.find(self.root, "rap-us")["package"], "RAP US")

    def test_browse_its_folders_and_songs(self):
        top = audiolib.browse(self.root, "RAP US")
        self.assertEqual([(f["name"], f["songs"]) for f in top["folders"]], [("2Pac", 2), ("Nas", 1)])
        self.assertEqual(top["others"], 1)                              # readme.txt; collection.json isn't counted
        inner = audiolib.browse(self.root, "RAP US", "2Pac/Greatest Hits")
        self.assertEqual([s["file"] for s in inner["songs"]],
                         ["2Pac/Greatest Hits/101 - Keep Ya Head Up.mp3", "2Pac/Greatest Hits/102 - Changes.mp3"])

    def test_browse_and_play_never_leave_the_collection(self):
        for bad in ("..", "../..", "2Pac/../../..", "C:/Windows"):
            with self.assertRaises(ValueError):
                audiolib.browse(self.root, "RAP US", bad)
        self.assertIsNone(audiolib.track_path(self.root, "RAP US", "../RAP US/collection.json"))
        self.assertIsNone(audiolib.track_path(self.root, "RAP US", "collection.json"))
        self.assertIsNone(audiolib.track_path(self.root, "RAP US", "readme.txt"))
        self.assertTrue(audiolib.track_path(self.root, "RAP US", "Nas/Illmatic/01 Genesis.flac"))

    def test_delete_the_whole_collection(self):
        audiolib.delete(self.root, "RAP US")
        self.assertFalse(os.path.exists(os.path.join(self.root, "RAP US")))
        self.assertEqual(audiolib.collections(self.root), [])


if __name__ == "__main__":
    unittest.main()
