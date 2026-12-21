"""DVD title sets are described by their IFO files: how long each program chain plays, where its chapters
start, and which audio and subtitle languages it has. The Movies page picks the main feature by playing time
(not the biggest VOB, which on a home DVD is often the menu loop or the extras), names each title set with its
length, chapters and languages, and writes the chapters into the MP4."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import dvdifo  # noqa: E402
import movies  # noqa: E402


def bcd(n):
    return ((n // 10) << 4) | (n % 10)


def btime(h, m, s, f=0, rate=0b11):
    return bytes([bcd(h), bcd(m), bcd(s), (rate << 6) | bcd(f)])


def pgc(cell_times, entry_cells, cell_flags=None, positions=None):
    """A PGC with these cell playback times ((h,m,s) each) and programs starting at these 1-based cells.
    cell_flags: the first byte of each cell's playback entry (angle block mode and type).
    positions: (VOB id, cell id) of each cell, for the cell position table (none if not given)."""
    total = sum(h * 3600 + m * 60 + s for h, m, s in cell_times)
    b = bytearray(0xEC)
    b[2], b[3] = len(entry_cells), len(cell_times)
    b[4:8] = btime(total // 3600, total // 60 % 60, total % 60)
    pmap = 0xEC
    cells = pmap + len(entry_cells) + (len(entry_cells) % 2)
    b[0xE6:0xE8] = pmap.to_bytes(2, "big")
    b[0xE8:0xEA] = cells.to_bytes(2, "big")
    b += bytes(entry_cells) + bytes(cells - pmap - len(entry_cells))
    for i, (h, m, s) in enumerate(cell_times):
        c = bytearray(24)
        c[0] = (cell_flags or [0] * len(cell_times))[i]
        c[4:8] = btime(h, m, s)
        b += c
    if positions:
        b[0xEA:0xEC] = len(b).to_bytes(2, "big")
        for vob, cell in positions:
            b += vob.to_bytes(2, "big") + bytes([0, cell])
    return bytes(b)


def vts_ifo(pgcs, audio=(), subs=()):
    """audio: [(coding, channels, 'en')], subs: ['en', ...]"""
    ifo = bytearray(2048 * 2)
    ifo[0:12] = b"DVDVIDEO-VTS"
    ifo[0xCC:0xD0] = (1).to_bytes(4, "big")                 # VTS_PGCITI at sector 1
    ifo[0x202:0x204] = len(audio).to_bytes(2, "big")
    for i, (coding, ch, lang) in enumerate(audio):
        o = 0x204 + 8 * i
        ifo[o] = (coding << 5) | (1 << 2)
        ifo[o + 1] = ch - 1
        ifo[o + 2:o + 4] = lang.encode()
    ifo[0x254:0x256] = len(subs).to_bytes(2, "big")
    for i, lang in enumerate(subs):
        o = 0x256 + 6 * i
        ifo[o] = 1
        ifo[o + 2:o + 4] = lang.encode()
    table = bytearray(8 + 8 * len(pgcs))
    table[0:2] = len(pgcs).to_bytes(2, "big")
    body = bytearray()
    for i, p in enumerate(pgcs):
        table[8 + 8 * i] = 0x80 | (i + 1)
        table[8 + 8 * i + 4:8 + 8 * i + 8] = (len(table) + len(body)).to_bytes(4, "big")
        body += p
    blob = table + body
    ifo[2048:2048 + len(blob)] = blob
    return bytes(ifo)


MAIN = pgc([(0, 20, 0), (0, 25, 30), (0, 30, 0), (0, 10, 0)], [1, 2, 4])     # 85:30, chapters at 0, 20:00, 75:30
MENU_LOOP = pgc([(0, 0, 45)], [1])


class IfoTests(unittest.TestCase):
    def test_angle_cells_count_once(self):
        # 10 min intro, then a 5 min scene shot from 3 angles (one angle block), then chapter 2 at 15 min
        first, inside, last = 0b01_01_0000, 0b10_01_0000, 0b11_01_0000
        p = pgc([(0, 10, 0), (0, 5, 0), (0, 5, 0), (0, 5, 0), (0, 20, 0)], [1, 5],
                cell_flags=[0, first, inside, last, 0])
        info = dvdifo.parse_vts(vts_ifo([p]))
        self.assertEqual(info["pgcs"][0]["chapters"], [0, 900])

    def test_program_chains_chapters_and_streams(self):
        info = dvdifo.parse_vts(vts_ifo([MAIN, MENU_LOOP], audio=[(0, 6, "en"), (0, 2, "fr")], subs=["en", "es"]))
        self.assertEqual([p["seconds"] for p in info["pgcs"]], [5130, 45])
        self.assertEqual(info["pgcs"][0]["chapters"], [0, 1200, 4530])
        self.assertEqual(info["audio"], [{"lang": "en", "codec": "AC-3", "channels": 6},
                                         {"lang": "fr", "codec": "AC-3", "channels": 2}])
        self.assertEqual(info["subs"], ["en", "es"])

    def test_not_an_ifo(self):
        self.assertIsNone(dvdifo.parse_vts(b"\0" * 4096))
        self.assertIsNone(dvdifo.parse_vts(b"DVDVIDEO-VTS"))          # cut short: no crash

    def test_summary(self):
        info = dvdifo.parse_vts(vts_ifo([MAIN], audio=[(0, 6, "en")], subs=["en"]))
        self.assertEqual(dvdifo.summary(info), "1:25:30 · 3 chapters · English AC-3 5.1 · subtitles: English")


class ScanTests(unittest.TestCase):
    def test_main_feature_is_the_longest_not_the_biggest(self):
        with tempfile.TemporaryDirectory() as d:
            v = os.path.join(d, "VIDEO_TS")
            os.makedirs(v)
            open(os.path.join(v, "VTS_01_0.IFO"), "wb").write(vts_ifo([MENU_LOOP]))
            open(os.path.join(v, "VTS_01_1.VOB"), "wb").write(b"\0" * 9000)            # a big menu loop
            open(os.path.join(v, "VTS_02_0.IFO"), "wb").write(vts_ifo([MAIN], audio=[(0, 2, "en")]))
            open(os.path.join(v, "VTS_02_1.VOB"), "wb").write(b"\0" * 5000)
            r = movies.scan(d)
        a, b = r["items"]
        self.assertFalse(a.get("main"))
        self.assertTrue(b["main"])
        self.assertEqual(b["seconds"], 5130)
        self.assertEqual(b["chapters"], [0, 1200, 4530])
        self.assertIn("1:25:30", b["name"])

    def test_episodes_one_chain_each_beat_a_longer_extra(self):
        # a TV disc: six 15-minute episodes, each its own program chain over its own cells,
        # next to a title set with one 20-minute extra
        eps = [pgc([(0, 15, 0)], [1], positions=[(1, k + 1)]) for k in range(6)]
        info = dvdifo.parse_vts(vts_ifo(eps))
        self.assertEqual(info["title"]["seconds"], 5400)
        self.assertEqual(info["title"]["chapters"], [0, 900, 1800, 2700, 3600, 4500])
        with tempfile.TemporaryDirectory() as d:
            v = os.path.join(d, "VIDEO_TS")
            os.makedirs(v)
            open(os.path.join(v, "VTS_01_0.IFO"), "wb").write(vts_ifo([pgc([(0, 20, 0)], [1])]))
            open(os.path.join(v, "VTS_01_1.VOB"), "wb").write(b"\0" * 9000)
            open(os.path.join(v, "VTS_02_0.IFO"), "wb").write(vts_ifo(eps))
            open(os.path.join(v, "VTS_02_1.VOB"), "wb").write(b"\0" * 5000)
            a, b = movies.scan(d)["items"]
        self.assertTrue(b["main"])
        self.assertEqual(b["seconds"], 5400)
        self.assertIn("1:30:00 · 6 chapters", b["name"])

    def test_a_play_all_chain_is_not_counted_twice(self):
        cells = [(1, k + 1) for k in range(3)]
        play_all = pgc([(0, 10, 0)] * 3, [1, 2, 3], positions=cells)
        eps = [pgc([(0, 10, 0)], [1], positions=[c]) for c in cells]
        info = dvdifo.parse_vts(vts_ifo([play_all] + eps))
        self.assertEqual(info["title"], {"seconds": 1800, "chapters": [0, 600, 1200]})

    def test_without_ifo_files_the_scan_still_works(self):
        with tempfile.TemporaryDirectory() as d:
            v = os.path.join(d, "VIDEO_TS")
            os.makedirs(v)
            open(os.path.join(v, "VTS_01_1.VOB"), "wb").write(b"\0" * 9000)
            r = movies.scan(d)
        self.assertEqual(len(r["items"]), 1)
        self.assertNotIn("seconds", r["items"][0])


class ChapterTests(unittest.TestCase):
    def test_chapter_metadata_file(self):
        text = movies.chapter_metadata([0, 1200, 4530], 5130)
        self.assertTrue(text.startswith(";FFMETADATA1"))
        self.assertEqual(text.count("[CHAPTER]"), 3)
        self.assertIn("START=1200000", text)
        self.assertIn("END=5130000", text)
        self.assertIn("title=Chapter 3", text)

    def test_encode_adds_chapters(self):
        seen = {}

        class P:
            def __init__(self, cmd, **kw):
                seen["cmd"] = cmd
                Path(cmd[-1]).write_bytes(b"x" * 4096)
                self.stdout, self.stderr = iter(()), type("E", (), {"read": lambda s: ""})()

            def wait(self):
                return 0
        with tempfile.TemporaryDirectory() as t, patch.object(movies.subprocess, "Popen", P), \
                patch.object(movies, "encoders", return_value={"libsvtav1"}), \
                patch.object(movies, "nvenc_ready", return_value=(False, "no GPU")):
            movies.encode("ffmpeg", ["in.vob"], os.path.join(t, "m.mp4"), log=lambda m: None,
                          duration=5130, chapters=[0, 1200, 4530])
        cmd = seen["cmd"]
        self.assertEqual(cmd[cmd.index("-map_chapters") + 1], "1")
        self.assertTrue(cmd[cmd.index("-f") + 1] == "ffmetadata")


if __name__ == "__main__":
    unittest.main()


class BackupChapterTests(unittest.TestCase):
    def test_backup_passes_the_dvd_chapters_for_one_title(self):
        with tempfile.TemporaryDirectory() as t:
            src = Path(t, "VTS_02_1.VOB")
            src.write_bytes(b"v" * 4096)
            scan = {"source": t, "kind": "files", "label": "x", "whole_disc": False,
                    "items": [{"id": "02", "name": "Title set 2", "files": [str(src)], "size": 4096,
                               "seconds": 5130, "chapters": [0, 1200, 4530]}]}
            calls = []

            def fake(ff, inputs, out, *a, **kw):
                calls.append(kw)
                Path(out).write_bytes(b"m" * 2048)
                return [out]
            with patch.object(movies.tools, "ffmpeg", return_value="ffmpeg"), patch.object(movies, "probe", return_value=5128), \
                    patch.object(movies, "encode", side_effect=fake), patch.object(movies, "encoders", return_value=set()):
                movies.backup(scan, ["02"], os.path.join(t, "movies"), "Wedding", log=lambda _: None, status=lambda *_: None)
        self.assertEqual(calls[0]["chapters"], [0, 1200, 4530])
