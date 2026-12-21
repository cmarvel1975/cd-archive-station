"""Music tracks of a saved disc -> FLAC access copies (musicflac.py), proven lossless by decoding them again."""
import hashlib
import json
import os
import shutil
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import musicflac  # noqa: E402

FFMPEG = shutil.which("ffmpeg")
FRAME = 588


def toc_game_disc():
    """Track 1 data (0-299), music 2 (300-449) and 3 (450-599), lead-out 600."""
    return [{"n": 1, "lba": 0, "data": True}, {"n": 2, "lba": 300, "data": False},
            {"n": 3, "lba": 450, "data": False}, {"n": 0xAA, "lba": 600, "data": False}]


def pcm(sectors, seed):
    """Deterministic, non-silent CD audio: a different sawtooth per track."""
    out = bytearray()
    for i in range(sectors * FRAME):
        v = ((i * seed) % 20000) - 10000
        out += struct.pack("<hh", v, -v)
    return bytes(out)


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.a2, self.a3 = pcm(150, 7), pcm(150, 13)
        for n, data in ((2, self.a2), (3, self.a3)):
            with open(os.path.join(self.d, f"t{n}.bin"), "wb") as f:
                f.write(data)
        self.parts = [(os.path.join(self.d, "t2.bin"), 300, 150), (os.path.join(self.d, "t3.bin"), 450, 150)]


class NamesTests(unittest.TestCase):
    def test_no_musicbrainz_uses_track_numbers(self):
        names = musicflac.track_names([2, 3], None, "Mafia")
        self.assertEqual(names[2]["title"], "Track 02")
        self.assertEqual(names[2]["album"], "Mafia")
        self.assertEqual(musicflac.file_name(2, names[2]["title"]), "02 - Track 02.flac")

    def test_musicbrainz_names_by_track_number(self):
        mb = {"found": True, "releases": [{"title": "Album", "artist": "Band", "date": "1999-05-01",
                                           "tracks": [{"n": 1, "title": "Intro", "artist": "Band"},
                                                      {"n": 2, "title": "Song: Two / Three?", "artist": "Guest"}]}]}
        names = musicflac.track_names([1, 2], mb, "Disc title")
        self.assertEqual(names[2]["title"], "Song: Two / Three?")
        self.assertEqual(names[2]["artist"], "Guest")
        self.assertEqual(names[2]["album"], "Album")
        self.assertEqual(names[2]["date"], "1999")
        # characters Windows can't keep in a file name are replaced, the tag keeps them
        self.assertEqual(musicflac.file_name(2, names[2]["title"]), "02 - Song_ Two _ Three_.flac")


class PlanTests(Base):
    def test_pcm_of_each_music_track_and_shift(self):
        tr = musicflac.plan(toc_game_disc())
        self.assertEqual([t[0] for t in tr], [2, 3])
        h = hashlib.sha256()
        for chunk in musicflac.pcm_chunks(self.parts, 300, 450, 0, chunk=1000):
            h.update(chunk)
        self.assertEqual(h.hexdigest(), hashlib.sha256(self.a2).hexdigest())
        # a +10 sample read offset takes the track 10 samples later: the last 10 come from track 3
        got = b"".join(musicflac.pcm_chunks(self.parts, 300, 450, 10, chunk=777))
        self.assertEqual(got, self.a2[40:] + self.a3[:40])


@unittest.skipUnless(FFMPEG, "needs ffmpeg")
class ExportTests(Base):
    def test_flac_tracks_proven_lossless_with_tags_playlist_and_manifest(self):
        out = os.path.join(self.d, "music")
        res = musicflac.export(FFMPEG, toc_game_disc(), self.parts, out, album="Mafia", source="Mafia_Disc_01")
        self.assertTrue(res["ok"], res)
        self.assertEqual([t["n"] for t in res["tracks"]], [2, 3])
        for t, data in zip(res["tracks"], (self.a2, self.a3)):
            path = os.path.join(out, t["file"])
            self.assertTrue(os.path.exists(path))
            self.assertEqual(t["pcm_sha256"], hashlib.sha256(data).hexdigest())
            self.assertTrue(t["proven"])
            self.assertAlmostEqual(t["seconds"], 2.0, places=2)
        man = json.load(open(os.path.join(out, "music.json"), encoding="utf-8"))
        self.assertEqual(man["source"], "Mafia_Disc_01")
        self.assertEqual(len(man["tracks"]), 2)
        m3u = open(os.path.join(out, "Mafia.m3u8"), encoding="utf-8").read()
        self.assertIn("02 - Track 02.flac", m3u)
        self.assertEqual([f for f in os.listdir(out) if f.endswith(".part")], [])
        import subprocess
        tags = subprocess.run([FFMPEG, "-v", "error", "-i", os.path.join(out, res["tracks"][0]["file"]),
                               "-f", "ffmetadata", "-"], capture_output=True, text=True).stdout
        self.assertRegex(tags, r"(?im)^album=Mafia$")
        self.assertRegex(tags, r"(?m)^track=1/2$")   # numbered within the album; the file name keeps the disc track

    def test_a_bad_encode_is_deleted_and_reported(self):
        out = os.path.join(self.d, "music")
        real = musicflac._decode_sha

        def wrong(ff, path):
            return "0" * 64
        musicflac._decode_sha = wrong
        try:
            res = musicflac.export(FFMPEG, toc_game_disc(), self.parts, out, album="X", source="X")
        finally:
            musicflac._decode_sha = real
        self.assertFalse(res["ok"])
        self.assertIn("not identical", res["note"])
        self.assertEqual([f for f in os.listdir(out) if f.endswith(".flac") or f.endswith(".part")], [])

    def test_a_read_error_mid_track_leaves_no_files_and_no_ffmpeg(self):
        out = os.path.join(self.d, "music")
        real = musicflac.pcm_chunks

        def failing(*a, **k):
            it = real(*a, **k)
            yield next(it)
            raise OSError("the library drive went away")
        musicflac.pcm_chunks = failing
        try:
            res = musicflac.export(FFMPEG, toc_game_disc(), self.parts, out, album="X", source="X")
        finally:
            musicflac.pcm_chunks = real
        self.assertFalse(res["ok"])
        self.assertIn("went away", res["note"])
        self.assertEqual(os.listdir(out), [])

    def test_a_failure_while_saving_the_list_keeps_no_half_album(self):
        from unittest import mock
        out = os.path.join(self.d, "music")
        real = json.dump

        def full(obj, f, **k):
            raise OSError("disk full")
        with mock.patch.object(musicflac.json, "dump", full):
            res = musicflac.export(FFMPEG, toc_game_disc(), self.parts, out, album="X", source="X")
        self.assertFalse(res["ok"])
        self.assertIn("disk full", res["note"])
        self.assertEqual(os.listdir(out), [])

    def test_no_music_tracks(self):
        toc = [{"n": 1, "lba": 0, "data": True}, {"n": 0xAA, "lba": 600, "data": False}]
        res = musicflac.export(FFMPEG, toc, [], os.path.join(self.d, "m"), album="X", source="X")
        self.assertFalse(res["ok"])
        self.assertIn("no music tracks", res["note"])


@unittest.skipUnless(FFMPEG, "needs ffmpeg")
class CommandTests(Base):
    """cdarchive.py music: reads the saved disc's CUE, track list, music check and MusicBrainz answer."""

    def test_command_applies_accuraterip_offset_and_musicbrainz_names(self):
        import argparse
        from unittest import mock
        import cdarchive
        lib = os.path.join(self.d, "lib")
        ddir = os.path.join(lib, "original", "Mafia", "Disc_01")
        os.makedirs(ddir)
        for n in (2, 3):
            shutil.copy(os.path.join(self.d, f"t{n}.bin"), os.path.join(ddir, f"Mafia_Disc_01 (Track {n}).bin"))
        with open(os.path.join(ddir, "Mafia_Disc_01.cue"), "w", encoding="utf-8") as f:
            f.write('FILE "Mafia_Disc_01 (Track 1).bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n')
            for n in (2, 3):
                f.write(f'FILE "Mafia_Disc_01 (Track {n}).bin" BINARY\n  TRACK {n:02d} AUDIO\n    INDEX 01 00:00:00\n')
        json.dump({"toc": toc_game_disc(), "status": "VERIFIED"}, open(os.path.join(ddir, "read_result.json"), "w"))
        json.dump({"shift": 10, "tracks": [{"n": 2, "accuraterip": 5, "ctdb_match": None},
                                           {"n": 3, "accuraterip": None, "ctdb_match": None}]},
                  open(os.path.join(ddir, "music_check.json"), "w"))
        json.dump({"found": True, "releases": [{"title": "Mafia OST", "artist": "Vladimir Simunek", "date": "2002",
                                                "tracks": [{"n": 2, "title": "Main Theme", "artist": ""}]}]},
                  open(os.path.join(ddir, "musicbrainz.json"), "w"))
        out = []
        with mock.patch.object(cdarchive, "ROOT", os.path.join(lib, "original")), \
                mock.patch.object(cdarchive, "MUSIC_ROOT", os.path.join(lib, "music")), \
                mock.patch.object(cdarchive, "rows", lambda: [{"software_package": "Mafia", "title": "Mafia"}]), \
                mock.patch.object(cdarchive, "stage", lambda *a: None), \
                mock.patch.object(cdarchive, "log_session", lambda *a: None), \
                mock.patch("tools.ffmpeg", lambda log=None: FFMPEG), \
                mock.patch("builtins.print", lambda *a, **k: out.append(" ".join(map(str, a)))):
            cdarchive.cmd_music(argparse.Namespace(package="Mafia", disc=1))
        res = json.loads(next(x for x in out if x.startswith("RESULT"))[7:])
        self.assertTrue(res["ok"], out)
        man = json.load(open(os.path.join(lib, "music", "Mafia", "Disc_01", "music.json"), encoding="utf-8"))
        self.assertEqual(man["shift"], 10)
        self.assertEqual(man["album"], "Mafia OST")
        self.assertEqual(man["tracks"][0]["file"], "02 - Main Theme.flac")
        self.assertEqual(man["tracks"][0]["accuraterip"], "AccurateRip confidence 5")
        self.assertEqual(man["tracks"][1]["accuraterip"], "not in AccurateRip or CTDB")
        self.assertEqual(man["tracks"][0]["pcm_sha256"], hashlib.sha256(self.a2[40:] + self.a3[:40]).hexdigest())


if __name__ == "__main__":
    unittest.main()
