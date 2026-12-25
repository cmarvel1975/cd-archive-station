"""Owner, 12-25: home movies on discs made by recorders and camcorder software must be saved before the discs
die. A DVD recorder or camcorder disc that was never finalized has no VIDEO_TS: its recordings are in
DVD_RTAV/VR_MOVIE.VRO (DVD-VR). The movie backup must find it like any other home disc."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import movies  # noqa: E402

PACK = b"\x00\x00\x01\xba" + bytes([0x44, 0, 4, 0, 4, 1, 1, 0x89, 0xc3, 0xf8])   # MPEG-2 pack header


def pes(scrambled=False):
    flags = 0x80 | (0x10 if scrambled else 0)
    return b"\x00\x00\x01\xe0\x07\xec" + bytes([flags, 0x80, 0x05]) + bytes(5)


class DvdVrTests(unittest.TestCase):
    def _disc(self, scrambled=False):
        t = tempfile.TemporaryDirectory()
        d = os.path.join(t.name, "DVD_RTAV")
        os.makedirs(d)
        with open(os.path.join(d, "VR_MANGR.IFO"), "wb") as f:
            f.write(b"DVD_RTR_VMG0" + bytes(500))
        sector = (PACK + pes(scrambled)).ljust(2048, b"\xff")
        with open(os.path.join(d, "VR_MOVIE.VRO"), "wb") as f:
            f.write(sector * 64)
        return t

    def test_unfinalized_recorder_disc_is_found(self):
        with self._disc() as root:
            r = movies.scan(root)
            self.assertEqual(r["kind"], "dvdvr")
            self.assertEqual(len(r["items"]), 1)
            self.assertTrue(r["items"][0]["files"][0].endswith("VR_MOVIE.VRO"))
            self.assertGreater(r["items"][0]["size"], 0)

    def test_vro_is_a_known_video_file(self):
        self.assertTrue("x.vro".endswith(movies.VIDEO_EXT))

    def test_a_scrambled_recording_is_refused_like_a_dvd(self):
        with self._disc(scrambled=True) as root:
            r = movies.scan(root)
            with self.assertRaises(RuntimeError):
                movies.check_not_encrypted(r["items"][0]["files"])


if __name__ == "__main__":
    unittest.main()
