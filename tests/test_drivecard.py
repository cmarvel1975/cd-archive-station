"""Drive report card: redump.info's drive list, AccurateRip's offsets, the drive's own capabilities."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import drivecard  # noqa: E402

ROW = ('<tr>\r\n<td bgcolor="#FCFCFC"><font face="Arial" size="2">{name}</font></td>\r\n'
       '<td align="center" bgcolor="#FCFCFC"><font face="Arial" size="2">{off}</font></td>\r\n'
       '<td align="center" bgcolor="#FCFCFC"><font face="Arial" size="2">{n}</font></td>\r\n'
       '<td align="center" bgcolor="#FCFCFC"><font face="Arial" size="2">{a}%</font></td>\r\n</tr>')
PAGE = "<table>" + "".join(ROW.format(name=n, off=o, n=c, a=a) for n, o, c, a in [
    ("hp       - DVDRAM GT50N", "+103", "443", "100"), ("HL-DT-ST - DVDRAM GT50N", "+103", "1,250", "99"),
    ("ASUS     - BW-16D1HT", "+6", "3015", "100"), ("PLEXTOR  - DVDR   PX-716A", "+30", "2781", "100")]) + "</table>"


class DriveCardTests(unittest.TestCase):
    def test_accuraterip_rows_are_read(self):
        t = drivecard.parse_accuraterip(PAGE)
        self.assertEqual(t["HLDTST|DVDRAMGT50N"], (103, 1250, 99))
        self.assertEqual(drivecard.lookup_offset(t, "ASUS", "BW-16D1HT"), (6, 3015, 100))
        self.assertEqual(drivecard.lookup_offset(t, "Slimtype", "DVDRAM GT50N")[0], 103)    # same model, other brand
        self.assertIsNone(drivecard.lookup_offset(t, "X", "NOPE"))

    def test_redump_tiers(self):
        self.assertEqual(drivecard.redump_status("PLEXTOR", "DVDR   PX-716A", "1.11"), ("new", "1.11", True))
        self.assertEqual(drivecard.redump_status("PLEXTOR", "DVDR   PX-716AL", "1.02"), ("new", "1.02", True))
        self.assertEqual(drivecard.redump_status("ASUS", "BW-16D1HT", "3.10")[:2], ("new", "3.02"))
        self.assertEqual(drivecard.redump_status("HL-DT-ST", "BD-RE  BH16NS40", "1.03")[0], "verify")
        self.assertEqual(drivecard.redump_status("HL-DT-ST", "DVDRAM GT50N", "1.00")[0], None)

    def test_card_for_the_gt50n(self):
        t = drivecard.parse_accuraterip(PAGE)
        c = drivecard.card({"vendor": "HL-DT-ST", "product": "DVDRAM GT50N", "firmware": "RS00"},
                           {"c2_pointers": True, "cdda": True, "cdda_accurate": True, "max_kbs": 4234}, t)
        self.assertEqual(c["tier"], "exact")
        self.assertEqual(c["offset"], 103)
        text = " ".join(x[1] for x in c["lines"])
        self.assertIn("+103", text)
        self.assertIn("C2", text)
        self.assertIn("24x", text)

    def test_card_shows_cache_retries_and_subchannel(self):
        # what DigiDesktop's GT50N answered on Dec 21 (mode page 01: retries 30, changeable)
        c = drivecard.card({"vendor": "HL-DT-ST", "product": "DVD+-RW GT50N", "firmware": "A101"},
                           {"c2_pointers": True, "cdda": True, "max_kbs": 4234, "buffer_kb": 1024,
                            "retries": {"current": 30, "default": 30, "changeable": True}, "subq": True})
        text = " ".join(x[1] for x in c["lines"])
        self.assertIn("1,024 KB", text)
        self.assertIn("Read retries: 30", text)
        self.assertIn("Subchannel Q: readable", text)
        fixed = drivecard.card({"vendor": "X", "product": "Y"}, {"retries": {"current": 5, "default": 5, "changeable": False},
                                                                 "subq": False})
        text = " ".join(x[1] for x in fixed["lines"])
        self.assertIn("fixed by the drive", text)
        self.assertIn("not answered", text)

    def test_offsets_are_kept_for_a_month(self):
        calls = []

        def fetch(url):
            calls.append(url)
            return (PAGE * 30).encode()
        with tempfile.TemporaryDirectory() as d:
            # 4 rows repeated: same keys, fewer than 100 distinct: not saved (a broken page shouldn't stick)
            self.assertEqual(len(drivecard.load_offsets(d, fetch)), 4)
            self.assertFalse(os.path.exists(os.path.join(d, "accuraterip_offsets.json")))
            big = "<table>" + "".join(ROW.format(name=f"V - M{i}", off="+1", n="5", a="100") for i in range(150)) + "</table>"
            drivecard.load_offsets(d, lambda u: big.encode(), now=1000)
            self.assertEqual(len(drivecard.load_offsets(d, None, now=2000)), 150)
            self.assertEqual(len(drivecard.load_offsets(d, fetch, now=2000)), 150)     # fresh: no download
            self.assertEqual(len(calls), 1)


class CacheFlushTests(unittest.TestCase):
    def test_reread_first_tells_the_drive_to_drop_its_cache(self):
        import scsi
        d = object.__new__(scsi.Drive)
        d.use_c2, d.c2_checked = True, True
        sent = []

        def cmd(cdb, n=0, timeout=30):
            sent.append(list(cdb))
            return bytes(n)
        d.cmd = cmd
        d.bust_cache(1000, 300000)
        fua = [c for c in sent if c[0] == 0xA8]
        self.assertTrue(fua, sent)
        self.assertEqual(fua[0][1] & 0x08, 0x08)                    # Force Unit Access
        self.assertEqual(int.from_bytes(bytes(fua[0][2:6]), "big"), 1000)
        self.assertEqual(int.from_bytes(bytes(fua[0][6:10]), "big"), 0)   # zero length: nothing is transferred
        self.assertLess(sent.index(fua[0]), len(sent) - 1)          # before the far read


class DpmProtectionTests(unittest.TestCase):
    """SecuROM 4+, StarForce: protections that check where sectors physically sit (Data Position Measurement).
    An image keeps every byte but not that layout: the report must say so instead of implying a full copy."""

    def setUp(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))

    def test_starforce_needs_its_pair_of_files(self):
        import deepread
        from fakedisc import Clock, FakeDrive
        files = [("PROTECT.DLL", 24, 10), ("PROTECT.EXE", 34, 10), ("GAME.DAT", 44, 900)]
        p = deepread.detect_protection(FakeDrive(1000, files, clock=Clock()), 1000)
        self.assertEqual(p["name"], "StarForce")
        self.assertTrue(p["dpm"])
        self.assertEqual(p.get("areas", []), [])
        lone = [("PROTECT.EXE", 34, 10), ("GAME.DAT", 44, 900)]          # one generic name alone is not StarForce
        self.assertIsNone(deepread.detect_protection(FakeDrive(1000, lone, clock=Clock()), 1000))

    def test_securom_is_marked_as_physically_checked(self):
        import deepread
        from fakedisc import Clock, FakeDrive
        files = [("CMS32_95.DLL", 24, 10), ("GAME.DAT", 44, 900)]
        p = deepread.detect_protection(FakeDrive(1000, files, clock=Clock()), 1000)
        self.assertTrue(p["dpm"])


class DriveErrorTextTests(unittest.TestCase):
    def test_missing_drive_and_no_permission_in_plain_words(self):
        import station_ui
        t = station_ui._drive_error_text("/dev/sr0", "[Errno 2] cannot open drive /dev/sr0: [Errno 2] No such file or directory")
        self.assertIn("no drive at /dev/sr0", t)
        self.assertNotIn("Errno", t)
        t = station_ui._drive_error_text("/dev/sr0", "[Errno 13] Permission denied: '/dev/sr0'")
        self.assertIn("cdrom or optical", t)
