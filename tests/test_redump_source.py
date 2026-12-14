"""The redump list comes from redump.info (redump moved there in June 2026), with redump.org as a fallback,
and is refreshed when it is more than a week old."""
import io
import os
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import redump  # noqa: E402

DAT = ('<?xml version="1.0"?>\n<datafile>\n<game name="Mafia (USA) (Disc 1)">\n'
       '<rom name="Mafia (USA) (Disc 1).bin" size="793287264" crc="0123abcd" md5="x" sha1="' + "a" * 40 + '"/>\n'
       '</game>\n</datafile>\n')


def _zip():
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("IBM - PC compatible - Datfile (1) (2026-12-14 10-13-14).dat", DAT)
    return b.getvalue()


class _Resp:
    def __init__(self, data):
        self.data = data

    def read(self):
        return self.data


class RedumpSourceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = patch.object(redump, "DB_DIR", self.tmp.name)
        self.p.start()
        redump._DB = None

    def tearDown(self):
        self.p.stop()
        redump._DB = None
        self.tmp.cleanup()

    def test_downloads_from_redump_info_first(self):
        seen = []

        def fake(req, timeout=0):
            seen.append(req.full_url)
            return _Resp(_zip())
        with patch.object(redump.urllib.request, "urlopen", fake):
            name = redump.update()
        self.assertEqual(seen, ["https://redump.info/datfile/PC"])
        self.assertTrue(name.endswith(".dat"))
        self.assertIn("Mafia (USA) (Disc 1)", redump.load()[0])

    def test_falls_back_to_redump_org(self):
        seen = []

        def fake(req, timeout=0):
            seen.append(req.full_url)
            if "redump.info" in req.full_url:
                raise OSError("down")
            return _Resp(_zip())
        with patch.object(redump.urllib.request, "urlopen", fake):
            redump.update()
        self.assertEqual(len(seen), 2)
        self.assertIn("redump.org", seen[1])

    def test_week_old_list_needs_update(self):
        self.assertTrue(redump.needs_update())
        with patch.object(redump.urllib.request, "urlopen", lambda req, timeout=0: _Resp(_zip())):
            name = redump.update()
        self.assertFalse(redump.needs_update())
        old = time.time() - 8 * 86400
        os.utime(os.path.join(self.tmp.name, name), (old, old))
        self.assertTrue(redump.needs_update())


if __name__ == "__main__":
    unittest.main()
