"""Eject never hangs the app: a drive that stops answering keeps the eject program stuck inside the driver,
where even a forced kill can't end it (seen on the LG GT50N, Dec 21: two 'redumper eject' left running for an
hour, the app's update refused to install). The eject command gives up after its time limit and says so."""
import os
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cdarchive  # noqa: E402


class Unkillable:
    """A child process stuck in the driver: wait() never returns, kill() does nothing."""
    killed = 0

    def __init__(self, *a, **k):
        self.returncode = None
        self.pid = 4242

    def wait(self, timeout=None):
        if timeout is None:
            time.sleep(3600)
        raise subprocess.TimeoutExpired("redumper", timeout)

    def communicate(self, timeout=None):
        return self.wait(timeout)

    def kill(self):
        Unkillable.killed += 1

    terminate = kill


class BoundedRunTests(unittest.TestCase):
    def test_a_stuck_child_is_left_behind_after_the_time_limit(self):
        Unkillable.killed = 0
        t0 = time.monotonic()
        with patch.object(cdarchive.subprocess, "Popen", Unkillable):
            code = cdarchive.run_bounded(["redumper", "eject"], timeout=0.2)
        self.assertIsNone(code)
        self.assertEqual(Unkillable.killed, 1)
        self.assertLess(time.monotonic() - t0, 10)

    def test_a_normal_program_gives_its_exit_code(self):
        self.assertEqual(cdarchive.run_bounded([sys.executable, "-c", "raise SystemExit(3)"], timeout=30), 3)

    def test_a_blocking_driver_call_is_abandoned(self):
        ev = threading.Event()
        t0 = time.monotonic()
        self.assertIsNone(cdarchive.call_bounded(lambda: ev.wait(30) or True, timeout=0.2))
        self.assertLess(time.monotonic() - t0, 5)
        ev.set()
        self.assertTrue(cdarchive.call_bounded(lambda: True, timeout=5))


class EjectTests(unittest.TestCase):
    def test_eject_finishes_when_the_drive_hangs(self):
        out = []
        with patch.object(cdarchive.subprocess, "Popen", Unkillable), \
                patch.object(cdarchive, "EJECT_TIMEOUT", 0.2), \
                patch.object(cdarchive, "media_present", lambda: True), \
                patch.object(cdarchive, "ioctl_eject", lambda: threading.Event().wait(30) or True), \
                patch.object(cdarchive, "log_session", lambda m: out.append(m)), \
                patch.object(cdarchive.time, "sleep", lambda s: None), \
                patch("builtins.print", lambda *a, **k: out.append(" ".join(map(str, a)))):
            t0 = time.monotonic()
            cdarchive.cmd_eject(None)
        self.assertLess(time.monotonic() - t0, 10)
        self.assertTrue(any("not answering" in x for x in out), out)
        self.assertTrue(any(x.startswith("EJECT FAILED") for x in out), out)


if __name__ == "__main__":
    unittest.main()
