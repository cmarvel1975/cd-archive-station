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


class StuckDrive:
    """scsi.Drive for a drive that stopped answering: the eject call never returns."""
    def __init__(self, letter):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def eject(self):
        threading.Event().wait(30)


class EjectAfterDeepReadTests(unittest.TestCase):
    """Games Disk v1 disc 2, Dec 22: the deep read saved the disc at 23:59 and then sat for over half an hour
    in the tray-open call, because the deep read opened the tray with a plain driver call that had no time limit.
    The read must end and say what to do (unplug the drive for a few seconds)."""

    def test_a_stuck_tray_does_not_keep_the_read_open(self):
        import types
        out = []
        fake = types.ModuleType("scsi")
        fake.Drive = StuckDrive
        with patch.dict(sys.modules, {"scsi": fake}), \
                patch.object(cdarchive, "EJECT_TIMEOUT", 0.2), \
                patch.object(cdarchive, "log_session", lambda m: out.append(m)), \
                patch.object(cdarchive, "stage", lambda b, m: out.append("STAGE " + m)), \
                patch("builtins.print", lambda *a, **k: out.append(" ".join(map(str, a)))):
            t0 = time.monotonic()
            ok = cdarchive.eject_after_read("Games_Disk_v1_Disc_02")
        self.assertFalse(ok)
        self.assertLess(time.monotonic() - t0, 10)
        self.assertTrue(any("not answering" in x and "unplug" in x for x in out), out)
        self.assertTrue(any(x.startswith("EJECT FAILED") for x in out), out)
        self.assertTrue(any(x.startswith("STAGE ") and "unplug" in x for x in out), out)

    def test_a_working_tray_opens(self):
        import types
        out, opened = [], []

        class Ok(StuckDrive):
            def eject(self):
                opened.append(1)
        fake = types.ModuleType("scsi")
        fake.Drive = Ok
        with patch.dict(sys.modules, {"scsi": fake}), \
                patch.object(cdarchive, "log_session", lambda m: out.append(m)):
            self.assertTrue(cdarchive.eject_after_read("X_Disc_01"))
        self.assertEqual(opened, [1])
        self.assertTrue(any("EJECT drive" in x and "after the read" in x for x in out), out)

    def test_the_deep_read_uses_the_bounded_eject(self):
        src = Path(cdarchive.__file__).read_text(encoding="utf-8")
        self.assertNotIn("d.eject()\n            log_session(f\"EJECT drive {DRIVE} after the read\")", src)


class WindowLetsGoOfAStuckReadTests(unittest.TestCase):
    """When the saved read's program can't end because its tray call is stuck in the driver, the window must not
    show the task as running for good (it blocked every other task and the app's update)."""

    def test_a_saved_read_with_a_stuck_tray_ends_in_the_window(self):
        import station_ui
        code = ("import time, json; print('STAGE saved', flush=True); print('RESULT ' + json.dumps({'ok': 1}), flush=True); "
                "print('EJECT FAILED stuck the drive F: is not answering', flush=True); time.sleep(60)")
        j = station_ui.Job()
        j.proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(lambda: j.proc.poll() is None and j.proc.kill())
        j.info = {"action": "image", "running": True, "started": time.time(), "ended": None, "exit": None,
                  "result": None, "identify": None, "meta": {}}
        with patch.object(station_ui, "STUCK_EXIT_WAIT", 0.5), patch.object(station_ui, "notify_done", lambda *a: None), \
                patch.object(station_ui.Job, "_auto_patches", lambda *a: None), \
                patch.object(station_ui.Job, "_auto_repair", lambda *a: None), \
                patch.object(station_ui.Job, "_problem_report", lambda *a: None):
            t0 = time.monotonic()
            j._pump(j.proc, "image")
        self.assertLess(time.monotonic() - t0, 20)
        self.assertFalse(j.info["running"])
        self.assertEqual(j.info["exit"], 0)
        self.assertEqual(j.info["result"], {"ok": 1})
        self.assertFalse(j.running())
        self.assertTrue(any("unplug" in x for x in j.log), list(j.log))

    def test_a_normal_read_still_waits_for_its_end(self):
        import station_ui
        j = station_ui.Job()
        j.proc = subprocess.Popen([sys.executable, "-c", "print('RESULT {}', flush=True)"], stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True)
        j.info = {"action": "image", "running": True, "started": time.time(), "ended": None, "exit": None,
                  "result": None, "identify": None, "meta": {}}
        with patch.object(station_ui, "notify_done", lambda *a: None), \
                patch.object(station_ui.Job, "_auto_patches", lambda *a: None), \
                patch.object(station_ui.Job, "_auto_repair", lambda *a: None), \
                patch.object(station_ui.Job, "_problem_report", lambda *a: None):
            j._pump(j.proc, "image")
        self.assertEqual(j.info["exit"], 0)
        self.assertFalse(j.info.get("detached"))


if __name__ == "__main__":
    unittest.main()
