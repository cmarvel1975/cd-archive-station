"""Settings (and the VirusTotal key kept in them) survive a moment when config.json can't be read.

On DigiDesktop the settings file lost the VirusTotal key and every setting the installer doesn't write
(2026-12-21 14:00): a reader that hit config.json while another process was rewriting it got {} and the
next save wrote {} back. Now a read retries, falls back to the last good copy, and app start keeps
settings that are off (False / 0) instead of dropping them."""
import builtins
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import station_ui  # noqa: E402

PS1 = (Path(station_ui.__file__).parent / "CDArchiveStation.ps1").read_text(encoding="utf-8-sig")


class ConfigKeptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "config.json")
        self.p = patch.object(station_ui, "CONFIG", self.path)
        self.p.start()
        station_ui.save_cfg({"virustotal_key_dpapi": "AAAA", "auto_repair": False})

    def tearDown(self):
        self.p.stop()
        self.tmp.cleanup()

    def test_a_read_during_a_rewrite_waits_instead_of_returning_nothing(self):
        real, fails = builtins.open, [2]

        def flaky(f, *a, **k):
            if f == self.path and fails[0]:
                fails[0] -= 1
                raise PermissionError("being replaced")
            return real(f, *a, **k)
        with patch("builtins.open", flaky):  # hostos.read_config opens it
            self.assertEqual(station_ui.cfg()["virustotal_key_dpapi"], "AAAA")

    def test_a_half_written_file_falls_back_to_the_last_good_copy(self):
        station_ui.save_cfg({"virustotal_key_dpapi": "AAAA", "auto_repair": False, "drive": "E:"})
        open(self.path, "w").write('{"drive": "E:", "virus')        # another program stopped mid-write
        c = station_ui.cfg()
        self.assertEqual(c["virustotal_key_dpapi"], "AAAA")
        self.assertEqual(c["drive"], "E:")                    # the latest save, not the one before it

    def test_a_removed_key_does_not_come_back_from_the_backup(self):
        station_ui.save_cfg({"auto_repair": False})          # key removed in Settings
        open(self.path, "w").write("{")
        c = station_ui.cfg()
        self.assertNotIn("virustotal_key_dpapi", c)

    def test_a_file_being_swapped_in_is_waited_for(self):
        os.replace(self.path, self.path + ".tmp")            # mid-swap: config.json gone for a moment
        import threading
        threading.Timer(0.1, lambda: os.replace(self.path + ".tmp", self.path)).start()
        self.assertEqual(station_ui.cfg()["virustotal_key_dpapi"], "AAAA")

    def test_jobs_read_settings_the_same_safe_way(self):
        import inspect
        import cdarchive
        self.assertIn("hostos.read_config(CONFIG)", inspect.getsource(cdarchive))

    def test_no_file_at_all_is_still_empty(self):
        for f in (self.path, self.path + ".bak"):
            os.remove(f)
        self.assertEqual(station_ui.cfg(), {})

    def test_app_start_keeps_settings_that_are_off(self):
        self.assertNotIn("if ($p.Value) { $c[$p.Name] = $p.Value }", PS1)
        self.assertIn("[IO.File]::Replace($tmp, $ConfigPath, $null)", PS1)   # its own save swaps in one step


if __name__ == "__main__":
    unittest.main()
