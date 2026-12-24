"""A copy-protected (CSS) movie DVD is spotted in the first seconds, not after days of blank sectors.

Real case, 12-24: Pee-wee's Big Adventure. Windows answered most reads with "Copy Protection Error - The read
failed because the sector is encrypted" (STG_E_CSS_SCRAMBLED_SECTOR), but a few spots in each VOB are plain
(navigation packs), so the old 3-spot check read only plain spots and let the copy start."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import movies

PLAIN = b"\x00" * 2048


class CssRefusalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.vob = os.path.join(self.temp.name, "VTS_01_1.VOB")
        with open(self.vob, "wb") as f:
            f.truncate(1 << 30)

    def tearDown(self):
        self.temp.cleanup()

    def reads(self, fails):
        """Patch the sector reader: fails(index) says which sampled spots the drive refuses."""
        calls = []

        def read(path, offset):
            calls.append(offset)
            if fails(len(calls) - 1):
                raise OSError(22, "Invalid argument")
            return PLAIN
        return patch.object(movies, "_read_sector", side_effect=read), calls

    def test_the_windows_copy_protection_answer_stops_it(self):
        p, _ = self.reads(lambda i: i % 3 == 0)
        with p, patch.object(movies, "_copy_protection_error", return_value=True):
            with self.assertRaises(movies.Encrypted) as e:
                movies.check_not_encrypted([self.vob])
        self.assertIn("copy-protected", str(e.exception))

    def test_most_spots_refused_stops_it_even_without_that_answer(self):
        p, _ = self.reads(lambda i: i % 5 != 0)              # 4 of 5 refused, like Pee-wee's
        with p, patch.object(movies, "_copy_protection_error", return_value=False):
            with self.assertRaises(movies.Encrypted):
                movies.check_not_encrypted([self.vob])

    def test_a_scratch_is_not_called_copy_protection(self):
        p, _ = self.reads(lambda i: i == 4)                   # one bad spot
        with p, patch.object(movies, "_copy_protection_error", return_value=False):
            movies.check_not_encrypted([self.vob])

    def test_many_spots_are_sampled_across_the_file(self):
        p, calls = self.reads(lambda i: False)
        with p:
            movies.check_not_encrypted([self.vob])
        self.assertGreaterEqual(len(calls), 16)
        self.assertLess(min(calls), 1 << 26)
        self.assertGreater(max(calls), 3 << 28)

    def test_scrambled_data_still_stops_it(self):
        pack = bytearray(2048)
        pack[0:4] = b"\x00\x00\x01\xba"; pack[4] = 0x44; pack[13] = 0xF8
        pack[14:18] = b"\x00\x00\x01\xe0"; pack[20] = 0x30 | 0x80
        with patch.object(movies, "_read_sector", return_value=bytes(pack)):
            with self.assertRaises(movies.Encrypted):
                movies.check_not_encrypted([self.vob])

    def test_the_copy_protection_codes(self):
        self.assertTrue(movies._is_css_code(-2147286263))     # what the GT50N gave on Pee-wee's
        self.assertTrue(movies._is_css_code(0x8003030A))      # region mismatch
        self.assertFalse(movies._is_css_code(23))             # ERROR_CRC: a scratch


class ScanRefusalTests(unittest.TestCase):
    def test_scanning_a_protected_dvd_says_so_at_once(self):
        import station_ui
        scan = {"source": "F:\\", "kind": "dvd", "label": "PEE_WEES", "whole_disc": True,
                "items": [{"id": "VTS_01", "name": "Title set 1", "files": ["F:\\VIDEO_TS\\VTS_01_1.VOB"], "size": 1}]}
        with patch.object(movies, "scan", return_value=scan), \
             patch.object(movies, "check_not_encrypted", side_effect=movies.Encrypted(movies.CSS_REFUSED)):
            ok, msg = station_ui.movie_op({"op": "scan", "source": "F:"})
        self.assertFalse(ok)
        self.assertIn("copy-protected", msg)


if __name__ == "__main__":
    unittest.main()
