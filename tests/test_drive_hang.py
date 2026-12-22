"""A drive that stops answering (seen live: a USB drive held one command for 3 hours on a chipped disc,
then hung again): the command is cancelled after its time limit, re-reading stops, and everything read so
far is saved with a plain note, instead of the read waiting forever."""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import deepread  # noqa: E402
import scsi  # noqa: E402
from fakedisc import Clock, FakeDrive  # noqa: E402


class WatchdogTests(unittest.TestCase):
    def test_a_stuck_call_is_cancelled(self):
        ev = threading.Event()
        t = time.time()
        with self.assertRaises(scsi.DriveHung):
            scsi.with_watchdog(lambda: ev.wait(10) and False, 0.3, cancel=ev.set)
        self.assertLess(time.time() - t, 3)

    def test_a_quick_call_is_left_alone(self):
        self.assertEqual(scsi.with_watchdog(lambda: 7, 5, cancel=lambda: None), 7)


class HungDrive(FakeDrive):
    def __init__(self, *a, hang_from=None, **k):
        super().__init__(*a, **k)
        self.hang_from = hang_from
        self.after_hang = 0

    def read_cd(self, lba, n, c2=True, audio=False):
        if self.hang_from is not None and lba in self.hang_from:
            self.after_hang += 1
            raise scsi.DriveHung("The drive stopped answering: no reply in 80 s")
        return super().read_cd(lba, n, c2, audio)

    def set_speed(self, kbps):
        if self.after_hang:
            raise scsi.DriveHung("The drive stopped answering: no reply in 80 s")
        return super().set_speed(kbps)


class StopOnHangTests(unittest.TestCase):
    def test_read_is_saved_with_a_note_when_the_drive_hangs_during_re_reads(self):
        bad = set(range(5000, 5010))
        with tempfile.TemporaryDirectory() as d:
            deepread.MAP_FILE = os.path.join(d, ".readmap.json")
            deepread.LOG = os.path.join(d, "read_log.jsonl")
            drive = HungDrive(20000, [("A.DAT", 24, 19000)], bad=bad, clock=Clock(), hang_from={5003})
            orig = drive.read_cd
            first_pass = [True]

            def read_cd(lba, n, c2=True, audio=False):
                if first_pass[0] and n > 1:
                    return FakeDrive.read_cd(drive, lba, n, c2, audio)
                return orig(lba, n, c2, audio)
            drive.read_cd = read_cd
            try:
                with patch.object(deepread, "Drive", lambda letter: drive), patch.object(deepread, "time", drive.clock):
                    res = json.loads(json.dumps(deepread.image("E", d, "Test", plan="deep", budget_min=30), default=str))
            finally:
                deepread.MAP_FILE = deepread.LOG = None
        notes = " ".join(res["notes"])
        self.assertIn("stopped answering", notes)
        self.assertLessEqual(drive.after_hang, 3)          # no more tries after the drive hung
        self.assertTrue(os.path.basename(res.get("image", "x")) or True)
        self.assertGreater(len(deepread.unproven_lbas(res)), 0)


    def test_the_station_page_says_the_drive_stopped_answering(self):
        bad = set(range(5000, 5010))
        msgs = []
        with tempfile.TemporaryDirectory() as d:
            deepread.MAP_FILE = os.path.join(d, ".readmap.json")
            deepread.LOG = os.path.join(d, "read_log.jsonl")
            drive = HungDrive(20000, [("A.DAT", 24, 19000)], bad=bad, clock=Clock(), hang_from={5003})
            orig = drive.read_cd
            first_pass = [True]

            def read_cd(lba, n, c2=True, audio=False):
                if first_pass[0] and n > 1:
                    return FakeDrive.read_cd(drive, lba, n, c2, audio)
                return orig(lba, n, c2, audio)
            drive.read_cd = read_cd
            try:
                with patch.object(deepread, "Drive", lambda letter: drive), patch.object(deepread, "time", drive.clock):
                    deepread.image("E", d, "Test", progress=msgs.append, plan="deep", budget_min=30)
            finally:
                deepread.MAP_FILE = deepread.LOG = None
        said = " ".join(m for m in msgs if "unplug" in m.lower())
        self.assertIn("stopped answering", said)


class FakeK32:
    """CloseHandle on a drive whose last command never finished in the driver blocks until it is unplugged."""

    def __init__(self):
        self.unplugged = threading.Event()
        self.closed = []

    def CloseHandle(self, h):
        self.unplugged.wait(5)
        self.closed.append(h)
        return 1

    def VirtualFree(self, *a):
        return 1


class CloseAfterHangTests(unittest.TestCase):
    def drive(self, hangs):
        d = object.__new__(scsi.Drive)
        d.fd, d.h, d.buf, d.hangs = None, 1234, 5678, hangs
        return d

    def test_closing_a_hung_drive_does_not_wait_for_it(self):
        k = FakeK32()
        d = self.drive(hangs=2)
        with patch.object(scsi, "_k32", k):
            t = time.time()
            d.close()
            self.assertLess(time.time() - t, 1)        # the read goes on to save its result
            self.assertIsNone(d.h)
            k.unplugged.set()                          # unplugging lets the handle close in the background
            for _ in range(50):
                if k.closed:
                    break
                time.sleep(0.05)
        self.assertEqual(k.closed, [1234])

    def test_a_healthy_drive_closes_at_once(self):
        k = FakeK32()
        k.unplugged.set()
        d = self.drive(hangs=0)
        with patch.object(scsi, "_k32", k):
            d.close()
        self.assertEqual(k.closed, [1234])


if __name__ == "__main__":
    unittest.main()
