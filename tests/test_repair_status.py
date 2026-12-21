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
