"""Disc facts that prove where an image came from: the volume dates and the PVD block redump.info asks for,
and a submission file with everything a redump.info entry needs."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import iso9660  # noqa: E402


def _iso(path):
    pv = bytearray(2048)
    pv[0], pv[1:6], pv[6] = 1, b"CD001", 1
    pv[40:72] = b"MAFIA".ljust(32)
    pv[80:84] = (20).to_bytes(4, "little")
    pv[128:130] = (2048).to_bytes(2, "little")
    pv[813:830] = b"2002082712000000\x00"            # created 2002-08-27 12:00:00, GMT offset 0
    pv[830:847] = b"2002082713300000\x00"            # modified
    pv[847:864] = b"0000000000000000\x00"            # expires: not set
    pv[864:881] = b"2002082712000000\x00"            # effective
    term = bytearray(2048)
    term[0], term[1:6] = 255, b"CD001"
    with open(path, "wb") as f:
        f.write(bytes(2048 * 16) + bytes(pv) + bytes(term) + bytes(2048 * 2))


class VolumeFactsTests(unittest.TestCase):
    def test_dates_and_redump_pvd_block(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.iso"
            _iso(p)
            with iso9660.Image(str(p)) as img:
                f = iso9660.volume_facts(img)
        self.assertEqual(f["created"], "2002-08-27 12:00:00")
        self.assertEqual(f["modified"], "2002-08-27 13:30:00")
        self.assertEqual(f["expires"], "")
        lines = f["pvd_hex"].splitlines()
        self.assertEqual(len(lines), 6)                              # 0x320-0x37F, 16 bytes per row
        self.assertTrue(lines[0].startswith("0320 : "))
        self.assertIn("32 30 30", lines[0])                          # "200" of the creation date at 0x32D
        self.assertTrue(lines[0].rstrip().endswith("200"))           # printable text column, as redump shows it

    def test_no_file_system_gives_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "blank.iso"
            p.write_bytes(bytes(2048 * 20))
            with iso9660.Image(str(p)) as img:
                self.assertIsNone(iso9660.volume_facts(img))


class SubmissionTests(unittest.TestCase):
    def test_submission_file_has_what_redump_asks_for(self):
        import cdarchive
        with tempfile.TemporaryDirectory() as d:
            _iso(Path(d) / "mafia_d01.iso")
            r = {"drive": {"vendor": "HL-DT-ST", "product": "DVDRAM GT50N", "firmware": "RP01"},
                 "read_offset_samples": 103, "bad_sectors": 0,
                 "tracks": [{"sectors": 22}], "toc": [{"n": 1, "lba": 0, "ctrl": 4}, {"n": 0xAA, "lba": 22, "ctrl": 4}],
                 "protection": {"name": "SafeDisc 2.70.030-2.72.000", "dpm": False},
                 "redump_game": "Mafia (USA) (Disc 1)"}
            hs = {"mafia_d01.cue": {"size": 80, "crc32": "aa", "md5": "bb", "sha1": "cc", "sha256": "dd"},
                  "mafia_d01.bin": {"size": 51744, "crc32": "11", "md5": "22", "sha1": "33", "sha256": "44"},
                  "mafia_d01.iso": {"size": 45056, "crc32": "55", "md5": "66", "sha1": "77", "sha256": "88"}}
            out = cdarchive.write_submission(d, "mafia_d01", "Mafia", r, hs, "VERIFIED", {"label": "MAFIA", "serial": "1234-ABCD"})
            j = json.loads(Path(out).read_text(encoding="utf-8"))
            txt = (Path(d) / "mafia_d01.submissionInfo.txt").read_text(encoding="utf-8")
        self.assertIn("Common Disc Info:", txt)
        self.assertIn("\tTitle: Mafia", txt)
        self.assertIn('<rom name="mafia_d01.bin" size="51744" crc="11" md5="22" sha1="33" />', txt)
        self.assertIn("Protection: SafeDisc 2.70.030-2.72.000", txt)
        self.assertIn("0320 : ", txt)
        self.assertEqual(j["common"]["title"], "Mafia")
        self.assertEqual(j["common"]["system"], "IBM PC compatible")
        self.assertEqual(j["dumping"]["drive"], "HL-DT-ST DVDRAM GT50N")
        self.assertEqual(j["dumping"]["read_offset"], 103)
        self.assertEqual([t["name"] for t in j["tracks"]], ["mafia_d01.bin"])   # the image, not the CUE or ISO
        self.assertEqual(j["tracks"][0]["sha1"], "33")
        self.assertIn("mafia_d01.cue", j["cue"]["name"])
        self.assertEqual(j["volume"]["created"], "2002-08-27 12:00:00")
        self.assertTrue(j["volume"]["pvd_hex"].startswith("0320 : "))
        self.assertEqual(j["copy_protection"], "SafeDisc 2.70.030-2.72.000")
        self.assertEqual(j["status"], "VERIFIED")


if __name__ == "__main__":
    unittest.main()
