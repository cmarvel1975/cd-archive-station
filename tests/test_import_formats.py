"""'Add a downloaded game' takes any common image (or a ZIP/7z/RAR holding one) and files the library's own
image: redump-style BIN/CUE (ISO for a one-track data disc), our own hash list, and a status that says
what was proven: VERIFIED when redump.org has the disc, ERRORS when sectors or the download's own hash
list don't check out, IMPORTED otherwise."""
import hashlib
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import importer  # noqa: E402
import redump  # noqa: E402
from fakeimages import RAW, FakeDisc  # noqa: E402


def _db(game, tracks):
    games = {game: [(f"{game} (Track {i}).bin", len(t), 0, hashlib.sha1(t).hexdigest()) for i, t in enumerate(tracks, 1)]}
    idx = {}
    for g, roms in games.items():
        for r in roms:
            idx.setdefault((r[1], r[3]), []).append((g, r[0]))
    return games, idx, "test.dat"


class ImportFormatTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = os.path.join(self.tmp.name, "dl")
        self.lib = os.path.join(self.tmp.name, "lib", "original")
        os.makedirs(self.src)
        os.makedirs(self.lib)
        self.disc = FakeDisc()
        self.nodb = mock.patch.object(redump, "load", return_value=({}, {}, None))
        self.nodb.start()

    def tearDown(self):
        mock.patch.stopall()
        self.tmp.cleanup()

    def imp(self, path, **kw):
        return importer.do_import(path, self.lib, log=lambda m: None, **kw)

    def test_clonecd_becomes_redump_style_bincue(self):
        r = self.imp(self.disc.write_ccd(self.src, "Fake Game (USA)"))
        self.assertEqual(r["package"], "Fake_Game")
        names = sorted(os.listdir(r["dest"]))
        self.assertEqual(names, ["Fake_Game_Disc_01 (Track 1).bin", "Fake_Game_Disc_01 (Track 2).bin",
                                 "Fake_Game_Disc_01.cue", "Fake_Game_Disc_01.dat", "Fake_Game_Disc_01.hashes.txt"])
        self.assertEqual(open(os.path.join(r["dest"], "Fake_Game_Disc_01 (Track 2).bin"), "rb").read(), self.disc.t2)
        self.assertEqual(r["status"], "IMPORTED")
        self.assertIn("CloneCD", r["notes"])
        self.assertIn("data sectors pass", r["notes"])

    def test_redump_match_verifies_and_names_the_game(self):
        mock.patch.object(redump, "load", return_value=_db("Real Title (USA) (Disc 2)", self.disc.redump)).start()
        r = self.imp(self.disc.write_mds(self.src, "random_rip"))
        self.assertEqual(r["status"], "VERIFIED")
        self.assertEqual(r["title"], "Real Title")
        self.assertEqual(r["package"], "Real_Title")
        self.assertEqual(r["disc"], 2)
        self.assertIn("Real_Title_Disc_02.cue", os.listdir(r["dest"]))
        self.assertIn("Real Title (USA) (Disc 2)", r["redump"])

    def test_typed_title_wins_over_redump(self):
        mock.patch.object(redump, "load", return_value=_db("Real Title (USA)", self.disc.redump)).start()
        r = self.imp(self.disc.write_nrg(self.src), title="My Name", package="My_Name")
        self.assertEqual((r["title"], r["package"], r["status"]), ("My Name", "My_Name", "VERIFIED"))

    def test_one_track_data_disc_is_kept_as_iso_and_still_proven(self):
        d = FakeDisc(with_audio=False)
        mock.patch.object(redump, "load", return_value=_db("Solo (Europe)", d.redump)).start()
        r = self.imp(d.write_iso(self.src, "solo"))
        files = sorted(os.listdir(r["dest"]))
        self.assertEqual(files, ["Solo_Disc_01.dat", "Solo_Disc_01.hashes.txt", "Solo_Disc_01.iso"])
        self.assertEqual(open(os.path.join(r["dest"], "Solo_Disc_01.iso"), "rb").read(), d.user)
        self.assertEqual(r["status"], "VERIFIED")
        self.assertEqual(r["image"], "Solo_Disc_01.iso")

    def test_zip_holding_an_image(self):
        self.disc.write_ccd(self.src, "Zipped")
        z = os.path.join(self.tmp.name, "Zipped Game.zip")
        with zipfile.ZipFile(z, "w") as zf:
            for n in os.listdir(self.src):
                zf.write(os.path.join(self.src, n), "inner/" + n)
        s = importer.scan(z)
        self.assertTrue(s["archive"])
        r = self.imp(z)
        self.assertEqual(len([n for n in os.listdir(r["dest"]) if n.endswith(".bin")]), 2)
        self.assertFalse(any(n.endswith((".unpack", ".importing")) for n in os.listdir(os.path.dirname(r["dest"]))))

    def test_damaged_data_sector_is_reported(self):
        p = self.disc.write_cue_single(self.src, "hurt")
        b = bytearray(open(os.path.join(self.src, "hurt.bin"), "rb").read())
        b[RAW * 40 + 500] ^= 0x55
        open(os.path.join(self.src, "hurt.bin"), "wb").write(b)
        r = self.imp(p)
        self.assertEqual(r["status"], "ERRORS")
        self.assertIn("1 data sector", r["notes"])

    def test_downloads_own_hash_list_is_checked(self):
        p = self.disc.write_cue_split(self.src, "listed")
        with open(os.path.join(self.src, "listed.hashes.txt"), "w") as f:
            f.write("# x\nlisted (Track 1).bin | 1 | 0 | 0 | 0 | " + "0" * 64 + "\n")
        r = self.imp(p)
        self.assertEqual(r["status"], "ERRORS")
        self.assertIn("doesn't match the hash list", r["notes"])

    def test_scan_tells_what_it_found(self):
        s = importer.scan(self.disc.write_mds(self.src, "Some Game (USA) (Disc 3)"))
        self.assertEqual((s["title"], s["disc"]), ("Some Game", 3))
        self.assertIn("Alcohol", s["format"])
        self.assertIn("2 tracks", s["format"])
        self.assertEqual(sorted(f["name"] for f in s["files"]), ["Some Game (USA) (Disc 3).mdf", "Some Game (USA) (Disc 3).mds"])

    def test_already_in_library_is_refused_before_any_work(self):
        p = self.disc.write_ccd(self.src, "Twice")
        self.imp(p)
        with self.assertRaisesRegex(ValueError, "already in the library"):
            self.imp(p)

    def test_failed_import_leaves_nothing_behind(self):
        p = self.disc.write_ecm(self.src, "broken")
        b = bytearray(open(p, "rb").read())
        b[-1] ^= 0xFF
        open(p, "wb").write(b)
        with self.assertRaises(ValueError):
            self.imp(p)
        self.assertEqual(os.listdir(self.lib), [])

    def test_progress_is_reported(self):
        seen = []
        self.imp(self.disc.write_ccd(self.src), progress=lambda a, b: seen.append((a, b)))
        self.assertTrue(seen)
        self.assertEqual(seen[-1][0], seen[-1][1])


if __name__ == "__main__":
    unittest.main()
