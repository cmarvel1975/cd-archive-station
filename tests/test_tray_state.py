"""When no disc can be read, tell the user why: tray open, tray closed but empty, or still spinning up.
The GT50N (and most slim USB drives) can't pull the tray in after the app ejects it, so "no readable media"
left the user guessing."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import scsi  # noqa: E402
import cdarchive  # noqa: E402


class TrayFromSenseTests(unittest.TestCase):
    def test_tray_open(self):
        self.assertEqual(scsi.tray_from_sense(0x02, 0x3A, 0x02), "open")

    def test_tray_closed_but_empty(self):
        self.assertEqual(scsi.tray_from_sense(0x02, 0x3A, 0x01), "empty")

    def test_no_disc_unknown_tray(self):
        self.assertEqual(scsi.tray_from_sense(0x02, 0x3A, 0x00), "empty")

    def test_spinning_up(self):
        self.assertEqual(scsi.tray_from_sense(0x02, 0x04, 0x01), "starting")

    def test_other_errors_are_unknown(self):
        self.assertIsNone(scsi.tray_from_sense(0x03, 0x11, 0x00))

    def test_sense_text_names_the_open_tray(self):
        self.assertIn("tray is open", scsi.sense_text(0x02, 0x3A, 0x02))


class InspectMessageTests(unittest.TestCase):
    def _inspect(self, tray):
        out = []
        with patch.object(cdarchive, "volume_info", lambda: None), \
                patch.object(cdarchive, "tray_state", lambda: tray), \
                patch("builtins.print", lambda *a, **k: out.append(" ".join(map(str, a)))):
            cdarchive.cmd_inspect(None)
        return out[0]

    def test_open_tray_says_push_it_in(self):
        msg = self._inspect("open")
        self.assertIn("tray is open", msg)
        self.assertIn("push it in", msg)

    def test_empty_tray(self):
        self.assertIn("no disc in the drive", self._inspect("empty"))

    def test_spinning_up(self):
        self.assertIn("still starting", self._inspect("starting"))

    def test_unknown_keeps_old_text(self):
        self.assertIn("no readable media", self._inspect(None))


if __name__ == "__main__":
    unittest.main()
