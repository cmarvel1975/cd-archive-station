"""The VirusTotal API key (used to check downloaded replacement files) is entered in Settings, kept on this PC
only (DPAPI-encrypted in config.json when Windows offers it), never shown back, and can be removed."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import station_ui  # noqa: E402

KEY = "a" * 32 + "0123456789abcdef" * 2


class VtKeyTests(unittest.TestCase):
    def test_key_format(self):
        self.assertTrue(station_ui.VT_KEY_RE.fullmatch(KEY))
        self.assertFalse(station_ui.VT_KEY_RE.fullmatch("github_pat_x"))
        self.assertFalse(station_ui.VT_KEY_RE.fullmatch(KEY[:-1]))

    def test_stored_encrypted_and_read_back(self):
        c = {}
        enc = lambda b, protect: (b"X" + b) if protect else b[1:]   # noqa: E731
        with patch.object(station_ui, "_dpapi", enc):
            station_ui.set_secret(c, "virustotal_key", KEY)
            self.assertNotIn("virustotal_key", c)
            self.assertIn("virustotal_key_dpapi", c)
            with patch.object(station_ui, "cfg", lambda: c):
                self.assertEqual(station_ui.get_secret("virustotal_key"), KEY)

    def test_empty_removes_it(self):
        c = {"virustotal_key_dpapi": "eA=="}
        station_ui.set_secret(c, "virustotal_key", "")
        self.assertEqual(c, {})

    def test_github_token_still_works(self):
        c = {}
        with patch.object(station_ui, "_dpapi", lambda b, protect: None):
            station_ui.set_github_token(c, "ghp_" + "x" * 30)
        with patch.object(station_ui, "cfg", lambda: c):
            self.assertEqual(station_ui.github_token(), "ghp_" + "x" * 30)


if __name__ == "__main__":
    unittest.main()
