"""Audio Library (owner 12-24): music downloaded from archive.org, one folder per artist and one per album."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import audiolib
import iaget


def ia_file(name, fmt, source="original", size=1000, **kw):
    return dict({"name": name, "format": fmt, "source": source, "size": str(size), "sha1": ""}, **kw)


class AlbumsFromItemTests(unittest.TestCase):
    """What archive.org lists for an audio item becomes one album with one file per song."""
    META = {"title": "Blood City and Chasing Dreams", "creator": "Dhalius Music", "year": "2014"}

    def albums(self, files):
        entry = lambda f: {"name": f["name"], "size": int(f.get("size") or 0), "sha1": f.get("sha1") or "", "md5": ""}
        return iaget._albums(files, entry, self.META)

    def test_one_album_per_item_with_one_file_per_song(self):
        a = self.albums([ia_file("BloodCity.mp3", "VBR MP3", track="1/6", title="Blood city"),
                         ia_file("BloodCity.ogg", "Ogg Vorbis", "derivative", original="BloodCity.mp3"),
                         ia_file("Director.mp3", "VBR MP3", track="06"),
                         ia_file("cover.jpg", "JPEG")])
        self.assertEqual(len(a), 1)
        self.assertEqual(a[0]["artist"], "Dhalius Music")
        self.assertEqual(a[0]["name"], "Blood City and Chasing Dreams")
        self.assertEqual([t["name"] for t in a[0]["files"]], ["BloodCity.mp3", "Director.mp3"])
        self.assertEqual([t["track"] for t in a[0]["files"]], [1, 6])
        self.assertEqual(a[0]["files"][0]["title"], "Blood city")
        self.assertEqual(a[0]["files"][1]["title"], "Director")          # no title tag: the file name
        self.assertEqual(a[0]["format"], "MP3")

    def test_repeated_track_numbers_are_numbered_again_in_order(self):
        # Real case: FREE_background_music_dhalius has songs tagged 1/6, 1, 06 from other albums.
        a = self.albums([ia_file("b.mp3", "VBR MP3", track="1"), ia_file("a.mp3", "VBR MP3", track="1/6"),
                         ia_file("c.mp3", "VBR MP3", track="06"), ia_file("d.mp3", "VBR MP3")])
        self.assertEqual([(t["name"], t["track"]) for t in a[0]["files"]],
                         [("a.mp3", 1), ("b.mp3", 2), ("c.mp3", 3), ("d.mp3", 4)])

    def test_flac_is_picked_over_the_mp3_made_from_it(self):
        a = self.albums([ia_file("01 Song.flac", "Flac", size=30000000),
                         ia_file("01 Song.mp3", "VBR MP3", "derivative", original="01 Song.flac")])
        self.assertEqual([t["name"] for t in a[0]["files"]], ["01 Song.flac"])
        self.assertEqual(a[0]["format"], "FLAC")

    def test_a_wave_recording_comes_as_the_flac_archive_org_made(self):
        a = self.albums([ia_file("take1.wav", "WAVE", size=90000000),
                         ia_file("take1.flac", "Flac", "derivative", original="take1.wav", size=40000000),
                         ia_file("take1.mp3", "VBR MP3", "derivative", original="take1.wav")])
        self.assertEqual([t["name"] for t in a[0]["files"]], ["take1.flac"])

    def test_no_artist_on_the_item_uses_the_songs_own_artist_tag(self):
        meta = {"title": "Mixtape"}
        entry = lambda f: {"name": f["name"], "size": 1, "sha1": "", "md5": ""}
        a = iaget._albums([ia_file("a.mp3", "VBR MP3", artist="The Band"), ia_file("b.mp3", "VBR MP3", artist="The Band")],
                          entry, meta)
        self.assertEqual(a[0]["artist"], "The Band")

    def test_nothing_to_play_gives_no_album(self):
        self.assertEqual(self.albums([ia_file("x.pdf", "Text PDF")]), [])


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.temp.name, "audio")
        self.dl = os.path.join(self.temp.name, "dl")

    def tearDown(self):
        self.temp.cleanup()

    def download(self, names):
        os.makedirs(self.dl, exist_ok=True)
        for n in names:
            Path(self.dl, n).write_bytes(b"song " + n.encode())
        return self.dl

    def add(self, artist="Dhalius Music", album="Blood City", item="dhalius", tracks=None):
        tracks = tracks or [{"name": "BloodCity.mp3", "title": "Blood city", "track": 1},
                            {"name": "Director.mp3", "title": "Director", "track": 6}]
        self.download([t["name"] for t in tracks])
        return audiolib.add(self.root, self.dl, tracks, {"artist": artist, "album": album, "item": item,
                                                         "source": f"https://archive.org/details/{item}", "year": "2014"})

    def test_songs_go_into_an_artist_folder_then_an_album_folder(self):
        r = self.add()
        self.assertEqual(r["package"], "Dhalius Music/Blood City")
        d = Path(self.root, "Dhalius Music", "Blood City")
        self.assertEqual(sorted(p.name for p in d.iterdir()), ["01 - Blood city.mp3", "06 - Director.mp3", "album.json"])
        rec = json.loads((d / "album.json").read_text(encoding="utf-8"))
        self.assertEqual(rec["artist"], "Dhalius Music")
        self.assertEqual(len(rec["tracks"]), 2)
        self.assertEqual(len(rec["tracks"][0]["sha256"]), 64)

    def test_two_albums_of_one_artist_share_the_artist_folder(self):
        self.add()
        self.add(album="Chasing Dreams", item="dhalius2")
        lib = audiolib.library(self.root)
        self.assertEqual([a["artist"] for a in lib], ["Dhalius Music"])
        self.assertEqual(sorted(x["title"] for x in lib[0]["albums"]), ["Blood City", "Chasing Dreams"])

    def test_the_same_item_twice_is_refused(self):
        self.add()
        with self.assertRaises(ValueError):
            self.add()

    def test_another_album_with_the_same_name_gets_its_own_folder(self):
        self.add()
        r = self.add(item="other")
        self.assertEqual(r["package"], "Dhalius Music/Blood City (2)")

    def test_names_windows_cant_use_are_cleaned(self):
        r = self.add(artist="AC/DC", album='Live: "1979"?', tracks=[{"name": "a.mp3", "title": "Who? Me*", "track": 2}])
        self.assertEqual(r["package"], "AC DC/Live 1979")
        self.assertTrue(Path(self.root, "AC DC", "Live 1979", "02 - Who Me.mp3").is_file())
        self.assertEqual(audiolib.clean("CON"), "_CON")
        self.assertEqual(audiolib.clean("..."), "")

    def test_unknown_artist(self):
        r = self.add(artist="", album="Tape")
        self.assertEqual(r["package"], "Unknown artist/Tape")

    def test_find_by_item(self):
        self.add()
        self.assertEqual(audiolib.find(self.root, "dhalius")["package"], "Dhalius Music/Blood City")
        self.assertIsNone(audiolib.find(self.root, "nothing"))

    def test_delete_an_album_and_its_empty_artist_folder(self):
        self.add()
        audiolib.delete(self.root, "Dhalius Music/Blood City")
        self.assertFalse(Path(self.root, "Dhalius Music").exists())

    def test_track_paths_stay_inside_the_album(self):
        self.add()
        self.assertTrue(audiolib.track_path(self.root, "Dhalius Music/Blood City", "01 - Blood city.mp3"))
        for pkg, f in (("Dhalius Music/Blood City", "../x.mp3"), ("../Dhalius Music", "01 - Blood city.mp3"),
                       ("Dhalius Music/Blood City", "album.json"), ("Dhalius Music", "Blood City")):
            self.assertIsNone(audiolib.track_path(self.root, pkg, f))
        with self.assertRaises(ValueError):
            audiolib.delete(self.root, "../outside")


class AudioDownloadTests(unittest.TestCase):
    """Search -> Download -> the queue -> the Audio Library, with archive.org faked."""

    def setUp(self):
        from unittest.mock import patch
        import dlqueue
        import station_ui
        self.ui = station_ui
        self.temp = tempfile.TemporaryDirectory()
        self.lib = self.temp.name
        self.q = dlqueue.Queue(os.path.join(self.temp.name, "q.json"))

        def fake_download(identifier, album, folder, progress=None, cancelled=None, **kw):
            for f in album["files"]:
                p = os.path.join(folder, *f["name"].split("/"))
                os.makedirs(os.path.dirname(p), exist_ok=True)
                Path(p).write_bytes(b"ID3 song " + f["name"].encode() * 50)
            return folder
        self.it = {"id": "dhalius", "title": "Blood City", "url": "https://archive.org/details/dhalius", "author": "Dhalius Music",
                   "discs": [], "videos": [], "books": [], "cover": False, "license": "CC BY", "description": "",
                   "albums": [{"name": "Blood City", "artist": "Dhalius Music", "year": "2014", "format": "MP3", "size": 20,
                               "files": [{"name": "BloodCity.mp3", "size": 10, "sha1": "", "title": "Blood city", "track": 1},
                                         {"name": "Director.mp3", "size": 10, "sha1": "", "title": "Director", "track": 6}]}]}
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

    def queue_and_run(self):
        ok, msg = self.ui.ia_op({"op": "download", "kind": "album", "id": "dhalius", "disc": "Blood City", "title": "Blood City"})
        self.assertTrue(ok, msg)
        self.ui._dl_run(self.q.next(), check=lambda p: {"ok": True, "verdict": "clean"})

    def test_an_album_lands_in_artist_and_album_folders(self):
        self.queue_and_run()
        self.assertTrue(Path(self.lib, "audio", "Dhalius Music", "Blood City", "06 - Director.mp3").is_file())
        ok, r = self.ui.audio_op({"op": "list"})
        self.assertEqual(r["albums"], 1)
        self.assertEqual(r["songs"], 2)
        self.assertEqual(r["artists"][0]["artist"], "Dhalius Music")
        self.assertFalse(Path(self.lib, "downloads", "archive.org", "dhalius").exists())

    def test_the_item_then_shows_it_is_in_the_audio_library(self):
        self.queue_and_run()
        ok, it = self.ui.ia_op({"op": "item", "id": "dhalius"})
        self.assertEqual(it["albums"][0]["have"], "Dhalius Music/Blood City")
        ok, msg = self.ui.ia_op({"op": "download", "kind": "album", "id": "dhalius", "disc": "Blood City"})
        self.assertFalse(ok)
        self.assertIn("already in your Audio Library", msg)

    def test_download_all_queues_the_album(self):
        ok, msg = self.ui.ia_op({"op": "getall", "id": "dhalius"})
        self.assertTrue(ok, msg)
        self.assertEqual(self.q.next()["kind"], "album")

    def test_delete_an_album(self):
        self.queue_and_run()
        ok, msg = self.ui.audio_op({"op": "delete", "package": "Dhalius Music/Blood City"})
        self.assertTrue(ok, msg)
        self.assertFalse(Path(self.lib, "audio", "Dhalius Music").exists())


class SongStreamTests(unittest.TestCase):
    """The page's player asks for parts of a song (Range), so it can jump to any point."""

    def test_range_requests(self):
        import io
        import station_ui
        with tempfile.TemporaryDirectory() as t:
            p = os.path.join(t, "song.mp3")
            Path(p).write_bytes(bytes(range(256)) * 4)
            h = object.__new__(next(c for c in vars(station_ui).values()
                                    if isinstance(c, type) and hasattr(c, "_send_file")))
            sent = {}
            h.headers = {"Range": "bytes=100-199"}
            h.wfile = io.BytesIO()
            h.send_response = lambda code: sent.__setitem__("code", code)
            h.send_header = lambda k, v: sent.__setitem__(k, v)
            h.end_headers = lambda: None
            h._send_file(p, "audio/mpeg", ranges=True)
            self.assertEqual(sent["code"], 206)
            self.assertEqual(sent["Content-Range"], "bytes 100-199/1024")
            self.assertEqual(h.wfile.getvalue(), (bytes(range(256)) * 4)[100:200])
            h.headers, h.wfile = {}, io.BytesIO()
            h._send_file(p, "audio/mpeg", ranges=True)
            self.assertEqual(sent["code"], 200)
            self.assertEqual(len(h.wfile.getvalue()), 1024)


if __name__ == "__main__":
    unittest.main()
