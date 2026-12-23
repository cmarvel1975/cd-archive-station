"""Copying a movie disc with a long unreadable area: skip ahead, come back to the edges, keep every good sector."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import movies

S = movies.SECTOR


class FakeDisc:
    """A file whose sectors in `bad` can't be read (OSError, like a scratched DVD), counting every read."""
    def __init__(self, path, bad, reads):
        self.f, self.bad, self.reads, self.pos = open(path, "rb", buffering=0), bad, reads, 0

    def seek(self, pos):
        self.pos = pos

    def read(self, n):
        self.reads.append((self.pos, n))
        first, last = self.pos // S, (self.pos + n - 1) // S
        if any(s in self.bad for s in range(first, last + 1)):
            raise OSError(22, "Invalid argument")
        self.f.seek(self.pos)
        return self.f.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.f.close()


class BadAreaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        sleep = mock.patch.object(movies.time, "sleep", lambda s: None)
        sleep.start()
        self.addCleanup(sleep.stop)
        self.addCleanup(self.tmp.cleanup)

    def copy(self, sectors, bad):
        src = self.root / "VTS_01_1.VOB"
        src.write_bytes(b"".join(bytes([i % 251 + 1]) * S for i in range(sectors)))
        dst, log = self.root / "out" / "VTS_01_1.VOB", self.root / "out" / "recovery.jsonl"
        reads = []
        n = movies.copy_file(str(src), str(dst), log=lambda m: None, recovery_log=str(log),
                             open_src=lambda p: FakeDisc(p, bad, reads))
        want = b"".join(b"\0" * S if i in bad else bytes([i % 251 + 1]) * S for i in range(sectors))
        events = [json.loads(x) for x in log.read_text().splitlines()]
        failed = [r for r in reads if any(x in bad for x in range(r[0] // S, (r[0] + r[1] - 1) // S + 1))]
        return n, dst.read_bytes() == want, failed, events

    def test_a_few_bad_sectors_are_each_tried_three_times(self):
        bad = {700, 701, 702, 1500, 1501}
        n, same, reads, events = self.copy(2000, bad)
        self.assertEqual(n, 5)
        self.assertTrue(same)
        self.assertEqual(sum(1 for p, ln in reads if ln == S and p // S in bad), 15)
        self.assertFalse([e for e in events if e["event"] == "range_skipped"])

    def test_a_long_bad_area_is_skipped_and_every_good_sector_is_kept(self):
        bad = set(range(100, 2100))                       # 4 MB that can't be read
        n, same, reads, events = self.copy(4000, bad)
        self.assertTrue(same, "a good sector was left as zeros, or a bad one was not zeroed")
        self.assertEqual(n, 2000)
        self.assertLess(len(reads), 250, "the copy should not try every sector of a long bad area 3 times")
        skipped = [e for e in events if e["event"] == "range_skipped"]
        self.assertTrue(skipped)
        done = [e for e in events if e["event"] == "file_completed"][0]
        self.assertEqual(done["unreadable_sectors"], 2000)

    def test_a_bad_area_to_the_end_of_the_file(self):
        bad = set(range(500, 3000))
        n, same, reads, events = self.copy(3000, bad)
        self.assertTrue(same)
        self.assertEqual(n, 2500)
        self.assertLess(len(reads), 250)

    def test_a_bad_patch_just_long_enough_to_skip(self):
        bad = set(range(100, 100 + movies.BAD_RUN))       # the skip starts right where the disc reads again
        n, same, reads, events = self.copy(1000, bad)
        self.assertTrue(same)
        self.assertEqual(n, movies.BAD_RUN)

    def test_a_whole_file_that_reads_nothing(self):
        bad = set(range(0, 20000))                        # like the 42.9 MB menu file that read nothing
        n, same, reads, events = self.copy(20000, bad)
        self.assertTrue(same)
        self.assertEqual(n, 20000)
        self.assertLess(len(reads), 250)

    def test_good_islands_inside_a_bad_area_are_found_on_the_way_back(self):
        bad = set(range(100, 1000)) | set(range(1040, 2000))   # 40 good sectors in the middle
        src = self.root / "VTS_01_1.VOB"
        n, same, reads, events = self.copy(3000, bad)
        out = (self.root / "out" / "VTS_01_1.VOB").read_bytes()
        orig = src.read_bytes()
        zero = [i for i in range(3000) if out[i * S:(i + 1) * S] == b"\0" * S]
        self.assertEqual(n, len(zero), "the count must be the sectors that really are zeros")
        self.assertTrue(set(bad) <= set(zero))
        self.assertTrue(all(out[i * S:(i + 1) * S] == orig[i * S:(i + 1) * S] for i in range(3000) if i not in zero))


class CopyOrderTests(unittest.TestCase):
    def test_movie_files_come_before_the_menus(self):
        files = ["V/VIDEO_TS.BUP", "V/VIDEO_TS.IFO", "V/VIDEO_TS.VOB", "V/VTS_01_0.BUP", "V/VTS_01_0.IFO",
                 "V/VTS_01_0.VOB", "V/VTS_01_1.VOB", "V/VTS_01_2.VOB", "V/VTS_02_0.VOB", "V/VTS_02_1.VOB"]
        order = [os.path.basename(f) for f in movies.copy_order(files)]
        self.assertEqual(order, ["VIDEO_TS.BUP", "VIDEO_TS.IFO", "VTS_01_0.BUP", "VTS_01_0.IFO", "VTS_01_1.VOB",
                                 "VTS_01_2.VOB", "VTS_02_1.VOB", "VIDEO_TS.VOB", "VTS_01_0.VOB", "VTS_02_0.VOB"])

    def test_other_discs_keep_their_order(self):
        files = ["MPEGAV/AVSEQ01.DAT", "CDI/CDI_TEXT.FNT", "VCD/INFO.VCD"]
        self.assertEqual(movies.copy_order(files), files)


if __name__ == "__main__":
    unittest.main()


class StopTests(unittest.TestCase):
    """Stop while the disc is being copied: the half copy goes, like a copy cut off half way."""
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        src = root / "disc" / "home-video.mpg"
        src.parent.mkdir()
        src.write_bytes(b"v" * (3 * 1024 * 1024))
        self.scan = {"source": str(src.parent), "kind": "files", "label": "HOMEVIDEO", "whole_disc": False,
                     "items": [{"id": "1", "name": src.name, "files": [str(src)], "size": src.stat().st_size}]}
        self.lib = root / "movies"

    def test_stop_while_copying_keeps_nothing(self):
        calls = []
        with mock.patch.object(movies.tools, "ffmpeg", return_value="ffmpeg"), \
                mock.patch.object(movies, "encode") as enc:
            with self.assertRaises(movies.Stopped):
                movies.backup(self.scan, ["1"], str(self.lib), "Christmas 1994", log=lambda _: None,
                              status=lambda *_: None, codec="h264", stop=lambda: calls.append(1) or len(calls) > 1)
            enc.assert_not_called()
        self.assertFalse((self.lib / "Christmas_1994").exists())
