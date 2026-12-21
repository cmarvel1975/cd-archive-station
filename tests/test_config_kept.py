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
        with patch("builtins.open", flaky):
            self.assertEqual(station_ui.cfg()["virustotal_key_dpapi"], "AAAA")

    def test_a_half_written_file_falls_back_to_the_last_good_copy(self):
        station_ui.save_cfg({"virustotal_key_dpapi": "AAAA", "auto_repair": False, "drive": "E:"})
        open(self.path, "w").write('{"drive": "E:", "virus')        # another program stopped mid-write
        with patch.object(station_ui.time, "sleep", lambda s: None):
            c = station_ui.cfg()
        self.assertEqual(c["virustotal_key_dpapi"], "AAAA")

    def test_no_file_at_all_is_still_empty(self):
        os.remove(self.path)
        self.assertEqual(station_ui.cfg(), {})

    def test_app_start_keeps_settings_that_are_off(self):
        self.assertNotIn("if ($p.Value) { $c[$p.Name] = $p.Value }", PS1)
        self.assertIn("config.json.tmp", PS1)          # its own save is atomic too


if __name__ == "__main__":
    unittest.main()
