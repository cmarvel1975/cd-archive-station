"""Regression tests for recovery of stale single-instance station processes."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import station_ui  # noqa: E402


class StaleInstanceRecoveryTests(unittest.TestCase):
    def _windows(self):
        return patch.object(station_ui.os, "name", "nt"), patch.object(station_ui.hostos, "LINUX", False)

    def test_active_disc_or_movie_worker_prevents_cleanup(self):
        name_patch, linux_patch = self._windows()
        with name_patch, linux_patch, \
                patch.object(station_ui, "_MUTEX", []), \
                patch.object(station_ui.subprocess, "run", return_value=SimpleNamespace(returncode=3)) as run, \
                patch.object(station_ui, "first_copy") as retry:
            self.assertFalse(station_ui.recover_stale_copy())
            self.assertIn("cdarchive", run.call_args.args[0][-1])
            self.assertIn("movies", run.call_args.args[0][-1])
            retry.assert_not_called()

    def test_no_station_process_does_not_claim_mutex(self):
        name_patch, linux_patch = self._windows()
        with name_patch, linux_patch, \
                patch.object(station_ui, "_MUTEX", []), \
                patch.object(station_ui.subprocess, "run", return_value=SimpleNamespace(returncode=2)), \
                patch.object(station_ui, "first_copy") as retry:
            self.assertFalse(station_ui.recover_stale_copy())
            retry.assert_not_called()

    def test_stale_idle_station_is_stopped_then_mutex_is_retried(self):
        name_patch, linux_patch = self._windows()
        with name_patch, linux_patch, \
                patch.object(station_ui, "_MUTEX", []), \
                patch.object(station_ui.subprocess, "run", return_value=SimpleNamespace(returncode=0)) as run, \
                patch.object(station_ui, "first_copy", return_value=True) as retry:
            self.assertTrue(station_ui.recover_stale_copy())
            self.assertIn("Stop-Process", run.call_args.args[0][-1])
            retry.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
