"""The app icon stays sharp: the desktop shortcut, Start menu, taskbar, tray and the Linux app menu all come from
installer/cdarchive.ico. 0.11.2 replaced it with a 16+32 px picture that Windows stretched on the desktop and
the owner found ugly ("the original was better"); 0.16.8 brought the original back."""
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

    def test_is_the_original_disc_with_the_green_check(self):
        self.assertEqual(hashlib.sha256(ICO.read_bytes()).hexdigest(), ORIGINAL)


ORIGINAL = "9babb76fbfce99ffa2cf816011a7967be777ee914b2964c630d5ec3931c61cba"

if __name__ == "__main__":
    unittest.main()
