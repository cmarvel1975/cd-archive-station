"""Read errors are told apart: the disc (scratch, missing reflective layer, pinholes), copy protection, or
the app. The patterns come from real reads on DigiDesktop (Dec 2026)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import diagnose  # noqa: E402

MW3 = {"capacity": 266134, "unrecovered_runs": [[222744, 48], [240600, 48], [243624, 48], [244440, 21692]]}
SOF = {"capacity": 327931, "unrecovered_runs": [[26457 + 11 * i, 2 + i % 3] for i in range(210)]}
GAMES1 = {"capacity": 295326, "unrecovered_runs": [[1327, 4], [24964, 4], [174703, 38194]],
          "protection": {"name": "SafeDisc 2.30.033", "areas": [[1300, 1340]], "unreadable": 40}}


def kinds(found):
    return [f["kind"] for f in found]


class DiagnoseTests(unittest.TestCase):
    def test_mechwarrior3_has_a_band_the_laser_cannot_see(self):
        f = diagnose.disc(MW3)
        self.assertEqual(kinds(f)[0], "media")
        self.assertIn("reflective layer", f[0]["cause"])
        self.assertNotIn("outer edge", f[0]["cause"])      # its data ends at 266k sectors: not the disc's rim
        self.assertFalse(any(x["report"] for x in f))

    def test_a_band_at_the_rim_says_so(self):
        f = diagnose.disc({"capacity": 330000, "unrecovered_runs": [[310000, 19990]]})
        self.assertIn("outer edge", f[0]["cause"])

    def test_sectors_never_retried_are_named(self):
        r = dict(MW3, unrecovered=[{"lba": 250000 + i, "reads": 0} for i in range(100)])
        self.assertIn("never tried again", diagnose.disc(r)[0]["detail"])

    def test_soldier_of_fortune_has_a_scratch(self):
        f = diagnose.disc(SOF)
        self.assertEqual(kinds(f), ["media"])
        self.assertIn("scratch", f[0]["cause"].lower())

    def test_pinholes_spread_over_the_disc(self):
        f = diagnose.disc({"capacity": 300000, "unrecovered_runs": [[5000 + 9000 * i, 1] for i in range(30)]})
        self.assertIn("Pinholes", f[0]["cause"])

    def test_run_out_sectors_are_not_damage(self):
        self.assertEqual(diagnose.disc({"capacity": 335018, "unrecovered_runs": [[335016, 2]]}), [])

    def test_protection_sectors_are_not_counted_as_damage(self):
        f = diagnose.disc(GAMES1)
        self.assertEqual(kinds(f), ["protection", "media", "media"])
        self.assertTrue(f[0]["report"])                      # not verified: worth a report
        self.assertNotIn("1,327", f[2]["detail"])            # the SafeDisc area was cut out

    def test_handled_protection_is_not_a_problem_to_report(self):
        f = diagnose.disc({"capacity": 1000, "verified": True, "protection": {"name": "SafeDisc 2", "unreadable": 9}})
        self.assertEqual(kinds(f), ["protection"])
        self.assertFalse(f[0]["report"])

    def test_a_crash_is_an_app_problem(self):
        f = diagnose.disc({}, ["Traceback (most recent call last):", "KeyError: 'x'"])
        self.assertEqual(kinds(f), ["software"])
        self.assertTrue(f[0]["report"])

    def test_summary_line(self):
        self.assertEqual(diagnose.summary(diagnose.disc(GAMES1)), "Cause: copy protection and damage to the disc")


if __name__ == "__main__":
    unittest.main()


class ReportButtonTests(unittest.TestCase):
    def test_disc_damage_alone_is_not_offered_as_an_app_problem(self):
        import station_ui
        from unittest.mock import patch
        saved = dict(station_ui.JOB.info)
        try:
            station_ui.JOB.info.clear()
            station_ui.JOB.info.update(action="refine", meta={"package": "MW3", "disc": "1"})
            with patch.object(station_ui, "job_diagnosis", lambda meta, lines: diagnose.disc(MW3)), \
                    patch.object(station_ui, "github_token", lambda: ""):
                station_ui.JOB._problem_report("refine", 1, False)
            self.assertFalse(station_ui.JOB.info["report"]["worth"])
            self.assertEqual(station_ui.JOB.info["report"]["kinds"], ["media"])
        finally:
            station_ui.JOB.info.clear()
            station_ui.JOB.info.update(saved)

    def test_read_report_explains_the_cause(self):
        import inspect
        import cdarchive
        self.assertIn("What caused the errors", inspect.getsource(cdarchive.write_read_report))
