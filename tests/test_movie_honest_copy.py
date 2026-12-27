"""A movie disc's saved original never passes for more than it is: unreadable data is recorded, cut-off copies are
rejected, and filesystem reads are not blocked merely because MPEG sectors look CSS-scrambled."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import fixity  # noqa: E402
import movies  # noqa: E402
import readrecord  # noqa: E402

S = movies.SECTOR


def encode_ok(ff, inputs, out, *a, **k):
    Path(out).write_bytes(b"mp4" * 100)
    return [out]


def encode_fails(*a, **k):
    raise RuntimeError("simulated encoder failure")


class Disc:
    """Opens source files whose given sectors, or whole files, can't be read."""
    def __init__(self, bad=None, closed=()):
        self.bad, self.closed = bad or {}, closed

    def __call__(self, path):
        name = os.path.basename(path)
        if name in self.closed:
            raise OSError(5, "Input/output error")
        return _File(path, self.bad.get(name, ()))


class _File:
    def __init__(self, path, bad):
        self.f, self.bad, self.pos = open(path, "rb", buffering=0), bad, 0

    def seek(self, pos):
        self.pos = pos

    def read(self, n):
        if any(s in self.bad for s in range(self.pos // S, (self.pos + n - 1) // S + 1)):
            raise OSError(22, "Invalid argument")
        self.f.seek(self.pos)
        return self.f.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.f.close()


class HonestCopyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.src, self.lib = root / "dvd", root / "library" / "movies"
        vts = self.src / "VIDEO_TS"
        vts.mkdir(parents=True)
        (self.src / "AUDIO_TS").mkdir()
        for name, sectors in (("VIDEO_TS.IFO", 2), ("VIDEO_TS.VOB", 4), ("VTS_01_0.IFO", 2), ("VTS_01_1.VOB", 60)):
            (vts / name).write_bytes(b"".join(bytes([i % 250 + 1]) * S for i in range(sectors)))
        os.utime(self.src / "AUDIO_TS", (1_000_000_000, 1_000_000_000))
        self.before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.src.rglob("*") if p.is_file()}
        self.vob = str(vts / "VTS_01_1.VOB")
        self.scan = {"source": str(self.src), "kind": "dvd", "label": "HOME", "whole_disc": True,
                     "items": [{"id": "VTS_01", "name": "Title set 1", "files": [self.vob], "size": 60 * S}]}
        self.dest = self.lib / "Home" / "Disc_01"

    def run_with(self, fn, disc=None, encode=encode_ok, extra=()):
        ps = [patch.object(movies.tools, "ffmpeg", return_value="ffmpeg"), patch.object(movies, "probe", return_value=60),
              patch.object(movies, "encoders", return_value=set()), patch.object(movies, "pick_codec", return_value=("h264",)),
              patch.object(movies, "encode", side_effect=encode), patch.object(movies, "_open_src", disc or Disc()),
              patch.object(movies.time, "sleep", lambda s: None), *extra]
        for p in ps:
            p.start()
        try:
            return fn()
        finally:
            for p in reversed(ps):
                p.stop()

    def backup(self, disc=None, encode=encode_ok, extra=(), **kw):
        opener = disc or Disc()

        def copy(*a, _copy=movies.copy_file, **k):
            return _copy(*a, **{**k, "open_src": opener})
        return self.run_with(lambda: movies.backup(self.scan, ["VTS_01"], str(self.lib), "Home", disc=1, log=lambda m: None,
                                                   status=lambda *a: None, **kw), opener, encode,
                             (patch.object(movies, "copy_file", copy), *extra))

    def retry(self, encode=encode_ok):
        return self.run_with(lambda: movies.retry(str(self.lib), "Home", 1, log=lambda m: None, status=lambda *a: None),
                             encode=encode)

    def health(self):
        return fixity.check([str(self.lib)])["discs"][0]

    # ---- what is written down
    def test_a_clean_disc(self):
        meta = self.backup()
        m = readrecord.load(str(self.dest))
        self.assertEqual((meta["integrity_status"], m["status"]), ("COPIED_UNVERIFIED",) * 2)
        self.assertIs(meta["source_equivalence_verified"], False)
        self.assertEqual({f["path"] for f in m["files"]}, {"VIDEO_TS/VIDEO_TS.IFO", "VIDEO_TS/VIDEO_TS.VOB",
                                                           "VIDEO_TS/VTS_01_0.IFO", "VIDEO_TS/VTS_01_1.VOB"})
        for f in m["files"]:
            self.assertEqual(f["sha256"], movies.sha256(str(self.src / f["path"])))
        d = self.health()
        self.assertTrue(d["ok"])
        self.assertEqual(len(d["files"]), 7)                 # 4 originals, the MP4 and both read records
        self.assertEqual(d["read"]["state"], "unverified")

    def test_the_source_is_never_changed(self):
        self.backup(Disc({"VTS_01_1.VOB": {3}}))
        self.assertEqual({p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.src.rglob("*") if p.is_file()}, self.before)

    def test_empty_folders_and_their_dates_are_kept(self):
        self.backup()
        d = self.dest / "original" / "AUDIO_TS"
        self.assertTrue(d.is_dir())
        self.assertEqual(int(d.stat().st_mtime), 1_000_000_000)

    def test_unreadable_sectors_are_exact_in_the_manifest_and_not_called_complete(self):
        bad = {5, 6, 40}
        meta = self.backup(Disc({"VTS_01_1.VOB": bad}))
        m = readrecord.load(str(self.dest))
        f = next(x for x in m["files"] if x["path"].endswith("VTS_01_1.VOB"))
        self.assertEqual(f["unreadable_ranges"], [{"offset": 5 * S, "length": 2 * S}, {"offset": 40 * S, "length": S}])
        self.assertEqual((meta["unreadable_sectors"], meta["integrity_status"]), (3, "COMPLETED_WITH_READ_ERRORS"))
        saved = (self.dest / "original/VIDEO_TS/VTS_01_1.VOB").read_bytes()
        orig = Path(self.vob).read_bytes()
        for i in range(60):
            self.assertEqual(saved[i * S:(i + 1) * S], b"\0" * S if i in bad else orig[i * S:(i + 1) * S])
        d = self.health()
        self.assertTrue(d["ok"], "the saved files did not change")
        self.assertEqual((d["read"]["state"], d["read"]["unreadable_sectors"]), ("incomplete", 3))

    def test_a_long_skipped_area_has_exact_ranges_too(self):
        bad = set(range(8, 8 + movies.BAD_RUN + 9))
        self.backup(Disc({"VTS_01_1.VOB": bad}))
        f = next(x for x in readrecord.load(str(self.dest))["files"] if x["path"].endswith("VTS_01_1.VOB"))
        self.assertEqual(f["unreadable_ranges"], [{"offset": 8 * S, "length": len(bad) * S}])
        self.assertEqual(f["unreadable_sectors"], len(bad))

    def test_a_menu_that_can_not_be_opened_is_listed_and_the_rest_is_saved(self):
        meta = self.backup(Disc(closed=("VIDEO_TS.VOB",)))
        m = readrecord.load(str(self.dest))
        self.assertEqual([x["path"] for x in m["not_copied"]], ["VIDEO_TS/VIDEO_TS.VOB"])
        self.assertEqual((meta["not_copied"], meta["integrity_status"]), (1, "COMPLETED_WITH_READ_ERRORS"))
        self.assertFalse((self.dest / "original/VIDEO_TS/VIDEO_TS.VOB").exists())

    def test_the_movie_itself_not_opening_fails_and_leaves_nothing(self):
        with self.assertRaisesRegex(RuntimeError, "can't be opened"):
            self.backup(Disc(closed=("VTS_01_1.VOB",)))
        self.assertFalse((self.lib / "Home").exists())

    def test_a_folder_that_can_not_be_listed_is_not_passed_over_in_silence(self):
        real = os.walk

        def walk(top, *a, onerror=None, **k):
            if os.path.realpath(top) == os.path.realpath(self.src) and onerror:
                onerror(OSError(5, "Input/output error", os.path.join(top, "EXTRAS")))
            return real(top, *a, onerror=onerror, **k)
        meta = self.backup(extra=(patch.object(movies.os, "walk", walk),))
        self.assertEqual(readrecord.load(str(self.dest))["unlisted_folders"], [{"path": "EXTRAS", "error": "Input/output error"}])
        self.assertEqual(meta["integrity_status"], "COMPLETED_WITH_READ_ERRORS")

    def test_a_size_the_disc_does_not_tell_is_an_error_not_an_empty_file(self):
        with self.assertRaises(OSError):
            movies.copy_file(str(self.src / "gone.vob"), str(self.lib / "gone.vob"), log=lambda m: None)
        self.assertFalse((self.lib / "gone.vob").exists())

    @unittest.skipIf(os.name == "nt", "Windows discs have no links")
    def test_a_link_off_the_disc_is_not_followed(self):
        secret = Path(self.temp.name) / "secret.txt"
        secret.write_text("private")
        (self.src / "readme.txt").symlink_to(secret)
        self.backup()
        self.assertFalse((self.dest / "original/readme.txt").exists())
        self.assertIn("outside the disc", readrecord.load(str(self.dest))["not_copied"][0]["error"])

    @unittest.skipIf(os.name == "nt", "Windows discs have no links")
    def test_linked_folders_are_listed_not_followed(self):
        private = Path(self.temp.name) / "private"
        private.mkdir()
        (private / "secret.txt").write_text("private")
        (self.src / "outside").symlink_to(private)
        real = next(p for p in self.src.iterdir() if p.is_dir() and not p.is_symlink())
        (self.src / "again").symlink_to(real)
        self.backup()
        self.assertFalse((self.dest / "original/outside").exists())
        self.assertFalse((self.dest / "original/again").exists())
        m = readrecord.load(str(self.dest))
        self.assertEqual([x["path"] for x in m["unlisted_folders"]], ["outside"])
        self.assertEqual(m["status"], "COMPLETED_WITH_READ_ERRORS")

    @unittest.skipIf(os.name == "nt", "names Windows does not allow")
    def test_odd_linux_file_names_do_not_break_the_copy(self):
        for n in ("1: intro.txt", "back\\slash.txt", os.fsdecode(b"caf\xe9.txt")):
            (self.src / n).write_text("x")
        self.backup()
        d = self.health()
        self.assertTrue(d["ok"], [f for f in d["files"] if f["state"] != "ok"])
        self.assertEqual(len(d["files"]), 10)
        fixity.save(str(self.lib.parent), fixity.check([str(self.lib)]))

    # ---- failures and interruptions
    def test_a_manifest_that_can_not_be_written_keeps_the_copy_but_not_as_finished(self):
        with self.assertRaises(OSError):
            self.backup(Disc({"VTS_01_1.VOB": {7}}), extra=(
                patch.object(movies.readrecord, "write", side_effect=OSError(28, "No space left on device")),))
        self.assertTrue((self.dest / "original/VIDEO_TS/VTS_01_1.VOB").is_file())
        self.assertFalse((self.dest / "movie.json").exists())
        self.assertEqual(movies.library(str(self.lib)), [])
        self.assertFalse(movies.unfinished(str(self.lib))[0]["interrupted"])
        meta = self.retry()                                      # the count comes back from recovery.jsonl
        self.assertEqual((meta["unreadable_sectors"], meta["integrity_status"]), (1, "COMPLETED_WITH_READ_ERRORS"))

    def test_power_lost_between_two_files_is_a_cut_off_copy(self):
        class PowerCut(BaseException):
            pass
        real, n = movies.copy_file, []

        def copy(*a, **k):
            if len(n) == 2:
                raise PowerCut
            n.append(1)
            return real(*a, **k)
        with self.assertRaises(PowerCut):
            self.run_with(lambda: movies.backup(self.scan, ["VTS_01"], str(self.lib), "Home", disc=1, log=lambda m: None,
                                                status=lambda *a: None), extra=(patch.object(movies, "copy_file", copy),))
        self.assertFalse(list(self.dest.rglob("*.part")))          # nothing half written gives it away
        self.assertTrue(movies.unfinished(str(self.lib))[0]["interrupted"])
        with self.assertRaisesRegex(RuntimeError, "did not finish"):
            self.retry()
        self.backup()                                              # reading the disc again starts clean
        self.assertEqual(self.health()["read"]["state"], "unverified")
        self.assertFalse((self.dest / movies.COPYING).exists())

    def test_reading_again_does_not_add_the_old_errors(self):
        (self.dest / "original").mkdir(parents=True)
        (self.dest / "original" / "x.part").write_bytes(b"half")
        (self.dest / "recovery.jsonl").write_text(json.dumps({"event": "sector_substituted"}) + "\n")
        self.backup(encode=encode_ok)
        self.assertNotIn("sector_substituted", (self.dest / "recovery.jsonl").read_text())

    def test_a_failed_copy_leaves_what_was_already_in_the_folder(self):
        self.dest.mkdir(parents=True)
        (self.dest / "notes.txt").write_text("tape 4, filmed by grandpa")
        with self.assertRaises(RuntimeError):
            self.backup(Disc(closed=("VTS_01_1.VOB",)))
        self.assertEqual((self.dest / "notes.txt").read_text(), "tape 4, filmed by grandpa")
        self.assertFalse((self.dest / "original").exists())

    def test_the_original_has_checksums_before_the_movie_is_made(self):
        with self.assertRaises(RuntimeError):
            self.backup(encode=encode_fails)
        d = self.health()
        self.assertTrue(d["ok"])
        self.assertIn("original/VIDEO_TS/VTS_01_1.VOB", [f["name"] for f in d["files"]])

    def test_damage_between_the_copy_and_the_retry_is_not_signed_off(self):
        with self.assertRaises(RuntimeError):
            self.backup(encode=encode_fails)
        saved = self.dest / "original/VIDEO_TS/VTS_01_1.VOB"
        data = bytearray(saved.read_bytes())
        data[100] ^= 0xFF
        saved.write_bytes(data)
        meta = self.retry()
        self.assertEqual(meta["original_changed"], ["original/VIDEO_TS/VTS_01_1.VOB"])
        d = self.health()
        self.assertFalse(d["ok"])
        self.assertEqual([f["name"] for f in d["files"] if f["state"] == "changed"], ["original/VIDEO_TS/VTS_01_1.VOB"])

    def test_an_older_saved_original_without_any_record_is_not_called_clean(self):
        with self.assertRaises(RuntimeError):
            self.backup(encode=encode_fails)
        for n in ("pending.json", "recovery.jsonl", readrecord.NAME):
            (self.dest / n).unlink()
        self.assertEqual(self.retry()["integrity_status"], "NOT_RECORDED")

    def test_an_older_log_with_a_skipped_area_is_counted_in_full(self):
        log = self.dest / "recovery.jsonl"
        self.dest.mkdir(parents=True)
        log.write_text("\n".join(json.dumps(e) for e in (
            {"event": "sector_substituted"}, {"event": "range_skipped", "length": 100 * S},
            {"event": "sector_recovered", "retry": "edges of a skipped area"}, {"event": "sector_recovered"}, "junk")))
        self.assertEqual(movies._logged_errors(str(log)), (100, True))

    # ---- encrypted discs
    def test_legacy_css_detector_does_not_block_folder_backup(self):
        pack = bytearray(S)
        pack[0:4], pack[4], pack[13] = b"\x00\x00\x01\xba", 0x44, 0xF8
        pack[14:18], pack[20] = b"\x00\x00\x01\xe0", 0x30 | 0x80
        Path(self.vob).write_bytes(bytes(pack) * 60)
        with self.assertRaisesRegex(RuntimeError, "simulated encoder failure"):
            self.backup(encode=encode_fails)
        self.assertTrue((self.dest / "original" / "VIDEO_TS" / "VTS_01_1.VOB").is_file())
        manifest = readrecord.load(str(self.dest))
        self.assertFalse(manifest["source_equivalence_verified"])

    def test_what_the_person_is_told(self):
        import station_ui
        self.assertEqual(station_ui.movie_gaps({"unreadable_sectors": 0}), "")
        t = station_ui.movie_gaps({"unreadable_sectors": 1200, "not_copied": 1, "original_changed": ["x"]})
        for part in ("not a complete copy", "1,200 spot(s)", "1 file(s)", "Keep the disc", "changed since"):
            self.assertIn(part, t)

    def test_a_friend_sees_that_the_original_has_errors(self):
        import station_ui
        self.backup(Disc({"VTS_01_1.VOB": {5}}))
        with patch.object(station_ui, "library_root", return_value=str(self.lib.parent)), \
                patch.object(station_ui, "library", return_value=[]):
            row = next(x for x in station_ui.share_catalogue() if x["package"] == "movies/Home")
        self.assertEqual(row["discs"][0]["status"], "COMPLETED_WITH_ERRORS")


if __name__ == "__main__":
    unittest.main()
