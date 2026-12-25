"""Owner, 12-24: a friend couldn't see the shared Audio Library. Albums (Artist/Album) and whole collections
(like RAP US) are offered to friends as one item each ("audio" copy) and land in the friend's Audio Library."""
import json
import os
import shutil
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
                  mock.patch.object(station_ui, "movies_root", return_value=str(self.lib / "movies")),
                  mock.patch.object(station_ui, "library", return_value=[])):
            p.start()
            self.addCleanup(p.stop)

    def album(self, root, artist="2Pac", title="All Eyez on Me"):
        d = Path(root, artist, title)
        d.mkdir(parents=True)
        (d / "01 - Ambitionz Az a Ridah.mp3").write_bytes(b"m" * 300)
        (d / "cover.jpg").write_bytes(b"\xff\xd8jpg")
        (d / "album.json").write_text(json.dumps({"artist": artist, "album": title, "item": "aeom", "source": "archive.org",
                                                  "tracks": [{"n": 1, "title": "Ambitionz Az a Ridah",
                                                              "file": "01 - Ambitionz Az a Ridah.mp3", "size": 300}]}))
        return d

    def collection(self, root, name="RAP US"):
        d = Path(root, name)
        (d / "Dr. Dre" / "2001").mkdir(parents=True)
        (d / "Dr. Dre" / "2001" / "01 - Intro.mp3").write_bytes(b"s" * 200)
        (d / "collection.json").write_text(json.dumps({"title": name, "item": "rap-us", "songs": 1, "files": 1, "size": 200}))
        return d


class Offered(Base):
    def test_albums_and_collections_are_in_the_shared_library(self):
        a = self.album(self.lib / "audio")
        c = self.collection(self.lib / "audio")
        cat = station_ui.share_catalogue()
        al = next(p for p in cat if p["package"] == "audio/2Pac/All Eyez on Me")
        self.assertEqual((al["kind"], al["title"]), ("album", "2Pac – All Eyez on Me"))
        self.assertEqual(al["discs"][0]["copies"], {"audio": str(a)})
        self.assertEqual(al["discs"][0]["sizes"]["audio"], 300)
        self.assertEqual(al["art"], str(a / "cover.jpg"))
        co = next(p for p in cat if p["package"] == "audio/RAP US")
        self.assertEqual((co["kind"], co["discs"][0]["copies"]), ("collection", {"audio": str(c)}))
        self.assertIn("1 song", co["discs"][0]["verdict"])

    def test_both_sides_accept_audio_names_and_refuse_paths(self):
        self.assertIn("audio", share.COPIES)
        self.assertIn("audio", network.COPY_NAMES)
        for ok in ("audio/RAP US", "audio/2Pac/All Eyez on Me", "audio/Björk/Homogenic"):
            self.assertTrue(network.valid_package(ok), ok)
        for bad in ("audio/../x", "audio/a/b/c", "audio/", "audio/a:b", "audio/a/..", "audio/ x"):
            self.assertFalse(network.valid_package(bad), bad)

    def test_a_big_collection_is_allowed_past_the_one_disc_limit(self):
        self.assertGreater(network.max_size("audio"), 76 << 30)              # RAP US is about 76 GB
        self.assertEqual(network.max_size("original"), network.MAX_DISC)


class Filed(Base):
    def download(self, src_maker, **kw):
        n = len(os.listdir(self.tmp.name))
        folder = Path(self.tmp.name, f"dl{n}")
        src = src_maker(Path(self.tmp.name, f"friend{n}"), **kw)
        shutil.copytree(src, folder)
        return str(folder)

    def test_a_friends_album_lands_in_my_audio_library(self):
        t = {"package": "audio/2Pac/All Eyez on Me", "disc": "1", "copy": "audio", "kind": "album",
             "title": "2Pac – All Eyez on Me", "friend_name": "Shbour"}
        self.assertFalse(station_ui.have_local(t["package"], 1, "audio"))
        r = station_ui.network_file(t, self.download(self.album))
        dest = self.lib / "audio" / "2Pac" / "All Eyez on Me"
        self.assertEqual(r["dest"], str(dest))
        self.assertTrue((dest / "album.json").is_file())
        self.assertIn("Audio Library", r["message"])
        self.assertTrue(station_ui.have_local(t["package"], 1, "audio"))
        with self.assertRaises(ValueError):                                     # never overwritten
            station_ui.network_file(t, self.download(self.album))

    def test_a_friends_collection_lands_whole(self):
        t = {"package": "audio/RAP US", "disc": "1", "copy": "audio", "kind": "collection", "title": "RAP US",
             "friend_name": "Shbour"}
        station_ui.network_file(t, self.download(self.collection))
        self.assertTrue((self.lib / "audio" / "RAP US" / "Dr. Dre" / "2001" / "01 - Intro.mp3").is_file())

    def test_a_download_without_its_record_is_refused(self):
        t = {"package": "audio/RAP US", "disc": "1", "copy": "audio", "kind": "collection", "title": "RAP US",
             "friend_name": "Shbour"}
        folder = Path(self.tmp.name, "junk")
        folder.mkdir()
        (folder / "x.mp3").write_bytes(b"x")
        with self.assertRaises(ValueError):
            station_ui.network_file(t, str(folder))


if __name__ == "__main__":
    unittest.main()


class WholeLibrary(Base):
    """Owner, 12-25: "make sure we can see each other's libraries that we are authorized on". Every read
    disc of a closed game is offered, whatever its proof; the friend sees its status (Verified, Added,
    Saved with errors) and can tick Verified only."""
    def game(self, status):
        img = self.lib / "original" / "Gunlok" / "Disc_01"
        img.mkdir(parents=True)
        (img / "Gunlok.iso").write_bytes(b"x" * 100)
        g = {"package": "Gunlok", "title": "Gunlok", "state": "COMPLETE",
             "discs": [{"disc_number": "1", "verification_status": status}]}
        info = {"status": status, "copies": {"original": {"dir": str(img), "size": 100}}}
        return g, info

    def test_imported_and_saved_with_errors_discs_are_offered_with_their_status(self):
        for st in ("IMPORTED", "COMPLETED_WITH_ERRORS"):
            g, info = self.game(st)
            hidden = []
            with mock.patch.object(station_ui, "library", return_value=[g]), \
                    mock.patch.object(station_ui, "disc_info", return_value=info):
                cat = station_ui.share_catalogue(hidden)
            d = next(p for p in cat if p["package"] == "Gunlok")["discs"][0]
            self.assertEqual(d["status"], st)
            self.assertEqual(hidden, [])
            shutil.rmtree(self.lib / "original")

    def test_failed_or_unread_discs_and_open_games_stay_out(self):
        g, info = self.game("FAILED")
        with mock.patch.object(station_ui, "library", return_value=[g]), \
                mock.patch.object(station_ui, "disc_info", return_value=info):
            self.assertFalse(any(p["package"] == "Gunlok" for p in station_ui.share_catalogue()))
