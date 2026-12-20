"""Standard reads image any track layout of one or two sessions: several data tracks (the Monsters vs. Aliens
install disc: a 512-sector data track, then a second data track), Mode 1 then Mode 2, music first, CD-Extra
(music in session 1, data in session 2), and the usual data track + music. A layout it cannot handle stops
with a plain message, not a traceback."""
import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cooked  # noqa: E402
import rawgen  # noqa: E402
from fakedisc import build_iso  # noqa: E402

RAW = 2352


def user(lba):
    return (b"U" + lba.to_bytes(4, "little")) * 409 + b"END"


def audio(lba):
    return (b"A" + lba.to_bytes(4, "little") + b"x" * 7) * 196


def mode2_raw(lba):
    a = lba + 150
    hdr = bytes((a // 4500 // 10 * 16 + a // 4500 % 10, a // 75 % 60 // 10 * 16 + a // 75 % 60 % 10,
                 a % 75 // 10 * 16 + a % 75 % 10, 2))
    return rawgen.SYNC + hdr + b"\0\0\x08\0\0\0\x08\0" + user(lba) + bytes(RAW - 24 - 2048)


class FakeIo:
    """sectors: {lba: ('m1' | 'm2' | 'audio' | 'gap', ...)}; reads of 'gap' sectors (and anything missing) fail."""

    def __init__(self, toc, kinds, sessions=(1, 1), iso=None):
        self._toc, self.kinds, self._sessions, self.iso = toc, kinds, sessions, iso or {}
        self.reads = {"cooked": 0, "raw": 0, "audio": 0}
        self.last_audio = -1

    def toc(self):
        return self._toc

    def sessions(self):
        return self._sessions

    def kind(self, lba):
        return self.kinds(lba)

    def data_mode(self, lba):
        k = self.kind(lba)
        return {"m1": 1, "m2": 2}.get(k)

    def _user(self, lba):
        return self.iso.get(lba, user(lba))

    flaky = {}       # lba -> failed attempts before it reads
    wobbly = set()   # lbas that read different bytes each time

    def cooked(self, lba, n):
        self.reads["cooked"] += n
        out = []
        for x in range(lba, lba + n):
            if self.kind(x) not in ("m1", "m2"):
                raise OSError("not a data sector")
            if self.flaky.get(x, 0) > 0:
                self.flaky[x] -= 1
                raise OSError("flaky sector")
            if x in self.wobbly:
                self.reads.setdefault("wobble", 0)
                self.reads["wobble"] += 1
                out.append(bytes([self.reads["wobble"] % 256]) * 2048)
                continue
            out.append(self._user(x))
        return b"".join(out)

    def raw_data(self, lba, n):
        self.reads["raw"] += n
        out = []
        for x in range(lba, lba + n):
            k = self.kind(x)
            if k == "m1":
                out.append(rawgen.sectors(x, self._user(x)))
            elif k == "m2":
                out.append(mode2_raw(x))
            else:
                raise OSError("not a data sector")
        return b"".join(out)

    def audio(self, lba, n):
        self.reads["audio"] += n
        self.last_audio = max(self.last_audio, lba + n - 1)
        out = []
        for x in range(lba, lba + n):
            if self.kind(x) != "audio":
                raise OSError("not an audio sector")
            out.append(audio(x))
        return b"".join(out)


def toc(*tracks, leadout):
    return [{"n": i + 1, "data": d, "lba": lba} for i, (d, lba) in enumerate(tracks)] + \
        [{"n": 0xAA, "data": True, "lba": leadout}]


class LayoutTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        cooked.MAP_FILE = None
        self._sleep = cooked.time.sleep
        cooked.time.sleep = lambda s: None     # failed reads are retried with a pause; not needed here

    def tearDown(self):
        cooked.time.sleep = self._sleep
        self.tmp.cleanup()

    def run_image(self, io, **kw):
        return cooked.image("E:", self.dir, "Disc", io=io, **kw)

    def read(self, name):
        with open(os.path.join(self.dir, name), "rb") as f:
            return f.read()

    def test_two_data_tracks_like_monsters_vs_aliens(self):
        n = 2000
        iso = build_iso(n, [("SETUP.EXE", 30, 100), ("DATA.CAB", 520, 1400)])
        io = FakeIo(toc((True, 0), (True, 512), leadout=n), lambda lba: "m1" if 0 <= lba < n else "gap", iso=iso)
        r = self.run_image(io)
        self.assertTrue(r["verified"], r)
        self.assertEqual(r["bad_sectors"], 0)
        self.assertEqual([t["kind"] for t in r["tracks"]], ["data", "data"])
        t1, t2 = self.read("Disc (Track 01).bin"), self.read("Disc (Track 02).bin")
        self.assertEqual(len(t1), 512 * RAW)
        self.assertEqual(len(t2), (n - 512) * RAW)
        self.assertEqual(t2[:RAW], rawgen.sectors(512, io._user(512)))
        # the file system spans both tracks: the ISO holds all of it
        got = self.read("Disc.iso")
        self.assertEqual(len(got), n * 2048)
        self.assertEqual(got[520 * 2048:521 * 2048], io._user(520))
        cue = self.read("Disc.cue").decode()
        self.assertIn('TRACK 01 MODE1/2352\r\n    INDEX 01 00:00:00', cue)
        self.assertIn('TRACK 02 MODE1/2352\r\n    INDEX 01 00:00:00', cue)
        self.assertFalse([f for f in os.listdir(self.dir) if f.endswith(".2048") or f.endswith(".raw")])

    def test_mode1_then_mode2_track_owns_its_pregap(self):
        def kind(lba):
            if lba < 362:
                return "m1"
            if lba < 512:
                return "gap"          # pre-gap the drive will not read in either mode
            return "m2" if lba < 1500 else "gap"
        io = FakeIo(toc((True, 0), (True, 512), leadout=1500), kind)
        r = self.run_image(io)
        self.assertEqual(r["layout"][1]["start"], 362)
        self.assertEqual(r["bad_sectors"], 0)
        self.assertEqual(r["gap_sectors_unreadable"], 150)
        self.assertTrue(r["verified"])
        t2 = self.read("Disc (Track 02).bin")
        self.assertEqual(len(t2), (1500 - 362) * RAW)
        self.assertEqual(t2[150 * RAW:151 * RAW], mode2_raw(512))
        cue = self.read("Disc.cue").decode()
        self.assertIn("TRACK 02 MODE2/2352\r\n    INDEX 00 00:00:00\r\n    INDEX 01 00:02:00", cue)

    def test_music_first_then_data(self):
        def kind(lba):
            return "audio" if lba < 450 else ("m1" if lba < 1200 else "gap")
        io = FakeIo(toc((False, 0), (True, 450), leadout=1200), kind)
        r = self.run_image(io)
        self.assertIsNone(r.get("iso"))
        self.assertEqual(r["bad_sectors"], 0, r)
        self.assertTrue(r["verified"])
        a = self.read("Disc (Track 01).bin")
        self.assertEqual(len(a), 300 * RAW)
        self.assertEqual(a[:RAW], audio(0))
        self.assertEqual(a[-RAW:], audio(299))
        d = self.read("Disc (Track 02).bin")
        self.assertEqual(len(d), (1200 - 300) * RAW)
        self.assertEqual(d[150 * RAW:151 * RAW], rawgen.sectors(450, user(450)))
        cue = self.read("Disc.cue").decode()
        self.assertIn("TRACK 01 AUDIO\r\n    INDEX 01 00:00:00", cue)
        self.assertIn("TRACK 02 MODE1/2352\r\n    INDEX 00 00:00:00\r\n    INDEX 01 00:02:00", cue)
        self.assertTrue(any("starts with music" in x for x in r["notes"]))

    def test_cd_extra_two_sessions(self):
        s2 = 3000 + cooked.SESSION_GAP_FIRST

        def kind(lba):
            if lba < 3000:
                return "audio"
            if s2 <= lba < s2 + 800:
                return "m2"
            return "gap"
        io = FakeIo(toc((False, 0), (False, 1500), (True, s2), leadout=s2 + 800), kind, sessions=(2, 3))
        r = self.run_image(io)
        self.assertEqual(r["bad_sectors"], 0, r)
        self.assertTrue(r["verified"])
        self.assertEqual(len(self.read("Disc (Track 02).bin")), 1500 * RAW)
        self.assertEqual(len(self.read("Disc (Track 03).bin")), 800 * RAW)
        self.assertLess(io.last_audio, 3000 + cooked.MARGIN)     # the session gap is never read
        cue = self.read("Disc.cue").decode()
        self.assertTrue(cue.startswith("REM SESSION 01"))
        self.assertIn("REM SESSION 02", cue)

    def test_classic_data_then_music_still_works(self):
        def kind(lba):
            return "m1" if lba < 1000 else ("audio" if lba < 1600 else "gap")
        io = FakeIo(toc((True, 0), (False, 1150), (False, 1400), leadout=1600), kind)
        r = self.run_image(io)
        self.assertTrue(r["verified"], r)
        self.assertEqual(len(self.read("Disc (Track 01).bin")), 1000 * RAW)
        a2 = self.read("Disc (Track 02).bin")
        self.assertEqual(len(a2), 400 * RAW)
        self.assertEqual(a2[:RAW], audio(1000))
        self.assertEqual(self.read("Disc (Track 03).bin")[:RAW], audio(1400))
        self.assertTrue(os.path.exists(os.path.join(self.dir, "Disc.iso")))

    def test_redump_match_skips_second_pass(self):
        n = 800
        io = FakeIo(toc((True, 0), (True, 300), leadout=n), lambda lba: "m1" if lba < n else "gap")
        sha = [hashlib.sha1(rawgen.sectors(0, b"".join(user(x) for x in range(0, 300)))).hexdigest(),
               hashlib.sha1(rawgen.sectors(300, b"".join(user(x) for x in range(300, n)))).hexdigest()]
        game = ("Some Game", [("t1", 300 * RAW, 0, sha[0]), ("t2", 500 * RAW, 0, sha[1])])
        r = self.run_image(io, find_game=lambda sizes: game if sizes == [300 * RAW, 500 * RAW] else None)
        self.assertEqual(r["redump_tracks"], [True, True])
        self.assertEqual(io.reads["cooked"], n)       # one pass only

    def test_sector_unreadable_in_one_pass_is_kept_from_the_other(self):
        io = FakeIo(toc((True, 0), (True, 300), leadout=800), lambda lba: "m1" if lba < 800 else "gap")
        io.flaky = {500: 1 + cooked.TRIES}       # the whole first pass fails on it, the second reads it
        r = self.run_image(io)
        t2 = r["tracks"][1]
        self.assertEqual(t2["bad_count"], 0)
        self.assertEqual(t2["recovered"], 1)
        self.assertTrue(t2["passes_agree"])
        self.assertTrue(r["verified"], r)
        b = self.read("Disc (Track 02).bin")
        self.assertEqual(b[200 * RAW:201 * RAW], rawgen.sectors(500, user(500)))
        self.assertEqual(self.read("Disc.iso")[500 * 2048:501 * 2048], user(500))

    def test_sectors_unreadable_in_different_passes_do_not_make_the_passes_differ(self):
        io = FakeIo(toc((True, 0), leadout=400), lambda lba: "m1" if lba < 400 else "gap")
        io.flaky = {100: 1 + cooked.TRIES, 101: 1 + cooked.TRIES}
        r = self.run_image(io)
        self.assertTrue(r["tracks"][0]["passes_agree"])
        self.assertEqual(r["tracks"][0]["recovered"], 2)

    def test_sector_with_two_answers_is_reported(self):
        io = FakeIo(toc((True, 0), leadout=400), lambda lba: "m1" if lba < 400 else "gap")
        io.wobbly = {123}
        r = self.run_image(io)
        self.assertFalse(r["tracks"][0]["passes_agree"])
        self.assertEqual(r["tracks"][0]["differ_lbas"], [123])
        self.assertFalse(r["verified"])

    def test_three_sessions_stop_with_a_plain_message(self):
        io = FakeIo(toc((True, 0), (True, 20000), (True, 40000), leadout=50000), lambda lba: "m1", sessions=(3, 3))
        with self.assertRaises(cooked.UnsupportedDisc) as cm:
            self.run_image(io)
        self.assertIn("3 sessions", str(cm.exception))


if __name__ == "__main__":
    unittest.main()


class CacheDefeatTests(LayoutTests):
    def test_second_music_pass_is_not_answered_from_the_drive_cache(self):
        class LogIo(FakeIo):
            log = []

            def cooked(self, lba, n):
                self.log.append(("cooked", lba))
                return super().cooked(lba, n)

            def audio(self, lba, n):
                self.log.append(("audio", lba))
                return super().audio(lba, n)
        io = LogIo(toc((True, 0), (False, 5000), leadout=5500),
                   lambda x: "m1" if x < 5000 else "audio" if x < 5500 else "gap")
        r = self.run_image(io, passes=2)
        self.assertEqual(r.get("cache_flushed"), 1, r)
        first_audio = next(i for i, (k, _) in enumerate(io.log) if k == "audio")
        flush_idx = [i for i, (k, _) in enumerate(io.log) if k == "cooked" and i > first_audio]
        self.assertTrue(flush_idx)
        flushed = [io.log[i][1] for i in flush_idx]
        self.assertGreaterEqual(len(flushed) * cooked.AUDIO_CHUNK, cooked.FLUSH_SECTORS)
        # the second music pass comes after the flush
        self.assertTrue(any(k == "audio" and lba >= 5000 for k, lba in io.log[flush_idx[-1]:]))
        self.assertTrue(all(lba < 4000 for lba in flushed))   # far from the music run, inside the data track
