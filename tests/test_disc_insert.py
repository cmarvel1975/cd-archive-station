"""Identify runs by itself once per inserted disc. A scratched disc drops out and comes back while the drive
retries ("slow to answer"); that is the same disc, not a new insert, so Identify must not start again (it did,
over and over, and Stop seemed not to work)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import station_ui  # noqa: E402

DISC = {"ready": True, "label": "020526_1619", "size": 676552704, "serial": "9A0C-EB90"}
OTHER = {"ready": True, "label": "MAFIA_CD2", "size": 700000000, "serial": "1111-2222"}
BUSY = {"ready": False, "busy": True}
SLOW = {"ready": False}                       # not ready, drive still starting (tray state unknown/starting)
OPEN = {"ready": False, "tray": "open"}
EMPTY = {"ready": False, "tray": "empty"}


class InsertTests(unittest.TestCase):
    def seq(self, states):
        t = station_ui.InsertTracker()
        return [t.update(s) for s in states]

    def test_first_disc_counts_once(self):
        self.assertEqual(self.seq([DISC, DISC, DISC]), [1, 1, 1])

    def test_slow_drive_flapping_is_not_a_new_insert(self):
        self.assertEqual(self.seq([DISC, BUSY, DISC, SLOW, DISC, BUSY, BUSY, DISC]), [1] * 8)

    def test_tray_opened_and_same_disc_back_is_a_new_insert(self):
        self.assertEqual(self.seq([DISC, OPEN, DISC])[-1], 2)
        self.assertEqual(self.seq([DISC, EMPTY, DISC])[-1], 2)

    def test_a_different_disc_is_a_new_insert(self):
        self.assertEqual(self.seq([DISC, BUSY, OTHER]), [1, 1, 2])

    def test_no_disc_yet(self):
        self.assertEqual(self.seq([OPEN, EMPTY, BUSY]), [0, 0, 0])


if __name__ == "__main__":
    unittest.main()
