"""Long reads end while the owner is elsewhere. When a disc job ends, Windows shows a notification
(a tray balloon from a hidden PowerShell: no extra software)."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import station_ui  # noqa: E402


class DoneNoticeTests(unittest.TestCase):
    def test_message_per_outcome(self):
        self.assertEqual(station_ui.done_message("image", 0, False, {"title": "Mafia"})[0], "Disc read finished")
        self.assertIn("Mafia", station_ui.done_message("image", 0, False, {"title": "Mafia"})[1])
        self.assertEqual(station_ui.done_message("image", 6, False, {})[0], "Disc read stopped with an error")
        self.assertIsNone(station_ui.done_message("image", 1, True, {}))        # the owner pressed Stop: no notice
        self.assertIsNone(station_ui.done_message("identify", 0, False, {}))
        self.assertIsNone(station_ui.done_message("eject", 0, False, {}))
        self.assertEqual(station_ui.done_message("repair", 0, False, {})[0], "Repair finished")

    def test_script_quotes_text_safely(self):
        cmd = station_ui.balloon_script("Disc read finished", "Bob's game")
        self.assertIn("'Bob''s game'", cmd)
        self.assertNotIn("Bob's game'", cmd.replace("Bob''s", ""))

    def test_no_notice_on_other_systems(self):
        ran = []
        with patch.object(station_ui.os, "name", "posix"), patch.object(station_ui.hostos, "LINUX", False), \
                patch.object(station_ui.subprocess, "Popen", lambda *a, **k: ran.append(a)):
            station_ui.notify_done("x", "y")
        self.assertEqual(ran, [])

    def test_linux_uses_notify_send(self):
        ran = []
        with patch.object(station_ui.hostos, "LINUX", True), \
                patch.object(station_ui.hostos.shutil, "which", lambda n: "/usr/bin/" + n), \
                patch.object(station_ui.hostos.subprocess, "Popen", lambda *a, **k: ran.append(a[0])):
            station_ui.notify_done("Disc finished", "Mafia disc 1 is verified")
        self.assertEqual(ran[0][0], "/usr/bin/notify-send")
        self.assertEqual(ran[0][-2:], ["Disc finished", "Mafia disc 1 is verified"])

if __name__ == "__main__":
    unittest.main()
