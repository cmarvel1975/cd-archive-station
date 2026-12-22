"""On a CD-R written in packets the link blocks between packets can't be read by any drive, and each failed
try costs the drive about 11 seconds (Forsaken disc 1: 34 such sectors made a 200 MB standard read take
61 minutes). Tracks recorded incrementally try a failing sector fewer times; pressed tracks keep every try."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cooked  # noqa: E402
from test_track_layouts import FakeIo  # noqa: E402

LINK = set(range(300, 307))


class CountingIo(FakeIo):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.tries = {}

    def cooked(self, lba, n):
        if n == 1:
            self.tries[lba] = self.tries.get(lba, 0) + 1
        return super().cooked(lba, n)


def kind(lba):
    return "gap" if lba in LINK else ("m1" if lba < 1000 else "gap")


def toc(ctrl):
    return [{"n": 1, "data": True, "lba": 0, "ctrl": ctrl}, {"n": 0xAA, "data": True, "lba": 1000, "ctrl": ctrl}]


class PacketTriesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        cooked.MAP_FILE = None
        self._sleep = cooked.time.sleep
        cooked.time.sleep = lambda s: None

    def tearDown(self):
        cooked.time.sleep = self._sleep
        self.tmp.cleanup()

    def tries_on_link(self, ctrl):
        io = CountingIo(toc(ctrl), kind)
        r = cooked.image("E:", self.tmp.name, "Disc", io=io)
        self.assertEqual(sorted(r["tracks"][0]["bad_lbas"]), sorted(LINK))
        return io.tries[300]

    def test_incremental_track_tries_fewer_times(self):
        # pass 1 tries PACKET_TRIES times; pass 2 tries a sector pass 1 could not read once more, not again in full
        self.assertEqual(self.tries_on_link(5), cooked.PACKET_TRIES + 1)

    def test_pressed_track_keeps_every_try(self):
        self.assertEqual(self.tries_on_link(4), 2 * cooked.TRIES)

    def test_fewer_tries_still_recover_a_sector_that_reads_late(self):
        io = CountingIo(toc(5), lambda lba: "m1" if lba < 1000 else "gap")
        io.flaky = {500: cooked.PACKET_TRIES + 1}  # the chunk read and every try of pass 1 fail; pass 2 reads it
        r = cooked.image("E:", self.tmp.name, "Disc", io=io)
        self.assertEqual(r["tracks"][0]["bad_lbas"], [])
        self.assertEqual(r["tracks"][0]["recovered"], 1)


if __name__ == "__main__":
    unittest.main()
