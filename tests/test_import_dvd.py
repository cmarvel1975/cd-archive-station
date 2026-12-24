"""A downloaded DVD-ROM game image (a plain 2048-byte ISO bigger than any CD) is filed as it is. Before 0.25.3
every image was checked against a CD's size, so a 4.3 GB DVD game download failed with "The image claims more
than a CD can hold" after the whole download had finished."""
import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import imageconv  # noqa: E402
import importer  # noqa: E402
import redump  # noqa: E402

SMALL_CD = 40                       # tests make "a CD" hold 40 sectors so a DVD image can stay small


def _iso(path, sectors, sig=b"\x01CD001"):
    with open(path, "wb") as f:
        for i in range(sectors):
            blk = bytearray(os.urandom(2048))
            if i == 16:
                blk[:len(sig)] = sig
            f.write(bytes(blk))


class DvdImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = os.path.join(self.tmp.name, "dl")
        self.lib = os.path.join(self.tmp.name, "lib", "original")
        os.makedirs(self.src)
        os.makedirs(self.lib)
        self.p = [mock.patch.object(redump, "load", return_value=({}, {}, None)),
                  mock.patch.object(imageconv, "MAX_SECTORS", SMALL_CD)]
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in self.p:
            p.stop()
        self.tmp.cleanup()

    def test_a_dvd_iso_is_filed_byte_for_byte(self):
        src = os.path.join(self.src, "lsl-bob.iso")
        _iso(src, 64)
        r = importer.do_import(src, self.lib, title="Leisure Suit Larry Box Office Bust", log=lambda m: None)
        self.assertEqual(r["format"], "ISO")
        self.assertEqual(r["media"], "dvd")
        iso = os.path.join(r["dest"], r["image"])
        self.assertEqual(hashlib.sha256(open(iso, "rb").read()).hexdigest(),
                         hashlib.sha256(open(src, "rb").read()).hexdigest())
        self.assertTrue(os.path.isfile(os.path.join(r["dest"], r["base"] + ".hashes.txt")))
        self.assertIn("DVD", r["notes"])
        self.assertEqual(r["status"], "IMPORTED")
        self.assertNotIn("checks out", importer.imported_text(r))

    def test_a_dvd_iso_redump_lists_is_verified(self):
        src = os.path.join(self.src, "lsl-bob.iso")
        _iso(src, 64)
        sha = hashlib.sha1(open(src, "rb").read()).hexdigest()
        game = "Leisure Suit Larry - Box Office Bust (Europe)"
        db = ({game: [(game + ".iso", os.path.getsize(src), 0, sha)]}, {(os.path.getsize(src), sha): [(game, game + ".iso")]}, "pc.dat")
        with mock.patch.object(redump, "load", return_value=db):
            r = importer.do_import(src, self.lib, title="Leisure Suit Larry Box Office Bust", log=lambda m: None)
        self.assertEqual(r["status"], "VERIFIED")
        self.assertIn(game, r["redump"])
        self.assertIn("bit-identical to redump.org", r["notes"])

    def test_a_dvd_iso_redump_does_not_list_says_so(self):
        src = os.path.join(self.src, "other.iso")
        _iso(src, 64)
        db = ({"Some Game": [("x.iso", 1, 0, "0" * 40)]}, {(1, "0" * 40): [("Some Game", "x.iso")]}, "pc.dat")
        with mock.patch.object(redump, "load", return_value=db):
            r = importer.do_import(src, self.lib, title="Other", log=lambda m: None)
        self.assertEqual((r["status"], r["redump"]), ("IMPORTED", "no match"))
        self.assertIn("not in redump.org's list", r["notes"])

    def test_a_udf_only_dvd_iso_is_accepted(self):
        src = os.path.join(self.src, "udf.iso")
        _iso(src, 64, sig=b"\x00BEA01")
        self.assertTrue(imageconv.is_dvd_iso(src))

    def test_a_big_file_that_is_no_disc_image_is_still_refused(self):
        src = os.path.join(self.src, "junk.iso")
        _iso(src, 64, sig=b"\x00NOTHING")
        self.assertFalse(imageconv.is_dvd_iso(src))
        with self.assertRaises(ValueError):
            importer.do_import(src, self.lib, title="Junk", log=lambda m: None)

    def test_a_cd_sized_iso_still_takes_the_cd_path(self):
        src = os.path.join(self.src, "cd.iso")
        _iso(src, 30)
        self.assertFalse(imageconv.is_dvd_iso(src))

    def test_cd_images_keep_their_messages(self):
        self.assertIsNone(importer.imported_text({"media": "cd"}))


if __name__ == "__main__":
    unittest.main()
