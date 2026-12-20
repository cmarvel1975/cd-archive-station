"""The app looks for a new version when it opens and every few hours while open; it never installs by itself,
and a failed check (offline, no token, rate limit) stays quiet."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import station_ui  # noqa: E402


class AutoUpdateTests(unittest.TestCase):
    def setUp(self):
        station_ui.AUTO_UPDATE.update(checked=None, latest=None, newer=False, error=None)
        station_ui.UPDATE.update(stage=None, message="")

    def test_newer_release_is_noticed_not_installed(self):
        r = {"ok": True, "latest": "0.10.1", "newer": True, "asset": {"name": "CDArchiveStation-0.10.1.msi"},
             "name": "CD Archive Station 0.10.1", "notes": "x", "url": "u"}
        with mock.patch.object(station_ui, "check_update", return_value=r), \
                mock.patch.object(station_ui, "install_update") as inst:
            a = station_ui.auto_update_once()
        self.assertTrue(a["newer"])
        self.assertEqual(a["latest"], "0.10.1")
        inst.assert_not_called()

    def test_release_without_installer_is_not_offered(self):
        r = {"ok": True, "latest": "0.10.1", "newer": True, "asset": None}
        with mock.patch.object(station_ui, "check_update", return_value=r):
            self.assertFalse(station_ui.auto_update_once()["newer"])

    def test_offline_is_quiet(self):
        with mock.patch.object(station_ui, "check_update", side_effect=RuntimeError("Could not reach GitHub")):
            a = station_ui.auto_update_once()
        self.assertFalse(a["newer"])
        self.assertIn("reach GitHub", a["error"])
        self.assertIsNotNone(a["checked"])

    def test_watch_checks_at_start_then_every_few_hours(self):
        sleeps, calls = [], []

        def sleep(s):
            sleeps.append(s)
            if len(sleeps) > 3:
                raise StopIteration
        with mock.patch.object(station_ui, "cfg", return_value={"update_check_hours": 6}), \
                mock.patch.object(station_ui, "auto_update_once", side_effect=lambda: calls.append(1)):
            with self.assertRaises(StopIteration):
                station_ui.update_watch(sleep=sleep)
        self.assertEqual(sleeps[0], station_ui.UPDATE_FIRST_S)
        self.assertEqual(sleeps[1:], [6 * 3600] * 3)
        self.assertEqual(len(calls), 3)

    def test_watch_off_and_during_an_install(self):
        calls = []
        with mock.patch.object(station_ui, "cfg", return_value={"update_check_hours": 0}), \
                mock.patch.object(station_ui, "auto_update_once", side_effect=lambda: calls.append(1)):
            station_ui.update_watch(sleep=lambda s: None, forever=False)
        station_ui.UPDATE["stage"] = "downloading"
        with mock.patch.object(station_ui, "cfg", return_value={}), \
                mock.patch.object(station_ui, "auto_update_once", side_effect=lambda: calls.append(1)):
            station_ui.update_watch(sleep=lambda s: None, forever=False)
        self.assertEqual(calls, [])

    def test_state_reports_it(self):
        station_ui.AUTO_UPDATE.update(latest="0.10.1", newer=True, checked="2026-12-20 15:00")
        st = station_ui.state()
        self.assertTrue(st["update_auto"]["newer"])
        self.assertEqual(st["config"]["update_check_hours"], 6)


if __name__ == "__main__":
    unittest.main()
