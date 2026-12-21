"""Problems the app runs into can become GitHub issues, without anything personal in them."""
import os
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import bugreport  # noqa: E402

CRASH = r'''> repair --package Mech_Warrior_3 --disc 1 --auto
Traceback (most recent call last):
  File "C:\Users\chris\cdarchive\cdarchive.py", line 2041, in cmd_repair
    rep = repair.make_fixed(odir, fdir)
  File "D:\cdarchive\repair.py", line 512, in make_fixed
    cand = open(path, "rb").read()
PermissionError: [Errno 13] Permission denied: 'C:\\Users\\chris\\AppData\\Local\\Temp\\x\\DATA1.CAB'
< finished with exit code 1'''


class ScrubTests(unittest.TestCase):
    def test_personal_details_are_removed(self):
        t = bugreport.scrub(r"C:\Users\chris\x /home/shawn/y DIGIDESKTOP me@example.com 10.36.12.2 "
                            "ghp_abcdefghijklmnopqrstuvwxyz0123 token=abc123 github_pat_11ABCDEFGHIJKLMNOPQRSTUV_xyz",
                            names=["DIGIDESKTOP"])
        for bad in ("chris", "shawn", "DIGIDESKTOP", "me@example.com", "10.36.12.2", "ghp_", "abc123", "github_pat_"):
            self.assertNotIn(bad, t)
        self.assertIn("<path>", t)

    def test_links_typed_options_and_other_secrets_are_removed(self):
        """Cases from the independent review of 0.16.4."""
        cases = {
            "> repair: --package X --source https://www.dropbox.com/s/abc123/g.zip?dl=1 --notes my aunt's discs": "abc123",
            "Looking for the damaged files in https://mega.nz/file/AbCd#SECRETKEY": "SECRETKEY",
            "https://b.s3.amazonaws.com/a?X-Amz-Credential=AKIAX&X-Amz-Signature=deadbeef": "AKIAX",
            "access_token=abc123x client_secret=zzz9": "abc123x",
            "Authorization: Bearer XYZXYZXYZXYZ": "XYZXYZXYZXYZ",
            r"D:\Maria Lopez games\GAME.DAT": "Lopez",
            r"\\NAS\maria\iso\x.bin": "maria",
            "C%3A%5CUsers%5Cmaria%5Cx.txt": "maria",
            "/media/shawn/DISC/SETUP.EXE": "shawn",
            "/run/media/shawn/DISC": "shawn",
            "chris@contoso.com": "contoso",
            "fe80::1ff:fe23:4567:890a": "fe80",
            "friend code NFDT-M3EK-R6FQ": "NFDT",
            "AQAAANCMnd8BFdERjHoAwE/Cl+sBAAAA4lYxqJ8vYk2Kxyz0123456789abcdef==": "AQAAANCMnd8",
        }
        for text, secret in cases.items():
            self.assertNotIn(secret, bugreport.scrub(text, names=["maria"]), text)

    def test_what_a_developer_needs_stays(self):
        t = bugreport.scrub('  File "D:\\cdarchive\\repair.py", line 512, in make_fixed\n2026-12-21 20:08:05 Source 2 of 5')
        for keep in ("repair.py", "line 512", "make_fixed", "20:08:05", "Source 2 of 5"):
            self.assertIn(keep, t)

    def test_report_body_is_scrubbed(self):
        rep = bugreport.build("repair", "0.16.4", CRASH.splitlines(), meta={"title": "MechWarrior 3", "disc": "1"})
        self.assertNotIn("chris", rep["body"])
        self.assertIn("PermissionError", rep["title"])
        self.assertIn("MechWarrior 3", rep["body"])
        self.assertIn("cdas-fp:" + rep["fingerprint"], rep["body"])
        self.assertEqual(rep["labels"], ["auto-report"])


class FingerprintTests(unittest.TestCase):
    def test_same_crash_on_another_pc_and_file_has_the_same_fingerprint(self):
        other = CRASH.replace("chris", "shawn").replace("DATA1.CAB", "SETUP.EXE").replace("2041", "2050")
        self.assertEqual(bugreport.fingerprint("repair", CRASH), bugreport.fingerprint("repair", other))

    def test_a_different_crash_differs(self):
        other = CRASH.replace("PermissionError: [Errno 13] Permission denied", "ValueError: bad sector map")
        self.assertNotEqual(bugreport.fingerprint("repair", CRASH), bugreport.fingerprint("repair", other))

    def test_only_tracebacks_count_as_app_crashes(self):
        self.assertTrue(bugreport.has_crash(CRASH.splitlines()))
        self.assertFalse(bugreport.has_crash(["EXISTS: already saved", "< finished with exit code 1"]))


class SendTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.rep = bugreport.build("repair", "0.16.4", CRASH.splitlines())
        self.calls = []

    def tearDown(self):
        self.tmp.cleanup()

    def fake(self, existing):
        def opener(method, url, token, data=None):
            self.calls.append((method, url, data))
            if "/search/issues" in url:
                return {"items": [{"number": 7, "html_url": "https://github.com/o/r/issues/7"}] if existing else []}
            if url.endswith("/issues"):
                return {"html_url": "https://github.com/o/r/issues/8"}
            return {}
        return opener

    def test_new_problem_opens_an_issue(self):
        out = bugreport.send("o/r", self.rep, "tok", self.tmp.name, opener=self.fake(False))
        self.assertEqual(out, {"url": "https://github.com/o/r/issues/8", "new": True})
        self.assertEqual(self.calls[-1][2]["labels"], ["auto-report"])

    def test_known_problem_adds_a_comment(self):
        out = bugreport.send("o/r", self.rep, "tok", self.tmp.name, opener=self.fake(True))
        self.assertFalse(out["new"])
        self.assertTrue(self.calls[-1][1].endswith("/issues/7/comments"))

    def test_once_a_day_per_problem(self):
        bugreport.send("o/r", self.rep, "tok", self.tmp.name, opener=self.fake(False), now=1000)
        n = len(self.calls)
        out = bugreport.send("o/r", self.rep, "tok", self.tmp.name, opener=self.fake(False), now=2000)
        self.assertIn("skipped", out)
        self.assertEqual(len(self.calls), n)

    def test_prefilled_link_fits_in_a_url(self):
        big = bugreport.build("image", "0.16.4", [f"line {i} " + "x" * 80 for i in range(3000)] + CRASH.splitlines())
        url = bugreport.issue_url("o/r", big)
        self.assertLessEqual(len(url), bugreport.URL_MAX)
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        self.assertIn("PermissionError", q["body"][0])
        self.assertEqual(q["labels"], ["auto-report"])


if __name__ == "__main__":
    unittest.main()


class StationTests(unittest.TestCase):
    """The Station page offers Report after a failed task; without a token it opens GitHub's issue page."""
    def setUp(self):
        import station_ui
        self.s = station_ui
        self.saved = (dict(station_ui.JOB.info), list(station_ui.JOB.log))
        station_ui.JOB.log.clear()
        for l in ["> image: x"] + CRASH.splitlines():
            station_ui.JOB.log.append(l)
        station_ui.JOB.info.clear()
        station_ui.JOB.info.update(action="repair", meta={"title": "MechWarrior 3"})

    def tearDown(self):
        self.s.JOB.info.clear()
        self.s.JOB.info.update(self.saved[0])
        self.s.JOB.log.clear()
        self.s.JOB.log.extend(self.saved[1])

    def test_failed_task_offers_a_report_and_crash_is_flagged(self):
        from unittest.mock import patch
        with patch.object(self.s, "github_token", lambda: ""):
            self.s.JOB._problem_report("repair", 1, False)
        self.assertTrue(self.s.JOB.info["report"]["crash"])

    def test_stopped_or_successful_tasks_offer_nothing(self):
        self.s.JOB._problem_report("repair", 0, False)
        self.assertNotIn("report", self.s.JOB.info)
        self.s.JOB._problem_report("repair", 1, True)
        self.assertNotIn("report", self.s.JOB.info)

    def test_without_a_token_the_issue_page_opens(self):
        from unittest.mock import patch
        opened = []
        with patch.object(self.s, "github_token", lambda: ""), patch("webbrowser.open", opened.append), \
                patch.object(self.s.JOB, "running", lambda: False):
            self.s.JOB._problem_report("repair", 1, False)
            code, pv = self.s.report_problem({"preview": True})
            self.assertFalse(pv["can_send"])
            self.assertIn("PermissionError", pv["body"])
            code, out = self.s.report_problem({"send": False})
        self.assertEqual(code, 200)
        self.assertTrue(out["open"])                    # the page opens it (window.open), not the server
        self.assertEqual(opened, [])
        self.assertTrue(out["url"].startswith("https://github.com/cmarvel1975/cd-archive-station/issues/new?"))
        self.assertNotIn("chris", urllib.parse.unquote(out["url"]))

    def test_crashes_are_not_sent_on_their_own_unless_switched_on(self):
        from unittest.mock import patch
        sent = []
        with patch.object(self.s, "github_token", lambda: "tok"), patch.object(self.s, "cfg", lambda: {}), \
                patch("bugreport.send", lambda *a, **k: sent.append(a) or {"url": "u"}):
            self.s.JOB._problem_report("repair", 1, False)
            import time as _t
            _t.sleep(0.2)
        self.assertEqual(sent, [])
