"""MusicBrainz disc ID (checked against MusicBrainz's own worked example), lookup, and Cover Art Archive picks."""
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import artwork  # noqa: E402
import musicbrainz  # noqa: E402


def toc_from(offsets, leadout, data=()):
    return [{"n": i + 1, "data": (i + 1) in data, "lba": o - 150} for i, o in enumerate(offsets)] + \
        [{"n": 0xAA, "data": False, "lba": leadout - 150}]


DOC_TOC = toc_from([150, 15363, 32314, 46592, 63414, 80489], 95462)   # musicbrainz.org/doc/Disc_ID_Calculation

ANSWER = {"releases": [{"id": "0fbd5e1f-6e5b-4b4b-9a4d-1d2d2c3c4b5a", "title": "Album", "date": "1994-03-01",
                        "country": "US", "barcode": "0123", "artist-credit": [{"name": "Band", "joinphrase": ""}],
                        "media": [{"position": 1, "discs": [{"id": "49HHV7Eb8UKF3aQiNmu1GR8vKTY-"}],
                                   "tracks": [{"position": 1, "title": "Song A", "artist-credit": [{"name": "Band"}]},
                                              {"position": 2, "title": "Song B", "artist-credit": [{"name": "Band"},]}]}]}]}


class DiscIdTests(unittest.TestCase):
    def test_documented_example(self):
        self.assertEqual(musicbrainz.disc_id(DOC_TOC), "49HHV7Eb8UKF3aQiNmu1GR8vKTY-")
        self.assertEqual(musicbrainz.toc_string(DOC_TOC), "1 6 95462 150 15363 32314 46592 63414 80489")

    def test_cd_extra_leaves_out_data_session(self):
        t = toc_from([150, 15363, 32314, 46592, 63414, 80489, 95462 + 11400], 120000, data={7})
        self.assertEqual(musicbrainz.mb_toc(t)[:3], (1, 6, 95462))
        self.assertEqual(musicbrainz.disc_id(t), "49HHV7Eb8UKF3aQiNmu1GR8vKTY-")

    def test_mixed_mode_keeps_data_track_one(self):
        t = toc_from([150, 30000, 40000], 50000, data={1})
        self.assertEqual(musicbrainz.mb_toc(t)[:2], (1, 3))


class LookupTests(unittest.TestCase):
    def test_found(self):
        urls = []

        def fetch(u):
            urls.append(u)
            return json.dumps(ANSWER).encode()
        r = musicbrainz.lookup(DOC_TOC, fetch, sleep=lambda s: None)
        self.assertTrue(r["found"])
        self.assertIn("/discid/49HHV7Eb8UKF3aQiNmu1GR8vKTY-?", urls[0])
        top = r["releases"][0]
        self.assertEqual((top["artist"], top["title"], [t["title"] for t in top["tracks"]]), ("Band", "Album", ["Song A", "Song B"]))
        self.assertIn("Band - Album (1994)", r["note"])

    def test_unknown_then_fuzzy(self):
        calls = []

        def fetch(u):
            calls.append(u)
            if len(calls) == 1:
                raise RuntimeError("HTTP Error 404: Not Found")
            return json.dumps({"releases": []}).encode()
        r = musicbrainz.lookup(DOC_TOC, fetch, sleep=lambda s: None)
        self.assertFalse(r["found"])
        self.assertIn("toc=1+6+95462", calls[1])
        self.assertIn("doesn't know this disc", r["note"])

    def test_offline(self):
        def fetch(u):
            raise OSError("no network")
        r = musicbrainz.lookup(DOC_TOC, fetch, sleep=lambda s: None)
        self.assertIn("lookup failed", r["note"])

    def test_no_music(self):
        self.assertFalse(musicbrainz.lookup([{"n": 0xAA, "data": True, "lba": 1}], lambda u: b"", sleep=lambda s: None)["found"])


class CoverArtTests(unittest.TestCase):
    def test_suggest_and_only_caa_or_wikipedia_accepted(self):
        png = b"\x89PNG\r\n\x1a\n" + b"x" * 50
        with mock.patch.object(artwork, "_get", return_value=png):
            items = artwork.suggest_caa([{"mbid": "0fbd5e1f-6e5b-4b4b-9a4d-1d2d2c3c4b5a", "title": "Album", "artist": "Band"},
                                         {"mbid": "../../etc"}])
        self.assertEqual(len(items), 1)
        self.assertTrue(artwork._caa_ok(items[0]["id"]))
        self.assertFalse(artwork._caa_ok("https://evil.example/release/x"))
        with self.assertRaises(RuntimeError):
            artwork.choose_online("/tmp", "games", "X", "https://evil.example/a.png")


if __name__ == "__main__":
    unittest.main()
