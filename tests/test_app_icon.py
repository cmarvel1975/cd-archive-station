"""The app icon stays sharp: the desktop shortcut, Start menu, taskbar, tray and the Linux app menu all come from
installer/cdarchive.ico. 0.11.2 replaced it with a 16+32 px picture that Windows stretched on the desktop and
the owner found ugly ("the original was better"); 0.16.8 brought the original back. 0.25.0 brings the new brand
icon (a disc with a gold arc), drawn sharp at every size from 16 to 256 px. This test stops it being swapped by accident."""
import hashlib
import struct
import unittest
from pathlib import Path

ICO = Path(__file__).resolve().parents[1] / "installer" / "cdarchive.ico"


def sizes(data):
    n = struct.unpack("<H", data[4:6])[0]
    return sorted((data[6 + 16 * i] or 256) for i in range(n))


class AppIconTests(unittest.TestCase):
    def test_has_every_size_windows_asks_for(self):
        s = sizes(ICO.read_bytes())
        for want in (16, 24, 32, 48, 256):
            self.assertIn(want, s)

    def test_is_the_brand_icon(self):
        self.assertEqual(hashlib.sha256(ICO.read_bytes()).hexdigest(), BRAND)


BRAND = "e0480b54a12816b5f144f56da1498e40b8b34010fbda4428cffe056e1993541e"  # 0.25.0; the old disc with the green check was 9babb76f...

if __name__ == "__main__":
    unittest.main()
