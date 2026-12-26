"""recovery-manifest.json: what a movie disc gave when it was copied, and how far such a record can be trusted."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import readrecord as rr  # noqa: E402


def rec(path="VIDEO_TS/VTS_01_1.VOB", size=20480, ranges=()):
    return {"path": path, "bytes": size, "sha256": "a" * 64, "recovered_sectors": 0,
            "unreadable_sectors": sum(-(-n // 2048) for _, n in ranges),
            "unreadable_ranges": [{"offset": o, "length": n} for o, n in ranges]}


class ManifestTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.d = self.temp.name

    def put(self, name, value):
        with open(os.path.join(self.d, name), "w", encoding="utf-8") as f:
            f.write(value if isinstance(value, str) else json.dumps(value))

    def state(self):
        return rr.describe(self.d)["state"]

    def test_a_clean_copy_is_unverified_never_verified(self):
        rr.write(self.d, rr.build([rec()], source="F:\\"))
        m = rr.load(self.d)
        self.assertEqual(m["status"], "COPIED_UNVERIFIED")
        self.assertIs(m["source_equivalence_verified"], False)
        self.assertEqual(self.state(), "unverified")
        self.assertFalse(os.path.exists(os.path.join(self.d, rr.NAME + ".tmp")))

    def test_libdvdcss_copy_provenance_survives_manifest_round_trip(self):
        provenance = {
            "copy_method": "libdvdcss_udf",
            "decrypted": True,
            "device": "F:",
            "lba_extents": [{"lba": 21308, "length": 1073739776}],
        }
        file_record = {**rec(), **provenance}
        rr.write(self.d, rr.build([file_record], source="F:\\\\"))

        saved = rr.load(self.d)["files"][0]
        for key, value in provenance.items():
            with self.subTest(field=key):
                self.assertEqual(saved[key], value)
        self.assertIs(rr.load(self.d)["source_equivalence_verified"], False)

    def test_unreadable_sectors_make_it_incomplete(self):
        rr.write(self.d, rr.build([rec(ranges=[(2048, 4096)]), rec("VIDEO_TS/VIDEO_TS.IFO")]))
        d = rr.describe(self.d)
        self.assertEqual((d["state"], d["unreadable_sectors"]), ("incomplete", 2))

    def test_a_file_or_folder_that_could_not_be_copied_makes_it_incomplete(self):
        rr.write(self.d, rr.build([rec()], not_copied=[{"path": "VIDEO_TS/VIDEO_TS.VOB", "error": "I/O"}],
                                  unlisted=[{"path": "EXTRAS", "error": "I/O"}]))
        d = rr.describe(self.d)
        self.assertEqual((d["state"], d["unreadable_sectors"], d["not_copied"]), ("incomplete", 0, 2))

    def test_no_record_is_said_as_such(self):
        self.assertIsNone(rr.load(self.d))
        self.assertEqual(self.state(), "not_recorded")

    def test_broken_records_are_invalid_never_clean_and_never_a_crash(self):
        good = rr.build([rec(ranges=[(0, 2048)])])
        bad = {"cut off": json.dumps(good)[:40], "empty": "", "a list": [], "null": "null", "no fields": {},
               "text count": {**good, "unreadable_sector_count": "1"}, "true as a count": {**good, "unreadable_sector_count": True},
               "negative": {**good, "unreadable_sector_count": -1}, "null count": {**good, "unreadable_sector_count": None},
               "newer version": {**good, "schema_version": 99}, "files is text": {**good, "files": "x"},
               "file is text": {**good, "files": ["x"]}, "status edited": {**good, "status": "COPIED_UNVERIFIED"},
               "status is a list": {**good, "status": []},
               "count edited": {**good, "unreadable_sector_count": 0, "status": "COPIED_UNVERIFIED"},
               "claims to equal the disc": {**good, "source_equivalence_verified": True},
               "checksum is no checksum": {**good, "files": [{**good["files"][0], "sha256": ["x"]}]},
               "path outside": {**good, "files": [{**good["files"][0], "path": "../../x"}]},
               "more bad sectors than the file": {**good, "unreadable_sector_count": 99,
                                                  "files": [{**good["files"][0], "unreadable_sectors": 99}]},
               "deeply nested": "[" * 100000}
        for name, value in bad.items():
            with self.subTest(name):
                self.put(rr.NAME, value)
                with self.assertRaises(rr.Invalid):
                    rr.load(self.d)
                d = rr.describe(self.d)
                self.assertEqual(d["state"], "invalid")
                self.assertTrue(d["why"])

    def test_bytes_that_are_not_text_are_invalid(self):
        with open(os.path.join(self.d, rr.NAME), "wb") as f:
            f.write(b"\xff\xfe\x00\x81")
        self.assertEqual(self.state(), "invalid")

    def test_a_bad_manifest_is_never_written(self):
        m = rr.build([rec()])
        m["unreadable_sector_count"] = 5
        with self.assertRaises(rr.Invalid):
            rr.write(self.d, m)
        self.assertEqual(os.listdir(self.d), [])

    def test_a_ruined_disc_keeps_the_right_count_with_a_shortened_list(self):
        ranges = [(i * 4096, 2048) for i in range(rr.MAX_RANGES + 7)]
        rr.write(self.d, rr.build([rec(size=1 << 30, ranges=ranges)]))
        f = rr.load(self.d)["files"][0]
        self.assertEqual(f["unreadable_sectors"], rr.MAX_RANGES + 7)
        self.assertEqual((len(f["unreadable_ranges"]), f["unreadable_ranges_left_out"]), (rr.MAX_RANGES, 7))

    def test_movie_json_and_manifest_must_agree(self):
        rr.write(self.d, rr.build([rec(ranges=[(0, 2048)])]))
        self.put("movie.json", {"unreadable_sectors": 0, "integrity_status": "COPIED_UNVERIFIED", "recovery_manifest": rr.NAME})
        self.assertEqual(self.state(), "invalid")
        self.put("movie.json", {"unreadable_sectors": 1, "integrity_status": "COMPLETED_WITH_READ_ERRORS"})
        self.assertEqual(self.state(), "incomplete")

    def test_a_manifest_that_went_missing_is_noticed(self):
        self.put("movie.json", {"unreadable_sectors": 0, "integrity_status": "COPIED_UNVERIFIED", "recovery_manifest": rr.NAME})
        self.assertEqual(self.state(), "invalid")

    def test_movies_saved_by_older_versions(self):
        for meta, want in (({"unreadable_sectors": 3, "integrity_status": "COMPLETED_WITH_READ_ERRORS"}, "incomplete"),
                           ({"unreadable_sectors": 3}, "incomplete"),
                           ({"unreadable_sectors": 0, "integrity_status": "COPIED_UNVERIFIED"}, "unverified"),
                           ({"unreadable_sectors": 0}, "not_recorded"), ({}, "not_recorded"),
                           ({"integrity_status": "NOT_RECORDED", "unreadable_sectors": 0}, "not_recorded"),
                           ({"unreadable_sectors": 0, "integrity_status": "DOWNLOADED"}, "download"),
                           ({"unreadable_sectors": "many"}, "invalid")):
            with self.subTest(meta):
                self.put("movie.json", meta)
                self.assertEqual(self.state(), want)

    def test_disc_images_use_their_own_read_record(self):
        for name, js, want in (("read_result.json", {"status": "VERIFIED", "bad_sectors": 0}, "proven"),
                               ("read_result.json", {"status": "PROTECTED", "bad_sectors": 0}, "proven"),
                               ("read_result.json", {"status": "COMPLETED_WITH_ERRORS", "bad_sectors": 12}, "incomplete"),
                               ("read_result.json", {"bad_sectors": 0}, "not_recorded")):
            with self.subTest(js):
                self.put(name, js)
                d = rr.describe(self.d)
                self.assertEqual((d["state"], d["unreadable_sectors"]), (want, js["bad_sectors"]))

    def test_names_that_leave_the_folder(self):
        for n in ("../x", "a/../../x", "/etc/passwd", "C:\\x", "\\\\nas\\share\\x", "..\\x", "", "a\0b"):
            self.assertFalse(rr.safe_name(n), n)
        for n in ("VIDEO_TS/VTS_01_1.VOB", "a..b/c", "Astérix (Track 1).bin"):
            self.assertTrue(rr.safe_name(n), n)
        self.assertEqual(rr.safe_name("1: intro.mpg"), os.name != "nt")      # a drive on Windows, a plain name on Linux


if __name__ == "__main__":
    unittest.main()
