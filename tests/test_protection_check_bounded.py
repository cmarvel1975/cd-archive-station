"""A scratched disc must not stall a read at "Looking for copy protection": that check only reads the file
list, so it gives up after a short time (or a short per-command timeout) and the read goes on."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import deepread  # noqa: E402
from fakedisc import Clock, FakeDrive  # noqa: E402

FILES = [("00000001.TMP", 24, 1), ("SECDRV.SYS", 2025, 2), ("GAME.DAT", 2032, 900)]
COUNT = 2932


class ScratchedListDrive(FakeDrive):
    """File-system sectors (volume descriptors, folders) are scratched: each READ(10) there takes 15 s of retries
    before the drive returns the data. Raw READ CD of the same sectors works (the deep read's own retries)."""
    SLOW = 15.0

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.user_timeouts = []

    def read_user(self, lba, count, timeout=60):
        self.user_timeouts.append(timeout)
        data = super().read_user(lba, count)
        self.clock.now += self.SLOW
        return data


class BoundedProtectionCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        deepread.MAP_FILE = os.path.join(self.tmp.name, ".readmap.json")
        deepread.LOG = os.path.join(self.tmp.name, "read_log.jsonl")

    def tearDown(self):
        deepread.MAP_FILE = deepread.LOG = None
        self.tmp.cleanup()

    def test_gives_up_when_the_file_list_is_slow_to_read(self):
        d = ScratchedListDrive(COUNT, FILES, clock=Clock())
        t0 = d.clock.now
        with patch.object(deepread, "time", d.clock), self.assertRaises(deepread.ProtectionCheckSkipped):
            deepread.detect_protection(d, COUNT)
        self.assertLessEqual(d.clock.now - t0, deepread.PROTECTION_SECONDS + ScratchedListDrive.SLOW)

    def test_uses_a_short_command_timeout(self):
        d = ScratchedListDrive(COUNT, FILES, clock=Clock())
        with patch.object(deepread, "time", d.clock):
            try:
                deepread.detect_protection(d, COUNT)
            except deepread.ProtectionCheckSkipped:
                pass
        self.assertTrue(d.user_timeouts)
        self.assertTrue(all(t <= deepread.PROTECTION_CMD_TIMEOUT < 60 for t in d.user_timeouts))

    def test_read_goes_on_and_says_the_check_was_skipped(self):
        d = ScratchedListDrive(COUNT, FILES, clock=Clock())
        with patch.object(deepread, "Drive", lambda letter: d), patch.object(deepread, "time", d.clock):
            res = deepread.image("E", self.tmp.name, "Test", plan="deep", budget_min=90)
        self.assertTrue(res["verified"])
        self.assertTrue(any("copy-protection check skipped" in n for n in res["notes"]), res["notes"])

    def test_a_healthy_disc_is_still_checked(self):
        d = FakeDrive(COUNT, FILES, clock=Clock())
        with patch.object(deepread, "time", d.clock):
            self.assertIn("SafeDisc", deepread.detect_protection(d, COUNT)["name"])


if __name__ == "__main__":
    unittest.main()
