"""You can see a repair working and what it did:
- while it runs, each step names its source ("Source 2 of 5") and downloads count their MB, so the
  Station page can draw a real progress bar;
- when it ends, the result (repaired, still damaged, sources tried) is kept beside the disc and the
  Library shows it as "Last repair", also when nothing could be repaired."""
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import repair  # noqa: E402
import share  # noqa: E402
from test_online_repair import BAD, GAME, make_disc  # noqa: E402

OK = lambda p, label: {"ok": True, "verdict": "clean"}   # noqa: E731
HTML = (Path(repair.__file__).parent / "ui" / "index.html").read_text(encoding="utf-8")


class RepairProgressTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.odir = make_disc(self.tmp.name)
        self.fdir = os.path.join(self.tmp.name, "fixed")
        self.empty = os.path.join(self.tmp.name, "empty")
        os.makedirs(self.empty)
        self.good = os.path.join(self.tmp.name, "good")
        os.makedirs(self.good)
        open(os.path.join(self.good, "GAME.DAT"), "wb").write(GAME)

    def tearDown(self):
        self.tmp.cleanup()

    def test_each_step_names_its_source_number(self):
        said = []
        repair.make_fixed(self.odir, self.fdir, "T_Disc_01", BAD, [self.empty, self.good], say=said.append, check=OK)
        self.assertTrue(any(m.startswith("Source 1 of 2") for m in said), said)
        self.assertTrue(any(m.startswith("Source 2 of 2") and "Repaired" in m for m in said), said)

    def test_downloads_count_their_megabytes(self):
        said = []
        body = io.BytesIO(b"x" * (3 << 20))
        out = io.BytesIO()
        repair._copy_download(body, out, 1 << 30, 3 << 20, say=said.append, every=0)
        self.assertEqual(len(out.getvalue()), 3 << 20)
        self.assertTrue(any("3 of 3 MB" in m for m in said), said)

    def test_a_download_too_big_still_stops(self):
        with self.assertRaises(RuntimeError):
            repair._copy_download(io.BytesIO(b"x" * (3 << 20)), io.BytesIO(), 1 << 20, None, say=lambda m: None)


class LastRepairTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.odir = make_disc(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_repair_that_found_nothing_is_still_recorded(self):
        rep = repair.make_fixed(self.odir, os.path.join(self.tmp.name, "fixed"), "T_Disc_01", BAD, [], check=OK)
        repair.save_result(self.odir, rep, auto=True)
        last = repair.last_result(self.odir)
        self.assertEqual(last["repaired"], 0)
        self.assertEqual(last["still_damaged"], ["\\GAME.DAT"])
        self.assertTrue(last["auto"])
        self.assertIn("no source", last["message"])
        self.assertTrue(last["time"])

    def test_a_successful_repair_is_recorded(self):
        good = os.path.join(self.tmp.name, "good")
        os.makedirs(good)
        open(os.path.join(good, "GAME.DAT"), "wb").write(GAME)
        rep = repair.make_fixed(self.odir, os.path.join(self.tmp.name, "fixed"), "T_Disc_01", BAD, [good], check=OK)
        repair.save_result(self.odir, rep)
        last = repair.last_result(self.odir)
        self.assertEqual((last["repaired"], last["still_damaged"], last["sources"]), (1, [], 1))
        self.assertEqual(last["files"][0]["path"], "\\GAME.DAT")

    def test_no_record_means_none(self):
        self.assertIsNone(repair.last_result(self.odir))

    def test_the_record_stays_on_this_pc(self):
        self.assertTrue(repair.RESULT_FILE.endswith(share.PRIVATE_SUFFIXES))

    def test_library_shows_last_repair_and_station_has_a_repair_bar(self):
        import station_ui
        self.assertIn("last_repair", Path(station_ui.__file__).read_text(encoding="utf-8"))
        self.assertIn("Last repair", HTML)
        self.assertIn("function repairPct", HTML)


if __name__ == "__main__":
    unittest.main()


class UnreadableWholeFileTests(unittest.TestCase):
    """A file the disc gave none of the bytes of can't be byte-proven: it is only filled from a file of the same
    name, and the result says so (no "Repaired" badge unless the same source proved another file byte for byte)."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.odir = make_disc(self.tmp.name)            # GAME.DAT at LBA 100-139
        self.whole = list(range(100, 140))              # every sector of GAME.DAT unreadable

    def tearDown(self):
        self.tmp.cleanup()

    def src(self, name, data=GAME):
        d = tempfile.mkdtemp(dir=self.tmp.name)
        open(os.path.join(d, name), "wb").write(data)
        return d

    def test_a_same_size_file_with_another_name_is_not_used(self):
        rep = repair.make_fixed(self.odir, os.path.join(self.tmp.name, "f"), "T_Disc_01", self.whole,
                                [self.src("OTHER.BIN")], check=OK)
        self.assertEqual(rep["repaired"], [])
        self.assertEqual(rep["still_damaged"], ["\\GAME.DAT"])

    def test_same_name_is_used_but_marked_unproven(self):
        rep = repair.make_fixed(self.odir, os.path.join(self.tmp.name, "f"), "T_Disc_01", self.whole,
                                [self.src("GAME.DAT")], check=OK)
        self.assertEqual(rep["repaired"][0]["proof"], "name and size")
        self.assertEqual(rep["unproven_fills"], ["\\GAME.DAT"])
        md = open(os.path.join(self.tmp.name, "f", "FIXES.md"), encoding="utf-8").read()
        self.assertIn("name and size", md)
        self.assertEqual(repair.save_result(self.odir, rep)["unproven"], 1)

    def test_byte_proven_fill_says_so(self):
        rep = repair.make_fixed(self.odir, os.path.join(self.tmp.name, "f"), "T_Disc_01", BAD,
                                [self.src("GAME.DAT")], check=OK)
        self.assertEqual(rep["repaired"][0]["proof"], "bytes")
        self.assertEqual(rep["unproven_fills"], [])

    def test_labels_inside_an_image_do_not_show_temp_folders(self):
        self.assertEqual(repair._inner_label("C:\\T\\work\\img_1\\DIR\\A.DAT", "C:\\T\\work\\img_1"), "\\DIR\\A.DAT")

    def test_same_source_that_proved_another_file_backs_it(self):
        d = self.src("GAME.DAT")
        open(os.path.join(d, "README.TXT"), "wb").write(b"hello".ljust(2048, b"\0"))   # the fake disc stores it as one sector
        rep = repair.make_fixed(self.odir, os.path.join(self.tmp.name, "f"), "T_Disc_01", BAD + [24], [d], check=OK)
        proof = {r["path"]: r["proof"] for r in rep["repaired"]}
        self.assertEqual(proof["\\GAME.DAT"], "bytes")
        self.assertEqual(proof["\\README.TXT"], "name and size, same source proved \\GAME.DAT")
        self.assertEqual(rep["unproven_fills"], [])

    def test_archive_org_file_in_a_folder_is_matched_by_its_name_not_the_download_name(self):
        from unittest.mock import patch
        dl = os.path.join(self.tmp.name, "Disc1_GAME.DAT")      # how ia_fetch names Disc1/GAME.DAT locally
        open(dl, "wb").write(GAME)
        with patch.object(repair, "ia_candidates", lambda *a, **k: iter([("archive.org/x/Disc1/GAME.DAT", dl)])):
            rep = repair.make_fixed(self.odir, os.path.join(self.tmp.name, "f"), "T_Disc_01", self.whole, [],
                                    ia_items=["x"], check=OK)
        self.assertEqual([r["path"] for r in rep["repaired"]], ["\\GAME.DAT"])

    def test_a_few_matching_bytes_do_not_prove_a_file_of_another_name(self):
        nearly_whole = self.whole[1:]                     # one sector (2 KB of 80 KB) read: too little to prove it
        rep = repair.make_fixed(self.odir, os.path.join(self.tmp.name, "f"), "T_Disc_01", nearly_whole,
                                [self.src("OTHER.BIN")], check=OK)
        self.assertEqual(rep["repaired"], [])
        rep = repair.make_fixed(self.odir, os.path.join(self.tmp.name, "g"), "T_Disc_01", nearly_whole,
                                [self.src("GAME.DAT")], check=OK)
        self.assertEqual(rep["repaired"][0]["proof"], "name and size")
