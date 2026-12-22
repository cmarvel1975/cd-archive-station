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
