"""A read that was stopped part-way (app closed, Stop pressed, crash) leaves image files but no result and
no inventory row. Starting the disc again must not be refused with "already holds an image"."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cdarchive  # noqa: E402


class InterruptedReadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        self.base = "Mafia_Cd_1_Disc_01"

    def tearDown(self):
        self.tmp.cleanup()

    def _touch(self, name, data=b""):
        with open(os.path.join(self.d, name), "wb") as f:
            f.write(data)

    def test_leftovers_of_a_stopped_read_are_cleared(self):
        self._touch(self.base + " (Track 01).bin")
        self._touch("read_log.jsonl", b'{"event": "probe"}\n')
        with patch.object(cdarchive, "rows", lambda: []):
            gone = cdarchive.clear_interrupted(self.d, self.base, "Mafia_Cd_1", 1)
        self.assertEqual(gone, [self.base + " (Track 01).bin"])
        left = os.listdir(self.d)
        self.assertNotIn(self.base + " (Track 01).bin", left)
        self.assertNotIn("read_log.jsonl", left)
        self.assertTrue(any(f.startswith("read_log.interrupted-") for f in left))

    def test_a_finished_read_is_never_touched(self):
        self._touch(self.base + " (Track 01).bin", b"x")
        self._touch("read_result.json", b"{}")
        with patch.object(cdarchive, "rows", lambda: []):
            self.assertEqual(cdarchive.clear_interrupted(self.d, self.base, "Mafia_Cd_1", 1), [])
        self.assertIn(self.base + " (Track 01).bin", os.listdir(self.d))

    def test_a_disc_in_the_inventory_is_never_touched(self):
        self._touch(self.base + ".iso", b"x")
        inv = [{"software_package": "Mafia_Cd_1", "disc_number": "1", "verification_status": "VERIFIED"}]
        with patch.object(cdarchive, "rows", lambda: inv):
            self.assertEqual(cdarchive.clear_interrupted(self.d, self.base, "Mafia_Cd_1", 1), [])
        self.assertIn(self.base + ".iso", os.listdir(self.d))


if __name__ == "__main__":
    unittest.main()
