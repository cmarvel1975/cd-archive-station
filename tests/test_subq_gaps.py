"""Q subchannel: pauses before music tracks (INDEX 00) are measured and cut redump-style, music track 1
starting after sector 0 keeps its hidden audio, and CUE FLAGS carry pre-emphasis / digital copy."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cooked  # noqa: E402
import subq  # noqa: E402
from test_track_layouts import RAW, FakeIo, audio, toc  # noqa: E402


def to_bcd(n):
    return (n // 10) << 4 | n % 10


def make_q(track, index, abs_lba, ctrl=0, adr=1, crc=True):
    a = abs_lba + 150
    q = bytes([ctrl << 4 | adr, to_bcd(track), to_bcd(index), 0, 0, 0, 0,
               to_bcd(a // 4500), to_bcd(a // 75 % 60), to_bcd(a % 75)])
    c = (subq.crc16(q) ^ 0xFFFF) if crc else 0
    return q + bytes([c >> 8, c & 255, 0, 0, 0, 0])


class Disc:
    """Music tracks given as [(track, index00_lba, index01_lba)]; Q returned `skew` sectors off (a drive that
    returns the Q of a neighbouring sector), every 10th Q an ADR-3 (ISRC) frame."""

    def __init__(self, tracks, skew=0, refuse=False):
        self.tracks, self.skew, self.refuse, self.reads = tracks, skew, refuse, 0

    def where(self, lba):
        cur = (self.tracks[0][0], 1)
        for n, i0, i1 in self.tracks:
            if lba >= i0:
                cur = (n, 0 if lba < i1 else 1)
        return cur

    def read_q(self, lba, count):
        self.reads += 1
        if self.refuse:
            raise OSError("ILLEGAL REQUEST")
        out = []
        for x in range(lba, lba + count):
            y = x + self.skew
            if y % 10 == 7:
                out.append(bytes([0x03]) + bytes(15))
                continue
            n, i = self.where(y)
            out.append(make_q(n, i, y))
        return out


class ParseTests(unittest.TestCase):
    def test_parse_and_crc(self):
        q = subq.parse_q(make_q(3, 0, 12345, ctrl=0x2))
        self.assertEqual(q, {"ctrl": 2, "track": 3, "index": 0, "abs_lba": 12345})
        bad = bytearray(make_q(3, 0, 12345))
        bad[2] = 0x01
        self.assertIsNone(subq.parse_q(bytes(bad)))                    # CRC no longer matches
        self.assertIsNotNone(subq.parse_q(make_q(3, 0, 1, crc=False)))  # drives that leave the CRC zero
        self.assertIsNone(subq.parse_q(bytes([0x02]) + bytes(15)))       # catalog-number frame
        self.assertIsNone(subq.parse_q(b""))

    def test_flags(self):
        self.assertEqual(subq.cue_flags(0), [])
        self.assertEqual(subq.cue_flags(0x2 | 0x1), ["DCP", "PRE"])


class GapTests(unittest.TestCase):
    def test_finds_pregap_exactly(self):
        d = Disc([(2, 1000, 1000), (3, 5000, 5150), (4, 9000, 9000), (5, 12000, 12037)])
        self.assertEqual(subq.find_pregap(d.read_q, 3, 5150, 1001), 150)
        self.assertEqual(subq.find_pregap(d.read_q, 4, 9000, 5151), 0)
        self.assertEqual(subq.find_pregap(d.read_q, 5, 12037, 9001), 37)

    def test_skewed_drive_still_exact(self):
        for skew in (-2, -1, 1, 3):
            d = Disc([(2, 1000, 1000), (3, 5000, 5150)], skew=skew)
            self.assertEqual(subq.find_pregap(d.read_q, 3, 5150, 1001), 150, skew)

    def test_drive_without_q(self):
        d = Disc([(2, 1000, 1000), (3, 5000, 5150)], refuse=True)
        self.assertIsNone(subq.find_pregap(d.read_q, 3, 5150, 1001))
        gaps, answered = subq.measure_gaps(d.read_q, [{"n": 1, "lba": 0, "data": True}, {"n": 2, "lba": 1150, "data": False},
                                                      {"n": 3, "lba": 5150, "data": False}])
        self.assertEqual((gaps, answered), ({}, False))

    def test_measure_skips_data_and_first_music(self):
        d = Disc([(2, 1000, 1150), (3, 5000, 5150)])
        lay = [{"n": 1, "lba": 0, "data": True}, {"n": 2, "lba": 1150, "data": False}, {"n": 3, "lba": 5150, "data": False}]
        gaps, answered = subq.measure_gaps(d.read_q, lay)
        self.assertTrue(answered)
        self.assertEqual(gaps, {3: 150})


class LayoutTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        cooked.MAP_FILE = None
        self._sleep = cooked.time.sleep
        cooked.time.sleep = lambda s: None

    def tearDown(self):
        cooked.time.sleep = self._sleep
        self.tmp.cleanup()

    def read(self, name):
        return open(os.path.join(self.tmp.name, name), "rb").read()

    def test_plan_layout_gaps_and_htoa(self):
        t = toc((False, 33), (False, 1000), (False, 2000), leadout=3000)
        lay = cooked.plan_layout(t, gaps={2: 0, 3: 75})
        self.assertEqual([(x["start"], x["pregap"]) for x in lay], [(0, 33), (1000, 0), (1925, 75)])
        self.assertEqual([x["end"] for x in lay], [1000, 1925, 3000])
        # without measurements: cut at INDEX 01 as before (track 1 still keeps its lead-in audio)
        self.assertEqual([x["start"] for x in cooked.plan_layout(t)], [0, 1000, 2000])

    def test_music_pauses_cut_redump_style(self):
        t = toc((False, 0), (False, 1000), (False, 2150), leadout=3000)
        for x in t[:-1]:
            x["ctrl"] = 0x2
        t[2]["ctrl"] = 0x3
        io = FakeIo(t, lambda lba: "audio" if 0 <= lba < 3000 else "gap")
        disc = Disc([(1, 0, 0), (2, 1000, 1000), (3, 2000, 2150)])
        io.read_q = disc.read_q
        r = cooked.image("E:", self.tmp.name, "Disc", io=io)
        self.assertEqual(r["bad_sectors"], 0, r)
        self.assertEqual(r["gaps"], {"2": 0, "3": 150})
        t2, t3 = self.read("Disc (Track 02).bin"), self.read("Disc (Track 03).bin")
        self.assertEqual(len(t2), 1000 * RAW)
        self.assertEqual(len(t3), 1000 * RAW)
        self.assertEqual(t3[:RAW], audio(2000))
        cue = self.read("Disc.cue").decode()
        self.assertIn("TRACK 02 AUDIO\r\n    FLAGS DCP\r\n    INDEX 01 00:00:00", cue)
        self.assertIn("TRACK 03 AUDIO\r\n    FLAGS DCP PRE\r\n    INDEX 00 00:00:00\r\n    INDEX 01 00:02:00", cue)
        self.assertTrue(any("pauses before music tracks" in n for n in r["notes"]))
        self.assertEqual(r["preemphasis_tracks"], [3])

    def test_hidden_track_before_track_one(self):
        t = toc((False, 300), (False, 1000), leadout=2000)
        io = FakeIo(t, lambda lba: "audio" if 0 <= lba < 2000 else "gap")
        r = cooked.image("E:", self.tmp.name, "Disc", io=io)
        self.assertEqual(r["htoa_sectors"], 300)
        t1 = self.read("Disc (Track 01).bin")
        self.assertEqual(len(t1), 1000 * RAW)
        self.assertEqual(t1[:RAW], audio(0))
        self.assertIn("TRACK 01 AUDIO\r\n    INDEX 00 00:00:00\r\n    INDEX 01 00:04:00", self.read("Disc.cue").decode())

    def test_drive_without_subchannel_says_so(self):
        t = toc((True, 0), (False, 1000), (False, 2000), leadout=3000)

        def kind(lba):
            return "m1" if lba < 850 else ("gap" if lba < 1000 else ("audio" if lba < 3000 else "gap"))

        def refuse(lba, n):
            raise OSError("ILLEGAL REQUEST")
        io = FakeIo(t, kind)
        io.read_q = refuse
        r = cooked.image("E:", self.tmp.name, "Disc", io=io)
        self.assertTrue(any("no subchannel Q" in n for n in r["notes"]), r["notes"])
        self.assertEqual(len(self.read("Disc (Track 03).bin")), 1000 * RAW)


if __name__ == "__main__":
    unittest.main()
