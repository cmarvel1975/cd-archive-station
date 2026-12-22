"""Music tracks proven by AccurateRip and the CUETools database, and the read offset found from AccurateRip,
for discs redump.org doesn't know (most mixed-mode game CDs, every audio CD)."""
import os
import random
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import audioverify as av  # noqa: E402

RAW, FRAME = 2352, 588


def reference_ar(samples, first, last):
    """leo-bogert/accuraterip-checksum, line by line (positions from 1, skip 5 sectors at the disc's ends)."""
    n = len(samples)
    lo = 2940 if first else 0
    hi = n - 2940 if last else n
    v1 = v2 = 0
    for i, x in enumerate(samples):
        pos = i + 1
        if lo <= pos <= hi:
            v1 = (v1 + pos * x) & 0xFFFFFFFF
            p = pos * x
            v2 = (v2 + (p & 0xFFFFFFFF) + (p >> 32)) & 0xFFFFFFFF
    return v1, v2


def toc_of(starts, lead, data_first=True):
    t = []
    for i, s in enumerate(starts):
        t.append({"n": i + 1, "data": data_first and i == 0, "lba": s})
    return t + [{"n": 0xAA, "data": False, "lba": lead}]


class DiscIdTests(unittest.TestCase):
    def test_known_disc_ids(self):
        # cdtoc's documented example: CDTOC 4+96+2D2B+6256+B327+D84A
        toc = toc_of([0, 11413, 25024, 45713], 55220, data_first=False)
        self.assertEqual(av.accuraterip_id(toc), (4, 0x0002189A, 0x00087F33, 0x1F02E004))
        self.assertTrue(av.accuraterip_url(toc).endswith("/a/9/8/dBAR-004-0002189a-00087f33-1f02e004.bin"))
        self.assertEqual(av.ctdb_toc(toc), "0:11413:25024:45713:55220")

    def test_data_track_is_marked_and_left_out(self):
        toc = toc_of([0, 20000, 30000], 40000)
        n, id1, id2, _ = av.accuraterip_id(toc)
        self.assertEqual(n, 2)
        self.assertEqual(id1, 20000 + 30000 + 40000)
        self.assertEqual(id2, 20000 * 1 + 30000 * 2 + 40000 * 3)
        self.assertEqual(av.ctdb_toc(toc), "-0:20000:30000:40000")
        self.assertEqual(av.audio_tracks(toc), [(2, 20000, 30000), (3, 30000, 40000)])

    def test_cd_extra_session_gap(self):
        toc = [{"n": 1, "data": False, "lba": 0}, {"n": 2, "data": False, "lba": 9000},
               {"n": 3, "data": True, "lba": 31400}, {"n": 0xAA, "data": False, "lba": 40000}]
        self.assertEqual(av.audio_tracks(toc)[-1], (2, 9000, 20000))


class ChecksumTests(unittest.TestCase):
    def test_ar_matches_reference_code(self):
        rnd = random.Random(5)
        smp = av._samples(bytes(rnd.getrandbits(8) for _ in range(4 * 9000)))
        for first, last in ((False, False), (True, False), (False, True), (True, True)):
            self.assertEqual(av.ar_crcs(smp, first, last), reference_ar(list(smp), first, last))

    def test_frame450(self):
        smp = av._samples(bytes(range(256)) * (451 * FRAME * 4 // 256 + 1))
        want = sum((k + 1) * smp[450 * FRAME + k] for k in range(FRAME)) & 0xFFFFFFFF
        self.assertEqual(av.frame450(smp), want)

    def test_parse_accuraterip_and_ctdb(self):
        hdr = bytes([2]) + struct.pack("<III", 1, 2, 3)
        blob = hdr + struct.pack("<BII", 7, 0xAAAA, 0x1111) + struct.pack("<BII", 7, 0xBBBB, 0) \
            + hdr + struct.pack("<BII", 2, 0xAAAA, 0x1111) + struct.pack("<BII", 3, 0xCCCC, 0x2222)
        crcs, f450 = av.parse_accuraterip(blob, 2)
        self.assertEqual(crcs[0], {0xAAAA: 9})
        self.assertEqual(crcs[1], {0xBBBB: 7, 0xCCCC: 3})
        self.assertEqual(f450[1], {0x2222})
        xml = ('<ctdb><entry confidence="4" crc32="1" id="9" npar="8" stride="5880" trackcrcs="0000abcd 00001234" />'
               '<entry confidence="1" trackcrcs="0000abcd" /></ctdb>')
        c, strides = av.parse_ctdb(xml, 2)
        self.assertEqual(c[0], {0xABCD: 4})
        self.assertEqual(strides, {5880})


class SavedDiscTests(unittest.TestCase):
    """A mixed-mode disc saved without offset correction: data track 1, music tracks 2-4. The drive reads music
    `drive` samples late, as a real drive with read offset +drive does."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        rnd = random.Random(11)
        self.starts = [0, 1000, 1700, 2300]          # track 2 INDEX 01 at 1000 (its pregap file starts at 850)
        self.lead = 3000
        self.toc = toc_of(self.starts, self.lead)
        # the true audio, from LBA 850 to the lead-out plus a margin
        self.a0 = 850
        self.truth = bytes(rnd.getrandbits(8) for _ in range((self.lead + 20 - self.a0) * RAW))

    def tearDown(self):
        self.tmp.cleanup()

    def true_track(self, s, e, shift=0):
        o = (s - self.a0) * RAW + 4 * shift
        return self.truth[o:o + (e - s) * RAW]

    def save(self, drive):
        """Write the per-track BINs as a drive with read offset `drive` delivers them (no correction applied)."""
        file_starts = [850, 1700, 2300]
        ends = [1700, 2300, self.lead]
        parts = []
        for k, (fs, fe) in enumerate(zip(file_starts, ends)):
            p = os.path.join(self.dir, f"x (Track {k + 2:02d}).bin")
            o = (fs - self.a0) * RAW - 4 * drive
            seg = self.truth[max(o, 0):o + (fe - fs) * RAW]
            if o < 0:
                seg = bytes(-o) + seg
            with open(p, "wb") as f:
                f.write(seg.ljust((fe - fs) * RAW, b"\0"))
            parts.append((p, fs, fe - fs))
        cue = os.path.join(self.dir, "x.cue")
        with open(cue, "w") as f:
            f.write('FILE "x (Track 01).bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n'
                    'FILE "x (Track 02).bin" BINARY\n  TRACK 02 AUDIO\n    INDEX 00 00:00:00\n    INDEX 01 00:02:00\n'
                    'FILE "x (Track 03).bin" BINARY\n  TRACK 03 AUDIO\n    INDEX 01 00:00:00\n'
                    'FILE "x (Track 04).bin" BINARY\n  TRACK 04 AUDIO\n    INDEX 01 00:00:00\n')
        return parts, cue

    def databases(self):
        """What AccurateRip and CTDB would answer for this disc (computed from the true audio)."""
        tr = av.audio_tracks(self.toc)
        blob = bytes([len(tr)]) + struct.pack("<III", 0, 0, 0)
        crcs = []
        total = sum(e - s for _, s, e in tr) * FRAME
        for k, (_, s, e) in enumerate(tr):
            smp = av._samples(self.true_track(s, e))
            v1, v2 = av.ar_crcs(smp, k == 0, k == len(tr) - 1)
            blob += struct.pack("<BII", 12, v2, av.frame450(smp))
            data = self.true_track(s, e)
            # CTDB leaves out `stride` samples at the start of the disc and stride + (total % stride) at its end;
            # its answer gives the stride in samples (5880 = 10 sectors). Measured on Malkari (USA), whose music
            # redump.org proves: first track prefix 5880, last track suffix 7644 for 43,172,724 samples.
            crcs.append(av.ctdb_crc(data, k == 0, k == len(tr) - 1, 5880, 5880 + total % 5880))
        xml = f'<ctdb><entry confidence="3" stride="5880" trackcrcs="{" ".join(f"{c:08x}" for c in crcs)}" /></ctdb>'

        def fetch(url):
            if "accuraterip" in url:
                return blob
            return xml.encode()
        return fetch

    def test_cue_parts(self):
        parts, cue = self.save(0)
        self.assertEqual(av.parts_from_cue(cue, self.toc), [(p, s, n) for p, s, n in parts])

    def test_offset_found_from_accuraterip_and_files_corrected(self):
        parts, cue = self.save(+667)
        res = av.check(self.toc, av.parts_from_cue(cue, self.toc), self.databases(), drive_offset=None, align=True)
        self.assertEqual(res["shift"], 667)
        self.assertEqual(res["offset_source"], "AccurateRip")
        self.assertTrue(res["all_matched"], res)
        self.assertTrue(all(t["ctdb_match"] == 3 and t["accuraterip"] == 12 for t in res["tracks"]))
        with open(parts[1][0], "rb") as f:                  # track 3 is now the true audio
            self.assertEqual(f.read(), self.true_track(1700, 2300))

    def test_negative_offset(self):
        parts, cue = self.save(-30)
        res = av.check(self.toc, av.parts_from_cue(cue, self.toc), self.databases(), align=True)
        self.assertEqual(res["shift"], -30)
        self.assertTrue(res["all_matched"])

    def test_old_read_is_checked_without_changing_it(self):
        parts, cue = self.save(+102)
        before = [open(p, "rb").read() for p, _, _ in parts]
        res = av.check(self.toc, av.parts_from_cue(cue, self.toc), self.databases(), align=False)
        self.assertTrue(res["all_matched"])
        self.assertIn("kept as they are, +102 samples from that alignment", res["summary"])
        self.assertEqual(before, [open(p, "rb").read() for p, _, _ in parts])

    def test_not_in_databases_uses_drive_offset(self):
        parts, cue = self.save(+40)

        def fetch(url):
            raise OSError("HTTP Error 404: Not Found")
        res = av.check(self.toc, av.parts_from_cue(cue, self.toc), fetch, drive_offset=40, align=True)
        self.assertEqual((res["shift"], res["offset_source"]), (40, "drive"))
        self.assertEqual(res["accuraterip"], "not in the database")
        self.assertFalse(res["all_matched"])
        with open(parts[2][0], "rb") as f:
            got = f.read()
        want = self.true_track(2300, self.lead)
        self.assertEqual(got[:-160], want[:-160])          # the last 40 samples are past what the drive gave: silence

    def other_edition(self, real_crcs=False):
        """CTDB's fuzzy lookup answering with an entry for another edition: same music track lengths, a bigger
        data track, so every music track starts 500 sectors later. Its CRCs are another master's (or, with
        real_crcs, this disc's own music)."""
        fetch = self.databases()
        xml = fetch("ctdb").decode()
        tr = av.audio_tracks(self.toc)
        other = "-0:" + ":".join(str(s + 500) for _, s, _ in tr) + f":{self.lead + 500}"
        if not real_crcs:
            xml = '<ctdb><entry confidence="1" stride="5880" trackcrcs="11111111 22222222 33333333" /></ctdb>'
        xml = xml.replace("<entry ", f'<entry toc="{other}" ')

        def f(url):
            if "accuraterip" in url:
                raise OSError("HTTP Error 404: Not Found")
            return xml.encode()
        return f

    def test_another_editions_listing_is_not_a_mismatch(self):
        parts, cue = self.save(0)
        res = av.check(self.toc, av.parts_from_cue(cue, self.toc), self.other_edition(), align=False)
        self.assertEqual(res["ctdb"], "only another edition of this disc is listed")
        self.assertEqual([t["ctdb_match"] for t in res["tracks"]], [None, None, None])
        self.assertNotIn("0/3", res["summary"])
        self.assertIn("another edition", res["summary"])
        self.assertFalse(res["all_matched"])
        self.assertNotIn("no match", "\n".join(av.report_lines(res)))

    def test_another_editions_matching_music_still_proves_it(self):
        parts, cue = self.save(0)
        res = av.check(self.toc, av.parts_from_cue(cue, self.toc), self.other_edition(real_crcs=True), align=False)
        self.assertEqual([t["ctdb_match"] for t in res["tracks"]], [3, 3, 3])
        self.assertTrue(res["all_matched"])

    def test_same_toc_entry_counts_as_this_edition(self):
        parts, cue = self.save(0)
        good = self.databases()
        ours = av.ctdb_toc(self.toc)

        def fetch(url):
            if "accuraterip" in url:
                raise OSError("HTTP Error 404: Not Found")
            return good(url).replace(b"<entry ", f'<entry toc="{ours}" '.encode())
        with open(parts[1][0], "r+b") as f:
            f.seek(100000)
            f.write(b"\x01\x02\x03\x04")
        res = av.check(self.toc, av.parts_from_cue(cue, self.toc), fetch, align=False)
        self.assertEqual(res["ctdb"], "found")
        self.assertEqual([t["ctdb_match"] for t in res["tracks"]], [3, 0, 3])

    def test_ctdb_404_means_not_listed(self):
        parts, cue = self.save(0)

        def fetch(url):
            raise OSError("HTTP Error 404: Not Found")
        res = av.check(self.toc, av.parts_from_cue(cue, self.toc), fetch, align=False)
        self.assertEqual(res["ctdb"], "not in the database")

    def ctdb_only(self):
        good = self.databases()

        def fetch(url):
            if "accuraterip" in url:
                raise OSError("HTTP Error 404: Not Found")
            return good(url)
        return fetch

    def test_offset_found_from_ctdb_when_accuraterip_has_nothing(self):
        parts, cue = self.save(+102)
        before = [open(p, "rb").read() for p, _, _ in parts]
        res = av.check(self.toc, av.parts_from_cue(cue, self.toc), self.ctdb_only(), align=False)
        self.assertEqual((res["shift"], res["offset_source"]), (102, "CTDB"))
        self.assertTrue(res["all_matched"], res)
        self.assertEqual(before, [open(p, "rb").read() for p, _, _ in parts])

    def test_fresh_read_corrected_by_ctdb_offset_not_drive_list(self):
        parts, cue = self.save(-30)
        res = av.check(self.toc, av.parts_from_cue(cue, self.toc), self.ctdb_only(), drive_offset=40, align=True)
        self.assertEqual((res["shift"], res["offset_source"], res.get("realigned")), (-30, "CTDB", -30))
        self.assertTrue(res["all_matched"], res)
        with open(parts[1][0], "rb") as f:
            self.assertEqual(f.read(), self.true_track(1700, 2300))

    def test_damaged_track_is_not_matched(self):
        parts, cue = self.save(0)
        with open(parts[1][0], "r+b") as f:
            f.seek(100000)
            f.write(b"\x01\x02\x03\x04")
        res = av.check(self.toc, av.parts_from_cue(cue, self.toc), self.databases(), align=True)
        self.assertEqual([t["accuraterip"] for t in res["tracks"]], [12, 0, 12])
        self.assertFalse(res["all_matched"])


class RollingCrcTests(unittest.TestCase):
    def test_rolling_crc_equals_zlib_at_every_sample(self):
        buf = random.Random(3).randbytes(4 * 900)
        W = 4 * 500
        got = list(av.rolling_crc32(buf, W))
        self.assertEqual(len(got), 401)
        for i, c in enumerate(got):
            self.assertEqual(c, zlib.crc32(buf[4 * i:4 * i + W]), i)


class CtdbEdgesTests(unittest.TestCase):
    def test_prefix_and_suffix_as_measured_on_malkari(self):
        self.assertEqual(av.ctdb_trim(5880, 43172724), (5880, 7644))


class DiscFactsTests(unittest.TestCase):
    def test_cd_text_packs(self):
        import scsi

        def pack(kind, trk, seq, text12, block=0):
            return bytes([kind, trk, seq, block << 4]) + text12.ljust(12, b"\0")[:12] + b"\0\0"
        # album title "Game OST", track 1 "Intro", track 2 "Battle Theme" running across packs
        raw = b"Game OST\0Intro\0Battle Theme\0"
        packs = b"".join(pack(0x80, 0, i, raw[i * 12:(i + 1) * 12]) for i in range((len(raw) + 11) // 12))
        packs += pack(0x81, 0, 9, b"Composer\0")
        packs += pack(0x80, 0, 10, b"Titre\0", block=1)          # second language block: ignored
        t = scsi.parse_cd_text(packs)
        self.assertEqual(t["album"], {"title": "Game OST", "performer": "Composer"})
        self.assertEqual(t["tracks"], {1: {"title": "Intro"}, 2: {"title": "Battle Theme"}})


if __name__ == "__main__":
    unittest.main()
