"""The in-app update on Windows: a failed install is reported after the app reopens (not a silent "same
version"), and a 1603 failure is tried once more with Windows' permission prompt.

DigiDesktop 12-21: four in-app updates to 0.16.6 failed with MSI error 1310 on bugreport.py ("System error 0").
Files that an elevated install had created were owned by Administrators; the in-app update runs without
elevation and cannot give the new file that owner, so Windows Installer rolled everything back. The app then
reopened on 0.16.4 and said nothing."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import station_ui  # noqa: E402

LOG_1310 = ("MSI (s) (5C:84) [22:50:45:823]: Note: 1: 1310 2: 0 3: D:\\cdarchive\\bugreport.py \r\n"
            "MSI (s) (5C:84) [22:50:45:825]: Product: CD Archive Station -- Error 1310. Error writing to file: "
            "D:\\cdarchive\\bugreport.py.  System error 0.  Verify that you have access to that directory.\r\n"
            "MSI (s) (5C:84) [22:50:46:767]: Product: CD Archive Station -- Installation failed.\r\n")


class UpdateScriptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = self.tmp.name
        p = mock.patch.object(station_ui, "UPDATES_DIR", self.d)
        p.start()
        self.addCleanup(p.stop)

    def script(self, inst="CDArchiveStation-0.16.7.msi"):
        return station_ui.windows_update_script(os.path.join(self.d, inst), 4242, r"C:\Py\pythonw.exe",
                                                r"D:\cd archive", "0.16.7")

    def test_waits_for_the_app_then_installs_and_reopens(self):
        s = self.script()
        self.assertIn('tasklist /FI "PID eq 4242"', s)
        self.assertIn("msiexec /i", s)
        self.assertIn('INSTALLDIR="D:\\cd archive"', s)
        self.assertLess(s.index("msiexec"), s.index('start ""'))
        self.assertIn("station_ui.py", s.splitlines()[-1])

    def test_the_result_is_written_down_for_the_reopened_app(self):
        s = self.script()
        self.assertIn("update_result.txt", s)
        self.assertIn("%RC% 0.16.7", s)
        self.assertLess(s.index("update_result.txt"), s.index('start ""'))

    def test_a_1603_failure_is_tried_once_more_with_the_permission_prompt(self):
        s = self.script()
        self.assertIn('if not "%RC%"=="1603" goto done', s)
        self.assertIn("run_update_admin.ps1", s)
        ps = Path(self.d, "run_update_admin.ps1").read_text(encoding="utf-8")
        self.assertIn("-Verb RunAs", ps)
        self.assertIn("update-admin.log", ps)
        self.assertIn("exit $p.ExitCode", ps)

    def test_quotes_in_paths_do_not_break_the_permission_prompt_script(self):
        station_ui.windows_update_script(os.path.join(self.d, "x.msi"), 1, "pyw", "D:\\Chris's apps", "0.16.7")
        ps = Path(self.d, "run_update_admin.ps1").read_text(encoding="utf-8")
        self.assertIn("D:\\Chris''s apps", ps)

    def test_the_powershell_installer_is_not_retried_elevated(self):
        s = self.script("CDArchiveStation-0.16.7-setup.ps1")
        self.assertNotIn("RunAs", s)
        self.assertNotIn("run_update_admin.ps1", s)
        self.assertIn("update_result.txt", s)


class UpdateOutcomeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = self.tmp.name
        for name, val in (("UPDATES_DIR", self.d), ("APP_VERSION", "0.16.4")):
            p = mock.patch.object(station_ui, name, val)
            p.start()
            self.addCleanup(p.stop)
        station_ui.UPDATE.clear()
        station_ui.UPDATE.update(stage=None, message="")
        self.addCleanup(lambda: (station_ui.UPDATE.clear(), station_ui.UPDATE.update(stage=None, message="")))

    def result(self, text, log=None, name="update.log"):
        Path(self.d, "update_result.txt").write_text(text, encoding="ascii")
        if log is not None:
            Path(self.d, name).write_bytes(log.encode("utf-16-le"))

    def test_nothing_happens_without_a_result(self):
        self.assertIsNone(station_ui.update_outcome())
        self.assertIsNone(station_ui.UPDATE["stage"])

    def test_a_failed_install_says_why_and_which_version_stays(self):
        self.result("1603 0.16.6\r\n", LOG_1310)
        u = station_ui.update_outcome()
        self.assertEqual(u["stage"], "error")
        self.assertEqual(u["failed"], "0.16.6")
        self.assertIn("did not install", u["message"])
        self.assertIn("Error 1310", u["message"])
        self.assertIn("bugreport.py", u["message"])
        self.assertIn("0.16.4", u["message"])
        self.assertFalse(Path(self.d, "update_result.txt").exists(), "shown once, then forgotten")

    def test_the_log_of_the_elevated_try_wins(self):
        self.result("1603 0.16.6", LOG_1310)
        Path(self.d, "update-admin.log").write_bytes(
            "Product: CD Archive Station -- Error 1303. The installer has insufficient privileges.\r\n".encode("utf-16-le"))
        self.assertIn("Error 1303", station_ui.update_outcome()["message"])

    def test_declining_the_permission_prompt_is_a_cancel(self):
        self.result("1223 0.16.6", LOG_1310)
        u = station_ui.update_outcome()
        self.assertEqual(u["stage"], "error")
        self.assertIn("cancelled", u["message"])

    def test_success_is_quiet_but_confirmed(self):
        with mock.patch.object(station_ui, "APP_VERSION", "0.16.6"):
            self.result("0 0.16.6")
            u = station_ui.update_outcome()
        self.assertEqual(u["stage"], "done")
        self.assertIn("0.16.6", u["message"])
        self.assertNotIn("failed", u)

    def test_success_code_but_old_files_is_still_a_failure(self):
        self.result("0 0.16.6")
        u = station_ui.update_outcome()
        self.assertEqual(u["stage"], "error")
        self.assertEqual(u["failed"], "0.16.6")
        self.assertIn("still 0.16.4", u["message"])

    def test_a_broken_result_file_is_ignored(self):
        self.result("garbage")
        self.assertIsNone(station_ui.update_outcome())
        self.assertFalse(Path(self.d, "update_result.txt").exists())


class UpdateBarTests(unittest.TestCase):
    def test_the_top_bar_shows_a_failed_update_with_try_again(self):
        html = (Path(__file__).resolve().parents[1] / "src" / "ui" / "index.html").read_text(encoding="utf-8")
        self.assertIn("did not install", html)
        self.assertIn("Try again", html)


if __name__ == "__main__":
    unittest.main()
