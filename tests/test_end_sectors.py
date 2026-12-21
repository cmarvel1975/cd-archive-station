"""The last one or two sectors of a data track that no drive command reads are not damage when they lie
after the end of the file system:

* a disc written track-at-once (most home-burned CD-Rs) ends every track with two run-out blocks the writer
  never fills with data: the TOC counts them, nothing can read them (seen on 5 of the 9 discs saved on
  Dec 20 that ended "with errors");
* on a mixed-mode disc (data track, then music) the last two sectors before the music can already belong to
  the music's pause: redump.org's Half-Life (USA) cuts the data track there (track 1 = 134,667 sectors, our
  TOC-based cut gave 134,669 with the last two unreadable as data).

They must not be retried for minutes, must not be counted as damage, and on a mixed-mode disc they go to the
music track as part of its pause, where they are read as music."""
import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import deepread  # noqa: E402
from fakedisc import Clock, FakeDrive  # noqa: E402
from scsi import ScsiError  # noqa: E402

RAW = 2352
COUNT = 6000
FILES = [("README.TXT", 24, 1), ("GAME.DAT", 100, 5800)]


def music(lba):
    return (b"M" + (lba & 0xFFFFFF).to_bytes(3, "little")) * (RAW // 4)


class MixedDrive(FakeDrive):
    """Data sectors 0..data_end-1, then music: the music track's TOC entry is `pause` sectors after data_end.
    Music sectors cannot be read as data."""

    def __init__(self, data_end, pause, music_len, files, **kw):
        super().__init__(data_end, files, **kw)
        self.data_end, self.total = data_end, data_end + pause + music_len
        self.track2 = data_end + pause

    def toc(self):
        return [{"n": 1, "data": True, "lba": 0, "ctrl": 4}, {"n": 2, "data": False, "lba": self.track2, "ctrl": 0},
                {"n": 0xAA, "data": False, "lba": self.total}]

    def capacity(self):
        return self.total

    def read_cd(self, lba, count, c2=True, audio=False):
        if audio:
            self.clock.now += self.GOOD_COST * count
            return [(music(x) if x < self.total else bytes(RAW), bytes(294)) for x in range(lba, lba + count)]
        if lba + count > self.data_end:
            self.clock.now += self.BAD_COST if count == 1 else self.TIMEOUT
            raise ScsiError("unrecovered read error", 0x03, 0x11)
        return super().read_cd(lba, count, c2, audio)


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        deepread.MAP_FILE = os.path.join(self.tmp.name, ".readmap.json")
        deepread.LOG = os.path.join(self.tmp.name, "read_log.jsonl")

    def tearDown(self):
        deepread.MAP_FILE = deepread.LOG = None
        self.tmp.cleanup()

    def _image(self, drive, find_games=None):
        with patch.object(deepread, "Drive", lambda letter: drive), patch.object(deepread, "time", drive.clock):
            t0 = drive.clock.now
            res = deepread.image("E", self.tmp.name, "Test", plan="deep", budget_min=30, find_games=find_games)
            return res, drive.clock.now - t0



class EndSectorTests(_Base):
    def test_two_unreadable_run_out_sectors_after_the_file_system_are_not_damage(self):
        drive = FakeDrive(COUNT, FILES, bad={COUNT - 2, COUNT - 1}, vol=COUNT - 2, clock=Clock())
        res, took = self._image(drive)
        self.assertEqual(res["runout"], [COUNT - 2, COUNT - 1])
        self.assertEqual(res["bad_sectors"], 0)
        self.assertEqual(res["unrecovered"], [])
        self.assertEqual(res["tracks"][0]["bad_count"], 0)
        self.assertTrue(res["files_verified"])
        self.assertFalse(res["verified"])          # nothing outside proves those two sectors
        # each run-out sector is tried a few times in the first pass, never in the repair rounds
        self.assertLess(took, 300, f"took {took:.0f} s")

    def test_unreadable_last_sector_inside_the_file_system_is_damage(self):
        drive = FakeDrive(COUNT, FILES, bad={COUNT - 1}, clock=Clock())
        res, _ = self._image(drive)
        self.assertEqual(res.get("runout", []), [])
        self.assertEqual([u["lba"] for u in res["unrecovered"]], [COUNT - 1])
        self.assertFalse(res.get("files_verified"))

    def test_only_the_last_two_sectors_can_be_run_out(self):
        bad = set(range(COUNT - 5, COUNT))
        drive = FakeDrive(COUNT, FILES, bad=bad, vol=COUNT - 10, clock=Clock())
        res, _ = self._image(drive)
        self.assertEqual(res["runout"], [COUNT - 2, COUNT - 1])
        self.assertEqual([u["lba"] for u in res["unrecovered"]], [COUNT - 5, COUNT - 4, COUNT - 3])

    def test_redump_proves_a_disc_whose_dump_leaves_the_run_out_out(self):
        drive = FakeDrive(COUNT, FILES, bad={COUNT - 2, COUNT - 1}, vol=COUNT - 2, clock=Clock())
        import rawgen
        want = hashlib.sha1(b"".join(rawgen.sector_ref(l, drive.user.get(l, bytes(2048))) for l in range(COUNT - 2))).hexdigest()
        roms = [("Test Game (USA).bin", (COUNT - 2) * RAW, 0, want)]

        def find(sizes):
            return [("Test Game (USA)", roms)] if sizes == [(COUNT - 2) * RAW] else []
        res, _ = self._image(drive, find)
        self.assertEqual(res["redump_game"], "Test Game (USA)")
        self.assertTrue(res["redump_exact"])
        self.assertTrue(res["verified"])
        self.assertEqual(res["redump_trim"], 2)

    def test_mixed_mode_last_two_data_sectors_belong_to_the_music_pause(self):
        D = 5998
        drive = MixedDrive(D, 152, 3000, FILES, vol=5900, clock=Clock())
        res, took = self._image(drive)
        self.assertEqual(res["tracks"][0]["sectors"], D)
        self.assertEqual(res["tracks"][0]["bad_count"], 0)
        self.assertEqual(res["bad_sectors"], 0)
        self.assertEqual(os.path.getsize(os.path.join(self.tmp.name, "Test (Track 01).bin")), D * RAW)
        t2 = open(os.path.join(self.tmp.name, "Test (Track 02).bin"), "rb").read()
        self.assertEqual(len(t2), 3152 * RAW)                    # the pause is 152 sectors, not the usual 150
        self.assertEqual(t2[:RAW], music(D))
        cue = open(os.path.join(self.tmp.name, "Test.cue"), encoding="utf-8").read()
        self.assertIn("INDEX 01 00:02:02", cue)
        self.assertTrue(res["verified"])
        self.assertLess(took, 300, f"took {took:.0f} s")


if __name__ == "__main__":
    unittest.main()


class SavedReadTests(_Base):
    """Discs saved before this rule: the same judgement made later from the saved files (no drive)."""

    def _old_image(self, drive):
        with patch.object(deepread, "END_SECTORS", 0):
            res, _ = self._image(drive)
        return res

    def test_saved_disc_with_run_out_sectors_becomes_files_verified(self):
        drive = FakeDrive(COUNT, FILES, bad={COUNT - 2, COUNT - 1}, vol=COUNT - 2, clock=Clock())
        old = self._old_image(drive)
        self.assertEqual(old["bad_sectors"], 2)
        new = deepread.reassess(self.tmp.name, "Test", old)
        self.assertEqual(new["runout"], [COUNT - 2, COUNT - 1])
        self.assertEqual(new["bad_sectors"], 0)
        self.assertEqual(new["unrecovered_runs"], [])
        self.assertTrue(new["files_verified"])
        self.assertFalse(new["verified"])

    def test_saved_disc_is_proven_by_redump_at_its_dump_size(self):
        drive = FakeDrive(COUNT, FILES, bad={COUNT - 1}, vol=COUNT - 2, clock=Clock())
        old = self._old_image(drive)
        import rawgen
        want = hashlib.sha1(b"".join(rawgen.sector_ref(l, drive.user.get(l, bytes(2048))) for l in range(COUNT - 2))).hexdigest()

        def find(sizes):
            return [("Test Game (USA)", [("x.bin", (COUNT - 2) * RAW, 0, want)])] if sizes == [(COUNT - 2) * RAW] else []
        new = deepread.reassess(self.tmp.name, "Test", old, find)
        self.assertTrue(new["verified"])
        self.assertEqual(new["redump_game"], "Test Game (USA)")

    def test_saved_mixed_mode_disc_data_track_proven_by_redump_track_one(self):
        D = 5998
        drive = MixedDrive(D, 152, 3000, FILES, vol=5900, clock=Clock())
        old = self._old_image(drive)
        self.assertEqual(old["tracks"][0]["bad_count"], 2)
        import rawgen
        want = hashlib.sha1(b"".join(rawgen.sector_ref(l, drive.user.get(l, bytes(2048))) for l in range(D))).hexdigest()

        def first(size, tracks):
            return [("Test Game (USA)", [("t1.bin", D * RAW, 0, want), ("t2.bin", 1, 0, "")])] if size == D * RAW and tracks == 2 else []
        new = deepread.reassess(self.tmp.name, "Test", old, None, first)
        self.assertEqual(new["redump_data"], "Test Game (USA)")
        self.assertEqual(new["runout"], [D, D + 1])
        self.assertEqual(new["tracks"][0]["bad_count"], 0)


class ProveSavedTests(_Base):
    """Library -> Re-check discs with errors: the saved disc's result, report and library row change."""

    def test_saved_disc_status_changes_to_files_verified(self):
        import json
        import cdarchive
        lib = os.path.join(self.tmp.name, "lib")
        ddir = os.path.join(lib, "original", "Linux_Tools", "Disc_01")
        os.makedirs(ddir)
        drive = FakeDrive(COUNT, FILES, bad={COUNT - 2, COUNT - 1}, vol=COUNT - 2, clock=Clock())
        with patch.object(deepread, "END_SECTORS", 0), patch.object(deepread, "Drive", lambda letter: drive), \
                patch.object(deepread, "time", drive.clock):
            res = deepread.image("E", ddir, "Linux_Tools_Disc_01", plan="deep", budget_min=30)
        res.pop("files")
        res.update(status="COMPLETED_WITH_ERRORS", mount_test="mount test passed: all 2 files present with identical sizes")
        json.dump(res, open(os.path.join(ddir, "read_result.json"), "w"))
        g = {"LIB": lib, "ROOT": os.path.join(lib, "original"), "INV": os.path.join(lib, "INVENTORY.csv"),
             "SESSION": os.path.join(lib, "SESSION_LOG.md"), "REPORT": os.path.join(lib, "ARCHIVAL_REPORT.md"),
             "APPLOG_DIR": os.path.join(lib, "logs")}
        with patch.multiple(cdarchive, **g):
            cdarchive.append_inventory({**{k: "" for k in cdarchive.FIELDS}, "software_package": "Linux_Tools",
                                        "title": "Linux Tools", "disc_number": 1, "verification_status": "COMPLETED_WITH_ERRORS",
                                        "read_errors": 2})
            self.assertEqual(cdarchive.prove_saved("Linux_Tools", 1), ("COMPLETED_WITH_ERRORS", "FILES_VERIFIED"))
            row = cdarchive.rows()[0]
        self.assertEqual(row["verification_status"], "FILES_VERIFIED")
        self.assertEqual(row["read_errors"], "0")
        saved = json.load(open(os.path.join(ddir, "read_result.json")))
        self.assertEqual(saved["status"], "FILES_VERIFIED")
        self.assertIn("hold no file", saved["verdict"])
        self.assertIn("FILES_VERIFIED", open(os.path.join(ddir, "READ_REPORT.md"), encoding="utf-8").read())
