"""Export the Library as a list: a printable report (LIBRARY_REPORT.html) and a spreadsheet (LIBRARY_LIST.csv) in
the library folder, for insurance records, a printout, or checking a collection away from the app. One row per
disc; a game with no disc yet still gets a row."""
import csv
import http.server
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import libreport  # noqa: E402
import station_ui  # noqa: E402


def disc(n, st, **kw):
    d = {"disc_number": str(n), "verification_status": st, "volume_label": f"LABEL{n}", "disc_kind": "CD-ROM",
         "imaging_date": "2026-12-21 10:00:00", "image_size_bytes": "650000000", "read_errors": "0",
         "redump": "", "sha256": "ab" * 32, "image_format": "BIN/CUE"}
    d.update(kw)
    return d


LIB = [
    {"package": "Malkari", "title": "Malkari", "discs": [disc(1, "VERIFIED", redump="Malkari (USA)")],
     "state": "COMPLETE", "copies": ["original"], "expected": 1, "size": 650000000},
    {"package": "Mech_Warrior_3", "title": "MechWarrior 3", "discs": [disc(1, "COMPLETED_WITH_ERRORS", read_errors="21692"),
                                                                    disc(2, "VERIFIED")],
     "state": "COMPLETE", "copies": ["original", "fixed"], "expected": 2, "size": 1300000000},
    {"package": "Games_Disk_v1", "title": "Games Disk v1", "discs": [], "state": "IN_PROGRESS", "copies": ["original"],
     "expected": 3, "size": 0},
    {"package": "Evil", "title": "=HYPERLINK(\"http://x\")<script>alert(1)</script>", "discs": [disc(1, "VERIFIED")],
     "state": "COMPLETE", "copies": ["original"], "expected": 1, "size": 1},
]


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = libreport.export(LIB, self.tmp.name, now="2026-12-22 12:00")

    def tearDown(self):
        self.tmp.cleanup()

    def rows(self):
        with open(os.path.join(self.tmp.name, "LIBRARY_LIST.csv"), encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))

    def html(self):
        return open(os.path.join(self.tmp.name, "LIBRARY_REPORT.html"), encoding="utf-8").read()

    def test_one_row_per_disc_and_a_row_for_a_game_without_discs(self):
        r = self.rows()
        self.assertEqual([(x["Game"], x["Disc"]) for x in r][:4],
                         [("Malkari", "1"), ("MechWarrior 3", "1"), ("MechWarrior 3", "2"), ("Games Disk v1", "")])
        self.assertEqual(r[3]["Status"], "No disc saved yet (0 of 3)")

    def test_plain_status_words_and_facts(self):
        r = self.rows()
        self.assertEqual(r[0]["Status"], "Verified")
        self.assertEqual(r[0]["redump.org name"], "Malkari (USA)")
        self.assertEqual(r[1]["Status"], "Saved with errors")
        self.assertEqual(r[1]["Unreadable sectors"], "21692")
        self.assertEqual(r[1]["Repaired copy"], "yes")
        self.assertEqual(r[0]["SHA-256"], "ab" * 32)

    def test_spreadsheet_formulas_are_not_run(self):
        evil = [x for x in self.rows() if x["Folder"] == "Evil"][0]
        self.assertTrue(evil["Game"].startswith("'="), evil["Game"])

    def test_report_escapes_names_and_counts_the_library(self):
        h = self.html()
        self.assertNotIn("<script>alert(1)", h)
        self.assertIn("&lt;script&gt;", h)
        self.assertIn("4 games", h)
        self.assertIn("4 discs", h)
        self.assertIn("Needs attention: 1", h)
        self.assertIn("Sets missing discs: 1", h)
        self.assertIn("2026-12-22 12:00", h)

    def test_returns_the_file_names(self):
        self.assertEqual(self.out, {"html": "LIBRARY_REPORT.html", "csv": "LIBRARY_LIST.csv", "games": 4, "discs": 4})

    def test_writes_whole_files_only(self):
        self.assertEqual(sorted(f for f in os.listdir(self.tmp.name)), ["LIBRARY_LIST.csv", "LIBRARY_REPORT.html"])


COPIES = {("Malkari", 1): ["original", "music"], ("Mech_Warrior_3", 1): ["original", "fixed", "files"],
          ("Mech_Warrior_3", 2): ["original"], ("Evil", 1): ["original"]}


class CopiesAndMissingTests(unittest.TestCase):
    """What each disc became (repaired, patched, extracted files, music as FLAC) and which discs of a set were
    never saved: ROADMAP phase 8, "converted, skipped and unavailable content"."""

    LIB = LIB + [{"package": "Half_Life", "title": "Half-Life", "discs": [disc(1, "VERIFIED"), disc(3, "VERIFIED")],
                  "state": "COMPLETE", "copies": ["original"], "expected": 3, "size": 2}]

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        cp = {**COPIES, ("Half_Life", 1): ["original"], ("Half_Life", 3): ["original", "patched"]}
        self.out = libreport.export(self.LIB, self.tmp.name, now="2026-12-22 12:00",
                                    copies_of=lambda pkg, n: cp.get((pkg, n), []))

    def tearDown(self):
        self.tmp.cleanup()

    def rows(self):
        with open(os.path.join(self.tmp.name, "LIBRARY_LIST.csv"), encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))

    def row(self, folder, disc_n):
        return [x for x in self.rows() if x["Folder"] == folder and x["Disc"] == str(disc_n)][0]

    def test_each_disc_lists_its_copies_in_plain_words(self):
        self.assertEqual(self.row("Malkari", 1)["Copies"], "disc image; music as FLAC")
        self.assertEqual(self.row("Mech_Warrior_3", 1)["Copies"], "disc image; repaired copy; files taken out")
        self.assertEqual(self.row("Half_Life", 3)["Copies"], "disc image; patched copy")

    def test_repaired_copy_is_per_disc_not_per_game(self):
        self.assertEqual(self.row("Mech_Warrior_3", 1)["Repaired copy"], "yes")
        self.assertEqual(self.row("Mech_Warrior_3", 2)["Repaired copy"], "")

    def test_a_disc_missing_from_a_set_gets_its_own_row(self):
        self.assertEqual(self.row("Half_Life", 2)["Status"], "Not saved: the set was closed without it")
        self.assertEqual(self.row("Mech_Warrior_3", 2)["Status"], "Verified")
        r = [x for x in self.rows() if x["Folder"] == "Half_Life"]
        self.assertEqual([x["Disc"] for x in r], ["1", "2", "3"])

    def test_a_disc_not_read_yet_in_an_open_set(self):
        lib = [{"package": "Gunlok", "title": "Gunlok", "discs": [disc(2, "VERIFIED")], "state": "IN_PROGRESS",
                "copies": ["original"], "expected": 2, "size": 1}]
        libreport.export(lib, self.tmp.name, now="x")
        self.assertEqual(self.row("Gunlok", 1)["Status"], "Not saved yet")

    def test_report_shows_copies_and_missing_discs(self):
        h = open(os.path.join(self.tmp.name, "LIBRARY_REPORT.html"), encoding="utf-8").read()
        self.assertIn("<th>Copies</th>", h)
        self.assertIn("disc image; music as FLAC", h)
        self.assertIn("Not saved: the set was closed without it", h)

    def test_counts_only_saved_discs(self):
        self.assertEqual(self.out["discs"], 6)


class ExportEndpointTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.opened = []
        self.p = [mock.patch.object(station_ui, "library_root", return_value=self.tmp.name),
                  mock.patch.object(station_ui, "library", lambda: LIB),
                  mock.patch.object(station_ui.hostos, "open_path", lambda p: self.opened.append(p))]
        for p in self.p:
            p.start()
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), station_ui.H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.port = self.srv.server_address[1]

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        for p in self.p:
            p.stop()
        self.tmp.cleanup()

    def post(self, headers=None):
        h = {"X-Token": station_ui.TOKEN, "Origin": f"http://127.0.0.1:{self.port}", "Content-Type": "application/json"}
        h.update(headers or {})
        rq = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/library_export", data=b"{}", headers=h)
        try:
            with urllib.request.urlopen(rq, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_copies_come_from_the_library_folders(self):
        for c, pkg in (("original", "Malkari"), ("music", "Malkari"), ("fixed", "Mech_Warrior_3")):
            os.makedirs(os.path.join(self.tmp.name, c, pkg, "Disc_01"))
        self.post()
        with open(os.path.join(self.tmp.name, "LIBRARY_LIST.csv"), encoding="utf-8-sig", newline="") as f:
            r = {(x["Folder"], x["Disc"]): x for x in csv.DictReader(f)}
        self.assertEqual(r[("Malkari", "1")]["Copies"], "disc image; music as FLAC")
        self.assertEqual(r[("Mech_Warrior_3", "1")]["Copies"], "repaired copy")
        self.assertEqual(r[("Mech_Warrior_3", "2")]["Copies"], "")

    def test_writes_both_files_and_opens_the_report(self):
        code, body = self.post()
        self.assertEqual(code, 200)
        self.assertEqual((body["games"], body["discs"]), (4, 4))
        self.assertTrue(os.path.isfile(os.path.join(self.tmp.name, "LIBRARY_LIST.csv")))
        self.assertEqual(self.opened, [os.path.join(self.tmp.name, "LIBRARY_REPORT.html")])

    def test_needs_the_app_token(self):
        code, _ = self.post({"X-Token": "wrong"})
        self.assertEqual(code, 403)
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "LIBRARY_LIST.csv")))


if __name__ == "__main__":
    unittest.main()
