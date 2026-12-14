"""Stop current task: on a scratched disc Windows only lets the program end once the drive's last command
returns (up to a minute). The app must say so at once ("Stopping…"), and when it ends call it stopped by the
user, not "Stopped with a problem"."""
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import station_ui  # noqa: E402


def _fake_taskkill(cmd, **kw):
    return subprocess.CompletedProcess(cmd, 0, "", "")


class StopJobTests(unittest.TestCase):
    def _job(self):
        j = station_ui.Job()
        j.proc = subprocess.Popen([sys.executable, "-c", "import time; print('STAGE x', flush=True); time.sleep(30)"],
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        j.info = {"action": "image", "running": True, "started": time.time(), "ended": None, "exit": None,
                  "result": None, "identify": None, "meta": {}}
        self.addCleanup(lambda: j.proc.poll() is None and j.proc.kill())
        return j

    def test_says_stopping_while_the_drive_lets_go(self):
        j = self._job()
        with patch.object(station_ui.subprocess, "run", _fake_taskkill):   # the program is still stuck
            self.assertTrue(j.cancel())
        self.assertTrue(j.running())
        self.assertTrue(j.info["stopping"])

    def test_cancel_does_not_wait_for_taskkill(self):
        j = self._job()
        calls = []
        with patch.object(station_ui.subprocess, "run", lambda c, **kw: calls.append(kw) or _fake_taskkill(c)):
            j.cancel()
        self.assertTrue(all(kw.get("timeout") for kw in calls))

    def test_a_stopped_job_ends_as_stopped_by_the_user(self):
        j = self._job()
        with patch.object(station_ui.subprocess, "run", lambda c, **kw: j.proc.kill() or _fake_taskkill(c)):
            j.cancel()
        j._pump(j.proc, "image")
        self.assertFalse(j.info["running"])
        self.assertTrue(j.info["cancelled"])
        self.assertFalse(j.info.get("stopping"))

    def test_second_press_while_stopping_is_harmless(self):
        j = self._job()
        with patch.object(station_ui.subprocess, "run", _fake_taskkill):
            j.cancel()
            self.assertTrue(j.cancel())
        self.assertEqual(sum("cancelled by user" in x for x in j.log), 1)


if __name__ == "__main__":
    unittest.main()


class StoppedIdentifyTests(unittest.TestCase):
    def test_a_stopped_identify_says_so(self):
        j = station_ui.Job()
        j.proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"],
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        j.info = {"action": "identify", "running": True, "started": time.time(), "ended": None, "exit": None,
                  "result": None, "identify": None, "meta": {}}
        with patch.object(station_ui.subprocess, "run", lambda c, **kw: j.proc.kill() or _fake_taskkill(c)):
            j.cancel()
        j._pump(j.proc, "identify")
        self.assertIn("stopped", j.info["identify"]["error"])


class FinishNowTests(unittest.TestCase):
    def test_finish_now_asks_the_read_to_wrap_up(self):
        import tempfile, os
        d = tempfile.mkdtemp()
        j = station_ui.Job()
        j.proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"],
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(lambda: j.proc.poll() is None and j.proc.kill())
        j.info = {"action": "image", "running": True, "meta": {}}
        with patch.object(station_ui, "library_root", lambda: d):
            self.assertTrue(j.finish_now())
        self.assertTrue(os.path.exists(os.path.join(d, ".finish_now")))
        self.assertTrue(j.info["finishing"])
        self.assertTrue(j.running())                 # the read keeps going and saves

    def test_finish_now_only_for_a_read(self):
        j = station_ui.Job()
        self.assertFalse(j.finish_now())
